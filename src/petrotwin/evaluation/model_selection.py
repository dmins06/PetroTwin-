
"""PetroTwin M4 T32 - Model evaluation and selection."""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import yaml

from petrotwin.evaluation.model_benchmark import (
    calculate_group_metrics,
    file_sha256,
)


DEFAULT_CONFIG = "configs/model_selection.yaml"

KEY_COLUMNS = [
    "mode",
    "fold_id",
    "product_id",
    "effective_at_local",
]

COMMON_COLUMNS = [
    *KEY_COLUMNS,
    "model_name",
    "model_version",
    "model_family",
    "source_task",
    "dataset_run_id",
    "forecast_origin_local",
    "unit_code",
    "horizon",
    "y_true",
    "y_pred",
    "y_prev",
    "used_fallback",
]


def load_yaml(path):
    return yaml.safe_load(
        Path(path).read_text(encoding="utf-8")
    )


def load_json(path):
    return json.loads(
        Path(path).read_text(encoding="utf-8")
    )


def normalize_predictions(
    predictions,
    source_task,
    dataset_run_id,
):
    data = predictions.copy()

    data["effective_at_local"] = pd.to_datetime(
        data["effective_at_local"],
        utc=True,
    ).dt.tz_convert("Asia/Ho_Chi_Minh")

    expected_origins = (
        data["effective_at_local"]
        - pd.Timedelta(seconds=1)
    )

    if "forecast_origin_local" in data.columns:
        actual_origins = pd.to_datetime(
            data["forecast_origin_local"],
            utc=True,
        ).dt.tz_convert("Asia/Ho_Chi_Minh")

        if not actual_origins.eq(
            expected_origins
        ).all():
            raise ValueError(
                "Unexpected forecast origin."
            )

    data["forecast_origin_local"] = expected_origins

    if "dataset_run_id" in data.columns:
        if not data["dataset_run_id"].eq(
            dataset_run_id
        ).all():
            raise ValueError("Dataset run ID mismatch.")

    data["dataset_run_id"] = dataset_run_id
    data["source_task"] = source_task
    data["model_family"] = data["model_name"]

    if source_task == "T30":
        versions = {
            "naive_persistence": "naive-persistence-v1",
            "seasonal_naive": "seasonal-naive-7D-v1",
            "sarimax": "sarimax-v1",
            "xgboost": "xgboost-v1",
        }

        data["model_version"] = data[
            "model_name"
        ].map(versions)

        data["model_name"] = data[
            "model_name"
        ].replace({
            "sarimax": "sarimax_default",
            "xgboost": "xgboost_default",
        })

        data["y_prev"] = data["reference_y_prev"]

    elif source_task == "T31":
        expected_versions = {
            "sarimax": "sarimax-t31-tuned-v1",
            "xgboost": "xgboost-t31-tuned-v1",
        }

        expected = data["model_name"].map(
            expected_versions
        )

        if not data["model_version"].eq(
            expected
        ).all():
            raise ValueError("Model version mismatch.")

        data["model_name"] = data[
            "model_name"
        ].replace({
            "sarimax": "sarimax_tuned",
            "xgboost": "xgboost_tuned",
        })

    else:
        raise ValueError(
            f"Unknown source task: {source_task}"
        )

    if data["model_version"].isna().any():
        raise ValueError("Missing model version.")

    for column in ["y_true", "y_pred", "y_prev"]:
        data[column] = pd.to_numeric(
            data[column],
            errors="raise",
        )

    if not pd.api.types.is_bool_dtype(
        data["used_fallback"]
    ):
        values = (
            data["used_fallback"]
            .astype(str)
            .str.lower()
            .map({"true": True, "false": False})
        )

        if values.isna().any():
            raise ValueError("Invalid fallback flag.")

        data["used_fallback"] = values

    if data["used_fallback"].isna().any():
        raise ValueError("Missing fallback flag.")

    return data[COMMON_COLUMNS].copy()


