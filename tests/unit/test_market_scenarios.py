
"""Unit tests for T34 market scenario generation."""

import numpy as np
import pandas as pd
import pytest

from petrotwin.scenarios import MarketScenarioGenerator


@pytest.fixture
def event():

    return pd.DataFrame({
        "product_id": ["diesel", "ron95"],
        "effective_at_local": [
            "2024-01-04T15:00:00+07:00",
            "2024-01-04T15:00:00+07:00",
        ],
        "brent_usd_per_barrel": [80.0, 80.0],
        "usd_vnd_rate": [25000.0, 25000.0],
    })


def test_default_scenario_count(event):

    result = MarketScenarioGenerator().generate(event)

    assert len(result) == 18
    assert result["scenario_id"].nunique() == 9


def test_baseline_identity(event):

    result = MarketScenarioGenerator().generate(event)

    baseline = result.loc[
        result["scenario_id"].eq("brent_+0_fx_+0")
    ]

    np.testing.assert_allclose(
        baseline["scenario_brent_usd_per_barrel"],
        baseline["brent_usd_per_barrel"],
    )

    np.testing.assert_allclose(
        baseline["scenario_usd_vnd_rate"],
        baseline["usd_vnd_rate"],
    )


@pytest.mark.parametrize("brent", [-15, 0, 15])
@pytest.mark.parametrize("fx", [-2, 0, 2])
def test_shock_calculation(event, brent, fx):

    result = MarketScenarioGenerator().generate(event)

    selected = result.loc[
        result["brent_change_pct"].eq(brent)
        & result["usd_vnd_change_pct"].eq(fx)
    ]

    assert len(selected) == len(event)

    np.testing.assert_allclose(
        selected["scenario_brent_usd_per_barrel"],
        80 * (1 + brent / 100),
    )

    np.testing.assert_allclose(
        selected["scenario_usd_vnd_rate"],
        25000 * (1 + fx / 100),
    )


def test_input_immutability(event):

    original = event.copy(deep=True)

    MarketScenarioGenerator().generate(event)

    pd.testing.assert_frame_equal(event, original)


def test_original_market_values_preserved(event):

    result = MarketScenarioGenerator().generate(event)

    assert result["brent_usd_per_barrel"].eq(80).all()
    assert result["usd_vnd_rate"].eq(25000).all()


def test_missing_market_preserved(event):

    event.loc[0, "brent_usd_per_barrel"] = np.nan

    result = MarketScenarioGenerator().generate(event)

    missing = result.loc[
        result["product_id"].eq("diesel")
    ]

    assert missing[
        "scenario_brent_usd_per_barrel"
    ].isna().all()


@pytest.mark.parametrize(
    "shocks",
    [
        [],
        [-15, 15],
        [0, 0, 15],
        [-100, 0, 15],
        [-101, 0, 15],
        [0, np.inf],
        [0, np.nan],
    ],
)
def test_invalid_brent_shocks(shocks):

    with pytest.raises(ValueError):

        MarketScenarioGenerator(
            brent_shocks=shocks
        )


@pytest.mark.parametrize(
    "shocks",
    [
        [],
        [-2, 2],
        [0, 0, 2],
        [-100, 0, 2],
        [0, np.inf],
    ],
)
def test_invalid_fx_shocks(shocks):

    with pytest.raises(ValueError):

        MarketScenarioGenerator(
            fx_shocks=shocks
        )


@pytest.mark.parametrize(
    "column",
    [
        "product_id",
        "effective_at_local",
        "brent_usd_per_barrel",
        "usd_vnd_rate",
    ],
)
def test_missing_required_column(event, column):

    with pytest.raises(ValueError):

        MarketScenarioGenerator().generate(
            event.drop(columns=column)
        )


@pytest.mark.parametrize(
    "value",
    [0, -1, np.inf, -np.inf, "invalid"],
)
def test_invalid_market_value(event, value):

    event["brent_usd_per_barrel"] = (
        event["brent_usd_per_barrel"].astype(object)
    )

    event.loc[0, "brent_usd_per_barrel"] = value

    with pytest.raises(ValueError):

        MarketScenarioGenerator().generate(event)


def test_duplicate_event(event):

    duplicated = pd.concat(
        [event, event],
        ignore_index=True,
    )

    with pytest.raises(ValueError):

        MarketScenarioGenerator().generate(
            duplicated
        )


def test_empty_event(event):

    with pytest.raises(ValueError):

        MarketScenarioGenerator().generate(
            event.iloc[:0]
        )


def test_invalid_input_type():

    with pytest.raises(TypeError):

        MarketScenarioGenerator().generate([])


def test_deterministic_generation(event):

    generator = MarketScenarioGenerator()

    pd.testing.assert_frame_equal(
        generator.generate(event),
        generator.generate(event),
    )
