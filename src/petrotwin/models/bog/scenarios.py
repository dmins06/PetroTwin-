
"""Illustrative BOG price scenarios under explicit assumptions."""

from pathlib import Path

import numpy as np
import pandas as pd
import yaml


DEFAULT_CONFIG = Path("configs/bog.yaml")


class BOGScenarioEstimator:
    """Estimate illustrative spending scenarios from training history."""

    def __init__(self, config_path=DEFAULT_CONFIG):
        with open(config_path, encoding="utf-8") as file:
            self.config = yaml.safe_load(file)

        self.scenario_config = self.config["scenarios"]

        self.min_positive_samples = int(
            self.scenario_config["min_positive_samples"]
        )

        if self.min_positive_samples < 1:
            raise ValueError(
                "min_positive_samples must be positive."
            )

        self.amounts_ = {}
        self.sample_counts_ = {}
        self.train_end_ = None
        self.is_fitted_ = False

    @staticmethod
    def _event_times(data):
        times = pd.to_datetime(
            data["effective_at_local"],
            utc=True,
            errors="raise",
        ).dt.tz_convert("Asia/Ho_Chi_Minh")

        if times.isna().any():
            raise ValueError("Missing event timestamps.")

        return times

    def fit(self, train):
        if self.is_fitted_:
            raise RuntimeError(
                "Create a new estimator for each fold."
            )

        required = {
            "product_id",
            "effective_at_local",
            "stabilization_fund_subsidy",
            "stabilization_fund_subsidy_amount",
            "stabilization_fund_subsidy_unit",
            "unit_code",
        }

        missing = required.difference(train.columns)

        if missing:
            raise ValueError(
                f"Missing columns: {sorted(missing)}"
            )

        if train.empty:
            raise ValueError("Empty training data.")

        data = train.copy()

        data["effective_at_local"] = self._event_times(
            data
        )

        if (data["effective_at_local"].dt.year >= 2026).any():
            raise ValueError("Final test is locked.")

        if data["product_id"].isna().any():
            raise ValueError("Missing product_id.")

        if data.duplicated([
            "product_id",
            "effective_at_local",
        ]).any():
            raise ValueError("Duplicate training event keys.")

        self.train_end_ = data[
            "effective_at_local"
        ].max()

        labels = pd.to_numeric(
            data["stabilization_fund_subsidy"],
            errors="raise",
        )

        amounts = pd.to_numeric(
            data["stabilization_fund_subsidy_amount"],
            errors="raise",
        )

        known = labels.notna()

        if not labels[known].isin([0, 1]).all():
            raise ValueError("Invalid BOG spending labels.")

        if not np.isfinite(amounts[known]).all():
            raise ValueError(
                "Verified labels require finite amounts."
            )

        if not amounts[labels.eq(0)].eq(0).all():
            raise ValueError(
                "NO_SPEND labels must have zero amount."
            )

        if not amounts[labels.eq(1)].gt(0).all():
            raise ValueError(
                "SPEND labels must have positive amounts."
            )

        positive = data.loc[
            labels.eq(1)
        ].copy()

        positive["_amount"] = amounts.loc[
            positive.index
        ]

        if positive[
            "stabilization_fund_subsidy_unit"
        ].isna().any():
            raise ValueError("Missing BOG amount unit.")

        if not positive[
            "unit_code"
        ].eq(
            positive["stabilization_fund_subsidy_unit"]
        ).all():
            raise ValueError(
                "BOG amount and retail price units differ."
            )

        for keys, group in positive.groupby(
            ["product_id", "unit_code"],
            sort=True,
        ):
            product_id, unit = keys

            key = (str(product_id), str(unit))

            count = len(group)

            self.sample_counts_[key] = count

            if count >= self.min_positive_samples:
                self.amounts_[key] = float(
                    group["_amount"].median()
                )

        self.is_fitted_ = True

        return self

    def get_amount(self, product_id, unit_code):
        if not self.is_fitted_:
            raise RuntimeError(
                "Scenario estimator is not fitted."
            )

        key = (
            str(product_id),
            str(unit_code),
        )

        return {
            "assumed_bog_amount": self.amounts_.get(key),
            "positive_training_samples": (
                self.sample_counts_.get(key, 0)
            ),
        }

    def predict(self, forecasts):
        if not self.is_fitted_:
            raise RuntimeError(
                "Scenario estimator is not fitted."
            )

        required = {
            "product_id",
            "effective_at_local",
            "forecast_origin_local",
            "unit_code",
            "y_pred",
            "p_spend",
        }

        missing = required.difference(
            forecasts.columns
        )

        if missing:
            raise ValueError(
                f"Missing forecast columns: {sorted(missing)}"
            )

        if forecasts.empty:
            raise ValueError("Empty forecast data.")

        data = forecasts.copy()

        times = self._event_times(data)

        origins = pd.to_datetime(
            data["forecast_origin_local"],
            utc=True,
            errors="raise",
        ).dt.tz_convert("Asia/Ho_Chi_Minh")

        if origins.isna().any():
            raise ValueError("Missing forecast origins.")

        if (origins >= times).any():
            raise ValueError(
                "Forecast origin must precede target event."
            )

        if (origins < self.train_end_).any():
            raise ValueError(
                "Forecast origin precedes training cutoff."
            )

        if data[["product_id", "unit_code"]].isna().any().any():
            raise ValueError(
                "Missing product or unit."
            )

        prices = pd.to_numeric(
            data["y_pred"],
            errors="raise",
        )

        probabilities = pd.to_numeric(
            data["p_spend"],
            errors="raise",
        )

        if (
            not np.isfinite(prices).all()
            or not prices.gt(0).all()
        ):
            raise ValueError(
                "Reference prices must be finite and positive."
            )

        if (
            not np.isfinite(probabilities).all()
            or not probabilities.between(0, 1).all()
        ):
            raise ValueError("Invalid SPEND probabilities.")

        data["effective_at_local"] = times
        data["forecast_origin_local"] = origins
        data["y_pred"] = prices
        data["p_spend"] = probabilities

        rows = []

        for row in data.itertuples(index=False):
            product = str(row.product_id)
            unit = str(row.unit_code)

            reference_price = float(row.y_pred)

            info = self.get_amount(product, unit)

            amount = info["assumed_bog_amount"]

            no_bog_price = reference_price
            with_bog_price = None
            scenario_delta = None

            status = "illustrative_assumption_only"

            if amount is None:
                status = "insufficient_spending_history"

            elif reference_price - amount <= 0:
                status = "invalid_non_positive_scenario"

            else:
                with_bog_price = (
                    reference_price - amount
                )

                scenario_delta = (
                    with_bog_price - no_bog_price
                )

            rows.append({
                "product_id": product,
                "effective_at_local": (
                    row.effective_at_local
                ),
                "forecast_origin_local": (
                    row.forecast_origin_local
                ),
                "unit_code": unit,
                "reference_price": reference_price,
                "p_spend": float(row.p_spend),
                "p_no_spend": 1.0 - float(row.p_spend),
                "assumed_bog_amount": amount,
                "positive_training_samples": (
                    info["positive_training_samples"]
                ),
                "no_bog_price": no_bog_price,
                "with_bog_price": with_bog_price,
                "scenario_delta": scenario_delta,
                "scenario_status": status,
                "price_reference": (
                    "post_adjustment_retail_forecast"
                ),
                "scenario_assumption": (
                    "explicit_reference_as_no_bog_proxy"
                ),
                "pre_bog_formula_verified": False,
                "causal_interpretation": False,
                "production_ready": False,
                "scenario_model_version": (
                    "bog-scenario-median-v1"
                ),
            })

        return pd.DataFrame(rows)