def validate_comparison(data, config):
    expected_models = set(
        config["selection"]["eligible_models"]
    )

    if set(data["model_name"]) != expected_models:
        raise ValueError("Unexpected model set.")

    if data[KEY_COLUMNS].isna().any().any():
        raise ValueError("Missing evaluation keys.")

    if data.duplicated(
        ["model_name", *KEY_COLUMNS]
    ).any():
        raise ValueError("Duplicate predictions.")

    for column in ["y_true", "y_pred"]:
        if not np.isfinite(data[column]).all():
            raise ValueError(
                f"Non-finite values in {column}."
            )

        if not data[column].gt(0).all():
            raise ValueError(
                f"Non-positive values in {column}."
            )

    if data["unit_code"].isna().any():
        raise ValueError("Missing unit.")

    if not data["horizon"].eq(1).all():
        raise ValueError("Unexpected horizon.")

    if data["effective_at_local"].dt.year.ge(
        2026
    ).any():
        raise ValueError("Final test leakage.")

    if not (
        data["forecast_origin_local"]
        < data["effective_at_local"]
    ).all():
        raise ValueError("Invalid forecast origin.")

    validation = config["validation"]

    modes = [
        validation["primary_mode"],
        validation["supplementary_mode"],
    ]

    expected_n = validation[
        "expected_predictions_per_mode"
    ]

    if set(data["mode"]) != set(modes):
        raise ValueError("Unexpected validation mode.")

    reference = data.loc[
        data["model_name"]
        == config["selection"]["baseline_reference"]
    ].copy()

    reference = reference.set_index(
        KEY_COLUMNS
    ).sort_index()

    for model_name, group in data.groupby(
        "model_name"
    ):
        counts = group.groupby("mode").size()

        if set(counts.index) != set(modes):
            raise ValueError("Missing validation mode.")

        if not counts.eq(expected_n).all():
            raise ValueError("Invalid model coverage.")

        for mode in modes:
            for fold, count in validation[
                "expected_fold_counts"
            ].items():
                fold_id = f"{mode}_fold_{fold}"

                actual_count = len(group.loc[
                    (group["mode"] == mode)
                    & (group["fold_id"] == fold_id)
                ])

                if actual_count != count:
                    raise ValueError(
                        f"Invalid fold count: "
                        f"{model_name}/{fold_id}"
                    )

        current = group.set_index(
            KEY_COLUMNS
        ).sort_index()

        if not current.index.equals(
            reference.index
        ):
            raise ValueError(
                f"Evaluation keys differ: {model_name}"
            )

        for column in ["y_true", "y_prev"]:
            np.testing.assert_allclose(
                current[column].to_numpy(dtype=float),
                reference[column].to_numpy(dtype=float),
                rtol=0,
                atol=1e-8,
                equal_nan=True,
                err_msg=f"{model_name}: {column}",
            )

        for column in [
            "unit_code",
            "horizon",
            "forecast_origin_local",
        ]:
            if not current[column].eq(
                reference[column]
            ).all():
                raise ValueError(
                    f"{model_name}: {column} mismatch."
                )

        print(
            f"PASS {model_name}: "
            f"{len(current)} comparable predictions"
        )

    return True


def create_metric_scopes(data, config):
    excluded = config[
        "metric_scopes"
    ]["excluded_products"]

    primary = data.loc[
        ~data["product_id"].isin(excluded)
    ].copy()

    primary["metric_scope"] = (
        "excluding_fuel_oil"
    )

    supplementary = data.copy()

    supplementary["metric_scope"] = (
        "t25_compatible"
    )

    return pd.concat(
        [primary, supplementary],
        ignore_index=True,
    )


def calculate_reports(data):
    common = [
        "metric_scope",
        "model_name",
        "mode",
        "unit_code",
    ]

    pooled = calculate_group_metrics(
        data,
        common,
    )

    per_fold = calculate_group_metrics(
        data,
        [*common, "fold_id"],
    )

    per_product = calculate_group_metrics(
        data,
        [*common, "product_id"],
    )

    metrics = [
        "mae",
        "rmse",
        "mape",
        "directional_accuracy",
    ]

    summary = (
        per_fold.groupby(
            common,
            dropna=False,
        )[metrics]
        .agg(["mean", "std", "count"])
        .reset_index()
    )

    summary.columns = [
        "_".join(
            str(part)
            for part in column
            if part
        )
        if isinstance(column, tuple)
        else column
        for column in summary.columns
    ]

    return pooled, per_fold, per_product, summary


