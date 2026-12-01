
"""Unit tests for T32b BOG scenario estimator."""

import numpy as np
import pandas as pd
import pytest

from petrotwin.models.bog import BOGScenarioEstimator


@pytest.fixture
def train_data():
    rows = []

    dates = pd.date_range(
        "2023-01-01",
        periods=10,
        freq="7D",
        tz="Asia/Ho_Chi_Minh",
    )

    products = {
        "diesel_005s_ii": [
            100, 200, 300, 400, 500,
            0, 0, 0, np.nan, np.nan,
        ],
        "gasoline_ron95_iii": [
            200, 400, 600, 800, 1000,
            0, 0, 0, np.nan, np.nan,
        ],
        "gasoline_e10_ron95_iii": [
            100, 200, 300, 0, 0,
            0, 0, 0, np.nan, np.nan,
        ],
    }

    for product_id, amounts in products.items():
        for date, amount in zip(dates, amounts):
            label = (
                np.nan
                if pd.isna(amount)
                else float(amount > 0)
            )

            rows.append({
                "product_id": product_id,
                "effective_at_local": date,
                "unit_code": "VND/liter",
                "stabilization_fund_subsidy": label,
                "stabilization_fund_subsidy_amount": amount,
                "stabilization_fund_subsidy_unit": "VND/liter",
            })

    return pd.DataFrame(rows)


@pytest.fixture
def forecast_data():
    event = pd.Timestamp(
        "2024-01-04 15:00:00",
        tz="Asia/Ho_Chi_Minh",
    )

    return pd.DataFrame({
        "product_id": [
            "diesel_005s_ii",
            "gasoline_ron95_iii",
            "gasoline_e10_ron95_iii",
            "kerosene_ko",
        ],
        "effective_at_local": [event] * 4,
        "forecast_origin_local": [
            event - pd.Timedelta(seconds=1)
        ] * 4,
        "unit_code": ["VND/liter"] * 4,
        "y_pred": [
            20000.0,
            22000.0,
            21000.0,
            19000.0,
        ],
        "p_spend": [
            0.25,
            0.40,
            0.30,
            0.20,
        ],
    })


def test_fit(train_data):
    estimator = BOGScenarioEstimator()
    estimator.fit(train_data)

    assert estimator.is_fitted_


def test_historical_median(train_data):
    estimator = BOGScenarioEstimator()
    estimator.fit(train_data)

    result = estimator.get_amount(
        "diesel_005s_ii",
        "VND/liter",
    )

    assert result["assumed_bog_amount"] == 300.0
    assert result["positive_training_samples"] == 5


def test_product_specific_amounts(train_data):
    estimator = BOGScenarioEstimator()
    estimator.fit(train_data)

    diesel = estimator.get_amount(
        "diesel_005s_ii",
        "VND/liter",
    )

    gasoline = estimator.get_amount(
        "gasoline_ron95_iii",
        "VND/liter",
    )

    assert diesel["assumed_bog_amount"] == 300.0
    assert gasoline["assumed_bog_amount"] == 600.0


def test_insufficient_positive_history(train_data):
    estimator = BOGScenarioEstimator()
    estimator.fit(train_data)

    result = estimator.get_amount(
        "gasoline_e10_ron95_iii",
        "VND/liter",
    )

    assert result["assumed_bog_amount"] is None
    assert result["positive_training_samples"] == 3


def test_unknown_product(train_data):
    estimator = BOGScenarioEstimator()
    estimator.fit(train_data)

    result = estimator.get_amount(
        "unknown_product",
        "VND/liter",
    )

    assert result["assumed_bog_amount"] is None
    assert result["positive_training_samples"] == 0


def test_unknown_labels_not_counted(train_data):
    estimator = BOGScenarioEstimator()
    estimator.fit(train_data)

    result = estimator.get_amount(
        "diesel_005s_ii",
        "VND/liter",
    )

    assert result["positive_training_samples"] == 5


def test_unit_specific_lookup(train_data):
    estimator = BOGScenarioEstimator()
    estimator.fit(train_data)

    result = estimator.get_amount(
        "diesel_005s_ii",
        "VND/kg",
    )

    assert result["assumed_bog_amount"] is None


def test_scenario_calculation(train_data, forecast_data):
    estimator = BOGScenarioEstimator()
    estimator.fit(train_data)

    result = estimator.predict(forecast_data)

    diesel = result.loc[
        result["product_id"].eq("diesel_005s_ii")
    ].iloc[0]

    assert diesel["reference_price"] == 20000.0
    assert diesel["no_bog_price"] == 20000.0
    assert diesel["with_bog_price"] == 19700.0
    assert diesel["scenario_delta"] == -300.0

    assert diesel["scenario_status"] == (
        "illustrative_assumption_only"
    )


def test_scenario_probability_preserved(
    train_data,
    forecast_data,
):
    estimator = BOGScenarioEstimator()
    estimator.fit(train_data)

    result = estimator.predict(forecast_data)

    merged = result.merge(
        forecast_data[["product_id", "p_spend"]],
        on="product_id",
        suffixes=("_result", "_input"),
        validate="one_to_one",
    )

    np.testing.assert_allclose(
        merged["p_spend_result"],
        merged["p_spend_input"],
    )

    np.testing.assert_allclose(
        result["p_spend"] + result["p_no_spend"],
        1.0,
    )


