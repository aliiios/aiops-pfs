"""Worker d'incidents (M4).

Toutes les 60 s :
  1. choisir la derniere fenetre "fermee" (maintenant - delai, arrondi a la minute) ;
  2. lire les resultats ML de cette fenetre ;
  3. pour chaque episode (target_id, type) : choisir la methode ML (select_signal,
     liste de priorite) puis step() ;
  4. un episode actif SANS resultat pour la fenetre recoit une observation "missing"
     (une absence de donnees n'est jamais une guerison) ;
  5. enregistrer incidents + historique + curseur dans UNE transaction.

Attente du ML : le worker ML (M3) ecrit TOUS les resultats d'une fenetre dans une seule
transaction. Tant qu'une fenetre n'a aucun resultat, le worker l'attend (au plus ML_WAIT,
3 min) au lieu de la juger "missing" trop tot ; passe ce delai (ML arrete), elle est
traitee comme "missing" (-> unknown pour les incidents actifs), jamais sautee.

Disponibilite (regle 13) : pour chaque application (cible avec sonde HTTP, pas '*.host'),
un incident type 'availability' s'ouvre quand la sonde Blackbox est en echec pendant
AVAILABILITY_OPEN_WINDOWS minutes consecutives (3), et se resout apres RESOLVE_WINDOWS
minutes saines. La sonde est interrogee pour l'instant de CHAQUE fenetre (jamais "maintenant") :
correct apres un redemarrage ou un rattrapage, sans compteur a sauvegarder. Sonde unknown
(Prometheus injoignable) : jamais d'ouverture ni de resolution sans preuve. Chaque
(cible, minute) n'est demandee qu'une fois a Prometheus (cache).

Un seul worker : verrou consultatif PostgreSQL (advisory lock). Un 2e worker lance par
erreur leve WorkerLockError a chaque tour et n'ecrit rien (standby) ; il prend le relais
si le premier s'arrete.

Redemarrage : au premier passage (et apres une erreur, meme pendant le rechargement),
le worker recharge depuis le stockage le curseur (derniere fenetre traitee) et les
episodes actifs ou resolus depuis moins de COOLDOWN. Une fenetre deja traitee n'est
jamais rejouee. Apres une panne, les fenetres manquees sont RATTRAPEES dans l'ordre
(au plus max_catchup_windows, 30 par defaut), une transaction par fenetre.
"""

import logging
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

from aiops_api.models.incident import Incident
from aiops_api.models.result import AnalysisResult
from aiops_api.repositories.incident_store import IncidentEvent, IncidentStore, StoredEpisode
from aiops_api.services.incident_lifecycle import (
    EpisodeState,
    LifecycleConfig,
    Observation,
    Probe,
    step,
)
from aiops_api.services.method_selection import DEFAULT_METHOD_PRIORITY, select_signal

log = logging.getLogger("aiops.incident_worker")

EpisodeKey = tuple[str, str]  # (target_id, type)
AVAILABILITY = "availability"
FetchResults = Callable[[datetime], list[AnalysisResult]]
ProbeFn = Callable[[str, datetime], Probe]  # (target_id, fenetre) -> etat de la sonde
AppTargetSource = Callable[[], Iterable[str]]  # () -> target_id des applications configurees


def default_probe(target_id: str, window: datetime | None = None) -> Probe:
    """Sonde par defaut quand Prometheus n'est pas configure (PROMETHEUS_URL absent).

    Les hotes (target_id '*.host') n'ont pas de sonde HTTP : not_applicable.
    Les applications : unknown (aucune resolution sans preuve).
    Avec PROMETHEUS_URL : services/blackbox_probe.PrometheusProbe (vraie sonde Blackbox).
    """
    return "not_applicable" if target_id.endswith(".host") else "unknown"


def incident_type(result: AnalysisResult) -> str:
    """Type stable d'incident, ex. 'anomaly:cpu_pct' ou 'forecast:disk_pct'."""
    return f"{result.kind}:{result.metric}"


def closed_window(now: datetime, delay: timedelta) -> datetime:
    """Derniere fenetre de 60 s consideree comme complete."""
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware (UTC)")
    t = (now - delay).astimezone(timezone.utc)
    return t.replace(second=0, microsecond=0)


