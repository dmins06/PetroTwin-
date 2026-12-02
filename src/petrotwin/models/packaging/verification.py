
"""Round-trip verification for T35 model packages."""

from __future__ import annotations

import numpy as np
import pandas as pd
import yaml

from pathlib import Path

from petrotwin.models.packaging.loader import LoadedModelPackage

from petrotwin.features.pipeline import build_features

from petrotwin.models.packaging.inference import (
    PackageInference,
)


KEYS = [
    "product_id",
    "effective_at_local",
]


def build_synthetic_bog_features(
    config: dict,
    history: pd.DataFrame,
    event: pd.DataFrame,
) -> pd.DataFrame:
    """Build BOG inputs without synthetic target labels."""

    bog_config = yaml.safe_load(
        Path(config["inputs"]["bog_config"]).read_text(
            encoding="utf-8"
        )
    )

    feature_config = bog_config["features"]

    historical = history.copy(deep=True)

    synthetic = event.copy(deep=True)

    for column in [
        "price_value",
        "price_change_value",
        "stabilization_fund_subsidy",
        "stabilization_fund_subsidy_amount",
    ]:

        synthetic[column] = np.nan

    combined = pd.concat(
        [historical, synthetic],
        ignore_index=True,
    )

    features = build_features(
        combined,
        lags=tuple(feature_config["lags"]),
        rolling_windows=tuple(
            feature_config["rolling_windows"]
        ),
        bog_annotations=None,
        market_observations=None,
        fx_max_age_days=int(
            feature_config["fx_max_age_days"]
        ),
        require_target=False,
    )

    features["effective_at_local"] = pd.to_datetime(
        features["effective_at_local"],
        utc=True,
        errors="raise",
    ).dt.tz_convert(
        config["forecast"]["timezone"]
    )

    required = list(dict.fromkeys(
        KEYS
        + feature_config["numeric_columns"]
        + feature_config["categorical_columns"]
    ))

    missing = set(required) - set(features.columns)

    if missing:
        raise ValueError(
            f"Missing BOG features: {sorted(missing)}"
        )

    result = event[KEYS].merge(
        features[required],
        on=KEYS,
        how="left",
        validate="one_to_one",
        indicator=True,
    )

    if not result["_merge"].eq("both").all():
        raise ValueError("Missing synthetic BOG features.")

    result = result.drop(columns="_merge")

    result["forecast_origin_local"] = (
        result["effective_at_local"]
        - pd.Timedelta(seconds=1)
    )

    return result


def compare_predictions(
    reference: pd.DataFrame,
    restored: pd.DataFrame,
    numeric_columns: list[str],
    exact_columns: list[str],
    tolerance: float,
) -> dict:
    """Compare predictions by product and event keys."""

    if reference.empty or restored.empty:
        raise AssertionError("Empty verification results.")

    if reference.duplicated(KEYS).any():
        raise AssertionError("Duplicate reference keys.")

    if restored.duplicated(KEYS).any():
        raise AssertionError("Duplicate restored keys.")

    reference = reference.sort_values(
        KEYS
    ).reset_index(drop=True)

    restored = restored.sort_values(
        KEYS
    ).reset_index(drop=True)

    pd.testing.assert_frame_equal(
        reference[KEYS],
        restored[KEYS],
    )

    for column in exact_columns:

        pd.testing.assert_series_equal(
            reference[column],
            restored[column],
        )

    errors = {}

    for column in numeric_columns:

        original = reference[column].to_numpy(
            dtype=float
        )

        loaded = restored[column].to_numpy(
            dtype=float
        )

        if np.isinf(original).any():
            raise AssertionError(
                f"Infinite reference values: {column}"
            )

        if np.isinf(loaded).any():
            raise AssertionError(
                f"Infinite restored values: {column}"
            )

        np.testing.assert_allclose(
            original,
            loaded,
            atol=tolerance,
            rtol=0,
            equal_nan=True,
        )

        valid = np.isfinite(original)

        errors[column] = (
            float(
                np.abs(
                    original[valid] - loaded[valid]
                ).max()
            )
            if valid.any()
            else None
        )

    return {
        "status": "PASS",
        "rows": int(len(reference)),
        "absolute_tolerance": float(tolerance),
        "relative_tolerance": 0.0,
        "max_absolute_errors": errors,
    }


