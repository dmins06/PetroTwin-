
"""Scenario comparison and sensitivity analysis for T34."""

from __future__ import annotations

import numpy as np
import pandas as pd


BASELINE_SCENARIO = "brent_+0_fx_+0"

CONTEXT_COLUMNS = [
    "mode",
    "fold_id",
]

MARKET_GROUP_COLUMNS = [
    "model_name",
    "model_version",
    "product_id",
    "unit_code",
    "scenario_id",
    "brent_change_pct",
    "usd_vnd_change_pct",
]


def _validate_columns(data, required):

    if not isinstance(data, pd.DataFrame):
        raise TypeError("Expected pandas DataFrame.")

    if data.empty:
        raise ValueError("Scenario data cannot be empty.")

    missing = set(required).difference(data.columns)

    if missing:
        raise ValueError(
            f"Missing columns: {sorted(missing)}"
        )


def _validate_boolean(data, column):

    if not pd.api.types.is_bool_dtype(data[column]):
        raise ValueError(
            f"Expected boolean column: {column}"
        )

    if data[column].isna().any():
        raise ValueError(
            f"Missing boolean status: {column}"
        )


def _validate_market(data):

    required = [
        *MARKET_GROUP_COLUMNS,
        "effective_at_local",
        "forecast_origin_local",
        "y_pred",
        "baseline_y_pred",
        "price_delta",
        "price_delta_pct",
        "used_fallback",
        "baseline_used_fallback",
        "sensitivity_valid",
        "brent_shock_unavailable",
        "fx_shock_unavailable",
    ]

    _validate_columns(data, required)

    result = data.copy(deep=True)

    for column in [
        "used_fallback",
        "baseline_used_fallback",
        "sensitivity_valid",
        "brent_shock_unavailable",
        "fx_shock_unavailable",
    ]:
        _validate_boolean(result, column)

    for column in [
        "y_pred",
        "baseline_y_pred",
        "price_delta",
        "price_delta_pct",
        "brent_change_pct",
        "usd_vnd_change_pct",
    ]:

        result[column] = pd.to_numeric(
            result[column],
            errors="raise",
        )

        if not np.isfinite(result[column]).all():
            raise ValueError(
                f"Non-finite values: {column}"
            )

    if (
        not result["y_pred"].gt(0).all()
        or not result["baseline_y_pred"].gt(0).all()
    ):
        raise ValueError("Invalid forecast price.")

    if not np.allclose(
        result["price_delta"],
        result["y_pred"] - result["baseline_y_pred"],
        rtol=0,
        atol=1e-8,
    ):
        raise ValueError("Invalid price delta.")

    if not np.allclose(
        result["price_delta_pct"],
        result["price_delta"]
        / result["baseline_y_pred"] * 100,
        rtol=0,
        atol=1e-8,
    ):
        raise ValueError("Invalid percentage delta.")

    expected_valid = (
        ~result["used_fallback"]
        & ~result["baseline_used_fallback"]
        & ~result["brent_shock_unavailable"]
        & ~result["fx_shock_unavailable"]
    )

    if not result["sensitivity_valid"].eq(
        expected_valid
    ).all():
        raise ValueError("Invalid sensitivity status.")

    result["effective_at_local"] = pd.to_datetime(
        result["effective_at_local"],
        utc=True,
        errors="raise",
    ).dt.tz_convert("Asia/Ho_Chi_Minh")

    result["forecast_origin_local"] = pd.to_datetime(
        result["forecast_origin_local"],
        utc=True,
        errors="raise",
    ).dt.tz_convert("Asia/Ho_Chi_Minh")

    if result["effective_at_local"].dt.year.ge(2026).any():
        raise ValueError("Independent final test is locked.")

    if not result["forecast_origin_local"].eq(
        result["effective_at_local"]
        - pd.Timedelta(seconds=1)
    ).all():
        raise ValueError("Invalid forecast origin.")

    keys = [
        *[
            column
            for column in CONTEXT_COLUMNS
            if column in result.columns
        ],
        "model_name",
        "model_version",
        "product_id",
        "effective_at_local",
        "scenario_id",
    ]

    if result[keys].isna().any().any():
        raise ValueError("Missing scenario keys.")

    if result.duplicated(keys).any():
        raise ValueError("Duplicate scenario keys.")

    baseline = result["scenario_id"].eq(
        BASELINE_SCENARIO
    )

    expected_baseline = (
        result["brent_change_pct"].eq(0)
        & result["usd_vnd_change_pct"].eq(0)
    )

    if not baseline.eq(expected_baseline).all():
        raise ValueError("Invalid baseline identifier.")

    baseline_keys = [
        column
        for column in keys
        if column != "scenario_id"
    ]

    reference = result.loc[
        baseline,
        [
            *baseline_keys,
            "y_pred",
            "used_fallback",
            "unit_code",
        ],
    ].rename(
        columns={
            "y_pred": "_reference_price",
            "used_fallback": "_reference_fallback",
            "unit_code": "_reference_unit",
        }
    )

    matched = result.merge(
        reference,
        on=baseline_keys,
        how="left",
        validate="many_to_one",
    )

    if matched["_reference_price"].isna().any():
        raise ValueError("Missing baseline prediction.")

    if not np.allclose(
        matched["baseline_y_pred"],
        matched["_reference_price"],
        rtol=0,
        atol=1e-8,
    ):
        raise ValueError("Baseline price mismatch.")

    if not matched["baseline_used_fallback"].eq(
        matched["_reference_fallback"]
    ).all():
        raise ValueError("Baseline fallback mismatch.")

    if not matched["unit_code"].eq(
        matched["_reference_unit"]
    ).all():
        raise ValueError("Baseline unit mismatch.")

    return result


