"""Selection de la methode ML (review M1 sur PR #39).

Regression : avec plusieurs methodes pour la meme (target_id, type, fenetre),
la decision ne doit JAMAIS dependre de l'ordre d'arrivee des resultats.
"""

from datetime import datetime, timedelta, timezone
from itertools import permutations
from uuid import UUID

import pytest

from aiops_api.models.result import AnalysisResult
from aiops_api.repositories.incident_store import InMemoryIncidentStore
from aiops_api.services.method_selection import DEFAULT_METHOD_PRIORITY, select_signal
from aiops_api.worker.incident_worker import IncidentWorker

T0 = datetime(2026, 12, 18, 10, 0, tzinfo=timezone.utc)
W = T0.strftime("%Y-%m-%dT%H:%M:%SZ")
F = (T0 + timedelta(seconds=300)).strftime("%Y-%m-%dT%H:%M:%SZ")
_counter = iter(range(1, 10_000))


def anomaly(method: str, flag: bool | None, quality: str = "valid", version: str = "v1") -> AnalysisResult:
    return AnalysisResult.model_validate({
        "result_id": f"00000000-0000-4000-8000-{next(_counter):012d}",
        "target_id": "s1.host", "window_end": W, "future_ts": W,
        "kind": "anomaly", "metric": "cpu_pct", "method": method,
        "score": None if flag is None else (0.9 if flag else 0.1),
        "threshold": 0.5, "value": None, "unit": "score", "horizon_s": 0, "eta_s": None,
        "model_version": version, "quality": quality,
        "is_anomaly": flag, "breach_predicted": None,
    })


def forecast(method: str, breach: bool) -> AnalysisResult:
    return AnalysisResult.model_validate({
        "result_id": f"00000000-0000-4000-8000-{next(_counter):012d}",
        "target_id": "s1.host", "window_end": W, "future_ts": F,
        "kind": "forecast", "metric": "disk_pct", "method": method,
        "score": None, "threshold": 90.0, "value": 95.0 if breach else 50.0,
        "unit": "pct", "horizon_s": 300, "eta_s": None,
        "model_version": "v1", "quality": "valid",
        "is_anomaly": None, "breach_predicted": breach,
    })


# --- select_signal (logique pure) -----------------------------------------

def test_priority_list_matches_ml_worker_methods():
    assert DEFAULT_METHOD_PRIORITY == {
        "anomaly": ("isolation_forest", "mad", "static"),
        "forecast": ("linear", "persistence"),
    }


def test_decision_never_depends_on_order():
    rs = [anomaly("static", True), anomaly("mad", False), anomaly("isolation_forest", True)]
    outcomes = {(sig, r.result_id) for p in permutations(rs) for sig, r in [select_signal(p)]}
    assert len(outcomes) == 1


def test_highest_priority_valid_method_wins():
    sig, chosen = select_signal([anomaly("static", True), anomaly("isolation_forest", False)])
    assert sig == "normal" and chosen.method == "isolation_forest"


def test_fallback_when_preferred_method_is_not_valid():
    sig, chosen = select_signal([
        anomaly("isolation_forest", None, quality="missing"),
        anomaly("mad", None, quality="partial"),
        anomaly("static", True),
    ])
    assert sig == "abnormal" and chosen.method == "static"


def test_no_usable_method_is_missing_never_normal():
    sig, chosen = select_signal([
        anomaly("isolation_forest", None, quality="missing"),
        anomaly("static", None, quality="partial"),
    ])
    assert (sig, chosen) == ("missing", None)
    assert select_signal([]) == ("missing", None)


def test_unknown_method_is_ignored():
    assert select_signal([anomaly("magic", True)]) == ("missing", None)
    sig, chosen = select_signal([anomaly("magic", True), anomaly("static", False)])
    assert sig == "normal" and chosen.method == "static"


def test_two_versions_of_same_method_abnormal_wins():
    rs = [anomaly("static", False, version="v1"), anomaly("static", True, version="v2")]
    for p in permutations(rs):
        sig, chosen = select_signal(p)
        assert sig == "abnormal" and chosen.model_version == "v2"


def test_forecast_prefers_linear_over_persistence():
    for p in permutations([forecast("persistence", False), forecast("linear", True)]):
        sig, chosen = select_signal(p)
        assert sig == "abnormal" and chosen.method == "linear"


def test_mixed_kinds_are_rejected():
    with pytest.raises(ValueError):
        select_signal([anomaly("static", True), forecast("linear", True)])


# --- worker : le scenario exact de la review ------------------------------

def run_worker(results: list[AnalysisResult]):
    store = InMemoryIncidentStore()
    worker = IncidentWorker(lambda w: list(results), store, probe=lambda t, w=None: "ok")
    changes = worker.run_once(T0 + timedelta(minutes=1, seconds=5))
    return changes, store


@pytest.mark.parametrize("order", ["abnormal_first", "normal_first"])
def test_review_scenario_same_outcome_in_both_orders(order):
    """Review M1 : 'anormal puis normal' et 'normal puis anormal' -> meme decision."""
    a, n = anomaly("isolation_forest", True), anomaly("static", False)
    changes, store = run_worker([a, n] if order == "abnormal_first" else [n, a])
    assert changes == [(("s1.host", "anomaly:cpu_pct"), "opened")]
    (incident,) = store.list_incidents()
    assert incident.result_id == a.result_id  # le resultat retenu est trace


@pytest.mark.parametrize("order", ["abnormal_first", "normal_first"])
def test_lower_priority_alarm_alone_does_not_open(order):
    a, n = anomaly("static", True), anomaly("isolation_forest", False)
    changes, store = run_worker([a, n] if order == "abnormal_first" else [n, a])
    assert changes == []
    assert store.list_incidents() == []
