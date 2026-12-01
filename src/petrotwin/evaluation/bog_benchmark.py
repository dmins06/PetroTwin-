
"""T32b provisional BOG spending probability benchmark."""

import json
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import yaml

from petrotwin.evaluation.metrics import compute_bog_metrics
from petrotwin.evaluation.model_benchmark import (
    file_sha256,
    load_development_data,
)
from petrotwin.evaluation.splits import iter_validation_splits
from petrotwin.features.pipeline import build_features
from petrotwin.models.bog import (
    BOGProbabilityModel,
    BOGScenarioEstimator,
)


DEFAULT_CONFIG = Path("configs/bog.yaml")

TARGET = "stabilization_fund_subsidy"

KEYS = [
    "product_id",
    "effective_at_local",
]

METHODS = [
    "historical_frequency",
    "logistic_regression",
]


def load_config(path):
    with open(path, encoding="utf-8") as file:
        config = yaml.safe_load(file)

    if not config["evaluation"]["final_test_locked"]:
        raise ValueError("Final test must remain locked.")

    return config


def normalize_times(data):
    result = data.copy()

    result["effective_at_local"] = pd.to_datetime(
        result["effective_at_local"],
        utc=True,
        errors="raise",
    ).dt.tz_convert("Asia/Ho_Chi_Minh")

    if result["effective_at_local"].isna().any():
        raise ValueError("Missing event timestamps.")

    return result


def validate_development(data):
    data = normalize_times(data)

    if data.empty:
        raise ValueError("Empty development data.")

    if (data["effective_at_local"].dt.year >= 2026).any():
        raise ValueError("Final test is locked.")

    if data.duplicated(KEYS).any():
        raise ValueError("Duplicate event keys.")

    labels = pd.to_numeric(
        data[TARGET],
        errors="raise",
    )

    known = labels.notna()

    if not labels[known].isin([0, 1]).all():
        raise ValueError("Invalid binary BOG labels.")

    amounts = pd.to_numeric(
        data["stabilization_fund_subsidy_amount"],
        errors="raise",
    )

    if not amounts[labels.eq(0)].eq(0).all():
        raise ValueError("Invalid NO_SPEND amounts.")

    if not amounts[labels.eq(1)].gt(0).all():
        raise ValueError("Invalid SPEND amounts.")

    if not np.isfinite(amounts[known]).all():
        raise ValueError("Invalid known BOG amounts.")

    if amounts[~known].notna().any():
        raise ValueError(
            "Unknown BOG labels must preserve missing amounts."
        )

    data[TARGET] = labels

    return data.sort_values(
        ["effective_at_local", "product_id"]
    ).reset_index(drop=True)


def prepare_fold_features(train, evaluation, config):
    train = validate_development(train)
    evaluation = validate_development(evaluation)

    train_end = train["effective_at_local"].max()
    eval_start = evaluation["effective_at_local"].min()

    if train_end >= eval_start:
        raise ValueError("Training and evaluation overlap.")

    combined = pd.concat(
        [train, evaluation],
        ignore_index=True,
    )

    feature_config = config["features"]

    features = build_features(
        combined,
        lags=tuple(feature_config["lags"]),
        rolling_windows=tuple(
            feature_config["rolling_windows"]
        ),
        bog_annotations=None,
        market_observations=None,
        fx_max_age_days=int(
            feature_config["fx_max_age_days"]
        ),
        require_target=True,
    )

    features = normalize_times(features)

    required = (
        feature_config["numeric_columns"]
        + feature_config["categorical_columns"]
    )

    missing = set(required).difference(features.columns)

    if missing:
        raise ValueError(
            f"Missing configured features: {sorted(missing)}"
        )

    if features.duplicated(KEYS).any():
        raise ValueError("Duplicate feature keys.")

    train_features = train[KEYS].merge(
        features,
        on=KEYS,
        how="left",
        validate="one_to_one",
        indicator=True,
    )

    eval_features = evaluation[KEYS].merge(
        features,
        on=KEYS,
        how="left",
        validate="one_to_one",
        indicator=True,
    )

    for frame in [train_features, eval_features]:
        if not frame["_merge"].eq("both").all():
            raise ValueError("Missing feature rows.")

    train_features = train_features.drop(columns="_merge")
    eval_features = eval_features.drop(columns="_merge")

    return train_features, eval_features


