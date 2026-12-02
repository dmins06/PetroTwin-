
"""Tests for T35 packaged model inference."""

from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from petrotwin.models.packaging.manifest import (
    load_config,
)

from petrotwin.models.packaging.builder import (
    load_training_data,
    build_synthetic_forecast_event,
)

from petrotwin.models.packaging.loader import (
    load_model_package,
)

from petrotwin.models.packaging.inference import (
    PackageInference,
)

from petrotwin.models.packaging.verification import (
    build_synthetic_bog_features,
)


PACKAGE_DIR = Path(
    "artifacts/models/petrotwin-m4-v1"
)

KEYS = [
    "product_id",
    "effective_at_local",
]


@pytest.fixture(scope="module")
def config():
    return load_config()


@pytest.fixture(scope="module")
def history(config):
    data, _ = load_training_data(config)

    return data


@pytest.fixture
def event(config, history):
    return build_synthetic_forecast_event(
        config,
        history,
    )


@pytest.fixture(scope="module")
def loaded():
    if not PACKAGE_DIR.is_dir():
        pytest.skip(
            "Local T35 model package has not been built."
        )

    return load_model_package(
        PACKAGE_DIR,
        trusted=True,
    )


@pytest.fixture
def inference(loaded):
    return PackageInference(loaded)


@pytest.fixture
def bog_features(config, history, event):
    return build_synthetic_bog_features(
        config,
        history,
        event,
    )


# --------------------------------------------------
# Price inference
# --------------------------------------------------


@pytest.mark.parametrize(
    "role",
    ["primary", "backup"],
)
def test_price_prediction_coverage(
    inference,
    event,
    role,
):
    predictions = inference.predict_price(
        event,
        role=role,
    )

    assert len(predictions) == len(event)

    assert not predictions.duplicated(KEYS).any()

    pd.testing.assert_frame_equal(
        predictions[KEYS]
        .sort_values(KEYS)
        .reset_index(drop=True),
        event[KEYS]
        .sort_values(KEYS)
        .reset_index(drop=True),
    )


@pytest.mark.parametrize(
    "role",
    ["primary", "backup"],
)
def test_price_predictions_positive(
    inference,
    event,
    role,
):
    predictions = inference.predict_price(
        event,
        role=role,
    )

    prices = predictions["y_pred"].to_numpy(
        dtype=float
    )

    assert np.isfinite(prices).all()

    assert (prices > 0).all()


@pytest.mark.parametrize(
    "role,version",
    [
        ("primary", "sarimax-t31-tuned-v1"),
        ("backup", "xgboost-t31-tuned-v1"),
    ],
)
def test_price_model_version(
    inference,
    event,
    role,
    version,
):
    predictions = inference.predict_price(
        event,
        role=role,
    )

    assert predictions["model_version"].eq(
        version
    ).all()


@pytest.mark.parametrize(
    "role",
    ["primary", "backup"],
)
def test_forecast_origin(
    inference,
    event,
    role,
):
    predictions = inference.predict_price(
        event,
        role=role,
    )

    expected = (
        predictions["effective_at_local"]
        - pd.Timedelta(seconds=1)
    )

    assert predictions[
        "forecast_origin_local"
    ].eq(expected).all()


@pytest.mark.parametrize(
    "role",
    ["primary", "backup"],
)
def test_forecast_horizon(
    inference,
    event,
    role,
):
    predictions = inference.predict_price(
        event,
        role=role,
    )

    assert predictions["horizon"].eq(1).all()


@pytest.mark.parametrize(
    "role",
    ["primary", "backup"],
)
def test_package_metadata(
    inference,
    event,
    role,
):
    predictions = inference.predict_price(
        event,
        role=role,
    )

    assert predictions["package_id"].eq(
        "petrotwin-m4-v1"
    ).all()

    assert predictions["package_version"].eq(
        "1.0.0"
    ).all()

    assert predictions["model_role"].eq(
        role
    ).all()

    assert not predictions["production_ready"].any()

    assert not predictions[
        "point_in_time_verified"
    ].any()


