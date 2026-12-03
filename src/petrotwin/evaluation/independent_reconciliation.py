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
    """Verify horizon, temporal cutoff (2026 lock), causality, duplicates, and fold boundaries."""
    eff = pd.to_datetime(price_oof["effective_at_local"], utc=True, errors="raise").dt.tz_convert(
        "Asia/Ho_Chi_Minh"
    )
    orig = pd.to_datetime(
        price_oof["forecast_origin_local"], utc=True, errors="raise"
    ).dt.tz_convert("Asia/Ho_Chi_Minh")

    horizons = sorted(int(h) for h in price_oof["horizon"].dropna().unique())
    cutoff_violations = int((eff >= LOCKED_TEST_CUTOFF).sum())
    origin_violations = int((orig >= eff).sum())

    key_cols = [
        c
        for c in ("mode", "fold_id", "model_name", "product_id", "effective_at_local")
        if c in price_oof.columns
    ]
    duplicate_keys = int(price_oof.duplicated(subset=key_cols).sum()) if key_cols else 0

    fold_boundary_violations = 0
    if {"mode", "fold_id", "model_name"}.issubset(price_oof.columns):
        work = price_oof.assign(_eff=eff)
        for (_mode, _model), grp in work.groupby(["mode", "model_name"], sort=True):
            bounds = []
            for fid, fgrp in grp.groupby("fold_id", sort=True):
                bounds.append((str(fid), fgrp["_eff"].min(), fgrp["_eff"].max()))
            bounds.sort(key=lambda x: x[1])
            for idx in range(1, len(bounds)):
                if bounds[idx][1] <= bounds[idx - 1][2]:
                    fold_boundary_violations += 1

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
        "duplicate_key_count": duplicate_keys,
        "duplicates_ok": duplicate_keys == 0,
        "fold_boundary_violations": fold_boundary_violations,
        "fold_boundaries_ok": fold_boundary_violations == 0,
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


def reconcile_per_fold_price_metrics(
    oof_path: str | Path = "reports/t32/comparison_oof_predictions.csv",
    reported_per_fold_path: str | Path = "reports/t32/metrics_per_fold.csv",
    tolerance: float = DEFAULT_TOLERANCE,
) -> pd.DataFrame:
    """Independently recompute and reconcile T32 per-fold price metrics."""
    oof = pd.read_csv(oof_path)
    reported = pd.read_csv(reported_per_fold_path)

    records: list[dict[str, Any]] = []
    for row in reported.itertuples(index=False):
        scope = str(row.metric_scope)
        model_name = str(row.model_name)
        mode = str(row.mode)
        fold_id = str(row.fold_id)

        sub = oof[
            (oof["model_name"] == model_name)
            & (oof["mode"] == mode)
            & (oof["fold_id"] == fold_id)
        ]
        if scope == "excluding_fuel_oil":
            sub = sub[sub["product_id"] != "fuel_oil_35s"]

        recomp = _independent_price_metrics(sub)
        mae_diff, mae_ok = _diff_within_tol(recomp["mae"], float(row.mae), tolerance)
        rmse_diff, rmse_ok = _diff_within_tol(recomp["rmse"], float(row.rmse), tolerance)
        n_ok = recomp["valid_n"] == int(row.valid_n) and recomp["total_n"] == int(row.total_n)

        records.append(
            {
                "metric_scope": scope,
                "mode": mode,
                "fold_id": fold_id,
                "model_name": model_name,
                "reported_valid_n": int(row.valid_n),
                "recomputed_valid_n": recomp["valid_n"],
                "reported_mae": float(row.mae),
                "recomputed_mae": recomp["mae"],
                "mae_abs_diff": mae_diff,
                "reported_rmse": float(row.rmse),
                "recomputed_rmse": recomp["rmse"],
                "rmse_abs_diff": rmse_diff,
                "denominator_match": n_ok,
                "status": "MATCH" if (mae_ok and rmse_ok and n_ok) else "MISMATCH",
            }
        )
    return pd.DataFrame(records)


