import pandas as pd
import pytest

from ml.eval.compare_baselines import run_comparison
from ml.eval.synthetic_fixture import build_synthetic_fixture
from ml.src.config import load_baseline_config


def test_comparison_uses_identical_windows():
    config = load_baseline_config("ml/configs/baselines.json")
    data = build_synthetic_fixture(config.random_seed)

    report = run_comparison(data, config)

    assert len(report) == 8
    assert report["unknown"].eq(1).all()

    evaluated = report["tp"] + report["tn"] + report["fp"] + report["fn"]

    assert evaluated.eq(59).all()


def test_changes_to_test_data_do_not_change_calibration():
    config = load_baseline_config("ml/configs/baselines.json")
    data = build_synthetic_fixture(config.random_seed)

    original = run_comparison(data, config)

    modified = data.copy()
    test_mask = modified["partition"] == "test"

    modified.loc[test_mask & modified["quality_ok"], "cpu_pct"] = 100.0

    changed = run_comparison(modified, config)

    pd.testing.assert_frame_equal(
        original[original["partition"] == "validation"],
        changed[changed["partition"] == "validation"],
    )

    assert original["threshold"].tolist() == changed["threshold"].tolist()


def test_reject_overlapping_partitions():
    config = load_baseline_config("ml/configs/baselines.json")
    data = build_synthetic_fixture(config.random_seed)

    test_mask = data["partition"] == "test"

    data.loc[test_mask, "window_end"] = data.loc[
        test_mask, "window_end"
    ] - pd.Timedelta(hours=4)

    with pytest.raises(ValueError):
        run_comparison(data, config)