def classify_scenario(brent_change, fx_change):
    """Identify baseline, individual and combined shocks."""

    if brent_change == 0 and fx_change == 0:
        return "baseline"

    if brent_change != 0 and fx_change == 0:
        return "brent_only"

    if brent_change == 0 and fx_change != 0:
        return "fx_only"

    return "combined_market"


def _summarize_deltas(
    group,
    valid_column,
    delta_column,
    percentage_column,
):

    valid = group.loc[group[valid_column]]

    total = len(group)
    valid_n = len(valid)

    summary = {
        "total_n": total,
        "valid_n": valid_n,
        "excluded_n": total - valid_n,
        "coverage_pct": valid_n / total * 100,
        "mean_price_delta": np.nan,
        "median_price_delta": np.nan,
        "mean_absolute_price_delta": np.nan,
        "mean_price_delta_pct": np.nan,
        "mean_absolute_price_delta_pct": np.nan,
        "min_price_delta": np.nan,
        "max_price_delta": np.nan,
        "positive_n": 0,
        "negative_n": 0,
        "zero_n": 0,
    }

    if valid_n == 0:
        return summary

    delta = valid[delta_column]
    pct = valid[percentage_column]

    summary.update({
        "mean_price_delta": float(delta.mean()),
        "median_price_delta": float(delta.median()),
        "mean_absolute_price_delta": float(
            delta.abs().mean()
        ),
        "mean_price_delta_pct": float(pct.mean()),
        "mean_absolute_price_delta_pct": float(
            pct.abs().mean()
        ),
        "min_price_delta": float(delta.min()),
        "max_price_delta": float(delta.max()),
        "positive_n": int(delta.gt(0).sum()),
        "negative_n": int(delta.lt(0).sum()),
        "zero_n": int(delta.eq(0).sum()),
    })

    return summary


def summarize_market_scenarios(
    predictions,
    by_fold=False,
):
    """Summarize valid market sensitivity by product."""

    data = _validate_market(predictions)

    group_columns = []

    if "mode" in data.columns:
        group_columns.append("mode")

    if by_fold:

        if "fold_id" not in data.columns:
            raise ValueError(
                "fold_id required for fold summary."
            )

        group_columns.append("fold_id")

    group_columns.extend(MARKET_GROUP_COLUMNS)

    rows = []

    for keys, group in data.groupby(
        group_columns,
        sort=True,
        dropna=False,
    ):

        row = dict(zip(group_columns, keys))

        row["scenario_type"] = classify_scenario(
            row["brent_change_pct"],
            row["usd_vnd_change_pct"],
        )

        row.update(
            _summarize_deltas(
                group,
                valid_column="sensitivity_valid",
                delta_column="price_delta",
                percentage_column="price_delta_pct",
            )
        )

        row["fallback_n"] = int(
            group["used_fallback"].sum()
        )

        row["baseline_fallback_n"] = int(
            group["baseline_used_fallback"].sum()
        )

        row["unavailable_shock_n"] = int(
            (
                group["brent_shock_unavailable"]
                | group["fx_shock_unavailable"]
            ).sum()
        )

        row["causal_interpretation"] = False
        row["production_ready"] = False

        rows.append(row)

    return pd.DataFrame(rows)


