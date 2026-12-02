
"""Tests for PetroTwin T32 model evaluation and selection."""

import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from petrotwin.evaluation.model_selection import (
    load_yaml,
    normalize_predictions,
    validate_comparison,
    create_metric_scopes,
    build_ranking,
    select_models,
    KEY_COLUMNS,
)

from petrotwin.evaluation.model_benchmark import (
    file_sha256,
)


REPORT_DIR = Path("reports/t32")

EXPECTED_MODELS = {
    "naive_persistence",
    "seasonal_naive",
    "sarimax_default",
    "xgboost_default",
    "sarimax_tuned",
    "xgboost_tuned",
}


@pytest.fixture(scope="module")
def config():
    return load_yaml("configs/model_selection.yaml")


@pytest.fixture(scope="module")
def predictions():
    df = pd.read_csv(
        REPORT_DIR / "comparison_oof_predictions.csv"
    )

    for column in [
        "effective_at_local",
        "forecast_origin_local",
    ]:
        df[column] = pd.to_datetime(
            df[column],
            utc=True,
        ).dt.tz_convert("Asia/Ho_Chi_Minh")

    return df


@pytest.fixture(scope="module")
def pooled():
    return pd.read_csv(
        REPORT_DIR / "metrics_pooled.csv"
    )


@pytest.fixture(scope="module")
def ranking():
    return pd.read_csv(
        REPORT_DIR / "model_ranking.csv"
    )


@pytest.fixture(scope="module")
def decision():
    return json.loads(
        (REPORT_DIR / "selection_decision.json")
        .read_text(encoding="utf-8")
    )


@pytest.fixture(scope="module")
def metadata():
    return json.loads(
        (REPORT_DIR / "metadata.json")
        .read_text(encoding="utf-8")
    )


def test_selection_policy(config):
    assert config["validation"]["primary_metric"] == "mae"
    assert config["validation"]["primary_mode"] == "expanding"
    assert config["validation"]["supplementary_mode"] == "rolling"
    assert config["validation"]["final_test_locked"]


def test_model_set(predictions):
    assert set(predictions["model_name"]) == EXPECTED_MODELS


def test_total_prediction_count(predictions):
    assert len(predictions) == 6192


def test_model_coverage(predictions):
    counts = predictions.groupby(
        ["model_name", "mode"]
    ).size()

    assert len(counts) == 12
    assert counts.eq(516).all()


def test_no_duplicate_predictions(predictions):
    assert not predictions.duplicated(
        ["model_name", *KEY_COLUMNS]
    ).any()


def test_valid_predictions(predictions):
    assert np.isfinite(predictions["y_pred"]).all()
    assert predictions["y_pred"].gt(0).all()


def test_final_test_excluded(predictions):
    assert predictions[
        "effective_at_local"
    ].dt.year.lt(2026).all()


def test_forecast_origin_policy(predictions):
    difference = (
        predictions["effective_at_local"]
        - predictions["forecast_origin_local"]
    )

    assert difference.eq(
        pd.Timedelta(seconds=1)
    ).all()


def test_identical_comparison_samples(
    predictions,
    config,
):
    assert validate_comparison(
        predictions.copy(),
        config,
    )


def test_duplicate_predictions_rejected(
    predictions,
    config,
):
    invalid = pd.concat(
        [predictions, predictions.iloc[[0]]],
        ignore_index=True,
    )

    with pytest.raises(ValueError):
        validate_comparison(invalid, config)


def test_missing_prediction_rejected(
    predictions,
    config,
):
    invalid = predictions.iloc[1:].copy()

    with pytest.raises(ValueError):
        validate_comparison(invalid, config)


def test_invalid_prediction_rejected(
    predictions,
    config,
):
    invalid = predictions.copy()
    invalid.loc[invalid.index[0], "y_pred"] = -1

    with pytest.raises(ValueError):
        validate_comparison(invalid, config)


def test_mismatched_actual_rejected(
    predictions,
    config,
):
    invalid = predictions.copy()

    index = invalid.loc[
        invalid["model_name"] == "xgboost_tuned"
    ].index[0]

    invalid.loc[index, "y_true"] += 100

    with pytest.raises(AssertionError):
        validate_comparison(invalid, config)


def test_mismatched_unit_rejected(
    predictions,
    config,
):
    invalid = predictions.copy()

    index = invalid.loc[
        invalid["model_name"] == "xgboost_tuned"
    ].index[0]

    invalid.loc[index, "unit_code"] = "VND/kg"

    with pytest.raises(ValueError):
        validate_comparison(invalid, config)


def test_final_test_row_rejected(
    predictions,
    config,
):
    invalid = predictions.copy()

    invalid.loc[
        invalid.index[0],
        "effective_at_local",
    ] = pd.Timestamp(
        "2026-01-08 15:00:00",
        tz="Asia/Ho_Chi_Minh",
    )

    with pytest.raises(ValueError):
        validate_comparison(invalid, config)


