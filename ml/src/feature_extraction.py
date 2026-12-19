from dataclasses import dataclass

from ml.src.input_validation import FeatureWindow

FEATURE_NAMES = {
    "host": (
        "cpu_pct",
        "ram_pct",
        "disk_pct",
        "net_rx_Bps",
        "net_tx_Bps",
        "net_err_ps",
    ),
    "lab_api": (
        "cpu_pct",
        "ram_pct",
        "latency_ms",
        "err_pct",
        "availability",
    ),
}


@dataclass(frozen=True)
class FeatureVector:
    profile: str
    names: tuple[str, ...]
    values: tuple[float, ...]


def feature_names_for_profile(
    profile: str,
) -> tuple[str, ...]:
    """Return the ordered features for a target profile."""
    try:
        return FEATURE_NAMES[profile]
    except KeyError as exc:
        raise ValueError("Unknown feature profile") from exc


def extract_feature_vector(
    window: FeatureWindow,
) -> FeatureVector | None:
    """Extract model inputs from a validated feature window."""
    if window.quality != "valid":
        return None

    names = feature_names_for_profile(window.profile)
    values = []

    for name in names:
        value = window.metrics[name]

        if value is None:
            raise ValueError(f"Missing feature in valid window: {name}")

        values.append(float(value))

    return FeatureVector(
        profile=window.profile,
        names=names,
        values=tuple(values),
    )
