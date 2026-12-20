"""Tests du worker d'incidents (sur resultats en memoire)."""

from datetime import datetime, timedelta, timezone
from uuid import UUID

import pytest

from aiops_api.models.result import AnalysisResult
from aiops_api.repositories.incident_store import InMemoryIncidentStore
from aiops_api.worker.incident_worker import IncidentWorker, closed_window, default_probe

T0 = datetime(2026, 12, 18, 10, 0, tzinfo=timezone.utc)


def window(m: int) -> datetime:
    return T0 + timedelta(minutes=m)


def now_for(m: int) -> datetime:
    """Instant ou le worker traite la fenetre m (fenetre + 1 min + 5 s)."""
    return window(m) + timedelta(minutes=1, seconds=5) - timedelta(seconds=0)


def anomaly(m: int, flag: bool | None, quality: str = "valid", target: str = "s3.lab-api") -> AnalysisResult:
    w = window(m).strftime("%Y-%m-%dT%H:%M:%SZ")
    return AnalysisResult.model_validate({
        "result_id": f"00000000-0000-4000-8000-{m:012d}",
        "target_id": target, "window_end": w, "future_ts": w,
        "kind": "anomaly", "metric": "cpu_pct", "method": "isolation_forest",
        "score": 0.9 if flag else (0.1 if flag is False else None),
        "threshold": 0.5, "value": None, "unit": "score", "horizon_s": 0, "eta_s": None,
        "model_version": "if-v1", "quality": quality,
        "is_anomaly": flag, "breach_predicted": None,
    })


class FakeSource:
    def __init__(self) -> None:
        self.results: list[AnalysisResult] = []

    def __call__(self, w: datetime) -> list[AnalysisResult]:
        return [r for r in self.results if r.window_end == w]


@pytest.fixture
def setup():
    source = FakeSource()
    store = InMemoryIncidentStore()
    probe_state = {"value": "ok"}
    worker = IncidentWorker(source, store, probe=lambda t, w=None: probe_state["value"], ml_wait=timedelta(0))  # ml_wait=0 : simule un ML arrete depuis longtemps (fenetre sans resultat = missing)
    return worker, source, store, probe_state


def run(worker, source, m, *results):
    source.results.extend(results)
    return worker.run_once(now_for(m))


def test_closed_window_waits_for_the_delay():
    now = datetime(2026, 12, 18, 10, 1, 45, tzinfo=timezone.utc)
    assert closed_window(now, timedelta(seconds=40)) == datetime(2026, 12, 18, 10, 1, tzinfo=timezone.utc)
    early = datetime(2026, 12, 18, 10, 1, 30, tzinfo=timezone.utc)
    assert closed_window(early, timedelta(seconds=40)) == datetime(2026, 12, 18, 10, 0, tzinfo=timezone.utc)


def test_abnormal_result_opens_one_incident(setup):
    worker, source, store, _ = setup
    changes = run(worker, source, 1, anomaly(1, True))
    incidents = store.list_incidents()
    assert len(incidents) == 1
    inc = incidents[0]
    assert inc.status == "open"
    assert inc.type == "anomaly:cpu_pct"
    assert inc.result_id == UUID("00000000-0000-4000-8000-000000000001")
    assert changes == [(("s3.lab-api", "anomaly:cpu_pct"), "opened")]


def test_repeated_abnormal_does_not_duplicate(setup):
    worker, source, store, _ = setup
    run(worker, source, 1, anomaly(1, True))
    run(worker, source, 2, anomaly(2, True))
    assert len(store.list_incidents()) == 1


def test_same_window_is_never_processed_twice(setup):
    worker, source, store, _ = setup
    run(worker, source, 1, anomaly(1, True))
    run(worker, source, 2, anomaly(2, False))
    assert worker.run_once(now_for(2)) == []  # redemarrage / double appel
    inc = store.list_incidents()[0]
    assert inc.status == "open"  # le compteur n'a pas avance deux fois


def test_missing_result_for_active_incident_goes_unknown(setup):
    worker, source, store, _ = setup
    run(worker, source, 1, anomaly(1, True))
    changes = run(worker, source, 2)  # aucun resultat pour la minute 2
    assert store.list_incidents()[0].status == "unknown"
    assert changes[0][1] == "went_unknown"


def test_partial_result_goes_unknown_never_resolved(setup):
    worker, source, store, _ = setup
    run(worker, source, 1, anomaly(1, True))
    run(worker, source, 2, anomaly(2, None, quality="partial"))
    inc = store.list_incidents()[0]
    assert inc.status == "unknown"
    assert inc.resolved_at is None


def test_three_normal_windows_with_healthy_probe_resolve(setup):
    worker, source, store, _ = setup
    run(worker, source, 1, anomaly(1, True))
    for m in (2, 3, 4):
        run(worker, source, m, anomaly(m, False))
    inc = store.list_incidents()[0]
    assert inc.status == "resolved"
    assert inc.resolved_at == window(4)


def test_unknown_probe_prevents_resolution(setup):
    worker, source, store, probe = setup
    probe["value"] = "unknown"
    run(worker, source, 1, anomaly(1, True))
    for m in (2, 3, 4):
        run(worker, source, m, anomaly(m, False))
    assert store.list_incidents()[0].status == "open"


def test_normal_results_without_incident_create_nothing(setup):
    worker, source, store, _ = setup
    run(worker, source, 1, anomaly(1, False))
    run(worker, source, 2)
    assert store.list_incidents() == []
    assert store.list_events() == []


def test_two_targets_are_independent(setup):
    worker, source, store, _ = setup
    run(worker, source, 1, anomaly(1, True), anomaly(1, False, target="s1.host"))
    incidents = store.list_incidents()
    assert [i.target_id for i in incidents] == ["s3.lab-api"]


def test_history_of_transitions_is_recorded(setup):
    worker, source, store, _ = setup
    run(worker, source, 1, anomaly(1, True))
    run(worker, source, 2)
    for m in (3, 4, 5):
        run(worker, source, m, anomaly(m, False))
    events = [(e.event, e.from_status, e.to_status) for e in store.list_events()]
    assert events[0] == ("opened", "none", "open")
    assert events[1] == ("went_unknown", "open", "unknown")
    assert events[-1] == ("resolved", "unknown", "resolved")


def test_relapse_after_resolution_reopens_same_incident(setup):
    worker, source, store, _ = setup
    run(worker, source, 1, anomaly(1, True))
    for m in (2, 3, 4):
        run(worker, source, m, anomaly(m, False))
    first_id = store.list_incidents()[0].incident_id
    run(worker, source, 6, anomaly(6, True))
    incidents = store.list_incidents()
    assert len(incidents) == 1
    assert incidents[0].incident_id == first_id
    assert incidents[0].status == "open"
    assert incidents[0].reopen_count == 1


def test_default_probe_is_target_aware():
    assert default_probe("s1.host") == "not_applicable"
    assert default_probe("s3.lab-api") == "unknown"


def test_host_incident_recovers_with_default_probe():
    source = FakeSource()
    store = InMemoryIncidentStore()
    worker = IncidentWorker(source, store, ml_wait=timedelta(0))  # sonde par defaut
    run(worker, source, 1, anomaly(1, True, target="s1.host"))
    for m in (2, 3, 4):
        run(worker, source, m, anomaly(m, False, target="s1.host"))
    assert store.list_incidents()[0].status == "resolved"
