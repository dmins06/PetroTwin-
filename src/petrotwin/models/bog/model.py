"""Provisional binary BOG spending probability models."""

from pathlib import Path

import numpy as np
import pandas as pd
import yaml

from sklearn.compose import ColumnTransformer
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler


DEFAULT_CONFIG = Path("configs/bog.yaml")


class BOGProbabilityModel:
    """Estimate P(SPEND) using verified historical spending labels."""

    def __init__(
        self,
        config_path=DEFAULT_CONFIG,
        method="logistic_regression",
    ):
        with open(config_path, encoding="utf-8") as file:
            self.config = yaml.safe_load(file)

        if method not in {
            "logistic_regression",
            "historical_frequency",
        }:
            raise ValueError(f"Unsupported method: {method}")

        self.method = method

        self.numeric_columns = list(
            self.config["features"]["numeric_columns"]
        )

        self.categorical_columns = list(
            self.config["features"]["categorical_columns"]
        )

        self.feature_columns = (
            self.numeric_columns
            + self.categorical_columns
        )

        self.target_column = self.config["target"]["column"]

        self.threshold = float(
            self.config["evaluation"]["classification_threshold"]
        )

        if not 0 < self.threshold < 1:
            raise ValueError("Invalid classification threshold.")

        self.model_name = (
            self.config["model_name"]
            if method == "logistic_regression"
            else self.config["baseline"]["model_name"]
        )

        self.model_version = (
            self.config["model_version"]
            if method == "logistic_regression"
            else self.config["baseline"]["model_version"]
        )

        self.pipeline_ = None
        self.frequency_ = None
        self.class_counts_ = {}
        self.train_n_ = 0
        self.labeled_n_ = 0
        self.unlabeled_n_ = 0
        self.train_end_ = None
        self.is_fitted_ = False
        self.used_fallback_ = False
        self.fallback_reason_ = None

        forbidden = {
            "price_value",
            "price_change_value",
            "bog_amount",
            "bog_class",
            "stabilization_fund_subsidy",
            "stabilization_fund_subsidy_amount",
            "y_true",
            "y_pred",
        }

        invalid = forbidden.intersection(
            self.feature_columns
        )

        if invalid:
            raise ValueError(
                f"Forbidden predictors: {sorted(invalid)}"
            )

    def _prepare_features(self, data):
        missing = set(
            self.feature_columns
        ).difference(data.columns)

        if missing:
            raise ValueError(
                f"Missing features: {sorted(missing)}"
            )

        result = data[
            self.feature_columns
        ].copy()

        for column in self.numeric_columns:
            result[column] = pd.to_numeric(
                result[column],
                errors="coerce",
            ).replace(
                [np.inf, -np.inf],
                np.nan,
            )

        for column in self.categorical_columns:
            if result[column].isna().any():
                raise ValueError(
                    f"Missing categorical value: {column}"
                )

            result[column] = result[column].astype(str)

        return result

    @staticmethod
    def _get_event_times(data):
        required = {
            "product_id",
            "effective_at_local",
        }

        missing = required.difference(data.columns)

        if missing:
            raise ValueError(
                f"Missing event keys: {sorted(missing)}"
            )

        if data.empty:
            raise ValueError("Empty event data.")

        times = pd.to_datetime(
            data["effective_at_local"],
            utc=True,
            errors="raise",
        ).dt.tz_convert("Asia/Ho_Chi_Minh")

        if times.isna().any():
            raise ValueError("Missing event timestamps.")

        if data["product_id"].isna().any():
            raise ValueError("Missing product_id.")

        keys = pd.DataFrame({
            "product_id": data["product_id"],
            "event_time": times,
        })

        if keys.duplicated().any():
            raise ValueError("Duplicate event keys.")

        return times

    def _build_pipeline(self):
        numeric_pipeline = Pipeline([
            (
                "imputer",
                SimpleImputer(
                    strategy="median",
                    keep_empty_features=True,
                ),
            ),
            ("scaler", StandardScaler()),
        ])

        categorical_pipeline = Pipeline([
            (
                "encoder",
                OneHotEncoder(
                    handle_unknown="ignore",
                    sparse_output=False,
                ),
            ),
        ])

        preprocessing = ColumnTransformer([
            (
                "numeric",
                numeric_pipeline,
                self.numeric_columns,
            ),
            (
                "categorical",
                categorical_pipeline,
                self.categorical_columns,
            ),
        ])

        config = self.config["model"]

        classifier = LogisticRegression(
            C=float(config["C"]),
            solver=config["solver"],
            max_iter=int(config["max_iter"]),
            class_weight=config["class_weight"],
            random_state=int(config["random_state"]),
        )

        return Pipeline([
            ("preprocessing", preprocessing),
            ("classifier", classifier),
        ])

    def fit(self, train):
        if self.is_fitted_:
            raise RuntimeError(
                "Create a new model for each training fold."
            )

        times = self._get_event_times(train)

        if (times.dt.year >= 2026).any():
            raise ValueError(
                "Final test is locked."
            )

        if self.target_column not in train.columns:
            raise ValueError("Missing BOG target.")

        labels = pd.to_numeric(
            train[self.target_column],
            errors="raise",
        )

        known = labels.notna()

        if not labels[known].isin([0, 1]).all():
            raise ValueError(
                "Expected binary spending labels 0 or 1."
            )

        self.train_n_ = len(train)
        self.labeled_n_ = int(known.sum())
        self.unlabeled_n_ = int((~known).sum())
        self.train_end_ = times.max()

        if self.labeled_n_ == 0:
            raise ValueError(
                "No verified BOG training labels."
            )

        x_train = self._prepare_features(
            train.loc[known]
        )

        y_train = labels.loc[known].astype(int)

        negative_n = int(y_train.eq(0).sum())
        positive_n = int(y_train.eq(1).sum())

        self.class_counts_ = {
            "NO_SPEND": negative_n,
            "SPEND": positive_n,
        }

        alpha = float(
            self.config["baseline"]["smoothing_alpha"]
        )

        if not np.isfinite(alpha) or alpha <= 0:
            raise ValueError("Invalid smoothing alpha.")

        self.frequency_ = (
            (positive_n + alpha)
            / (self.labeled_n_ + 2 * alpha)
        )

        min_samples = int(
            self.config["model"]["min_labeled_samples"]
        )

        min_per_class = int(
            self.config["model"]["min_samples_per_class"]
        )

        if self.method == "logistic_regression":

            if self.labeled_n_ < min_samples:
                self.used_fallback_ = True
                self.fallback_reason_ = (
                    "insufficient_labeled_samples"
                )

            elif min(
                negative_n,
                positive_n,
            ) < min_per_class:

                self.used_fallback_ = True
                self.fallback_reason_ = (
                    "insufficient_class_support"
                )

            else:
                self.pipeline_ = self._build_pipeline()

                self.pipeline_.fit(
                    x_train,
                    y_train,
                )

        self.is_fitted_ = True

        return self

    def predict(self, data):
        if not self.is_fitted_:
            raise RuntimeError("Model is not fitted.")

        times = self._get_event_times(data)

        origins = times - pd.Timedelta(seconds=1)

        if (origins < self.train_end_).any():
            raise ValueError(
                "Prediction origin precedes training cutoff."
            )

        x = self._prepare_features(data)

        if self.pipeline_ is None:
            probabilities = np.full(
                len(data),
                self.frequency_,
                dtype=float,
            )

        else:
            classifier = self.pipeline_.named_steps[
                "classifier"
            ]

            positive_index = int(
                np.flatnonzero(
                    classifier.classes_ == 1
                )[0]
            )

            probabilities = self.pipeline_.predict_proba(
                x
            )[:, positive_index]

        if not np.isfinite(probabilities).all():
            raise ValueError("Non-finite probabilities.")

        if (
            (probabilities < 0)
            | (probabilities > 1)
        ).any():
            raise ValueError("Invalid probabilities.")

        result = pd.DataFrame({
            "product_id": data["product_id"].to_numpy(),
            "effective_at_local": times.to_numpy(),
            "forecast_origin_local": origins.to_numpy(),
            "model_name": self.model_name,
            "model_version": self.model_version,
            "p_spend": probabilities,
            "p_no_spend": 1.0 - probabilities,
            "p_no_action": np.nan,
            "p_contribute": np.nan,
            "predicted_spend": (
                probabilities >= self.threshold
            ).astype(int),
            "used_fallback": self.used_fallback_,
            "fallback_reason": self.fallback_reason_,
            "probability_status": "provisional_binary",
            "calibration_verified": False,
            "point_in_time_verified": False,
        })

        return result