def test_unsupported_scenarios(
    train_data,
    forecast_data,
):
    estimator = BOGScenarioEstimator()
    estimator.fit(train_data)

    result = estimator.predict(forecast_data)

    unsupported = result.loc[
        result["product_id"].isin([
            "gasoline_e10_ron95_iii",
            "kerosene_ko",
        ])
    ]

    assert unsupported["with_bog_price"].isna().all()
    assert unsupported["scenario_delta"].isna().all()
    assert unsupported["assumed_bog_amount"].isna().all()

    assert unsupported["scenario_status"].eq(
        "insufficient_spending_history"
    ).all()


def test_non_positive_scenario(
    train_data,
    forecast_data,
):
    estimator = BOGScenarioEstimator()
    estimator.fit(train_data)

    forecast_data.loc[0, "y_pred"] = 100.0

    result = estimator.predict(forecast_data)

    diesel = result.loc[
        result["product_id"].eq("diesel_005s_ii")
    ].iloc[0]

    assert pd.isna(diesel["with_bog_price"])

    assert diesel["scenario_status"] == (
        "invalid_non_positive_scenario"
    )


def test_scenario_limitations(
    train_data,
    forecast_data,
):
    estimator = BOGScenarioEstimator()
    estimator.fit(train_data)

    result = estimator.predict(forecast_data)

    assert not result["pre_bog_formula_verified"].any()
    assert not result["causal_interpretation"].any()
    assert not result["production_ready"].any()

    assert result["scenario_assumption"].eq(
        "explicit_reference_as_no_bog_proxy"
    ).all()

    assert result["price_reference"].eq(
        "post_adjustment_retail_forecast"
    ).all()


def test_reject_mismatched_training_units(train_data):
    estimator = BOGScenarioEstimator()

    train_data.loc[
        0,
        "stabilization_fund_subsidy_unit",
    ] = "VND/kg"

    with pytest.raises(ValueError):
        estimator.fit(train_data)


def test_reject_invalid_spend_amount(train_data):
    estimator = BOGScenarioEstimator()

    train_data.loc[
        0,
        "stabilization_fund_subsidy_amount",
    ] = -100.0

    with pytest.raises(ValueError):
        estimator.fit(train_data)


def test_reject_invalid_no_spend_amount(train_data):
    estimator = BOGScenarioEstimator()

    train_data.loc[
        5,
        "stabilization_fund_subsidy_amount",
    ] = 100.0

    with pytest.raises(ValueError):
        estimator.fit(train_data)


def test_reject_invalid_label(train_data):
    estimator = BOGScenarioEstimator()

    train_data.loc[
        0,
        "stabilization_fund_subsidy",
    ] = 2.0

    with pytest.raises(ValueError):
        estimator.fit(train_data)


def test_reject_duplicate_training_event(train_data):
    estimator = BOGScenarioEstimator()

    duplicated = pd.concat(
        [train_data, train_data.iloc[:1]],
        ignore_index=True,
    )

    with pytest.raises(ValueError):
        estimator.fit(duplicated)


def test_final_test_locked(train_data):
    estimator = BOGScenarioEstimator()

    train_data.loc[0, "effective_at_local"] = (
        pd.Timestamp(
            "2026-01-01",
            tz="Asia/Ho_Chi_Minh",
        )
    )

    with pytest.raises(ValueError):
        estimator.fit(train_data)


@pytest.mark.parametrize(
    "probability",
    [-0.1, 1.1, np.nan, np.inf],
)
def test_reject_invalid_probability(
    train_data,
    forecast_data,
    probability,
):
    estimator = BOGScenarioEstimator()
    estimator.fit(train_data)

    forecast_data.loc[0, "p_spend"] = probability

    with pytest.raises(ValueError):
        estimator.predict(forecast_data)


@pytest.mark.parametrize(
    "price",
    [0.0, -100.0, np.nan, np.inf],
)
def test_reject_invalid_reference_price(
    train_data,
    forecast_data,
    price,
):
    estimator = BOGScenarioEstimator()
    estimator.fit(train_data)

    forecast_data.loc[0, "y_pred"] = price

    with pytest.raises(ValueError):
        estimator.predict(forecast_data)


def test_reject_origin_before_training_cutoff(
    train_data,
    forecast_data,
):
    estimator = BOGScenarioEstimator()
    estimator.fit(train_data)

    forecast_data["forecast_origin_local"] = (
        train_data["effective_at_local"].min()
        - pd.Timedelta(seconds=1)
    )

    with pytest.raises(ValueError):
        estimator.predict(forecast_data)


def test_reject_origin_at_target_event(
    train_data,
    forecast_data,
):
    estimator = BOGScenarioEstimator()
    estimator.fit(train_data)

    forecast_data["forecast_origin_local"] = (
        forecast_data["effective_at_local"]
    )

    with pytest.raises(ValueError):
        estimator.predict(forecast_data)


def test_predict_before_fit(forecast_data):
    estimator = BOGScenarioEstimator()

    with pytest.raises(RuntimeError):
        estimator.predict(forecast_data)


def test_reject_refit(train_data):
    estimator = BOGScenarioEstimator()
    estimator.fit(train_data)

    with pytest.raises(RuntimeError):
        estimator.fit(train_data)


def test_deterministic_scenarios(
    train_data,
    forecast_data,
):
    first = BOGScenarioEstimator()
    second = BOGScenarioEstimator()

    first.fit(train_data)
    second.fit(train_data)

    pd.testing.assert_frame_equal(
        first.predict(forecast_data),
        second.predict(forecast_data),
    )
