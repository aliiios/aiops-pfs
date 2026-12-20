# Disk forecasting — synthetic evaluation v1

## Objective

Predict disk utilization 300 seconds ahead and identify
potential threshold breaches before they occur.

## Configuration

- Sampling interval: 60 seconds
- History: 6 observations
- Forecast horizon: 300 seconds
- Provisional threshold: 80%
- Random seed: 42
- Methods: persistence and linear regression

## Protocol

Ten independent synthetic runs contain 300 observations.
Validation and test runs are chronologically separated.

Forecasts use historical observations only.
Both methods are evaluated on identical windows.

Unknown predictions and missing ground truth are
reported separately.

## Global results

| Partition | Method | MAE | RMSE | Coverage |
|---|---|---:|---:|---:|
| Validation | Persistence | 5.0659 | 7.3698 | 93.94% |
| Validation | Linear | 2.1618 | 5.5574 | 93.94% |
| Test | Persistence | 5.0870 | 7.4106 | 93.94% |
| Test | Linear | 2.2509 | 5.6967 | 93.94% |

Errors are expressed in percentage points.

## Test results by scenario

| Scenario | Persistence MAE | Linear MAE |
|---|---:|---:|
| Healthy | 0.3182 | 0.5590 |
| Increasing | 7.4385 | 0.6262 |
| Decreasing | 8.5988 | 0.6255 |
| Sudden increase | 5.7380 | 8.3853 |
| Missing data | 2.4020 | 0.4162 |

## Early-warning evaluation

| Metric | Persistence | Linear |
|---|---:|---:|
| Observed crossings | 2 | 2 |
| Detected crossings | 0 | 1 |
| Missed crossings | 2 | 1 |
| False warning windows | 0 | 0 |
| Mean lead time (s) | Unknown | 300 |

The lead time is calculated only for detected events.
Repeated warning windows for the same crossing count
as one detected event.

## Forecast curves

![Synthetic test forecasts](figures/forecast_synthetic_test.png)

## Interpretation and limitations

Linear regression performs better overall on the
synthetic test dataset.

Persistence remains competitive on stable and abrupt
disk usage scenarios.

Linear regression anticipates gradual saturation but
does not reliably predict unexpected sudden increases.

The number of threshold-crossing events is small.
These results are not evidence of production performance.

The final method and configuration must be validated
on real CloudLab host telemetry.

Both forecasting methods are retained.

## Reproducibility

Run from the repository root:

    uv run --project ml --locked python -m ml.eval.evaluate_forecast

    uv run --project ml --locked python -m ml.eval.evaluate_lead_time

    uv run --project ml --locked python -m ml.eval.plot_forecast
