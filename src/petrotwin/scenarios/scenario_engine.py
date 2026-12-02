
"""One-step market what-if simulation for PetroTwin T34."""

from __future__ import annotations

import numpy as np
import pandas as pd

from petrotwin.scenarios.market_scenarios import (
    MarketScenarioGenerator,
)


KEY_COLUMNS = [
    "product_id",
    "effective_at_local",
]

MARKET_COLUMNS = [
    "brent_usd_per_barrel",
    "usd_vnd_rate",
]

MARKET_DATE_COLUMNS = [
    "brent_observation_date",
    "fx_observation_date",
]

INPUT_COLUMNS = [
    *KEY_COLUMNS,
    *MARKET_COLUMNS,
    *MARKET_DATE_COLUMNS,
]

BASELINE_SCENARIO = "brent_+0_fx_+0"


class ScenarioEngine:
    """Run independent one-step market scenarios."""

    def __init__(
        self,
        model,
        generator=None,
        model_name=None,
    ):
        if not getattr(model, "is_fitted_", False):
            raise RuntimeError(
                "ScenarioEngine requires a fitted model."
            )

        self.model = model

        self.generator = (
            generator
            if generator is not None
            else MarketScenarioGenerator()
        )

        self.model_name = (
            model_name
            if model_name is not None
            else model.model_name
        )

        self.model_version = model.model_version

    @staticmethod
    def _prepare_event(data):
        if not isinstance(data, pd.DataFrame):
            raise TypeError(
                "Event must be a pandas DataFrame."
            )

        required = {
            *INPUT_COLUMNS,
            "unit_code",
        }

        missing = required.difference(data.columns)

        if missing:
            raise ValueError(
                f"Missing event columns: {sorted(missing)}"
            )

        if data.empty:
            raise ValueError("Empty scenario event.")

        # Whitelist inputs: never forward current actual prices
        # or current BOG labels to the forecasting model.
        event = data[
            [*INPUT_COLUMNS, "unit_code"]
        ].copy(deep=True)

        event["effective_at_local"] = pd.to_datetime(
            event["effective_at_local"],
            utc=True,
            errors="raise",
        ).dt.tz_convert("Asia/Ho_Chi_Minh")

        if event[KEY_COLUMNS].isna().any().any():
            raise ValueError("Missing event keys.")

        if event["unit_code"].isna().any():
            raise ValueError("Missing price unit.")

        if event["product_id"].duplicated().any():
            raise ValueError(
                "Only one event per product is allowed."
            )

        if event["effective_at_local"].nunique() != 1:
            raise ValueError(
                "Scenarios require a single event timestamp."
            )

        if (
            event["effective_at_local"].dt.year >= 2026
        ).any():
            raise ValueError(
                "Independent final test is locked."
            )

        origin = (
            event["effective_at_local"]
            - pd.Timedelta(seconds=1)
        )

        origin_day = (
            origin.dt.tz_localize(None).dt.normalize()
        )

        for value_column, date_column in zip(
            MARKET_COLUMNS,
            MARKET_DATE_COLUMNS,
        ):
            values = pd.to_numeric(
                event[value_column],
                errors="raise",
            )

            dates = pd.to_datetime(
                event[date_column],
                errors="raise",
            )

            if dates.dt.tz is not None:
                dates = (
                    dates.dt.tz_convert("Asia/Ho_Chi_Minh")
                    .dt.tz_localize(None)
                )

            dates = dates.dt.normalize()

            observed = values.notna()

            if (
                observed
                & (
                    ~np.isfinite(values)
                    | values.le(0)
                )
            ).any():
                raise ValueError(
                    f"Invalid values: {value_column}"
                )

            if (observed & dates.isna()).any():
                raise ValueError(
                    f"Missing observation date: {date_column}"
                )

            if (
                dates.notna()
                & dates.ge(origin_day)
            ).any():
                raise ValueError(
                    f"Market observation violates origin: "
                    f"{date_column}"
                )

            event[value_column] = values.astype(float)

        return event.reset_index(drop=True)

    def _validate_history(self, event):
        histories = self.model.histories_

        if not histories:
            raise RuntimeError(
                "Model has no fitted history."
            )

        latest_history = max(
            pd.to_datetime(
                history["effective_at_local"],
                utc=True,
            ).max()
            for history in histories.values()
        )

        origin = (
            event["effective_at_local"].min()
            - pd.Timedelta(seconds=1)
        )

        if latest_history > origin:
            raise ValueError(
                "Scenario event overlaps model history."
            )

    def _predict_scenario(self, scenario):
        inputs = scenario[INPUT_COLUMNS].copy(deep=True)

        inputs["brent_usd_per_barrel"] = (
            scenario["scenario_brent_usd_per_barrel"]
            .to_numpy()
        )

        inputs["usd_vnd_rate"] = (
            scenario["scenario_usd_vnd_rate"]
            .to_numpy()
        )

        predictions = self.model.predict(inputs).copy()

        required = {
            *KEY_COLUMNS,
            "forecast_origin_local",
            "model_version",
            "horizon",
            "y_pred",
            "used_fallback",
        }

        missing = required.difference(
            predictions.columns
        )

        if missing:
            raise ValueError(
                f"Missing prediction columns: "
                f"{sorted(missing)}"
            )

        predictions["effective_at_local"] = pd.to_datetime(
            predictions["effective_at_local"],
            utc=True,
        ).dt.tz_convert("Asia/Ho_Chi_Minh")

        predictions["forecast_origin_local"] = pd.to_datetime(
            predictions["forecast_origin_local"],
            utc=True,
        ).dt.tz_convert("Asia/Ho_Chi_Minh")

        if len(predictions) != len(scenario):
            raise RuntimeError(
                "Unexpected scenario prediction count."
            )

        if predictions.duplicated(KEY_COLUMNS).any():
            raise ValueError(
                "Duplicate scenario prediction keys."
            )

        expected_keys = set(
            scenario[KEY_COLUMNS].itertuples(
                index=False,
                name=None,
            )
        )

        predicted_keys = set(
            predictions[KEY_COLUMNS].itertuples(
                index=False,
                name=None,
            )
        )

        if expected_keys != predicted_keys:
            raise ValueError(
                "Scenario prediction keys do not match."
            )

        expected_origins = (
            predictions["effective_at_local"]
            - pd.Timedelta(seconds=1)
        )

        if not predictions[
            "forecast_origin_local"
        ].eq(expected_origins).all():
            raise ValueError(
                "Forecast origin changed during simulation."
            )

        if not predictions["horizon"].eq(1).all():
            raise ValueError(
                "Unexpected forecast horizon."
            )

        if not predictions["model_version"].eq(
            self.model_version
        ).all():
            raise ValueError(
                "Model version changed during simulation."
            )

        prices = pd.to_numeric(
            predictions["y_pred"],
            errors="raise",
        )

        if (
            ~np.isfinite(prices)
            | prices.le(0)
        ).any():
            raise ValueError(
                "Invalid scenario prediction."
            )

        predictions["y_pred"] = prices

        if predictions["used_fallback"].isna().any():
            raise ValueError("Missing fallback status.")

        metadata_columns = [
            *KEY_COLUMNS,
            "unit_code",
            "scenario_id",
            "brent_change_pct",
            "usd_vnd_change_pct",
            *MARKET_COLUMNS,
            *MARKET_DATE_COLUMNS,
            "scenario_brent_usd_per_barrel",
            "scenario_usd_vnd_rate",
        ]

        result = predictions.merge(
            scenario[metadata_columns],
            on=KEY_COLUMNS,
            how="inner",
            validate="one_to_one",
        )

        result["model_name"] = self.model_name

        result["is_baseline"] = (
            result["scenario_id"].eq(BASELINE_SCENARIO)
        )

        result["scenario_only"] = True
        result["causal_interpretation"] = False
        result["point_in_time_verified"] = False
        result["production_ready"] = False

        origin_day = (
            result["forecast_origin_local"]
            .dt.tz_localize(None)
            .dt.normalize()
        )

        for market_column, date_column, shock_column, age_column in (
            (
                "brent_usd_per_barrel",
                "brent_observation_date",
                "brent_change_pct",
                "brent_age_days",
            ),
            (
                "usd_vnd_rate",
                "fx_observation_date",
                "usd_vnd_change_pct",
                "fx_age_days",
            ),
        ):
            dates = pd.to_datetime(
                result[date_column],
                errors="raise",
            )

            if dates.dt.tz is not None:
                dates = (
                    dates.dt.tz_convert("Asia/Ho_Chi_Minh")
                    .dt.tz_localize(None)
                )

            result[age_column] = (
                origin_day - dates.dt.normalize()
            ).dt.days

            unavailable = result[market_column].isna()

            if market_column == "usd_vnd_rate":
                unavailable = (
                    unavailable
                    | result[age_column].gt(
                        self.model.fx_max_age_days
                    )
                )

            flag = (
                "brent_shock_unavailable"
                if market_column == "brent_usd_per_barrel"
                else "fx_shock_unavailable"
            )

            result[flag] = (
                result[shock_column].ne(0)
                & unavailable
            )

        result["scenario_status"] = np.select(
            [
                result["used_fallback"].astype(bool),
                (
                    result["brent_shock_unavailable"]
                    | result["fx_shock_unavailable"]
                ),
            ],
            [
                "fallback_prediction",
                "market_shock_unavailable",
            ],
            default="hypothetical_model_prediction",
        )

        return result

    def run(self, data):
        """Predict all scenarios without fit or update."""

        event = self._prepare_event(data)

        self._validate_history(event)

        scenarios = self.generator.generate(event)

        frames = []

        for _, scenario in scenarios.groupby(
            "scenario_id",
            sort=False,
        ):
            predictions = self._predict_scenario(
                scenario
            )

            frames.append(predictions)

        result = pd.concat(
            frames,
            ignore_index=True,
        )

        expected_count = (
            len(event)
            * len(self.generator.scenario_names_)
        )

        if len(result) != expected_count:
            raise RuntimeError(
                "Unexpected total scenario count."
            )

        if result.duplicated(
            [*KEY_COLUMNS, "scenario_id"]
        ).any():
            raise ValueError(
                "Duplicate scenario result keys."
            )

        baseline = result.loc[
            result["is_baseline"],
            [*KEY_COLUMNS, "y_pred", "used_fallback"],
        ].rename(
            columns={
                "y_pred": "baseline_y_pred",
                "used_fallback": "baseline_used_fallback",
            }
        )

        if len(baseline) != len(event):
            raise RuntimeError(
                "Missing or duplicate baseline predictions."
            )

        result = result.merge(
            baseline,
            on=KEY_COLUMNS,
            how="left",
            validate="many_to_one",
        )

        result["price_delta"] = (
            result["y_pred"]
            - result["baseline_y_pred"]
        )

        result["price_delta_pct"] = (
            result["price_delta"]
            / result["baseline_y_pred"]
            * 100.0
        )

        result["sensitivity_valid"] = (
            ~result["used_fallback"].astype(bool)
            & ~result["baseline_used_fallback"].astype(bool)
            & ~result["brent_shock_unavailable"]
            & ~result["fx_shock_unavailable"]
        )

        if not result.loc[
            result["is_baseline"],
            "price_delta",
        ].eq(0).all():
            raise RuntimeError(
                "Baseline delta must be zero."
            )

        return result.reset_index(drop=True)
