import pandas as pd

from ml.eval.synthetic_fixture import build_synthetic_fixture


def test_reproducibility():
    first = build_synthetic_fixture(seed=42)
    second = build_synthetic_fixture(seed=42)

    pd.testing.assert_frame_equal(first, second)


def test_dataset_structure():
    data = build_synthetic_fixture()

    assert data.shape == (180, 8)
    assert data["window_end"].is_monotonic_increasing
    assert data["window_end"].is_unique


def test_healthy_training_only():
    data = build_synthetic_fixture()
    train = data[data["partition"] == "train"]

    assert len(train) == 60
    assert train["cpu_label"].sum() == 0
    assert train["disk_label"].sum() == 0
    assert train["quality_ok"].all()


def test_chronological_separation():
    data = build_synthetic_fixture()

    train = data[data["partition"] == "train"]
    validation = data[data["partition"] == "validation"]
    test = data[data["partition"] == "test"]

    assert train["window_end"].max() < validation["window_end"].min()
    assert validation["window_end"].max() < test["window_end"].min()


def test_evaluation_incidents():
    data = build_synthetic_fixture()

    for partition in ("validation", "test"):
        subset = data[data["partition"] == partition]

        assert subset["cpu_label"].sum() == 12
        assert subset["disk_label"].sum() == 12


def test_invalid_observations():
    data = build_synthetic_fixture()
    invalid = data[~data["quality_ok"]]

    assert len(invalid) == 2
    assert invalid["cpu_pct"].isna().all()
    assert invalid["disk_pct"].isna().all()
