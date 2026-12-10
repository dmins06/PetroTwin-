
"""TreeSHAP explanations for PetroTwin M4 T33."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import shap
import yaml

from petrotwin.models.xgboost import XGBoostModel

DEFAULT_CONFIG = Path("configs/explainability.yaml")

KEYS = [
    "product_id",
    "effective_at_local",
]


def get_feature_group(feature_name: str) -> str:
    """Map model features to interpretable feature groups."""

    if feature_name.startswith("product_id_"):
        return "product_identity"

    if feature_name.startswith("brent_vnd_"):
        return "combined_market"

    if feature_name.startswith("brent_usd_per_barrel"):
        return "brent"

    if feature_name.startswith("usd_vnd_rate"):
        return "exchange_rate"

    if feature_name.startswith("price_value"):
        return "domestic_price_history"

    return "other"


class XGBoostSHAPExplainer:
    """Explain direct XGBoost predictions using TreeSHAP."""

    def __init__(
        self,
        model: XGBoostModel,
        config_path: str | Path = DEFAULT_CONFIG,
    ):

        if not isinstance(model, XGBoostModel):
            raise TypeError(
                "Expected a fitted XGBoostModel."
            )

        if not model.is_fitted_:
            raise RuntimeError(
                "Fit the XGBoost model before creating SHAP explainer."
            )

        self.config = yaml.safe_load(
            Path(config_path).read_text(
                encoding="utf-8"
            )
        )

        self.model = model

        self.feature_names = list(
            model.input_feature_names_
        )

        if not self.feature_names:
            raise ValueError(
                "Model feature names are unavailable."
            )

        if len(set(self.feature_names)) != len(
            self.feature_names
        ):
            raise ValueError(
                "Duplicate model feature names."
            )

        expected_version = self.config[
            "model"
        ]["model_version"]

        if model.model_version != expected_version:
            raise ValueError(
                "Unexpected model version."
            )

        settings = self.config["explainer"]

        self.absolute_tolerance = float(
            settings["additivity_absolute_tolerance"]
        )

        self.relative_tolerance = float(
            settings["additivity_relative_tolerance"]
        )

        self.top_k = int(
            self.config["reporting"][
                "top_k_local_features"
            ]
        )

        if self.top_k < 1:
            raise ValueError(
                "top_k_local_features must be positive."
            )

        if (
            not np.isfinite(self.absolute_tolerance)
            or self.absolute_tolerance < 0
            or not np.isfinite(self.relative_tolerance)
            or self.relative_tolerance < 0
        ):
            raise ValueError(
                "Invalid additivity tolerance."
            )

        self.explainer_ = shap.TreeExplainer(
            model.model_,
            feature_perturbation=settings[
                "feature_perturbation"
            ],
            model_output=settings["model_output"],
        )

    def _validate_matrix(
        self,
        matrix: np.ndarray,
    ) -> np.ndarray:

        matrix = np.asarray(
            matrix,
            dtype=np.float32,
        )

        if matrix.ndim != 2:
            raise ValueError(
                "Expected a two-dimensional feature matrix."
            )

        if matrix.shape[1] != len(
            self.feature_names
        ):
            raise ValueError(
                "Feature matrix width does not match model."
            )

        if np.isinf(matrix).any():
            raise ValueError(
                "Feature matrix contains infinite values."
            )

        return matrix

    def _validate_additivity(
        self,
        predictions: np.ndarray,
        base_values: np.ndarray,
        shap_values: np.ndarray,
    ) -> np.ndarray:

        reconstructed = (
            base_values
            + shap_values.sum(
                axis=1,
                dtype=np.float64,
            )
        )

        errors = np.abs(
            reconstructed - predictions
        )

        if not np.isfinite(errors).all():
            raise ValueError(
                "Non-finite SHAP additivity errors."
            )

        if not np.allclose(
            reconstructed,
            predictions,
            atol=self.absolute_tolerance,
            rtol=self.relative_tolerance,
        ):
            raise ValueError(
                "SHAP additivity check failed. "
                f"Maximum error: {errors.max():.8f}"
            )

        return errors

    def explain(
        self,
        data: pd.DataFrame,
        *,
        enforce_final_test_lock: bool = True,
    ) -> tuple[pd.DataFrame, pd.DataFrame]:
        """
        Return prediction-level and feature-level explanations.

        The model history is not updated by this method.
        """

        features, matrix = (
            self.model.prepare_prediction_matrix(data)
        )

        matrix = self._validate_matrix(matrix)

        event_times = pd.to_datetime(
            features["effective_at_local"],
            utc=True,
        ).dt.tz_convert(
            "Asia/Ho_Chi_Minh"
        )

        if enforce_final_test_lock and event_times.dt.year.ge(2026).any():
            raise ValueError(
                "Final test is locked."
            )

        predictions = self.model.predict(data)

        if len(predictions) != len(matrix):
            raise ValueError(
                "Prediction and matrix row count mismatch."
            )

        pd.testing.assert_frame_equal(
            predictions[KEYS].reset_index(drop=True),
            features[KEYS].reset_index(drop=True),
            check_dtype=False,
        )

        direct_mask = (
            ~predictions["used_fallback"]
            .astype(bool)
            .to_numpy()
        )

        direct_indices = np.flatnonzero(
            direct_mask
        )

        shap_by_index = {}
        base_by_index = {}
        error_by_index = {}

        if len(direct_indices) > 0:

            direct_matrix = matrix[
                direct_indices
            ]

            raw_predictions = np.asarray(
                self.model.model_.predict(
                    direct_matrix
                ),
                dtype=np.float64,
            ).reshape(-1)

            reported_predictions = (
                predictions.iloc[direct_indices][
                    "y_pred"
                ].to_numpy(dtype=float)
            )

            if not np.allclose(
                raw_predictions,
                reported_predictions,
                atol=0.01,
                rtol=0.0,
            ):
                raise ValueError(
                    "Direct prediction mismatch."
                )

            shap_values = np.asarray(
                self.explainer_.shap_values(
                    direct_matrix,
                    check_additivity=False,
                ),
                dtype=np.float64,
            )

            if shap_values.shape != direct_matrix.shape:
                raise ValueError(
                    "Unexpected SHAP output shape."
                )

            if not np.isfinite(shap_values).all():
                raise ValueError(
                    "Non-finite SHAP values."
                )

            expected_value = np.asarray(
                self.explainer_.expected_value,
                dtype=np.float64,
            ).reshape(-1)

            if expected_value.size != 1:
                raise ValueError(
                    "Expected one regression base value."
                )

            base_values = np.full(
                len(direct_indices),
                expected_value[0],
                dtype=np.float64,
            )

            errors = self._validate_additivity(
                reported_predictions,
                base_values,
                shap_values,
            )

            for position, row_index in enumerate(
                direct_indices
            ):
                shap_by_index[row_index] = (
                    shap_values[position]
                )

                base_by_index[row_index] = (
                    float(base_values[position])
                )

                error_by_index[row_index] = (
                    float(errors[position])
                )

        prediction_rows = []
        feature_rows = []

        metadata_columns = [
            "unit_code",
            "brent_observation_date",
            "fx_observation_date",
        ]

        available_columns = [
            column
            for column in metadata_columns
            if column in data.columns
        ]

        metadata = data[
            KEYS + available_columns
        ].copy()

        metadata["effective_at_local"] = (
            pd.to_datetime(
                metadata["effective_at_local"],
                utc=True,
            ).dt.tz_convert(
                "Asia/Ho_Chi_Minh"
            )
        )

        metadata = predictions[KEYS].merge(
            metadata,
            on=KEYS,
            how="left",
            validate="one_to_one",
        )

        for i, prediction in (
            predictions.reset_index(drop=True)
            .iterrows()
        ):

            row = prediction.to_dict()

            row["model_name"] = self.config[
                "model"
            ]["model_name"]

            row["unit_code"] = (
                metadata.iloc[i].get(
                    "unit_code",
                    None,
                )
            )

            row["explanation_method"] = (
                "tree_shap"
            )

            row["causal_interpretation"] = False

            row["point_in_time_verified"] = False

            row["production_ready"] = False

            row["feature_count"] = len(
                self.feature_names
            )

            row["missing_feature_count"] = int(
                np.isnan(matrix[i]).sum()
            )

            row["missing_feature_rate"] = float(
                np.isnan(matrix[i]).mean()
            )

            origin_date = (
                pd.Timestamp(
                    row["forecast_origin_local"]
                )
                .tz_localize(None)
                .normalize()
            )

            for feature_name, date_column, age_column in [
                (
                    "brent_usd_per_barrel",
                    "brent_observation_date",
                    "brent_age_days",
                ),
                (
                    "usd_vnd_rate",
                    "fx_observation_date",
                    "fx_age_days",
                ),
            ]:

                observed = metadata.iloc[i].get(
                    date_column,
                    None,
                )

                if pd.isna(observed):
                    age = np.nan

                else:
                    observed_date = pd.Timestamp(
                        observed
                    )

                    if observed_date.tzinfo is not None:
                        observed_date = (
                            observed_date.tz_localize(None)
                        )

                    age = (
                        origin_date
                        - observed_date.normalize()
                    ).days

                row[age_column] = age

                if feature_name in self.feature_names:

                    feature_index = (
                        self.feature_names.index(
                            feature_name
                        )
                    )

                    row[
                        f"{feature_name}_missing"
                    ] = bool(
                        np.isnan(
                            matrix[i, feature_index]
                        )
                    )

                else:
                    row[
                        f"{feature_name}_missing"
                    ] = True

            if not direct_mask[i]:

                row["explanation_status"] = (
                    "fallback_not_explained"
                )

                row["base_value"] = np.nan
                row["shap_sum"] = np.nan
                row["reconstructed_prediction"] = np.nan
                row["additivity_error"] = np.nan
                row["additivity_pass"] = None
                row["top_positive_feature"] = None
                row["top_negative_feature"] = None

                prediction_rows.append(row)

                continue

            values = shap_by_index[i]

            base_value = base_by_index[i]

            shap_sum = float(
                values.sum(dtype=np.float64)
            )

            row["explanation_status"] = "explained"

            row["base_value"] = base_value

            row["shap_sum"] = shap_sum

            row["reconstructed_prediction"] = (
                base_value + shap_sum
            )

            row["additivity_error"] = (
                error_by_index[i]
            )

            row["additivity_pass"] = True

            positive = np.flatnonzero(
                values > 0
            )

            negative = np.flatnonzero(
                values < 0
            )

            row["top_positive_feature"] = (
                self.feature_names[
                    positive[
                        np.argmax(values[positive])
                    ]
                ]
                if len(positive)
                else None
            )

            row["top_negative_feature"] = (
                self.feature_names[
                    negative[
                        np.argmin(values[negative])
                    ]
                ]
                if len(negative)
                else None
            )

            ranking = np.argsort(
                -np.abs(values),
                kind="stable",
            )

            for rank, feature_index in enumerate(
                ranking,
                start=1,
            ):

                feature_name = (
                    self.feature_names[
                        feature_index
                    ]
                )

                feature_value = float(
                    matrix[i, feature_index]
                )

                shap_value = float(
                    values[feature_index]
                )

                feature_rows.append({
                    "product_id": row[
                        "product_id"
                    ],
                    "effective_at_local": row[
                        "effective_at_local"
                    ],
                    "forecast_origin_local": row[
                        "forecast_origin_local"
                    ],
                    "model_name": row[
                        "model_name"
                    ],
                    "model_version": row[
                        "model_version"
                    ],
                    "unit_code": row[
                        "unit_code"
                    ],
                    "feature_name": feature_name,
                    "feature_group": get_feature_group(
                        feature_name
                    ),
                    "feature_value": feature_value,
                    "feature_missing": bool(
                        np.isnan(feature_value)
                    ),
                    "shap_value": shap_value,
                    "abs_shap_value": abs(
                        shap_value
                    ),
                    "direction": (
                        "increase"
                        if shap_value > 0
                        else "decrease"
                        if shap_value < 0
                        else "neutral"
                    ),
                    "rank": rank,
                    "is_top_k": rank <= self.top_k,
                    "base_value": base_value,
                    "y_pred": row["y_pred"],
                    "causal_interpretation": False,
                })

            prediction_rows.append(row)

        feature_columns = [
            "product_id",
            "effective_at_local",
            "forecast_origin_local",
            "model_name",
            "model_version",
            "unit_code",
            "feature_name",
            "feature_group",
            "feature_value",
            "feature_missing",
            "shap_value",
            "abs_shap_value",
            "direction",
            "rank",
            "is_top_k",
            "base_value",
            "y_pred",
            "causal_interpretation",
        ]

        return (
            pd.DataFrame(prediction_rows),
            pd.DataFrame(
                feature_rows,
                columns=feature_columns,
            ),
        )


def calculate_global_importance(
    feature_explanations: pd.DataFrame,
    group_columns: list[str] | None = None,
) -> pd.DataFrame:
    """Aggregate mean absolute SHAP contributions."""

    group_columns = list(
        group_columns or []
    )

    keys = list(dict.fromkeys(
        group_columns
        + [
            "unit_code",
            "feature_name",
            "feature_group",
        ]
    ))

    if feature_explanations.empty:
        raise ValueError(
            "No feature explanations available."
        )

    result = (
        feature_explanations
        .groupby(
            keys,
            dropna=False,
        )
        .agg(
            mean_abs_shap=(
                "abs_shap_value",
                "mean",
            ),
            mean_shap=(
                "shap_value",
                "mean",
            ),
            std_shap=(
                "shap_value",
                "std",
            ),
            sample_count=(
                "shap_value",
                "size",
            ),
            missing_count=(
                "feature_missing",
                "sum",
            ),
            missing_rate=(
                "feature_missing",
                "mean",
            ),
        )
        .reset_index()
    )

    rank_groups = list(dict.fromkeys(
        group_columns + ["unit_code"]
    ))

    totals = result.groupby(
        rank_groups,
        dropna=False,
    )["mean_abs_shap"].transform("sum")

    result["importance_share_pct"] = np.divide(
        result["mean_abs_shap"].to_numpy() * 100,
        totals.to_numpy(),
        out=np.zeros(len(result)),
        where=totals.to_numpy() > 0,
    )

    result["importance_rank"] = (
        result.groupby(
            rank_groups,
            dropna=False,
        )["mean_abs_shap"]
        .rank(
            method="min",
            ascending=False,
        )
        .astype(int)
    )

    return result.sort_values(
        rank_groups + [
            "importance_rank",
            "feature_name",
        ]
    ).reset_index(drop=True)


def calculate_feature_group_importance(
    feature_explanations: pd.DataFrame,
    group_columns: list[str] | None = None,
) -> pd.DataFrame:
    """Aggregate signed contributions by feature group."""

    group_columns = list(
        group_columns or []
    )

    if feature_explanations.empty:
        raise ValueError(
            "No feature explanations available."
        )

    event_keys = list(dict.fromkeys(
        group_columns
        + [
            "unit_code",
            "product_id",
            "effective_at_local",
            "feature_group",
        ]
    ))

    event_groups = (
        feature_explanations.groupby(
            event_keys,
            dropna=False,
        )["shap_value"]
        .sum()
        .reset_index(
            name="group_shap_value"
        )
    )

    event_groups[
        "abs_group_shap_value"
    ] = event_groups[
        "group_shap_value"
    ].abs()

    keys = list(dict.fromkeys(
        group_columns
        + [
            "unit_code",
            "feature_group",
        ]
    ))

    result = (
        event_groups.groupby(
            keys,
            dropna=False,
        )
        .agg(
            mean_abs_group_shap=(
                "abs_group_shap_value",
                "mean",
            ),
            mean_group_shap=(
                "group_shap_value",
                "mean",
            ),
            sample_count=(
                "group_shap_value",
                "size",
            ),
        )
        .reset_index()
    )

    rank_groups = list(dict.fromkeys(
        group_columns + ["unit_code"]
    ))

    result["importance_rank"] = (
        result.groupby(
            rank_groups,
            dropna=False,
        )["mean_abs_group_shap"]
        .rank(
            method="min",
            ascending=False,
        )
        .astype(int)
    )

    return result.sort_values(
        rank_groups + [
            "importance_rank",
            "feature_group",
        ]
    ).reset_index(drop=True)
