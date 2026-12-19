import numpy as np
import pandas as pd

from ml.src.config import load_baseline_config


def build_synthetic_fixture(seed: int = 42) -> pd.DataFrame:
    """Generate independent chronological test runs."""
    rng = np.random.default_rng(seed)
    frames = []

    partitions = ("train", "validation", "test")

    for run_number, partition in enumerate(partitions):
        size = 60

        start = pd.Timestamp("2026-01-01T00:00:00Z") + pd.Timedelta(
            hours=2 * run_number
        )

        cpu = np.clip(rng.normal(25, 3, size), 0, 100)
        disk = np.clip(rng.normal(45, 2, size), 0, 100)

        cpu_labels = np.zeros(size, dtype=int)
        disk_labels = np.zeros(size, dtype=int)
        quality = np.ones(size, dtype=bool)

        if partition != "train":
            cpu[10:16] += 35
            cpu[20:26] += 65
            cpu_labels[10:16] = 1
            cpu_labels[20:26] = 1

            disk[35:47] += 45
            disk_labels[35:47] = 1

            quality[55] = False
            cpu[55] = np.nan
            disk[55] = np.nan

        frame = pd.DataFrame(
            {
                "window_end": pd.date_range(
                    start=start,
                    periods=size,
                    freq="60s",
                ),
                "run_id": f"synthetic-{partition}",
                "partition": partition,
                "cpu_pct": np.clip(cpu, 0, 100),
                "disk_pct": np.clip(disk, 0, 100),
                "cpu_label": cpu_labels,
                "disk_label": disk_labels,
                "quality_ok": quality,
            }
        )

        frames.append(frame)

    return pd.concat(frames, ignore_index=True)


if __name__ == "__main__":
    config = load_baseline_config("ml/configs/baselines.json")
    dataset = build_synthetic_fixture(config.random_seed)

    print("SYNTHETIC DEVELOPMENT FIXTURE")
    print("Shape:", dataset.shape)
    print("\nFirst five observations:")
    print(dataset.head().to_string(index=False))

    print("\nPartition sizes:")
    print(dataset.groupby("partition", sort=False).size())

    print("\nHealthy training statistics:")
    train = dataset[dataset["partition"] == "train"]
    print(train[["cpu_pct", "disk_pct"]].describe())