def add_baseline_comparison(pooled, config):
    data = pooled.copy()

    keys = [
        "metric_scope",
        "mode",
        "unit_code",
    ]

    baseline_name = config[
        "selection"
    ]["baseline_reference"]

    baseline = data.loc[
        data["model_name"] == baseline_name,
        [*keys, "mae"],
    ].rename(
        columns={"mae": "baseline_mae"}
    )

    data = data.merge(
        baseline,
        on=keys,
        how="left",
        validate="many_to_one",
    )

    if data["baseline_mae"].isna().any():
        raise ValueError("Missing baseline metric.")

    data["mae_improvement_pct"] = np.where(
        data["baseline_mae"].gt(0),
        100 * (
            data["baseline_mae"] - data["mae"]
        ) / data["baseline_mae"],
        np.nan,
    )

    data["mae_rank"] = (
        data.groupby(keys)["mae"]
        .rank(method="min")
        .astype(int)
    )

    return data.sort_values(
        [*keys, "mae_rank", "model_name"]
    ).reset_index(drop=True)


def build_ranking(pooled, config):
    primary_scope = config[
        "metric_scopes"
    ]["primary"]

    primary_mode = config[
        "validation"
    ]["primary_mode"]

    rolling_mode = config[
        "validation"
    ]["supplementary_mode"]

    scoped = pooled.loc[
        pooled["metric_scope"] == primary_scope
    ].copy()

    if scoped["unit_code"].nunique() != 1:
        raise ValueError(
            "Selection requires comparable units."
        )

    primary = scoped.loc[
        scoped["mode"] == primary_mode
    ].copy()

    rolling = scoped.loc[
        scoped["mode"] == rolling_mode,
        [
            "model_name",
            "mae",
            "rmse",
            "mae_improvement_pct",
        ],
    ].rename(columns={
        "mae": "rolling_mae",
        "rmse": "rolling_rmse",
        "mae_improvement_pct": (
            "rolling_improvement_pct"
        ),
    })

    ranking = primary.merge(
        rolling,
        on="model_name",
        validate="one_to_one",
    )

    ranking["rolling_worse_than_baseline"] = (
        ranking["rolling_improvement_pct"].lt(0)
    )

    ranking = ranking.sort_values([
        config["selection"]["ranking_metric"],
        *config["selection"]["tie_breakers"],
        "model_name",
    ]).reset_index(drop=True)

    ranking["selection_rank"] = (
        np.arange(len(ranking)) + 1
    )

    return ranking


