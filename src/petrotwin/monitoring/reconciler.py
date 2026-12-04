"""T41 Forecast Reconciliation, Freshness Monitoring, and Drift Alerting."""

from __future__ import annotations

from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pandas as pd

from petrotwin.evaluation.metrics import compute_regression_metrics
from petrotwin.monitoring.forecast_log import ForecastLogStore
from petrotwin.monitoring.mlops import (
    DEFAULT_MLOPS_CONFIG,
    RetrainPolicyEvaluator,
    load_mlops_config,
)


def load_official_prices(processed_dir: str | Path = "data/processed") -> pd.DataFrame:
    """Load published official domestic fuel prices from the active processed run."""
    proc = Path(processed_dir)
    current_json = proc / "current.json"
    if current_json.exists():
        import json

        pointer = json.loads(current_json.read_text(encoding="utf-8"))
        run_dir = proc / pointer["path"]
    else:
        runs = sorted((proc / "runs").glob("*"))
        if not runs:
            raise FileNotFoundError(f"No processed runs found under {proc}")
        run_dir = runs[-1]

    panel_path = run_dir / "fuel_market_panel.csv"
    if not panel_path.exists():
        panel_path = run_dir / "fuel_price_observation.csv"
    if not panel_path.exists():
        raise FileNotFoundError(f"No price table found in {run_dir}")

    df = pd.read_csv(panel_path)
    df["effective_at_dt"] = pd.to_datetime(
        df["effective_at_local"], utc=True, errors="coerce"
    ).dt.tz_convert("Asia/Ho_Chi_Minh")
    df["price_value"] = pd.to_numeric(df["price_value"], errors="coerce")
    return df.dropna(subset=["product_id", "effective_at_dt", "price_value"]).sort_values(
        ["product_id", "effective_at_dt"]
    )


def _normalize_utc_series(series: pd.Series) -> pd.Series:
    """Parse or convert a timestamp series to UTC-aware Timestamps."""
    parsed = pd.to_datetime(series, errors="coerce")
    if getattr(parsed.dt, "tz", None) is None:
        return parsed.dt.tz_localize("UTC")
    return parsed.dt.tz_convert("UTC")


def _compute_grouped_metrics(
    reconciled: list[dict[str, Any]],
    key_fn: Any,
    *,
    sort_key: Any = None,
) -> dict[str, dict[str, Any]]:
    """Compute regression metrics grouped by `key_fn`, preserving unit consistency."""
    grouped: dict[str, list[dict[str, Any]]] = {}
    for row in reconciled:
        grouped.setdefault(str(key_fn(row)), []).append(row)

    results: dict[str, dict[str, Any]] = {}
    for group_key in sorted(grouped.keys(), key=sort_key):
        rows = grouped[group_key]
        units = {str(x.get("unit_code") or "VND/liter") for x in rows}
        group_unit = next(iter(units)) if len(units) == 1 else "mixed"
        results[group_key] = compute_regression_metrics(
            y_true=[x["actual_price"] for x in rows],
            y_pred=[x["scenario_no_bog"] for x in rows],
            y_prev=[x["latest_domestic_price"] for x in rows],
            unit=group_unit,
        )
    return results


