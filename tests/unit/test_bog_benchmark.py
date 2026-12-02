
"""T32b BOG benchmark unit and report regression tests."""

import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from petrotwin.evaluation.bog_benchmark import (
    load_config,
    validate_development,
    validate_predictions,
    prepare_fold_features,
    audit_feature_causality,
    calculate_metrics,
)
from petrotwin.evaluation.model_benchmark import (
    file_sha256,
    load_development_data,
)
from petrotwin.evaluation.splits import (
    iter_validation_splits,
)


CONFIG_PATH = Path("configs/bog.yaml")
REPORT_DIR = Path("reports/t32b")

KEYS = [
    "product_id",
    "effective_at_local",
]


@pytest.fixture(scope="module")
def config():
    return load_config(CONFIG_PATH)


@pytest.fixture(scope="module")
def development(config):
    data, _ = load_development_data(
        Path(config["processed_dir"]),
        config["dataset_run_id"],
    )

    return validate_development(data)


@pytest.fixture(scope="module")
def predictions():
    return pd.read_csv(
        REPORT_DIR / "oof_predictions.csv"
    )


@pytest.fixture(scope="module")
def scenarios():
    return pd.read_csv(
        REPORT_DIR / "scenario_predictions.csv"
    )


@pytest.fixture(scope="module")
def pooled():
    return pd.read_csv(
        REPORT_DIR / "metrics_pooled.csv"
    )


@pytest.fixture(scope="module")
def metadata():
    with open(
        REPORT_DIR / "metadata.json",
        encoding="utf-8",
    ) as file:
        return json.load(file)


@pytest.fixture(scope="module")
def first_fold(development, config):
    return next(
        iter_validation_splits(
            development,
            config_path=config["evaluation"][
                "validation_config"
            ],
            mode="expanding",
        )
    )


def test_development_row_count(development):
    assert len(development) == 1148


def test_development_label_counts(development):
    labels = development[
        "stabilization_fund_subsidy"
    ]

    assert labels.eq(0).sum() == 349
    assert labels.eq(1).sum() == 111
    assert labels.isna().sum() == 688


def test_reject_final_test(development):
    data = development.iloc[:10].copy()

    data.loc[
        data.index[0],
        "effective_at_local",
    ] = pd.Timestamp(
        "2026-01-01",
        tz="Asia/Ho_Chi_Minh",
    )

    with pytest.raises(ValueError):
        validate_development(data)


def test_reject_duplicate_event(development):
    data = pd.concat(
        [
            development,
            development.iloc[:1],
        ],
        ignore_index=True,
    )

    with pytest.raises(ValueError):
        validate_development(data)


def test_reject_invalid_bog_label(development):
    data = development.copy()

    data.loc[
        data.index[0],
        "stabilization_fund_subsidy",
    ] = 2.0

    with pytest.raises(ValueError):
        validate_development(data)


def test_fold_feature_row_counts(first_fold, config):
    train, evaluation = prepare_fold_features(
        first_fold.train_df,
        first_fold.eval_df,
        config,
    )

    assert len(train) == 632
    assert len(evaluation) == 105

    assert not train.duplicated(KEYS).any()
    assert not evaluation.duplicated(KEYS).any()


def test_reject_overlapping_fold(first_fold, config):
    with pytest.raises(ValueError):
        prepare_fold_features(
            first_fold.train_df,
            first_fold.train_df,
            config,
        )


def test_configured_features_exist(first_fold, config):
    train, evaluation = prepare_fold_features(
        first_fold.train_df,
        first_fold.eval_df,
        config,
    )

    columns = (
        config["features"]["numeric_columns"]
        + config["features"]["categorical_columns"]
    )

    assert set(columns).issubset(train.columns)
    assert set(columns).issubset(evaluation.columns)


def test_no_current_target_predictors(config):
    columns = set(
        config["features"]["numeric_columns"]
        + config["features"]["categorical_columns"]
    )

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

    assert columns.isdisjoint(forbidden)


def test_feature_causality(first_fold, config):
    audit_feature_causality(
        first_fold.train_df,
        first_fold.eval_df,
        config,
    )


