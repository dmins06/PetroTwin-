
"""PetroTwin M4 T31 - Hyperparameter tuning."""

from __future__ import annotations

import argparse
import copy
import itertools
import json
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import optuna
import pandas as pd
import yaml

from petrotwin.evaluation.model_benchmark import (
    MODEL_CLASSES,
    calculate_group_metrics,
    file_sha256,
    load_development_data,
    validate_predictions,
)
from petrotwin.evaluation.splits import iter_validation_splits


DEFAULT_CONFIG = "configs/tuning.yaml"
FUEL_OIL_PRODUCT = "fuel_oil_35s"


def load_config(path):
    return yaml.safe_load(
        Path(path).read_text(encoding="utf-8")
    )


def write_yaml(path, config):
    Path(path).write_text(
        yaml.safe_dump(
            config,
            sort_keys=False,
            allow_unicode=True,
        ),
        encoding="utf-8",
    )


def build_candidate_config(
    base_config,
    parameters,
    model_version,
):
    config = copy.deepcopy(base_config)
    config["model"].update(parameters)
    config["model_version"] = model_version

    return config


def generate_sarimax_candidates(config):
    search_space = config["search_space"]
    keys = list(search_space)

    for values in itertools.product(
        *(search_space[key] for key in keys)
    ):
        parameters = dict(
            config.get("fixed_parameters", {})
        )

        parameters.update(dict(zip(keys, values)))

        yield parameters


def suggest_xgboost_parameters(trial, search_space):
    parameters = {}

    for name, specification in search_space.items():
        parameter_type = specification["type"]

        if parameter_type == "categorical":
            parameters[name] = trial.suggest_categorical(
                name,
                specification["choices"],
            )

        elif parameter_type == "int":
            parameters[name] = trial.suggest_int(
                name,
                specification["low"],
                specification["high"],
            )

        elif parameter_type == "float":
            parameters[name] = trial.suggest_float(
                name,
                specification["low"],
                specification["high"],
                log=specification.get("log", False),
            )

        else:
            raise ValueError(
                f"Unsupported parameter type: {parameter_type}"
            )

    return parameters


def apply_metric_scope(predictions, scope):
    if scope == "excluding_fuel_oil":
        result = predictions.loc[
            predictions["product_id"] != FUEL_OIL_PRODUCT
        ].copy()

    elif scope == "t25_compatible":
        result = predictions.copy()

    else:
        raise ValueError(f"Unknown metric scope: {scope}")

    if result.empty:
        raise ValueError("Metric scope contains no predictions.")

    return result


