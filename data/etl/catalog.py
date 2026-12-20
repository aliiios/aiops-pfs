"""Load and validate the AIOps v1 metric catalog."""

from dataclasses import dataclass
from pathlib import Path

import yaml


DEFAULT_CATALOG = (
    Path(__file__).resolve().parents[2]
    / "contracts"
    / "metric.yml"
)


class CatalogError(ValueError):
    """Raised when the metric catalog is invalid."""


@dataclass(frozen=True)
class AggregationConfig:
    window_s: int
    step_s: int
    timezone: str
    grace_period_s: int
    expected_samples: int
    minimum_samples: int


@dataclass(frozen=True)
class MetricSpec:
    prometheus_name: str
    unit: str
    aggregation: str
    bounds: tuple[float, float] | None
    allowed_values: tuple[float, ...] | None
    mountpoint: str | None


@dataclass(frozen=True)
class MetricProfile:
    required_metrics: tuple[str, ...]
    not_applicable: tuple[str, ...]


@dataclass(frozen=True)
class TargetSpec:
    target_id: str
    host_id: str
    hostname: str
    kind: str
    env: str
    metric_profile: str
    service_id: str | None
    private_ip: str | None
    interface: str | None
    port: int | None


@dataclass(frozen=True)
class Catalog:
    schema_version: int
    aggregation: AggregationConfig
    metrics: dict[str, MetricSpec]
    profiles: dict[str, MetricProfile]
    targets: dict[str, TargetSpec]

    def required_metrics_for(
        self, target_id: str
    ) -> tuple[str, ...]:

        target = self.targets[target_id]

        return self.profiles[
            target.metric_profile
        ].required_metrics


def load_catalog(
    path: str | Path = DEFAULT_CATALOG,
) -> Catalog:
    """Read and validate the metric catalog YAML file."""

    try:
        with Path(path).open(
            encoding="utf-8"
        ) as file:
            raw = yaml.safe_load(file)

    except (OSError, yaml.YAMLError) as exc:
        raise CatalogError(
            f"Cannot load metric catalog: {path}"
        ) from exc

    if not isinstance(raw, dict):
        raise CatalogError("Invalid catalog structure")

    try:
        return _parse_catalog(raw)

    except (KeyError, TypeError) as exc:
        raise CatalogError(
            f"Invalid catalog field: {exc}"
        ) from exc


def _parse_catalog(raw: dict) -> Catalog:

    version = raw["schema_version"]

    if type(version) is not int or version != 1:
        raise CatalogError(
            "Unsupported catalog schema version"
        )

    # Aggregation configuration

    aggregation = AggregationConfig(
        **raw["aggregation"]
    )

    expected_config = AggregationConfig(
        window_s=60,
        step_s=60,
        timezone="UTC",
        grace_period_s=15,
        expected_samples=4,
        minimum_samples=3,
    )

    if aggregation != expected_config:
        raise CatalogError(
            "Unsupported v1 aggregation configuration"
        )

    prometheus = raw["prometheus"]

    if (
        prometheus["scrape_interval_s"] != 15
        or prometheus["evaluation_interval_s"] != 15
        or prometheus["endpoint"] != "/api/v1/query_range"
    ):
        raise CatalogError(
            "Unsupported v1 Prometheus configuration"
        )

    # Metric definitions

    metrics = {}

    for name, definition in raw["metrics"].items():

        method = definition.get(
            "aggregation", "average"
        )

        if method not in {"average", "minimum"}:
            raise CatalogError(
                f"Unsupported aggregation: {name}"
            )

        bounds = definition.get("range")
        allowed_values = definition.get("values")

        if bounds is not None:
            if len(bounds) != 2 or bounds[0] > bounds[1]:
                raise CatalogError(
                    f"Invalid metric range: {name}"
                )

        metrics[name] = MetricSpec(
            prometheus_name=definition["prometheus_name"],
            unit=definition["unit"],
            aggregation=method,
            bounds=(
                tuple(bounds)
                if bounds is not None
                else None
            ),
            allowed_values=(
                tuple(allowed_values)
                if allowed_values is not None
                else None
            ),
            mountpoint=definition.get("mountpoint"),
        )

    if not metrics:
        raise CatalogError("No metric definitions")

    # Metric profiles

    profiles = {}

    for name, definition in raw["metric_profiles"].items():

        required = tuple(
            definition["required_metrics"]
        )

        not_applicable = tuple(
            definition["not_applicable"]
        )

        required_set = set(required)
        excluded_set = set(not_applicable)

        if not required:
            raise CatalogError(
                f"Empty metric profile: {name}"
            )

        if (
            len(required_set) != len(required)
            or len(excluded_set) != len(not_applicable)
        ):
            raise CatalogError(
                f"Duplicate metric in profile: {name}"
            )

        if required_set & excluded_set:
            raise CatalogError(
                f"Overlapping metrics in profile: {name}"
            )

        if required_set | excluded_set != set(metrics):
            raise CatalogError(
                f"Invalid metric profile: {name}"
            )

        profiles[name] = MetricProfile(
            required_metrics=required,
            not_applicable=not_applicable,
        )

    # Monitored targets

    targets = {}

    for definition in raw["targets"]:

        target = TargetSpec(
            target_id=definition["target_id"],
            host_id=definition["host_id"],
            hostname=definition["hostname"],
            kind=definition["kind"],
            env=definition["env"],
            metric_profile=definition["metric_profile"],
            service_id=definition.get("service_id"),
            private_ip=definition.get("private_ip"),
            interface=definition.get("interface"),
            port=definition.get("port"),
        )

        if target.target_id in targets:
            raise CatalogError(
                f"Duplicate target: {target.target_id}"
            )

        if target.metric_profile not in profiles:
            raise CatalogError(
                f"Unknown profile: {target.metric_profile}"
            )

        if target.kind not in {
            "host", "container", "service"
        }:
            raise CatalogError(
                f"Invalid target kind: {target.kind}"
            )

        targets[target.target_id] = target

    if not targets:
        raise CatalogError("No monitored targets")

    return Catalog(
        schema_version=version,
        aggregation=aggregation,
        metrics=metrics,
        profiles=profiles,
        targets=targets,
    )
