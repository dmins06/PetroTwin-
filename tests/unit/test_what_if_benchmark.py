
"""Validation tests for the T34 what-if benchmark."""

import json
from pathlib import Path

import pandas as pd
import pytest
import yaml

from petrotwin.evaluation.model_benchmark import (
    file_sha256,
)

from petrotwin.evaluation.what_if_benchmark import (
    load_config,
    validate_selection,
    load_reference,
    validate_baseline,
    run_what_if_benchmark,
)


REPORT_DIR = Path("reports/t34")


@pytest.fixture(scope="module", autouse=True)
def ensure_reports():

    metadata_path = REPORT_DIR / "metadata.json"

    if not metadata_path.exists():

        run_what_if_benchmark()

        return

    metadata = json.loads(
        metadata_path.read_text(encoding="utf-8")
    )

    missing = [
        filename
        for filename in metadata["report_hashes"]
        if not (REPORT_DIR / filename).exists()
    ]

    if missing:

        run_what_if_benchmark()


@pytest.fixture(scope="module")
def metadata():

    return json.loads(
        (REPORT_DIR / "metadata.json").read_text(
            encoding="utf-8"
        )
    )


@pytest.fixture(scope="module")
def market():

    data = pd.read_csv(
        REPORT_DIR / "market_predictions.csv"
    )

    for column in [
        "effective_at_local",
        "forecast_origin_local",
    ]:

        data[column] = pd.to_datetime(
            data[column],
            utc=True,
        ).dt.tz_convert("Asia/Ho_Chi_Minh")

    return data


@pytest.fixture(scope="module")
def bog():

    return pd.read_csv(
        REPORT_DIR / "bog_scenarios.csv"
    )


def test_config():

    config = load_config()

    assert config["forecast"]["horizon"] == 1
    assert config["evaluation"]["final_test_locked"]
    assert not config["model"]["allow_refit"]


def test_selection_consistency():

    selection = validate_selection(load_config())

    assert selection["primary_model"]["model_name"] == (
        "xgboost_tuned"
    )

    assert selection["backup_model"]["model_name"] == (
        "sarimax_tuned"
    )


@pytest.mark.parametrize(
    "section,key,value",
    [
        ("forecast", "horizon", 2),
        ("evaluation", "final_test_locked", False),
        ("evaluation", "independent_test_evaluated", True),
        ("evaluation", "point_in_time_verified", True),
        ("model", "allow_refit", True),
        ("model", "preserve_fitted_parameters", False),
        ("model", "update_with_scenario_predictions", True),
        ("bog", "pre_bog_formula_verified", True),
        ("bog", "causal_interpretation", True),
    ],
)
def test_invalid_config(
    tmp_path,
    section,
    key,
    value,
):

    config = load_config()

    config[section][key] = value

    path = tmp_path / "invalid.yaml"

    path.write_text(
        yaml.safe_dump(config),
        encoding="utf-8",
    )

    with pytest.raises(ValueError):

        load_config(path)


@pytest.mark.parametrize(
    "key,expected",
    [
        ("development_n", 1148),
        ("model_fold_combinations", 16),
        ("market_scenario_count", 9),
        ("market_prediction_n", 18576),
        ("baseline_prediction_n", 2064),
        ("model_comparison_n", 9288),
        ("market_interaction_n", 8256),
        ("bog_scenario_n", 37152),
    ],
)
def test_metadata_counts(metadata, key, expected):

    assert metadata[key] == expected


def test_report_hashes(metadata):

    for filename, expected in metadata[
        "report_hashes"
    ].items():

        assert file_sha256(
            REPORT_DIR / filename
        ) == expected


def test_config_hash(metadata):

    assert file_sha256(
        Path("configs/scenarios.yaml")
    ) == metadata["config_sha256"]


def test_fold_audit():

    audit = pd.read_csv(
        REPORT_DIR / "fold_audit.csv"
    )

    assert len(audit) == 16
    assert audit["status"].eq("PASS").all()

    assert audit["evaluation_n"].eq(
        audit["actual_update_count"]
    ).all()

    assert audit["prediction_n"].eq(
        audit["evaluation_n"] * 9
    ).all()


def test_market_prediction_count(market):

    assert len(market) == 18576


def test_market_unique_keys(market):

    assert not market.duplicated([
        "mode",
        "fold_id",
        "model_name",
        "product_id",
        "effective_at_local",
        "scenario_id",
    ]).any()


def test_nine_scenarios_per_event(market):

    counts = market.groupby([
        "mode",
        "fold_id",
        "model_name",
        "product_id",
        "effective_at_local",
    ])["scenario_id"].nunique()

    assert counts.eq(9).all()


def test_baseline_reproduction(market):

    reference = load_reference(load_config())

    matched = validate_baseline(
        market,
        reference,
    )

    assert len(matched) == 2064

    assert matched[
        "reference_error"
    ].max() <= 0.01


def test_baseline_zero_delta(market):

    baseline = market.loc[
        market["is_baseline"]
    ]

    assert len(baseline) == 2064
    assert baseline["price_delta"].eq(0).all()


def test_no_final_test_rows(market):

    assert market[
        "effective_at_local"
    ].dt.year.lt(2026).all()


def test_sensitivity_coverage(market, metadata):

    valid_n = int(
        market["sensitivity_valid"].sum()
    )

    assert valid_n == metadata[
        "sensitivity_valid_n"
    ]

    assert valid_n + metadata[
        "sensitivity_excluded_n"
    ] == len(market)


def test_bog_scenario_count(bog):

    assert len(bog) == 37152

    assert bog["bog_action"].eq(
        "NO_SPEND"
    ).sum() == 18576

    assert bog["bog_action"].eq(
        "SPEND"
    ).sum() == 18576


def test_bog_unsupported_prices_missing(bog):

    unsupported = bog.loc[
        ~bog["bog_scenario_available"]
    ]

    assert not unsupported.empty

    assert unsupported[
        "bog_adjusted_price"
    ].isna().all()

    assert not unsupported[
        "combined_sensitivity_valid"
    ].any()


def test_bog_coverage(bog, metadata):

    spend = bog.loc[
        bog["bog_action"].eq("SPEND")
    ]

    supported = int(
        spend["bog_scenario_available"].sum()
    )

    assert supported == metadata[
        "bog_supported_spend_n"
    ]

    assert len(spend) - supported == metadata[
        "bog_unsupported_spend_n"
    ]


def test_metadata_safety_flags(metadata):

    assert metadata["final_test_locked"]

    for key in [
        "scenario_refit",
        "scenario_history_update",
        "independent_test_evaluated",
        "point_in_time_verified",
        "pre_bog_formula_verified",
        "bog_probability_reestimated",
        "causal_interpretation",
        "production_ready",
    ]:

        assert metadata[key] is False
