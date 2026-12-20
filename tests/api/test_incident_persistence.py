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


def new_worker(source, store, probe=lambda t, w=None: "ok"):
    return IncidentWorker(source, store, probe=probe, ml_wait=timedelta(0))  # ml_wait=0 : simule un ML arrete depuis longtemps (fenetre sans resultat = missing)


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

    def broken_probe(target_id: str, window=None):
        if target_id == "s2.host":
            raise RuntimeError("probe crashed")
        return "ok"

    w = new_worker(source, store, probe=broken_probe)
    with pytest.raises(RuntimeError):
        w.run_once(now_for(0))
    assert store.list_incidents() == []          # s1 n'a PAS ete ecrit a moitie
    assert store.list_events() == []
    assert store.get_cursor() is None

    w.probe = lambda t, w=None: "ok"
    w.run_once(now_for(0))                        # meme fenetre, retentee
    assert {i.target_id for i in store.list_incidents()} == {"s1.host", "s2.host"}
    assert store.get_cursor() == window(0)


# --- review M1 sur #48 : erreur pendant restore() + rattrapage des fenetres ----

class FlakyStore(InMemoryIncidentStore):
    """Stockage dont le rechargement echoue un certain nombre de fois."""

    def __init__(self, failures: int) -> None:
        super().__init__()
        self.failures = failures
        self.rollbacks = 0

    def get_cursor(self):
        if self.failures > 0:
            self.failures -= 1
            raise ConnectionError("database down during restore")
        return super().get_cursor()

    def rollback(self) -> None:
        self.rollbacks += 1
        super().rollback()


def test_failure_during_restore_rolls_back_and_retries():
    source = Source()
    source.results += [anomaly(0, True)]
    store = FlakyStore(failures=1)
    w = new_worker(source, store)

    with pytest.raises(ConnectionError):
        w.run_once(now_for(0))
    assert store.rollbacks == 1                  # rollback appele (bug signale par M1)
    assert store.list_incidents() == []

    # Base revenue : le tour suivant recharge puis traite normalement
    assert w.run_once(now_for(0)) == [(("s1.host", "anomaly:cpu_pct"), "opened")]


def test_missed_windows_are_caught_up_in_order():
    """Une anomalie survenue pendant une panne du worker n'est pas perdue."""
    source = Source()
    source.results += [anomaly(0, False), anomaly(1, True), anomaly(2, False)]
    store = InMemoryIncidentStore()
    w = new_worker(source, store)
    w.run_once(now_for(0))                       # fenetre 0 traitee

    # Le worker "dort" pendant les fenetres 1 et 2, puis repart a la fenetre 3
    source.results += [anomaly(3, False)]
    changes = w.run_once(now_for(3))
    assert changes[0] == (("s1.host", "anomaly:cpu_pct"), "opened")   # fenetre 1 : rattrapee
    assert w.last_processed_window == window(3)
    events = [(e.ts, e.event) for e in store.list_events()]
    assert events[0] == (window(1), "opened")
    assert store.get_cursor() == window(3)


def test_catch_up_is_bounded_and_never_advances_recovery():
    source = Source()
    source.results += [anomaly(0, True)] + [anomaly(m, False) for m in range(40, 43)]
    store = InMemoryIncidentStore()
    w = IncidentWorker(source, store, probe=lambda t, w=None: "ok", max_catchup_windows=3, ml_wait=timedelta(0))
    w.run_once(now_for(0))
    w.run_once(now_for(42))                      # 41 fenetres manquees, 3 rattrapees max
    assert w.skipped_windows == 39
    (incident,) = store.list_incidents()
    assert incident.status == "resolved"         # 40, 41, 42 : 3 normales consecutives
    assert store.get_cursor() == window(42)


def test_failure_in_the_middle_of_catch_up_keeps_committed_windows():
    source = Source()
    source.results += [anomaly(0, False), anomaly(1, True), anomaly(2, True, "s2.host")]
    store = InMemoryIncidentStore()
    w = new_worker(source, store)
    w.run_once(now_for(0))

    def probe(target_id: str, window=None):
        if target_id == "s2.host":
            raise RuntimeError("probe crashed")
        return "ok"

    w.probe = probe
    with pytest.raises(RuntimeError):
        w.run_once(now_for(2))
    assert store.get_cursor() == window(1)       # fenetre 1 validee, 2 non
    assert [i.target_id for i in store.list_incidents()] == ["s1.host"]

    w.probe = lambda t, w=None: "ok"
    w.run_once(now_for(2))                       # la fenetre 2 est reprise
    assert store.get_cursor() == window(2)
    assert {i.target_id for i in store.list_incidents()} == {"s1.host", "s2.host"}


def test_first_start_without_cursor_processes_only_latest_window():
    source = Source()
    source.results += [anomaly(0, True), anomaly(5, True)]
    store = InMemoryIncidentStore()
    w = new_worker(source, store)
    assert w.pending_windows(now_for(5)) == [window(5)]


# --- auto-relecture : ML en retard + un seul worker ----------------------------

def test_worker_waits_for_late_ml_instead_of_judging_missing():
    """ML en retard (> 10 s) : la fenetre est attendue, pas jugee 'missing' trop tot."""
    source = Source()
    source.results += [anomaly(0, True)]
    store = InMemoryIncidentStore()
    w = IncidentWorker(source, store, probe=lambda t, w=None: "ok")      # ml_wait par defaut : 3 min
    w.run_once(now_for(0))                                                # incident ouvert

    assert w.run_once(now_for(1)) == []                                   # fenetre 1 pas encore ecrite
    assert w.last_processed_window == window(0)                           # on attend
    (incident,) = store.list_incidents()
    assert incident.status == "open"                                      # PAS passe en unknown

    source.results += [anomaly(1, True)]                                  # le ML ecrit enfin
    w.run_once(now_for(1) + timedelta(seconds=20))
    assert w.last_processed_window == window(1)
    assert store.list_incidents()[0].status == "open"