def reconcile_forecasts_with_actuals(
    store: ForecastLogStore,
    actuals: pd.DataFrame,
    *,
    tolerance_hours: float = 48.0,
    config_path: str | Path = DEFAULT_MLOPS_CONFIG,
) -> dict[str, Any]:
    """Match pending intra-period forecasts to newly published official adjustment prices.

    Matching rule:
    - Same `product_id`.
    - Causal timestamp guard: official `effective_at_dt >= forecasted_at_utc` in UTC
      (an official price published before the forecast was issued is never matched).
    - Official `effective_at_local` within `[-tolerance_hours, +tolerance_hours]` of
      `target_effective_at_local`.
    - Idempotent update (`WHERE forecast_id = ? AND status = 'pending_actual'`), preserving
      all original forecast fields immutably.
    - Forecasts without a matching official price remain `pending_actual` and are NEVER
      included in MAE/RMSE/MAPE calculations.
    """
    pending = store.get_pending_forecasts()
    matched_count = 0
    rejected_non_causal_count = 0
    skipped_no_match_count = 0

    if actuals.empty:
        skipped_no_match_count = len(pending)
    elif pending:
        work_actuals = actuals.copy()
        if "effective_at_dt" not in work_actuals.columns:
            work_actuals["effective_at_dt"] = pd.to_datetime(
                work_actuals["effective_at_local"], utc=True, errors="coerce"
            )
        else:
            work_actuals["effective_at_dt"] = _normalize_utc_series(
                work_actuals["effective_at_dt"]
            )
        work_actuals["price_value"] = pd.to_numeric(work_actuals["price_value"], errors="coerce")
        work_actuals = work_actuals.dropna(
            subset=["product_id", "effective_at_dt", "price_value"]
        )

        by_product = {
            str(pid): grp.sort_values("effective_at_dt")
            for pid, grp in work_actuals.groupby("product_id")
        }

        for rec in pending:
            pid = str(rec["product_id"])
            prod_df = by_product.get(pid)
            if prod_df is None or prod_df.empty:
                skipped_no_match_count += 1
                continue

            forecasted_at_dt = pd.to_datetime(
                rec.get("forecasted_at_utc"), utc=True, errors="coerce"
            )
            target_dt = pd.to_datetime(
                rec["target_effective_at_local"], utc=True, errors="coerce"
            )
            if pd.isna(forecasted_at_dt) or pd.isna(target_dt):
                skipped_no_match_count += 1
                continue

            diffs_hours = (
                (prod_df["effective_at_dt"] - target_dt).abs().dt.total_seconds() / 3600.0
            )
            within = prod_df[diffs_hours <= tolerance_hours]
            if within.empty:
                skipped_no_match_count += 1
                continue

            # Causal filter: official effective timestamp in UTC must not precede forecast origin
            causal_within = within[within["effective_at_dt"] >= forecasted_at_dt]
            if causal_within.empty:
                rejected_non_causal_count += 1
                continue

            best_idx = diffs_hours.loc[causal_within.index].idxmin()
            matched_row = causal_within.loc[best_idx]
            actual_val = float(matched_row["price_value"])
            pred_val = float(rec["scenario_no_bog"])
            err = pred_val - actual_val
            abs_err = abs(err)
            sq_err = err**2
            pct_err = (abs_err / abs(actual_val) * 100.0) if actual_val != 0 else None

            updated = store.update_reconciliation(
                forecast_id=rec["forecast_id"],
                actual_price=actual_val,
                actual_effective_at_local=str(matched_row["effective_at_local"]),
                abs_error=round(abs_err, 4),
                squared_error=round(sq_err, 4),
                pct_error=round(pct_err, 4) if pct_err is not None else None,
            )
            if updated:
                matched_count += 1
            else:
                skipped_no_match_count += 1

    metrics = compute_live_monitoring_metrics(store, config_path=config_path)
    retrain = metrics["retrain_policy"]
    rec_id = store.log_reconciliation_run(
        matched_count=matched_count,
        total_reconciled_count=metrics["overall"]["valid_n"],
        mae=metrics["overall"]["mae"],
        rmse=metrics["overall"]["rmse"],
        mape=metrics["overall"]["mape"],
        directional_accuracy=metrics["overall"]["directional_accuracy"],
        retrain_recommended=bool(retrain["retrain_recommended"]),
        notes="; ".join(retrain["reasons"]),
    )
    return {
        "reconciliation_id": rec_id,
        "newly_matched_count": matched_count,
        "rejected_non_causal_count": rejected_non_causal_count,
        "skipped_no_match_count": skipped_no_match_count,
        "metrics": metrics,
    }


def compute_live_monitoring_metrics(
    store: ForecastLogStore,
    *,
    product_id: str | None = None,
    official_periods_since_train: int = 0,
    config_path: str | Path = DEFAULT_MLOPS_CONFIG,
) -> dict[str, Any]:
    """Compute live actual-vs-forecast metrics strictly on reconciled records."""
    reconciled = store.get_reconciled_forecasts(product_id=product_id)
    counts = store.count_summary()

    if reconciled:
        y_true = [r["actual_price"] for r in reconciled]
        y_pred = [r["scenario_no_bog"] for r in reconciled]
        y_prev = [r["latest_domestic_price"] for r in reconciled]
        overall = compute_regression_metrics(
            y_true=y_true, y_pred=y_pred, y_prev=y_prev, unit="VND/liter"
        )
    else:
        overall = compute_regression_metrics(y_true=[], y_pred=[], unit="VND/liter")

    by_product = _compute_grouped_metrics(reconciled, lambda r: r["product_id"])
    by_horizon = _compute_grouped_metrics(
        reconciled,
        lambda r: r.get("horizon", 1),
        sort_key=lambda k: (0, int(k)) if k.isdigit() else (1, k),
    )
    by_model_version = _compute_grouped_metrics(
        reconciled, lambda r: r.get("model_version", "unknown")
    )
    by_product_horizon_model = _compute_grouped_metrics(
        reconciled,
        lambda r: f"{r['product_id']}|h={r.get('horizon', 1)}|{r.get('model_version', 'unknown')}",
    )
    for combo_key, combo_metrics in by_product_horizon_model.items():
        pid_part, horizon_part, model_part = combo_key.split("|", 2)
        horizon_str = horizon_part.removeprefix("h=")
        combo_metrics["product_id"] = pid_part
        combo_metrics["horizon"] = int(horizon_str) if horizon_str.isdigit() else horizon_str
        combo_metrics["model_version"] = model_part

    recent_runs = store.list_pipeline_executions(limit=50)
    failed_runs = [r for r in recent_runs if r.get("status") == "failed"]
    last_failed = next(
        (r for r in failed_runs if r.get("error_message")),
        failed_runs[0] if failed_runs else None,
    )
    pipeline_health = {
        "total_runs": len(recent_runs),
        "failed_runs": len(failed_runs),
        "success_runs": sum(1 for r in recent_runs if r.get("status") == "success"),
        "skipped_runs": sum(1 for r in recent_runs if r.get("status") == "skipped"),
        "last_run_at_utc": recent_runs[0].get("started_at_utc") if recent_runs else None,
        "last_run_status": recent_runs[0].get("status") if recent_runs else None,
        "last_error": last_failed.get("error_message") if last_failed else None,
        "last_error_at_utc": last_failed.get("started_at_utc") if last_failed else None,
    }

    cfg = load_mlops_config(config_path)
    evaluator = RetrainPolicyEvaluator.from_config(cfg)
    retrain_decision = evaluator.evaluate(
        official_periods_since_train=official_periods_since_train,
        current_mae=overall["mae"],
        current_rmse=overall["rmse"],
        reconciled_count=overall["valid_n"],
    )

    alerts: list[dict[str, str]] = []
    if retrain_decision.retrain_recommended:
        alerts.append(
            {
                "severity": "warning",
                "code": "RETRAIN_RECOMMENDED",
                "message": " | ".join(retrain_decision.reasons),
            }
        )
    if counts["reconciled"] == 0 and counts["pending_actual"] > 0:
        alerts.append(
            {
                "severity": "info",
                "code": "AWAITING_ACTUALS",
                "message": (
                    f"{counts['pending_actual']} intra-period forecasts logged; "
                    "waiting for official MOIT price publication to compute live MAE/RMSE."
                ),
            }
        )

    return {
        "counts": counts,
        "overall": overall,
        "by_product": by_product,
        "by_horizon": by_horizon,
        "by_model_version": by_model_version,
        "by_product_horizon_model": by_product_horizon_model,
        "pipeline_health": pipeline_health,
        "retrain_policy": asdict(retrain_decision),
        "alerts": alerts,
    }