def evaluate_candidate(
    model_name,
    candidate_config,
    panel,
    tuning_config,
    modes,
    candidate_id,
):
    predictions = []
    train_fold_stats = []
    validation_config = tuning_config["validation"]
    scope = validation_config["metric_scope"]

    with tempfile.TemporaryDirectory() as temp_dir:
        config_path = Path(temp_dir) / "candidate.yaml"

        write_yaml(config_path, candidate_config)

        for mode in modes:
            splits = iter_validation_splits(
                panel,
                config_path=validation_config["config_path"],
                mode=mode,
            )

            for split in splits:
                print(
                    f"  {candidate_id} | "
                    f"{mode} | {split.fold_id}",
                    flush=True,
                )

                model = MODEL_CLASSES[model_name](
                    config_path=config_path
                )

                model.fit(split.train_df)

                tm = getattr(model, "train_metrics_", None) or {}
                train_fold_stats.append(
                    {
                        "mode": mode,
                        "fold_id": split.fold_id,
                        "train_n": int(tm.get("train_n", len(split.train_df))),
                        "train_mae": float(tm.get("train_mae", np.nan)),
                        "train_rmse": float(tm.get("train_rmse", np.nan)),
                    }
                )

                fold_predictions = model.predict_walk_forward(
                    split.eval_df
                )

                validate_predictions(
                    fold_predictions,
                    split.eval_df,
                )

                fold_predictions = fold_predictions.copy()

                fold_predictions["model_name"] = model_name
                fold_predictions["candidate_id"] = candidate_id
                fold_predictions["mode"] = mode
                fold_predictions["fold_id"] = split.fold_id

                predictions.append(fold_predictions)

    if not predictions:
        raise RuntimeError("No validation predictions.")

    oof = pd.concat(predictions, ignore_index=True)

    key_columns = [
        "mode",
        "fold_id",
        "product_id",
        "effective_at_local",
    ]

    if oof.duplicated(key_columns).any():
        raise ValueError("Duplicate validation predictions.")

    scoped = apply_metric_scope(oof, scope)

    pooled = calculate_group_metrics(
        scoped,
        ["model_name", "candidate_id", "unit_code"],
    )

    if len(pooled) != 1:
        raise ValueError(
            "Tuning requires a single comparable metric unit."
        )

    fold_metrics = calculate_group_metrics(
        scoped,
        [
            "model_name",
            "candidate_id",
            "mode",
            "fold_id",
            "unit_code",
        ],
    )
    if train_fold_stats:
        tf_df = pd.DataFrame(train_fold_stats)
        fold_metrics = fold_metrics.merge(tf_df, on=["mode", "fold_id"], how="left")
        fold_metrics["val_train_mae_gap"] = fold_metrics["mae"] - fold_metrics["train_mae"]
        fold_metrics["overfit_ratio"] = np.where(
            fold_metrics["train_mae"] > 0,
            fold_metrics["mae"] / fold_metrics["train_mae"],
            np.nan,
        )

    score = pooled.iloc[0]

    if not np.isfinite(float(score["mae"])):
        raise ValueError("Invalid candidate MAE.")

    valid_train_maes = [s["train_mae"] for s in train_fold_stats if np.isfinite(s["train_mae"])]
    valid_train_rmses = [s["train_rmse"] for s in train_fold_stats if np.isfinite(s["train_rmse"])]
    mean_train_mae = float(np.mean(valid_train_maes)) if valid_train_maes else float("nan")
    mean_train_rmse = float(np.mean(valid_train_rmses)) if valid_train_rmses else float("nan")
    val_mae = float(score["mae"])
    val_train_gap = float(val_mae - mean_train_mae) if np.isfinite(mean_train_mae) else float("nan")
    overfit_ratio = (
        float(val_mae / mean_train_mae)
        if (np.isfinite(mean_train_mae) and mean_train_mae > 0)
        else float("nan")
    )

    return {
        "train_mae": round(mean_train_mae, 4) if np.isfinite(mean_train_mae) else None,
        "train_rmse": round(mean_train_rmse, 4) if np.isfinite(mean_train_rmse) else None,
        "val_train_mae_gap": round(val_train_gap, 4) if np.isfinite(val_train_gap) else None,
        "overfit_ratio": round(overfit_ratio, 4) if np.isfinite(overfit_ratio) else None,
        "mae": val_mae,
        "rmse": float(score["rmse"]),
        "mape": float(score["mape"]),
        "directional_accuracy": float(
            score["directional_accuracy"]
        ),
        "valid_n": int(score["valid_n"]),
        "prediction_n": len(oof),
        "fallback_count": int(
            scoped["used_fallback"].sum()
        ),
        "fallback_rate": float(
            scoped["used_fallback"].mean()
        ),
        "fold_metrics": fold_metrics,
        "predictions": oof,
    }


