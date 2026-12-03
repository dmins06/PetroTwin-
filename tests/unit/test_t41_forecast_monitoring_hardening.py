"""Unit tests for T41 Forecast Monitoring Hardening (SQLite/MySQL schema, immutability, causality, metrics)."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pandas as pd
import pytest

from petrotwin.monitoring.forecast_log import ForecastLogRecord, ForecastLogStore
from petrotwin.monitoring.reconciler import (
    compute_live_monitoring_metrics,
    reconcile_forecasts_with_actuals,
)


def _make_record(
    *,
    batch_id: str = "batch-1",
    product_id: str = "gasoline_ron95_iii",
    unit_code: str = "VND/liter",
    horizon: int = 1,
    model_version: str = "sarimax-t31-tuned-v1",
    model_role: str = "primary",
    forecasted_at_utc: str = "2026-01-06T12:00:00+00:00",
    target_effective_at_local: str = "2026-01-08 15:00:00+07:00",
    latest_domestic_price: float = 20500.0,
    scenario_no_bog: float = 20800.0,
    scenario_with_bog: float | None = 20500.0,
    assumed_bog_amount: float | None = 300.0,
    scenario_delta: float | None = -300.0,
    bog_probability: float | None = 0.12,
    latest_domestic_effective_at_local: str | None = None,
    input_snapshot: dict | None = None,
    execution_duration_ms: int | None = None,
    trigger_fingerprint: str | None = None,
) -> ForecastLogRecord:
    return ForecastLogRecord.create(
        batch_id=batch_id,
        forecasted_at_utc=forecasted_at_utc,
        target_effective_at_local=target_effective_at_local,
        product_id=product_id,
        unit_code=unit_code,
        horizon=horizon,
        package_id="petrotwin-m4-v1",
        package_version="1.0.0",
        model_version=model_version,
        model_role=model_role,
        dataset_run_id="28b22922e761cb08a8d8",
        trigger_source="test",
        brent_usd_per_barrel=76.0,
        brent_observation_date="2026-01-06",
        usd_vnd_rate=25400.0,
        fx_observation_date="2026-01-06",
        latest_domestic_price=latest_domestic_price,
        scenario_no_bog=scenario_no_bog,
        scenario_with_bog=scenario_with_bog,
        assumed_bog_amount=assumed_bog_amount,
        scenario_delta=scenario_delta,
        bog_probability=bog_probability,
        bog_predicted_label="NO_SPEND",
        explanation={"causal_interpretation": False},
        latest_domestic_effective_at_local=latest_domestic_effective_at_local,
        input_snapshot=input_snapshot,
        execution_duration_ms=execution_duration_ms,
        trigger_fingerprint=trigger_fingerprint,
    )


def test_sqlite_backward_compatible_migration_from_v004_schema(tmp_path: Path) -> None:
    db_path = tmp_path / "legacy_v004.db"
    # Create a legacy 32-column forecast_log table (pre-005 hardening) with one existing row
    with sqlite3.connect(db_path) as conn:
        conn.executescript(
            """
            CREATE TABLE forecast_log (
                forecast_id TEXT PRIMARY KEY,
                batch_id TEXT NOT NULL,
                forecasted_at_utc TEXT NOT NULL,
                target_effective_at_local TEXT NOT NULL,
                product_id TEXT NOT NULL,
                unit_code TEXT NOT NULL,
                horizon INTEGER NOT NULL,
                package_id TEXT NOT NULL,
                package_version TEXT NOT NULL,
                model_version TEXT NOT NULL,
                model_role TEXT NOT NULL,
                dataset_run_id TEXT NOT NULL,
                trigger_source TEXT NOT NULL,
                brent_usd_per_barrel REAL NOT NULL,
                brent_observation_date TEXT NOT NULL,
                usd_vnd_rate REAL NOT NULL,
                fx_observation_date TEXT NOT NULL,
                latest_domestic_price REAL,
                scenario_no_bog REAL NOT NULL,
                scenario_with_bog REAL,
                assumed_bog_amount REAL,
                scenario_delta REAL,
                bog_probability REAL,
                bog_predicted_label TEXT,
                explanation_json TEXT,
                actual_price REAL,
                actual_effective_at_local TEXT,
                abs_error REAL,
                squared_error REAL,
                pct_error REAL,
                reconciled_at_utc TEXT,
                status TEXT NOT NULL DEFAULT 'pending_actual'
            );
            INSERT INTO forecast_log (
                forecast_id, batch_id, forecasted_at_utc, target_effective_at_local,
                product_id, unit_code, horizon, package_id, package_version,
                model_version, model_role, dataset_run_id, trigger_source,
                brent_usd_per_barrel, brent_observation_date, usd_vnd_rate,
                fx_observation_date, latest_domestic_price, scenario_no_bog, status
            ) VALUES (
                'fc-legacy001', 'b-legacy', '2026-01-05T10:00:00+00:00',
                '2026-01-08 15:00:00+07:00', 'gasoline_ron95_iii', 'VND/liter',
                1, 'petrotwin-m4-v1', '1.0.0', 'sarimax-t31-tuned-v1', 'primary',
                '28b22922e761cb08a8d8', 'legacy', 75.5, '2026-01-05', 25300.0,
                '2026-01-05', 20400.0, 20750.0, 'pending_actual'
            );
            """
        )

    store = ForecastLogStore(db_path)

    with sqlite3.connect(db_path) as conn:
        cols = {row[1] for row in conn.execute("PRAGMA table_info(forecast_log)").fetchall()}
        tables = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }

    assert {
        "trigger_fingerprint",
        "execution_duration_ms",
        "input_snapshot_json",
        "latest_domestic_effective_at_local",
    }.issubset(cols)
    assert "pipeline_execution_log" in tables

    rows = store.list_forecasts()
    assert len(rows) == 1
    assert rows[0]["forecast_id"] == "fc-legacy001"
    assert rows[0]["scenario_no_bog"] == 20750.0
    assert rows[0]["input_snapshot"] is None
    assert rows[0]["execution_duration_ms"] is None


def test_forecast_log_persists_hardening_metadata_and_fingerprint_dedup(tmp_path: Path) -> None:
    store = ForecastLogStore(tmp_path / "forecast_log.db")
    snapshot = {
        "brent_usd_per_barrel": 76.25,
        "usd_vnd_rate": 25410.0,
        "any_stale": False,
    }
    rec = _make_record(
        latest_domestic_effective_at_local="2025-12-31 15:00:00+07:00",
        input_snapshot=snapshot,
        execution_duration_ms=842,
        trigger_fingerprint="fp-sha256-abc123",
    )
    store.insert_record(rec)

    assert store.has_trigger_fingerprint("fp-sha256-abc123") is True
    assert store.has_trigger_fingerprint("fp-nonexistent") is False
    assert store.has_trigger_fingerprint("") is False

    rows = store.list_forecasts()
    assert len(rows) == 1
    row = rows[0]
    assert row["execution_duration_ms"] == 842
    assert row["latest_domestic_effective_at_local"] == "2025-12-31 15:00:00+07:00"
    assert row["trigger_fingerprint"] == "fp-sha256-abc123"
    assert row["input_snapshot"] == snapshot
    assert "input_snapshot_json" not in row


def test_pipeline_execution_log_write_and_filter(tmp_path: Path) -> None:
    store = ForecastLogStore(tmp_path / "forecast_log.db")
    r1 = store.log_pipeline_execution(
        job_type="forecast_trigger",
        status="skipped",
        started_at_utc="2026-01-06T08:00:00+00:00",
        finished_at_utc="2026-01-06T08:00:01+00:00",
        duration_ms=120,
        trigger_reason="unchanged_snapshot",
        trigger_fingerprint="fp-1",
    )
    r2 = store.log_pipeline_execution(
        job_type="forecast_trigger",
        status="failed",
        started_at_utc="2026-01-06T09:00:00+00:00",
        finished_at_utc="2026-01-06T09:00:02+00:00",
        duration_ms=2000,
        trigger_reason="brent_updated",
        trigger_fingerprint="fp-2",
        error_message="Transient I/O error",
        retry_count=2,
    )
    r3 = store.log_pipeline_execution(
        job_type="reconciliation",
        status="success",
        started_at_utc="2026-01-08T10:00:00+00:00",
        finished_at_utc="2026-01-08T10:00:01+00:00",
        duration_ms=350,
        batch_id="batch-xyz",
    )

    assert r1.startswith("run-")
    all_runs = store.list_pipeline_executions()
    assert [r["run_id"] for r in all_runs] == [r3, r2, r1]

    failed = store.list_pipeline_executions(status="failed")
    assert len(failed) == 1
    assert failed[0]["run_id"] == r2
    assert failed[0]["error_message"] == "Transient I/O error"
    assert failed[0]["retry_count"] == 2

    reconcile_runs = store.list_pipeline_executions(job_type="reconciliation")
    assert [r["run_id"] for r in reconcile_runs] == [r3]


def test_reconciliation_idempotency_and_immutability_guard(tmp_path: Path) -> None:
    store = ForecastLogStore(tmp_path / "forecast_log.db")
    rec = _make_record(
        scenario_no_bog=20800.0,
        scenario_with_bog=20500.0,
        assumed_bog_amount=300.0,
        scenario_delta=-300.0,
        bog_probability=0.18,
    )
    store.insert_record(rec)

    # First reconciliation succeeds
    first = store.update_reconciliation(
        forecast_id=rec.forecast_id,
        actual_price=20700.0,
        actual_effective_at_local="2026-01-08 15:00:00+07:00",
        abs_error=100.0,
        squared_error=10000.0,
        pct_error=0.4831,
    )
    assert first is True

    # Second attempt with a different actual_price MUST be rejected (idempotent)
    second = store.update_reconciliation(
        forecast_id=rec.forecast_id,
        actual_price=99999.0,
        actual_effective_at_local="2026-01-09 15:00:00+07:00",
        abs_error=79199.0,
        squared_error=6272481601.0,
        pct_error=79.199,
    )
    assert second is False

    # Missing forecast_id returns False
    missing = store.update_reconciliation(
        forecast_id="fc-does-not-exist",
        actual_price=20000.0,
        actual_effective_at_local="2026-01-08 15:00:00+07:00",
        abs_error=0.0,
        squared_error=0.0,
        pct_error=0.0,
    )
    assert missing is False

    # Original predictions AND first reconciled values remain strictly immutable
    stored = store.list_forecasts()[0]
    assert stored["status"] == "reconciled"
    assert stored["scenario_no_bog"] == 20800.0
    assert stored["scenario_with_bog"] == 20500.0
    assert stored["assumed_bog_amount"] == 300.0
    assert stored["scenario_delta"] == -300.0
    assert stored["bog_probability"] == 0.18
    assert stored["actual_price"] == 20700.0
    assert stored["abs_error"] == 100.0


def test_reconciliation_enforces_causal_timestamp_validation(tmp_path: Path) -> None:
    store = ForecastLogStore(tmp_path / "forecast_log.db")

    # Non-causal: forecasted AFTER the 2026-01-08 15:00+07 official price (16:00+07 == 09:00 UTC)
    post_actual_rec = _make_record(
        batch_id="b-non-causal",
        forecasted_at_utc="2026-01-08T09:00:00+00:00",
        target_effective_at_local="2026-01-08 15:00:00+07:00",
        scenario_no_bog=20900.0,
    )
    # Causal: forecasted BEFORE the 2026-01-08 15:00+07 official price (10:00+07 == 03:00 UTC)
    pre_actual_rec = _make_record(
        batch_id="b-causal",
        forecasted_at_utc="2026-01-08T03:00:00+00:00",
        target_effective_at_local="2026-01-08 15:00:00+07:00",
        scenario_no_bog=20800.0,
    )
    store.insert_many([post_actual_rec, pre_actual_rec])

    actuals = pd.DataFrame(
        [
            {
                "product_id": "gasoline_ron95_iii",
                "effective_at_local": "2026-01-08 15:00:00+07:00",
                "price_value": 20700.0,
            }
        ]
    )
    res = reconcile_forecasts_with_actuals(store, actuals, tolerance_hours=48.0)
    assert res["newly_matched_count"] == 1

    reconciled_ids = {r["forecast_id"] for r in store.get_reconciled_forecasts()}
    pending_ids = {r["forecast_id"] for r in store.get_pending_forecasts()}
    assert reconciled_ids == {pre_actual_rec.forecast_id}
    assert pending_ids == {post_actual_rec.forecast_id}


def test_live_monitoring_metrics_by_product_horizon_and_model_version(tmp_path: Path) -> None:
    store = ForecastLogStore(tmp_path / "forecast_log.db")

    r_ron95_h1_sarimax = _make_record(
        batch_id="b1",
        product_id="gasoline_ron95_iii",
        unit_code="VND/liter",
        horizon=1,
        model_version="sarimax-t31-tuned-v1",
        scenario_no_bog=20800.0,
    )
    r_fo_h2_xgb = _make_record(
        batch_id="b2",
        product_id="fuel_oil_35s",
        unit_code="VND/kg",
        horizon=2,
        model_version="xgboost-t31-tuned-v1",
        model_role="backup",
        latest_domestic_price=16000.0,
        scenario_no_bog=16300.0,
    )
    r_pending = _make_record(
        batch_id="b3",
        product_id="gasoline_ron95_iii",
        horizon=1,
        model_version="sarimax-t31-tuned-v1",
        target_effective_at_local="2026-01-22 15:00:00+07:00",
        scenario_no_bog=25000.0,
    )
    store.insert_many([r_ron95_h1_sarimax, r_fo_h2_xgb, r_pending])

    actuals = pd.DataFrame(
        [
            {
                "product_id": "gasoline_ron95_iii",
                "effective_at_local": "2026-01-08 15:00:00+07:00",
                "price_value": 20700.0,  # abs err = 100
            },
            {
                "product_id": "fuel_oil_35s",
                "effective_at_local": "2026-01-08 15:00:00+07:00",
                "price_value": 16000.0,  # abs err = 300
            },
        ]
    )
    reconcile_forecasts_with_actuals(store, actuals)

    metrics = compute_live_monitoring_metrics(store)
    assert metrics["counts"] == {"total": 3, "pending_actual": 1, "reconciled": 2}
    assert metrics["overall"]["valid_n"] == 2
    assert metrics["overall"]["mae"] == pytest.approx(200.0)
    assert metrics["overall"]["rmse"] == pytest.approx(223.6068, abs=1e-3)

    # by_product uses product's actual unit_code
    assert metrics["by_product"]["gasoline_ron95_iii"]["mae"] == 100.0
    assert metrics["by_product"]["gasoline_ron95_iii"]["unit"] == "VND/liter"
    assert metrics["by_product"]["fuel_oil_35s"]["mae"] == 300.0
    assert metrics["by_product"]["fuel_oil_35s"]["unit"] == "VND/kg"

    # by_horizon
    assert set(metrics["by_horizon"].keys()) == {"1", "2"}
    assert metrics["by_horizon"]["1"]["mae"] == 100.0
    assert metrics["by_horizon"]["2"]["mae"] == 300.0

    # by_model_version
    assert set(metrics["by_model_version"].keys()) == {
        "sarimax-t31-tuned-v1",
        "xgboost-t31-tuned-v1",
    }
    assert metrics["by_model_version"]["sarimax-t31-tuned-v1"]["mae"] == 100.0
    assert metrics["by_model_version"]["xgboost-t31-tuned-v1"]["mae"] == 300.0


def test_list_reconciliation_runs_history_order_and_types(tmp_path: Path) -> None:
    store = ForecastLogStore(tmp_path / "forecast_log.db")
    rec = _make_record(scenario_no_bog=20800.0)
    store.insert_record(rec)

    actuals = pd.DataFrame(
        [
            {
                "product_id": "gasoline_ron95_iii",
                "effective_at_local": "2026-01-08 15:00:00+07:00",
                "price_value": 20700.0,
            }
        ]
    )
    run1 = reconcile_forecasts_with_actuals(store, actuals)
    run2 = reconcile_forecasts_with_actuals(store, actuals)

    history = store.list_reconciliation_runs(limit=10)
    assert len(history) == 2
    assert history[0]["reconciliation_id"] == run2["reconciliation_id"]
    assert history[1]["reconciliation_id"] == run1["reconciliation_id"]
    assert history[0]["matched_count"] == 0  # idempotent second pass
    assert history[1]["matched_count"] == 1
    assert history[0]["total_reconciled_count"] == 1
    assert isinstance(history[0]["retrain_recommended"], bool)


def test_mysql_005_migration_sql_structure() -> None:
    sql_path = Path("database/mysql/005_forecast_monitoring_hardening.sql")
    assert sql_path.exists()
    content = sql_path.read_text(encoding="utf-8")
    for required_fragment in (
        "ALTER TABLE forecast_log",
        "ADD COLUMN trigger_fingerprint",
        "ADD COLUMN execution_duration_ms",
        "ADD COLUMN input_snapshot_json",
        "ADD COLUMN latest_domestic_effective_at_local",
        "idx_forecast_log_horizon_model (horizon, model_version)",
        "idx_forecast_log_trigger_fp (trigger_fingerprint, product_id)",
        "CREATE TABLE IF NOT EXISTS pipeline_execution_log",
        "ENGINE=InnoDB",
    ):
        assert required_fragment in content
