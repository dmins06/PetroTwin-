
"""Unit tests for the T34 scenario engine."""

import numpy as np
import pandas as pd
import pytest

from petrotwin.scenarios import ScenarioEngine


class FakeForecastModel:

    model_name = "fake_model"
    model_version = "fake-v1"
    is_fitted_ = True
    fx_max_age_days = 7

    def __init__(self):

        self.predict_calls = 0

        self.histories_ = {
            "ron95": pd.DataFrame({
                "effective_at_local": [
                    pd.Timestamp(
                        "2024-01-01T15:00:00+07:00"
                    )
                ],
                "price_value": [22000.0],
            })
        }

        self.fallback = False

    def fit(self, data):

        raise AssertionError(
            "Scenario engine must not refit."
        )

    def update(self, data):

        raise AssertionError(
            "Scenario engine must not update history."
        )

    def predict(self, inputs):

        self.predict_calls += 1

        assert "price_value" not in inputs.columns
        assert "price_change_value" not in inputs.columns
        assert "stabilization_fund_subsidy" not in inputs.columns

        result = inputs[
            ["product_id", "effective_at_local"]
        ].copy()

        result["forecast_origin_local"] = (
            result["effective_at_local"]
            - pd.Timedelta(seconds=1)
        )

        result["model_name"] = self.model_name
        result["model_version"] = self.model_version
        result["horizon"] = 1

        result["y_pred"] = (
            20000
            + inputs["brent_usd_per_barrel"].fillna(80) * 10
            + inputs["usd_vnd_rate"].fillna(25000) * 0.01
        )

        result["used_fallback"] = self.fallback
        result["fallback_method"] = None
        result["fallback_reason"] = None

        return result


@pytest.fixture
def model():

    return FakeForecastModel()


@pytest.fixture
def event():

    return pd.DataFrame({
        "product_id": ["ron95"],
        "effective_at_local": [
            "2024-01-04T15:00:00+07:00"
        ],
        "unit_code": ["VND/liter"],
        "brent_usd_per_barrel": [80.0],
        "usd_vnd_rate": [25000.0],
        "brent_observation_date": ["2024-01-03"],
        "fx_observation_date": ["2024-01-03"],
        "price_value": [99999.0],
        "price_change_value": [9999.0],
        "stabilization_fund_subsidy": [1],
    })


def test_requires_fitted_model(model):

    model.is_fitted_ = False

    with pytest.raises(RuntimeError):

        ScenarioEngine(model)


def test_nine_scenarios(model, event):

    result = ScenarioEngine(model).run(event)

    assert len(result) == 9
    assert model.predict_calls == 9
    assert result["scenario_id"].nunique() == 9


def test_baseline_delta_zero(model, event):

    result = ScenarioEngine(model).run(event)

    baseline = result.loc[result["is_baseline"]]

    assert len(baseline) == 1
    assert baseline["price_delta"].eq(0).all()
    assert baseline["price_delta_pct"].eq(0).all()


def test_delta_formula(model, event):

    result = ScenarioEngine(model).run(event)

    np.testing.assert_allclose(
        result["price_delta"],
        result["y_pred"] - result["baseline_y_pred"],
    )

    np.testing.assert_allclose(
        result["price_delta_pct"],
        result["price_delta"]
        / result["baseline_y_pred"] * 100,
    )


def test_actual_target_not_used(model, event):

    engine = ScenarioEngine(model)

    first = engine.run(event)

    event["price_value"] = 1.0
    event["price_change_value"] = -99999.0
    event["stabilization_fund_subsidy"] = 0

    second = engine.run(event)

    pd.testing.assert_frame_equal(first, second)


def test_history_unchanged(model, event):

    before = model.histories_["ron95"].copy(deep=True)

    ScenarioEngine(model).run(event)

    pd.testing.assert_frame_equal(
        before,
        model.histories_["ron95"],
    )


def test_input_unchanged(model, event):

    before = event.copy(deep=True)

    ScenarioEngine(model).run(event)

    pd.testing.assert_frame_equal(before, event)


def test_repeated_simulation(model, event):

    engine = ScenarioEngine(model)

    pd.testing.assert_frame_equal(
        engine.run(event),
        engine.run(event),
    )


def test_fallback_excluded(model, event):

    model.fallback = True

    result = ScenarioEngine(model).run(event)

    assert result["used_fallback"].all()
    assert not result["sensitivity_valid"].any()


def test_missing_brent_shock(model, event):

    event["brent_usd_per_barrel"] = np.nan

    result = ScenarioEngine(model).run(event)

    shocked = result.loc[
        result["brent_change_pct"].ne(0)
    ]

    assert len(shocked) == 6
    assert shocked["brent_shock_unavailable"].all()
    assert not shocked["sensitivity_valid"].any()


def test_stale_fx_shock(model, event):

    event["fx_observation_date"] = "2023-12-20"

    result = ScenarioEngine(model).run(event)

    shocked = result.loc[
        result["usd_vnd_change_pct"].ne(0)
    ]

    assert len(shocked) == 6
    assert shocked["fx_shock_unavailable"].all()
    assert not shocked["sensitivity_valid"].any()


@pytest.mark.parametrize(
    "column",
    [
        "brent_observation_date",
        "fx_observation_date",
    ],
)
def test_same_day_market_rejected(model, event, column):

    event[column] = "2024-01-04"

    with pytest.raises(ValueError):

        ScenarioEngine(model).run(event)


def test_future_market_rejected(model, event):

    event["brent_observation_date"] = "2024-01-05"

    with pytest.raises(ValueError):

        ScenarioEngine(model).run(event)


def test_final_test_locked(model, event):

    event["effective_at_local"] = (
        "2026-01-04T15:00:00+07:00"
    )

    with pytest.raises(ValueError):

        ScenarioEngine(model).run(event)


def test_duplicate_product_rejected(model, event):

    event = pd.concat(
        [event, event],
        ignore_index=True,
    )

    with pytest.raises(ValueError):

        ScenarioEngine(model).run(event)


def test_overlapping_history_rejected(model, event):

    model.histories_["ron95"][
        "effective_at_local"
    ] = pd.Timestamp(
        "2024-01-04T15:00:00+07:00"
    )

    with pytest.raises(ValueError):

        ScenarioEngine(model).run(event)


def test_metadata_flags(model, event):

    result = ScenarioEngine(model).run(event)

    assert result["scenario_only"].all()
    assert not result["causal_interpretation"].any()
    assert not result["point_in_time_verified"].any()
    assert not result["production_ready"].any()
