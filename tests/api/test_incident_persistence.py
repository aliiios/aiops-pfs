"""Reprise apres redemarrage et transaction par fenetre (stockage en memoire).

Les memes scenarios sont rejoues contre PostgreSQL dans test_postgres.py.
"""

from datetime import datetime, timedelta, timezone

import pytest

from aiops_api.models.result import AnalysisResult
from aiops_api.repositories.incident_store import InMemoryIncidentStore
from aiops_api.worker.incident_worker import IncidentWorker

T0 = datetime(2026, 12, 18, 10, 0, tzinfo=timezone.utc)


def window(m: int) -> datetime:
    return T0 + timedelta(minutes=m)


def now_for(m: int) -> datetime:
    return window(m) + timedelta(minutes=1, seconds=5)


def anomaly(m: int, flag: bool, target: str = "s1.host") -> AnalysisResult:
    w = window(m).strftime("%Y-%m-%dT%H:%M:%SZ")
    return AnalysisResult.model_validate({
        "result_id": f"00000000-0000-4000-8000-{m:012d}",
        "target_id": target, "window_end": w, "future_ts": w,
        "kind": "anomaly", "metric": "cpu_pct", "method": "isolation_forest",
        "score": 0.9 if flag else 0.1, "threshold": 0.5, "value": None,
        "unit": "score", "horizon_s": 0, "eta_s": None, "model_version": "if-v1",
        "quality": "valid", "is_anomaly": flag, "breach_predicted": None,
    })


class Source:
    def __init__(self) -> None:
        self.results: list[AnalysisResult] = []

    def __call__(self, w: datetime) -> list[AnalysisResult]:
        return [r for r in self.results if r.window_end == w]


@pytest.fixture
def env():
    return Source(), InMemoryIncidentStore()


def new_worker(source, store, probe=lambda t: "ok"):
    return IncidentWorker(source, store, probe=probe)


def test_restart_keeps_the_normal_streak(env):
    source, store = env
    source.results += [anomaly(0, True), anomaly(1, False)]
    w1 = new_worker(source, store)
    w1.run_once(now_for(0))
    w1.run_once(now_for(1))

    # "Redemarrage" : nouveau worker, meme stockage
    source.results += [anomaly(2, False), anomaly(3, False)]
    w2 = new_worker(source, store)
    assert w2.run_once(now_for(2)) == [(("s1.host", "anomaly:cpu_pct"), "updated")]
    assert w2.run_once(now_for(3)) == [(("s1.host", "anomaly:cpu_pct"), "resolved")]
    (incident,) = store.list_incidents()
    assert incident.status == "resolved"


def test_restart_never_replays_a_processed_window(env):
    source, store = env
    source.results += [anomaly(0, True)]
    new_worker(source, store).run_once(now_for(0))
    events_before = store.list_events()

    w2 = new_worker(source, store)
    assert w2.run_once(now_for(0)) == []
    assert store.list_events() == events_before
    assert w2.last_processed_window == window(0)


def test_restart_then_relapse_reopens_the_same_incident(env):
    source, store = env
    source.results += [anomaly(0, True)] + [anomaly(m, False) for m in (1, 2, 3)]
    w1 = new_worker(source, store)
    for m in range(4):
        w1.run_once(now_for(m))
    (resolved,) = store.list_incidents()
    assert resolved.status == "resolved"

    source.results += [anomaly(5, True)]
    w2 = new_worker(source, store)
    assert w2.run_once(now_for(5)) == [(("s1.host", "anomaly:cpu_pct"), "reopened")]
    (incident,) = store.list_incidents()
    assert incident.incident_id == resolved.incident_id
    assert incident.reopen_count == 1


def test_failure_writes_nothing_and_next_window_still_works(env):
    source, store = env
    source.results += [anomaly(0, True, "s1.host"), anomaly(0, True, "s2.host")]

    def broken_probe(target_id: str):
        if target_id == "s2.host":
            raise RuntimeError("probe crashed")
        return "ok"

    w = new_worker(source, store, probe=broken_probe)
    with pytest.raises(RuntimeError):
        w.run_once(now_for(0))
    assert store.list_incidents() == []          # s1 n'a PAS ete ecrit a moitie
    assert store.list_events() == []
    assert store.get_cursor() is None

    w.probe = lambda t: "ok"
    w.run_once(now_for(0))                        # meme fenetre, retentee
    assert {i.target_id for i in store.list_incidents()} == {"s1.host", "s2.host"}
    assert store.get_cursor() == window(0)
