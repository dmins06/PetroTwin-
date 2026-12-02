
"""Full development what-if benchmark for PetroTwin T34."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd
import yaml

from petrotwin.evaluation.model_benchmark import (
    load_development_data,
    file_sha256,
)

from petrotwin.evaluation.splits import (
    iter_validation_splits,
)

from petrotwin.models.xgboost import XGBoostModel
from petrotwin.models.sarimax import SARIMAXModel
from petrotwin.models.bog import BOGScenarioEstimator

from petrotwin.scenarios import (
    MarketScenarioGenerator,
    ScenarioEngine,
    BOGWhatIfEngine,
    summarize_market_scenarios,
    compare_model_sensitivity,
    calculate_market_interactions,
    summarize_bog_scenarios,
)


DEFAULT_CONFIG = Path("configs/scenarios.yaml")

REFERENCE_PATH = Path(
    "reports/t32/comparison_oof_predictions.csv"
)

MODES = ("expanding", "rolling")

EXPECTED_FOLD_COUNTS = (105, 118, 130, 163)

REFERENCE_TOLERANCE = 0.01

BASELINE_SCENARIO = "brent_+0_fx_+0"

KEY_COLUMNS = [
    "mode",
    "fold_id",
    "model_name",
    "product_id",
    "effective_at_local",
]

MODEL_CLASSES = {
    "xgboost_tuned": XGBoostModel,
    "sarimax_tuned": SARIMAXModel,
}


def load_config(config_path=DEFAULT_CONFIG):

    config_path = Path(config_path)

    config = yaml.safe_load(
        config_path.read_text(encoding="utf-8")
    )

    if config["schema_version"] != "petrotwin-scenarios-v1":
        raise ValueError("Invalid scenario schema.")

    if config["forecast"]["horizon"] != 1:
        raise ValueError("Only one-step forecasts are supported.")

    if not config["evaluation"]["final_test_locked"]:
        raise ValueError("Final test must remain locked.")

    if config["evaluation"]["independent_test_evaluated"]:
        raise ValueError("Independent test must not be evaluated.")

    if config["model"]["allow_refit"]:
        raise ValueError("Scenario refitting is forbidden.")

    if config["model"]["update_with_scenario_predictions"]:
        raise ValueError(
            "Scenario predictions cannot update model history."
        )

    if not config["model"]["preserve_fitted_parameters"]:
        raise ValueError("Model parameters must be preserved.")

    if not config["forecast"]["preserve_actual_history"]:
        raise ValueError("Actual history must be preserved.")

    if config["evaluation"]["point_in_time_verified"]:
        raise ValueError(
            "Historical availability has not been verified."
        )

    if config["bog"]["pre_bog_formula_verified"]:
        raise ValueError("BOG formula is not verified.")

    if config["bog"]["causal_interpretation"]:
        raise ValueError("Causal interpretation is forbidden.")

    if config["scenario_design"]["method"] != "factorial_grid":
        raise ValueError("Expected factorial grid.")

    if config["scenario_design"]["baseline"] != {
        "brent_change_pct": 0,
        "usd_vnd_change_pct": 0,
    }:
        raise ValueError("Invalid baseline configuration.")

    if sorted(
        config["scenario_design"]["brent_change_pct"]
    ) != [-15, 0, 15]:
        raise ValueError("Unexpected Brent scenario grid.")

    if sorted(
        config["scenario_design"]["usd_vnd_change_pct"]
    ) != [-2, 0, 2]:
        raise ValueError("Unexpected FX scenario grid.")

    return config


def validate_selection(config):

    path = Path(config["inputs"]["model_selection"])

    selection = json.loads(
        path.read_text(encoding="utf-8")
    )

    if selection["dataset_run_id"] != config["dataset_run_id"]:
        raise ValueError("Model selection dataset mismatch.")

    primary = selection["primary_model"]
    backup = selection["backup_model"]

    if primary["model_name"] != config["model"]["primary_model"]:
        raise ValueError("Primary model mismatch.")

    if backup["model_name"] != config["model"]["backup_model"]:
        raise ValueError("Backup model mismatch.")

    if primary["model_version"] != config["model"]["model_version"]:
        raise ValueError("Primary model version mismatch.")

    if backup["model_version"] != config["model"]["backup_model_version"]:
        raise ValueError("Backup model version mismatch.")

    if not selection["final_test_locked"]:
        raise ValueError("Model selection final test is unlocked.")

    return selection


def validate_development(data):

    if data.empty:
        raise ValueError("Empty development dataset.")

    times = pd.to_datetime(
        data["effective_at_local"],
        utc=True,
        errors="raise",
    ).dt.tz_convert("Asia/Ho_Chi_Minh")

    if times.isna().any():
        raise ValueError("Missing development timestamps.")

    if times.dt.year.ge(2026).any():
        raise ValueError("Final test data detected.")

    if data.duplicated([
        "product_id",
        "effective_at_local",
    ]).any():
        raise ValueError("Duplicate development keys.")


def load_reference(config):

    reference = pd.read_csv(REFERENCE_PATH)

    reference = reference.loc[
        reference["model_name"].isin([
            config["model"]["primary_model"],
            config["model"]["backup_model"],
        ])
    ].copy()

    if len(reference) != 2064:
        raise ValueError(
            "Unexpected T32 reference row count."
        )

    for column in [
        "effective_at_local",
        "forecast_origin_local",
    ]:

        reference[column] = pd.to_datetime(
            reference[column],
            utc=True,
            errors="raise",
        ).dt.tz_convert("Asia/Ho_Chi_Minh")

    if reference["effective_at_local"].dt.year.ge(2026).any():
        raise ValueError("Final test reference detected.")

    if reference.duplicated(KEY_COLUMNS).any():
        raise ValueError("Duplicate T32 reference keys.")

    return reference


def validate_baseline(predictions, reference):

    baseline = predictions.loc[
        predictions["scenario_id"].eq(
            BASELINE_SCENARIO
        )
    ].copy()

    columns = [
        *KEY_COLUMNS,
        "model_version",
        "forecast_origin_local",
        "unit_code",
        "horizon",
        "y_pred",
        "used_fallback",
    ]

    matched = baseline[columns].merge(
        reference[columns],
        on=KEY_COLUMNS,
        how="outer",
        suffixes=("_scenario", "_reference"),
        validate="one_to_one",
        indicator=True,
    )

    if not matched["_merge"].eq("both").all():
        raise ValueError(
            "Baseline and T32 reference keys differ."
        )

    for column in [
        "model_version",
        "forecast_origin_local",
        "unit_code",
        "horizon",
        "used_fallback",
    ]:

        if not matched[
            f"{column}_scenario"
        ].eq(
            matched[f"{column}_reference"]
        ).all():

            raise ValueError(
                f"T32 reference mismatch: {column}"
            )

    matched["reference_error"] = (
        matched["y_pred_scenario"]
        - matched["y_pred_reference"]
    ).abs()

    if not np.isfinite(
        matched["reference_error"]
    ).all():
        raise ValueError("Invalid reference error.")

    if matched["reference_error"].gt(
        REFERENCE_TOLERANCE
    ).any():
        raise ValueError(
            "Baseline does not reproduce T32."
        )

    return matched.drop(columns="_merge")


def create_model(config, model_name):

    if model_name == "xgboost_tuned":
        path = config["inputs"]["xgboost_config"]
    elif model_name == "sarimax_tuned":
        path = config["inputs"]["sarimax_config"]
    else:
        raise ValueError(f"Unsupported model: {model_name}")

    if model_name == config["model"]["primary_model"]:
        expected_version = config["model"]["model_version"]
    elif model_name == config["model"]["backup_model"]:
        expected_version = config["model"]["backup_model_version"]
    else:
        raise ValueError(f"Model not in config roles: {model_name}")

    model = MODEL_CLASSES[model_name](path)

    if model.model_version != expected_version:
        raise ValueError("Unexpected model version.")

    return model


def run_fold(
    config,
    fold,
    mode,
    generator,
    reference,
):

    market_frames = []
    bog_frames = []
    audit_rows = []

    model_names = [
        config["model"]["primary_model"],
        config["model"]["backup_model"],
    ]

    bog_engine = None

    if config["bog"]["enabled"]:

        estimator = BOGScenarioEstimator(
            config["inputs"]["bog_config"]
        )

        estimator.fit(fold.train_df)

        bog_engine = BOGWhatIfEngine(estimator)

    evaluation = fold.eval_df.sort_values(
        ["effective_at_local", "product_id"]
    ).copy()

    for name in model_names:

        model = create_model(config, name)

        model.fit(fold.train_df)

        engine = ScenarioEngine(
            model=model,
            generator=generator,
            model_name=name,
        )

        model_frames = []

        event_count = 0
        actual_update_count = 0

        for _, event in evaluation.groupby(
            "effective_at_local",
            sort=True,
        ):

            event = event.copy(deep=True)

            # All nine scenarios use the same fitted state.
            market = engine.run(event)

            market["mode"] = mode
            market["fold_id"] = fold.fold_id

            market["dataset_run_id"] = (
                config["dataset_run_id"]
            )

            model_frames.append(market)

            if bog_engine is not None:

                bog = bog_engine.run(market)

                bog_frames.append(bog)

            # Update exactly once, using observed actuals only.
            # Never update with hypothetical scenario prices.
            model.update(event)

            event_count += 1
            actual_update_count += len(event)

        predictions = pd.concat(
            model_frames,
            ignore_index=True,
        )

        expected_rows = len(evaluation) * 9

        if len(predictions) != expected_rows:
            raise RuntimeError(
                "Unexpected fold prediction count."
            )

        if actual_update_count != len(evaluation):
            raise RuntimeError(
                "Unexpected actual history update count."
            )

        fold_reference = reference.loc[
            reference["mode"].eq(mode)
            & reference["fold_id"].eq(fold.fold_id)
            & reference["model_name"].eq(name)
        ]

        matched = validate_baseline(
            predictions,
            fold_reference,
        )

        valid_n = int(
            predictions["sensitivity_valid"].sum()
        )

        audit_rows.append({
            "mode": mode,
            "fold_id": fold.fold_id,
            "model_name": name,
            "model_version": model.model_version,
            "train_n": len(fold.train_df),
            "evaluation_n": len(evaluation),
            "event_count": event_count,
            "actual_update_count": actual_update_count,
            "scenario_count": 9,
            "prediction_n": len(predictions),
            "baseline_n": len(matched),
            "sensitivity_valid_n": valid_n,
            "sensitivity_excluded_n": (
                len(predictions) - valid_n
            ),
            "fallback_n": int(
                predictions["used_fallback"].sum()
            ),
            "unavailable_shock_n": int(
                (
                    predictions["brent_shock_unavailable"]
                    | predictions["fx_shock_unavailable"]
                ).sum()
            ),
            "max_reference_error": float(
                matched["reference_error"].max()
            ),
            "status": "PASS",
        })

        market_frames.append(predictions)

        print(
            f"{mode} | {fold.fold_id} | {name} | "
            f"rows={len(predictions)} | "
            f"valid={valid_n} | "
            f"reference_error="
            f"{matched['reference_error'].max():.8f} | PASS",
            flush=True,
        )

    return market_frames, bog_frames, audit_rows


def summarize_coverage(market):

    rows = []

    for keys, group in market.groupby(
        ["mode", "model_name"],
        sort=True,
    ):

        mode, model_name = keys

        valid = int(group["sensitivity_valid"].sum())

        rows.append({
            "mode": mode,
            "model_name": model_name,
            "total_n": len(group),
            "valid_n": valid,
            "excluded_n": len(group) - valid,
            "coverage_pct": valid / len(group) * 100,
            "fallback_n": int(
                group["used_fallback"].sum()
            ),
            "baseline_fallback_n": int(
                group["baseline_used_fallback"].sum()
            ),
            "unavailable_shock_n": int(
                (
                    group["brent_shock_unavailable"]
                    | group["fx_shock_unavailable"]
                ).sum()
            ),
        })

    return pd.DataFrame(rows)


def summarize_model_comparison(comparison):

    rows = []

    group_columns = [
        "mode",
        "product_id",
        "unit_code",
        "scenario_id",
    ]

    for keys, group in comparison.groupby(
        group_columns,
        sort=True,
    ):

        valid = group.loc[
            group["comparison_valid"]
        ]

        row = dict(zip(group_columns, keys))

        row.update({
            "total_n": len(group),
            "valid_n": len(valid),
            "excluded_n": len(group) - len(valid),
            "mean_sensitivity_gap": (
                valid["sensitivity_gap"].mean()
            ),
            "mean_absolute_sensitivity_gap": (
                valid["absolute_sensitivity_gap"].mean()
            ),
            "direction_agreement_pct": (
                valid["direction_agreement"].mean() * 100
                if not valid.empty
                else np.nan
            ),
            "causal_interpretation": False,
        })

        rows.append(row)

    return pd.DataFrame(rows)


def summarize_interactions(interactions):

    rows = []

    group_columns = [
        "mode",
        "model_name",
        "product_id",
        "unit_code",
        "scenario_id",
    ]

    for keys, group in interactions.groupby(
        group_columns,
        sort=True,
    ):

        valid = group.loc[
            group["interaction_valid"]
        ]

        row = dict(zip(group_columns, keys))

        row.update({
            "total_n": len(group),
            "valid_n": len(valid),
            "excluded_n": len(group) - len(valid),
            "mean_interaction_delta": (
                valid["interaction_delta"].mean()
            ),
            "mean_absolute_interaction_delta": (
                valid["interaction_delta"].abs().mean()
            ),
            "causal_interpretation": False,
        })

        rows.append(row)

    return pd.DataFrame(rows)


def run_what_if_benchmark(
    config_path=DEFAULT_CONFIG,
):

    config_path = Path(config_path)

    config = load_config(config_path)

    selection = validate_selection(config)

    reference = load_reference(config)

    data, dataset_metadata = load_development_data(
        Path(config["processed_dir"]),
        config["dataset_run_id"],
    )

    validate_development(data)

    generator = MarketScenarioGenerator(
        brent_shocks=(
            config["scenario_design"]["brent_change_pct"]
        ),
        fx_shocks=(
            config["scenario_design"]["usd_vnd_change_pct"]
        ),
    )

    all_market = []
    all_bog = []
    all_audit = []

    print("\n=== T34 WHAT-IF BENCHMARK ===")

    print("Development rows:", len(data))
    print("Market scenarios:", len(generator.scenario_names_))
    print("Final test locked: True")

    for mode in MODES:

        folds = list(
            iter_validation_splits(
                data,
                config_path=(
                    config["inputs"]["validation_config"]
                ),
                mode=mode,
            )
        )

        counts = tuple(
            len(fold.eval_df)
            for fold in folds
        )

        if counts != EXPECTED_FOLD_COUNTS:
            raise ValueError(
                f"Unexpected fold counts: {mode}: {counts}"
            )

        for fold in folds:

            print(
                f"\nRunning {mode} / {fold.fold_id}",
                flush=True,
            )

            market, bog, audit = run_fold(
                config,
                fold,
                mode,
                generator,
                reference,
            )

            all_market.extend(market)
            all_bog.extend(bog)
            all_audit.extend(audit)

    market = pd.concat(
        all_market,
        ignore_index=True,
    )

    audit = pd.DataFrame(all_audit)

    if len(market) != 18576:
        raise RuntimeError(
            "Unexpected total market prediction count."
        )

    if len(audit) != 16:
        raise RuntimeError(
            "Expected sixteen model-fold combinations."
        )

    if market.duplicated([
        *KEY_COLUMNS,
        "scenario_id",
    ]).any():
        raise ValueError("Duplicate market predictions.")

    baseline = validate_baseline(
        market,
        reference,
    )

    if len(baseline) != 2064:
        raise RuntimeError(
            "Unexpected total baseline count."
        )

    market_summary = summarize_market_scenarios(
        market
    )

    fold_summary = summarize_market_scenarios(
        market,
        by_fold=True,
    )

    comparison = compare_model_sensitivity(
        market,
        primary_model=config["model"]["primary_model"],
        backup_model=config["model"]["backup_model"],
    )

    interactions = calculate_market_interactions(
        market
    )

    coverage = summarize_coverage(market)

    comparison_summary = summarize_model_comparison(
        comparison
    )

    interaction_summary = summarize_interactions(
        interactions
    )

    if len(comparison) != 9288:
        raise RuntimeError(
            "Unexpected paired comparison count."
        )

    if len(interactions) != 8256:
        raise RuntimeError(
            "Unexpected market interaction count."
        )

    reports = {
        "fold_audit.csv": audit,
        "scenario_coverage.csv": coverage,
        "baseline_reproduction.csv": baseline,
        "market_sensitivity.csv": market_summary,
        "market_sensitivity_per_fold.csv": fold_summary,
        "model_comparison_summary.csv": comparison_summary,
        "market_interaction_summary.csv": interaction_summary,
        "market_predictions.csv": market,
        "model_comparison.csv": comparison,
        "market_interactions.csv": interactions,
    }

    bog_n = 0
    bog_supported_spend_n = 0
    bog_unsupported_spend_n = 0

    if config["bog"]["enabled"]:

        bog = pd.concat(
            all_bog,
            ignore_index=True,
        )

        bog_n = len(bog)

        if bog_n != 37152:
            raise RuntimeError(
                "Unexpected total BOG scenario count."
            )

        if bog.duplicated([
            *KEY_COLUMNS,
            "combined_scenario_id",
        ]).any():
            raise ValueError("Duplicate BOG scenarios.")

        spend = bog.loc[
            bog["bog_action"].eq("SPEND")
        ]

        bog_supported_spend_n = int(
            spend["bog_scenario_available"].sum()
        )

        bog_unsupported_spend_n = int(
            (~spend["bog_scenario_available"]).sum()
        )

        reports["bog_scenarios.csv"] = bog

        reports["bog_scenario_summary.csv"] = (
            summarize_bog_scenarios(bog)
        )

        # Generate configurable multi-level BOG withdrawal/levy calibration grid
        # per expanding fold (fit strictly on fold.train_df to preserve temporal causality).
        cal_frames = []
        for cal_fold in iter_validation_splits(
            data,
            config_path=config["inputs"]["validation_config"],
            mode="expanding",
        ):
            fold_primary_baseline = market.loc[
                market["mode"].eq("expanding")
                & market["fold_id"].eq(cal_fold.fold_id)
                & market["model_name"].eq(config["model"]["primary_model"])
                & market["is_baseline"]
            ].copy()
            if fold_primary_baseline.empty:
                continue
            cal_estimator = BOGScenarioEstimator(config["inputs"]["bog_config"])
            cal_estimator.fit(cal_fold.train_df)
            cal_engine = BOGWhatIfEngine(cal_estimator)
            cal_frames.append(
                cal_engine.run_calibration_grid(
                    fold_primary_baseline,
                    spend_levels=(0.0, 150.0, 300.0, 500.0, 700.0),
                    contribute_levels=(300.0,),
                )
            )
        if cal_frames:
            reports["bog_calibration_grid.csv"] = pd.concat(
                cal_frames, ignore_index=True
            )

    metadata = {
        "schema_version": "petrotwin-what-if-benchmark-v1",
        "dataset_run_id": config["dataset_run_id"],
        "development_n": len(data),
        "config_sha256": file_sha256(config_path),
        "selection_sha256": file_sha256(
            Path(config["inputs"]["model_selection"])
        ),
        "reference_sha256": file_sha256(REFERENCE_PATH),
        "input_config_hashes": {
            name: file_sha256(Path(path))
            for name, path in config["inputs"].items()
        },
        "dataset_metadata": dataset_metadata,
        "selection_status": selection["status"],
        "primary_model": config["model"]["primary_model"],
        "backup_model": config["model"]["backup_model"],
        "primary_model_version": config["model"]["model_version"],
        "backup_model_version": config["model"]["backup_model_version"],
        "validation_modes": list(MODES),
        "model_fold_combinations": len(audit),
        "market_scenario_count": 9,
        "market_prediction_n": len(market),
        "baseline_prediction_n": len(baseline),
        "model_comparison_n": len(comparison),
        "market_interaction_n": len(interactions),
        "sensitivity_valid_n": int(
            market["sensitivity_valid"].sum()
        ),
        "sensitivity_excluded_n": int(
            (~market["sensitivity_valid"]).sum()
        ),
        "bog_enabled": config["bog"]["enabled"],
        "bog_scenario_n": bog_n,
        "bog_supported_spend_n": bog_supported_spend_n,
        "bog_unsupported_spend_n": bog_unsupported_spend_n,
        "max_reference_error": float(
            baseline["reference_error"].max()
        ),
        "reference_tolerance": REFERENCE_TOLERANCE,
        "forecast_horizon": 1,
        "forecast_origin_policy": (
            config["forecast"]["forecast_origin_policy"]
        ),
        "availability_policy": (
            config["forecast"]["availability_policy"]
        ),
        "scenario_refit": False,
        "scenario_history_update": False,
        "actual_history_update": True,
        "final_test_locked": True,
        "independent_test_evaluated": False,
        "point_in_time_verified": False,
        "pre_bog_formula_verified": False,
        "bog_probability_reestimated": False,
        "causal_interpretation": False,
        "production_ready": False,
        "limitations": config["limitations"],
    }

    output_dir = Path(config["output_dir"])

    output_dir.mkdir(
        parents=True,
        exist_ok=True,
    )

    for filename, frame in reports.items():

        frame.to_csv(
            output_dir / filename,
            index=False,
            encoding="utf-8",
        )

    metadata["report_hashes"] = {
        filename: file_sha256(output_dir / filename)
        for filename in reports
    }

    (output_dir / "metadata.json").write_text(
        json.dumps(
            metadata,
            indent=2,
            ensure_ascii=False,
            default=str,
        ),
        encoding="utf-8",
    )

    print("\n=== FINAL BENCHMARK SUMMARY ===")

    print("Development rows:", len(data))
    print("Model-fold combinations:", len(audit))
    print("Market predictions:", len(market))
    print("Baseline predictions:", len(baseline))
    print("Model comparisons:", len(comparison))
    print("Market interactions:", len(interactions))
    print("BOG scenarios:", bog_n)
    print("BOG supported SPEND:", bog_supported_spend_n)
    print("BOG unsupported SPEND:", bog_unsupported_spend_n)

    print(
        "Maximum T32 reference error:",
        metadata["max_reference_error"],
    )

    print("\n=== SENSITIVITY COVERAGE ===")

    print(
        coverage.round(4).to_string(index=False)
    )

    print("\nReports saved to:", output_dir)

    print("\nT34 WHAT-IF BENCHMARK PASS")

    return metadata


def main():

    parser = argparse.ArgumentParser(
        description="Run PetroTwin T34 what-if benchmark."
    )

    parser.add_argument(
        "--config",
        default=str(DEFAULT_CONFIG),
    )

    args = parser.parse_args()

    run_what_if_benchmark(args.config)


if __name__ == "__main__":
    main()
