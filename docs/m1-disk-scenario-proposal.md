# M1/M3 — Progressive disk saturation scenario (proposal)

Related: #19 (disk forecast), #13 (ground truth), #6 (lab).

## Proposed scope

- Use node2 only, during a coordinated lab test; node0 is not a fault-injection target.
- Generate a measurable, progressive increase in the monitored filesystem usage, not an abrupt full-disk failure. The forecast horizon in #19 is 300 s.
- Measure the baseline and free capacity first; derive the payload and write rate from actual filesystem capacity. Prefer a dedicated filesystem if the shared filesystem cannot safely produce the required signal.
- Cap the writes, retain a free-space reserve sized for concurrent services, stop automatically on the limit or service-health degradation, and remove only the generated payload. Verify recovery and recording of the test window. Do not intentionally reach 100% utilization.
- Record run ID, target/filesystem identity, start/end, baseline/peak usage and recovery; coordinate labels with M2.

## Questions for M3 (@aliiios)

1. Which exact Prometheus/ETL series and target/mount labels feed `disk_pct`? Is `/srv/aiops` the required measurement or can an isolated node2 filesystem be used?
2. What warning/forecast threshold, minimum useful usage increase (percentage points), growth rate, and ramp duration are needed? Should we cross the threshold or approach it only?
3. How much baseline, recovery data and how many repeated runs are needed to evaluate the 300-second horizon, MAE/RMSE and lead time versus persistence?
4. What scenario metadata, timestamps and label conventions should M1 and M2 preserve so evaluation can identify the full run and avoid leakage?

## Status

Design discussion only. No script, deployment, disk writes or server changes in this PR. Final capacity limits and implementation are pending agreement and node2 capacity/health verification.
