
"""Historical market alignment for PetroTwin M4 T30."""

from __future__ import annotations

import numpy as np
import pandas as pd


def align_market_to_origin(
    panel: pd.DataFrame,
    market: pd.DataFrame,
    fx_max_age_days: int = 7,
) -> pd.DataFrame:
    """Align market observations using a prior-day proxy."""

    result = panel.copy().reset_index(drop=True)

    result["effective_at_local"] = pd.to_datetime(
        result["effective_at_local"],
        utc=True,
        errors="raise",
    ).dt.tz_convert("Asia/Ho_Chi_Minh")

    result["forecast_origin_local"] = (
        result["effective_at_local"]
        - pd.Timedelta(seconds=1)
    )

    origin_dates = (
        result["forecast_origin_local"]
        .dt.tz_localize(None)
        .dt.normalize()
    )

    if origin_dates.isna().any():
        raise ValueError("Missing forecast origin.")

    market = market.copy()

    market["observation_date"] = pd.to_datetime(
        market["observation_date"],
        errors="raise",
    ).dt.normalize()

    market["value"] = pd.to_numeric(
        market["value"],
        errors="coerce",
    )

    market = market[
        market["observation_date"].notna()
        & np.isfinite(market["value"])
        & (market["value"] > 0)
    ].copy()

    specifications = [
        (
            "brent_dated_usd_bbl",
            "brent_usd_per_barrel",
            "brent",
        ),
        (
            "usd_vnd_sbv_reference",
            "usd_vnd_rate",
            "fx",
        ),
    ]

    for series_id, value_col, prefix in specifications:

        observations = market.loc[
            market["series_id"] == series_id
        ].copy()

        if observations.empty:
            raise ValueError(
                f"No market observations for {series_id}"
            )

        if observations.duplicated(
            "observation_date"
        ).any():
            raise ValueError(
                f"Duplicate market dates for {series_id}"
            )

        observations = observations.sort_values(
            "observation_date"
        )

        date_col = f"{prefix}_observation_date"
        age_col = f"{prefix}_age_days"

        rename_map = {
            "observation_date": date_col,
            "value": value_col,
            "source_id": f"{prefix}_source_id",
            "snapshot_id": f"{prefix}_snapshot_id",
            "unit_code": f"{value_col}_unit",
        }

        available_columns = [
            col for col in rename_map
            if col in observations.columns
        ]

        right = observations[
            available_columns
        ].rename(columns=rename_map)

        left = pd.DataFrame({
            "_row_id": np.arange(len(result)),
            "_origin_date": origin_dates,
        }).sort_values("_origin_date")

        matched = pd.merge_asof(
            left,
            right,
            left_on="_origin_date",
            right_on=date_col,
            direction="backward",
            allow_exact_matches=False,
        )

        matched = matched.sort_values(
            "_row_id"
        ).reset_index(drop=True)

        age = (
            matched["_origin_date"]
            - matched[date_col]
        ).dt.days

        if prefix == "fx":
            matched.loc[
                age > fx_max_age_days,
                value_col,
            ] = np.nan

        for column in right.columns:
            result[column] = matched[column]

        result[age_col] = age

        invalid = (
            result[date_col].notna()
            & (result[date_col] >= origin_dates)
        )

        if invalid.any():
            raise ValueError(
                f"Market alignment failed: {date_col}"
            )

    return result