def audit_feature_causality(train, evaluation, config):
    """Check that current/future targets cannot affect earlier predictors."""

    _, original = prepare_fold_features(
        train,
        evaluation,
        config,
    )

    evaluation = normalize_times(evaluation)

    first_event = evaluation["effective_at_local"].min()

    changed = evaluation.copy()

    # Modify targets without modifying current market inputs.
    changed["price_value"] = (
        changed["price_value"] * 1.25
    )

    changed["price_change_value"] = (
        changed["price_change_value"] + 500
    )

    changed[TARGET] = 1.0
    changed["stabilization_fund_subsidy_amount"] = 500.0

    _, modified = prepare_fold_features(
        train,
        changed,
        config,
    )

    columns = (
        config["features"]["numeric_columns"]
        + config["features"]["categorical_columns"]
    )

    audit_columns = list(dict.fromkeys(KEYS + columns))

    left = original.loc[
        original["effective_at_local"].eq(first_event),
        audit_columns,
    ].sort_values(KEYS).reset_index(drop=True)

    right = modified.loc[
        modified["effective_at_local"].eq(first_event),
        audit_columns,
    ].sort_values(KEYS).reset_index(drop=True)

    pd.testing.assert_frame_equal(
        left,
        right,
        check_dtype=False,
    )


def evaluate_fold(
    train,
    evaluation,
    mode,
    fold_id,
    scope,
    config_path,
    config,
):
    train = validate_development(train)
    evaluation = validate_development(evaluation)

    train_features, eval_features = prepare_fold_features(
        train,
        evaluation,
        config,
    )

    audit_feature_causality(
        train,
        evaluation,
        config,
    )

    outputs = []

    for method in METHODS:
        model = BOGProbabilityModel(
            config_path=config_path,
            method=method,
        )

        model.fit(train_features)

        inputs = eval_features[
            KEYS + model.numeric_columns
        ].copy()

        predictions = model.predict(inputs)

        actuals = evaluation[
            KEYS + [TARGET, "unit_code"]
        ].rename(columns={TARGET: "y_true"})

        predictions = predictions.merge(
            actuals,
            on=KEYS,
            how="left",
            validate="one_to_one",
            indicator=True,
        )

        if not predictions["_merge"].eq("both").all():
            raise ValueError("Prediction key mismatch.")

        predictions = predictions.drop(columns="_merge")

        if len(predictions) != len(evaluation):
            raise ValueError("Prediction count mismatch.")

        predictions["scope"] = scope
        predictions["mode"] = mode
        predictions["fold_id"] = str(fold_id)

        predictions["train_rows"] = model.train_n_
        predictions["train_labeled_n"] = model.labeled_n_
        predictions["train_spend_n"] = (
            model.class_counts_["SPEND"]
        )
        predictions["train_no_spend_n"] = (
            model.class_counts_["NO_SPEND"]
        )

        predictions["train_end_local"] = model.train_end_

        predictions["dataset_run_id"] = (
            config["dataset_run_id"]
        )

        predictions["label_semantics"] = (
            "binary_no_spend_vs_spend"
        )

        predictions["feature_causality_audit_passed"] = True

        outputs.append(predictions)

        print(
            f"PASS {scope} {mode} {fold_id} "
            f"{method}: "
            f"rows={len(predictions)}, "
            f"known={predictions['y_true'].notna().sum()}, "
            f"spend={predictions['y_true'].eq(1).sum()}, "
            f"fallback={model.used_fallback_}"
        )

    return pd.concat(outputs, ignore_index=True)


def calculate_metrics(predictions, group_columns, config):
    rows = []

    for keys, group in predictions.groupby(
        group_columns,
        sort=True,
        dropna=False,
    ):
        if not isinstance(keys, tuple):
            keys = (keys,)

        labels = group["y_true"]
        probabilities = group["p_spend"]
        predicted = group["predicted_spend"]

        metrics = compute_bog_metrics(
            y_true=labels.to_numpy(),
            y_pred=predicted.to_numpy(),
            y_prob=probabilities.to_numpy(),
            threshold=float(
                config["evaluation"][
                    "classification_threshold"
                ]
            ),
            positive_class=1,
        )

        row = dict(zip(group_columns, keys))

        row["evaluation_semantics"] = (
            "binary_spend_probability"
        )

        row["no_spend_support"] = int(
            labels.eq(0).sum()
        )

        row["spend_support"] = int(
            labels.eq(1).sum()
        )

        row["unknown_support"] = int(
            labels.isna().sum()
        )

        row["contribute_supported"] = False

        row["no_action_identifiable"] = False

        row["fallback_count"] = int(
            group["used_fallback"].sum()
        )

        row["fallback_rate"] = float(
            group["used_fallback"].mean()
        )

        for key, value in metrics.items():
            if isinstance(value, (dict, list, tuple)):
                row[key] = json.dumps(
                    value,
                    ensure_ascii=False,
                    default=str,
                )
            else:
                row[key] = value

        rows.append(row)

    return pd.DataFrame(rows)


