import pandas as pd
import pytest

from ml.eval.compare_models import run_joint_comparison
from ml.eval.synthetic_fixture import build_synthetic_fixture
from ml.src.config import load_baseline_config


def configuration():
    return load_baseline_config("ml/configs/baselines.json")


def test_all_methods_compared():
    results = run_joint_comparison(
        build_synthetic_fixture(),
        configuration(),
    )

    assert len(results) == 6

    assert set(results["method"]) == {
        "static",
        "mad",
        "isolation_forest",
    }


def test_identical_evaluation_windows():
    results = run_joint_comparison(
        build_synthetic_fixture(),
        configuration(),
    )

    for partition in ("validation", "test"):
        subset = results[results["partition"] == partition]

        assert (subset["unknown"] == 1).all()
        assert ((subset["tp"] + subset["fn"]) == 24).all()
        assert ((subset["tn"] + subset["fp"]) == 35).all()

        assert all(
            coverage == pytest.approx(59 / 60) for coverage in subset["coverage"]
        )


def test_test_data_does_not_change_thresholds():
    original = build_synthetic_fixture()
    modified = original.copy()

    test_rows = modified["partition"] == "test"

    modified.loc[test_rows, "cpu_pct"] = 99.0
    modified.loc[test_rows, "disk_pct"] = 99.0

    first = run_joint_comparison(
        original,
        configuration(),
    )

    second = run_joint_comparison(
        modified,
        configuration(),
    )

    pd.testing.assert_frame_equal(
        first[first["partition"] == "validation"],
        second[second["partition"] == "validation"],
    )

    assert first["threshold"].tolist() == second["threshold"].tolist()


def test_reject_temporal_overlap():
    data = build_synthetic_fixture()

    validation = data["partition"] == "validation"

    data.loc[validation, "window_end"] = data.loc[
        validation, "window_end"
    ] - pd.Timedelta(hours=2)

    with pytest.raises(ValueError):
        run_joint_comparison(
            data,
            configuration(),
        )