def test_late_ml_anomaly_is_not_missed():
    source = Source()
    source.results += [anomaly(0, False)]
    store = InMemoryIncidentStore()
    w = IncidentWorker(source, store, probe=lambda t, w=None: "ok")
    w.run_once(now_for(0))
    w.run_once(now_for(1))                                                # rien encore
    source.results += [anomaly(1, True)]                                  # anomalie ecrite en retard
    assert w.run_once(now_for(2)) == [(("s1.host", "anomaly:cpu_pct"), "opened")]


def test_ml_stopped_window_becomes_missing_after_wait():
    source = Source()
    source.results += [anomaly(0, True)]
    store = InMemoryIncidentStore()
    w = IncidentWorker(source, store, probe=lambda t, w=None: "ok", ml_wait=timedelta(minutes=3))
    w.run_once(now_for(0))
    w.run_once(window(1) + timedelta(minutes=2))                          # encore dans le delai
    assert store.list_incidents()[0].status == "open"
    w.run_once(window(1) + timedelta(minutes=3, seconds=1))               # delai depasse : ML arrete
    assert w.last_processed_window >= window(1)
    assert store.list_incidents()[0].status == "unknown"                  # jamais "gueri"


class LockedStore(InMemoryIncidentStore):
    def acquire_lock(self) -> None:
        from aiops_api.repositories.incident_store import WorkerLockError
        raise WorkerLockError("another incident worker holds the lock")


def test_second_worker_without_lock_writes_nothing():
    from aiops_api.repositories.incident_store import WorkerLockError
    source = Source()
    source.results += [anomaly(0, True)]
    store = LockedStore()
    w = new_worker(source, store)
    with pytest.raises(WorkerLockError):
        w.run_once(now_for(0))
    assert store.list_incidents() == [] and store.get_cursor() is None


# --- review M1 sur #48 : premier demarrage + ML en retard -------------------------

def test_first_start_with_late_ml_keeps_the_first_window():
    """Scenario exact de M1 : pas de curseur, le 1er resultat ML arrive en retard."""
    source = Source()
    store = InMemoryIncidentStore()
    w = IncidentWorker(source, store, probe=lambda t, w=None: "ok")      # ml_wait par defaut : 3 min

    assert w.run_once(now_for(0)) == []                                   # fenetre 0 pas encore ecrite
    assert w.last_processed_window is None

    source.results += [anomaly(0, True)]                                  # le ML ecrit la fenetre 0 en retard
    changes = w.run_once(now_for(1))                                      # la "derniere fenetre" est maintenant 1
    assert changes == [(("s1.host", "anomaly:cpu_pct"), "opened")]        # la fenetre 0 n'est PAS perdue
    assert store.list_events()[0].ts == window(0)
    assert w.last_processed_window == window(0)                           # la fenetre 1 attend son tour


def test_first_window_never_written_is_released_after_the_ml_deadline():
    source = Source()
    store = InMemoryIncidentStore()
    w = IncidentWorker(source, store, probe=lambda t, w=None: "ok", ml_wait=timedelta(minutes=3))
    w.run_once(now_for(0))
    w.run_once(window(0) + timedelta(minutes=2))
    assert w.last_processed_window is None                                # encore dans le delai
    source.results += [anomaly(m, True) for m in (1, 2, 3)]
    w.run_once(window(0) + timedelta(minutes=3, seconds=50))              # delai de la fenetre 0 depasse
    assert w.last_processed_window == window(3)                           # 0 = missing, puis 1..3 traitees
    (incident,) = store.list_incidents()
    assert incident.opened_at == window(1)


# --- review M1 sur #48 : rechute historique rattrapee apres une longue panne --------

def test_relapse_during_catch_up_reopens_incident_resolved_before_long_downtime():
    """Incident resolu a W3, worker arrete 30 min, rechute a W4 rattrapee au redemarrage."""
    source = Source()
    source.results += [anomaly(0, True)] + [anomaly(m, False) for m in (1, 2, 3)]
    store = InMemoryIncidentStore()
    w1 = new_worker(source, store)
    for m in range(4):
        w1.run_once(now_for(m))
    (resolved,) = store.list_incidents()
    assert resolved.status == "resolved" and resolved.resolved_at == window(3)

    source.results += [anomaly(4, True)] + [anomaly(m, True) for m in range(5, 34)]
    w2 = IncidentWorker(source, store, probe=lambda t, w=None: "ok")   # redemarrage 30 min plus tard
    changes = w2.run_once(now_for(33))
    assert changes[0] == (("s1.host", "anomaly:cpu_pct"), "reopened")  # PAS "opened"
    (incident,) = store.list_incidents()
    assert incident.incident_id == resolved.incident_id
    assert incident.reopen_count == 1


def test_relapse_after_cooldown_during_catch_up_is_a_new_episode():
    """Garde-fou inverse : la rechute 15 min apres la resolution reste un nouvel episode."""
    source = Source()
    source.results += [anomaly(0, True)] + [anomaly(m, False) for m in (1, 2, 3)]
    store = InMemoryIncidentStore()
    w1 = new_worker(source, store)
    for m in range(4):
        w1.run_once(now_for(m))
    source.results += [anomaly(m, False) for m in range(4, 18)] + [anomaly(m, True) for m in range(18, 34)]
    w2 = IncidentWorker(source, store, probe=lambda t, w=None: "ok")
    w2.run_once(now_for(33))
    assert sorted(i.status for i in store.list_incidents()) == ["open", "resolved"]
