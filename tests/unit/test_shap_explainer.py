
"""Unit tests for T33 XGBoost SHAP explainability."""

from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from petrotwin.evaluation.model_benchmark import (
    load_development_data,
)
from petrotwin.evaluation.splits import (
    iter_validation_splits,
)
from petrotwin.models.xgboost import XGBoostModel
from petrotwin.models.explainability import (
    XGBoostSHAPExplainer,
    calculate_global_importance,
    calculate_feature_group_importance,
    get_feature_group,
)


@pytest.fixture(scope="module")
def fitted_model():

    data, _ = load_development_data(
        Path("data/processed"),
        "28b22922e761cb08a8d8",
    )

    fold = next(
        iter_validation_splits(
            data,
            config_path="configs/validation.yaml",
            mode="expanding",
        )
    )

    model = XGBoostModel(
        "reports/t31/xgboost_best.yaml"
    )

    model.fit(fold.train_df)

    first_time = fold.eval_df[
        "effective_at_local"
    ].min()

    event = fold.eval_df.loc[
        fold.eval_df["effective_at_local"].eq(
            first_time
        )
    ].copy()

    return model, event


@pytest.fixture(scope="module")
def explainer(fitted_model):

    model, _ = fitted_model

    return XGBoostSHAPExplainer(model)


@pytest.fixture(scope="module")
def explanations(fitted_model, explainer):

    _, event = fitted_model

    return explainer.explain(event)


@pytest.mark.parametrize(
    "feature_name,expected",
    [
        (
            "price_value_lag_1",
            "domestic_price_history",
        ),
        (
            "price_value_rolling_mean_3",
            "domestic_price_history",
        ),
        (
            "brent_usd_per_barrel",
            "brent",
        ),
        (
            "brent_usd_per_barrel_lag_2",
            "brent",
        ),
        (
            "usd_vnd_rate_lag_1",
            "exchange_rate",
        ),
        (
            "brent_vnd_implied",
            "combined_market",
        ),
        (
            "product_id_gasoline_ron95_iii",
            "product_identity",
        ),
        (
            "unknown_feature",
            "other",
        ),
    ],
)
def test_feature_group_mapping(
    feature_name,
    expected,
):

    assert get_feature_group(
        feature_name
    ) == expected


def test_unfitted_model_rejected():

    model = XGBoostModel(
        "reports/t31/xgboost_best.yaml"
    )

    with pytest.raises(RuntimeError):

        XGBoostSHAPExplainer(model)


def test_invalid_model_type_rejected():

    with pytest.raises(TypeError):

        XGBoostSHAPExplainer(object())


def test_feature_matrix_shape(
    fitted_model,
):

    model, event = fitted_model

    features, matrix = (
        model.prepare_prediction_matrix(
            event
        )
    )

    assert len(features) == len(event)

    assert matrix.shape == (
        len(event),
        len(model.input_feature_names_),
    )


def test_feature_matrix_width_rejected(
    explainer,
):

    with pytest.raises(ValueError):

        explainer._validate_matrix(
            np.zeros((2, 1))
        )


def test_infinite_matrix_rejected(
    explainer,
):

    matrix = np.zeros(
        (1, len(explainer.feature_names))
    )

    matrix[0, 0] = np.inf

    with pytest.raises(ValueError):

        explainer._validate_matrix(matrix)


def test_nan_matrix_preserved(
    explainer,
):

    matrix = np.zeros(
        (1, len(explainer.feature_names))
    )

    matrix[0, 0] = np.nan

    result = explainer._validate_matrix(
        matrix
    )

    assert np.isnan(result[0, 0])


def test_local_explanation_count(
    fitted_model,
    explanations,
):

    _, event = fitted_model

    local, _ = explanations

    assert len(local) == len(event)

    assert local[
        "explanation_status"
    ].eq("explained").all()


def test_feature_explanation_count(
    fitted_model,
    explanations,
):

    model, _ = fitted_model

    local, features = explanations

    assert len(features) == (
        len(local)
        * len(model.input_feature_names_)
    )


def test_shap_additivity(explanations):

    local, _ = explanations

    np.testing.assert_allclose(
        local["base_value"]
        + local["shap_sum"],
        local["y_pred"],
        atol=0.1,
        rtol=0.0,
    )

    assert local[
        "additivity_pass"
    ].eq(True).all()


def test_invalid_additivity_rejected(
    explainer,
):

    with pytest.raises(ValueError):

        explainer._validate_additivity(
            np.array([100.0]),
            np.array([50.0]),
            np.array([[10.0, 20.0]]),
        )


def test_finite_shap_values(
    explanations,
):

    _, features = explanations

    assert np.isfinite(
        features["shap_value"]
    ).all()


def test_absolute_shap_values(
    explanations,
):

    _, features = explanations

    np.testing.assert_allclose(
        features["abs_shap_value"],
        features["shap_value"].abs(),
    )


def test_top_k_feature_count(
    explanations,
):

    _, features = explanations

    counts = features.loc[
        features["is_top_k"]
    ].groupby(
        ["product_id", "effective_at_local"]
    ).size()

    assert counts.eq(10).all()


