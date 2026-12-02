
"""PetroTwin M4 T30 - Product-level SARIMAX forecasting."""

from __future__ import annotations

import logging
from pathlib import Path
from sklearn.preprocessing import StandardScaler

import numpy as np
import pandas as pd
import yaml

from statsmodels.tsa.statespace.sarimax import SARIMAX

logger = logging.getLogger(__name__)


class SARIMAXModel:
    """One-step SARIMAX forecasting for individual fuel products."""

    def __init__(
        self,
        config_path: str | Path = "configs/sarimax.yaml",
    ):
        self.config = yaml.safe_load(
            Path(config_path).read_text(encoding="utf-8")
        )

        self.model_name = self.config["model_name"]
        self.model_version = self.config["model_version"]

        self.target_column = self.config["target_column"]
        self.product_column = self.config["product_column"]
        self.time_column = self.config["time_column"]

        model_config = self.config["model"]

        self.order = tuple(model_config["order"])
        self.seasonal_order = tuple(
            model_config["seasonal_order"]
        )

        self.trend = model_config["trend"]
        self.maxiter = model_config["maxiter"]
        self.min_train_samples = model_config[
            "min_train_samples"
        ]

        self.enforce_stationarity = model_config[
            "enforce_stationarity"
        ]
        self.enforce_invertibility = model_config[
            "enforce_invertibility"
        ]

        self.exogenous_columns = self.config[
            "features"
        ]["exogenous_columns"]

        self.models_ = {}
        self.histories_ = {}
        self.medians_ = {}
        self.scalers_ = {}
        self.fit_failures_ = {}

        self.market_date_columns = self.config[
            "features"
        ]["market_date_columns"]

        self.fx_max_age_days = self.config[
            "features"
        ]["fx_max_age_days"]

        self.global_median_ = None
        self.is_fitted_ = False

    def _prepare_data(
        self,
        data: pd.DataFrame,
        require_target: bool = True,
    ) -> pd.DataFrame:

        required = {
            self.product_column,
            self.time_column,
            *self.exogenous_columns,
        }

        if require_target:
            required.add(self.target_column)

        missing = required.difference(data.columns)

        if missing:
            raise ValueError(
                f"Missing required columns: {sorted(missing)}"
            )

        if data.empty:
            raise ValueError("Input data must not be empty.")

        result = data.copy()

        result[self.time_column] = pd.to_datetime(
            result[self.time_column],
            utc=True,
            errors="raise",
        ).dt.tz_convert("Asia/Ho_Chi_Minh")

        keys = [
            self.product_column,
            self.time_column,
        ]

        if result[keys].isna().any().any():
            raise ValueError("Missing product or timestamp.")

        if result.duplicated(keys).any():
            raise ValueError("Duplicate product-time keys.")

        if require_target:
            result[self.target_column] = pd.to_numeric(
                result[self.target_column],
                errors="coerce",
            )

            values = result[self.target_column].to_numpy()

            if not np.isfinite(values).all() or (values <= 0).any():
                raise ValueError("Invalid target prices.")

        for column in self.exogenous_columns:
            result[column] = pd.to_numeric(
                result[column],
                errors="coerce",
            ).replace([np.inf, -np.inf], np.nan)

        return result.sort_values(keys).reset_index(drop=True)


    def _validate_market_dates(
        self,
        data: pd.DataFrame,
    ) -> pd.DataFrame:
        """Enforce historical prior-day market guard."""

        result = data.copy()

        origins = (
            result[self.time_column]
            - pd.Timedelta(seconds=1)
        )

        origin_dates = (
            origins.dt.tz_localize(None).dt.normalize()
        )

        for value_col, date_col in (
            self.market_date_columns.items()
        ):
            if date_col not in result.columns:
                raise ValueError(
                    f"Missing market date column: {date_col}"
                )

            observed = pd.to_datetime(
                result[date_col],
                errors="raise",
            ).dt.normalize()

            missing_date = (
                result[value_col].notna()
                & observed.isna()
            )

            if missing_date.any():
                raise ValueError(
                    f"Missing observation date for {value_col}"
                )

            invalid = (
                observed.notna()
                & (observed >= origin_dates)
            )

            if invalid.any():
                raise ValueError(
                    f"Market leakage detected: {date_col}"
                )

            if value_col == "usd_vnd_rate":
                age = (origin_dates - observed).dt.days

                result.loc[
                    age > self.fx_max_age_days,
                    value_col,
                ] = np.nan

        return result


    def fit(self, train: pd.DataFrame) -> SARIMAXModel:
        """Fit product-level models using training data only."""

        if self.is_fitted_:
            raise RuntimeError(
                "Create a new model instance for each fold."
            )

        train = self._prepare_data(train)
        train = self._validate_market_dates(train)

        self.global_median_ = float(
            train[self.target_column].median()
        )

        in_sample_errors: list[np.ndarray] = []
        for product_id, group in train.groupby(
            self.product_column,
            sort=False,
        ):
            group = group.reset_index(drop=True)

            self.histories_[product_id] = group.copy()

            if len(group) < self.min_train_samples:
                self.fit_failures_[product_id] = (
                    "insufficient_history"
                )
                continue

            medians = group[self.exogenous_columns].median()

            if medians.isna().any():
                self.fit_failures_[product_id] = (
                    "missing_exogenous_history"
                )
                continue

            self.medians_[product_id] = medians

            exog = group[self.exogenous_columns].fillna(
                medians
            )

            scaler = StandardScaler()

            exog_scaled = scaler.fit_transform(exog)

            self.scalers_[product_id] = scaler
            target = group[self.target_column]

            try:
                model = SARIMAX(
                    endog=target.to_numpy(dtype=float),
                    exog=exog_scaled,
                    order=self.order,
                    seasonal_order=self.seasonal_order,
                    trend=self.trend,
                    enforce_stationarity=(
                        self.enforce_stationarity
                    ),
                    enforce_invertibility=(
                        self.enforce_invertibility
                    ),
                )

                fitted = model.fit(
                    disp=False,
                    maxiter=self.maxiter,
                )

                if not fitted.mle_retvals.get(
                    "converged", False
                ):
                    self.fit_failures_[product_id] = (
                        "non_convergence"
                    )
                    continue

                self.models_[product_id] = fitted
                burn = min(int(self.order[1]), max(0, len(target) - 1))
                fitted_vals = np.asarray(fitted.fittedvalues, dtype=float)[burn:]
                actual_vals = target.to_numpy(dtype=float)[burn:]
                valid_mask = np.isfinite(fitted_vals) & np.isfinite(actual_vals)
                if valid_mask.any():
                    in_sample_errors.append(fitted_vals[valid_mask] - actual_vals[valid_mask])

            except (
                ValueError,
                RuntimeError,
                np.linalg.LinAlgError,
                FloatingPointError,
            ) as exc:
                self.fit_failures_[product_id] = str(exc)

                logger.warning(
                    "SARIMAX fit failed for %s: %s",
                    product_id,
                    exc,
                )

        if in_sample_errors:
            pooled_err = np.concatenate(in_sample_errors)
            self.train_metrics_ = {
                "train_n": int(pooled_err.size),
                "train_mae": float(np.mean(np.abs(pooled_err))),
                "train_rmse": float(np.sqrt(np.mean(pooled_err**2))),
            }
        else:
            self.train_metrics_ = {
                "train_n": 0,
                "train_mae": float("nan"),
                "train_rmse": float("nan"),
            }

        self.is_fitted_ = True

        return self

    def _fallback(
        self,
        product_id: str,
    ) -> tuple[float, str]:

        history = self.histories_.get(product_id)

        if history is not None and not history.empty:
            return (
                float(history[self.target_column].iloc[-1]),
                "naive_persistence",
            )

        return (
            float(self.global_median_),
            "global_median",
        )

    def predict(self, data: pd.DataFrame) -> pd.DataFrame:
        """Predict one next event per product without updating state."""

        if not self.is_fitted_:
            raise RuntimeError("Call fit() before predict().")

        data = self._prepare_data(
            data,
            require_target=False,
        )

        data = self._validate_market_dates(data)
        latest_history_time = max(
            history[self.time_column].max()
            for history in self.histories_.values()
        )

        earliest_origin = (
            data[self.time_column].min()
            - pd.Timedelta(seconds=1)
        )

        if latest_history_time > earliest_origin:
            raise ValueError(
                "Forecast origin precedes known history."
            )

        if data[self.product_column].duplicated().any():
            raise ValueError(
                "predict() accepts one next event per product."
            )

        predictions = []

        for _, row in data.iterrows():

            product_id = row[self.product_column]
            timestamp = row[self.time_column]

            origin = timestamp - pd.Timedelta(seconds=1)

            history = self.histories_.get(product_id)

            if history is not None:
                if history[self.time_column].max() > origin:
                    raise ValueError(
                        "Forecast origin precedes known history."
                    )

            prediction = np.nan
            used_fallback = False
            fallback_reason = None
            fallback_method = None

            if product_id in self.models_:

                try:
                    exog = pd.DataFrame(
                        [row[self.exogenous_columns]],
                        columns=self.exogenous_columns,
                    ).astype(float)

                    exog = exog.fillna(
                        self.medians_[product_id]
                    )

                    exog_scaled = self.scalers_[
                        product_id
                    ].transform(exog)

                    forecast = self.models_[
                        product_id
                    ].get_forecast(
                        steps=1,
                        exog=exog_scaled,
                    )

                    prediction = float(
                        np.asarray(
                            forecast.predicted_mean
                        )[0]
                    )

                except (
                    ValueError,
                    RuntimeError,
                    np.linalg.LinAlgError,
                    FloatingPointError,
                ) as exc:
                    fallback_reason = str(exc)

            else:
                fallback_reason = self.fit_failures_.get(
                    product_id,
                    "cold_start",
                )

            if not np.isfinite(prediction) or prediction <= 0:

                prediction, fallback_method = self._fallback(
                    product_id
                )

                used_fallback = True

                if fallback_reason is None:
                    fallback_reason = "invalid_prediction"

            predictions.append({
                "model_name": self.model_name,
                "model_version": self.model_version,
                "product_id": product_id,
                "effective_at_local": timestamp,
                "forecast_origin_local": origin,
                "horizon": 1,
                "y_pred": prediction,
                "used_fallback": used_fallback,
                "fallback_method": fallback_method,
                "fallback_reason": fallback_reason,
            })

        return pd.DataFrame(predictions)

    def update(self, actuals: pd.DataFrame) -> SARIMAXModel:
        """Update model state with newly observed actual prices."""

        if not self.is_fitted_:
            raise RuntimeError("Call fit() before update().")

        actuals = self._prepare_data(actuals)
        actuals = self._validate_market_dates(actuals)
        latest_history_time = max(
            history[self.time_column].max()
            for history in self.histories_.values()
        )

        if actuals[self.time_column].nunique() != 1:
            raise ValueError(
                "update() requires a single event timestamp."
            )

        if actuals[self.time_column].min() <= latest_history_time:
            raise ValueError(
                "Non-increasing global update time."
            )

        if actuals[self.product_column].duplicated().any():
            raise ValueError(
                "update() accepts one event per product."
            )

        # Validate chronology before modifying any state.
        for _, row in actuals.iterrows():

            product_id = row[self.product_column]
            timestamp = row[self.time_column]

            history = self.histories_.get(product_id)

            if history is not None and not history.empty:
                if timestamp <= history[self.time_column].max():
                    raise ValueError(
                        f"Non-increasing update time: {product_id}"
                    )

        for _, row in actuals.iterrows():

            product_id = row[self.product_column]

            new_row = row.to_frame().T

            history = self.histories_.get(product_id)

            if product_id in self.models_:

                try:
                    exog = pd.DataFrame(
                        [row[self.exogenous_columns]],
                        columns=self.exogenous_columns,
                    ).astype(float)

                    exog = exog.fillna(
                        self.medians_[product_id]
                    )

                    exog_scaled = self.scalers_[
                        product_id
                    ].transform(exog)

                    actual_price = float(
                        row[self.target_column]
                    )

                    self.models_[product_id] = (
                        self.models_[product_id].append(
                            endog=np.array(
                                [actual_price],
                                dtype=float,
                            ),
                            exog=exog_scaled,
                            refit=False,
                        )
                    )

                except (
                    ValueError,
                    RuntimeError,
                    np.linalg.LinAlgError,
                    FloatingPointError,
                ) as exc:

                    self.fit_failures_[product_id] = (
                        f"update_failed: {exc}"
                    )

                    del self.models_[product_id]

                    logger.warning(
                        "SARIMAX update failed for %s: %s",
                        product_id,
                        exc,
                    )

            if history is None:

                self.histories_[product_id] = new_row.copy()

            else:

                self.histories_[product_id] = pd.concat(
                    [history, new_row],
                    ignore_index=True,
                )

        return self


    def predict_walk_forward(
        self,
        evaluation: pd.DataFrame,
    ) -> pd.DataFrame:
        """Run historical one-step walk-forward evaluation."""

        if not self.is_fitted_:
            raise RuntimeError(
                "Call fit() before walk-forward evaluation."
            )

        evaluation = self._prepare_data(evaluation)
        evaluation = self._validate_market_dates(evaluation)

        evaluation = evaluation.sort_values(
            [self.time_column, self.product_column]
        )

        # All evaluation events must follow training history.
        latest_history_time = max(
            history[self.time_column].max()
            for history in self.histories_.values()
        )

        first_origin = (
            evaluation[self.time_column].min()
            - pd.Timedelta(seconds=1)
        )

        if latest_history_time > first_origin:
            raise ValueError(
                "Evaluation overlaps known history."
            )

        all_predictions = []

        input_columns = [
            self.product_column,
            self.time_column,
            *self.exogenous_columns,
            *self.market_date_columns.values(),
        ]

        for timestamp, event in evaluation.groupby(
            self.time_column,
            sort=True,
        ):

            # Record the previous known price.
            previous_prices = {}

            for product_id in event[self.product_column]:

                history = self.histories_.get(product_id)

                if history is not None and not history.empty:

                    previous_prices[product_id] = float(
                        history[self.target_column].iloc[-1]
                    )

                else:

                    previous_prices[product_id] = np.nan

            # Predict all products before revealing actuals.
            inputs = event[input_columns].copy()

            predictions = self.predict(inputs)

            actual_columns = [
                self.product_column,
                self.time_column,
                self.target_column,
            ]

            if "unit_code" in event.columns:
                actual_columns.append("unit_code")

            predictions = predictions.merge(
                event[actual_columns],
                on=[
                    self.product_column,
                    self.time_column,
                ],
                validate="one_to_one",
            )

            predictions = predictions.rename(
                columns={
                    self.target_column: "y_true"
                }
            )

            predictions["y_prev"] = predictions[
                self.product_column
            ].map(previous_prices)

            all_predictions.append(predictions)

            # Reveal actual prices only after forecasting.
            self.update(event)

        return pd.concat(
            all_predictions,
            ignore_index=True,
        )
