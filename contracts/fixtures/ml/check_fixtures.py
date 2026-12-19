import json
from datetime import datetime, timedelta
from pathlib import Path

from jsonschema import Draft202012Validator

directory = Path(__file__).resolve().parent
schema_path = directory.parent.parent / "result.schema.json"

schema = json.loads(schema_path.read_text(encoding="utf-8"))

Draft202012Validator.check_schema(schema)

validator = Draft202012Validator(
    schema,
    format_checker=Draft202012Validator.FORMAT_CHECKER,
)

fixtures = sorted(directory.glob("*.json"))

assert len(fixtures) == 4, "Expected four fixtures"

for path in fixtures:
    record = json.loads(path.read_text(encoding="utf-8"))

    validator.validate(record)

    start = datetime.fromisoformat(record["window_end"])
    future = datetime.fromisoformat(record["future_ts"])

    assert start.second == 0 and start.microsecond == 0
    assert future == start + timedelta(seconds=record["horizon_s"])

    print(f"PASS: {path.name}")

print("All ML contract fixtures are valid.")
