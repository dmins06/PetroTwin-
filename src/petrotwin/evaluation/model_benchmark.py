
"""SARIMAX and XGBoost validation benchmark for PetroTwin M4 T30."""

from __future__ import annotations

import argparse
import hashlib
import json
import platform
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import sklearn
import statsmodels
import xgboost

from petrotwin.evaluation.metrics import (
    compute_regression_metrics,
)

from petrotwin.evaluation.splits import (
    iter_validation_splits,
)

from petrotwin.models.market_alignment import (
    align_market_to_origin,
)

from petrotwin.models.sarimax import SARIMAXModel
from petrotwin.models.xgboost import XGBoostModel


DEFAULT_RUN_ID = "28b22922e761cb08a8d8"

EXPECTED_VALIDATION_COUNTS = [105, 118, 130, 163]

EXPECTED_TRAIN_COUNTS = {
    "expanding": [632, 737, 855, 985],
    "rolling": [284, 321, 367, 429],
}

MODEL_CLASSES = {
    "sarimax": SARIMAXModel,
    "xgboost": XGBoostModel,
}

CONFIG_PATHS = {
    "validation": Path("configs/validation.yaml"),
    "sarimax": Path("configs/sarimax.yaml"),
    "xgboost": Path("configs/xgboost.yaml"),
}

FUEL_OIL_PRODUCT = "fuel_oil_35s"


_TEXT_HASH_EXTENSIONS = frozenset({".yaml", ".yml", ".csv", ".json", ".md", ".txt", ".py"})


def file_sha256(path: Path) -> str:
    """Return canonical OS-independent SHA256 checksum for reproducibility.

    Normalizes CRLF/CR line endings to LF for text files so hashes match across
    Windows and Linux checkouts while still detecting any content modification.
    """
    raw = Path(path).read_bytes()
    if Path(path).suffix.lower() in _TEXT_HASH_EXTENSIONS:
        raw = raw.replace(b"\r\n", b"\n").replace(b"\r", b"\n")
    return hashlib.sha256(raw).hexdigest()


def load_development_data(
    processed_dir: Path,
    run_id: str,
) -> tuple[pd.DataFrame, dict]:

    run_dir = processed_dir / "runs" / run_id

    panel_path = run_dir / "fuel_market_panel.csv"

    market_path = run_dir / "market_observation.csv"

    panel = pd.read_csv(panel_path)

    market = pd.read_csv(market_path)

    panel["effective_at_local"] = pd.to_datetime(
        panel["effective_at_local"],
        utc=True,
        errors="raise",
    ).dt.tz_convert("Asia/Ho_Chi_Minh")

    # Final Test 2026 is excluded before training.
    panel = panel.loc[
        panel["effective_at_local"].dt.year < 2026
    ].copy()

    market_status = (
        market.groupby(
            ["series_id", "observation_status"],
            dropna=False,
        )
        .size()
        .reset_index(name="count")
        .to_dict(orient="records")
    )

    observed_market = market.loc[
        market["observation_status"] == "observed"
    ].copy()

    # Reject invalid observed market values.
    values = pd.to_numeric(
        observed_market["value"],
        errors="coerce",
    ).to_numpy(dtype=float)

    if (
        not np.isfinite(values).all()
        or (values <= 0).any()
    ):
        raise ValueError(
            "Invalid values in observed market data."
        )

    aligned = align_market_to_origin(
        panel,
        observed_market,
        fx_max_age_days=7,
    )

    if len(aligned) != len(panel):
        raise ValueError(
            "Market alignment changed row count."
        )

    np.testing.assert_array_equal(
        aligned["price_value"].to_numpy(),
        panel["price_value"].to_numpy(),
    )

    if (
        aligned["effective_at_local"].dt.year >= 2026
    ).any():
        raise ValueError(
            "Final Test data entered development."
        )

    metadata = {
        "dataset_run_id": run_id,
        "development_rows": len(aligned),
        "development_start": str(
            aligned["effective_at_local"].min()
        ),
        "development_end": str(
            aligned["effective_at_local"].max()
        ),
        "panel_sha256": file_sha256(panel_path),
        "market_sha256": file_sha256(market_path),
        "market_status_counts": market_status,
        "market_observed_rows": len(observed_market),
        "market_missing_after_alignment": {
            "brent": int(
                aligned["brent_usd_per_barrel"]
                .isna().sum()
            ),
            "fx": int(
                aligned["usd_vnd_rate"]
                .isna().sum()
            ),
        },
        "available_at_present": (
            "available_at" in market.columns
        ),
    }

    return aligned, metadata