def validate_predictions(predictions, config):
    predictions = normalize_times(predictions)

    if (
        predictions["effective_at_local"].dt.year >= 2026
    ).any():
        raise ValueError("Final test predictions detected.")

    key_columns = [
        "scope",
        "mode",
        "fold_id",
        "model_name",
    ] + KEYS

    if predictions.duplicated(key_columns).any():
        raise ValueError("Duplicate benchmark predictions.")

    probabilities = predictions["p_spend"]

    if not np.isfinite(probabilities).all():
        raise ValueError("Non-finite probabilities.")

    if not probabilities.between(0, 1).all():
        raise ValueError("Probabilities outside [0, 1].")

    if not np.allclose(
        probabilities + predictions["p_no_spend"],
        1.0,
    ):
        raise ValueError("Binary probabilities must sum to one.")

    if predictions["p_contribute"].notna().any():
        raise ValueError("Unsupported CONTRIBUTE probabilities.")

    if predictions["p_no_action"].notna().any():
        raise ValueError("Unsupported NO_ACTION probabilities.")

    origins = pd.to_datetime(
        predictions["forecast_origin_local"],
        utc=True,
    )

    events = pd.to_datetime(
        predictions["effective_at_local"],
        utc=True,
    )

    if not (events - origins).eq(
        pd.Timedelta(seconds=1)
    ).all():
        raise ValueError("Unexpected forecast origin.")

    official = predictions.loc[
        predictions["scope"].eq("official")
    ]

    expected_rows = int(
        config["evaluation"]["expected_validation_rows"]
    )

    expected_known = int(
        config["evaluation"]["expected_valid_labels"]
    )

    for _, group in official.groupby(
        ["mode", "model_name"]
    ):
        if len(group) != expected_rows:
            raise ValueError("Official row count mismatch.")

        if group["y_true"].notna().sum() != expected_known:
            raise ValueError("Official label count mismatch.")

        if group["y_true"].eq(1).any():
            raise ValueError(
                "Unexpected SPEND labels in official validation."
            )

    comparison_keys = [
        "scope",
        "mode",
        "fold_id",
    ] + KEYS

    for _, group in predictions.groupby(
        ["scope", "mode"]
    ):
        models = list(group.groupby("model_name"))

        if len(models) != 2:
            raise ValueError("Expected two BOG models.")

        columns = comparison_keys + ["y_true"]

        left = models[0][1][columns].sort_values(
            comparison_keys
        ).reset_index(drop=True)

        right = models[1][1][columns].sort_values(
            comparison_keys
        ).reset_index(drop=True)

        pd.testing.assert_frame_equal(left, right)


