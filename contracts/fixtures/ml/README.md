# ML Output Contract v1

These fixtures are synthetic development examples,
not measured CloudLab results.

## Rules

- All timestamps are in UTC.
- Anomaly results have a horizon of 0 seconds.
- Forecast results have a horizon of 300 seconds.
- Unknown values are represented by JSON null and SQL NULL.
- Quality must be valid, partial or missing.
- Partial or missing results must not contain a score,
  predicted value or ETA.
- Static anomaly scores represent percentage-point
  differences above the configured utilization limit.
- Forecast values represent predicted disk utilization.
- Model versions and target identifiers in these fixtures
  are development examples pending integration.

## Validation

From the repository root:

uv run --no-project --python 3.12 \
  --with 'jsonschema[format]==4.25.1' \
  python contracts/fixtures/ml/check_fixtures.py

## ML decisions

Both fields are required and nullable.

- is_anomaly: true when a valid anomaly score reaches
  or exceeds its decision threshold.
- breach_predicted: true when valid predicted disk
  utilization at the forecast horizon reaches or exceeds
  the saturation threshold.
- False represents a valid negative decision.
- Null represents an unknown or non-applicable decision.
- Partial and missing results have both decisions set to null.
- The ML component computes these decisions.
- API consumers do not need to reproduce model scoring rules.