def run_tuning(
    config_path=DEFAULT_CONFIG,
    smoke=False,
):
    config = load_config(config_path)

    if not config["validation"]["final_test_locked"]:
        raise ValueError("Final test must remain locked.")

    if config["validation"]["primary_metric"] != "mae":
        raise ValueError("Unsupported primary metric.")

    output_dir = Path(config["output_dir"])

    if smoke:
        output_dir = output_dir / "smoke"

    output_dir.mkdir(parents=True, exist_ok=True)

    panel, dataset_metadata = load_development_data(
        Path(config["processed_dir"]),
        config["dataset_run_id"],
    )

    effective_dates = pd.to_datetime(
        panel["effective_at_local"],
        utc=True,
    ).dt.tz_convert("Asia/Ho_Chi_Minh")

    if (effective_dates.dt.year >= 2026).any():
        raise ValueError("Final test leakage detected.")

    tuning_modes = config["validation"]["tuning_modes"]
    robustness_modes = config["validation"]["robustness_modes"]

    trial_history = []
    all_fold_metrics = []
    selected_predictions = []
    robustness_metrics = []
    best_models = {}

    def run_candidate(
        model_name,
        candidate_config,
        candidate_id,
        parameters,
    ):
        started = time.perf_counter()

        print(
            f"\nEvaluating {candidate_id}",
            flush=True,
        )

        result = evaluate_candidate(
            model_name=model_name,
            candidate_config=candidate_config,
            panel=panel,
            tuning_config=config,
            modes=tuning_modes,
            candidate_id=candidate_id,
        )

        elapsed = time.perf_counter() - started

        record = {
            "model_name": model_name,
            "candidate_id": candidate_id,
            "parameters": json.dumps(
                parameters,
                sort_keys=True,
            ),
            "train_mae": result["train_mae"],
            "train_rmse": result["train_rmse"],
            "mae": result["mae"],
            "rmse": result["rmse"],
            "val_train_mae_gap": result["val_train_mae_gap"],
            "overfit_ratio": result["overfit_ratio"],
            "mape": result["mape"],
            "directional_accuracy": (
                result["directional_accuracy"]
            ),
            "valid_n": result["valid_n"],
            "prediction_n": result["prediction_n"],
            "fallback_count": result["fallback_count"],
            "fallback_rate": result["fallback_rate"],
            "elapsed_seconds": round(elapsed, 3),
            "status": "completed",
        }

        trial_history.append(record)
        all_fold_metrics.append(result["fold_metrics"])

        # Save progress after every completed candidate.
        pd.DataFrame(trial_history).to_csv(
            output_dir / "trial_history.csv",
            index=False,
        )

        pd.concat(
            all_fold_metrics,
            ignore_index=True,
        ).to_csv(
            output_dir / "trial_fold_metrics.csv",
            index=False,
        )

        print(
            f"  MAE={result['mae']:.4f} | "
            f"RMSE={result['rmse']:.4f} | "
            f"Fallback={result['fallback_count']} | "
            f"Time={elapsed:.2f}s",
            flush=True,
        )

        return result

    def consider_best(
        model_name,
        candidate_id,
        candidate_config,
        result,
    ):
        current = best_models.get(model_name)

        if current is not None:
            if result["valid_n"] != current["result"]["valid_n"]:
                raise ValueError(
                    "Candidate prediction coverage mismatch."
                )

        score = (
            result["mae"],
            result["rmse"],
            result["fallback_rate"],
        )

        if current is None or score < current["score"]:
            best_models[model_name] = {
                "candidate_id": candidate_id,
                "config": copy.deepcopy(candidate_config),
                "result": result,
                "score": score,
            }

    # SARIMAX bounded grid search.
    sarimax_settings = config["sarimax"]

    sarimax_base = load_config(
        sarimax_settings["base_config"]
    )

    sarimax_candidates = list(
        generate_sarimax_candidates(sarimax_settings)
    )

    # Evaluate the original T30 configuration first.
    sarimax_default = copy.deepcopy(sarimax_base["model"])

    candidates = [sarimax_default]
    seen = {
        json.dumps(sarimax_default, sort_keys=True)
    }

    for parameters in sarimax_candidates:
        merged = {
            **sarimax_default,
            **parameters,
        }

        key = json.dumps(merged, sort_keys=True)

        if key not in seen:
            candidates.append(merged)
            seen.add(key)

    if smoke:
        candidates = candidates[:2]

    for index, parameters in enumerate(candidates):
        candidate_id = (
            "sarimax_default"
            if index == 0
            else f"sarimax_grid_{index:03d}"
        )

        candidate_config = build_candidate_config(
            sarimax_base,
            parameters,
            candidate_id,
        )

        result = run_candidate(
            "sarimax",
            candidate_config,
            candidate_id,
            parameters,
        )

        consider_best(
            "sarimax",
            candidate_id,
            candidate_config,
            result,
        )

    # XGBoost Optuna TPE search.
    xgboost_settings = config["xgboost"]

    xgboost_base = load_config(
        xgboost_settings["base_config"]
    )

    search_space = xgboost_settings["search_space"]

    sampler = optuna.samplers.TPESampler(
        seed=config["random_seed"],
        n_startup_trials=5,
    )

    study = optuna.create_study(
        direction="minimize",
        sampler=sampler,
    )

    default_parameters = {
        name: xgboost_base["model"][name]
        for name in search_space
    }

    # Include the original T30 parameters as trial zero.
    study.enqueue_trial(default_parameters)

    def objective(trial):
        parameters = suggest_xgboost_parameters(
            trial,
            search_space,
        )

        candidate_id = (
            "xgboost_default"
            if trial.number == 0
            else f"xgboost_trial_{trial.number:03d}"
        )

        candidate_config = build_candidate_config(
            xgboost_base,
            parameters,
            candidate_id,
        )

        result = run_candidate(
            "xgboost",
            candidate_config,
            candidate_id,
            parameters,
        )

        trial.set_user_attr(
            "rmse",
            result["rmse"],
        )

        trial.set_user_attr(
            "fallback_rate",
            result["fallback_rate"],
        )

        consider_best(
            "xgboost",
            candidate_id,
            candidate_config,
            result,
        )

        return result["mae"]

    study.optimize(
        objective,
        n_trials=(
            2 if smoke
            else xgboost_settings["n_trials"]
        ),
        n_jobs=1,
    )

    study.trials_dataframe().to_csv(
        output_dir / "optuna_trials.csv",
        index=False,
    )

    # Freeze selected configurations before robustness checks.
    summary = []

    for model_name, best in best_models.items():
        best_config = copy.deepcopy(best["config"])

        best_config["model_version"] = (
            f"{model_name}-t31-tuned-v1"
        )

        best_config_path = (
            output_dir / f"{model_name}_best.yaml"
        )

        write_yaml(
            best_config_path,
            best_config,
        )

        result = best["result"]

        selected_predictions.append(
            result["predictions"].assign(
                evaluation_stage="tuning",
                model_version=best_config["model_version"],
            )
        )
        robust = evaluate_candidate(
            model_name=model_name,
            candidate_config=best_config,
            panel=panel,
            tuning_config=config,
            modes=robustness_modes,
            candidate_id=best["candidate_id"],
        )

        robustness_metrics.append(
            robust["fold_metrics"]
        )

        selected_predictions.append(
            robust["predictions"].assign(
                evaluation_stage="robustness"
            )
        )

        summary.append({
            "model_name": model_name,
            "candidate_id": best["candidate_id"],
            "model_version": best_config["model_version"],
            "tuning_mae": result["mae"],
            "tuning_rmse": result["rmse"],
            "tuning_valid_n": result["valid_n"],
            "tuning_fallback_rate": result["fallback_rate"],
            "robustness_mae": robust["mae"],
            "robustness_rmse": robust["rmse"],
            "robustness_valid_n": robust["valid_n"],
            "robustness_fallback_rate": robust["fallback_rate"],
            "best_config": best_config_path.as_posix(),
            "config_sha256": file_sha256(best_config_path),
        })

    summary_df = pd.DataFrame(summary)

    summary_df.to_csv(
        output_dir / "best_models_summary.csv",
        index=False,
    )

    pd.concat(
        selected_predictions,
        ignore_index=True,
    ).to_csv(
        output_dir / "selected_oof_predictions.csv",
        index=False,
    )

    pd.concat(
        robustness_metrics,
        ignore_index=True,
    ).to_csv(
        output_dir / "robustness_fold_metrics.csv",
        index=False,
    )

    metadata = {
        "schema_version": "petrotwin-tuning-v1",
        "created_at_utc": datetime.now(
            timezone.utc
        ).isoformat(),
        "dataset_run_id": config["dataset_run_id"],
        "dataset_metadata": dataset_metadata,
        "config_sha256": file_sha256(Path(config_path)),
        "random_seed": config["random_seed"],
        "primary_metric": "mae",
        "metric_scope": config["validation"]["metric_scope"],
        "tuning_modes": tuning_modes,
        "robustness_modes": robustness_modes,
        "final_test_locked": True,
        "point_in_time_verified": False,
        "smoke_test": smoke,
        "completed_candidates": len(trial_history),
        "optuna_version": optuna.__version__,
        "limitations": [
            "Historical prior-day availability proxy.",
            "Tuning metrics are not independent test metrics.",
            "Rolling validation overlaps tuning periods.",
            "Fuel oil excluded from optimization metrics.",
            "Fallback predictions included in scoring.",
        ],
    }

    (output_dir / "metadata.json").write_text(
        json.dumps(
            metadata,
            indent=2,
            default=str,
        ),
        encoding="utf-8",
    )

    print("\nBEST MODELS SUMMARY")
    print(summary_df.to_string(index=False))

    print(
        "\nT31 SMOKE PASS"
        if smoke
        else "\nT31 TUNING PASS"
    )

    return summary_df


def main():
    parser = argparse.ArgumentParser(
        description="PetroTwin T31 hyperparameter tuning"
    )

    parser.add_argument(
        "--config",
        default=DEFAULT_CONFIG,
    )

    parser.add_argument(
        "--smoke",
        action="store_true",
        help="Run a reduced search before full tuning.",
    )

    args = parser.parse_args()

    run_tuning(
        config_path=args.config,
        smoke=args.smoke,
    )


if __name__ == "__main__":
    main()