def select_models(ranking, predictions, config):
    families = (
        predictions[
            ["model_name", "model_family"]
        ]
        .drop_duplicates()
        .set_index("model_name")["model_family"]
        .to_dict()
    )

    baseline_name = config[
        "selection"
    ]["baseline_reference"]

    eligible = ranking.copy()

    if config["selection"][
        "require_baseline_improvement"
    ]:
        eligible = eligible.loc[
            eligible["mae_improvement_pct"].gt(0)
            | eligible["model_name"].eq(baseline_name)
        ]

    if eligible.empty:
        raise ValueError("No eligible model.")

    primary = eligible.iloc[0]

    primary_family = families[
        primary["model_name"]
    ]

    alternatives = eligible.loc[
        eligible["model_name"].map(families)
        != primary_family
    ]

    backup = (
        alternatives.iloc[0]
        if not alternatives.empty
        else None
    )

    def describe(row):
        if row is None:
            return None

        name = row["model_name"]

        versions = predictions.loc[
            predictions["model_name"] == name,
            "model_version",
        ].unique()

        if len(versions) != 1:
            raise ValueError(
                "Ambiguous model version."
            )

        return {
            "model_name": name,
            "model_family": families[name],
            "model_version": str(versions[0]),
            "expanding_mae": float(row["mae"]),
            "expanding_rmse": float(row["rmse"]),
            "rolling_mae": float(row["rolling_mae"]),
            "rolling_rmse": float(row["rolling_rmse"]),
            "mae_improvement_pct": float(
                row["mae_improvement_pct"]
            ),
            "rolling_improvement_pct": float(
                row["rolling_improvement_pct"]
            ),
            "rolling_worse_than_baseline": bool(
                row["rolling_worse_than_baseline"]
            ),
        }

    return {
        "schema_version": (
            "petrotwin-selection-decision-v1"
        ),
        "status": "proposed_pending_review",
        "dataset_run_id": config["dataset_run_id"],
        "primary_metric": "mae",
        "primary_validation": "expanding",
        "supplementary_validation": "rolling",
        "metric_scope": config[
            "metric_scopes"
        ]["primary"],
        "primary_model": describe(primary),
        "backup_model": describe(backup),
        "operational_fallback": baseline_name,
        "final_test_locked": True,
        "independent_test_evaluated": False,
        "production_ready": False,
        "selection_reason": (
            "Lowest pooled expanding-window MAE "
            "among eligible models."
        ),
        "backup_reason": (
            "Best eligible alternative model family "
            "by expanding-window ranking."
        ),
        "limitations": [
            "Selection uses development validation.",
            "Rolling periods overlap tuning periods.",
            "Historical availability is a prior-day proxy.",
            "Fuel oil excluded from primary metrics.",
            "Backup and tie-break rules are proposed.",
        ],
    }


def build_error_analysis(data):
    errors = data.copy()

    errors["signed_error"] = (
        errors["y_pred"] - errors["y_true"]
    )

    errors["absolute_error"] = (
        errors["signed_error"].abs()
    )

    errors["overprediction"] = (
        errors["signed_error"].gt(0)
    )

    errors["underprediction"] = (
        errors["signed_error"].lt(0)
    )

    keys = [
        "metric_scope",
        "model_name",
        "mode",
        "product_id",
        "unit_code",
    ]

    return (
        errors.groupby(keys)
        .agg(
            observation_n=("y_true", "size"),
            mean_signed_error=(
                "signed_error", "mean"
            ),
            median_absolute_error=(
                "absolute_error", "median"
            ),
            p90_absolute_error=(
                "absolute_error",
                lambda x: x.quantile(0.90),
            ),
            max_absolute_error=(
                "absolute_error", "max"
            ),
            overprediction_n=(
                "overprediction", "sum"
            ),
            underprediction_n=(
                "underprediction", "sum"
            ),
            fallback_n=(
                "used_fallback", "sum"
            ),
        )
        .reset_index()
    )


