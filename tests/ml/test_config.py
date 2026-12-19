import json
from dataclasses import FrozenInstanceError
from pathlib import Path

import pytest

from ml.src.baselines import threshold_alert
from ml.src.config import load_baseline_config
from ml.src.robust_baseline import fit_mad

CONFIG_PATH = Path(__file__).resolve().parents[2] / "ml/configs/baselines.json"


def test_load_project_config():
    config = load_baseline_config(CONFIG_PATH)

    assert config.version
    assert 0 <= config.cpu_threshold_pct <= 100
    assert 0 <= config.disk_threshold_pct <= 100
    assert config.mad_threshold > 0
    assert config.mad_min_train_samples >= 2


def test_configuration_is_immutable():
    config = load_baseline_config(CONFIG_PATH)

    with pytest.raises(FrozenInstanceError):
        config.cpu_threshold_pct = 90


@pytest.mark.parametrize(
    ("section", "field", "value"),
    [
        ("static_threshold_pct", "cpu", 150),
        ("static_threshold_pct", "disk", -10),
        ("static_threshold_pct", "cpu", True),
        ("static_threshold_pct", "disk", "80"),
        ("mad", "threshold", 0),
        ("mad", "threshold", float("nan")),
        ("mad", "min_train_samples", 1),
        ("mad", "min_train_samples", 2.5),
    ],
)
def test_invalid_config_parameters(tmp_path, section, field, value):
    raw = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    raw[section][field] = value

    path = tmp_path / "invalid.json"
    path.write_text(json.dumps(raw), encoding="utf-8")

    with pytest.raises(ValueError):
        load_baseline_config(path)


def test_missing_configuration_field(tmp_path):
    raw = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    del raw["version"]

    path = tmp_path / "invalid.json"
    path.write_text(json.dumps(raw), encoding="utf-8")

    with pytest.raises(ValueError):
        load_baseline_config(path)


def test_configuration_integration():
    config = load_baseline_config(CONFIG_PATH)

    assert (
        threshold_alert(
            config.cpu_threshold_pct,
            threshold=config.cpu_threshold_pct,
        )
        is True
    )

    healthy = [18, 19, 20, 21, 22] * config.mad_min_train_samples

    model = fit_mad(
        healthy,
        min_samples=config.mad_min_train_samples,
    )

    assert (
        model.alert(
            model.center,
            threshold=config.mad_threshold,
        )
        is False
    )


@pytest.mark.parametrize("raw", [[], None, "config", 42])
def test_invalid_root_structure(tmp_path, raw):
    path = tmp_path / "invalid.json"
    path.write_text(json.dumps(raw), encoding="utf-8")

    with pytest.raises(ValueError):
        load_baseline_config(path)
