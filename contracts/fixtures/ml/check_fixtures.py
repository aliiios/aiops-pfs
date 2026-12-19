import json
from datetime import datetime, timedelta
from pathlib import Path

from jsonschema import Draft202012Validator, ValidationError


directory = Path(__file__).resolve().parent
schema_path = directory.parent.parent / "result.schema.json"

schema = json.loads(schema_path.read_text(encoding="utf-8"))

Draft202012Validator.check_schema(schema)

validator = Draft202012Validator(
    schema,
    format_checker=Draft202012Validator.FORMAT_CHECKER,
)


def validate_result(record):
    validator.validate(record)

    start = datetime.fromisoformat(record["window_end"])
    future = datetime.fromisoformat(record["future_ts"])

    if start.second != 0 or start.microsecond != 0:
        raise ValueError("Window must be aligned to one minute")

    if future != start + timedelta(seconds=record["horizon_s"]):
        raise ValueError("Invalid forecast timestamp")

    if record["quality"] != "valid":
        return

    if record["kind"] == "anomaly":
        expected = record["score"] >= record["threshold"]

        if record["is_anomaly"] is not expected:
            raise ValueError("Inconsistent anomaly decision")

    elif record["kind"] == "forecast":
        expected = record["value"] >= record["threshold"]

        if record["breach_predicted"] is not expected:
            raise ValueError("Inconsistent forecast decision")


def expect_invalid(name, record):
    try:
        validate_result(record)
    except (ValidationError, ValueError):
        print(f"PASS: rejected {name}")
    else:
        raise AssertionError(f"Invalid result accepted: {name}")


fixtures = sorted(directory.glob("*.json"))

assert len(fixtures) == 4

records = {}

for path in fixtures:
    record = json.loads(path.read_text(encoding="utf-8"))
    validate_result(record)
    records[path.stem] = record

    print(f"PASS: {path.name}")


anomaly = records["anomaly_valid"]
forecast = records["forecast_valid"]
missing = records["forecast_missing"]
partial = records["anomaly_partial"]

normal = anomaly.copy()
normal.update(score=-5.0, is_anomaly=False)
validate_result(normal)
print("PASS: normal anomaly result")

safe_forecast = forecast.copy()
safe_forecast.update(
    value=65.0,
    breach_predicted=False,
    eta_s=None,
)
validate_result(safe_forecast)
print("PASS: safe forecast result")

boundary = anomaly.copy()
boundary.update(score=0.0, is_anomaly=True)
validate_result(boundary)
print("PASS: anomaly threshold equality")

forecast_boundary = forecast.copy()
forecast_boundary.update(value=80.0, breach_predicted=True)
validate_result(forecast_boundary)
print("PASS: forecast threshold equality")

invalid = anomaly.copy()
invalid.pop("is_anomaly")
expect_invalid("missing decision field", invalid)

expect_invalid(
    "valid result with null decision",
    {**anomaly, "is_anomaly": None},
)

expect_invalid(
    "incorrect anomaly decision",
    {**anomaly, "is_anomaly": False},
)

expect_invalid(
    "anomaly with forecast decision",
    {**anomaly, "breach_predicted": True},
)

expect_invalid(
    "forecast with anomaly decision",
    {**forecast, "is_anomaly": True},
)

expect_invalid(
    "incorrect forecast decision",
    {**forecast, "breach_predicted": False},
)

expect_invalid(
    "missing data with forecast decision",
    {**missing, "breach_predicted": True},
)

expect_invalid(
    "partial data with anomaly decision",
    {**partial, "is_anomaly": False},
)

expect_invalid(
    "numeric decision instead of boolean",
    {**anomaly, "is_anomaly": 1},
)

print("All 17 ML contract checks passed.")
