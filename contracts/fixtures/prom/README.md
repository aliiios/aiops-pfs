# Prometheus fixtures

Synthetic data for testing the M2 ETL.

- cpu_avg.json: avg_over_time(aiops:cpu_pct[1m])
- cpu_counts.json: count_over_time(aiops:cpu_pct[1m])
- Step: 60 seconds
- Timestamps: Unix seconds, UTC
- Missing measurements must be stored as NULL.

These fixtures are not real monitoring data.
