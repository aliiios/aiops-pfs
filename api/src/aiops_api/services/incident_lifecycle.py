"""Machine a etats des incidents (M4) -- logique pure, sans base de donnees.

Reference : docs/m4/incident-lifecycle.md (table des transitions, regles 1 a 13).
Le worker d'incidents appelle `step()` une fois par fenetre de 60 s et par (target_id, type).

Corrections relecture M1 (PR #39) :
- une meme fenetre rejouee est ignoree (dedup par timestamp) ;
- la resolution exige des fenetres normales DISTINCTES et CONSECUTIVES ;
- la sonde est "target-aware" : not_applicable (hotes sans sonde HTTP)
  est distinct de unknown (sonde absente) et de failed (sonde en echec) ;
- (test de bout en bout) chaque fenetre de la serie de retablissement exige une sonde
  saine : une sonde failed/unknown remet le compteur a zero.
"""

from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import Literal

from aiops_api.models.result import AnalysisResult

Signal = Literal["abnormal", "normal", "missing"]
Probe = Literal["ok", "failed", "unknown", "not_applicable"]
Status = Literal["none", "open", "unknown", "resolved"]
Event = Literal[
    "noop", "opened", "updated", "went_unknown", "resolved", "reopened", "new_episode"
]

RECOVERY_PROBES: frozenset[str] = frozenset({"ok", "not_applicable"})


@dataclass(frozen=True)
class LifecycleConfig:
    resolve_windows: int = 3                     # RESOLVE_WINDOWS (a confirmer : 2 ou 3)
    cooldown: timedelta = timedelta(minutes=10)  # COOLDOWN
    flap_threshold: int = 3                      # FLAP_THRESHOLD
    window: timedelta = timedelta(seconds=60)    # duree d'une fenetre


@dataclass(frozen=True)
class Observation:
    ts: datetime                 # fin de la fenetre observee (UTC)
    signal: Signal
    probe: Probe = "unknown"     # etat de la sonde HTTP pour cette cible


@dataclass(frozen=True)
class EpisodeState:
    status: Status = "none"
    normal_streak: int = 0
    last_normal_at: datetime | None = None
    reopen_count: int = 0
    flapping: bool = False
    reason: str | None = None
    opened_at: datetime | None = None
    updated_at: datetime | None = None
    resolved_at: datetime | None = None


def classify(result: AnalysisResult) -> Signal:
    """Traduit un resultat ML (contrat v1) en signal.

    Regle d'or : une donnee non valide n'est jamais "normale".
    """
    if result.quality != "valid":
        return "missing"
    flag = result.is_anomaly if result.kind == "anomaly" else result.breach_predicted
    if flag is None:
        return "missing"
    return "abnormal" if flag else "normal"


def _open_new(obs: Observation) -> EpisodeState:
    return EpisodeState(
        status="open",
        reason="abnormal_detected",
        opened_at=obs.ts,
        updated_at=obs.ts,
    )


def step(
    state: EpisodeState, obs: Observation, cfg: LifecycleConfig = LifecycleConfig()
) -> tuple[EpisodeState, Event]:
    """Applique une observation a un episode et renvoie (nouvel etat, evenement)."""
    if obs.ts.tzinfo is None:
        raise ValueError("Observation timestamp must be timezone-aware (UTC)")
    if state.updated_at is not None:
        if obs.ts == state.updated_at:
            return state, "noop"  # meme fenetre rejouee : ignoree
        if obs.ts < state.updated_at:
            raise ValueError("Observation is older than the current state")

    # Aucun incident en cours (regle 1)
    if state.status == "none":
        if obs.signal == "abnormal":
            return _open_new(obs), "opened"
        return state, "noop"

    # Incident resolu : rechute pendant le cooldown -> reouverture (regles 10-12)
    if state.status == "resolved":
        if obs.signal != "abnormal":
            return state, "noop"
        assert state.resolved_at is not None
        if obs.ts - state.resolved_at <= cfg.cooldown:
            reopen_count = state.reopen_count + 1
            return (
                replace(
                    state,
                    status="open",
                    normal_streak=0,
                    last_normal_at=None,
                    reopen_count=reopen_count,
                    flapping=state.flapping or reopen_count >= cfg.flap_threshold,
                    reason="relapse_during_cooldown",
                    updated_at=obs.ts,
                    resolved_at=None,
                ),
                "reopened",
            )
        return _open_new(obs), "new_episode"

    # Incident actif : open ou unknown
    if obs.signal == "abnormal":  # regles 2 et 6
        return (
            replace(
                state,
                status="open",
                normal_streak=0,
                last_normal_at=None,
                reason="abnormal_detected",
                updated_at=obs.ts,
            ),
            "updated",
        )

    if obs.signal == "missing":  # regles 4 et 5 : jamais de fermeture sur absence
        event: Event = "went_unknown" if state.status == "open" else "updated"
        return (
            replace(
                state,
                status="unknown",
                normal_streak=0,
                last_normal_at=None,
                reason="stale_data",
                updated_at=obs.ts,
            ),
            event,
        )

    # Signal normal mais sonde pas saine (regle 9, stricte) : la fenetre n'est PAS une preuve
    # de retablissement. Elle casse la serie, comme une fenetre manquante : la resolution
    # exige RESOLVE_WINDOWS fenetres consecutives normales ET sonde saine (decision M4).
    if obs.probe not in RECOVERY_PROBES:
        return (
            replace(state, normal_streak=0, last_normal_at=None, updated_at=obs.ts),
            "updated",
        )

    # Signal normal (regles 7, 8) : fenetres distinctes ET consecutives, sonde saine
    consecutive = (
        state.last_normal_at is not None and obs.ts - state.last_normal_at == cfg.window
    )
    streak = state.normal_streak + 1 if consecutive else 1
    if streak >= cfg.resolve_windows:
        return (
            replace(
                state,
                status="resolved",
                normal_streak=streak,
                last_normal_at=obs.ts,
                reason="recovered",
                updated_at=obs.ts,
                resolved_at=obs.ts,
            ),
            "resolved",
        )
    return (
        replace(state, normal_streak=streak, last_normal_at=obs.ts, updated_at=obs.ts),
        "updated",
    )
