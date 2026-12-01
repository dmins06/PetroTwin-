
"""Integration checks for T30 comparison artifacts."""

from pathlib import Path

import numpy as np
import pandas as pd
import pytest


REPORT_DIR = Path("reports/t30")

MODELS = {
    "naive_persistence",
    "seasonal_naive",
    "sarimax",
    "xgboost",
}

KEYS = [
    "mode",
    "fold_id",
    "product_id",
    "effective_at_local",
]


@pytest.fixture(scope="module")
def predictions():

    return pd.read_csv(
        REPORT_DIR / "comparison_oof_predictions.csv"
    )


@pytest.fixture(scope="module")
def pooled():

    return pd.read_csv(
        REPORT_DIR / "comparison_pooled.csv"
    )


def test_total_prediction_count(predictions):

    assert len(predictions) == 4128

    assert set(predictions["model_name"]) == MODELS


def test_prediction_count_per_model(predictions):

    counts = predictions.groupby(
        ["model_name", "mode"]
    ).size()

    assert len(counts) == 8

    assert (counts == 516).all()


def test_no_duplicate_predictions(predictions):

    assert not predictions.duplicated(
        ["model_name", *KEYS]
    ).any()


def test_all_predictions_valid(predictions):

    assert np.isfinite(
        predictions["y_pred"]
    ).all()

    assert (predictions["y_pred"] > 0).all()


def test_identical_evaluation_records(predictions):

    reference = predictions.loc[
        predictions["model_name"] == "sarimax",
        KEYS + ["y_true", "unit_code", "y_prev"],
    ]

    for model_name in MODELS:

        group = predictions.loc[
            predictions["model_name"] == model_name,
            KEYS + ["y_true", "unit_code", "y_prev"],
        ]

        checked = reference.merge(
            group,
            on=KEYS,
            how="outer",
            indicator=True,
            validate="one_to_one",
            suffixes=("_ref", "_model"),
        )

        assert (checked["_merge"] == "both").all()

        np.testing.assert_allclose(
            checked["y_true_ref"],
            checked["y_true_model"],
        )

        np.testing.assert_allclose(
            checked["y_prev_ref"],
            checked["y_prev_model"],
            equal_nan=True,
        )

        assert (
            checked["unit_code_ref"]
            == checked["unit_code_model"]
        ).all()


def test_previous_price_consistency(predictions):

    np.testing.assert_allclose(
        predictions["original_y_prev"],
        predictions["y_prev"],
        equal_nan=True,
    )


def test_final_test_not_used(predictions):

    dates = pd.to_datetime(
        predictions["effective_at_local"],
        utc=True,
    ).dt.tz_convert("Asia/Ho_Chi_Minh")

    assert (dates.dt.year < 2026).all()


def test_metric_scope_coverage(pooled):

    assert len(pooled) == 16

    assert set(pooled["metric_scope"]) == {
        "t25_compatible",
        "excluding_fuel_oil",
    }

    compatible = pooled.loc[
        pooled["metric_scope"] == "t25_compatible"
    ]

    excluding = pooled.loc[
        pooled["metric_scope"] == "excluding_fuel_oil"
    ]

    assert len(compatible) == 8

    assert len(excluding) == 8

    assert (compatible["valid_n"] == 516).all()

    assert (excluding["valid_n"] == 515).all()


def test_baseline_improvement_is_zero(pooled):

    baseline = pooled.loc[
        pooled["model_name"] == "naive_persistence"
    ]

    assert len(baseline) == 4

    np.testing.assert_allclose(
        baseline["mae_improvement_pct"],
        0.0,
    )


def test_mae_improvement_formula(pooled):

    expected = (
        (pooled["baseline_mae"] - pooled["mae"])
        / pooled["baseline_mae"]
        * 100
    )

    np.testing.assert_allclose(
        pooled["mae_improvement_pct"],
        expected,
        atol=0.0001,
        rtol=0,
    )


def test_mae_ranking(pooled):

    expected = pooled.groupby(
        ["metric_scope", "mode", "unit_code"]
    )["mae"].rank(method="min")

    np.testing.assert_array_equal(
        pooled["mae_rank"],
        expected,
    )


def test_pooled_mae_matches_predictions(
    predictions,
    pooled,
):

    for _, row in pooled.iterrows():

        group = predictions.loc[
            (predictions["model_name"] == row["model_name"])
            & (predictions["mode"] == row["mode"])
            & (predictions["unit_code"] == row["unit_code"])
        ]

        if row["metric_scope"] == "excluding_fuel_oil":

            group = group.loc[
                group["product_id"] != "fuel_oil_35s"
            ]

        expected_mae = np.mean(
            np.abs(group["y_true"] - group["y_pred"])
        )

        assert len(group) == row["valid_n"]

        assert row["mae"] == pytest.approx(
            expected_mae,
            abs=0.0001,
            rel=0,
        )
