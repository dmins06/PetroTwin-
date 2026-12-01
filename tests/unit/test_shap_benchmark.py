
"""Regression and integrity tests for T33 SHAP reports."""

import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from petrotwin.evaluation.model_benchmark import (
    file_sha256,
)

from petrotwin.evaluation.shap_benchmark import (
    KEYS,
    load_config,
    normalize_times,
    load_reference_predictions,
    validate_reference_match,
    validate_explanations,
    build_coverage_report,
)


REPORT_DIR = Path("reports/t33")
@pytest.fixture(scope="module", autouse=True)
def ensure_detailed_reports():

    required = [
        REPORT_DIR / "feature_explanations.csv",
        REPORT_DIR / "local_top_k.csv",
    ]

    if all(path.is_file() for path in required):
        return

    from petrotwin.evaluation.shap_benchmark import (
        run_shap_benchmark,
    )

    run_shap_benchmark()

    assert all(
        path.is_file()
        for path in required
    )


@pytest.fixture(scope="module")
def config():

    return load_config()


@pytest.fixture(scope="module")
def local():

    return normalize_times(
        pd.read_csv(
            REPORT_DIR
            / "local_explanations.csv"
        )
    )


@pytest.fixture(scope="module")
def features():

    return normalize_times(
        pd.read_csv(
            REPORT_DIR
            / "feature_explanations.csv"
        )
    )


@pytest.fixture(scope="module")
def reference(config):

    data, _ = load_reference_predictions(
        config
    )

    return data


@pytest.fixture(scope="module")
def metadata():

    return json.loads(
        (
            REPORT_DIR / "metadata.json"
        ).read_text(
            encoding="utf-8"
        )
    )


def test_config_schema(config):

    assert config["schema_version"] == (
        "petrotwin-explainability-v1"
    )


def test_config_final_test_locked(config):

    assert config["evaluation"][
        "final_test_locked"
    ] is True


def test_report_files_exist():

    expected = {
        "local_explanations.csv",
        "feature_explanations.csv",
        "local_top_k.csv",
        "global_importance.csv",
        "importance_per_fold.csv",
        "importance_per_product.csv",
        "feature_group_importance.csv",
        "feature_group_per_fold.csv",
        "fallback_manifest.csv",
        "explanation_coverage.csv",
        "metadata.json",
    }

    assert expected.issubset({
        path.name
        for path in REPORT_DIR.iterdir()
    })


def test_prediction_count(local):

    assert len(local) == 1032


def test_explained_count(local):

    assert local[
        "explanation_status"
    ].eq("explained").sum() == 956


def test_fallback_count(local):

    assert local["used_fallback"].sum() == 76


def test_feature_explanation_count(features):

    assert len(features) == 38572


def test_unique_prediction_keys(local):

    assert not local.duplicated(KEYS).any()


def test_unique_feature_keys(features):

    assert not features.duplicated(
        KEYS + ["feature_name"]
    ).any()


@pytest.mark.parametrize(
    "mode",
    ["expanding", "rolling"],
)
def test_per_mode_count(local, mode):

    selected = local.loc[
        local["mode"].eq(mode)
    ]

    assert len(selected) == 516

    assert selected[
        "explanation_status"
    ].eq("explained").sum() == 478

    assert selected[
        "used_fallback"
    ].sum() == 38


@pytest.mark.parametrize(
    "fold_number,expected",
    [
        (1, 105),
        (2, 118),
        (3, 130),
        (4, 163),
    ],
)
def test_fold_counts(
    local,
    fold_number,
    expected,
):

    for mode in [
        "expanding",
        "rolling",
    ]:

        fold_id = (
            f"{mode}_fold_{fold_number}"
        )

        selected = local.loc[
            local["fold_id"].eq(fold_id)
        ]

        assert len(selected) == expected


def test_reference_reproduction(
    local,
    reference,
    config,
):

    error = validate_reference_match(
        local,
        reference,
        config,
    )

    assert error <= 0.01


def test_reference_prediction_mismatch_rejected(
    local,
    reference,
    config,
):

    changed = local.copy()

    changed.loc[
        changed.index[0],
        "y_pred",
    ] += 100

    with pytest.raises(ValueError):

        validate_reference_match(
            changed,
            reference,
            config,
        )


def test_reference_duplicate_rejected(
    local,
    reference,
    config,
):

    changed = pd.concat(
        [local, local.iloc[[0]]],
        ignore_index=True,
    )

    with pytest.raises(ValueError):

        validate_reference_match(
            changed,
            reference,
            config,
        )


def test_reference_missing_key_rejected(
    local,
    reference,
    config,
):

    changed = local.iloc[1:].copy()

    with pytest.raises(ValueError):

        validate_reference_match(
            changed,
            reference,
            config,
        )


def test_explanation_integrity(
    local,
    features,
    config,
):

    validate_explanations(
        local,
        features,
        config,
    )


def test_duplicate_feature_rejected(
    local,
    features,
    config,
):

    changed = pd.concat(
        [features, features.iloc[[0]]],
        ignore_index=True,
    )

    with pytest.raises(ValueError):

        validate_explanations(
            local,
            changed,
            config,
        )


