
"""Inference interface for verified T35 model packages."""

from __future__ import annotations

import numpy as np
import pandas as pd

from petrotwin.models.explainability import (
    XGBoostSHAPExplainer,
)
from petrotwin.models.packaging.loader import (
    LoadedModelPackage,
)
from petrotwin.scenarios.scenario_engine import (
    ScenarioEngine,
)


class PackageInference:
    """Read-only inference using fitted packaged models."""

    def __init__(
        self,
        package: LoadedModelPackage,
    ):

        if not isinstance(
            package,
            LoadedModelPackage,
        ):

            raise TypeError(
                "A verified LoadedModelPackage is required."
            )

        self.package = package

        self.schema = package.feature_schema

        self._explainer = None

    def prepare_price_inputs(
        self,
        data: pd.DataFrame,
    ) -> pd.DataFrame:

        if not isinstance(data, pd.DataFrame):
            raise TypeError("Expected a pandas DataFrame.")

        if data.empty:
            raise ValueError("Empty forecast inputs.")

        policy = self.schema["price_forecast"]

        required = policy["required_input_columns"]

        missing = set(required) - set(data.columns)

        if missing:
            raise ValueError(
                f"Missing forecast inputs: {sorted(missing)}"
            )

        forbidden = set(
            policy["forbidden_prediction_inputs"]
        ).intersection(data.columns)

        if forbidden:
            raise ValueError(
                f"Forbidden forecast inputs: {sorted(forbidden)}"
            )

        columns = list(required)

        for column in policy["optional_metadata_columns"]:

            if column in data.columns:
                columns.append(column)

        result = data[columns].copy(deep=True)

        timezone = self.schema["timezone"]

        result["effective_at_local"] = pd.to_datetime(
            result["effective_at_local"],
            utc=True,
            errors="raise",
        ).dt.tz_convert(timezone)

        if result["effective_at_local"].isna().any():
            raise ValueError("Missing event timestamp.")

        if result["product_id"].isna().any():
            raise ValueError("Missing product identifier.")

        if result["product_id"].astype(str).str.strip().eq("").any():
            raise ValueError("Empty product identifier.")

        if result["effective_at_local"].nunique() != 1:
            raise ValueError(
                "Only one forecast event is allowed."
            )

        if result["product_id"].duplicated().any():
            raise ValueError(
                "Duplicate products in forecast event."
            )

        for column in [
            "brent_usd_per_barrel",
            "usd_vnd_rate",
        ]:

            values = pd.to_numeric(
                result[column],
                errors="raise",
            )

            observed = values.dropna()

            if (
                not np.isfinite(observed).all()
                or not observed.gt(0).all()
            ):

                raise ValueError(
                    f"Invalid market values: {column}"
                )

            result[column] = values

        return result.reset_index(drop=True)

    def predict_price(
        self,
        data: pd.DataFrame,
        *,
        role: str = "primary",
    ) -> pd.DataFrame:

        if role not in {"primary", "backup"}:
            raise ValueError(
                f"Unsupported price model role: {role}"
            )

        inputs = self.prepare_price_inputs(data)

        model = self.package.get_model(role)

        predictions = model.predict(
            inputs.copy(deep=True)
        )

        if len(predictions) != len(inputs):
            raise RuntimeError(
                "Unexpected prediction row count."
            )

        keys = [
            "product_id",
            "effective_at_local",
        ]

        if predictions.duplicated(keys).any():
            raise RuntimeError(
                "Duplicate prediction keys."
            )

        expected_keys = set(
            inputs[keys].itertuples(
                index=False,
                name=None,
            )
        )

        actual_keys = set(
            predictions[keys].itertuples(
                index=False,
                name=None,
            )
        )

        if actual_keys != expected_keys:
            raise RuntimeError(
                "Prediction key mismatch."
            )

        values = pd.to_numeric(
            predictions["y_pred"],
            errors="raise",
        )

        if (
            not np.isfinite(values).all()
            or not values.gt(0).all()
        ):

            raise RuntimeError(
                "Invalid forecast prices."
            )

        expected_version = self.package.manifest[
            "models"
        ][role]["model_version"]

        if not predictions["model_version"].eq(
            expected_version
        ).all():

            raise RuntimeError(
                "Prediction model version mismatch."
            )

        expected_origins = (
            predictions["effective_at_local"]
            - pd.Timedelta(seconds=1)
        )

        if not predictions["forecast_origin_local"].eq(
            expected_origins
        ).all():

            raise RuntimeError(
                "Forecast origin mismatch."
            )

        if not predictions["horizon"].eq(1).all():
            raise RuntimeError(
                "Unexpected forecast horizon."
            )

        predictions = predictions.copy(deep=True)

        if "unit_code" in inputs.columns:

            predictions = predictions.merge(
                inputs[keys + ["unit_code"]],
                on=keys,
                how="left",
                validate="one_to_one",
            )

        predictions["package_id"] = (
            self.package.package_id
        )

        predictions["package_version"] = (
            self.package.package_version
        )

        predictions["model_role"] = role

        predictions["point_in_time_verified"] = False

        predictions["production_ready"] = False

        return predictions

    def predict_bog_probability(
        self,
        features: pd.DataFrame,
    ) -> pd.DataFrame:

        if not isinstance(features, pd.DataFrame):
            raise TypeError("Expected a pandas DataFrame.")

        if features.empty:
            raise ValueError("Empty BOG inputs.")

        schema = self.schema["models"]["bog_probability"]

        required = list(dict.fromkeys(
            schema["required_feature_columns"]
            + schema["required_metadata_columns"]
        ))

        missing = set(required) - set(features.columns)

        if missing:
            raise ValueError(
                f"Missing BOG inputs: {sorted(missing)}"
            )

        inputs = features[required].copy(deep=True)

        result = self.package.bog_probability.predict(
            inputs
        )

        return result

    def predict_bog_scenario(
        self,
        forecasts: pd.DataFrame,
    ) -> pd.DataFrame:

        required = self.schema["models"][
            "bog_scenario"
        ]["required_input_columns"]

        missing = set(required) - set(forecasts.columns)

        if missing:
            raise ValueError(
                f"Missing BOG scenario inputs: {sorted(missing)}"
            )

        return self.package.bog_scenario.predict(
            forecasts[required].copy(deep=True)
        )

    def explain_price(
        self,
        data: pd.DataFrame,
        *,
        role: str = "backup",
        enforce_final_test_lock: bool = True,
    ):
        if role not in {"primary", "backup"}:
            raise ValueError(f"Unsupported explain model role: {role}")

        role_meta = self.package.manifest["models"].get(role, {})
        model_family = str(role_meta.get("model_family", "")).lower()
        if model_family != "xgboost":
            raise RuntimeError(
                f"TreeSHAP attribution is only valid for XGBoost models and cannot be applied to "
                f"role='{role}' (model_family='{model_family or 'unknown'}'). "
                "Model-native attribution for this model family is not available."
            )

        inputs = self.prepare_price_inputs(data)

        if self._explainer is None:
            xgb_model = self.package.get_model(role)
            self._explainer = XGBoostSHAPExplainer(xgb_model)

        return self._explainer.explain(
            inputs,
            enforce_final_test_lock=enforce_final_test_lock,
        )

    def run_market_scenarios(
        self,
        data: pd.DataFrame,
        *,
        role: str = "primary",
    ) -> pd.DataFrame:

        if role not in {"primary", "backup"}:

            raise ValueError(
                f"Unsupported scenario model role: {role}"
            )

        inputs = self.prepare_price_inputs(data)

        engine = ScenarioEngine(
            self.package.get_model(role),
            model_name=self.package.manifest[
                "models"
            ][role]["model_name"],
        )

        return engine.run(inputs)
