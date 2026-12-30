import argparse
import hashlib
import json
from pathlib import Path

METHODS = ("static", "mad", "isolation_forest")
FORECAST_METHODS = ("linear", "persistence")

IDENTITY_FIELDS = (
    "dataset_version",
    "dataset_manifest_sha256",
    "candidate_registry_sha256",
    "baseline_config_sha256",
    "forecast_config_sha256",
)


def build_selection(report_path, host, lab_api, forecast):
    payload = report_path.read_bytes()
    report = json.loads(payload)

    if report["partition"] != "validation":
        raise ValueError("Selection requires a validation report")

    evaluation = report["evaluation"]
    selected = {"host": host, "lab_api": lab_api}

    for profile, method in selected.items():
        if method not in METHODS:
            raise ValueError("Unsupported anomaly method")

        metrics = evaluation["by_profile"][profile]["method_specific"][method]

        if not metrics["coverage"]:
            raise ValueError("Selected method has no coverage")

        if not (metrics["tp"] + metrics["fn"]):
            raise ValueError("Missing observed anomaly class")

        if not (metrics["tn"] + metrics["fp"]):
            raise ValueError("Missing observed normal class")

    if forecast not in FORECAST_METHODS:
        raise ValueError("Unsupported forecast method")

    if not evaluation["disk_forecasting"][forecast]["forecast_metrics"]["evaluated"]:
        raise ValueError("Selected forecast has no evaluated windows")

    return {
        "schema_version": 1,
        "status": "frozen_validation_selection",
        **{field: report[field] for field in IDENTITY_FIELDS},
        "validation_report_sha256": hashlib.sha256(payload).hexdigest(),
        "selected_methods": {
            **selected,
            "forecast": forecast,
        },
    }


def verify_selection(path, expected_sha256, validation_path, identity):
    payload = path.read_bytes()

    if hashlib.sha256(payload).hexdigest() != expected_sha256:
        raise ValueError("Frozen selection SHA-256 mismatch")

    frozen = json.loads(payload)
    methods = frozen["selected_methods"]

    expected = build_selection(
        validation_path,
        methods["host"],
        methods["lab_api"],
        methods["forecast"],
    )

    if frozen != expected:
        raise ValueError("Frozen selection or validation report changed")

    if any(frozen[field] != identity[field] for field in IDENTITY_FIELDS):
        raise ValueError("Frozen selection identity mismatch")

    return frozen


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--validation-report", type=Path, required=True)
    parser.add_argument("--host", choices=METHODS, required=True)
    parser.add_argument("--lab-api", choices=METHODS, required=True)
    parser.add_argument("--forecast", choices=FORECAST_METHODS, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()

    result = build_selection(
        args.validation_report,
        args.host,
        args.lab_api,
        args.forecast,
    )

    with args.output.open("x") as file:
        json.dump(result, file, indent=2, allow_nan=False)
        file.write("\n")

    print("Selection frozen:", args.output)
    print("Held-out evaluation still required.")


if __name__ == "__main__":
    main()