def compare_model_sensitivity(
    predictions,
    primary_model="xgboost_tuned",
    backup_model="sarimax_tuned",
):
    """Compare model responses on identical scenario keys."""

    data = _validate_market(predictions)

    if primary_model == backup_model:
        raise ValueError("Models must be different.")

    keys = [
        *[
            column
            for column in CONTEXT_COLUMNS
            if column in data.columns
        ],
        "product_id",
        "effective_at_local",
        "forecast_origin_local",
        "unit_code",
        "scenario_id",
        "brent_change_pct",
        "usd_vnd_change_pct",
    ]

    values = [
        "model_version",
        "y_pred",
        "baseline_y_pred",
        "price_delta",
        "price_delta_pct",
        "sensitivity_valid",
        "used_fallback",
    ]

    primary = data.loc[
        data["model_name"].eq(primary_model),
        [*keys, *values],
    ]

    backup = data.loc[
        data["model_name"].eq(backup_model),
        [*keys, *values],
    ]

    if primary.empty or backup.empty:
        raise ValueError("Missing model predictions.")

    result = primary.merge(
        backup,
        on=keys,
        how="outer",
        suffixes=("_primary", "_backup"),
        validate="one_to_one",
        indicator=True,
    )

    if not result["_merge"].eq("both").all():
        raise ValueError(
            "Primary and backup scenario keys differ."
        )

    result = result.drop(columns="_merge")

    result["primary_model"] = primary_model
    result["backup_model"] = backup_model

    result["comparison_valid"] = (
        result["sensitivity_valid_primary"]
        & result["sensitivity_valid_backup"]
    )

    valid = result["comparison_valid"]

    result["prediction_gap"] = (
        result["y_pred_primary"]
        - result["y_pred_backup"]
    )

    result["sensitivity_gap"] = (
        result["price_delta_primary"]
        - result["price_delta_backup"]
    ).where(valid)

    result["absolute_sensitivity_gap"] = (
        result["sensitivity_gap"].abs()
    )

    result["direction_agreement"] = (
        np.sign(result["price_delta_primary"])
        .eq(np.sign(result["price_delta_backup"]))
        .astype("boolean")
        .where(valid)
    )

    result["causal_interpretation"] = False
    result["production_ready"] = False

    return result.reset_index(drop=True)


def calculate_market_interactions(predictions):
    """Calculate combined shock interaction relative to baseline."""

    data = _validate_market(predictions)

    keys = [
        *[
            column
            for column in CONTEXT_COLUMNS
            if column in data.columns
        ],
        "model_name",
        "model_version",
        "product_id",
        "effective_at_local",
        "forecast_origin_local",
        "unit_code",
    ]

    brent_only = data.loc[
        data["brent_change_pct"].ne(0)
        & data["usd_vnd_change_pct"].eq(0),
        [
            *keys,
            "brent_change_pct",
            "price_delta",
            "sensitivity_valid",
        ],
    ].rename(
        columns={
            "price_delta": "brent_only_delta",
            "sensitivity_valid": "brent_only_valid",
        }
    )

    fx_only = data.loc[
        data["brent_change_pct"].eq(0)
        & data["usd_vnd_change_pct"].ne(0),
        [
            *keys,
            "usd_vnd_change_pct",
            "price_delta",
            "sensitivity_valid",
        ],
    ].rename(
        columns={
            "price_delta": "fx_only_delta",
            "sensitivity_valid": "fx_only_valid",
        }
    )

    combined = data.loc[
        data["brent_change_pct"].ne(0)
        & data["usd_vnd_change_pct"].ne(0)
    ].copy()

    if combined.empty:
        raise ValueError("No combined market scenarios.")

    result = combined.merge(
        brent_only,
        on=[*keys, "brent_change_pct"],
        how="left",
        validate="many_to_one",
    )

    result = result.merge(
        fx_only,
        on=[*keys, "usd_vnd_change_pct"],
        how="left",
        validate="many_to_one",
    )

    if result[
        ["brent_only_delta", "fx_only_delta"]
    ].isna().any().any():
        raise ValueError(
            "Missing individual market scenarios."
        )

    result["interaction_valid"] = (
        result["sensitivity_valid"]
        & result["brent_only_valid"]
        & result["fx_only_valid"]
    )

    result["interaction_delta"] = (
        result["price_delta"]
        - result["brent_only_delta"]
        - result["fx_only_delta"]
    ).where(result["interaction_valid"])

    result["causal_interpretation"] = False
    result["production_ready"] = False

    return result.reset_index(drop=True)


