"""Tests de la machine a etats des incidents (docs/m4/incident-lifecycle.md)."""

from datetime import datetime, timedelta, timezone

import pytest

from aiops_api.models.result import AnalysisResult
from aiops_api.services.incident_lifecycle import (
    EpisodeState,
    LifecycleConfig,
    Observation,
    classify,
    step,
)

T0 = datetime(2026, 12, 18, 10, 0, tzinfo=timezone.utc)
CFG = LifecycleConfig()


def at(minutes: int) -> datetime:
    return T0 + timedelta(minutes=minutes)


def obs(minutes: int, signal: str, probe: str = "ok") -> Observation:
    return Observation(ts=at(minutes), signal=signal, probe=probe)


def run(observations: list[Observation], state: EpisodeState | None = None):
    state = state or EpisodeState()
    events = []
    for o in observations:
        state, event = step(state, o, CFG)
        events.append(event)
    return state, events


# --- classify : traduction du contrat ML -------------------------------------

def result(**overrides) -> AnalysisResult:
    base = {
        "result_id": "00000000-0000-4000-8000-000000000001",
        "target_id": "s3.lab-api",
        "window_end": "2026-12-18T10:00:00Z",
        "future_ts": "2026-12-18T10:00:00Z",
        "kind": "anomaly",
        "metric": "cpu_pct",
        "method": "static",
        "score": 15.0,
        "threshold": 0.0,
        "value": None,
        "unit": "pct",
        "horizon_s": 0,
        "eta_s": None,
        "model_version": "baseline-dev-v1",
        "quality": "valid",
        "is_anomaly": True,
        "breach_predicted": None,
    }
    return AnalysisResult.model_validate({**base, **overrides})


def test_classify_valid_anomaly_is_abnormal():
    assert classify(result()) == "abnormal"


def test_classify_valid_normal_is_normal():
    assert classify(result(is_anomaly=False)) == "normal"


def test_classify_partial_is_missing_never_normal():
    assert classify(result(quality="partial", score=None, is_anomaly=None)) == "missing"


def test_classify_forecast_uses_breach_predicted():
    forecast = result(
        kind="forecast", metric="disk_pct", method="linear", score=None,
        threshold=80.0, value=82.0, horizon_s=300, eta_s=240,
        future_ts="2026-12-18T10:05:00Z", is_anomaly=None, breach_predicted=True,
    )
    assert classify(forecast) == "abnormal"


# --- regles de la table des transitions -----------------------------------

def test_rule1_abnormal_opens_incident():
    state, events = run([obs(1, "abnormal")])
    assert state.status == "open"
    assert state.opened_at == at(1)
    assert events == ["opened"]


def test_normal_without_incident_does_nothing():
    state, events = run([obs(1, "normal"), obs(2, "missing")])
    assert state.status == "none"
    assert events == ["noop", "noop"]


def test_rule2_repeated_abnormal_does_not_duplicate():
    state, events = run([obs(1, "abnormal"), obs(2, "abnormal"), obs(3, "abnormal")])
    assert state.status == "open"
    assert state.opened_at == at(1)
    assert events == ["opened", "updated", "updated"]


def test_rule4_missing_data_goes_unknown_never_resolved():
    state, events = run([obs(1, "abnormal"), obs(2, "missing"), obs(3, "missing")])
    assert state.status == "unknown"
    assert state.resolved_at is None
    assert events[1] == "went_unknown"


def test_rule6_unknown_then_abnormal_goes_back_to_open():
    state, _ = run([obs(1, "abnormal"), obs(2, "missing"), obs(3, "abnormal")])
    assert state.status == "open"


def test_rule8_three_normal_windows_and_healthy_probe_resolve():
    state, events = run([
        obs(1, "abnormal"), obs(2, "normal"), obs(3, "normal"), obs(4, "normal"),
    ])
    assert state.status == "resolved"
    assert state.resolved_at == at(4)
    assert events[-1] == "resolved"


def test_two_normal_windows_are_not_enough():
    state, _ = run([obs(1, "abnormal"), obs(2, "normal"), obs(3, "normal")])
    assert state.status == "open"
    assert state.normal_streak == 2


def test_missing_between_normals_resets_the_counter():
    state, _ = run([
        obs(1, "abnormal"), obs(2, "normal"), obs(3, "normal"),
        obs(4, "missing"), obs(5, "normal"), obs(6, "normal"),
    ])
    assert state.status == "unknown"
    assert state.normal_streak == 2


def test_rule9_failing_probe_blocks_resolution():
    state, _ = run([
        obs(1, "abnormal"), obs(2, "normal"), obs(3, "normal"), obs(4, "normal", probe="failed"),
    ])
    assert state.status == "open"


def test_unknown_probe_blocks_resolution():
    state, _ = run([
        obs(1, "abnormal"), obs(2, "normal"), obs(3, "normal"), obs(4, "normal", probe="unknown"),
    ])
    assert state.status != "resolved"


def test_rule10_relapse_during_cooldown_reopens_same_incident():
    state, events = run([
        obs(1, "abnormal"), obs(2, "normal"), obs(3, "normal"), obs(4, "normal"),
        obs(6, "abnormal"),
    ])
    assert state.status == "open"
    assert state.opened_at == at(1)
    assert state.reopen_count == 1
    assert state.resolved_at is None
    assert events[-1] == "reopened"