def test_future_targets_do_not_change_training(
    first_fold,
    config,
):
    train_original, _ = prepare_fold_features(
        first_fold.train_df,
        first_fold.eval_df,
        config,
    )

    changed = first_fold.eval_df.copy()

    changed["price_value"] *= 2

    changed["price_change_value"] += 1000

    changed["stabilization_fund_subsidy"] = 1.0

    changed[
        "stabilization_fund_subsidy_amount"
    ] = 1000.0

    train_modified, _ = prepare_fold_features(
        first_fold.train_df,
        changed,
        config,
    )

    columns = list(dict.fromkeys(
        KEYS
        + config["features"]["numeric_columns"]
        + config["features"]["categorical_columns"]
    ))

    pd.testing.assert_frame_equal(
        train_original[columns],
        train_modified[columns],
        check_dtype=False,
    )


def test_prediction_count(predictions):
    assert len(predictions) == 2824


def test_prediction_validation(predictions, config):
    validate_predictions(
        predictions,
        config,
    )


def test_no_final_test_predictions(predictions):
    years = pd.to_datetime(
        predictions["effective_at_local"],
        utc=True,
    ).dt.tz_convert(
        "Asia/Ho_Chi_Minh"
    ).dt.year

    assert years.max() == 2025


def test_official_prediction_counts(predictions):
    official = predictions.loc[
        predictions["scope"].eq("official")
    ]

    counts = official.groupby(
        ["mode", "model_name"]
    ).size()

    assert len(counts) == 4
    assert counts.eq(516).all()


def test_official_missing_labels(predictions):
    official = predictions.loc[
        predictions["scope"].eq("official")
    ]

    for _, group in official.groupby(
        ["mode", "model_name"]
    ):
        assert group["y_true"].isna().sum() == 241
        assert group["y_true"].eq(0).sum() == 275
        assert group["y_true"].eq(1).sum() == 0


def test_official_fold_counts(predictions):
    official = predictions.loc[
        predictions["scope"].eq("official")
    ]

    expected = {
        "1": 105,
        "2": 118,
        "3": 130,
        "4": 163,
    }

    counts = official.groupby(
        ["mode", "model_name", "fold_id"]
    ).size()

    assert len(counts) == 16

    for (_, _, fold_id), count in counts.items():
        fold_number = str(fold_id).split("_")[-1]

        assert count == expected[fold_number]


def test_historical_prediction_counts(predictions):
    historical = predictions.loc[
        predictions["scope"].eq(
            "supplementary_historical"
        )
    ]

    assert len(historical) == 760

    for _, group in historical.groupby("model_name"):
        assert len(group) == 380
        assert group["y_true"].eq(1).sum() == 86
        assert group["y_true"].eq(0).sum() == 55
        assert group["y_true"].isna().sum() == 239


def test_probabilities_valid(predictions):
    assert predictions["p_spend"].between(0, 1).all()

    np.testing.assert_allclose(
        predictions["p_spend"]
        + predictions["p_no_spend"],
        1.0,
    )


def test_unsupported_probabilities(predictions):
    assert predictions["p_no_action"].isna().all()
    assert predictions["p_contribute"].isna().all()


def test_fallback_manifest(predictions):
    fallback = predictions.loc[
        predictions["used_fallback"].eq(True)
    ]

    assert len(fallback) == 163

    assert fallback["mode"].eq("rolling").all()

    assert fallback["fold_id"].eq(
        "rolling_fold_4"
    ).all()

    assert fallback["fallback_reason"].eq(
        "insufficient_class_support"
    ).all()


def test_empty_label_folds():
    metrics = pd.read_csv(
        REPORT_DIR / "metrics_per_fold.csv"
    )

    empty = metrics.loc[
        metrics["valid_n"].eq(0)
    ]

    assert len(empty) == 4

    assert empty["status"].eq(
        "not_evaluable"
    ).all()

    assert empty["brier_score"].isna().all()
    assert empty["log_loss"].isna().all()


def test_official_single_class_status(pooled):
    official = pooled.loc[
        pooled["scope"].eq("official")
    ]

    assert len(official) == 4

    assert official["status"].eq(
        "undefined_single_class"
    ).all()

    assert official["binary_f1_positive"].isna().all()


