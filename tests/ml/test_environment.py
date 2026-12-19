import joblib
import numpy as np
import pandas as pd
from sklearn.ensemble import IsolationForest


def test_ml_environment(tmp_path):
    # Synthetic healthy CPU utilization.
    healthy = pd.DataFrame({"cpu_pct": np.linspace(10.0, 30.0, 100)})

    # Two synthetic observations.
    observations = pd.DataFrame({"cpu_pct": [20.0, 95.0]})

    # Train a small, reproducible model.
    model = IsolationForest(
        n_estimators=50,
        random_state=42,
        n_jobs=1,
    )
    model.fit(healthy)

    # Our project convention:
    # larger scores indicate more abnormal observations.
    scores = -model.decision_function(observations)

    assert scores.shape == (2,)
    assert np.isfinite(scores).all()

    # Save the trained model in a temporary directory.
    artifact = tmp_path / "model.joblib"
    joblib.dump(model, artifact)

    # Reload our own trusted artifact.
    restored_model = joblib.load(artifact)
    restored_scores = -restored_model.decision_function(observations)

    # Both models must produce identical scores.
    np.testing.assert_array_equal(scores, restored_scores)
