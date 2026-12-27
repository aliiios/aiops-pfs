"""Incidents de disponibilite (regle 13, trouves par le test de bout en bout) et sonde stricte.

La sonde Blackbox est simulee par minute : {fenetre: "ok"|"failed"|"unknown"}.
"""

from datetime import datetime, timedelta, timezone

from aiops_api.models.result import AnalysisResult
from aiops_api.repositories.incident_store import InMemoryIncidentStore
from aiops_api.worker.incident_worker import IncidentWorker

T0 = datetime(2026, 12, 24, 10, 0, tzinfo=timezone.utc)
APP, HOST = "s3.lab-api", "s1.host"


def w(m: int) -> datetime:
    return T0 + timedelta(minutes=m)


def result(m: int, target: str = APP, metric: str = "cpu_pct", flag: bool = False) -> AnalysisResult:
    ts = w(m).strftime("%Y-%m-%dT%H:%M:%SZ")
    return AnalysisResult.model_validate({
        "result_id": f"00000000-0000-4000-8000-{abs(hash((m, target, metric))) % 10**12:012d}",
        "target_id": target, "window_end": ts, "future_ts": ts, "kind": "anomaly",
        "metric": metric, "method": "static", "score": 95.0 if flag else 20.0, "threshold": 80.0,
        "value": None, "unit": "pct", "horizon_s": 0, "eta_s": None, "model_version": "v1",
        "quality": "valid", "is_anomaly": flag, "breach_predicted": None,
    })