def validate_predictions(
    predictions: pd.DataFrame,
    evaluation: pd.DataFrame,
) -> None:

    keys = [
        "product_id",
        "effective_at_local",
    ]

    if len(predictions) != len(evaluation):
        raise ValueError(
            "Prediction coverage mismatch."
        )

    if predictions.duplicated(keys).any():
        raise ValueError(
            "Duplicate prediction keys."
        )

    values = predictions["y_pred"].to_numpy(
        dtype=float
    )

    if (
        not np.isfinite(values).all()
        or (values <= 0).any()
    ):
        raise ValueError(
            "Invalid predicted prices."
        )

    if not (
        predictions["forecast_origin_local"]
        < predictions["effective_at_local"]
    ).all():
        raise ValueError(
            "Invalid forecast origin."
        )

    checked = predictions.merge(
        evaluation[keys + ["price_value"]],
        on=keys,
        how="inner",
        validate="one_to_one",
    )

    if len(checked) != len(evaluation):
        raise ValueError(
            "Prediction keys do not match evaluation."
        )

    np.testing.assert_allclose(
        checked["y_true"],
        checked["price_value"],
    )

    if (
        predictions["effective_at_local"].dt.year >= 2026
    ).any():
        raise ValueError(
            "Final Test prediction detected."
        )


def calculate_group_metrics(
    predictions: pd.DataFrame,
    group_columns: list[str],
) -> pd.DataFrame:

    rows = []

    for keys, group in predictions.groupby(
        group_columns,
        dropna=False,
        sort=True,
    ):

        if not isinstance(keys, tuple):
            keys = (keys,)

        units = group["unit_code"].dropna().unique()

        if len(units) != 1:
            raise ValueError(
                "Cannot aggregate mixed or missing units."
            )

        metrics = compute_regression_metrics(
            group["y_true"],
            group["y_pred"],
            y_prev=group["y_prev"],
            unit=str(units[0]),
        )

        row = dict(zip(group_columns, keys))

        row.update(metrics)

        row["fallback_count"] = int(
            group["used_fallback"].sum()
        )

        row["fallback_rate"] = float(
            group["used_fallback"].mean() * 100
        )

        row["model_prediction_count"] = int(
            (~group["used_fallback"]).sum()
        )

        rows.append(row)

    return pd.DataFrame(rows)


