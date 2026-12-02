
"""T33 SHAP benchmark for the selected XGBoost model."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import shap
import xgboost
import yaml

from petrotwin.evaluation.model_benchmark import (
    file_sha256,
    load_development_data,
)

from petrotwin.evaluation.splits import (
    iter_validation_splits,
)

from petrotwin.models.xgboost import XGBoostModel

from petrotwin.models.explainability import (
    XGBoostSHAPExplainer,
    calculate_global_importance,
    calculate_feature_group_importance,
)


DEFAULT_CONFIG = Path("configs/explainability.yaml")

KEYS = [
    "mode",
    "fold_id",
    "product_id",
    "effective_at_local",
]

EVENT_KEYS = [
    "product_id",
    "effective_at_local",
]

FUEL_OIL_PRODUCT = "fuel_oil_35s"


def load_config(
    config_path: str | Path = DEFAULT_CONFIG,
) -> dict:

    config = yaml.safe_load(
        Path(config_path).read_text(
            encoding="utf-8"
        )
    )

    if config["schema_version"] != (
        "petrotwin-explainability-v1"
    ):
        raise ValueError(
            "Unsupported explainability configuration."
        )

    if not config["evaluation"]["final_test_locked"]:
        raise ValueError(
            "Final test must remain locked."
        )

    return config


def normalize_times(
    data: pd.DataFrame,
) -> pd.DataFrame:

    result = data.copy()

    for column in [
        "effective_at_local",
        "forecast_origin_local",
    ]:

        if column in result.columns:

            result[column] = pd.to_datetime(
                result[column],
                utc=True,
                errors="raise",
            ).dt.tz_convert(
                "Asia/Ho_Chi_Minh"
            )

            if result[column].isna().any():
                raise ValueError(
                    f"Missing timestamp: {column}"
                )

    return result


def load_reference_predictions(
    config: dict,
) -> tuple[pd.DataFrame, dict]:

    inputs = config["inputs"]

    decision = json.loads(
        Path(
            inputs["selection_decision"]
        ).read_text(
            encoding="utf-8"
        )
    )

    target_entry = decision["primary_model"]
    if target_entry["model_name"] != config["model"]["model_name"]:
        backup_entry = decision.get("backup_model") or {}
        if backup_entry.get("model_name") == config["model"]["model_name"]:
            target_entry = backup_entry

    for key in [
        "model_name",
        "model_family",
        "model_version",
    ]:

        if target_entry[key] != config["model"][key]:
            raise ValueError(
                f"T32 selection mismatch: {key}"
            )

    if decision["dataset_run_id"] != (
        config["dataset_run_id"]
    ):
        raise ValueError(
            "T32 dataset run mismatch."
        )

    if not decision["final_test_locked"]:
        raise ValueError(
            "T32 final test must remain locked."
        )

    reference = pd.read_csv(
        inputs["reference_predictions"]
    )

    reference = reference.loc[
        reference["model_name"].eq(
            target_entry["model_name"]
        )
    ].copy()

    reference = normalize_times(reference)

    if len(reference) != config["evaluation"][
        "expected_total_predictions"
    ]:
        raise ValueError(
            "Unexpected reference prediction count."
        )

    if reference.duplicated(KEYS).any():
        raise ValueError(
            "Duplicate reference prediction keys."
        )

    if not reference["model_version"].eq(
        target_entry["model_version"]
    ).all():
        raise ValueError(
            "Reference model version mismatch."
        )

    if not reference["dataset_run_id"].eq(
        config["dataset_run_id"]
    ).all():
        raise ValueError(
            "Reference dataset run mismatch."
        )

    if reference[
        "effective_at_local"
    ].dt.year.ge(2026).any():
        raise ValueError(
            "Final test predictions are forbidden."
        )

    return reference, decision


def evaluate_fold(
    fold,
    mode: str,
    config: dict,
    config_path: str | Path,
) -> tuple[pd.DataFrame, pd.DataFrame]:

    train = normalize_times(
        fold.train_df
    )

    evaluation = normalize_times(
        fold.eval_df
    )

    if (
        train["effective_at_local"].dt.year.ge(2026).any()
        or evaluation[
            "effective_at_local"
        ].dt.year.ge(2026).any()
    ):
        raise ValueError(
            "Final test is locked."
        )

    if train["effective_at_local"].max() >= (
        evaluation["effective_at_local"].min()
    ):
        raise ValueError(
            "Training and evaluation overlap."
        )

    model = XGBoostModel(
        config["inputs"]["model_config"]
    )

    model.fit(train)

    explainer = XGBoostSHAPExplainer(
        model,
        config_path=config_path,
    )

    local_frames = []
    feature_frames = []

    input_columns = list(dict.fromkeys(
        EVENT_KEYS
        + model.market_columns
        + list(
            model.market_date_columns.values()
        )
        + ["unit_code"]
    ))

    for _, event in evaluation.groupby(
        "effective_at_local",
        sort=True,
    ):

        inputs = event[
            input_columns
        ].copy()

        # Explain before observing current actual prices.
        local, features = explainer.explain(
            inputs
        )

        actuals = event[
            EVENT_KEYS + ["price_value"]
        ].rename(
            columns={
                "price_value": "y_true"
            }
        )

        local = local.merge(
            actuals,
            on=EVENT_KEYS,
            how="left",
            validate="one_to_one",
        )

        for frame in [
            local,
            features,
        ]:

            frame["mode"] = mode

            frame["fold_id"] = fold.fold_id

            frame["dataset_run_id"] = (
                config["dataset_run_id"]
            )

            frame["training_end_local"] = (
                train["effective_at_local"].max()
            )

        local_frames.append(local)

        if not features.empty:
            feature_frames.append(features)

        # Reveal actual prices only after explanation.
        model.update(event)

    local = pd.concat(
        local_frames,
        ignore_index=True,
    )

    features = (
        pd.concat(
            feature_frames,
            ignore_index=True,
        )
        if feature_frames
        else pd.DataFrame()
    )

    if len(local) != len(evaluation):
        raise ValueError(
            "Fold explanation row count mismatch."
        )

    print(
        f"PASS {mode} / {fold.fold_id}: "
        f"{len(local)} predictions, "
        f"{local['explanation_status'].eq('explained').sum()} explained, "
        f"{local['used_fallback'].sum()} fallback"
    )

    return local, features


def validate_reference_match(
    local: pd.DataFrame,
    reference: pd.DataFrame,
    config: dict,
) -> float:

    local = normalize_times(local)

    reference = normalize_times(reference)

    if local.duplicated(KEYS).any():
        raise ValueError(
            "Duplicate local explanation keys."
        )

    compare_columns = KEYS + [
        "model_version",
        "forecast_origin_local",
        "unit_code",
        "y_true",
        "y_pred",
        "used_fallback",
    ]

    comparison = local[
        compare_columns
    ].merge(
        reference[compare_columns],
        on=KEYS,
        how="outer",
        suffixes=("_shap", "_reference"),
        indicator=True,
        validate="one_to_one",
    )

    if not comparison["_merge"].eq(
        "both"
    ).all():
        raise ValueError(
            "SHAP and T32 prediction keys differ."
        )

    for column in [
        "model_version",
        "forecast_origin_local",
        "unit_code",
        "used_fallback",
    ]:

        if not comparison[
            f"{column}_shap"
        ].eq(
            comparison[
                f"{column}_reference"
            ]
        ).all():
            raise ValueError(
                f"T32 reference mismatch: {column}"
            )

    np.testing.assert_allclose(
        comparison["y_true_shap"],
        comparison["y_true_reference"],
        atol=0.0,
        rtol=0.0,
    )

    errors = np.abs(
        comparison["y_pred_shap"]
        - comparison["y_pred_reference"]
    )

    tolerance = config["evaluation"][
        "reference_prediction_absolute_tolerance"
    ]

    if (
        not np.isfinite(errors).all()
        or errors.gt(tolerance).any()
    ):
        raise ValueError(
            "T32 prediction reproduction failed. "
            f"Maximum error: {errors.max()}"
        )

    return float(errors.max())


def validate_explanations(
    local: pd.DataFrame,
    features: pd.DataFrame,
    config: dict,
) -> None:

    local = normalize_times(local)

    features = normalize_times(features)

    expected = config["evaluation"][
        "expected_total_predictions"
    ]

    if len(local) != expected:
        raise ValueError(
            "Unexpected explanation count."
        )

    if local.duplicated(KEYS).any():
        raise ValueError(
            "Duplicate explanation keys."
        )

    if features.duplicated(
        KEYS + ["feature_name"]
    ).any():
        raise ValueError(
            "Duplicate feature attribution keys."
        )

    expected_per_mode = config[
        "evaluation"
    ]["expected_predictions_per_mode"]

    counts = local.groupby("mode").size()

    if set(counts.index) != set(
        config["evaluation"]["modes"]
    ):
        raise ValueError(
            "Unexpected evaluation modes."
        )

    if not counts.eq(
        expected_per_mode
    ).all():
        raise ValueError(
            "Unexpected per-mode prediction counts."
        )

    for frame in [
        local,
        features,
    ]:

        if frame[
            "effective_at_local"
        ].dt.year.ge(2026).any():
            raise ValueError(
                "Final test data is forbidden."
            )

        origins = (
            frame["effective_at_local"]
            - pd.Timedelta(seconds=1)
        )

        if not frame[
            "forecast_origin_local"
        ].eq(origins).all():
            raise ValueError(
                "Invalid forecast origin."
            )

        if frame[
            "causal_interpretation"
        ].any():
            raise ValueError(
                "Causal claims are forbidden."
            )

    direct = local.loc[
        ~local["used_fallback"].astype(bool)
    ].copy()

    fallback = local.loc[
        local["used_fallback"].astype(bool)
    ].copy()

    if not direct[
        "explanation_status"
    ].eq("explained").all():
        raise ValueError(
            "Direct prediction is not explained."
        )

    if not fallback[
        "explanation_status"
    ].eq("fallback_not_explained").all():
        raise ValueError(
            "Invalid fallback explanation status."
        )

    null_columns = [
        "base_value",
        "shap_sum",
        "reconstructed_prediction",
        "additivity_error",
    ]

    if fallback[
        null_columns
    ].notna().any().any():
        raise ValueError(
            "Fallback must not contain SHAP values."
        )

    if direct.empty or features.empty:
        raise ValueError(
            "No direct explanations available."
        )

    if not np.isfinite(
        features["shap_value"]
    ).all():
        raise ValueError(
            "Non-finite feature attributions."
        )

    if not features[
        "feature_missing"
    ].eq(
        features["feature_value"].isna()
    ).all():
        raise ValueError(
            "Feature missingness mismatch."
        )

    np.testing.assert_allclose(
        features["abs_shap_value"],
        features["shap_value"].abs(),
        atol=1e-10,
        rtol=0.0,
    )

    aggregate = (
        features.groupby(
            KEYS,
            dropna=False,
        )
        .agg(
            feature_rows=(
                "feature_name",
                "size",
            ),
            feature_shap_sum=(
                "shap_value",
                "sum",
            ),
            missing_rows=(
                "feature_missing",
                "sum",
            ),
            top_k_rows=(
                "is_top_k",
                "sum",
            ),
        )
        .reset_index()
    )

    checked = direct.merge(
        aggregate,
        on=KEYS,
        how="outer",
        indicator=True,
        validate="one_to_one",
    )

    if not checked["_merge"].eq(
        "both"
    ).all():
        raise ValueError(
            "Feature explanations do not match direct predictions."
        )

    if not checked[
        "feature_rows"
    ].eq(
        checked["feature_count"]
    ).all():
        raise ValueError(
            "Incomplete feature explanations."
        )

    if not checked[
        "missing_rows"
    ].eq(
        checked["missing_feature_count"]
    ).all():
        raise ValueError(
            "Missing feature count mismatch."
        )

    expected_top_k = np.minimum(
        checked["feature_count"],
        config["reporting"][
            "top_k_local_features"
        ],
    )

    if not checked[
        "top_k_rows"
    ].eq(expected_top_k).all():
        raise ValueError(
            "Invalid local top-k feature count."
        )

    np.testing.assert_allclose(
        checked["feature_shap_sum"],
        checked["shap_sum"],
        atol=1e-8,
        rtol=0.0,
    )

    reconstructed = (
        checked["base_value"]
        + checked["feature_shap_sum"]
    )

    tolerance = config["explainer"][
        "additivity_absolute_tolerance"
    ]

    np.testing.assert_allclose(
        reconstructed,
        checked["y_pred"],
        atol=tolerance,
        rtol=0.0,
    )

    if not direct[
        "additivity_pass"
    ].eq(True).all():
        raise ValueError(
            "Additivity check failed."
        )

    print("Explanation integrity: PASS")


def build_coverage_report(
    local: pd.DataFrame,
) -> pd.DataFrame:

    data = local.copy()

    data["is_explained"] = data[
        "explanation_status"
    ].eq("explained")

    result = (
        data.groupby(
            ["mode", "fold_id", "unit_code"],
            dropna=False,
        )
        .agg(
            prediction_count=(
                "product_id",
                "size",
            ),
            explained_count=(
                "is_explained",
                "sum",
            ),
            fallback_count=(
                "used_fallback",
                "sum",
            ),
            max_additivity_error=(
                "additivity_error",
                "max",
            ),
            mean_additivity_error=(
                "additivity_error",
                "mean",
            ),
            mean_missing_feature_rate=(
                "missing_feature_rate",
                "mean",
            ),
            max_brent_age_days=(
                "brent_age_days",
                "max",
            ),
            max_fx_age_days=(
                "fx_age_days",
                "max",
            ),
            brent_missing_count=(
                "brent_usd_per_barrel_missing",
                "sum",
            ),
            fx_missing_count=(
                "usd_vnd_rate_missing",
                "sum",
            ),
        )
        .reset_index()
    )

    result["explanation_coverage"] = (
        result["explained_count"]
        / result["prediction_count"]
    )

    return result


def run_shap_benchmark(
    config_path: str | Path = DEFAULT_CONFIG,
) -> dict:

    config_path = Path(config_path)

    config = load_config(config_path)

    reference, decision = (
        load_reference_predictions(config)
    )

    development, dataset_metadata = (
        load_development_data(
            Path(config["processed_dir"]),
            config["dataset_run_id"],
        )
    )

    development = normalize_times(
        development
    )

    if len(development) != 1148:
        raise ValueError(
            "Unexpected development snapshot."
        )

    if development[
        "effective_at_local"
    ].dt.year.ge(2026).any():
        raise ValueError(
            "Final test must remain locked."
        )

    local_frames = []
    feature_frames = []

    print("\n=== T33 SHAP BENCHMARK ===")

    for mode in config["evaluation"]["modes"]:

        folds = iter_validation_splits(
            development,
            config_path=config["inputs"][
                "validation_config"
            ],
            mode=mode,
        )

        for fold in folds:

            local, features = evaluate_fold(
                fold,
                mode,
                config,
                config_path,
            )

            local_frames.append(local)

            if not features.empty:
                feature_frames.append(features)

    local = pd.concat(
        local_frames,
        ignore_index=True,
    )

    features = pd.concat(
        feature_frames,
        ignore_index=True,
    )

    local = normalize_times(local)

    features = normalize_times(features)

    reference_error = validate_reference_match(
        local,
        reference,
        config,
    )

    print(
        "T32 reference reproduction: PASS"
    )

    validate_explanations(
        local,
        features,
        config,
    )

    # Primary importance scope follows T32.
    primary_features = features.loc[
        ~features["product_id"].isin(
            config["reporting"][
                "excluded_primary_products"
            ]
        )
    ].copy()

    global_importance = (
        calculate_global_importance(
            primary_features,
            group_columns=["mode"],
        )
    )

    per_fold = calculate_global_importance(
        primary_features,
        group_columns=[
            "mode",
            "fold_id",
        ],
    )

    per_product = calculate_global_importance(
        primary_features,
        group_columns=[
            "mode",
            "product_id",
        ],
    )

    # Modes remain separate to avoid combining
    # explanations of the same event from different models.
    group_importance = (
        calculate_feature_group_importance(
            primary_features,
            group_columns=["mode"],
        )
    )

    group_per_fold = (
        calculate_feature_group_importance(
            primary_features,
            group_columns=[
                "mode",
                "fold_id",
            ],
        )
    )

    top_k = features.loc[
        features["is_top_k"].eq(True)
    ].copy()

    fallback = local.loc[
        local["used_fallback"].eq(True)
    ].copy()

    coverage = build_coverage_report(
        local
    )

    explained = local.loc[
        local["explanation_status"].eq(
            "explained"
        )
    ]

    metadata = {
        "schema_version": (
            "petrotwin-shap-benchmark-v1"
        ),
        "created_at_utc": (
            datetime.now(timezone.utc).isoformat()
        ),
        "dataset_run_id": config[
            "dataset_run_id"
        ],
        "dataset_metadata": dataset_metadata,
        "model_name": config["model"][
            "model_name"
        ],
        "model_version": config["model"][
            "model_version"
        ],
        "selection_status": decision["status"],
        "config_sha256": file_sha256(
            config_path
        ),
        "input_sha256": {
            name: file_sha256(Path(path))
            for name, path in config[
                "inputs"
            ].items()
        },
        "shap_version": shap.__version__,
        "xgboost_version": xgboost.__version__,
        "method": "tree_shap",
        "feature_perturbation": (
            config["explainer"][
                "feature_perturbation"
            ]
        ),
        "development_rows": len(development),
        "prediction_rows": len(local),
        "explained_rows": len(explained),
        "fallback_rows": len(fallback),
        "feature_explanation_rows": len(features),
        "top_k_rows": len(top_k),
        "explanation_coverage": (
            len(explained) / len(local)
        ),
        "max_additivity_error": float(
            explained["additivity_error"].max()
        ),
        "max_reference_prediction_error": (
            reference_error
        ),
        "importance_scope": (
            "excluding_fuel_oil"
        ),
        "importance_metric": (
            "mean_absolute_shap"
        ),
        "feature_group_metric": (
            "mean_absolute_signed_group_sum"
        ),
        "final_test_locked": True,
        "independent_test_evaluated": False,
        "point_in_time_verified": False,
        "causal_interpretation": False,
        "production_ready": False,
        "limitations": config["limitations"],
    }

    output_dir = Path(
        config["output_dir"]
    )

    output_dir.mkdir(
        parents=True,
        exist_ok=True,
    )

    reports = {
        "local_explanations.csv": local,
        "feature_explanations.csv": features,
        "local_top_k.csv": top_k,
        "global_importance.csv": global_importance,
        "importance_per_fold.csv": per_fold,
        "importance_per_product.csv": per_product,
        "feature_group_importance.csv": group_importance,
        "feature_group_per_fold.csv": group_per_fold,
        "fallback_manifest.csv": fallback,
        "explanation_coverage.csv": coverage,
    }

    for filename, frame in reports.items():

        frame.to_csv(
            output_dir / filename,
            index=False,
        )

    from petrotwin.models.explainability.explanation_layer import (
        build_automated_explanation,
        compute_fold_rank_stability,
        generate_shap_charts,
    )

    fold_stability = compute_fold_rank_stability(per_fold)
    (output_dir / "fold_rank_stability.json").write_text(
        json.dumps(fold_stability, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )

    # Build a sample of automated explanations (latest explained event per product in expanding mode)
    sample_explanations = []
    local_sample_features = None
    exp_explained = local.loc[
        local["mode"].eq("expanding")
        & local["explanation_status"].eq("explained")
    ].sort_values("effective_at_local")
    for product_id, prod_df in exp_explained.groupby("product_id", sort=True):
        last_row = prod_df.iloc[-1]
        row_features = features.loc[
            features["mode"].eq(last_row["mode"])
            & features["fold_id"].eq(last_row["fold_id"])
            & features["product_id"].eq(last_row["product_id"])
            & features["effective_at_local"].eq(last_row["effective_at_local"])
        ]
        if local_sample_features is None and not row_features.empty:
            local_sample_features = row_features
        sample_explanations.append(
            build_automated_explanation(
                local_row=last_row,
                feature_rows=row_features,
                stability=fold_stability,
            )
        )

    chart_paths = generate_shap_charts(
        global_importance=global_importance,
        group_importance=group_importance,
        local_sample_features=local_sample_features,
        output_dir=Path("reports/figures/t33"),
    )

    (output_dir / "automated_explanations_sample.json").write_text(
        json.dumps(sample_explanations, indent=2, ensure_ascii=False, default=str),
        encoding="utf-8",
    )

    metadata["fold_rank_stability_file"] = "fold_rank_stability.json"
    metadata["fold_rank_stability"] = fold_stability
    metadata["automated_explanations_file"] = "automated_explanations_sample.json"
    metadata["chart_files"] = {
        name: Path(path).as_posix() for name, path in chart_paths.items()
    }

    (
        output_dir / "metadata.json"
    ).write_text(
        json.dumps(
            metadata,
            indent=2,
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    print("\n=== EXPLANATION SUMMARY ===")

    print(
        "Prediction rows:",
        len(local),
    )

    print(
        "Explained rows:",
        len(explained),
    )

    print(
        "Fallback rows:",
        len(fallback),
    )

    print(
        "Feature explanation rows:",
        len(features),
    )

    print(
        "Top-k rows:",
        len(top_k),
    )

    print(
        "Maximum additivity error:",
        metadata["max_additivity_error"],
    )

    print(
        "Maximum T32 reference error:",
        reference_error,
    )

    print("\n=== GLOBAL IMPORTANCE ===")

    for mode in config["evaluation"]["modes"]:

        print(f"\nMode: {mode}")

        print(
            global_importance.loc[
                global_importance["mode"].eq(mode)
            ][[
                "feature_name",
                "mean_abs_shap",
                "importance_share_pct",
                "importance_rank",
            ]].head(10).to_string(index=False)
        )

    print("\n=== FEATURE GROUP IMPORTANCE ===")

    print(
        group_importance.to_string(
            index=False
        )
    )

    print(
        "\nReports:",
        output_dir,
    )

    print("T33 SHAP BENCHMARK PASS")

    return metadata


if __name__ == "__main__":

    run_shap_benchmark()
