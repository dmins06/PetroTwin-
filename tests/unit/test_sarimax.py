
"""Unit tests for PetroTwin SARIMAX model."""

import numpy as np
import pandas as pd
import pytest

from petrotwin.models.sarimax import SARIMAXModel


@pytest.fixture
def sample_panel():

    rng = np.random.default_rng(42)

    dates = pd.date_range(
        "2023-01-05 15:00:00",
        periods=60,
        freq="7D",
        tz="Asia/Ho_Chi_Minh",
    )

    observation_dates = (
        dates - pd.Timedelta(days=1)
    ).strftime("%Y-%m-%d")

    return pd.DataFrame({
        "product_id": "gasoline_ron95_iii",
        "effective_at_local": dates,
        "price_value": (
            22000 + np.cumsum(rng.normal(0, 150, 60))
        ),
        "brent_usd_per_barrel": (
            80 + rng.normal(0, 3, 60)
        ),
        "usd_vnd_rate": (
            24000 + rng.normal(0, 100, 60)
        ),
        "brent_observation_date": observation_dates,
        "fx_observation_date": observation_dates,
        "unit_code": "VND/liter",
    })


@pytest.fixture
def fitted_model(sample_panel):

    model = SARIMAXModel()

    model.fit(sample_panel.iloc[:50].copy())

    return model


def test_predict_before_fit(sample_panel):

    model = SARIMAXModel()

    with pytest.raises(RuntimeError):
        model.predict(sample_panel.iloc[[50]])


def test_fit_success(fitted_model):

    assert fitted_model.is_fitted_

    assert "gasoline_ron95_iii" in fitted_model.models_

    assert "gasoline_ron95_iii" in fitted_model.scalers_


def test_prediction_without_target(
    fitted_model, sample_panel
):

    inputs = sample_panel.iloc[[50]].drop(
        columns=["price_value"]
    )

    result = fitted_model.predict(inputs)

    assert len(result) == 1
    assert np.isfinite(result["y_pred"]).all()
    assert (result["y_pred"] > 0).all()
    assert not result["used_fallback"].any()


@pytest.mark.parametrize(
    "date_column",
    [
        "brent_observation_date",
        "fx_observation_date",
    ],
)
def test_market_leakage_rejected(
    fitted_model, sample_panel, date_column
):

    inputs = sample_panel.iloc[[50]].copy()

    inputs[date_column] = (
        inputs["effective_at_local"]
        .dt.strftime("%Y-%m-%d")
    )

    with pytest.raises(
        ValueError,
        match="Market leakage detected",
    ):
        fitted_model.predict(inputs)


def test_cold_start_fallback(
    fitted_model, sample_panel
):

    inputs = sample_panel.iloc[[50]].copy()

    inputs["product_id"] = "new_product"

    result = fitted_model.predict(inputs)

    assert result["used_fallback"].iloc[0]
    assert result["fallback_reason"].iloc[0] == "cold_start"

    assert result["y_pred"].iloc[0] == pytest.approx(
        fitted_model.global_median_
    )


def test_walk_forward_coverage(
    fitted_model, sample_panel
):

    evaluation = sample_panel.iloc[50:].copy()

    results = fitted_model.predict_walk_forward(
        evaluation
    )

    assert len(results) == len(evaluation)

    assert np.isfinite(results["y_pred"]).all()

    assert not results["used_fallback"].any()

    assert not results.duplicated(
        ["product_id", "effective_at_local"]
    ).any()

    assert (
        results["forecast_origin_local"]
        < results["effective_at_local"]
    ).all()

    np.testing.assert_allclose(
        results["y_prev"].to_numpy(),
        sample_panel["price_value"].iloc[49:59].to_numpy(),
    )


def test_current_target_does_not_change_prediction(
    fitted_model, sample_panel
):

    original = sample_panel.iloc[[50]].copy()

    modified = original.copy()

    modified["price_value"] += 100000

    prediction_a = fitted_model.predict(original)

    prediction_b = fitted_model.predict(modified)

    np.testing.assert_allclose(
        prediction_a["y_pred"],
        prediction_b["y_pred"],
    )


def test_future_target_does_not_change_earlier_forecasts(
    fitted_model, sample_panel
):

    evaluation = sample_panel.iloc[50:].copy()

    modified = evaluation.copy()

    modified.loc[
        modified.index[-1], "price_value"
    ] += 100000

    second_model = SARIMAXModel()

    second_model.fit(
        sample_panel.iloc[:50].copy()
    )

    original_results = (
        fitted_model.predict_walk_forward(evaluation)
    )

    modified_results = (
        second_model.predict_walk_forward(modified)
    )

    np.testing.assert_allclose(
        original_results["y_pred"],
        modified_results["y_pred"],
    )


def test_scaler_remains_frozen(
    fitted_model, sample_panel
):

    product_id = "gasoline_ron95_iii"

    scaler = fitted_model.scalers_[product_id]

    original_mean = scaler.mean_.copy()
    original_scale = scaler.scale_.copy()

    fitted_model.predict_walk_forward(
        sample_panel.iloc[50:].copy()
    )

    np.testing.assert_array_equal(
        scaler.mean_,
        original_mean,
    )

    np.testing.assert_array_equal(
        scaler.scale_,
        original_scale,
    )


def test_duplicate_update_rejected(
    fitted_model, sample_panel
):

    actual = sample_panel.iloc[[50]].copy()

    fitted_model.update(actual)

    with pytest.raises(ValueError):
        fitted_model.update(actual)


def test_cold_start_cannot_predict_before_training_end(
    fitted_model, sample_panel
):

    inputs = sample_panel.iloc[[10]].copy()

    inputs["product_id"] = "new_product"

    with pytest.raises(
        ValueError,
        match="Forecast origin precedes known history",
    ):
        fitted_model.predict(inputs)