def summarize_bog_scenarios(predictions):
    """Summarize illustrative combined market and BOG results."""

    required = [
        *MARKET_GROUP_COLUMNS,
        "effective_at_local",
        "bog_action",
        "bog_adjusted_price",
        "bog_delta",
        "combined_price_delta",
        "combined_price_delta_pct",
        "bog_scenario_available",
        "combined_sensitivity_valid",
        "sensitivity_valid",
        "pre_bog_formula_verified",
    ]

    _validate_columns(predictions, required)

    data = predictions.copy(deep=True)

    for column in [
        "bog_scenario_available",
        "combined_sensitivity_valid",
        "sensitivity_valid",
        "pre_bog_formula_verified",
    ]:
        _validate_boolean(data, column)

    if data["pre_bog_formula_verified"].any():
        raise ValueError(
            "T34 BOG formula is not verified."
        )

    if not data["bog_action"].isin(
        ["NO_SPEND", "SPEND"]
    ).all():
        raise ValueError("Invalid BOG action.")

    expected_valid = (
        data["sensitivity_valid"]
        & data["bog_scenario_available"]
    )

    if not data["combined_sensitivity_valid"].eq(
        expected_valid
    ).all():
        raise ValueError("Invalid combined status.")

    available = data["bog_scenario_available"]

    if data.loc[
        ~available,
        "bog_adjusted_price",
    ].notna().any():
        raise ValueError(
            "Unavailable BOG scenario contains a price."
        )

    for column in [
        "bog_adjusted_price",
        "bog_delta",
        "combined_price_delta",
        "combined_price_delta_pct",
    ]:

        values = pd.to_numeric(
            data.loc[available, column],
            errors="raise",
        )

        if not np.isfinite(values).all():
            raise ValueError(
                f"Invalid available values: {column}"
            )

    if not data.loc[
        available,
        "bog_adjusted_price",
    ].gt(0).all():
        raise ValueError("Invalid BOG price.")

    group_columns = []

    if "mode" in data.columns:
        group_columns.append("mode")

    group_columns.extend([
        *MARKET_GROUP_COLUMNS,
        "bog_action",
    ])

    rows = []

    for keys, group in data.groupby(
        group_columns,
        sort=True,
        dropna=False,
    ):

        row = dict(zip(group_columns, keys))

        row.update(
            _summarize_deltas(
                group,
                valid_column="combined_sensitivity_valid",
                delta_column="combined_price_delta",
                percentage_column="combined_price_delta_pct",
            )
        )

        row["bog_available_n"] = int(
            group["bog_scenario_available"].sum()
        )

        row["bog_unavailable_n"] = int(
            (~group["bog_scenario_available"]).sum()
        )

        valid = group.loc[
            group["combined_sensitivity_valid"]
        ]

        row["mean_bog_delta"] = (
            float(valid["bog_delta"].mean())
            if not valid.empty
            else np.nan
        )

        row["pre_bog_formula_verified"] = False
        row["causal_interpretation"] = False
        row["production_ready"] = False

        rows.append(row)

    return pd.DataFrame(rows)