@pytest.mark.parametrize(
    "role",
    ["primary", "backup"],
)
def test_price_input_immutability(
    inference,
    event,
    role,
):
    before = event.copy(deep=True)

    inference.predict_price(
        event,
        role=role,
    )

    pd.testing.assert_frame_equal(
        event,
        before,
    )


@pytest.mark.parametrize(
    "role",
    ["primary", "backup"],
)
def test_price_history_preservation(
    inference,
    loaded,
    event,
    role,
):
    model = loaded.get_model(role)

    before = {
        product: frame.copy(deep=True)
        for product, frame in model.histories_.items()
    }

    inference.predict_price(
        event,
        role=role,
    )

    assert set(model.histories_) == set(before)

    for product, frame in before.items():

        pd.testing.assert_frame_equal(
            model.histories_[product],
            frame,
        )


@pytest.mark.parametrize(
    "role",
    ["primary", "backup"],
)
def test_repeatable_price_prediction(
    inference,
    event,
    role,
):
    first = inference.predict_price(
        event,
        role=role,
    )

    second = inference.predict_price(
        event,
        role=role,
    )

    pd.testing.assert_frame_equal(
        first,
        second,
    )


# --------------------------------------------------
# Input validation
# --------------------------------------------------


def test_unknown_role_rejected(inference, event):
    with pytest.raises(ValueError):

        inference.predict_price(
            event,
            role="unknown",
        )


def test_empty_input_rejected(inference, event):
    with pytest.raises(ValueError):

        inference.predict_price(
            event.iloc[0:0]
        )


@pytest.mark.parametrize(
    "column",
    [
        "product_id",
        "effective_at_local",
        "brent_usd_per_barrel",
        "usd_vnd_rate",
        "brent_observation_date",
        "fx_observation_date",
    ],
)
def test_missing_required_column_rejected(
    inference,
    event,
    column,
):
    invalid = event.drop(columns=column)

    with pytest.raises(ValueError):

        inference.predict_price(invalid)


@pytest.mark.parametrize(
    "column",
    [
        "price_value",
        "price_change_value",
        "stabilization_fund_subsidy",
        "stabilization_fund_subsidy_amount",
        "y_true",
        "y_pred",
    ],
)
def test_forbidden_target_rejected(
    inference,
    event,
    column,
):
    invalid = event.assign(
        **{column: 1}
    )

    with pytest.raises(ValueError):

        inference.predict_price(invalid)


def test_duplicate_product_rejected(
    inference,
    event,
):
    invalid = pd.concat(
        [event, event.iloc[[0]]],
        ignore_index=True,
    )

    with pytest.raises(ValueError):

        inference.predict_price(invalid)


def test_multiple_events_rejected(
    inference,
    event,
):
    invalid = event.copy(deep=True)

    invalid.loc[
        invalid.index[0],
        "effective_at_local",
    ] += pd.Timedelta(hours=1)

    with pytest.raises(ValueError):

        inference.predict_price(invalid)


@pytest.mark.parametrize(
    "column",
    [
        "brent_usd_per_barrel",
        "usd_vnd_rate",
    ],
)
@pytest.mark.parametrize(
    "value",
    [
        0.0,
        -1.0,
        float("inf"),
        float("-inf"),
    ],
)
def test_invalid_market_value_rejected(
    inference,
    event,
    column,
    value,
):
    invalid = event.assign(
        **{column: value}
    )

    with pytest.raises(ValueError):

        inference.predict_price(invalid)


@pytest.mark.parametrize(
    "role",
    ["primary", "backup"],
)
def test_missing_market_values_supported(
    inference,
    event,
    role,
):
    missing = event.assign(
        brent_usd_per_barrel=np.nan,
        usd_vnd_rate=np.nan,
    )

    predictions = inference.predict_price(
        missing,
        role=role,
    )

    assert len(predictions) == len(event)

    assert np.isfinite(
        predictions["y_pred"]
    ).all()

    assert predictions["y_pred"].gt(0).all()