def verify_bog_roundtrip(
    config: dict,
    original_models: dict,
    inference: PackageInference,
    history: pd.DataFrame,
    event: pd.DataFrame,
) -> dict:
    """Verify BOG probability and scenario serialization."""

    features = build_synthetic_bog_features(
        config,
        history,
        event,
    )

    before = features.copy(deep=True)

    original_probability = original_models[
        "bog_probability"
    ].predict(
        features.copy(deep=True)
    )

    restored_probability = (
        inference.predict_bog_probability(features)
    )

    for predictions in [
        original_probability,
        restored_probability,
    ]:

        probabilities = predictions[
            ["p_spend", "p_no_spend"]
        ].to_numpy(dtype=float)

        assert np.isfinite(probabilities).all()

        assert (
            (probabilities >= 0)
            & (probabilities <= 1)
        ).all()

        np.testing.assert_allclose(
            probabilities.sum(axis=1),
            1.0,
            atol=1e-10,
            rtol=0,
        )

    probability_report = compare_predictions(
        original_probability,
        restored_probability,
        numeric_columns=[
            "p_spend",
            "p_no_spend",
        ],
        exact_columns=[
            "model_version",
            "forecast_origin_local",
            "used_fallback",
        ],
        tolerance=1e-10,
    )

    price = inference.predict_price(
        event,
        role="primary",
    )

    forecasts = price[
        KEYS + [
            "forecast_origin_local",
            "unit_code",
            "y_pred",
        ]
    ].merge(
        restored_probability[
            KEYS + ["p_spend"]
        ],
        on=KEYS,
        how="inner",
        validate="one_to_one",
    )

    if len(forecasts) != len(event):
        raise AssertionError(
            "BOG forecast coverage mismatch."
        )

    original_scenario = original_models[
        "bog_scenario"
    ].predict(
        forecasts.copy(deep=True)
    )

    restored_scenario = (
        inference.predict_bog_scenario(forecasts)
    )

    scenario_report = compare_predictions(
        original_scenario,
        restored_scenario,
        numeric_columns=[
            "reference_price",
            "assumed_bog_amount",
            "no_bog_price",
            "with_bog_price",
            "scenario_delta",
        ],
        exact_columns=[
            "scenario_status",
            "scenario_model_version",
            "forecast_origin_local",
        ],
        tolerance=float(
            config["verification"][
                "absolute_prediction_tolerance"
            ]
        ),
    )

    pd.testing.assert_frame_equal(
        features,
        before,
    )

    return {
        "bog_probability": probability_report,
        "bog_scenario": scenario_report,
        "input_immutability": True,
        "calibration_verified": False,
        "pre_bog_formula_verified": False,
        "independent_test_evaluated": False,
    }


