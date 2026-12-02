
"""XGBoost price forecasting model for PetroTwin M4 T30."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import yaml

from sklearn.preprocessing import OneHotEncoder
from xgboost import XGBRegressor

from petrotwin.features.pipeline import FoldFeaturePipeline


class XGBoostModel:
    """Global XGBoost model for domestic fuel prices."""

    def __init__(
        self,
        config_path: str | Path = "configs/xgboost.yaml",
    ):

        self.config = yaml.safe_load(
            Path(config_path).read_text(encoding="utf-8")
        )

        self.model_name = self.config["model_name"]
        self.model_version = self.config["model_version"]

        self.target_column = self.config["target_column"]
        self.product_column = self.config["product_column"]
        self.time_column = self.config["time_column"]

        feature_config = self.config["features"]

        self.market_columns = feature_config["market_columns"]

        self.market_date_columns = feature_config[
            "market_date_columns"
        ]

        self.fx_max_age_days = feature_config[
            "fx_max_age_days"
        ]

        self.feature_pipeline_ = FoldFeaturePipeline(
            lags=tuple(feature_config["lags"]),
            rolling_windows=tuple(
                feature_config["rolling_windows"]
            ),
            impute=False,
            include_exogenous=feature_config[
                "include_exogenous"
            ],
            fx_max_age_days=self.fx_max_age_days,
        )

        self.encoder_ = OneHotEncoder(
            handle_unknown="ignore",
            sparse_output=False,
            dtype=np.float32,
        )

        self.model_ = XGBRegressor(
            **self.config["model"]
        )

        self.feature_columns_ = []
        self.input_feature_names_ = []

        self.histories_ = {}
        self.train_history_ = None
        self.global_median_ = None
        self.known_products_ = set()

        self.is_fitted_ = False

    def _prepare_data(
        self,
        data: pd.DataFrame,
        require_target: bool = True,
    ) -> pd.DataFrame:

        required = {
            self.product_column,
            self.time_column,
            *self.market_columns,
            *self.market_date_columns.values(),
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
            raise ValueError(
                "Missing product or timestamp."
            )

        if result.duplicated(keys).any():
            raise ValueError(
                "Duplicate product-time keys."
            )

        if require_target:

            result[self.target_column] = pd.to_numeric(
                result[self.target_column],
                errors="coerce",
            )

            values = result[
                self.target_column
            ].to_numpy(dtype=float)

            if (
                not np.isfinite(values).all()
                or (values <= 0).any()
            ):
                raise ValueError(
                    "Invalid target prices."
                )

        for column in self.market_columns:

            result[column] = pd.to_numeric(
                result[column],
                errors="coerce",
            ).replace(
                [np.inf, -np.inf],
                np.nan,
            )

        return result.sort_values(
            keys
        ).reset_index(drop=True)

    def _validate_market_dates(
        self,
        data: pd.DataFrame,
    ) -> pd.DataFrame:

        result = data.copy()

        origins = (
            result[self.time_column]
            - pd.Timedelta(seconds=1)
        )

        origin_dates = (
            origins.dt.tz_localize(None)
            .dt.normalize()
        )

        for value_col, date_col in (
            self.market_date_columns.items()
        ):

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

                age = (
                    origin_dates - observed
                ).dt.days

                result.loc[
                    age > self.fx_max_age_days,
                    value_col,
                ] = np.nan

        return result

    def _select_feature_columns(
        self,
        features: pd.DataFrame,
    ) -> list[str]:

        # Conservative feature subset for T30.
        # Exclude current target, calendar and BOG features.

        approved_prefixes = (
            "price_value_lag_",
            "price_value_rolling_",
            "brent_usd_per_barrel_lag_",
            "brent_usd_per_barrel_rolling_",
            "usd_vnd_rate_lag_",
            "usd_vnd_rate_rolling_",
            "brent_vnd_",
        )

        selected = [
            column
            for column in self.feature_pipeline_.feature_columns_
            if column.startswith(approved_prefixes)
        ]

        for column in self.market_columns:

            if column in features.columns:
                selected.append(column)

        return list(dict.fromkeys(selected))

    def _build_matrix(
        self,
        features: pd.DataFrame,
        fit_encoder: bool = False,
    ) -> np.ndarray:

        numeric = features.reindex(
            columns=self.feature_columns_
        ).apply(
            pd.to_numeric,
            errors="coerce",
        )

        numeric = numeric.replace(
            [np.inf, -np.inf],
            np.nan,
        )

        numeric_matrix = numeric.to_numpy(
            dtype=np.float32,
            na_value=np.nan,
        )

        products = features[
            [self.product_column]
        ].astype(str)

        if fit_encoder:

            encoded = self.encoder_.fit_transform(
                products
            )

        else:

            encoded = self.encoder_.transform(
                products
            )

        return np.concatenate(
            [numeric_matrix, encoded],
            axis=1,
        )

    def fit(
        self,
        train: pd.DataFrame,
    ) -> XGBoostModel:

        if self.is_fitted_:
            raise RuntimeError(
                "Create a new model instance for each fold."
            )

        train = self._prepare_data(train)
        train = self._validate_market_dates(train)

        self.train_history_ = train.copy()

        self.global_median_ = float(
            train[self.target_column].median()
        )

        self.known_products_ = set(
            train[self.product_column].unique()
        )

        for product_id, group in train.groupby(
            self.product_column,
            sort=False,
        ):

            self.histories_[product_id] = (
                group.copy().reset_index(drop=True)
            )

        features = (
            self.feature_pipeline_.fit_transform(train)
        )

        self.feature_columns_ = (
            self._select_feature_columns(features)
        )

        if not self.feature_columns_:
            raise ValueError(
                "No approved features available."
            )

        X_train = self._build_matrix(
            features,
            fit_encoder=True,
        )

        y_train = features[
            self.target_column
        ].to_numpy(dtype=float)

        self.input_feature_names_ = (
            self.feature_columns_
            + self.encoder_.get_feature_names_out().tolist()
        )

        self.model_.fit(X_train, y_train)

        train_preds = np.asarray(self.model_.predict(X_train), dtype=float).reshape(-1)
        train_err = train_preds - y_train
        self.train_metrics_ = {
            "train_n": int(len(y_train)),
            "train_mae": float(np.mean(np.abs(train_err))),
            "train_rmse": float(np.sqrt(np.mean(train_err**2))),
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

    def prepare_prediction_matrix(
        self,
        data: pd.DataFrame,
    ) -> tuple[pd.DataFrame, np.ndarray]:

        if not self.is_fitted_:
            raise RuntimeError(
                "Call fit() before predict()."
            )

        data = self._prepare_data(
            data,
            require_target=False,
        )

        data = self._validate_market_dates(data)

        if data[self.product_column].duplicated().any():
            raise ValueError(
                "predict() accepts one next event per product."
            )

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

        # Only allow information known before prediction.
        input_columns = [
            self.product_column,
            self.time_column,
            *self.market_columns,
            *self.market_date_columns.values(),
        ]

        inputs = data[input_columns].copy()

        # Current target must never be exposed.
        inputs[self.target_column] = np.nan

        train_end = self.train_history_[
            self.time_column
        ].max()

        additional_history = []

        for history in self.histories_.values():

            new_history = history.loc[
                history[self.time_column] > train_end
            ].copy()

            if not new_history.empty:
                additional_history.append(new_history)

        # The T22 pipeline already stores training history.
        # Supply only newly observed history and current inputs.
        transform_data = pd.concat(
            additional_history + [inputs],
            ignore_index=True,
        )

        features = self.feature_pipeline_.transform(
            transform_data
        )

        keys = [
            self.product_column,
            self.time_column,
        ]

        current_features = inputs[keys].merge(
            features,
            on=keys,
            how="left",
            validate="one_to_one",
        )

        X = self._build_matrix(current_features)

        return current_features, X

    def predict(
        self,
        data: pd.DataFrame,
    ) -> pd.DataFrame:

        current_features, X = (
            self.prepare_prediction_matrix(data)
        )

        raw_predictions = self.model_.predict(X)

        predictions = []

        for i, row in current_features.iterrows():

            product_id = row[self.product_column]
            timestamp = row[self.time_column]

            prediction = float(raw_predictions[i])

            used_fallback = False
            fallback_reason = None
            fallback_method = None

            if product_id not in self.known_products_:

                fallback_reason = "cold_start"

            elif (
                not np.isfinite(prediction)
                or prediction <= 0
            ):

                fallback_reason = "invalid_prediction"

            if fallback_reason is not None:

                prediction, fallback_method = (
                    self._fallback(product_id)
                )

                used_fallback = True

            predictions.append({
                "model_name": self.model_name,
                "model_version": self.model_version,
                "product_id": product_id,
                "effective_at_local": timestamp,
                "forecast_origin_local": (
                    timestamp - pd.Timedelta(seconds=1)
                ),
                "horizon": 1,
                "y_pred": prediction,
                "used_fallback": used_fallback,
                "fallback_method": fallback_method,
                "fallback_reason": fallback_reason,
            })

        return pd.DataFrame(predictions)


    def update(
        self,
        actuals: pd.DataFrame,
    ) -> XGBoostModel:

        if not self.is_fitted_:
            raise RuntimeError(
                "Call fit() before update()."
            )

        actuals = self._prepare_data(actuals)
        actuals = self._validate_market_dates(actuals)

        if actuals[self.product_column].duplicated().any():
            raise ValueError(
                "update() accepts one event per product."
            )

        if actuals[self.time_column].nunique() != 1:
            raise ValueError(
                "update() requires a single event timestamp."
            )

        latest_history_time = max(
            history[self.time_column].max()
            for history in self.histories_.values()
        )

        if actuals[self.time_column].min() <= latest_history_time:
            raise ValueError(
                "Non-increasing global update time."
            )

        for product_id, group in actuals.groupby(
            self.product_column,
            sort=False,
        ):

            history = self.histories_.get(product_id)

            if history is None:

                self.histories_[product_id] = (
                    group.copy().reset_index(drop=True)
                )

            else:

                self.histories_[product_id] = pd.concat(
                    [history, group],
                    ignore_index=True,
                )

        return self


    def predict_walk_forward(
        self,
        evaluation: pd.DataFrame,
    ) -> pd.DataFrame:

        if not self.is_fitted_:
            raise RuntimeError(
                "Call fit() before walk-forward evaluation."
            )

        evaluation = self._prepare_data(evaluation)

        evaluation = self._validate_market_dates(
            evaluation
        )

        evaluation = evaluation.sort_values(
            [self.time_column, self.product_column]
        )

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
            *self.market_columns,
            *self.market_date_columns.values(),
        ]

        for timestamp, event in evaluation.groupby(
            self.time_column,
            sort=True,
        ):

            previous_prices = {}

            for product_id in event[self.product_column]:

                history = self.histories_.get(product_id)

                if history is not None and not history.empty:

                    previous_prices[product_id] = float(
                        history[self.target_column].iloc[-1]
                    )

                else:

                    previous_prices[product_id] = np.nan

            # Forecast before observing current actual prices.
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