# --------------------------------------------------
# SARIMAX fallback
# --------------------------------------------------


def test_sarimax_short_history_fallback(
    inference,
    loaded,
    history,
    event,
):
    product = "gasoline_e10_ron95_iii"

    assert product in loaded.primary.histories_

    assert product not in loaded.primary.models_

    latest = (
        history.loc[
            history["product_id"].eq(product)
        ]
        .sort_values("effective_at_local")
        .iloc[-1]
    )

    fallback_event = event.iloc[[0]].copy()

    fallback_event["product_id"] = product

    fallback_event["unit_code"] = latest["unit_code"]

    predictions = inference.predict_price(
        fallback_event,
        role="primary",
    )

    assert len(predictions) == 1

    assert predictions["used_fallback"].all()

    assert predictions["fallback_reason"].notna().all()

    np.testing.assert_allclose(
        predictions["y_pred"].to_numpy(dtype=float),
        [float(latest["price_value"])],
        atol=0.01,
        rtol=0,
    )


# --------------------------------------------------
# BOG probability
# --------------------------------------------------


def test_bog_probability_coverage(
    inference,
    bog_features,
):
    predictions = inference.predict_bog_probability(
        bog_features
    )

    assert len(predictions) == len(bog_features)

    assert not predictions.duplicated(KEYS).any()


def test_bog_probability_bounds(
    inference,
    bog_features,
):
    predictions = inference.predict_bog_probability(
        bog_features
    )

    for column in ["p_spend", "p_no_spend"]:

        assert np.isfinite(
            predictions[column]
        ).all()

        assert predictions[column].between(
            0, 1
        ).all()


def test_bog_probability_sum(
    inference,
    bog_features,
):
    predictions = inference.predict_bog_probability(
        bog_features
    )

    total = (
        predictions["p_spend"]
        + predictions["p_no_spend"]
    )

    np.testing.assert_allclose(
        total,
        1.0,
        atol=1e-10,
        rtol=0,
    )


def test_bog_unsupported_classes(
    inference,
    bog_features,
):
    predictions = inference.predict_bog_probability(
        bog_features
    )

    assert predictions["p_no_action"].isna().all()

    assert predictions["p_contribute"].isna().all()


def test_bog_calibration_not_verified(
    inference,
    bog_features,
):
    predictions = inference.predict_bog_probability(
        bog_features
    )

    assert not predictions[
        "calibration_verified"
    ].any()


def test_bog_input_immutability(
    inference,
    bog_features,
):
    before = bog_features.copy(deep=True)

    inference.predict_bog_probability(
        bog_features
    )

    pd.testing.assert_frame_equal(
        bog_features,
        before,
    )


def test_bog_current_targets_excluded(bog_features):
    forbidden = {
        "price_value",
        "price_change_value",
        "stabilization_fund_subsidy",
        "stabilization_fund_subsidy_amount",
    }

    assert forbidden.isdisjoint(
        bog_features.columns
    )


# --------------------------------------------------
# BOG scenario
# --------------------------------------------------


@pytest.fixture
def bog_forecasts(
    inference,
    event,
    bog_features,
):
    prices = inference.predict_price(
        event,
        role="primary",
    )

    probability = inference.predict_bog_probability(
        bog_features
    )

    return prices[
        KEYS + [
            "forecast_origin_local",
            "unit_code",
            "y_pred",
        ]
    ].merge(
        probability[KEYS + ["p_spend"]],
        on=KEYS,
        validate="one_to_one",
    )


def test_bog_scenario_coverage(
    inference,
    bog_forecasts,
):
    scenarios = inference.predict_bog_scenario(
        bog_forecasts
    )

    assert len(scenarios) == len(bog_forecasts)

    assert not scenarios.duplicated(KEYS).any()


def test_bog_reference_price(
    inference,
    bog_forecasts,
):
    scenarios = inference.predict_bog_scenario(
        bog_forecasts
    )

    expected = bog_forecasts[
        KEYS + ["y_pred"]
    ].merge(
        scenarios[KEYS + ["reference_price"]],
        on=KEYS,
        validate="one_to_one",
    )

    np.testing.assert_allclose(
        expected["y_pred"],
        expected["reference_price"],
        atol=0.01,
        rtol=0,
    )