class Probe:
    """Sonde simulee : etat par minute, et compte les appels par (cible, minute)."""

    def __init__(self, states: dict[int, str], default: str = "ok") -> None:
        self.states, self.default, self.calls = states, default, []

    def __call__(self, target: str, window: datetime | None = None) -> str:
        self.calls.append((target, window))
        if target.endswith(".host"):
            return "not_applicable"
        return self.states.get(int((window - T0).total_seconds() // 60), self.default)


def make(probe: Probe, store=None, **kw) -> tuple[IncidentWorker, InMemoryIncidentStore]:
    store = store or InMemoryIncidentStore()
    results = [result(m, t) for m in range(-5, 40) for t in (APP, HOST)]
    worker = IncidentWorker(lambda win: [r for r in results if r.window_end == win], store,
                            probe=probe, ml_wait=timedelta(0), **kw)
    return worker, store


def run(worker, minutes) -> list:
    events = []
    for m in minutes:
        events += [(m, key, ev) for key, ev in worker.run_once(w(m) + timedelta(seconds=40))]
    return events


def availability(store):
    return [i for i in store.list_incidents() if i.type == "availability"]


def test_three_failed_minutes_open_an_availability_incident():
    worker, store = make(Probe({2: "failed", 3: "failed", 4: "failed"}))
    events = run(worker, range(0, 6))
    opened = [(m, ev) for m, key, ev in events if key == (APP, "availability") and ev == "opened"]
    assert opened == [(4, "opened")]
    (incident,) = availability(store)
    assert incident.opened_at == w(4) and incident.status == "open"


def test_two_failed_minutes_open_nothing():
    worker, store = make(Probe({2: "failed", 3: "failed"}))
    run(worker, range(0, 8))
    assert availability(store) == []


def test_recovery_needs_three_healthy_minutes():
    worker, store = make(Probe({2: "failed", 3: "failed", 4: "failed", 5: "failed", 7: "failed"}))
    run(worker, range(0, 12))
    (incident,) = availability(store)
    # sain a 6 ; KO a 7 (serie cassee) ; sain 8, 9, 10 -> resolu a 10
    assert incident.status == "resolved" and incident.resolved_at == w(10)


def test_unknown_probe_never_opens_and_never_resolves():
    worker, store = make(Probe({m: "unknown" for m in range(0, 10)}))
    run(worker, range(0, 10))
    assert availability(store) == []
    worker, store = make(Probe({2: "failed", 3: "failed", 4: "failed",
                                5: "unknown", 6: "unknown", 7: "unknown", 8: "unknown"}))
    run(worker, range(0, 9))
    (incident,) = availability(store)
    assert incident.status == "unknown" and incident.resolved_at is None


def test_hosts_never_get_availability_incidents_nor_http_probes():
    probe = Probe({m: "failed" for m in range(0, 10)})
    worker, store = make(probe)
    run(worker, range(0, 10))
    assert {i.target_id for i in availability(store)} == {APP}
    assert all(t == APP for t, _ in probe.calls if t != HOST)


def test_restart_after_two_failures_still_opens_on_the_third():
    """La sonde est demandee pour l'instant de chaque minute : rien a sauvegarder."""
    probe = Probe({2: "failed", 3: "failed", 4: "failed"})
    store = InMemoryIncidentStore()
    first, _ = make(probe, store)
    run(first, range(0, 4))
    second, _ = make(probe, store)                     # redemarrage : cache perdu
    events = run(second, [4, 5])
    assert (4, (APP, "availability"), "opened") in events


def test_relapse_during_cooldown_reopens_the_same_incident():
    # ouvert a 4, resolu a 7 (sain 5, 6, 7), nouvelle panne de 3 minutes 9-11 (< cooldown 10 min)
    worker, store = make(Probe({2: "failed", 3: "failed", 4: "failed",
                                9: "failed", 10: "failed", 11: "failed"}))
    run(worker, range(0, 12))
    (incident,) = availability(store)
    assert incident.status == "open" and incident.reopen_count == 1


def test_single_failed_minute_after_resolution_does_not_reopen():
    """Debounce aussi apres resolution : un echec isole ne fait pas clignoter l'incident."""
    worker, store = make(Probe({2: "failed", 3: "failed", 4: "failed", 9: "failed"}))
    run(worker, range(0, 12))
    (incident,) = availability(store)
    assert incident.status == "resolved" and incident.reopen_count == 0


def test_probe_is_asked_once_per_target_and_minute_even_with_many_incident_types():
    probe = Probe({})
    store = InMemoryIncidentStore()
    results = [result(m, APP, metric) for m in range(0, 5) for metric in ("cpu_pct", "ram_pct", "latency_ms")]
    worker = IncidentWorker(lambda win: [r for r in results if r.window_end == win], store,
                            probe=probe, ml_wait=timedelta(0))
    run(worker, range(0, 5))
    app_calls = [c for c in probe.calls if c[0] == APP]
    assert len(app_calls) == len(set(app_calls)) == 5


def test_without_prometheus_no_availability_incident_is_ever_opened():
    from aiops_api.worker.incident_worker import default_probe
    store = InMemoryIncidentStore()
    results = [result(m) for m in range(0, 10)]
    worker = IncidentWorker(lambda win: [r for r in results if r.window_end == win], store,
                            probe=default_probe, ml_wait=timedelta(0))
    run(worker, range(0, 10))
    assert availability(store) == []


def test_cpu_incident_waits_for_a_healthy_probe_streak():
    """Decision M4 (regle stricte) : un incident CPU ne se resout pas pendant une panne HTTP."""
    store = InMemoryIncidentStore()
    results = [result(m, APP, flag=(m == 1)) for m in range(0, 12)]
    probe = Probe({3: "failed", 4: "failed"})
    worker = IncidentWorker(lambda win: [r for r in results if r.window_end == win], store,
                            probe=probe, ml_wait=timedelta(0))
    run(worker, range(0, 12))
    (cpu,) = [i for i in store.list_incidents() if i.type == "anomaly:cpu_pct"]
    # normal + sonde saine a 2 ; sonde KO a 3 et 4 (serie remise a zero) ; saine 5, 6, 7 -> resolu a 7
    # (ancienne regle : resolu a 5, des la premiere sonde saine apres 3 fenetres normales)
    assert cpu.resolved_at == w(7)


# --- review M1 sur #64 : surveiller les applications CONFIGUREES, independamment du ML ---------

def ml_until(last_minute: int):
    """Le ML a ecrit jusqu'a last_minute puis s'est arrete (panne du ML)."""
    results = [result(m, t) for m in range(-5, last_minute + 1) for t in (APP, HOST)]
    return lambda win: [r for r in results if r.window_end == win]


def test_restart_during_ml_outage_still_detects_application_down():
    """Scenario de M1 : le ML s'arrete, le worker redemarre, puis l'application tombe.
    Avant : apres le redemarrage le worker ne connaissait plus l'application (apprise seulement
    par les resultats ML) -> aucune surveillance. Maintenant : liste issue de la configuration."""
    store = InMemoryIncidentStore()
    first = IncidentWorker(ml_until(4), store, probe=Probe({}), ml_wait=timedelta(minutes=3),
                           app_target_sources=[lambda: {APP}])
    run(first, range(0, 5))                                  # tout va bien, puis le ML s'arrete
    assert availability(store) == []

    restarted = IncidentWorker(ml_until(4), store,           # nouveau processus, meme base
                               probe=Probe({m: "failed" for m in range(8, 40)}),
                               ml_wait=timedelta(minutes=3), app_target_sources=[lambda: {APP}])
    events = run(restarted, range(5, 20))
    opened = [(m, ev) for m, key, ev in events if key == (APP, "availability") and ev == "opened"]
    assert opened == [(13, "opened")]  # fenetre 10 (3e minute en echec), jugee apres l'attente du ML
    (incident,) = availability(store)
    assert incident.opened_at == w(10) and incident.status == "open"


def test_a_failing_source_does_not_stop_monitoring():
    def broken():
        raise OSError("prometheus unreachable")
    worker, store = make(Probe({2: "failed", 3: "failed", 4: "failed"}),
                         app_target_sources=[broken, lambda: {APP}])
    worker.fetch_results = lambda win: []                    # aucun resultat ML du tout
    run(worker, range(0, 6))
    assert [i.status for i in availability(store)] == ["open"]


def test_if_every_source_fails_the_last_known_list_is_kept():
    calls = {"n": 0}

    def flaky():
        calls["n"] += 1
        if calls["n"] > 1:
            raise OSError("down")
        return {APP}
    worker, _ = make(Probe({}), app_target_sources=[flaky])
    worker.refresh_app_targets()
    worker.refresh_app_targets()
    assert worker._configured_apps == {APP}


def test_hosts_and_empty_ids_from_sources_are_ignored():
    worker, _ = make(Probe({}), app_target_sources=[lambda: {HOST, "", APP}])
    worker.refresh_app_targets()
    assert worker._configured_apps == {APP}
