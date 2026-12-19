import pandas as pd

from ml.eval.synthetic_fixture import build_synthetic_fixture
from ml.src.isolation_forest import fit_isolation_forest

FEATURES = ("cpu_pct", "disk_pct")


def select_healthy_training(data: pd.DataFrame) -> pd.DataFrame:
    """Select only healthy, valid training windows."""
    healthy = data[
        (data["partition"] == "train")
        & data["quality_ok"]
        & (data["cpu_label"] == 0)
        & (data["disk_label"] == 0)
    ]

    return healthy.loc[:, list(FEATURES)]


def fit_fixture_model(data: pd.DataFrame, seed: int = 42):
    healthy = select_healthy_training(data)

    return fit_isolation_forest(
        healthy,
        random_seed=seed,
    )


def main():
    data = build_synthetic_fixture(seed=42)

    healthy = select_healthy_training(data)
    model = fit_fixture_model(data)

    examples = pd.DataFrame(
        {
            "cpu_pct": [25.0, 65.0, 95.0, 25.0],
            "disk_pct": [45.0, 45.0, 45.0, 95.0],
        }
    )

    examples["anomaly_score"] = model.score_windows(
        examples,
        quality_ok=[True] * len(examples),
    )

    print("SYNTHETIC ISOLATION FOREST")
    print("Healthy training samples:", len(healthy))
    print("Features:", model.feature_names)
    print(examples.to_string(index=False))


if __name__ == "__main__":
    main()