def test_bog_scenario_price_relationship(
    inference,
    bog_forecasts,
):
    scenarios = inference.predict_bog_scenario(
        bog_forecasts
    )

    supported = scenarios.loc[
        scenarios["scenario_status"].eq(
            "illustrative_assumption_only"
        )
    ]

    assert not supported.empty

    np.testing.assert_allclose(
        supported["with_bog_price"],
        (
            supported["no_bog_price"]
            - supported["assumed_bog_amount"]
        ),
        atol=0.01,
        rtol=0,
    )


def test_bog_scenario_safety_flags(
    inference,
    bog_forecasts,
):
    scenarios = inference.predict_bog_scenario(
        bog_forecasts
    )

    assert not scenarios[
        "pre_bog_formula_verified"
    ].any()

    assert not scenarios[
        "causal_interpretation"
    ].any()

    assert not scenarios[
        "production_ready"
    ].any()


def test_bog_scenario_input_immutability(
    inference,
    bog_forecasts,
):
    before = bog_forecasts.copy(deep=True)

    inference.predict_bog_scenario(
        bog_forecasts
    )

    pd.testing.assert_frame_equal(
        bog_forecasts,
        before,
    )


# --------------------------------------------------
# SHAP explainability
# --------------------------------------------------


def test_shap_local_coverage(inference, event):
    local, features = inference.explain_price(
        event
    )

    assert len(local) == len(event)

    assert not features.empty


def test_shap_feature_count(inference, event):
    local, features = inference.explain_price(
        event
    )

    assert len(local) == 4

    assert len(features) == 172


def test_shap_additivity(inference, event):
    local, _ = inference.explain_price(
        event
    )

    errors = local[
        "additivity_error"
    ].abs()

    assert errors.notna().all()

    assert np.isfinite(errors).all()

    assert errors.le(0.1).all()


def test_shap_input_immutability(
    inference,
    event,
):
    before = event.copy(deep=True)

    inference.explain_price(event)

    pd.testing.assert_frame_equal(
        event,
        before,
    )


# --------------------------------------------------
# Market what-if scenarios
# --------------------------------------------------


@pytest.mark.parametrize(
    "role",
    ["primary", "backup"],
)
def test_market_scenario_coverage(
    inference,
    event,
    role,
):
    scenarios = inference.run_market_scenarios(
        event,
        role=role,
    )

    assert len(scenarios) == len(event) * 9

    assert scenarios["scenario_id"].nunique() == 9

    assert not scenarios.duplicated(
        KEYS + ["scenario_id"]
    ).any()


@pytest.mark.parametrize(
    "role",
    ["primary", "backup"],
)
def test_market_scenario_positive_prices(
    inference,
    event,
    role,
):
    scenarios = inference.run_market_scenarios(
        event,
        role=role,
    )

    assert np.isfinite(
        scenarios["y_pred"]
    ).all()

    assert scenarios["y_pred"].gt(0).all()


@pytest.mark.parametrize(
    "role",
    ["primary", "backup"],
)
def test_market_scenario_input_immutability(
    inference,
    event,
    role,
):
    before = event.copy(deep=True)

    inference.run_market_scenarios(
        event,
        role=role,
    )

    pd.testing.assert_frame_equal(
        event,
        before,
    )


@pytest.mark.parametrize(
    "role",
    ["primary", "backup"],
)
def test_market_scenario_history_preservation(
    inference,
    loaded,
    event,
    role,
):
    model = loaded.get_model(role)

    before = {
        product: frame.copy(deep=True)
        for product, frame in model.histories_.items()
    }

    inference.run_market_scenarios(
        event,
        role=role,
    )

    assert set(model.histories_) == set(before)

    for product, frame in before.items():

        pd.testing.assert_frame_equal(
            model.histories_[product],
            frame,
        )
