
"""Unit tests for historical market alignment."""

import pandas as pd
import pytest

from petrotwin.models.market_alignment import (
    align_market_to_origin,
)


@pytest.fixture
def sample_panel():

    return pd.DataFrame({
        "product_id": [
            "gasoline_ron95_iii",
            "gasoline_ron95_iii",
        ],
        "effective_at_local": [
            "2024-01-04T15:00:00+07:00",
            "2024-01-05T00:00:00+07:00",
        ],
        "price_value": [22000, 22500],
        "unit_code": ["VND/liter", "VND/liter"],
    })


@pytest.fixture
def sample_market():

    return pd.DataFrame({
        "series_id": [
            "brent_dated_usd_bbl",
            "brent_dated_usd_bbl",
            "brent_dated_usd_bbl",
            "usd_vnd_sbv_reference",
            "usd_vnd_sbv_reference",
            "usd_vnd_sbv_reference",
        ],
        "observation_date": [
            "2024-01-02",
            "2024-01-03",
            "2024-01-04",
            "2024-01-02",
            "2024-01-03",
            "2024-01-04",
        ],
        "value": [
            78.0,
            80.0,
            85.0,
            24000.0,
            24100.0,
            24200.0,
        ],
    })


def test_row_count_and_target_unchanged(
    sample_panel, sample_market
):

    result = align_market_to_origin(
        sample_panel, sample_market
    )

    assert len(result) == len(sample_panel)

    pd.testing.assert_series_equal(
        result["price_value"],
        sample_panel["price_value"],
    )

    pd.testing.assert_series_equal(
        result["product_id"],
        sample_panel["product_id"],
    )


def test_same_day_market_excluded(
    sample_panel, sample_market
):

    result = align_market_to_origin(
        sample_panel, sample_market
    )

    assert result.loc[0, "brent_usd_per_barrel"] == 80.0

    assert result.loc[0, "usd_vnd_rate"] == 24100.0

    assert result.loc[
        0, "brent_observation_date"
    ] == pd.Timestamp("2024-01-03")


def test_midnight_origin_alignment(
    sample_panel, sample_market
):

    result = align_market_to_origin(
        sample_panel, sample_market
    )

    assert result.loc[
        1, "forecast_origin_local"
    ] == pd.Timestamp(
        "2024-01-04T23:59:59+07:00"
    )

    assert result.loc[
        1, "brent_observation_date"
    ] == pd.Timestamp("2024-01-03")

    assert result.loc[
        1, "fx_observation_date"
    ] == pd.Timestamp("2024-01-03")


def test_future_market_does_not_change_features(
    sample_panel, sample_market
):

    original = align_market_to_origin(
        sample_panel, sample_market
    )

    modified = sample_market.copy()

    modified.loc[
        modified["observation_date"] == "2024-01-04",
        "value",
    ] = 999999

    changed = align_market_to_origin(
        sample_panel, modified
    )

    columns = [
        "brent_usd_per_barrel",
        "usd_vnd_rate",
    ]

    pd.testing.assert_frame_equal(
        original[columns],
        changed[columns],
    )


@pytest.mark.parametrize(
    "age_days, expected_missing",
    [
        (7, False),
        (8, True),
    ],
)
def test_fx_max_age(
    sample_panel,
    sample_market,
    age_days,
    expected_missing,
):

    panel = sample_panel.iloc[[0]].copy()

    origin_date = (
        pd.Timestamp("2024-01-04")
        + pd.Timedelta(days=age_days)
    )

    panel["effective_at_local"] = (
        origin_date.strftime("%Y-%m-%d")
        + "T15:00:00+07:00"
    )

    result = align_market_to_origin(
        panel,
        sample_market,
        fx_max_age_days=7,
    )

    assert result.loc[0, "fx_age_days"] == age_days

    assert bool(
        pd.isna(result.loc[0, "usd_vnd_rate"])
    ) == expected_missing


def test_no_prior_observation_returns_missing(
    sample_panel, sample_market
):

    panel = sample_panel.iloc[[0]].copy()

    panel["effective_at_local"] = (
        "2024-01-01T15:00:00+07:00"
    )

    result = align_market_to_origin(
        panel, sample_market
    )

    assert pd.isna(
        result.loc[0, "brent_usd_per_barrel"]
    )

    assert pd.isna(
        result.loc[0, "usd_vnd_rate"]
    )


def test_duplicate_market_dates_rejected(
    sample_panel, sample_market
):

    duplicated = pd.concat(
        [
            sample_market,
            sample_market.iloc[[0]],
        ],
        ignore_index=True,
    )

    with pytest.raises(
        ValueError,
        match="Duplicate market dates",
    ):

        align_market_to_origin(
            sample_panel, duplicated
        )


def test_input_data_not_modified(
    sample_panel, sample_market
):

    original_panel = sample_panel.copy(deep=True)
    original_market = sample_market.copy(deep=True)

    align_market_to_origin(
        sample_panel, sample_market
    )

    pd.testing.assert_frame_equal(
        sample_panel, original_panel
    )

    pd.testing.assert_frame_equal(
        sample_market, original_market
    )
