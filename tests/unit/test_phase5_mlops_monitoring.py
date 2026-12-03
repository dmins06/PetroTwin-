"""Unit tests for Phase 5 MLOps (T40), Forecast Monitoring (T41), and Independent Reconciliation (T42)."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pandas as pd
import pytest

from petrotwin.evaluation.independent_reconciliation import run_independent_reconciliation
from petrotwin.monitoring.forecast_log import ForecastLogRecord, ForecastLogStore
from petrotwin.monitoring.mlops import (
    MarketChangeTrigger,
    ModelPackageRegistry,
    RetrainPolicyEvaluator,
)
from petrotwin.monitoring.reconciler import (
    compute_data_freshness,
    compute_live_monitoring_metrics,
    reconcile_forecasts_with_actuals,
)


def _make_fake_package(base_dir: Path, pkg_id: str, version: str, verified: bool = True) -> Path:
    pkg = base_dir / f"{pkg_id}-{version}"
    pkg.mkdir(parents=True, exist_ok=True)
    manifest = {
        "package_id": pkg_id,
        "package_version": version,
        "roundtrip_verified": verified,
        "dataset": {"dataset_run_id": "28b22922e761cb08a8d8"},
    }
    (pkg / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return pkg


def test_t40_registry_promote_and_rollback(tmp_path: Path) -> None:
    registry = ModelPackageRegistry(tmp_path / "registry.json")
    v1 = _make_fake_package(tmp_path, "petrotwin-m4", "1.0.0", verified=True)
    v2 = _make_fake_package(tmp_path, "petrotwin-m4", "1.1.0", verified=True)
    unverified = _make_fake_package(tmp_path, "petrotwin-m4", "9.9.9", verified=False)

    with pytest.raises(ValueError, match="unverified"):
        registry.register_and_promote(unverified)

    registry.register_and_promote(v1, notes="initial")
    assert registry.get_active()["package_version"] == "1.0.0"

    registry.register_and_promote(v2, notes="upgrade")
    assert registry.get_active()["package_version"] == "1.1.0"
    assert registry.get_previous()["package_version"] == "1.0.0"

    restored = registry.rollback(reason="regression_detected")
    assert restored["package_version"] == "1.0.0"
    assert registry.get_active()["package_version"] == "1.0.0"


def test_t40_market_change_trigger_skips_unchanged_and_triggers_on_change(tmp_path: Path) -> None:
    brent_csv = tmp_path / "brent.csv"
    fx_csv = tmp_path / "fx.csv"
    brent_csv.write_text("date,value\n2026-01-01,75.0\n", encoding="utf-8")
    fx_csv.write_text("date,value\n2026-01-01,25400.0\n", encoding="utf-8")

    trigger = MarketChangeTrigger(
        state_path=tmp_path / "trigger_state.json",
        brent_csv=brent_csv,
        fx_csv=fx_csv,
    )

    # First run triggers (no prior state)
    d1 = trigger.evaluate()
    assert d1.should_trigger is True
    trigger.record_triggered(d1.snapshot, forecast_batch_id="batch-1")

    # Second run with identical data MUST skip
    d2 = trigger.evaluate()
    assert d2.should_trigger is False
    assert d2.changed_sources == []

    # Update Brent only -> MUST trigger
    brent_csv.write_text("date,value\n2026-01-01,75.0\n2026-01-02,77.5\n", encoding="utf-8")
    d3 = trigger.evaluate()
    assert d3.should_trigger is True
    assert d3.changed_sources == ["brent"]
    trigger.record_triggered(d3.snapshot, forecast_batch_id="batch-2")

    # T14 explicit domestic_fuel only (no brent/fx) -> MUST skip
    d4 = trigger.evaluate(explicit_changed_sources=["domestic_fuel"])
    assert d4.should_trigger is False


def test_t40_retrain_policy_never_auto_retrains() -> None:
    evaluator = RetrainPolicyEvaluator(
        min_official_periods=4,
        mae_threshold_vnd=450.0,
        rmse_threshold_vnd=600.0,
        min_reconciled_records=8,
        require_human_approval=True,
    )

    ok = evaluator.evaluate(
        official_periods_since_train=2, current_mae=350.0, current_rmse=460.0, reconciled_count=10
    )
    assert ok.retrain_recommended is False
    assert ok.auto_retrain_allowed is False
    assert ok.requires_human_approval is True

    by_cadence = evaluator.evaluate(official_periods_since_train=4)
    assert by_cadence.retrain_recommended is True
    assert by_cadence.auto_retrain_allowed is False

    by_error = evaluator.evaluate(
        official_periods_since_train=1, current_mae=520.0, current_rmse=610.0, reconciled_count=12
    )
    assert by_error.retrain_recommended is True
    assert by_error.auto_retrain_allowed is False

    # Config violation if auto_retrain_on_new_data is True
    with pytest.raises(ValueError, match="Policy violation"):
        RetrainPolicyEvaluator.from_config({"retrain_policy": {"auto_retrain_on_new_data": True}})


def test_t41_forecast_log_and_actual_reconciliation(tmp_path: Path) -> None:
    store = ForecastLogStore(tmp_path / "forecast_log.db")

    r1 = ForecastLogRecord.create(
        batch_id="b1",
        forecasted_at_utc="2026-01-06T12:00:00+00:00",
        target_effective_at_local="2026-01-08 15:00:00+07:00",
        product_id="gasoline_ron95_iii",
        package_id="petrotwin-m4-v1",
        package_version="1.0.0",
        model_version="sarimax-t31-tuned-v1",
        model_role="primary",
        dataset_run_id="28b22922e761cb08a8d8",
        trigger_source="test",
        brent_usd_per_barrel=76.0,
        brent_observation_date="2026-01-06",
        usd_vnd_rate=25400.0,
        fx_observation_date="2026-01-06",
        latest_domestic_price=20500.0,
        scenario_no_bog=20800.0,
        scenario_with_bog=20500.0,
        assumed_bog_amount=300.0,
        scenario_delta=-300.0,
        bog_probability=0.12,
        bog_predicted_label="NO_SPEND",
        explanation={"causal_interpretation": False},
    )
    # Second record for a future date with no published actual yet (must stay excluded from metrics)
    r2 = ForecastLogRecord.create(
        batch_id="b2",
        target_effective_at_local="2026-01-22 15:00:00+07:00",
        product_id="gasoline_ron95_iii",
        package_id="petrotwin-m4-v1",
        package_version="1.0.0",
        model_version="sarimax-t31-tuned-v1",
        model_role="primary",
        dataset_run_id="28b22922e761cb08a8d8",
        trigger_source="test",
        brent_usd_per_barrel=77.0,
        brent_observation_date="2026-01-20",
        usd_vnd_rate=25450.0,
        fx_observation_date="2026-01-20",
        latest_domestic_price=20700.0,
        scenario_no_bog=21000.0,
        scenario_with_bog=20700.0,
        assumed_bog_amount=300.0,
        scenario_delta=-300.0,
        bog_probability=0.15,
        bog_predicted_label="NO_SPEND",
    )
    store.insert_many([r1, r2])

    # Before reconciliation: valid_n == 0
    before = compute_live_monitoring_metrics(store)
    assert before["counts"]["pending_actual"] == 2
    assert before["overall"]["valid_n"] == 0

    actuals = pd.DataFrame(
        [
            {
                "product_id": "gasoline_ron95_iii",
                "effective_at_local": "2026-01-08 15:00:00+07:00",
                "price_value": 20700.0,
            }
        ]
    )
    res = reconcile_forecasts_with_actuals(store, actuals)
    assert res["newly_matched_count"] == 1
    assert res["metrics"]["counts"]["reconciled"] == 1
    assert res["metrics"]["counts"]["pending_actual"] == 1
    assert res["metrics"]["overall"]["valid_n"] == 1
    assert res["metrics"]["overall"]["mae"] == 100.0
    assert res["metrics"]["overall"]["rmse"] == 100.0


def test_t41_freshness_check(tmp_path: Path) -> None:
    brent = tmp_path / "brent.csv"
    brent.write_text("date,value\n2026-12-01,75.0\n", encoding="utf-8")
    report = compute_data_freshness(
        brent_csv=brent,
        fx_csv=tmp_path / "missing_fx.csv",
        domestic_csv=tmp_path / "missing_dom.csv",
        reference_now_utc=datetime(2026, 12, 2, tzinfo=UTC),
    )
    assert report["sources"]["brent"]["status"] == "fresh"
    assert report["sources"]["fx"]["status"] == "missing"
    assert report["any_stale"] is True


def test_t42_independent_reconciliation_passes(tmp_path: Path) -> None:
    summary = run_independent_reconciliation(output_dir=tmp_path / "t42")
    assert summary["overall_status"] == "PASS"
    assert summary["price_reconciliation"]["mismatched_rows"] == 0
    assert summary["price_reconciliation"]["matched_rows"] == 24
    assert summary["bog_reconciliation"]["mismatched_rows"] == 0
    assert summary["bog_reconciliation"]["matched_rows"] == 6
    assert summary["integrity_checks"]["cutoff_ok"] is True
    assert summary["integrity_checks"]["origin_causality_ok"] is True
