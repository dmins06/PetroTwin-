
"""Unit tests for T34 scenario comparison."""

from itertools import product

import numpy as np
import pandas as pd
import pytest

from petrotwin.scenarios import (
    summarize_market_scenarios,
    compare_model_sensitivity,
    calculate_market_interactions,
)

from petrotwin.scenarios.comparison import (
    classify_scenario,
)


@pytest.fixture
def market():

    rows = []

    for model_name, factor in [
        ("xgboost_tuned", 10),
        ("sarimax_tuned", 20),
    ]:

        for brent, fx in product(
            [-15, 0, 15],
            [-2, 0, 2],
        ):

            delta = brent * factor + fx * 5

            if model_name == "xgboost_tuned":
                delta += brent * fx

            rows.append({
                "mode": "expanding",
                "fold_id": "expanding_fold_1",
                "model_name": model_name,
                "model_version": "test-v1",
                "product_id": "ron95",
                "unit_code": "VND/liter",
                "effective_at_local": (
                    "2024-01-04T15:00:00+07:00"
                ),
                "forecast_origin_local": (
                    "2024-01-04T14:59:59+07:00"
                ),
                "scenario_id": (
                    f"brent_{brent:+g}_fx_{fx:+g}"
                ),
                "brent_change_pct": brent,
                "usd_vnd_change_pct": fx,
                "baseline_y_pred": 22000.0,
                "y_pred": 22000.0 + delta,
                "price_delta": float(delta),
                "price_delta_pct": delta / 22000 * 100,
                "used_fallback": False,
                "baseline_used_fallback": False,
                "brent_shock_unavailable": False,
                "fx_shock_unavailable": False,
                "sensitivity_valid": True,
            })

    return pd.DataFrame(rows)


@pytest.mark.parametrize(
    "brent,fx,expected",
    [
        (0, 0, "baseline"),
        (15, 0, "brent_only"),
        (0, 2, "fx_only"),
        (15, 2, "combined_market"),
    ],
)
def test_scenario_classification(brent, fx, expected):

    assert classify_scenario(brent, fx) == expected


def test_market_summary(market):

    result = summarize_market_scenarios(market)

    assert len(result) == 18
    assert result["total_n"].sum() == 18
    assert result["valid_n"].sum() == 18
    assert result["excluded_n"].sum() == 0


def test_fold_summary(market):

    result = summarize_market_scenarios(
        market,
        by_fold=True,
    )

    assert "fold_id" in result.columns
    assert len(result) == 18


def test_model_comparison(market):

    result = compare_model_sensitivity(market)

    assert len(result) == 9
    assert result["comparison_valid"].all()

    np.testing.assert_allclose(
        result["sensitivity_gap"],
        result["price_delta_primary"]
        - result["price_delta_backup"],
    )


def test_sarimax_additive_interaction(market):

    result = calculate_market_interactions(market)

    selected = result.loc[
        result["model_name"].eq("sarimax_tuned")
    ]

    assert len(selected) == 4

    np.testing.assert_allclose(
        selected["interaction_delta"],
        0,
    )


def test_xgboost_nonlinear_interaction(market):

    result = calculate_market_interactions(market)

    selected = result.loc[
        result["model_name"].eq("xgboost_tuned")
    ]

    np.testing.assert_allclose(
        selected["interaction_delta"],
        selected["brent_change_pct"]
        * selected["usd_vnd_change_pct"],
    )


def test_fallback_exclusion(market):

    index = market.index[0]

    market.loc[index, "used_fallback"] = True
    market.loc[index, "sensitivity_valid"] = False

    result = summarize_market_scenarios(market)

    assert result["excluded_n"].sum() == 1

    invalid = result.loc[result["valid_n"].eq(0)]

    assert invalid["mean_price_delta"].isna().all()


def test_missing_shock_exclusion(market):

    market.loc[0, "brent_shock_unavailable"] = True
    market.loc[0, "sensitivity_valid"] = False

    result = summarize_market_scenarios(market)

    assert result["excluded_n"].sum() == 1


def test_invalid_delta_rejected(market):

    market.loc[0, "price_delta"] = 99999

    with pytest.raises(ValueError):

        summarize_market_scenarios(market)


def test_missing_baseline_rejected(market):

    market = market.loc[
        market["scenario_id"].ne("brent_+0_fx_+0")
    ]

    with pytest.raises(ValueError):

        summarize_market_scenarios(market)


def test_duplicate_keys_rejected(market):

    duplicated = pd.concat(
        [market, market],
        ignore_index=True,
    )

    with pytest.raises(ValueError):

        summarize_market_scenarios(duplicated)


def test_model_key_mismatch(market):

    with pytest.raises(ValueError):

        compare_model_sensitivity(
            market.drop(index=0)
        )


def test_invalid_sensitivity_status(market):

    market.loc[0, "used_fallback"] = True

    with pytest.raises(ValueError):

        summarize_market_scenarios(market)


def test_input_immutability(market):

    before = market.copy(deep=True)

    summarize_market_scenarios(market)
    compare_model_sensitivity(market)
    calculate_market_interactions(market)

    pd.testing.assert_frame_equal(
        before,
        market,
    )
