# M3 — Scientific Evaluation Protocol v1

Status: Planned — awaiting expanded CloudLab datasets.

## 1. Objectives

- Compare static thresholds, MAD and Isolation Forest.
- Compare persistence and linear disk forecasting.
- Measure detection accuracy, reliability and anticipation.
- Preserve reproducibility and prevent temporal leakage.

## 2. Dataset acceptance

The final dataset must provide:

- Versioned manifests and verified SHA-256 fingerprints.
- Valid features following SQL/ML contract v1.
- Separate ground truth and feature records.
- UTC timestamps and 60-second sampling windows.
- Independent chronological train, validation and test runs.
- Both host and lab_api profiles.

Required experimental coverage:

- Healthy variable workloads.
- CPU pressure.
- RAM pressure.
- Network degradation.
- Disk saturation.
- Application interruption.

Multiple independent experiments per scenario are expected.
Three or more runs per scenario in each evaluation partition
is a recommended initial collection target, not a guarantee
of sufficient statistical evidence.

Training must contain confirmed healthy observations only.
Validation and test must contain both normal and anomalous windows.

Labels must identify the affected target and scenario.
An application anomaly must not automatically label all hosts
as anomalous.

## 3. Leakage prevention

- No shared experimental runs across partitions.
- No duplicate target/window keys across partitions.
- Respect the dataset manifest temporal embargo.
- Fit preprocessing exclusively on training data.
- Calibrate thresholds exclusively on validation data.
- Freeze configurations before inspecting test results.
- Never use future observations as inference inputs.
- Preserve temporal gaps and excluded experimental phases.
- Never modify the model using final test results.

If test results lead to a new model revision, use a new
independent held-out dataset for final claims.

## 4. Anomaly detection methods

### Static threshold

Use the configured CPU and disk limits as the reference
detector. Preserve the original configuration for comparison.

### MAD

Fit median and median absolute deviation using healthy
training observations for each registered target and metric.

Select a threshold on labelled validation observations.
Zero-dispersion baselines remain unavailable rather than
producing fabricated decisions.

### Isolation Forest

Train separate host and lab_api profile models exclusively
on healthy training observations.

Fit the preprocessing pipeline on training data.
Use the configured reproducible random seed.
Calibrate the anomaly threshold on validation data.
Higher anomaly scores must represent more abnormal behavior.

## 5. Anomaly detection metrics

Report for each applicable method:

- True positives, true negatives, false positives, false negatives.
- Precision, recall and F1-score.
- False-positive windows per observed healthy hour.
- Coverage: evaluated windows / eligible windows.
- Detection delay from labelled fault onset.
- Number of detected and missed experimental episodes.

Unknown predictions are not normal predictions.
Report unknown counts separately.

Compare methods on identical eligible observations where
their scopes overlap, and report method-specific coverage.

Report results separately by target, profile and scenario,
alongside aggregate results.

Detection delay is calculated from the first valid
anomalous prediction during the labelled fault interval.
Missed episodes must be reported separately, not omitted
from the interpretation.

Operational notification delay is measured separately
during end-to-end CloudLab validation.

## 6. Disk forecasting

Compare:

- Persistence.
- Linear regression.

Current configuration:

- Sampling interval: 60 seconds.
- Historical observations: 6 consecutive windows.
- Prediction horizon: 300 seconds.
- Output bounds: 0 to 100 percent.
- Disk saturation threshold: configurable, currently 80 percent.

Evaluate prediction at time W against the real observation
at W + 300 seconds for the same target.

Historical and future evaluation windows must remain within
the same eligible contiguous segment and partition.

Do not bridge missing or excluded experimental windows.
Use identical forecast opportunities for both methods.

Report:

- MAE and RMSE in percentage points.
- Forecast coverage.
- Threshold breach detection.
- Lead time before observed saturation.
- Actual versus predicted utilization curves.

ETA remains unknown when it cannot be calculated reliably.
Missed saturation events must also be reported.

## 7. Model selection

Select anomaly thresholds using validation data only.
Compare validation F1, false positives, detection delay
and coverage.

Prefer persistence or static baselines when they perform
better than more complex alternatives.

Record the selected operational methods and coordinate
any priority changes with M4.

The final test partition measures the frozen selection;
it is not used to select the winning model.

## 8. Reproducibility

Record:

- Dataset version and manifest SHA-256.
- Git commit.
- Model version and artifact SHA-256.
- Feature order and preprocessing configuration.
- Model hyperparameters and random seed.
- Decision thresholds and calibration results.
- Python and dependency versions.
- Experimental run identifiers and evaluation commands.

Only scientifically reviewed models may be marked
cloudlab_validated for runtime publication.

## 9. Required deliverables

- Dataset validation and EDA report.
- Anomaly detection comparison table.
- Confusion matrices and score distributions.
- Per-scenario detection and false-positive analysis.
- Forecast accuracy and lead-time comparison.
- Versioned model cards and artifacts.
- Final worker integration evidence.
- End-to-end CloudLab validation report.
- Scientific limitations and individual contribution report.

## 10. Current limitations

The initial CloudLab dataset is a pilot integration dataset.
It is not sufficient for final scientific claims.

The final evaluation remains blocked until expanded,
diverse and verified datasets are available.

Refs #17, #18, #19, #21, #22, #23.