def run_model_selection(
    config_path=DEFAULT_CONFIG,
):
    config = load_yaml(config_path)
    inputs = config["inputs"]

    validation_config = load_yaml(
        inputs["validation_config"]
    )

    if not config["validation"][
        "final_test_locked"
    ]:
        raise ValueError("Final test must remain locked.")

    if not validation_config[
        "final_test_policy"
    ]["locked"]:
        raise ValueError("Unexpected final test policy.")

    if validation_config[
        "tuning_and_comparison"
    ]["primary_selection_metric"] != "mae":
        raise ValueError("Metric policy mismatch.")

    if validation_config[
        "split_strategy"
    ]["primary_validation_method"] != "expanding_window":
        raise ValueError("Validation policy mismatch.")

    t30_meta = load_json(inputs["t30_metadata"])
    t31_meta = load_json(inputs["t31_metadata"])

    dataset_run_id = config["dataset_run_id"]

    if t31_meta["dataset_run_id"] != dataset_run_id:
        raise ValueError("T31 dataset mismatch.")

    if t31_meta["smoke_test"]:
        raise ValueError("Smoke results are not eligible.")

    if t31_meta["completed_candidates"] != 23:
        raise ValueError("Incomplete tuning results.")

    if not t31_meta["final_test_locked"]:
        raise ValueError("T31 final test policy mismatch.")

    # Verify the source snapshot hashes.
    for field in ["panel_sha256", "market_sha256"]:
        expected = t31_meta["dataset_metadata"][field]

        def find_values(obj):
            values = []

            if isinstance(obj, dict):
                for key, value in obj.items():
                    if key == field:
                        values.append(value)
                    else:
                        values.extend(find_values(value))

            elif isinstance(obj, list):
                for item in obj:
                    values.extend(find_values(item))

            return values

        actual = find_values(t30_meta)

        if not actual or any(
            value != expected for value in actual
        ):
            raise ValueError(
                f"Snapshot hash mismatch: {field}"
            )

    t30 = normalize_predictions(
        pd.read_csv(inputs["t30_predictions"]),
        "T30",
        dataset_run_id,
    )

    t31 = normalize_predictions(
        pd.read_csv(inputs["t31_predictions"]),
        "T31",
        dataset_run_id,
    )

    predictions = pd.concat(
        [t30, t31],
        ignore_index=True,
    )

    validate_comparison(predictions, config)

    scoped = create_metric_scopes(
        predictions,
        config,
    )

    pooled, per_fold, per_product, summary = (
        calculate_reports(scoped)
    )

    pooled = add_baseline_comparison(
        pooled,
        config,
    )

    ranking = build_ranking(
        pooled,
        config,
    )

    decision = select_models(
        ranking,
        predictions,
        config,
    )

    error_analysis = build_error_analysis(
        scoped
    )

    fallback_analysis = calculate_group_metrics(
        scoped,
        [
            "metric_scope",
            "model_name",
            "mode",
            "unit_code",
            "used_fallback",
        ],
    )

    output_dir = Path(config["output_dir"])
    output_dir.mkdir(
        parents=True,
        exist_ok=True,
    )

    reports = {
        "comparison_oof_predictions": predictions,
        "metrics_pooled": pooled,
        "metrics_per_fold": per_fold,
        "metrics_per_product": per_product,
        "metrics_summary": summary,
        "model_ranking": ranking,
        "error_analysis": error_analysis,
        "fallback_analysis": fallback_analysis,
    }

    for name, report in reports.items():
        report.to_csv(
            output_dir / f"{name}.csv",
            index=False,
        )

    (output_dir / "selection_decision.json").write_text(
        json.dumps(
            decision,
            indent=2,
            allow_nan=False,
        ),
        encoding="utf-8",
    )

    metadata = {
        "schema_version": (
            "petrotwin-model-selection-v1"
        ),
        "created_at_utc": datetime.now(
            timezone.utc
        ).isoformat(),
        "dataset_run_id": dataset_run_id,
        "config_sha256": file_sha256(
            Path(config_path)
        ),
        "input_sha256": {
            name: file_sha256(Path(path))
            for name, path in inputs.items()
        },
        "prediction_rows": len(predictions),
        "model_count": predictions[
            "model_name"
        ].nunique(),
        "primary_metric": "mae",
        "primary_validation": "expanding",
        "final_test_locked": True,
        "point_in_time_verified": False,
        "forecast_origin_policy": (
            "effective_at_minus_1_second"
        ),
        "t30_origin_reconstructed": True,
        "independent_test_evaluated": False,
        "limitations": decision["limitations"],
    }

    (output_dir / "metadata.json").write_text(
        json.dumps(metadata, indent=2),
        encoding="utf-8",
    )

    print("\nMODEL RANKING")

    print(
        ranking[[
            "selection_rank",
            "model_name",
            "mae",
            "rmse",
            "rolling_mae",
            "mae_improvement_pct",
            "rolling_worse_than_baseline",
        ]].to_string(index=False)
    )

    print("\nSELECTION DECISION")

    print(
        json.dumps(decision, indent=2)
    )

    print(
        "\nTOTAL PREDICTIONS:",
        len(predictions),
    )

    print("T32 MODEL SELECTION PASS")

    return {
        **reports,
        "decision": decision,
        "metadata": metadata,
    }


def main():
    parser = argparse.ArgumentParser(
        description="PetroTwin T32 model selection"
    )

    parser.add_argument(
        "--config",
        default=DEFAULT_CONFIG,
    )

    args = parser.parse_args()

    run_model_selection(args.config)


if __name__ == "__main__":
    main()
