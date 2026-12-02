
"""Market scenario generation for PetroTwin T34."""

from __future__ import annotations

from itertools import product

import numpy as np
import pandas as pd


BRENT_COLUMN = "brent_usd_per_barrel"
FX_COLUMN = "usd_vnd_rate"

BRENT_AGE_COLUMN = "brent_age_days"
FX_AGE_COLUMN = "fx_age_days"

BRENT_DATE_COLUMN = "brent_observation_date"
FX_DATE_COLUMN = "fx_observation_date"

TIME_COLUMN = "effective_at_local"
PRODUCT_COLUMN = "product_id"

DEFAULT_BRENT_SHOCKS = (-15.0, 0.0, 15.0)
DEFAULT_FX_SHOCKS = (-2.0, 0.0, 2.0)


class MarketScenarioGenerator:
    """Generate deterministic Brent and USD/VND scenarios."""

    def __init__(
        self,
        brent_shocks=DEFAULT_BRENT_SHOCKS,
        fx_shocks=DEFAULT_FX_SHOCKS,
    ):
        self.brent_shocks = tuple(brent_shocks)
        self.fx_shocks = tuple(fx_shocks)

        self._validate_shocks()

        self.scenario_names_ = tuple(
            f"brent_{brent:+g}_fx_{fx:+g}"
            for brent, fx in product(
                self.brent_shocks,
                self.fx_shocks,
            )
        )

    def _validate_shocks(self):
        for name, shocks in (
            ("Brent", self.brent_shocks),
            ("USD/VND", self.fx_shocks),
        ):
            if not shocks:
                raise ValueError(
                    f"{name} shocks cannot be empty."
                )

            if not all(
                np.isfinite(value)
                for value in shocks
            ):
                raise ValueError(
                    f"{name} shocks must be finite."
                )

            if len(set(shocks)) != len(shocks):
                raise ValueError(
                    f"{name} shocks must be unique."
                )

        if 0.0 not in self.brent_shocks:
            raise ValueError(
                "Brent shocks must contain baseline 0%."
            )

        if 0.0 not in self.fx_shocks:
            raise ValueError(
                "USD/VND shocks must contain baseline 0%."
            )

        if any(value <= -100 for value in self.brent_shocks):
            raise ValueError(
                "Brent shocks cannot be <= -100%."
            )

        if any(value <= -100 for value in self.fx_shocks):
            raise ValueError(
                "USD/VND shocks cannot be <= -100%."
            )

    @staticmethod
    def _validate_input(data: pd.DataFrame):
        if not isinstance(data, pd.DataFrame):
            raise TypeError(
                "Input must be a pandas DataFrame."
            )

        required = {
            PRODUCT_COLUMN,
            TIME_COLUMN,
            BRENT_COLUMN,
            FX_COLUMN,
        }

        missing = required - set(data.columns)

        if missing:
            raise ValueError(
                f"Missing required columns: {sorted(missing)}"
            )

        if data.empty:
            raise ValueError(
                "Input data cannot be empty."
            )

        if data.duplicated(
            [PRODUCT_COLUMN, TIME_COLUMN]
        ).any():
            raise ValueError(
                "Duplicate product and event timestamp."
            )

        for column in (BRENT_COLUMN, FX_COLUMN):
            values = pd.to_numeric(
                data[column],
                errors="coerce",
            )

            invalid = (
                data[column].notna()
                & (
                    values.isna()
                    | ~np.isfinite(values)
                    | (values <= 0)
                )
            )

            if invalid.any():
                raise ValueError(
                    f"Invalid market values in {column}."
                )

    def generate(
        self,
        data: pd.DataFrame,
    ) -> pd.DataFrame:
        """Return all market scenarios without mutating input."""

        self._validate_input(data)

        original = data.copy(deep=True)

        scenario_frames = []

        for brent_shock, fx_shock in product(
            self.brent_shocks,
            self.fx_shocks,
        ):
            scenario = original.copy(deep=True)

            scenario["brent_change_pct"] = brent_shock
            scenario["usd_vnd_change_pct"] = fx_shock

            scenario["scenario_id"] = (
                f"brent_{brent_shock:+g}_"
                f"fx_{fx_shock:+g}"
            )

            scenario["scenario_brent_usd_per_barrel"] = (
                scenario[BRENT_COLUMN]
                * (1 + brent_shock / 100)
            )

            scenario["scenario_usd_vnd_rate"] = (
                scenario[FX_COLUMN]
                * (1 + fx_shock / 100)
            )

            scenario_frames.append(scenario)

        result = pd.concat(
            scenario_frames,
            ignore_index=True,
        )

        if len(result) != len(original) * len(self.scenario_names_):
            raise RuntimeError(
                "Unexpected scenario row count."
            )

        return result.reset_index(drop=True)