def test_historical_model_comparison(pooled):
    historical = pooled.loc[
        pooled["scope"].eq(
            "supplementary_historical"
        )
    ].set_index("model_name")

    logistic = historical.loc[
        "bog_logistic_regression"
    ]

    baseline = historical.loc[
        "historical_frequency"
    ]

    assert logistic["brier_score"] < baseline["brier_score"]
    assert logistic["log_loss"] < baseline["log_loss"]
    assert logistic["accuracy"] > baseline["accuracy"]

    assert (
        logistic["binary_f1_positive"]
        > baseline["binary_f1_positive"]
    )


def test_pooled_metrics_reproducible(
    predictions,
    pooled,
    config,
):
    groups = [
        "scope",
        "mode",
        "model_name",
    ]

    recalculated = calculate_metrics(
        predictions,
        groups,
        config,
    )

    columns = groups + [
        "valid_n",
        "accuracy",
        "brier_score",
        "log_loss",
        "binary_f1_positive",
    ]

    actual = recalculated[columns].sort_values(
        groups
    ).reset_index(drop=True)

    expected = pooled[columns].sort_values(
        groups
    ).reset_index(drop=True)

    pd.testing.assert_frame_equal(
        actual,
        expected,
        check_dtype=False,
    )


def test_scenario_count(scenarios):
    assert len(scenarios) == 1032

    assert not scenarios.duplicated(
        ["mode", "fold_id"] + KEYS
    ).any()


def test_scenario_status_counts(scenarios):
    counts = scenarios[
        "scenario_status"
    ].value_counts()

    assert counts[
        "illustrative_assumption_only"
    ] == 476

    assert counts[
        "insufficient_spending_history"
    ] == 556


def test_supported_scenario_formula(scenarios):
    supported = scenarios.loc[
        scenarios["scenario_status"].eq(
            "illustrative_assumption_only"
        )
    ]

    np.testing.assert_allclose(
        supported["no_bog_price"],
        supported["reference_price"],
    )

    np.testing.assert_allclose(
        supported["with_bog_price"],
        supported["no_bog_price"]
        - supported["assumed_bog_amount"],
    )

    np.testing.assert_allclose(
        supported["scenario_delta"],
        -supported["assumed_bog_amount"],
    )

    assert supported["with_bog_price"].gt(0).all()

    assert supported[
        "positive_training_samples"
    ].ge(5).all()


def test_unsupported_scenario_nulls(scenarios):
    unsupported = scenarios.loc[
        scenarios["scenario_status"].eq(
            "insufficient_spending_history"
        )
    ]

    assert unsupported["with_bog_price"].isna().all()
    assert unsupported["scenario_delta"].isna().all()
    assert unsupported["assumed_bog_amount"].isna().all()


def test_scenario_limitations(scenarios):
    assert not scenarios["production_ready"].any()
    assert not scenarios["causal_interpretation"].any()
    assert not scenarios["pre_bog_formula_verified"].any()


def test_metadata_counts(metadata):
    assert metadata["prediction_rows"] == 2824
    assert metadata["scenario_rows"] == 1032
    assert metadata["development_rows"] == 1148


def test_metadata_safety_flags(metadata):
    assert metadata["final_test_locked"] is True

    for key in [
        "independent_test_evaluated",
        "point_in_time_verified",
        "calibration_verified",
        "contribute_supported",
        "no_action_identifiable",
        "pre_bog_formula_verified",
        "production_ready",
    ]:
        assert metadata[key] is False


def test_metadata_config_hashes(metadata, config):
    assert metadata["config_sha256"] == file_sha256(
        CONFIG_PATH
    )

    assert metadata[
        "validation_config_sha256"
    ] == file_sha256(
        Path(
            config["evaluation"]["validation_config"]
        )
    )


def test_metadata_price_prediction_hash(metadata):
    path = Path(
        "reports/t32/comparison_oof_predictions.csv"
    )

    assert metadata[
        "price_predictions_sha256"
    ] == file_sha256(path)


def test_dataset_run_consistency(
    predictions,
    scenarios,
    metadata,
):
    run_id = metadata["dataset_run_id"]

    assert predictions["dataset_run_id"].eq(run_id).all()
    assert scenarios["dataset_run_id"].eq(run_id).all()
