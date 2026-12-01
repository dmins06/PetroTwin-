
"""Unit tests for the T30 model benchmark."""

import numpy as np
import pandas as pd
import pytest

from petrotwin.evaluation.model_benchmark import (
    validate_predictions,
    calculate_group_metrics,
)


@pytest.fixture
def evaluation():

    return pd.DataFrame({
        "product_id": [
            "gasoline_ron95_iii",
            "gasoline_ron95_iii",
            "gasoline_ron95_iii",
        ],
        "effective_at_local": pd.date_range(
            "2025-01-02 15:00:00",
            periods=3,
            freq="7D",
            tz="Asia/Ho_Chi_Minh",
        ),
        "price_value": [
            20000.0,
            20500.0,
            20200.0,
        ],
        "unit_code": ["VND/liter"] * 3,
    })


@pytest.fixture
def predictions(evaluation):

    result = evaluation.rename(
        columns={"price_value": "y_true"}
    ).copy()

    result["forecast_origin_local"] = (
        result["effective_at_local"]
        - pd.Timedelta(seconds=1)
    )

    result["model_name"] = "sarimax"
    result["model_version"] = "sarimax-v1"
    result["mode"] = "expanding"
    result["fold_id"] = "expanding_fold_1"
    result["horizon"] = 1

    result["y_pred"] = [
        20100.0,
        20300.0,
        20200.0,
    ]

    result["y_prev"] = [
        19800.0,
        20000.0,
        20500.0,
    ]

    result["used_fallback"] = [
        False,
        True,
        False,
    ]

    return result


def test_valid_predictions(
    predictions,
    evaluation,
):

    validate_predictions(
        predictions,
        evaluation,
    )


def test_missing_prediction_rejected(
    predictions,
    evaluation,
):

    with pytest.raises((ValueError, AssertionError)):

        validate_predictions(
            predictions.iloc[:-1],
            evaluation,
        )


def test_duplicate_prediction_rejected(
    predictions,
    evaluation,
):

    invalid = predictions.copy()

    invalid.iloc[1] = invalid.iloc[0]

    with pytest.raises((ValueError, AssertionError)):

        validate_predictions(
            invalid,
            evaluation,
        )


@pytest.mark.parametrize(
    "invalid_price",
    [np.nan, np.inf, -100.0, 0.0],
)
def test_invalid_price_rejected(
    predictions,
    evaluation,
    invalid_price,
):

    invalid = predictions.copy()

    invalid.loc[0, "y_pred"] = invalid_price

    with pytest.raises((ValueError, AssertionError)):

        validate_predictions(
            invalid,
            evaluation,
        )


def test_target_mismatch_rejected(
    predictions,
    evaluation,
):

    invalid = predictions.copy()

    invalid.loc[0, "y_true"] += 100

    with pytest.raises((ValueError, AssertionError)):

        validate_predictions(
            invalid,
            evaluation,
        )


def test_invalid_forecast_origin_rejected(
    predictions,
    evaluation,
):

    invalid = predictions.copy()

    invalid["forecast_origin_local"] = (
        invalid["effective_at_local"]
    )

    with pytest.raises((ValueError, AssertionError)):

        validate_predictions(
            invalid,
            evaluation,
        )


def test_final_test_period_rejected(
    predictions,
    evaluation,
):

    invalid = predictions.copy()

    final_evaluation = evaluation.copy()

    invalid["effective_at_local"] += (
        pd.DateOffset(years=1)
    )

    invalid["forecast_origin_local"] = (
        invalid["effective_at_local"]
        - pd.Timedelta(seconds=1)
    )

    final_evaluation["effective_at_local"] += (
        pd.DateOffset(years=1)
    )

    with pytest.raises((ValueError, AssertionError)):

        validate_predictions(
            invalid,
            final_evaluation,
        )


def test_group_metrics(predictions):

    result = calculate_group_metrics(
        predictions,
        ["model_name", "mode", "unit_code"],
    )

    assert len(result) == 1

    row = result.iloc[0]

    assert row["valid_n"] == 3

    assert row["mae"] == pytest.approx(100.0)

    assert row["rmse"] == pytest.approx(
        np.sqrt(50000 / 3),
        abs=0.0001,
    )

    assert row["fallback_count"] == 1

    assert row["model_prediction_count"] == 2


def test_mixed_units_rejected(predictions):

    invalid = predictions.copy()

    invalid.loc[0, "unit_code"] = "VND/kg"

    with pytest.raises((ValueError, AssertionError)):

        calculate_group_metrics(
            invalid,
            ["model_name", "mode"],
        )
