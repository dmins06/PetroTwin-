"""T42 Independent Metric Reconciliation (M5 independent audit of M3/M4 results).

Recomputes all regression and BOG classification/probability metrics directly from
saved OOF prediction CSVs using independent NumPy formulas (without calling M3's
metric functions), checks denominators, horizons, cutoffs, and leakage guards, and
reconciles against M4's reported tables in reports/t32 and reports/t32b.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

DEFAULT_TOLERANCE = 1e-4
LOCKED_TEST_CUTOFF = pd.Timestamp("2026-01-01 00:00:00+07:00")
PROB_CLIP_EPS = 1e-15


def _independent_price_metrics(df: pd.DataFrame) -> dict[str, Any]:
    """Pure NumPy independent calculation of MAE, RMSE, zero-safe MAPE, and Directional Accuracy."""
    yt = pd.to_numeric(df["y_true"], errors="coerce").to_numpy(dtype=float)
    yp = pd.to_numeric(df["y_pred"], errors="coerce").to_numpy(dtype=float)
    yprev = pd.to_numeric(df["y_prev"], errors="coerce").to_numpy(dtype=float)

    total_n = len(df)
    valid_mask = np.isfinite(yt) & np.isfinite(yp)
    valid_n = int(valid_mask.sum())
    invalid_count = total_n - valid_n

    if valid_n == 0:
        return {
            "total_n": total_n,
            "valid_n": 0,
            "invalid_count": invalid_count,
            "mae": None,
            "rmse": None,
            "mape": None,
            "mape_valid_n": 0,
            "directional_accuracy": None,
            "directional_valid_n": 0,
        }

    err = yp[valid_mask] - yt[valid_mask]
    mae = float(np.mean(np.abs(err)))
    rmse = float(np.sqrt(np.mean(err * err)))

    nz = yt[valid_mask] != 0.0
    mape_valid_n = int(nz.sum())
    mape = (
        float(np.mean(np.abs(err[nz] / yt[valid_mask][nz])) * 100.0)
        if mape_valid_n > 0
        else None
    )

    dir_mask = valid_mask & np.isfinite(yprev)
    dir_valid_n = int(dir_mask.sum())
    dir_acc = (
        float(
            np.mean(
                np.sign(yt[dir_mask] - yprev[dir_mask])
                == np.sign(yp[dir_mask] - yprev[dir_mask])
            )
            * 100.0
        )
        if dir_valid_n > 0
        else None
    )

    return {
        "total_n": total_n,
        "valid_n": valid_n,
        "invalid_count": invalid_count,
        "mae": round(mae, 4),
        "rmse": round(rmse, 4),
        "mape": round(mape, 4) if mape is not None else None,
        "mape_valid_n": mape_valid_n,
        "directional_accuracy": round(dir_acc, 4) if dir_acc is not None else None,
        "directional_valid_n": dir_valid_n,
    }


def _independent_bog_metrics(df: pd.DataFrame, threshold: float = 0.5) -> dict[str, Any]:
    """Pure NumPy independent calculation of BOG Accuracy, Brier Score, and Log-loss."""
    yt_raw = pd.to_numeric(df["y_true"], errors="coerce").to_numpy(dtype=float)
    prob_raw = pd.to_numeric(df["p_spend"], errors="coerce").to_numpy(dtype=float)

    total_n = len(df)
    valid_mask = np.isfinite(yt_raw) & np.isfinite(prob_raw)
    valid_n = int(valid_mask.sum())
    null_label_count = int(np.isnan(yt_raw).sum())

    if valid_n == 0:
        return {
            "total_n": total_n,
            "valid_n": 0,
            "null_label_count": null_label_count,
            "accuracy": None,
            "brier_score": None,
            "log_loss": None,
        }

    yt = yt_raw[valid_mask]
    p = np.clip(prob_raw[valid_mask], PROB_CLIP_EPS, 1.0 - PROB_CLIP_EPS)
    y_hat = (prob_raw[valid_mask] >= threshold).astype(float)

    accuracy = float(np.mean(y_hat == yt))
    brier = float(np.mean((prob_raw[valid_mask] - yt) ** 2))
    logloss = float(-np.mean(yt * np.log(p) + (1.0 - yt) * np.log(1.0 - p)))

    return {
        "total_n": total_n,
        "valid_n": valid_n,
        "null_label_count": null_label_count,
        "accuracy": round(accuracy, 4),
        "brier_score": round(brier, 4),
        "log_loss": round(logloss, 4),
    }


def _audit_integrity_checks(price_oof: pd.DataFrame) -> dict[str, Any]:
    """Verify horizon, temporal cutoff (2026 lock), and strict causality of forecast origin."""
    eff = pd.to_datetime(price_oof["effective_at_local"], utc=True, errors="raise").dt.tz_convert(
        "Asia/Ho_Chi_Minh"
    )
    orig = pd.to_datetime(
        price_oof["forecast_origin_local"], utc=True, errors="raise"
    ).dt.tz_convert("Asia/Ho_Chi_Minh")

    horizons = sorted(int(h) for h in price_oof["horizon"].dropna().unique())
    cutoff_violations = int((eff >= LOCKED_TEST_CUTOFF).sum())
    origin_violations = int((orig >= eff).sum())

    return {
        "row_count": len(price_oof),
        "unique_horizons": horizons,
        "horizon_ok": horizons == [1],
        "max_effective_at_local": str(eff.max()),
        "locked_test_cutoff": str(LOCKED_TEST_CUTOFF),
        "cutoff_violations": cutoff_violations,
        "cutoff_ok": cutoff_violations == 0,
        "origin_causality_violations": origin_violations,
        "origin_causality_ok": origin_violations == 0,
    }


def _diff_within_tol(a: float | None, b: float | None, tol: float) -> tuple[float | None, bool]:
    if a is None and b is None:
        return 0.0, True
    if a is None or b is None:
        return None, False
    diff = abs(float(a) - float(b))
    return round(diff, 6), diff <= tol


def reconcile_price_metrics(
    oof_path: str | Path = "reports/t32/comparison_oof_predictions.csv",
    reported_path: str | Path = "reports/t32/metrics_pooled.csv",
    tolerance: float = DEFAULT_TOLERANCE,
) -> tuple[pd.DataFrame, dict[str, Any]]:
    """Independently recompute and reconcile T32 pooled price metrics."""
    oof = pd.read_csv(oof_path)
    reported = pd.read_csv(reported_path)
    integrity = _audit_integrity_checks(oof)

    records: list[dict[str, Any]] = []
    for row in reported.itertuples(index=False):
        scope = str(row.metric_scope)
        model_name = str(row.model_name)
        mode = str(row.mode)

        sub = oof[(oof["model_name"] == model_name) & (oof["mode"] == mode)]
        if scope == "excluding_fuel_oil":
            sub = sub[sub["product_id"] != "fuel_oil_35s"]

        recomp = _independent_price_metrics(sub)

        mae_diff, mae_ok = _diff_within_tol(recomp["mae"], float(row.mae), tolerance)
        rmse_diff, rmse_ok = _diff_within_tol(recomp["rmse"], float(row.rmse), tolerance)
        mape_diff, mape_ok = _diff_within_tol(recomp["mape"], float(row.mape), tolerance)
        dir_diff, dir_ok = _diff_within_tol(
            recomp["directional_accuracy"], float(row.directional_accuracy), tolerance
        )
        n_ok = recomp["valid_n"] == int(row.valid_n) and recomp["total_n"] == int(row.total_n)

        all_ok = bool(mae_ok and rmse_ok and mape_ok and dir_ok and n_ok)
        records.append(
            {
                "metric_scope": scope,
                "mode": mode,
                "model_name": model_name,
                "reported_valid_n": int(row.valid_n),
                "recomputed_valid_n": recomp["valid_n"],
                "reported_mae": float(row.mae),
                "recomputed_mae": recomp["mae"],
                "mae_abs_diff": mae_diff,
                "reported_rmse": float(row.rmse),
                "recomputed_rmse": recomp["rmse"],
                "rmse_abs_diff": rmse_diff,
                "reported_mape": float(row.mape),
                "recomputed_mape": recomp["mape"],
                "mape_abs_diff": mape_diff,
                "reported_dir_acc": float(row.directional_accuracy),
                "recomputed_dir_acc": recomp["directional_accuracy"],
                "dir_acc_abs_diff": dir_diff,
                "denominator_match": n_ok,
                "status": "MATCH" if all_ok else "MISMATCH",
            }
        )

    result_df = pd.DataFrame(records)
    return result_df, integrity


def reconcile_bog_metrics(
    oof_path: str | Path = "reports/t32b/oof_predictions.csv",
    reported_path: str | Path = "reports/t32b/metrics_pooled.csv",
    tolerance: float = DEFAULT_TOLERANCE,
) -> pd.DataFrame:
    """Independently recompute and reconcile T32b pooled BOG probability/classification metrics."""
    oof = pd.read_csv(oof_path)
    reported = pd.read_csv(reported_path)

    records: list[dict[str, Any]] = []
    for row in reported.itertuples(index=False):
        scope = str(row.scope)
        mode = str(row.mode)
        model_name = str(row.model_name)
        threshold = float(row.threshold)

        sub = oof[
            (oof["scope"] == scope)
            & (oof["mode"] == mode)
            & (oof["model_name"] == model_name)
        ]
        recomp = _independent_bog_metrics(sub, threshold=threshold)

        acc_diff, acc_ok = _diff_within_tol(recomp["accuracy"], float(row.accuracy), tolerance)
        brier_diff, brier_ok = _diff_within_tol(
            recomp["brier_score"], float(row.brier_score), tolerance
        )
        ll_diff, ll_ok = _diff_within_tol(recomp["log_loss"], float(row.log_loss), tolerance)
        n_ok = recomp["valid_n"] == int(row.valid_n) and recomp["total_n"] == int(row.total_n)

        all_ok = bool(acc_ok and brier_ok and ll_ok and n_ok)
        records.append(
            {
                "scope": scope,
                "mode": mode,
                "model_name": model_name,
                "reported_total_n": int(row.total_n),
                "recomputed_total_n": recomp["total_n"],
                "reported_valid_n": int(row.valid_n),
                "recomputed_valid_n": recomp["valid_n"],
                "reported_accuracy": float(row.accuracy),
                "recomputed_accuracy": recomp["accuracy"],
                "accuracy_abs_diff": acc_diff,
                "reported_brier": float(row.brier_score),
                "recomputed_brier": recomp["brier_score"],
                "brier_abs_diff": brier_diff,
                "reported_log_loss": float(row.log_loss),
                "recomputed_log_loss": recomp["log_loss"],
                "log_loss_abs_diff": ll_diff,
                "denominator_match": n_ok,
                "status": "MATCH" if all_ok else "MISMATCH",
            }
        )

    return pd.DataFrame(records)


def run_independent_reconciliation(
    *,
    t32_oof_path: str | Path = "reports/t32/comparison_oof_predictions.csv",
    t32_reported_path: str | Path = "reports/t32/metrics_pooled.csv",
    t32b_oof_path: str | Path = "reports/t32b/oof_predictions.csv",
    t32b_reported_path: str | Path = "reports/t32b/metrics_pooled.csv",
    output_dir: str | Path = "reports/t42",
    tolerance: float = DEFAULT_TOLERANCE,
) -> dict[str, Any]:
    """Execute complete M5 independent reconciliation and persist reports/t42 artifacts."""
    price_df, integrity = reconcile_price_metrics(
        oof_path=t32_oof_path,
        reported_path=t32_reported_path,
        tolerance=tolerance,
    )
    bog_df = reconcile_bog_metrics(
        oof_path=t32b_oof_path,
        reported_path=t32b_reported_path,
        tolerance=tolerance,
    )

    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    price_csv = out / "price_metrics_reconciliation.csv"
    bog_csv = out / "bog_metrics_reconciliation.csv"
    summary_json = out / "reconciliation_summary.json"

    price_df.to_csv(price_csv, index=False)
    bog_df.to_csv(bog_csv, index=False)

    price_mismatches = int((price_df["status"] != "MATCH").sum())
    bog_mismatches = int((bog_df["status"] != "MATCH").sum())
    overall_pass = bool(
        price_mismatches == 0
        and bog_mismatches == 0
        and integrity["horizon_ok"]
        and integrity["cutoff_ok"]
        and integrity["origin_causality_ok"]
    )

    summary: dict[str, Any] = {
        "schema_version": "petrotwin-t42-reconciliation-v1",
        "reconciled_at_utc": datetime.now(UTC).isoformat(),
        "tolerance": tolerance,
        "overall_status": "PASS" if overall_pass else "FAIL",
        "integrity_checks": integrity,
        "price_reconciliation": {
            "total_rows_checked": len(price_df),
            "matched_rows": int((price_df["status"] == "MATCH").sum()),
            "mismatched_rows": price_mismatches,
            "max_mae_diff": float(price_df["mae_abs_diff"].max()),
            "max_rmse_diff": float(price_df["rmse_abs_diff"].max()),
            "max_mape_diff": float(price_df["mape_abs_diff"].max()),
        },
        "bog_reconciliation": {
            "total_rows_checked": len(bog_df),
            "matched_rows": int((bog_df["status"] == "MATCH").sum()),
            "mismatched_rows": bog_mismatches,
            "max_brier_diff": float(bog_df["brier_abs_diff"].max()),
            "max_log_loss_diff": float(bog_df["log_loss_abs_diff"].max()),
        },
        "artifacts": {
            "price_metrics_reconciliation_csv": price_csv.as_posix(),
            "bog_metrics_reconciliation_csv": bog_csv.as_posix(),
            "reconciliation_summary_json": summary_json.as_posix(),
        },
    }
    summary_json.write_text(
        json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    return summary


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run T42 independent metric reconciliation.")
    parser.add_argument("--output-dir", default="reports/t42")
    parser.add_argument("--tolerance", type=float, default=DEFAULT_TOLERANCE)
    args = parser.parse_args(argv)
    summary = run_independent_reconciliation(
        output_dir=args.output_dir, tolerance=args.tolerance
    )
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    return 0 if summary["overall_status"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
