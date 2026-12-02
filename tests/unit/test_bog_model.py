
"""Unit tests for T32b BOG probability models."""

import numpy as np
import pandas as pd
import pytest

from petrotwin.models.bog import BOGProbabilityModel


@pytest.fixture
def train_data():
    model = BOGProbabilityModel()
    rng = np.random.default_rng(42)

    n = 80

    data = pd.DataFrame({
        "product_id": ["diesel_005s_ii"] * n,
        "effective_at_local": pd.date_range(
            "2022-01-01",
            periods=n,
            freq="7D",
            tz="Asia/Ho_Chi_Minh",
        ),
    })

    for column in model.numeric_columns:
        data[column] = rng.normal(size=n)

    data[model.target_column] = np.array(
        [0.0, 1.0] * 35 + [np.nan] * 10
    )

    return data


@pytest.fixture
def prediction_data(train_data):
    model = BOGProbabilityModel()

    data = train_data.iloc[:5].copy()

    data["effective_at_local"] = pd.date_range(
        "2024-01-01",
        periods=5,
        freq="7D",
        tz="Asia/Ho_Chi_Minh",
    )

    return data.drop(columns=model.target_column)


def test_fit_and_predict(train_data, prediction_data):
    model = BOGProbabilityModel()
    model.fit(train_data)

    result = model.predict(prediction_data)

    assert model.is_fitted_
    assert model.pipeline_ is not None
    assert not model.used_fallback_
    assert len(result) == 5
    assert result["p_spend"].between(0, 1).all()


def test_missing_labels_preserved(train_data):
    model = BOGProbabilityModel()
    model.fit(train_data)

    assert model.train_n_ == 80
    assert model.labeled_n_ == 70
    assert model.unlabeled_n_ == 10

    assert model.class_counts_ == {
        "NO_SPEND": 35,
        "SPEND": 35,
    }


def test_binary_probabilities(train_data, prediction_data):
    model = BOGProbabilityModel().fit(train_data)
    result = model.predict(prediction_data)

    assert np.allclose(
        result["p_spend"] + result["p_no_spend"],
        1.0,
    )


def test_unsupported_probabilities(
    train_data,
    prediction_data,
):
    model = BOGProbabilityModel().fit(train_data)
    result = model.predict(prediction_data)

    assert result["p_no_action"].isna().all()
    assert result["p_contribute"].isna().all()


def test_probability_status(
    train_data,
    prediction_data,
):
    model = BOGProbabilityModel().fit(train_data)
    result = model.predict(prediction_data)

    assert result["probability_status"].eq(
        "provisional_binary"
    ).all()

    assert not result["calibration_verified"].any()
    assert not result["point_in_time_verified"].any()


def test_historical_frequency(
    train_data,
    prediction_data,
):
    model = BOGProbabilityModel(
        method="historical_frequency"
    ).fit(train_data)

    result = model.predict(prediction_data)

    expected = (35 + 1) / (70 + 2)

    assert np.allclose(
        result["p_spend"],
        expected,
    )

    assert not model.used_fallback_


def test_single_class_fallback(
    train_data,
    prediction_data,
):
    model = BOGProbabilityModel()

    train_data[model.target_column] = 0.0

    model.fit(train_data)

    assert model.used_fallback_
    assert model.pipeline_ is None

    assert model.fallback_reason_ == (
        "insufficient_class_support"
    )

    result = model.predict(prediction_data)

    assert result["used_fallback"].all()

    assert np.allclose(
        result["p_spend"],
        1 / 82,
    )


def test_small_sample_fallback(train_data):
    model = BOGProbabilityModel()

    model.fit(train_data.iloc[:20].copy())

    assert model.used_fallback_

    assert model.fallback_reason_ == (
        "insufficient_labeled_samples"
    )


def test_reject_all_unknown_labels(train_data):
    model = BOGProbabilityModel()

    train_data[model.target_column] = np.nan

    with pytest.raises(
        ValueError,
        match="No verified BOG training labels",
    ):
        model.fit(train_data)


def test_reject_invalid_class(train_data):
    model = BOGProbabilityModel()

    train_data.loc[0, model.target_column] = 2.0

    with pytest.raises(
        ValueError,
        match="Expected binary spending labels",
    ):
        model.fit(train_data)


def test_final_test_locked(train_data):
    model = BOGProbabilityModel()

    train_data.loc[0, "effective_at_local"] = (
        pd.Timestamp(
            "2026-01-01",
            tz="Asia/Ho_Chi_Minh",
        )
    )

    with pytest.raises(
        ValueError,
        match="Final test is locked",
    ):
        model.fit(train_data)


def test_reject_duplicate_event(train_data):
    model = BOGProbabilityModel()

    duplicated = pd.concat(
        [train_data, train_data.iloc[:1]],
        ignore_index=True,
    )

    with pytest.raises(
        ValueError,
        match="Duplicate event keys",
    ):
        model.fit(duplicated)


def test_reject_prediction_before_cutoff(train_data):
    model = BOGProbabilityModel().fit(train_data)

    with pytest.raises(
        ValueError,
        match="Prediction origin precedes training cutoff",
    ):
        model.predict(train_data.iloc[:5])


def test_predict_before_fit(prediction_data):
    model = BOGProbabilityModel()

    with pytest.raises(
        RuntimeError,
        match="Model is not fitted",
    ):
        model.predict(prediction_data)


def test_reject_refit(train_data):
    model = BOGProbabilityModel().fit(train_data)

    with pytest.raises(
        RuntimeError,
        match="Create a new model",
    ):
        model.fit(train_data)


def test_missing_feature(train_data):
    model = BOGProbabilityModel()

    column = model.numeric_columns[0]

    with pytest.raises(
        ValueError,
        match="Missing features",
    ):
        model.fit(train_data.drop(columns=column))


def test_forecast_origin(train_data, prediction_data):
    model = BOGProbabilityModel().fit(train_data)
    result = model.predict(prediction_data)

    events = pd.to_datetime(
        result["effective_at_local"],
        utc=True,
    )

    origins = pd.to_datetime(
        result["forecast_origin_local"],
        utc=True,
    )

    assert (events - origins).eq(
        pd.Timedelta(seconds=1)
    ).all()


def test_deterministic_predictions(
    train_data,
    prediction_data,
):
    first = BOGProbabilityModel().fit(train_data)
    second = BOGProbabilityModel().fit(train_data)

    np.testing.assert_allclose(
        first.predict(prediction_data)["p_spend"],
        second.predict(prediction_data)["p_spend"],
    )