def reconcile_per_product_price_metrics(
    oof_path: str | Path = "reports/t32/comparison_oof_predictions.csv",
    reported_per_product_path: str | Path = "reports/t32/metrics_per_product.csv",
    tolerance: float = DEFAULT_TOLERANCE,
) -> pd.DataFrame:
    """Independently recompute and reconcile T32 per-product price metrics."""
    oof = pd.read_csv(oof_path)
    reported = pd.read_csv(reported_per_product_path)

    records: list[dict[str, Any]] = []
    for row in reported.itertuples(index=False):
        model_name = str(row.model_name)
        mode = str(row.mode)
        product_id = str(row.product_id)

        sub = oof[
            (oof["model_name"] == model_name)
            & (oof["mode"] == mode)
            & (oof["product_id"] == product_id)
        ]
        recomp = _independent_price_metrics(sub)
        mae_diff, mae_ok = _diff_within_tol(recomp["mae"], float(row.mae), tolerance)
        rmse_diff, rmse_ok = _diff_within_tol(recomp["rmse"], float(row.rmse), tolerance)
        n_ok = recomp["valid_n"] == int(row.valid_n) and recomp["total_n"] == int(row.total_n)

        records.append(
            {
                "mode": mode,
                "product_id": product_id,
                "model_name": model_name,
                "reported_valid_n": int(row.valid_n),
                "recomputed_valid_n": recomp["valid_n"],
                "reported_mae": float(row.mae),
                "recomputed_mae": recomp["mae"],
                "mae_abs_diff": mae_diff,
                "reported_rmse": float(row.rmse),
                "recomputed_rmse": recomp["rmse"],
                "rmse_abs_diff": rmse_diff,
                "denominator_match": n_ok,
                "status": "MATCH" if (mae_ok and rmse_ok and n_ok) else "MISMATCH",
            }
        )
    return pd.DataFrame(records)


def reconcile_m3_m4_baselines(
    t30_comparison_path: str | Path = "reports/t30/comparison_pooled.csv",
    t32_reported_path: str | Path = "reports/t32/metrics_pooled.csv",
    tolerance: float = DEFAULT_TOLERANCE,
) -> dict[str, Any]:
    """Cross-verify M3 baseline metrics (naive_persistence, seasonal_naive) between T30 and T32."""
    p30 = Path(t30_comparison_path)
    p32 = Path(t32_reported_path)
    if not p30.exists() or not p32.exists():
        return {"checked": False, "matched_rows": 0, "mismatched_rows": 0, "note": "T30/T32 baseline CSV missing"}

    df30 = pd.read_csv(p30)
    df32 = pd.read_csv(p32)
    baselines = {"naive_persistence", "seasonal_naive"}
    b30 = df30[df30["model_name"].isin(baselines)]
    b32 = df32[df32["model_name"].isin(baselines)]

    merged = b30.merge(
        b32,
        on=["metric_scope", "model_name", "mode"],
        suffixes=("_t30", "_t32"),
        how="inner",
    )
    mismatches = 0
    max_mae_diff = 0.0
    for r in merged.itertuples(index=False):
        diff = abs(float(r.mae_t30) - float(r.mae_t32))
        max_mae_diff = max(max_mae_diff, diff)
        if diff > tolerance or int(r.valid_n_t30) != int(r.valid_n_t32):
            mismatches += 1
    return {
        "checked": True,
        "total_rows_checked": len(merged),
        "matched_rows": len(merged) - mismatches,
        "mismatched_rows": mismatches,
        "max_mae_diff": round(max_mae_diff, 6),
        "status": "MATCH" if mismatches == 0 and len(merged) > 0 else "MISMATCH",
    }