def test_missing_feature_rejected(
    local,
    features,
    config,
):

    changed = features.iloc[1:].copy()

    with pytest.raises(ValueError):

        validate_explanations(
            local,
            changed,
            config,
        )


def test_invalid_shap_rejected(
    local,
    features,
    config,
):

    changed = features.copy()

    changed.loc[
        changed.index[0],
        "shap_value",
    ] = np.inf

    with pytest.raises(ValueError):

        validate_explanations(
            local,
            changed,
            config,
        )


def test_causal_claim_rejected(
    local,
    features,
    config,
):

    changed = local.copy()

    changed.loc[
        changed.index[0],
        "causal_interpretation",
    ] = True

    with pytest.raises(ValueError):

        validate_explanations(
            changed,
            features,
            config,
        )


def test_fallback_shap_rejected(
    local,
    features,
    config,
):

    changed = local.copy()

    fallback_index = changed.index[
        changed["used_fallback"]
    ][0]

    changed.loc[
        fallback_index,
        "base_value",
    ] = 100.0

    with pytest.raises(ValueError):

        validate_explanations(
            changed,
            features,
            config,
        )


def test_fallback_has_no_feature_rows(
    local,
    features,
):

    fallback = local.loc[
        local["used_fallback"]
    ]

    overlap = fallback[KEYS].merge(
        features[KEYS],
        on=KEYS,
        how="inner",
    )

    assert overlap.empty


def test_additivity_threshold(local):

    explained = local.loc[
        local["explanation_status"].eq(
            "explained"
        )
    ]

    assert explained[
        "additivity_error"
    ].le(0.1).all()


def test_additivity_error_recomputed(local):

    explained = local.loc[
        local["explanation_status"].eq(
            "explained"
        )
    ]

    errors = (
        explained["base_value"]
        + explained["shap_sum"]
        - explained["y_pred"]
    ).abs()

    np.testing.assert_allclose(
        errors,
        explained["additivity_error"],
        atol=1e-8,
        rtol=0.0,
    )


def test_top_k_report():

    top_k = pd.read_csv(
        REPORT_DIR / "local_top_k.csv"
    )

    assert len(top_k) == 9560

    assert top_k["rank"].between(
        1, 10
    ).all()

    assert top_k["is_top_k"].all()


def test_fallback_manifest():

    fallback = pd.read_csv(
        REPORT_DIR / "fallback_manifest.csv"
    )

    assert len(fallback) == 76

    assert fallback[
        "used_fallback"
    ].all()

    assert fallback[
        "fallback_reason"
    ].notna().all()


def test_coverage_report(local):

    coverage = build_coverage_report(
        local
    )

    assert len(coverage) == 8

    assert coverage[
        "prediction_count"
    ].sum() == 1032

    assert coverage[
        "explained_count"
    ].sum() == 956

    assert coverage[
        "fallback_count"
    ].sum() == 76

    assert coverage[
        "explanation_coverage"
    ].between(0, 1).all()


def test_global_importance_report():

    report = pd.read_csv(
        REPORT_DIR / "global_importance.csv"
    )

    assert set(report["mode"]) == {
        "expanding",
        "rolling",
    }

    for _, group in report.groupby(
        ["mode", "unit_code"]
    ):

        assert group[
            "importance_share_pct"
        ].sum() == pytest.approx(100.0)

        top = group.sort_values(
            "importance_rank"
        ).iloc[0]

        assert top["feature_name"] == (
            "price_value_lag_1"
        )


def test_group_importance_report():

    report = pd.read_csv(
        REPORT_DIR
        / "feature_group_importance.csv"
    )

    for _, group in report.groupby(
        ["mode", "unit_code"]
    ):

        top = group.sort_values(
            "importance_rank"
        ).iloc[0]

        assert top["feature_group"] == (
            "domestic_price_history"
        )

        assert group[
            "sample_count"
        ].eq(478).all()


def test_final_test_not_used(
    local,
    features,
):

    for frame in [local, features]:

        assert frame[
            "effective_at_local"
        ].dt.year.lt(2026).all()


def test_origin_policy(local):

    expected = (
        local["effective_at_local"]
        - pd.Timedelta(seconds=1)
    )

    assert local[
        "forecast_origin_local"
    ].eq(expected).all()


def test_metadata_counts(metadata):

    assert metadata[
        "prediction_rows"
    ] == 1032

    assert metadata[
        "explained_rows"
    ] == 956

    assert metadata[
        "fallback_rows"
    ] == 76

    assert metadata[
        "feature_explanation_rows"
    ] == 38572

    assert metadata[
        "explanation_coverage"
    ] == pytest.approx(956 / 1032)


def test_metadata_limitations(metadata):

    assert metadata[
        "final_test_locked"
    ] is True

    for key in [
        "independent_test_evaluated",
        "point_in_time_verified",
        "causal_interpretation",
        "production_ready",
    ]:

        assert metadata[key] is False


def test_metadata_config_hash(metadata):

    assert metadata["config_sha256"] == (
        file_sha256(
            Path("configs/explainability.yaml")
        )
    )


def test_metadata_input_hashes(
    metadata,
    config,
):

    for name, path in config[
        "inputs"
    ].items():

        assert metadata[
            "input_sha256"
        ][name] == file_sha256(
            Path(path)
        )