def test_t31_normalization(config):
    raw = pd.read_csv(
        config["inputs"]["t31_predictions"]
    )

    result = normalize_predictions(
        raw,
        "T31",
        config["dataset_run_id"],
    )

    assert set(result["model_name"]) == {
        "sarimax_tuned",
        "xgboost_tuned",
    }

    assert len(result) == 2064

    assert result["dataset_run_id"].eq(
        config["dataset_run_id"]
    ).all()


def test_metric_scopes(predictions, config):
    scoped = create_metric_scopes(
        predictions,
        config,
    )

    primary = scoped.loc[
        scoped["metric_scope"] == "excluding_fuel_oil"
    ]

    supplementary = scoped.loc[
        scoped["metric_scope"] == "t25_compatible"
    ]

    assert len(primary) == 6180
    assert len(supplementary) == 6192

    assert not primary["product_id"].eq(
        "fuel_oil_35s"
    ).any()


def test_pooled_metric_coverage(pooled):
    assert len(pooled) == 24

    primary = pooled.loc[
        pooled["metric_scope"] == "excluding_fuel_oil"
    ]

    supplementary = pooled.loc[
        pooled["metric_scope"] == "t25_compatible"
    ]

    assert primary["valid_n"].eq(515).all()
    assert supplementary["valid_n"].eq(516).all()


def test_pooled_mae_matches_predictions(
    predictions,
    pooled,
):
    for row in pooled.itertuples():
        group = predictions.loc[
            (predictions["model_name"] == row.model_name)
            & (predictions["mode"] == row.mode)
            & (predictions["unit_code"] == row.unit_code)
        ]

        if row.metric_scope == "excluding_fuel_oil":
            group = group.loc[
                group["product_id"] != "fuel_oil_35s"
            ]

        mae = (
            group["y_true"] - group["y_pred"]
        ).abs().mean()

        assert mae == pytest.approx(
            row.mae,
            abs=0.0001,
        )


def test_baseline_improvement(pooled):
    baseline = pooled.loc[
        pooled["model_name"] == "naive_persistence"
    ]

    assert baseline[
        "mae_improvement_pct"
    ].eq(0).all()


def test_ranking_order(ranking):
    assert len(ranking) == 6

    assert ranking[
        "selection_rank"
    ].tolist() == list(range(1, 7))

    assert ranking["mae"].is_monotonic_increasing


def test_ranking_reproducible(
    pooled,
    ranking,
    config,
):
    result = build_ranking(
        pooled,
        config,
    )

    assert result["model_name"].tolist() == (
        ranking["model_name"].tolist()
    )


def test_primary_model(decision, ranking):
    assert decision["primary_model"]["model_name"] == (
        ranking.iloc[0]["model_name"]
    )

    assert decision["primary_model"]["model_name"] == (
        "sarimax_tuned"
    )


def test_backup_model(decision):
    assert decision["backup_model"]["model_name"] == (
        "xgboost_tuned"
    )

    assert (
        decision["primary_model"]["model_family"]
        != decision["backup_model"]["model_family"]
    )


def test_rolling_risk_flag(decision):
    assert decision[
        "primary_model"
    ]["rolling_worse_than_baseline"] is False

    assert decision[
        "backup_model"
    ]["rolling_worse_than_baseline"] is True


def test_operational_fallback(decision):
    assert decision["operational_fallback"] == (
        "naive_persistence"
    )


def test_selection_reproducible(
    ranking,
    predictions,
    config,
    decision,
):
    result = select_models(
        ranking,
        predictions,
        config,
    )

    assert result["primary_model"] == (
        decision["primary_model"]
    )

    assert result["backup_model"] == (
        decision["backup_model"]
    )


def test_decision_safety_status(decision):
    assert decision["status"] == "proposed_pending_review"
    assert decision["final_test_locked"] is True
    assert decision["independent_test_evaluated"] is False
    assert decision["production_ready"] is False


def test_required_reports_exist():
    expected = {
        "comparison_oof_predictions.csv",
        "metrics_pooled.csv",
        "metrics_per_fold.csv",
        "metrics_per_product.csv",
        "metrics_summary.csv",
        "model_ranking.csv",
        "error_analysis.csv",
        "fallback_analysis.csv",
        "selection_decision.json",
        "metadata.json",
    }

    actual = {
        path.name
        for path in REPORT_DIR.iterdir()
        if path.is_file()
    }

    assert expected.issubset(actual)


def test_metadata_integrity(metadata, config):
    assert metadata["prediction_rows"] == 6192
    assert metadata["model_count"] == 6
    assert metadata["final_test_locked"] is True
    assert metadata["point_in_time_verified"] is False

    assert metadata["dataset_run_id"] == (
        config["dataset_run_id"]
    )

    assert metadata["config_sha256"] == file_sha256(
        Path("configs/model_selection.yaml")
    )

    for name, path in config["inputs"].items():
        assert metadata["input_sha256"][name] == (
            file_sha256(Path(path))
        )
