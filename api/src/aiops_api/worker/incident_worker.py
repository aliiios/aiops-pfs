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
from collections.abc import Callable, Mapping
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
FetchResults = Callable[[datetime], list[AnalysisResult]]
ProbeFn = Callable[[str, datetime], Probe]  # (target_id, fenetre) -> etat de la sonde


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
    ) -> None:
        if max_catchup_windows < 1:
            raise ValueError("max_catchup_windows must be >= 1")
        self.fetch_results = fetch_results
        self.store = store
        self.probe = probe
        self.config = config
        self.delay = delay
        self.method_priority = method_priority
        self.max_catchup_windows = max_catchup_windows
        self.ml_wait = ml_wait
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
        for key in sorted(keys):
            signal, result = select_signal(by_key.get(key, []), self.method_priority)
            target_id, _ = key
            obs = Observation(ts=window, signal=signal, probe=self.probe(target_id, window))
            event = self._apply(key, obs, result)
            if event != "noop":
                changes.append((key, event))
        return changes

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
