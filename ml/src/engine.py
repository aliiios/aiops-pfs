from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from ml.src.config import BaselineConfig
from ml.src.forecast_inference import infer_forecast
from ml.src.forecasting import ForecastConfig
from ml.src.if_inference import (
    IFModelSpec,
    infer_isolation_forest,
)
from ml.src.inference import infer_static
from ml.src.mad_inference import (
    MADModelSpec,
    infer_mad,
)


@dataclass(frozen=True)
class InferenceEngine:
    """Combine the registered anomaly and forecast methods."""

    baseline_config: BaselineConfig
    forecast_config: ForecastConfig
    forecast_model_version: str
    mad_models: Mapping[tuple[str, str], MADModelSpec]
    if_models: Mapping[str, IFModelSpec]

    def __post_init__(self):
        if not isinstance(self.forecast_model_version, str):
            raise TypeError("Forecast model version must be a string")

        if not self.forecast_model_version.strip():
            raise ValueError("Forecast model version must not be empty")

    def infer(
        self,
        row: Mapping[str, object],
        history: Sequence[Mapping[str, object]] = (),
    ) -> list[dict]:
        """Generate all applicable results for one feature window."""
        results = [
            *infer_static(
                row,
                self.baseline_config,
            ),
            *infer_mad(
                row,
                self.mad_models,
            ),
            *infer_isolation_forest(
                row,
                self.if_models,
            ),
            *infer_forecast(
                row,
                history,
                self.forecast_config,
                model_version=self.forecast_model_version,
            ),
        ]

        result_ids = [result["result_id"] for result in results]

        if len(result_ids) != len(set(result_ids)):
            raise ValueError("Duplicate inference result identifiers")

        return results
