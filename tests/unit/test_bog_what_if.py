
"""Unit tests for combined market and BOG scenarios."""

import numpy as np
import pandas as pd
import pytest

from petrotwin.scenarios import BOGWhatIfEngine


class FakeBOGEstimator:

    is_fitted_ = True

    train_end_ = pd.Timestamp(
        "2023-12-31T15:00:00+07:00"
    )

    def __init__(self):

        self.amount = 500.0
        self.samples = 10

    def get_amount(self, product_id, unit_code):

        supported = (
            product_id == "ron95"
            and unit_code == "VND/liter"
        )

        return {
            "assumed_bog_amount": (
                self.amount if supported else None
            ),
            "positive_training_samples": (
                self.samples if supported else 0
            ),
        }


@pytest.fixture
def estimator():

    return FakeBOGEstimator()


@pytest.fixture
def predictions():

    return pd.DataFrame({
        "product_id": ["ron95"],
        "effective_at_local": [
            "2024-01-04T15:00:00+07:00"
        ],
        "forecast_origin_local": [
            "2024-01-04T14:59:59+07:00"
        ],
        "unit_code": ["VND/liter"],
        "model_name": ["xgboost_tuned"],
        "model_version": ["test-v1"],
        "scenario_id": ["brent_+15_fx_+2"],
        "y_pred": [22500.0],
        "baseline_y_pred": [22000.0],
        "used_fallback": [False],
        "sensitivity_valid": [True],
    })


def test_requires_fitted_estimator(estimator):

    estimator.is_fitted_ = False

    with pytest.raises(RuntimeError):

        BOGWhatIfEngine(estimator)


def test_two_bog_actions(estimator, predictions):

    result = BOGWhatIfEngine(estimator).run(
        predictions
    )

    assert len(result) == 2

    assert set(result["bog_action"]) == {
        "NO_SPEND",
        "SPEND",
    }


def test_no_spend_identity(estimator, predictions):

    result = BOGWhatIfEngine(estimator).run(
        predictions
    )

    row = result.loc[
        result["bog_action"].eq("NO_SPEND")
    ].iloc[0]

    assert row["bog_adjusted_price"] == 22500
    assert row["bog_delta"] == 0
    assert row["assumed_bog_amount"] == 0


def test_spend_formula(estimator, predictions):

    result = BOGWhatIfEngine(estimator).run(
        predictions
    )

    row = result.loc[
        result["bog_action"].eq("SPEND")
    ].iloc[0]

    assert row["bog_adjusted_price"] == 22000
    assert row["bog_delta"] == -500
    assert row["combined_price_delta"] == 0


def test_unsupported_product(estimator, predictions):

    predictions["product_id"] = "unknown_product"

    result = BOGWhatIfEngine(estimator).run(
        predictions
    )

    row = result.loc[
        result["bog_action"].eq("SPEND")
    ].iloc[0]

    assert not row["bog_scenario_available"]
    assert not row["combined_sensitivity_valid"]

    assert pd.isna(row["bog_adjusted_price"])

    assert row["bog_scenario_status"] == (
        "insufficient_spending_history"
    )


def test_unit_mismatch(estimator, predictions):

    predictions["unit_code"] = "VND/kg"

    result = BOGWhatIfEngine(estimator).run(
        predictions
    )

    row = result.loc[
        result["bog_action"].eq("SPEND")
    ].iloc[0]

    assert not row["bog_scenario_available"]
    assert pd.isna(row["bog_adjusted_price"])


@pytest.mark.parametrize("amount", [22500, 30000])
def test_nonpositive_adjusted_price(
    estimator,
    predictions,
    amount,
):

    estimator.amount = amount

    result = BOGWhatIfEngine(estimator).run(
        predictions
    )

    row = result.loc[
        result["bog_action"].eq("SPEND")
    ].iloc[0]

    assert not row["bog_scenario_available"]
    assert pd.isna(row["bog_adjusted_price"])

    assert row["bog_scenario_status"] == (
        "invalid_non_positive_scenario"
    )


@pytest.mark.parametrize(
    "amount",
    [0, -500, np.inf, np.nan],
)
def test_invalid_bog_amount(
    estimator,
    predictions,
    amount,
):

    estimator.amount = amount

    with pytest.raises(ValueError):

        BOGWhatIfEngine(estimator).run(predictions)


def test_missing_history(estimator, predictions):

    estimator.amount = None
    estimator.samples = 2

    result = BOGWhatIfEngine(estimator).run(
        predictions
    )

    spend = result.loc[
        result["bog_action"].eq("SPEND")
    ]

    assert not spend["bog_scenario_available"].any()
    assert spend["bog_adjusted_price"].isna().all()


def test_fallback_sensitivity_excluded(
    estimator,
    predictions,
):

    predictions["used_fallback"] = True
    predictions["sensitivity_valid"] = False

    result = BOGWhatIfEngine(estimator).run(
        predictions
    )

    assert not result[
        "combined_sensitivity_valid"
    ].any()


def test_original_predictions_unchanged(
    estimator,
    predictions,
):

    before = predictions.copy(deep=True)

    BOGWhatIfEngine(estimator).run(predictions)

    pd.testing.assert_frame_equal(
        before,
        predictions,
    )


def test_duplicate_keys_rejected(
    estimator,
    predictions,
):

    duplicated = pd.concat(
        [predictions, predictions],
        ignore_index=True,
    )

    with pytest.raises(ValueError):

        BOGWhatIfEngine(estimator).run(duplicated)


def test_training_cutoff(estimator, predictions):

    estimator.train_end_ = pd.Timestamp(
        "2024-01-05T15:00:00+07:00"
    )

    with pytest.raises(ValueError):

        BOGWhatIfEngine(estimator).run(predictions)


def test_final_test_locked(estimator, predictions):

    predictions["effective_at_local"] = (
        "2026-01-04T15:00:00+07:00"
    )

    predictions["forecast_origin_local"] = (
        "2026-01-04T14:59:59+07:00"
    )

    with pytest.raises(ValueError):

        BOGWhatIfEngine(estimator).run(predictions)


def test_unverified_assumptions(estimator, predictions):

    result = BOGWhatIfEngine(estimator).run(
        predictions
    )

    assert not result["pre_bog_formula_verified"].any()
    assert not result["causal_interpretation"].any()
    assert not result["probability_estimated"].any()
    assert not result["production_ready"].any()
