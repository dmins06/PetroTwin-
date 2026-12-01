
"""Unit tests for PetroTwin XGBoost model."""

import numpy as np
import pandas as pd
import pytest

from petrotwin.models.xgboost import XGBoostModel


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

    frames = []

    for product_id, base_price in [
        ("gasoline_ron95_iii", 22000),
        ("diesel_005s_ii", 19000),
    ]:

        frames.append(
            pd.DataFrame({
                "product_id": product_id,
                "effective_at_local": dates,
                "price_value": (
                    base_price
                    + np.cumsum(
                        rng.normal(0, 150, 60)
                    )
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
        )

    return pd.concat(
        frames,
        ignore_index=True,
    ).sort_values(
        ["effective_at_local", "product_id"]
    ).reset_index(drop=True)


@pytest.fixture
def train_eval(sample_panel):

    dates = sorted(
        sample_panel["effective_at_local"].unique()
    )

    cutoff = dates[50]

    train = sample_panel.loc[
        sample_panel["effective_at_local"] < cutoff
    ].copy()

    evaluation = sample_panel.loc[
        sample_panel["effective_at_local"] >= cutoff
    ].copy()

    return train, evaluation


@pytest.fixture
def fitted_model(train_eval):

    train, _ = train_eval

    model = XGBoostModel()

    model.fit(train)

    return model


def first_event(evaluation):

    return evaluation.loc[
        evaluation["effective_at_local"]
        == evaluation["effective_at_local"].min()
    ].copy()


def test_predict_before_fit(train_eval):

    _, evaluation = train_eval

    model = XGBoostModel()

    with pytest.raises(RuntimeError):
        model.predict(first_event(evaluation))


def test_fit_success(fitted_model):

    assert fitted_model.is_fitted_

    assert len(fitted_model.known_products_) == 2

    assert len(fitted_model.feature_columns_) > 0

    assert (
        fitted_model.model_.n_features_in_
        == len(fitted_model.input_feature_names_)
    )

    assert (
        fitted_model.model_
        .get_booster()
        .num_boosted_rounds()
        == fitted_model.config["model"]["n_estimators"]
    )


def test_current_target_excluded(fitted_model):

    forbidden_columns = {
        "price_value",
        "price_change_value",
        "stabilization_fund_subsidy",
        "bog_amount",
        "bog_class",
    }

    assert forbidden_columns.isdisjoint(
        fitted_model.feature_columns_
    )

    assert not any(
        column.startswith(("calendar_", "bog_"))
        for column in fitted_model.feature_columns_
    )


def test_prediction_without_target(
    fitted_model, train_eval
):

    _, evaluation = train_eval

    inputs = first_event(evaluation).drop(
        columns=["price_value"]
    )

    results = fitted_model.predict(inputs)

    assert len(results) == len(inputs)

    assert np.isfinite(results["y_pred"]).all()

    assert (results["y_pred"] > 0).all()

    assert not results["used_fallback"].any()


@pytest.mark.parametrize(
    "date_column",
    [
        "brent_observation_date",
        "fx_observation_date",
    ],
)
def test_market_leakage_rejected(
    fitted_model, train_eval, date_column
):

    _, evaluation = train_eval

    inputs = first_event(evaluation)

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
    fitted_model, train_eval
):

    _, evaluation = train_eval

    inputs = first_event(evaluation).iloc[[0]].copy()

    inputs["product_id"] = "new_product"

    result = fitted_model.predict(inputs)

    assert result["used_fallback"].iloc[0]

    assert (
        result["fallback_reason"].iloc[0]
        == "cold_start"
    )

    assert (
        result["fallback_method"].iloc[0]
        == "global_median"
    )

    assert result["y_pred"].iloc[0] == pytest.approx(
        fitted_model.global_median_
    )


def test_walk_forward_coverage(
    fitted_model, train_eval
):

    _, evaluation = train_eval

    results = fitted_model.predict_walk_forward(
        evaluation
    )

    assert len(results) == len(evaluation)

    assert np.isfinite(results["y_pred"]).all()

    assert (results["y_pred"] > 0).all()

    assert not results["used_fallback"].any()

    assert not results.duplicated(
        ["product_id", "effective_at_local"]
    ).any()

    assert (
        results["forecast_origin_local"]
        < results["effective_at_local"]
    ).all()


def test_current_target_does_not_change_prediction(
    fitted_model, train_eval
):

    _, evaluation = train_eval

    original = first_event(evaluation)

    modified = original.copy()

    modified["price_value"] += 100000

    prediction_a = fitted_model.predict(original)

    prediction_b = fitted_model.predict(modified)

    np.testing.assert_allclose(
        prediction_a["y_pred"],
        prediction_b["y_pred"],
    )


def test_future_target_does_not_change_earlier_forecasts(
    fitted_model, train_eval
):

    train, evaluation = train_eval

    modified = evaluation.copy()

    last_time = modified[
        "effective_at_local"
    ].max()

    modified.loc[
        modified["effective_at_local"] == last_time,
        "price_value",
    ] += 100000

    second_model = XGBoostModel()

    second_model.fit(train)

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


def test_model_and_encoder_remain_frozen(
    fitted_model, train_eval
):

    _, evaluation = train_eval

    original_booster = (
        fitted_model.model_.get_booster().save_raw()
    )

    original_categories = [
        category.copy()
        for category in fitted_model.encoder_.categories_
    ]

    original_features = (
        fitted_model.input_feature_names_.copy()
    )

    fitted_model.predict_walk_forward(evaluation)

    assert (
        fitted_model.model_.get_booster().save_raw()
        == original_booster
    )

    for before, after in zip(
        original_categories,
        fitted_model.encoder_.categories_,
    ):

        np.testing.assert_array_equal(
            before, after
        )

    assert (
        fitted_model.input_feature_names_
        == original_features
    )


def test_duplicate_update_rejected(
    fitted_model, train_eval
):

    _, evaluation = train_eval

    actual = first_event(evaluation)

    fitted_model.update(actual)

    with pytest.raises(ValueError):
        fitted_model.update(actual)


def test_cold_start_cannot_predict_before_training_end(
    fitted_model, train_eval
):

    train, _ = train_eval

    inputs = train.iloc[[0]].copy()

    inputs["product_id"] = "new_product"

    with pytest.raises(
        ValueError,
        match="Forecast origin precedes known history",
    ):
        fitted_model.predict(inputs)


def test_previous_price_is_product_specific(
    fitted_model, train_eval
):

    train, evaluation = train_eval

    combined = pd.concat(
        [train, evaluation],
        ignore_index=True,
    ).sort_values(
        ["product_id", "effective_at_local"]
    )

    combined["expected_previous"] = (
        combined.groupby("product_id")["price_value"]
        .shift(1)
    )

    results = fitted_model.predict_walk_forward(
        evaluation
    )

    checked = results.merge(
        combined[
            [
                "product_id",
                "effective_at_local",
                "expected_previous",
            ]
        ],
        on=[
            "product_id",
            "effective_at_local",
        ],
        validate="one_to_one",
    )

    np.testing.assert_allclose(
        checked["y_prev"],
        checked["expected_previous"],
    )


def test_missing_market_values_supported(
    fitted_model, train_eval
):

    _, evaluation = train_eval

    inputs = first_event(evaluation)

    inputs["brent_usd_per_barrel"] = np.nan

    inputs["usd_vnd_rate"] = np.nan

    results = fitted_model.predict(inputs)

    assert len(results) == len(inputs)

    assert np.isfinite(results["y_pred"]).all()

    assert (results["y_pred"] > 0).all()

    assert not results["used_fallback"].any()