def verify_package_roundtrip(
    config: dict,
    original_models: dict,
    loaded: LoadedModelPackage,
    history: pd.DataFrame,
    event: pd.DataFrame,
) -> dict:
    """Verify the complete fitted model package."""

    inference = PackageInference(loaded)

    history_before = history.copy(deep=True)

    event_before = event.copy(deep=True)

    histories = {
        role: {
            product: frame.copy(deep=True)
            for product, frame in
            loaded.get_model(role).histories_.items()
        }
        for role in ["primary", "backup"]
    }

    tolerance = float(
        config["verification"][
            "absolute_prediction_tolerance"
        ]
    )

    report = {
        "status": "PASS",
        "verification_type": (
            "synthetic_post_training_event"
        ),
        "event_time": (
            event["effective_at_local"].min().isoformat()
        ),
        "training_end": (
            history["effective_at_local"].max().isoformat()
        ),
        "event_rows": int(len(event)),
        "price_models": {},
        "market_scenarios": {},
        "final_test_locked": True,
        "independent_test_evaluated": False,
        "point_in_time_verified": False,
        "production_ready": False,
    }

    print("\n=== PRICE MODEL ROUNDTRIP ===")

    for role in ["primary", "backup"]:

        reference = original_models[role].predict(
            event.copy(deep=True)
        )

        restored = inference.predict_price(
            event,
            role=role,
        )

        for predictions in [reference, restored]:

            prices = predictions["y_pred"].to_numpy(
                dtype=float
            )

            assert np.isfinite(prices).all()
            assert (prices > 0).all()

            assert len(predictions) == len(event)

        result = compare_predictions(
            reference,
            restored,
            numeric_columns=[
                "y_pred",
            ],
            exact_columns=[
                "model_name",
                "model_version",
                "forecast_origin_local",
                "horizon",
                "used_fallback",
                "fallback_method",
                "fallback_reason",
            ],
            tolerance=tolerance,
        )

        report["price_models"][role] = result

        print(
            role,
            "roundtrip PASS",
            result["max_absolute_errors"],
        )

    print("\n=== BOG ROUNDTRIP ===")

    bog_report = verify_bog_roundtrip(
        config,
        original_models,
        inference,
        history,
        event,
    )

    report.update(bog_report)

    print(
        "BOG probability:",
        bog_report["bog_probability"],
    )

    print(
        "BOG scenario:",
        bog_report["bog_scenario"],
    )

    print("\n=== SHAP VERIFICATION ===")

    local, features = inference.explain_price(
        event
    )

    assert len(local) == len(event)

    assert not features.empty

    errors = pd.to_numeric(
        local["additivity_error"],
        errors="raise",
    ).dropna().abs()

    assert not errors.empty

    assert np.isfinite(errors).all()

    assert errors.max() <= 0.1

    report["shap"] = {
        "status": "PASS",
        "local_rows": int(len(local)),
        "feature_rows": int(len(features)),
        "max_additivity_error": float(errors.max()),
        "additivity_tolerance": 0.1,
        "causal_interpretation": False,
    }

    print("SHAP:", report["shap"])

    print("\n=== MARKET SCENARIO VERIFICATION ===")

    for role in ["primary", "backup"]:

        scenarios = inference.run_market_scenarios(
            event,
            role=role,
        )

        assert len(scenarios) == len(event) * 9

        assert scenarios["scenario_id"].nunique() == 9

        assert not scenarios.duplicated(
            KEYS + ["scenario_id"]
        ).any()

        prices = scenarios["y_pred"].to_numpy(
            dtype=float
        )

        assert np.isfinite(prices).all()

        assert (prices > 0).all()

        report["market_scenarios"][role] = {
            "status": "PASS",
            "rows": int(len(scenarios)),
            "scenario_count": int(
                scenarios["scenario_id"].nunique()
            ),
            "causal_interpretation": False,
        }

        print(
            role,
            report["market_scenarios"][role],
        )

    print("\n=== FORBIDDEN INPUT REJECTION ===")

    try:

        inference.predict_price(
            event.assign(price_value=20000)
        )

    except ValueError:

        report["forbidden_input_rejection"] = True

        print("Current target rejection: PASS")

    else:

        raise AssertionError(
            "Current target was accepted."
        )

    print("\n=== HISTORY PRESERVATION ===")

    for role in ["primary", "backup"]:

        current = loaded.get_model(role).histories_

        assert set(current) == set(histories[role])

        for product, original in histories[role].items():

            pd.testing.assert_frame_equal(
                current[product],
                original,
            )

        print(f"{role}: PASS")

    pd.testing.assert_frame_equal(
        history,
        history_before,
    )

    pd.testing.assert_frame_equal(
        event,
        event_before,
    )

    report["history_preservation"] = True

    report["input_immutability"] = True

    report["roundtrip_verified"] = True

    print("Input immutability: PASS")

    return report