def test_rule12_relapse_after_cooldown_is_a_new_episode():
    state, events = run([
        obs(1, "abnormal"), obs(2, "normal"), obs(3, "normal"), obs(4, "normal"),
        obs(30, "abnormal"),
    ])
    assert state.opened_at == at(30)
    assert state.reopen_count == 0
    assert events[-1] == "new_episode"


def test_rule11_three_relapses_mark_flapping():
    sequence = [obs(1, "abnormal")]
    minute = 1
    for _ in range(3):
        sequence += [obs(minute + 1, "normal"), obs(minute + 2, "normal"), obs(minute + 3, "normal")]
        sequence += [obs(minute + 4, "abnormal")]
        minute += 4
    state, _ = run(sequence)
    assert state.reopen_count == 3
    assert state.flapping is True


def test_story_from_the_design_session():
    """L'histoire minute par minute du J1 (10:00 -> 10:06)."""
    state, events = run([
        obs(0, "normal"),     # 10:00 rien
        obs(1, "abnormal"),   # 10:01 ouverture
        obs(2, "abnormal"),   # 10:02 reste open, pas de doublon
        obs(3, "missing"),    # 10:03 unknown
        obs(4, "normal"),     # 10:04 compteur 1
        obs(5, "normal"),     # 10:05 compteur 2
        obs(6, "normal"),     # 10:06 compteur 3 + sonde OK -> resolved
    ])
    assert events == ["noop", "opened", "updated", "went_unknown", "updated", "updated", "resolved"]
    assert state.status == "resolved"


def test_naive_timestamp_is_rejected():
    with pytest.raises(ValueError):
        step(EpisodeState(), Observation(ts=datetime(2026, 12, 18, 10, 0), signal="abnormal"))


def test_out_of_order_observation_is_rejected():
    state, _ = run([obs(5, "abnormal")])
    with pytest.raises(ValueError):
        step(state, obs(4, "abnormal"), CFG)


# --- corrections relecture M1 (PR #39) -------------------------------------

def test_replayed_window_is_ignored_and_cannot_resolve():
    state, _ = run([obs(1, "abnormal"), obs(2, "normal")])
    state, events = run([obs(2, "normal"), obs(2, "normal")], state)
    assert events == ["noop", "noop"]
    assert state.status == "open"
    assert state.normal_streak == 1


def test_gap_between_normal_windows_restarts_the_count():
    state, _ = run([obs(1, "abnormal"), obs(2, "normal"), obs(3, "normal"), obs(6, "normal")])
    assert state.status == "open"
    assert state.normal_streak == 1


def test_host_without_http_probe_can_recover():
    state, events = run([
        obs(1, "abnormal"),
        obs(2, "normal", probe="not_applicable"),
        obs(3, "normal", probe="not_applicable"),
        obs(4, "normal", probe="not_applicable"),
    ])
    assert state.status == "resolved"
    assert events[-1] == "resolved"


def test_application_with_failed_probe_cannot_recover():
    state, _ = run([
        obs(1, "abnormal"),
        obs(2, "normal", probe="failed"),
        obs(3, "normal", probe="failed"),
        obs(4, "normal", probe="failed"),
    ])
    assert state.status == "open"


def test_recovery_needs_three_consecutive_windows_with_healthy_probe():
    """Regle stricte : les fenetres normales avec sonde unknown ne comptent pas."""
    state, events = run([
        obs(1, "abnormal"),
        obs(2, "normal", probe="unknown"),
        obs(3, "normal", probe="unknown"),
        obs(4, "normal", probe="unknown"),
        obs(5, "normal", probe="ok"),
    ])
    assert state.status == "open" and state.normal_streak == 1
    state, events = run([
        obs(1, "abnormal"),
        obs(2, "normal", probe="unknown"),
        obs(3, "normal", probe="unknown"),
        obs(4, "normal", probe="unknown"),
        obs(5, "normal", probe="ok"),
        obs(6, "normal", probe="ok"),
        obs(7, "normal", probe="ok"),
    ])
    assert state.status == "resolved" and state.resolved_at == at(7)
    assert events[-1] == "resolved"


def test_failed_probe_in_the_middle_of_the_streak_restarts_it():
    """Cas trouve par le test de bout en bout : sonde KO a 2 et 3, saine a 4 -> pas resolu a 4."""
    state, _ = run([
        obs(1, "abnormal"),
        obs(2, "normal", probe="failed"),
        obs(3, "normal", probe="failed"),
        obs(4, "normal", probe="ok"),
    ])
    assert state.status == "open" and state.normal_streak == 1
    state, _ = run([
        obs(1, "abnormal"),
        obs(2, "normal"), obs(3, "normal", probe="failed"), obs(4, "normal"),
        obs(5, "normal"), obs(6, "normal"),
    ])
    assert state.status == "resolved" and state.resolved_at == at(6)


def test_resolve_windows_is_configurable():
    cfg2 = LifecycleConfig(resolve_windows=2)
    state = EpisodeState()
    for o in [obs(1, "abnormal"), obs(2, "normal"), obs(3, "normal")]:
        state, _ = step(state, o, cfg2)
    assert state.status == "resolved"