def run_bog_benchmark(config_path=DEFAULT_CONFIG):
    config_path = Path(config_path)
    config = load_config(config_path)

    run_id = config["dataset_run_id"]

    development, dataset_metadata = load_development_data(
        Path(config["processed_dir"]),
        run_id,
    )

    development = validate_development(development)

    print("DEVELOPMENT ROWS:", len(development))

    if len(development) != 1148:
        raise ValueError("Unexpected development row count.")

    outputs = []
    scenario_outputs = []

    price_path = Path(
        "reports/t32/comparison_oof_predictions.csv"
    )

    price_predictions = pd.read_csv(price_path)

    price_predictions = price_predictions.loc[
        price_predictions["model_name"].eq("xgboost_tuned")
    ].copy()

    price_predictions = normalize_times(price_predictions)

    price_predictions["fold_id"] = (
        price_predictions["fold_id"].astype(str)
    )

    if len(price_predictions) != 1032:
        raise ValueError("Unexpected T32 price prediction count.")

    if not price_predictions["dataset_run_id"].eq(run_id).all():
        raise ValueError("T32 dataset mismatch.")

    if (
        price_predictions["effective_at_local"].dt.year >= 2026
    ).any():
        raise ValueError("Final test price predictions detected.")

    for mode in config["evaluation"]["modes"]:

        for split in iter_validation_splits(
            development,
            config_path=config["evaluation"]["validation_config"],
            mode=mode,
        ):
            fold_predictions = evaluate_fold(
                train=split.train_df,
                evaluation=split.eval_df,
                mode=mode,
                fold_id=split.fold_id,
                scope="official",
                config_path=config_path,
                config=config,
            )

            outputs.append(fold_predictions)

            probabilities = fold_predictions.loc[
                fold_predictions["model_name"].eq(
                    config["model_name"]
                )
            ].copy()

            prices = price_predictions.loc[
                price_predictions["mode"].eq(mode)
                & price_predictions["fold_id"].eq(
                    str(split.fold_id)
                )
            ].copy()

            scenario_input = prices[
                KEYS + [
                    "forecast_origin_local",
                    "unit_code",
                    "y_pred",
                ]
            ].merge(
                probabilities[
                    KEYS + ["p_spend"]
                ],
                on=KEYS,
                how="inner",
                validate="one_to_one",
            )

            if len(scenario_input) != len(split.eval_df):
                raise ValueError(
                    "T32 and BOG scenario keys do not match."
                )

            estimator = BOGScenarioEstimator(
                config_path=config_path
            )

            estimator.fit(split.train_df)

            scenarios = estimator.predict(scenario_input)

            scenarios["mode"] = mode
            scenarios["fold_id"] = str(split.fold_id)
            scenarios["price_model_name"] = "xgboost_tuned"
            scenarios["bog_model_name"] = config["model_name"]
            scenarios["dataset_run_id"] = run_id

            scenario_outputs.append(scenarios)

    historical = config["evaluation"][
        "supplementary_historical_check"
    ]

    if historical["enabled"]:

        years = development["effective_at_local"].dt.year

        for year in historical["validation_years"]:

            if year >= 2024:
                raise ValueError(
                    "Historical validation must precede 2024."
                )

            train = development.loc[
                years < year
            ].copy()

            evaluation = development.loc[
                years.eq(year)
            ].copy()

            outputs.append(
                evaluate_fold(
                    train=train,
                    evaluation=evaluation,
                    mode="historical_expanding",
                    fold_id=f"historical_{year}",
                    scope="supplementary_historical",
                    config_path=config_path,
                    config=config,
                )
            )

    predictions = pd.concat(
        outputs,
        ignore_index=True,
    )

    validate_predictions(predictions, config)

    scenarios = pd.concat(
        scenario_outputs,
        ignore_index=True,
    )

    if len(scenarios) != 1032:
        raise ValueError("Scenario count mismatch.")

    group_columns = [
        "scope",
        "mode",
        "model_name",
    ]

    pooled = calculate_metrics(
        predictions,
        group_columns,
        config,
    )

    per_fold = calculate_metrics(
        predictions,
        group_columns + ["fold_id"],
        config,
    )

    per_product = calculate_metrics(
        predictions,
        group_columns + ["product_id"],
        config,
    )

    output_dir = Path(config["output_dir"])

    output_dir.mkdir(
        parents=True,
        exist_ok=True,
    )

    reports = {
        "oof_predictions.csv": predictions,
        "metrics_pooled.csv": pooled,
        "metrics_per_fold.csv": per_fold,
        "metrics_per_product.csv": per_product,
        "scenario_predictions.csv": scenarios,
    }

    for filename, frame in reports.items():
        frame.to_csv(
            output_dir / filename,
            index=False,
        )

    metadata = {
        "schema_version": "petrotwin-bog-benchmark-v1",
        "created_at_utc": datetime.now(
            timezone.utc
        ).isoformat(),
        "dataset_run_id": run_id,
        "dataset_metadata": dataset_metadata,
        "config_sha256": file_sha256(config_path),
        "validation_config_sha256": file_sha256(
            Path(config["evaluation"]["validation_config"])
        ),
        "price_predictions_sha256": file_sha256(price_path),
        "prediction_rows": len(predictions),
        "scenario_rows": len(scenarios),
        "development_rows": len(development),
        "primary_metric": "brier_score",
        "evaluation_semantics": "binary_spend_probability",
        "final_test_locked": True,
        "independent_test_evaluated": False,
        "point_in_time_verified": False,
        "calibration_verified": False,
        "contribute_supported": False,
        "no_action_identifiable": False,
        "pre_bog_formula_verified": False,
        "production_ready": False,
        "limitations": config["limitations"],
    }

    with open(
        output_dir / "metadata.json",
        "w",
        encoding="utf-8",
    ) as file:
        json.dump(
            metadata,
            file,
            indent=2,
            ensure_ascii=False,
            default=str,
        )

    print("\n===== BOG POOLED METRICS =====")

    display_columns = [
        "scope",
        "mode",
        "model_name",
        "status",
        "valid_n",
        "spend_support",
        "brier_score",
        "log_loss",
        "accuracy",
    ]

    print(
        pooled[
            [
                column
                for column in display_columns
                if column in pooled.columns
            ]
        ].to_string(index=False)
    )

    print("\n===== SCENARIO STATUS =====")

    print(
        scenarios["scenario_status"]
        .value_counts(dropna=False)
        .to_string()
    )

    print("\nTOTAL PREDICTIONS:", len(predictions))
    print("TOTAL SCENARIOS:", len(scenarios))
    print("OUTPUT DIR:", output_dir)
    print("T32b BOG BENCHMARK PASS")

    return reports


if __name__ == "__main__":
    run_bog_benchmark()