def run_model_benchmark(
    processed_dir: str | Path = "data/processed",
    output_dir: str | Path = "reports/t30",
    run_id: str = DEFAULT_RUN_ID,
) -> dict:

    processed_dir = Path(processed_dir)

    output_dir = Path(output_dir)

    panel, data_metadata = load_development_data(
        processed_dir,
        run_id,
    )

    all_predictions = []

    fold_diagnostics = []

    print("DATASET RUN:", run_id)

    print("DEVELOPMENT ROWS:", len(panel))

    for mode in ["expanding", "rolling"]:

        print("\nMODE:", mode.upper())

        splits = list(
            iter_validation_splits(
                panel,
                config_path=CONFIG_PATHS["validation"],
                mode=mode,
            )
        )

        validation_counts = [
            len(split.eval_df)
            for split in splits
        ]

        train_counts = [
            len(split.train_df)
            for split in splits
        ]

        if (
            validation_counts
            != EXPECTED_VALIDATION_COUNTS
        ):
            raise ValueError(
                f"Unexpected validation counts: {mode}"
            )

        if train_counts != EXPECTED_TRAIN_COUNTS[mode]:
            raise ValueError(
                f"Unexpected training counts: {mode}"
            )

        for split in splits:

            for model_name, model_class in (
                MODEL_CLASSES.items()
            ):

                print(
                    f"\n{split.fold_id} | "
                    f"{model_name.upper()} | "
                    f"train={len(split.train_df)} | "
                    f"validation={len(split.eval_df)}",
                    flush=True,
                )

                # New model and preprocessing for each fold.
                model = model_class(
                    config_path=CONFIG_PATHS[model_name]
                )

                model.fit(split.train_df)

                diagnostics = {
                    "model_name": model_name,
                    "mode": mode,
                    "fold_id": split.fold_id,
                    "train_n": len(split.train_df),
                    "validation_n": len(split.eval_df),
                }

                if model_name == "sarimax":

                    diagnostics["fitted_products"] = sorted(
                        model.models_.keys()
                    )

                    diagnostics["fit_failures"] = dict(
                        model.fit_failures_
                    )

                elif model_name == "xgboost":

                    diagnostics["feature_count"] = len(
                        model.input_feature_names_
                    )

                    diagnostics["feature_names"] = (
                        model.input_feature_names_.copy()
                    )

                    diagnostics["boosted_trees"] = (
                        model.model_.get_booster()
                        .num_boosted_rounds()
                    )

                predictions = (
                    model.predict_walk_forward(
                        split.eval_df
                    )
                )

                validate_predictions(
                    predictions,
                    split.eval_df,
                )

                predictions["mode"] = mode

                predictions["fold_id"] = split.fold_id

                predictions["dataset_run_id"] = run_id

                predictions["train_n"] = len(
                    split.train_df
                )

                predictions["validation_n"] = len(
                    split.eval_df
                )

                predictions["fuel_oil_unit_unverified"] = (
                    predictions["product_id"]
                    == FUEL_OIL_PRODUCT
                )

                all_predictions.append(predictions)

                metrics = compute_regression_metrics(
                    predictions["y_true"],
                    predictions["y_pred"],
                    y_prev=predictions["y_prev"],
                )

                diagnostics["fallback_count"] = int(
                    predictions["used_fallback"].sum()
                )

                if model_name == "sarimax":

                    diagnostics["final_fit_failures"] = dict(
                        model.fit_failures_
                    )

                fold_diagnostics.append(diagnostics)

                print(
                    f"PASS | "
                    f"MAE={metrics['mae']:.4f} | "
                    f"RMSE={metrics['rmse']:.4f} | "
                    f"MAPE={metrics['mape']:.4f}% | "
                    f"fallback={diagnostics['fallback_count']}",
                    flush=True,
                )

    oof = pd.concat(
        all_predictions,
        ignore_index=True,
    )

    expected_total = (
        sum(EXPECTED_VALIDATION_COUNTS)
        * 2
        * len(MODEL_CLASSES)
    )

    if len(oof) != expected_total:
        raise ValueError(
            "Unexpected total prediction count."
        )

    prediction_keys = [
        "model_name",
        "mode",
        "fold_id",
        "product_id",
        "effective_at_local",
    ]

    if oof.duplicated(prediction_keys).any():
        raise ValueError(
            "Duplicate benchmark predictions."
        )

    oof = oof.sort_values(
        [
            "model_name",
            "mode",
            "fold_id",
            "effective_at_local",
            "product_id",
        ]
    ).reset_index(drop=True)

    # Scope 1: same records as the existing T25 protocol.
    # Scope 2: exclude the unresolved fuel oil unit.
    scopes = {
        "t25_compatible": oof,
        "excluding_fuel_oil": oof.loc[
            oof["product_id"] != FUEL_OIL_PRODUCT
        ].copy(),
    }

    fold_frames = []
    product_frames = []
    pooled_frames = []

    for scope_name, frame in scopes.items():

        frame = frame.copy()

        frame["metric_scope"] = scope_name

        fold_frames.append(
            calculate_group_metrics(
                frame,
                [
                    "metric_scope",
                    "model_name",
                    "mode",
                    "fold_id",
                    "unit_code",
                ],
            )
        )

        product_frames.append(
            calculate_group_metrics(
                frame,
                [
                    "metric_scope",
                    "model_name",
                    "mode",
                    "product_id",
                    "unit_code",
                ],
            )
        )

        pooled_frames.append(
            calculate_group_metrics(
                frame,
                [
                    "metric_scope",
                    "model_name",
                    "mode",
                    "unit_code",
                ],
            )
        )

    per_fold = pd.concat(
        fold_frames,
        ignore_index=True,
    )

    per_product = pd.concat(
        product_frames,
        ignore_index=True,
    )

    pooled = pd.concat(
        pooled_frames,
        ignore_index=True,
    )

    metric_columns = [
        "mae",
        "rmse",
        "mape",
        "directional_accuracy",
    ]

    summary = (
        per_fold.groupby(
            [
                "metric_scope",
                "model_name",
                "mode",
                "unit_code",
            ],
            dropna=False,
        )[metric_columns]
        .agg(["mean", "std"])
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

    fallback_summary = (
        oof.groupby(
            [
                "model_name",
                "mode",
                "fold_id",
                "used_fallback",
                "fallback_method",
                "fallback_reason",
            ],
            dropna=False,
        )
        .size()
        .reset_index(name="count")
    )

    metadata = {
        "benchmark_version": "petrotwin-t30-v1",
        "created_at_utc": datetime.now(
            timezone.utc
        ).isoformat(),
        **data_metadata,
        "models": list(MODEL_CLASSES),
        "validation_modes": [
            "expanding",
            "rolling",
        ],
        "validation_folds_per_mode": 4,
        "prediction_rows": len(oof),
        "primary_metric": "mae",
        "forecast_horizon": 1,
        "forecast_origin_policy": (
            "effective_at_minus_1_second"
        ),
        "availability_policy": (
            "historical_prior_day_proxy"
        ),
        "point_in_time_verified": False,
        "final_test_locked": True,
        "hyperparameter_tuning": False,
        "fuel_oil_unit_verified": False,
        "metric_scopes": list(scopes),
        "config_sha256": {
            name: file_sha256(path)
            for name, path in CONFIG_PATHS.items()
        },
        "software_versions": {
            "python": platform.python_version(),
            "pandas": pd.__version__,
            "numpy": np.__version__,
            "scikit_learn": sklearn.__version__,
            "statsmodels": statsmodels.__version__,
            "xgboost": xgboost.__version__,
        },
        "limitations": [
            "Historical market available_at is unavailable.",
            "Forecast origin is simulated, not a live trigger.",
            "Fuel oil unit requires source verification.",
            "T25-compatible metrics retain the original unit labels.",
            "No hyperparameter tuning or final test evaluation.",
        ],
        "fold_diagnostics": fold_diagnostics,
    }

    output_dir.mkdir(
        parents=True,
        exist_ok=True,
    )

    outputs = {
        "oof_predictions.csv": oof,
        "metrics_per_fold.csv": per_fold,
        "metrics_per_product.csv": per_product,
        "metrics_pooled.csv": pooled,
        "metrics_summary.csv": summary,
        "fallback_summary.csv": fallback_summary,
    }

    for filename, frame in outputs.items():

        frame.to_csv(
            output_dir / filename,
            index=False,
            encoding="utf-8",
        )

    (output_dir / "metadata.json").write_text(
        json.dumps(
            metadata,
            indent=2,
            ensure_ascii=False,
            default=str,
        ),
        encoding="utf-8",
    )

    print("\n" + "=" * 70)

    print("POOLED METRICS")

    print("=" * 70)

    print(
        pooled[
            [
                "metric_scope",
                "model_name",
                "mode",
                "valid_n",
                "mae",
                "rmse",
                "mape",
                "directional_accuracy",
                "fallback_count",
            ]
        ].to_string(index=False)
    )

    print("\nTOTAL PREDICTIONS:", len(oof))

    print("OUTPUT DIRECTORY:", output_dir)

    print("\nT30 MODEL BENCHMARK PASS")

    return {
        "metadata": metadata,
        "oof_predictions": oof,
        "per_fold": per_fold,
        "per_product": per_product,
        "pooled": pooled,
        "summary": summary,
        "fallback_summary": fallback_summary,
    }


def main() -> None:

    parser = argparse.ArgumentParser(
        description="Run PetroTwin T30 model benchmark."
    )

    parser.add_argument(
        "--processed-dir",
        default="data/processed",
    )

    parser.add_argument(
        "--output-dir",
        default="reports/t30",
    )

    parser.add_argument(
        "--run-id",
        default=DEFAULT_RUN_ID,
    )

    args = parser.parse_args()

    run_model_benchmark(
        processed_dir=args.processed_dir,
        output_dir=args.output_dir,
        run_id=args.run_id,
    )


if __name__ == "__main__":
    main()