def run_independent_reconciliation(
    *,
    t32_oof_path: str | Path = "reports/t32/comparison_oof_predictions.csv",
    t32_reported_path: str | Path = "reports/t32/metrics_pooled.csv",
    t32_per_fold_path: str | Path = "reports/t32/metrics_per_fold.csv",
    t32_per_product_path: str | Path = "reports/t32/metrics_per_product.csv",
    t30_comparison_path: str | Path = "reports/t30/comparison_pooled.csv",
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

    bog_oof = pd.read_csv(t32b_oof_path)
    bog_key_cols = [
        c
        for c in ("scope", "mode", "fold_id", "model_name", "product_id", "effective_at_local")
        if c in bog_oof.columns
    ]
    bog_duplicate_keys = int(bog_oof.duplicated(subset=bog_key_cols).sum()) if bog_key_cols else 0
    integrity["bog_duplicate_key_count"] = bog_duplicate_keys
    integrity["bog_duplicates_ok"] = bog_duplicate_keys == 0

    per_fold_df = (
        reconcile_per_fold_price_metrics(
            oof_path=t32_oof_path,
            reported_per_fold_path=t32_per_fold_path,
            tolerance=tolerance,
        )
        if Path(t32_per_fold_path).exists()
        else pd.DataFrame()
    )
    per_product_df = (
        reconcile_per_product_price_metrics(
            oof_path=t32_oof_path,
            reported_per_product_path=t32_per_product_path,
            tolerance=tolerance,
        )
        if Path(t32_per_product_path).exists()
        else pd.DataFrame()
    )
    m3_m4_baselines = reconcile_m3_m4_baselines(
        t30_comparison_path=t30_comparison_path,
        t32_reported_path=t32_reported_path,
        tolerance=tolerance,
    )

    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    price_csv = out / "price_metrics_reconciliation.csv"
    per_fold_csv = out / "price_per_fold_reconciliation.csv"
    per_product_csv = out / "price_per_product_reconciliation.csv"
    bog_csv = out / "bog_metrics_reconciliation.csv"
    summary_json = out / "reconciliation_summary.json"

    price_df.to_csv(price_csv, index=False)
    bog_df.to_csv(bog_csv, index=False)
    if not per_fold_df.empty:
        per_fold_df.to_csv(per_fold_csv, index=False)
    if not per_product_df.empty:
        per_product_df.to_csv(per_product_csv, index=False)

    price_mismatches = int((price_df["status"] != "MATCH").sum())
    per_fold_mismatches = int((per_fold_df["status"] != "MATCH").sum()) if not per_fold_df.empty else 0
    per_product_mismatches = (
        int((per_product_df["status"] != "MATCH").sum()) if not per_product_df.empty else 0
    )
    bog_mismatches = int((bog_df["status"] != "MATCH").sum())
    baseline_ok = (not m3_m4_baselines.get("checked")) or m3_m4_baselines.get("mismatched_rows", 0) == 0

    overall_pass = bool(
        price_mismatches == 0
        and per_fold_mismatches == 0
        and per_product_mismatches == 0
        and bog_mismatches == 0
        and baseline_ok
        and integrity["horizon_ok"]
        and integrity["cutoff_ok"]
        and integrity["origin_causality_ok"]
        and integrity["duplicates_ok"]
        and integrity["bog_duplicates_ok"]
        and integrity["fold_boundaries_ok"]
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
        "per_fold_reconciliation": {
            "total_rows_checked": len(per_fold_df),
            "matched_rows": int((per_fold_df["status"] == "MATCH").sum()) if not per_fold_df.empty else 0,
            "mismatched_rows": per_fold_mismatches,
            "max_mae_diff": float(per_fold_df["mae_abs_diff"].max()) if not per_fold_df.empty else 0.0,
        },
        "per_product_reconciliation": {
            "total_rows_checked": len(per_product_df),
            "matched_rows": int((per_product_df["status"] == "MATCH").sum()) if not per_product_df.empty else 0,
            "mismatched_rows": per_product_mismatches,
            "max_mae_diff": float(per_product_df["mae_abs_diff"].max()) if not per_product_df.empty else 0.0,
        },
        "bog_reconciliation": {
            "total_rows_checked": len(bog_df),
            "matched_rows": int((bog_df["status"] == "MATCH").sum()),
            "mismatched_rows": bog_mismatches,
            "max_brier_diff": float(bog_df["brier_abs_diff"].max()),
            "max_log_loss_diff": float(bog_df["log_loss_abs_diff"].max()),
        },
        "m3_m4_baseline_consistency": m3_m4_baselines,
        "artifacts": {
            "price_metrics_reconciliation_csv": price_csv.as_posix(),
            "price_per_fold_reconciliation_csv": per_fold_csv.as_posix(),
            "price_per_product_reconciliation_csv": per_product_csv.as_posix(),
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