def test_feature_ranks(
    explanations,
):

    _, features = explanations

    for _, group in features.groupby(
        ["product_id", "effective_at_local"]
    ):

        ordered = group.sort_values(
            "rank"
        )

        assert ordered["rank"].tolist() == (
            list(range(1, len(group) + 1))
        )

        assert ordered[
            "abs_shap_value"
        ].is_monotonic_decreasing


def test_prediction_unchanged(
    fitted_model,
    explanations,
):

    model, event = fitted_model

    local, _ = explanations

    expected = model.predict(event)

    np.testing.assert_allclose(
        local["y_pred"],
        expected["y_pred"],
        atol=0.0,
        rtol=0.0,
    )


def test_current_target_not_used(
    fitted_model,
    explainer,
):

    _, event = fitted_model

    changed = event.copy()

    changed["price_value"] = (
        changed["price_value"] * 100
    )

    original_local, original_features = (
        explainer.explain(event)
    )

    changed_local, changed_features = (
        explainer.explain(changed)
    )

    np.testing.assert_allclose(
        original_local["y_pred"],
        changed_local["y_pred"],
        atol=0.0,
        rtol=0.0,
    )

    np.testing.assert_allclose(
        original_features["shap_value"],
        changed_features["shap_value"],
        atol=0.0,
        rtol=0.0,
    )


def test_history_not_mutated(
    fitted_model,
    explainer,
):

    model, event = fitted_model

    before = {
        product: history.copy(deep=True)
        for product, history
        in model.histories_.items()
    }

    explainer.explain(event)

    assert set(before) == set(
        model.histories_
    )

    for product, history in before.items():

        pd.testing.assert_frame_equal(
            history,
            model.histories_[product],
        )


def test_unknown_product_skips_shap(
    fitted_model,
    explainer,
):

    _, event = fitted_model

    unknown = event.iloc[[0]].copy()

    unknown["product_id"] = (
        "unknown_test_product"
    )

    local, features = (
        explainer.explain(unknown)
    )

    assert len(local) == 1

    assert local["used_fallback"].all()

    assert local[
        "explanation_status"
    ].eq(
        "fallback_not_explained"
    ).all()

    assert local["base_value"].isna().all()

    assert local["shap_sum"].isna().all()

    assert features.empty


def test_final_test_rejected(
    fitted_model,
    explainer,
):

    _, event = fitted_model

    future = event.copy()

    future["effective_at_local"] = (
        pd.Timestamp(
            "2026-01-08 15:00:00",
            tz="Asia/Ho_Chi_Minh",
        )
    )

    with pytest.raises(
        ValueError,
        match="Final test is locked",
    ):

        explainer.explain(future)


def test_missingness_consistent(
    explanations,
):

    local, features = explanations

    assert features[
        "feature_missing"
    ].eq(
        features["feature_value"].isna()
    ).all()

    assert local[
        "missing_feature_rate"
    ].between(0, 1).all()


def test_market_staleness_available(
    explanations,
):

    local, _ = explanations

    assert "brent_age_days" in local

    assert "fx_age_days" in local

    assert local["brent_age_days"].eq(1).all()

    assert local["fx_age_days"].eq(1).all()


def test_non_causal_metadata(
    explanations,
):

    local, features = explanations

    assert not local[
        "causal_interpretation"
    ].any()

    assert not features[
        "causal_interpretation"
    ].any()

    assert not local[
        "production_ready"
    ].any()


def test_global_importance(
    explanations,
):

    _, features = explanations

    result = calculate_global_importance(
        features
    )

    assert not result.empty

    assert result[
        "mean_abs_shap"
    ].ge(0).all()

    assert result[
        "mean_abs_shap"
    ].is_monotonic_decreasing

    assert result[
        "importance_share_pct"
    ].sum() == pytest.approx(100.0)


def test_global_importance_empty_rejected():

    with pytest.raises(ValueError):

        calculate_global_importance(
            pd.DataFrame()
        )


def test_feature_group_importance(
    explanations,
):

    _, features = explanations

    result = (
        calculate_feature_group_importance(
            features
        )
    )

    assert not result.empty

    assert result[
        "mean_abs_group_shap"
    ].ge(0).all()

    assert result[
        "importance_rank"
    ].min() == 1


def test_group_importance_signed_sum():

    features = pd.DataFrame({
        "product_id": ["p1", "p1"],
        "effective_at_local": [
            "2025-01-01",
            "2025-01-01",
        ],
        "unit_code": [
            "VND/liter",
            "VND/liter",
        ],
        "feature_group": [
            "brent",
            "brent",
        ],
        "shap_value": [100.0, -80.0],
    })

    result = (
        calculate_feature_group_importance(
            features
        )
    )

    assert result.iloc[0][
        "mean_abs_group_shap"
    ] == pytest.approx(20.0)


def test_group_importance_empty_rejected():

    with pytest.raises(ValueError):

        calculate_feature_group_importance(
            pd.DataFrame()
        )
