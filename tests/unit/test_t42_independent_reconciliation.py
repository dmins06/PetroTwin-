"""Unit tests for expanded T42 independent metric reconciliation (positive + negative)."""

from __future__ import annotations

from pathlib import Path

import pandas as pd

from petrotwin.evaluation.independent_reconciliation import run_independent_reconciliation


def test_t42_full_reconciliation_passes_pooled_fold_product_bog_and_baselines(tmp_path: Path) -> None:
    summary = run_independent_reconciliation(output_dir=tmp_path / "t42")
    assert summary["overall_status"] == "PASS"
    assert summary["price_reconciliation"]["matched_rows"] == 24
    assert summary["price_reconciliation"]["mismatched_rows"] == 0
    assert summary["per_fold_reconciliation"]["matched_rows"] == 96
    assert summary["per_fold_reconciliation"]["mismatched_rows"] == 0
    assert summary["per_product_reconciliation"]["matched_rows"] == 156
    assert summary["per_product_reconciliation"]["mismatched_rows"] == 0
    assert summary["bog_reconciliation"]["matched_rows"] == 6
    assert summary["bog_reconciliation"]["mismatched_rows"] == 0
    assert summary["m3_m4_baseline_consistency"]["status"] == "MATCH"
    assert summary["integrity_checks"]["cutoff_ok"] is True
    assert summary["integrity_checks"]["origin_causality_ok"] is True
    assert summary["integrity_checks"]["duplicates_ok"] is True
    assert summary["integrity_checks"]["bog_duplicates_ok"] is True
    assert summary["integrity_checks"]["fold_boundaries_ok"] is True


def test_t42_detects_mae_mismatch(tmp_path: Path) -> None:
    rep = pd.read_csv("reports/t32/metrics_pooled.csv")
    rep.loc[0, "mae"] = float(rep.loc[0, "mae"]) + 10.0
    bad_rep = tmp_path / "bad_pooled.csv"
    rep.to_csv(bad_rep, index=False)

    summary = run_independent_reconciliation(
        t32_reported_path=bad_rep,
        output_dir=tmp_path / "t42_bad_mae",
    )
    assert summary["overall_status"] == "FAIL"
    assert summary["price_reconciliation"]["mismatched_rows"] >= 1


def test_t42_detects_duplicate_oof_keys_and_2026_leakage(tmp_path: Path) -> None:
    oof = pd.read_csv("reports/t32/comparison_oof_predictions.csv")
    dup_row = oof.iloc[[0]].copy()
    bad_oof = pd.concat([oof, dup_row], ignore_index=True)
    bad_oof_path = tmp_path / "dup_oof.csv"
    bad_oof.to_csv(bad_oof_path, index=False)

    dup_summary = run_independent_reconciliation(
        t32_oof_path=bad_oof_path,
        output_dir=tmp_path / "t42_dup",
    )
    assert dup_summary["overall_status"] == "FAIL"
    assert dup_summary["integrity_checks"]["duplicates_ok"] is False
    assert dup_summary["integrity_checks"]["duplicate_key_count"] == 1

    leak_oof = oof.copy()
    leak_oof.loc[0, "effective_at_local"] = "2026-01-08 15:00:00+07:00"
    leak_path = tmp_path / "leak_oof.csv"
    leak_oof.to_csv(leak_path, index=False)

    leak_summary = run_independent_reconciliation(
        t32_oof_path=leak_path,
        output_dir=tmp_path / "t42_leak",
    )
    assert leak_summary["overall_status"] == "FAIL"
    assert leak_summary["integrity_checks"]["cutoff_ok"] is False
    assert leak_summary["integrity_checks"]["cutoff_violations"] == 1
