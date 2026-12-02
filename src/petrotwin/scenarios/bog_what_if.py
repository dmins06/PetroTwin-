
"""BOG what-if scenarios for PetroTwin T34."""

from __future__ import annotations

import numpy as np
import pandas as pd


class BOGWhatIfEngine:
    """Apply illustrative BOG assumptions to market forecasts."""

    REQUIRED_COLUMNS = {
        "product_id",
        "effective_at_local",
        "forecast_origin_local",
        "unit_code",
        "model_name",
        "model_version",
        "scenario_id",
        "y_pred",
        "baseline_y_pred",
        "used_fallback",
        "sensitivity_valid",
    }

    KEY_COLUMNS = [
        "model_name",
        "model_version",
        "product_id",
        "effective_at_local",
        "scenario_id",
    ]

    def __init__(self, estimator):

        if not getattr(estimator, "is_fitted_", False):
            raise RuntimeError(
                "BOGWhatIfEngine requires a fitted estimator."
            )

        self.estimator = estimator

    def _validate_predictions(self, predictions):

        if not isinstance(predictions, pd.DataFrame):
            raise TypeError(
                "Predictions must be a pandas DataFrame."
            )

        missing = self.REQUIRED_COLUMNS.difference(
            predictions.columns
        )

        if missing:
            raise ValueError(
                f"Missing prediction columns: {sorted(missing)}"
            )

        if predictions.empty:
            raise ValueError("Empty market predictions.")

        data = predictions.copy(deep=True)

        if data[self.KEY_COLUMNS].isna().any().any():
            raise ValueError("Missing scenario keys.")

        if data.duplicated(self.KEY_COLUMNS).any():
            raise ValueError("Duplicate market scenario keys.")

        if data["unit_code"].isna().any():
            raise ValueError("Missing price unit.")

        times = pd.to_datetime(
            data["effective_at_local"],
            utc=True,
            errors="raise",
        ).dt.tz_convert("Asia/Ho_Chi_Minh")

        origins = pd.to_datetime(
            data["forecast_origin_local"],
            utc=True,
            errors="raise",
        ).dt.tz_convert("Asia/Ho_Chi_Minh")

        if times.isna().any() or origins.isna().any():
            raise ValueError("Missing event time or origin.")

        if times.dt.year.ge(2026).any():
            raise ValueError(
                "Independent final test is locked."
            )

        if not origins.eq(
            times - pd.Timedelta(seconds=1)
        ).all():
            raise ValueError("Invalid forecast origin.")

        train_end = pd.to_datetime(
            self.estimator.train_end_,
            utc=True,
        )

        if origins.lt(train_end).any():
            raise ValueError(
                "Forecast origin precedes BOG training cutoff."
            )

        for column in ["y_pred", "baseline_y_pred"]:

            values = pd.to_numeric(
                data[column],
                errors="raise",
            )

            if (
                not np.isfinite(values).all()
                or not values.gt(0).all()
            ):
                raise ValueError(
                    f"Invalid reference price: {column}"
                )

            data[column] = values.astype(float)

        for column in [
            "used_fallback",
            "sensitivity_valid",
        ]:
            if not pd.api.types.is_bool_dtype(data[column]):
                raise ValueError(
                    f"Expected boolean column: {column}"
                )

            if data[column].isna().any():
                raise ValueError(
                    f"Missing boolean status: {column}"
                )

        data["effective_at_local"] = times
        data["forecast_origin_local"] = origins

        return data

    def run(self, predictions):
        """Create no-spend and spend scenarios.

        The retail forecast is an illustrative reference,
        not a verified pre-BOG price.

        No BOG probability is inferred or fabricated.
        """

        data = self._validate_predictions(predictions)

        rows = []

        amount_cache = {}

        for record in data.to_dict("records"):

            product = str(record["product_id"])
            unit = str(record["unit_code"])

            reference_price = float(record["y_pred"])

            baseline_price = float(
                record["baseline_y_pred"]
            )

            key = (product, unit)

            if key not in amount_cache:
                amount_cache[key] = (
                    self.estimator.get_amount(
                        product,
                        unit,
                    )
                )

            info = amount_cache[key]

            amount = info["assumed_bog_amount"]

            samples = int(
                info["positive_training_samples"]
            )

            if amount is not None:
                amount = float(amount)

                if not np.isfinite(amount) or amount <= 0:
                    raise ValueError(
                        "Invalid assumed BOG amount."
                    )

            common = {
                **record,
                "market_scenario_id": record["scenario_id"],
                "reference_price": reference_price,
                "historical_median_bog_amount": amount,
                "positive_training_samples": samples,
                "price_reference": (
                    "post_adjustment_retail_forecast"
                ),
                "scenario_assumption": (
                    "explicit_reference_as_no_bog_proxy"
                ),
                "scenario_model_version": (
                    "bog-scenario-median-v1"
                ),
                "pre_bog_formula_verified": False,
                "probability_estimated": False,
                "causal_interpretation": False,
                "point_in_time_verified": False,
                "production_ready": False,
                "scenario_only": True,
            }

            # Scenario 1: no spending.
            no_spend = {
                **common,
                "bog_action": "NO_SPEND",
                "combined_scenario_id": (
                    f"{record['scenario_id']}__bog_no_spend"
                ),
                "assumed_bog_amount": 0.0,
                "bog_adjusted_price": reference_price,
                "bog_delta": 0.0,
                "bog_scenario_available": True,
                "bog_scenario_status": (
                    "illustrative_assumption_only"
                ),
            }

            rows.append(no_spend)

            # Scenario 2: illustrative spending.
            adjusted_price = np.nan
            bog_delta = np.nan
            available = False

            if amount is None:

                status = (
                    "insufficient_spending_history"
                )

            elif reference_price - amount <= 0:

                status = (
                    "invalid_non_positive_scenario"
                )

            else:

                adjusted_price = (
                    reference_price - amount
                )

                bog_delta = (
                    adjusted_price - reference_price
                )

                available = True

                status = (
                    "illustrative_assumption_only"
                )

            spend = {
                **common,
                "bog_action": "SPEND",
                "combined_scenario_id": (
                    f"{record['scenario_id']}__bog_spend"
                ),
                "assumed_bog_amount": amount,
                "bog_adjusted_price": adjusted_price,
                "bog_delta": bog_delta,
                "bog_scenario_available": available,
                "bog_scenario_status": status,
            }

            rows.append(spend)

        result = pd.DataFrame(rows)

        result["combined_price_delta"] = (
            result["bog_adjusted_price"]
            - result["baseline_y_pred"]
        )

        result["combined_price_delta_pct"] = (
            result["combined_price_delta"]
            / result["baseline_y_pred"]
            * 100.0
        )

        result["combined_sensitivity_valid"] = (
            result["sensitivity_valid"]
            & result["bog_scenario_available"]
        )

        if len(result) != len(data) * 2:
            raise RuntimeError(
                "Unexpected BOG scenario count."
            )

        if result.duplicated(
            [*self.KEY_COLUMNS, "bog_action"]
        ).any():
            raise RuntimeError(
                "Duplicate combined scenario keys."
            )

        available = result["bog_scenario_available"]

        valid_prices = result.loc[
            available,
            "bog_adjusted_price",
        ]

        if (
            not np.isfinite(valid_prices).all()
            or not valid_prices.gt(0).all()
        ):
            raise RuntimeError(
                "Invalid available scenario price."
            )

        if result.loc[
            ~available,
            "bog_adjusted_price",
        ].notna().any():
            raise RuntimeError(
                "Unavailable scenario must not have a price."
            )

        return result.reset_index(drop=True)

    def run_calibration_grid(
        self,
        predictions: pd.DataFrame,
        *,
        spend_levels: tuple[float, ...] = (0.0, 150.0, 300.0, 500.0, 700.0),
        contribute_levels: tuple[float, ...] = (300.0,),
        max_allowed_amount: float = 2000.0,
    ) -> pd.DataFrame:
        """Evaluate Scenario 2 across a configurable grid of hypothetical BOG spend/contribute levels.

        Strictly separates hypothetical assumptions from empirical medians, validates bounds,
        rejects non-positive resulting prices, and preserves non-causal/scenario-only metadata.
        """
        data = self._validate_predictions(predictions)

        for lvl in spend_levels:
            if not np.isfinite(lvl) or lvl < 0.0 or lvl > max_allowed_amount:
                raise ValueError(
                    f"Invalid BOG spend level {lvl}: must be in [0, {max_allowed_amount}]."
                )
        for lvl in contribute_levels:
            if not np.isfinite(lvl) or lvl <= 0.0 or lvl > max_allowed_amount:
                raise ValueError(
                    f"Invalid BOG contribute level {lvl}: must be in (0, {max_allowed_amount}]."
                )

        grid_specs: list[tuple[str, float, float]] = [
            ("NO_SPEND" if amt == 0.0 else "SPEND", float(amt), -float(amt))
            for amt in spend_levels
        ] + [
            ("CONTRIBUTE", float(amt), float(amt))
            for amt in contribute_levels
        ]

        rows = []
        for record in data.to_dict("records"):
            ref_price = float(record["y_pred"])
            base_price = float(record["baseline_y_pred"])
            for action, amount, signed_delta in grid_specs:
                adj_price = ref_price + signed_delta
                valid = np.isfinite(adj_price) and adj_price > 0.0
                rows.append(
                    {
                        **record,
                        "market_scenario_id": record["scenario_id"],
                        "reference_price": ref_price,
                        "bog_action": action,
                        "calibration_level_id": f"{action.lower()}_{int(round(amount))}_vnd",
                        "assumed_bog_amount": amount,
                        "bog_delta": signed_delta if valid else np.nan,
                        "bog_adjusted_price": adj_price if valid else np.nan,
                        "combined_price_delta": (adj_price - base_price) if valid else np.nan,
                        "bog_scenario_available": bool(valid),
                        "bog_scenario_status": (
                            "hypothetical_calibration_grid"
                            if valid
                            else "invalid_non_positive_scenario"
                        ),
                        "probability_reestimated": False,
                        "causal_interpretation": False,
                        "scenario_only": True,
                        "production_ready": False,
                    }
                )
        return pd.DataFrame(rows)