def compute_data_freshness(
    *,
    brent_csv: str | Path = "data/raw/brent_crude_prices.csv",
    fx_csv: str | Path = "data/raw/usd_vnd_rates.csv",
    domestic_csv: str | Path = "data/raw/data_price_petro.csv",
    brent_max_age_days: int = 5,
    fx_max_age_days: int = 5,
    domestic_max_age_days: int = 14,
    reference_now_utc: datetime | None = None,
    domestic_latest_override: datetime | str | None = None,
    use_domestic_override: bool = False,
) -> dict[str, Any]:
    """Inspect latest observation dates and staleness flags for all input sources."""
    now = reference_now_utc or datetime.now(UTC)
    sources = [
        ("brent", Path(brent_csv), brent_max_age_days),
        ("fx", Path(fx_csv), fx_max_age_days),
        ("domestic_fuel", Path(domestic_csv), domestic_max_age_days),
    ]
    report: dict[str, Any] = {"checked_at_utc": now.isoformat(), "sources": {}, "any_stale": False}

    for name, path, max_age in sources:
        if name == "domestic_fuel" and use_domestic_override:
            if domestic_latest_override is None:
                report["sources"][name] = {
                    "status": "empty",
                    "latest_date": None,
                    "age_days": None,
                    "max_age_days": max_age,
                    "stale": True,
                }
                report["any_stale"] = True
                continue

            if isinstance(domestic_latest_override, datetime):
                latest_dt = domestic_latest_override
            else:
                latest_dt = datetime.fromisoformat(str(domestic_latest_override).strip())
            latest_utc = (
                latest_dt.astimezone(UTC) if latest_dt.tzinfo is not None else latest_dt.replace(tzinfo=UTC)
            )
            age_days = round((now - latest_utc).total_seconds() / 86400.0, 2)
            stale = age_days > max_age
            report["sources"][name] = {
                "status": "stale" if stale else "fresh",
                "latest_date": latest_dt.strftime("%Y-%m-%d"),
                "age_days": age_days,
                "max_age_days": max_age,
                "stale": stale,
            }
            if stale:
                report["any_stale"] = True
            continue

        if not path.exists():
            report["sources"][name] = {
                "status": "missing",
                "latest_date": None,
                "age_days": None,
                "max_age_days": max_age,
                "stale": True,
            }
            report["any_stale"] = True
            continue

        df = pd.read_csv(path)
        date_col = next(
            (
                c
                for c in (
                    "observation_date",
                    "effective_at_local",
                    "date",
                    "Date",
                    "Ngay",
                    "timestamp",
                )
                if c in df.columns
            ),
            df.columns[0],
        )
        parsed = pd.to_datetime(df[date_col], utc=True, errors="coerce").dropna()
        if parsed.empty:
            report["sources"][name] = {
                "status": "empty",
                "latest_date": None,
                "age_days": None,
                "max_age_days": max_age,
                "stale": True,
            }
            report["any_stale"] = True
            continue

        latest = parsed.max()
        age_days = round((now - latest.to_pydatetime()).total_seconds() / 86400.0, 2)
        stale = age_days > max_age
        report["sources"][name] = {
            "status": "stale" if stale else "fresh",
            "latest_date": latest.strftime("%Y-%m-%d"),
            "age_days": age_days,
            "max_age_days": max_age,
            "stale": stale,
        }
        if stale:
            report["any_stale"] = True

    return report