@dataclass
class _Episode:
    state: EpisodeState = field(default_factory=EpisodeState)
    incident_id: UUID | None = None
    result_id: UUID | None = None


def _episode_from_store(stored: StoredEpisode) -> _Episode:
    inc = stored.incident
    return _Episode(
        state=EpisodeState(
            status=inc.status,
            normal_streak=stored.normal_streak,
            last_normal_at=stored.last_normal_at,
            reopen_count=inc.reopen_count,
            flapping=inc.flapping,
            reason=inc.reason,
            opened_at=inc.opened_at,
            updated_at=inc.updated_at,
            resolved_at=inc.resolved_at,
        ),
        incident_id=inc.incident_id,
        result_id=inc.result_id,
    )


class IncidentWorker:
    def __init__(
        self,
        fetch_results: FetchResults,
        store: IncidentStore,
        probe: ProbeFn = default_probe,
        config: LifecycleConfig = LifecycleConfig(),
        delay: timedelta = timedelta(seconds=40),
        method_priority: Mapping[str, tuple[str, ...]] = DEFAULT_METHOD_PRIORITY,
        max_catchup_windows: int = 30,
        ml_wait: timedelta = timedelta(minutes=3),
        availability_open_windows: int = 3,
        app_target_sources: Sequence[AppTargetSource] = (),
    ) -> None:
        if max_catchup_windows < 1:
            raise ValueError("max_catchup_windows must be >= 1")
        if availability_open_windows < 1:
            raise ValueError("availability_open_windows must be >= 1")
        self.fetch_results = fetch_results
        self.store = store
        self.probe = probe
        self.config = config
        self.delay = delay
        self.method_priority = method_priority
        self.max_catchup_windows = max_catchup_windows
        self.ml_wait = ml_wait
        self.availability_open_windows = availability_open_windows
        self._probe_cache: dict[tuple[str, datetime], Probe] = {}
        self._app_targets: set[str] = set()   # cibles avec sonde HTTP deja vues
        # Applications a surveiller d'apres la CONFIGURATION (Blackbox de Prometheus, catalogue
        # des cibles), independamment du ML : la disponibilite reste surveillee meme si le ML
        # est arrete au moment ou le worker redemarre (review M1 sur #64).
        self.app_target_sources = tuple(app_target_sources)
        self._configured_apps: set[str] = set()
        self.skipped_windows = 0
        # Premier demarrage (aucun curseur) : fenetre de depart RETENUE jusqu'a ce qu'elle
        # soit traitee (ou que l'attente du ML expire), pour ne pas la perdre si le ML est
        # en retard (review M1 sur #48).
        self._start_window: datetime | None = None
        self._episodes: dict[EpisodeKey, _Episode] = {}
        self._restored = False
        self.last_processed_window: datetime | None = None
        self.last_success: datetime | None = None

    def restore(self, now: datetime) -> None:
        """Prend le verrou (un seul worker), puis recharge curseur et episodes utiles."""
        self.store.acquire_lock()
        cursor = self.store.get_cursor()
        self.last_processed_window = cursor
        # Fenetre la plus ancienne qui va etre traitee (rattrapage apres une panne) : une
        # rechute dans cette fenetre doit pouvoir rouvrir un incident resolu jusqu'a
        # COOLDOWN avant ELLE, pas avant "maintenant" (review M1 sur #48). Charger
        # davantage d'episodes resolus est sans risque : step() decide sur les dates.
        if cursor is not None:
            earliest = cursor + self.config.window
        else:
            earliest = self._start_window or closed_window(now, self.delay)
        resolved_since = min(earliest, now) - self.config.cooldown
        episodes: dict[EpisodeKey, _Episode] = {}
        for stored in self.store.load_episodes(resolved_since=resolved_since):
            key = (stored.incident.target_id, stored.incident.type)
            current = episodes.get(key)
            # Un episode actif l'emporte ; sinon le plus recemment resolu.
            if current is not None:
                if current.state.status in ("open", "unknown"):
                    continue
                if stored.incident.status == "resolved" and (
                    stored.incident.resolved_at <= current.state.resolved_at  # type: ignore[operator]
                ):
                    continue
            episodes[key] = _episode_from_store(stored)
        self._episodes = episodes
        self._app_targets |= {t for (t, _) in episodes if not t.endswith(".host")}
        self._restored = True
        log.info(
            "restored cursor=%s episodes=%d", self.last_processed_window, len(self._episodes)
        )

    def pending_windows(self, now: datetime) -> list[datetime]:
        """Fenetres a traiter, de la plus ancienne a la plus recente (rattrapage borne).

        - premier demarrage (aucun curseur) : a partir de la derniere fenetre fermee AU
          PREMIER TOUR, retenue tant qu'elle n'est pas traitee (ML en retard) ;
        - sinon : toutes les fenetres apres le curseur, au plus max_catchup_windows.
          Au-dela, les plus anciennes sont sautees (journalise) : la serie de fenetres
          normales consecutives repart a zero, une resolution n'est donc jamais avancee.
        """
        latest = closed_window(now, self.delay)
        last = self.last_processed_window
        if last is None:
            if self._start_window is None:
                self._start_window = latest
            first = self._start_window
            missed = int((latest - first) / self.config.window) + 1
        elif latest <= last:
            return []  # idempotence : une fenetre n'est jamais traitee deux fois
        else:
            missed = int((latest - last) / self.config.window)
            first = last + self.config.window
        if missed > self.max_catchup_windows:
            skipped = missed - self.max_catchup_windows
            self.skipped_windows += skipped
            log.warning("catch-up limited: skipping %d old windows before %s", skipped, latest)
            first = latest - (self.max_catchup_windows - 1) * self.config.window
        windows = []
        w = first
        while w <= latest:
            windows.append(w)
            w += self.config.window
        return windows

    def run_once(self, now: datetime) -> list[tuple[EpisodeKey, str]]:
        """Traite toutes les fenetres en attente, une transaction par fenetre.

        En cas d'erreur (y compris PENDANT le rechargement depuis la base) :
        rollback, etat memoire marque a recharger, et l'erreur remonte. Les fenetres
        deja validees restent validees ; les suivantes seront rattrapees au prochain tour.
        """
        changes: list[tuple[EpisodeKey, str]] = []
        try:
            if not self._restored:
                self.restore(now)
            self.refresh_app_targets()
            for window in self.pending_windows(now):
                results = [r for r in self.fetch_results(window) if r.window_end == window]
                if not results and now < window + self.ml_wait:
                    # Le ML n'a pas encore ecrit cette fenetre (il l'ecrit d'un bloc) :
                    # on attend au lieu de la juger "missing" trop tot ; on reprendra
                    # ici au prochain tour (les fenetres suivantes attendent aussi : ordre garanti).
                    log.info("window %s not written by ML yet, waiting", window)
                    break
                window_changes = self._process(window, results)
                self.store.commit(window)
                self.last_processed_window = window
                changes.extend(window_changes)
        except Exception:
            self.store.rollback()
            self._restored = False
            raise
        self.last_success = now
        return changes

    def _process(
        self, window: datetime, results: list[AnalysisResult]
    ) -> list[tuple[EpisodeKey, str]]:
        # Plusieurs resultats par cle (un par methode ML) : tous gardes, puis selection
        # explicite et independante de l'ordre (services/method_selection.py).
        by_key: dict[EpisodeKey, list[AnalysisResult]] = {}
        for r in results:
            by_key.setdefault((r.target_id, incident_type(r)), []).append(r)

        changes: list[tuple[EpisodeKey, str]] = []
        keys = set(by_key) | {
            k for k, ep in self._episodes.items() if ep.state.status in ("open", "unknown")
        }
        for key in sorted(k for k in keys if k[1] != AVAILABILITY):
            signal, result = select_signal(by_key.get(key, []), self.method_priority)
            target_id, _ = key
            obs = Observation(ts=window, signal=signal, probe=self._probe(target_id, window))
            event = self._apply(key, obs, result)
            if event != "noop":
                changes.append((key, event))

        # Disponibilite (regle 13) : une seule decision par application et par fenetre.
        self._app_targets |= {t for (t, _) in by_key if not t.endswith(".host")}
        active = {
            t for (t, kind), ep in self._episodes.items()
            if kind == AVAILABILITY and ep.state.status in ("open", "unknown")
        }
        for target_id in sorted(self._app_targets | self._configured_apps | active):
            signal = self._availability_signal(target_id, window, target_id in active)
            if signal is None:
                continue
            key = (target_id, AVAILABILITY)
            event = self._apply(key, Observation(ts=window, signal=signal, probe="not_applicable"), None)
            if event != "noop":
                changes.append((key, event))
        self._prune_probe_cache(window)
        return changes

    def refresh_app_targets(self) -> None:
        """Relit la liste configuree des applications. Chaque source est independante : une
        source en panne est journalisee et ignoree ; si TOUTES echouent, la derniere liste
        connue est gardee. Ne bloque jamais le traitement des fenetres."""
        found: set[str] = set()
        any_ok = False
        for source in self.app_target_sources:
            try:
                found |= {t for t in source() if t and not t.endswith(".host")}
                any_ok = True
            except Exception as exc:  # noqa: BLE001 - une source ne doit pas arreter le worker
                log.warning("app target source %s failed: %r", getattr(source, "__name__", source), exc)
        if any_ok:
            self._configured_apps = found

    def _probe(self, target_id: str, window: datetime) -> Probe:
        """Sonde pour (cible, fenetre), demandee une seule fois a Prometheus."""
        key = (target_id, window)
        if key not in self._probe_cache:
            self._probe_cache[key] = self.probe(target_id, window)
        return self._probe_cache[key]

    def _prune_probe_cache(self, window: datetime) -> None:
        horizon = window - self.config.window * (self.availability_open_windows + 1)
        for key in [k for k in self._probe_cache if k[1] < horizon]:
            del self._probe_cache[key]

    def _availability_signal(self, target_id: str, window: datetime, active: bool):
        """ok -> normal ; unknown -> missing ; failed -> abnormal si un incident est deja actif,
        sinon seulement apres AVAILABILITY_OPEN_WINDOWS minutes consecutives en echec."""
        probe = self._probe(target_id, window)
        if probe == "ok":
            return "normal"
        if probe == "failed":
            if active:
                return "abnormal"
            earlier = (
                self._probe(target_id, window - self.config.window * k)
                for k in range(1, self.availability_open_windows)
            )
            return "abnormal" if all(p == "failed" for p in earlier) else None
        if probe == "not_applicable":
            return None
        return "missing"

    def _apply(self, key: EpisodeKey, obs: Observation, result: AnalysisResult | None) -> str:
        ep = self._episodes.setdefault(key, _Episode())
        before = ep.state.status
        new_state, event = step(ep.state, obs, self.config)
        if event == "noop":
            ep.state = new_state
            return event

        if event in ("opened", "new_episode"):
            ep.incident_id = uuid4()
            ep.result_id = result.result_id if result is not None else None
        elif result is not None and obs.signal == "abnormal":
            ep.result_id = result.result_id
        ep.state = new_state

        assert ep.incident_id is not None and new_state.opened_at is not None
        target_id, itype = key
        incident = Incident(
            incident_id=ep.incident_id,
            target_id=target_id,
            type=itype,
            severity="warning",
            status=new_state.status,  # type: ignore[arg-type]
            reason=new_state.reason or "unknown",
            opened_at=new_state.opened_at,
            updated_at=new_state.updated_at or obs.ts,
            resolved_at=new_state.resolved_at,
            result_id=ep.result_id,
            reopen_count=new_state.reopen_count,
            flapping=new_state.flapping,
        )
        self.store.save(incident, new_state.normal_streak, new_state.last_normal_at)
        self.store.add_event(
            IncidentEvent(
                incident_id=ep.incident_id,
                ts=obs.ts,
                event=event,
                from_status="none" if event == "new_episode" else before,
                to_status=new_state.status,
                reason=new_state.reason,
                result_id=result.result_id if result is not None else None,
            )
        )
        log.info(
            "incident %s %s target=%s type=%s status=%s",
            ep.incident_id, event, target_id, itype, new_state.status,
        )
        return event
