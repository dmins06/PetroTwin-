"""Unit tests for T41 Forecast Monitoring Hardening & Operational Resilience."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pandas as pd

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
    brent_usd_per_barrel: float = 76.0,
    usd_vnd_rate: float = 25400.0,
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
    error_metadata: dict | None = None,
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
        brent_usd_per_barrel=brent_usd_per_barrel,
        brent_observation_date="2026-01-06",
        usd_vnd_rate=usd_vnd_rate,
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
        error_metadata=error_metadata,
    )


def test_legacy_32_column_sqlite_migration_preserves_all_rows(tmp_path: Path) -> None:
    db_path = tmp_path / "legacy_32col.db"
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
            ) VALUES
            (
                'fc-hist-1', 'b-hist', '2026-01-01T10:00:00+00:00',
                '2026-01-04 15:00:00+07:00', 'gasoline_ron95_iii', 'VND/liter',
                1, 'petrotwin-m4-v1', '1.0.0', 'sarimax-t31-tuned-v1', 'primary',
                '28b22922e761cb08a8d8', 'legacy', 75.5, '2026-01-01', 25300.0,
                '2026-01-01', 20400.0, 20750.0, 'pending_actual'
            ),
            (
                'fc-hist-2', 'b-hist', '2026-01-02T10:00:00+00:00',
                '2026-01-04 15:00:00+07:00', 'diesel_005s', 'VND/liter',
                1, 'petrotwin-m4-v1', '1.0.0', 'sarimax-t31-tuned-v1', 'primary',
                '28b22922e761cb08a8d8', 'legacy', 75.8, '2026-01-02', 25320.0,
                '2026-01-02', 18400.0, 18600.0, 'pending_actual'
            );
            """
        )
        col_count = len(conn.execute("PRAGMA table_info(forecast_log)").fetchall())
        assert col_count == 32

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
        "latest_domestic_effective_at_local",
        "input_snapshot_json",
        "execution_duration_ms",
        "trigger_fingerprint",
        "error_metadata_json",
    }.issubset(cols)
    assert "pipeline_execution_log" in tables

    rows = store.list_forecasts()
    assert len(rows) == 2
    by_id = {r["forecast_id"]: r for r in rows}
    assert by_id["fc-hist-1"]["scenario_no_bog"] == 20750.0
    assert by_id["fc-hist-2"]["scenario_no_bog"] == 18600.0
    assert by_id["fc-hist-1"]["input_snapshot"] is None
    assert by_id["fc-hist-1"]["error_metadata"] is None


def test_hardening_fields_persistence_and_roundtrip_retrieval(tmp_path: Path) -> None:
    store = ForecastLogStore(tmp_path / "forecast_log.db")
    snapshot = {
        "brent_usd_per_barrel": 76.25,
        "usd_vnd_rate": 25410.0,
        "domestic_source": "comeco",
    }
    err_meta = {
        "bog_fallback_used": True,
        "warning_code": "BOG_LOW_CONFIDENCE",
    }
    rec = _make_record(
        latest_domestic_effective_at_local="2025-12-31 15:00:00+07:00",
        input_snapshot=snapshot,
        execution_duration_ms=745,
        trigger_fingerprint="fp-sha256-001",
        error_metadata=err_meta,
    )
    store.insert_record(rec)

    rows = store.list_forecasts()
    assert len(rows) == 1
    row = rows[0]
    assert row["latest_domestic_effective_at_local"] == "2025-12-31 15:00:00+07:00"
    assert row["input_snapshot"] == snapshot
    assert row["execution_duration_ms"] == 745
    assert row["trigger_fingerprint"] == "fp-sha256-001"
    assert row["error_metadata"] == err_meta
    assert "input_snapshot_json" not in row
    assert "error_metadata_json" not in row


def test_immutability_and_idempotent_update_reconciliation(tmp_path: Path) -> None:
    store = ForecastLogStore(tmp_path / "forecast_log.db")
    snapshot = {"brent_usd_per_barrel": 76.5, "usd_vnd_rate": 25450.0}
    rec = _make_record(
        brent_usd_per_barrel=76.5,
        usd_vnd_rate=25450.0,
        latest_domestic_price=20500.0,
        scenario_no_bog=20800.0,
        scenario_with_bog=20500.0,
        assumed_bog_amount=300.0,
        scenario_delta=-300.0,
        bog_probability=0.18,
        input_snapshot=snapshot,
    )
    store.insert_record(rec)

    ok_first = store.update_reconciliation(
        forecast_id=rec.forecast_id,
        actual_price=20700.0,
        actual_effective_at_local="2026-01-08 15:00:00+07:00",
        abs_error=100.0,
        squared_error=10000.0,
        pct_error=0.4831,
    )
    assert ok_first is True

    # Second attempt cannot overwrite actual_price or abs_error
    ok_second = store.update_reconciliation(
        forecast_id=rec.forecast_id,
        actual_price=29999.0,
        actual_effective_at_local="2026-01-09 15:00:00+07:00",
        abs_error=9199.0,
        squared_error=84621601.0,
        pct_error=30.6644,
    )
    assert ok_second is False

    stored = store.list_forecasts()[0]
    assert stored["status"] == "reconciled"
    assert stored["scenario_no_bog"] == 20800.0
    assert stored["scenario_with_bog"] == 20500.0
    assert stored["brent_usd_per_barrel"] == 76.5
    assert stored["usd_vnd_rate"] == 25450.0
    assert stored["latest_domestic_price"] == 20500.0
    assert stored["input_snapshot"] == snapshot
    assert stored["actual_price"] == 20700.0
    assert stored["abs_error"] == 100.0


def test_causal_guard_rejects_pre_origin_actuals_and_tracks_counts(tmp_path: Path) -> None:
    store = ForecastLogStore(tmp_path / "forecast_log.db")

    # Forecast issued AFTER official price effective time (16:00+07 = 09:00 UTC > 08:00 UTC)
    non_causal = _make_record(
        batch_id="b-non-causal",
        forecasted_at_utc="2026-01-08T09:00:00+00:00",
        target_effective_at_local="2026-01-08 15:00:00+07:00",
        scenario_no_bog=20900.0,
    )
    store.insert_record(non_causal)

    actuals = pd.DataFrame(
        [
            {
                "product_id": "gasoline_ron95_iii",
                "effective_at_local": "2026-01-08 15:00:00+07:00",
                "price_value": 20700.0,
            }
        ]
    )
    res_rejected = reconcile_forecasts_with_actuals(store, actuals, tolerance_hours=48.0)
    assert res_rejected["newly_matched_count"] == 0
    assert res_rejected["rejected_non_causal_count"] == 1
    assert res_rejected["skipped_no_match_count"] == 0
    assert store.get_pending_forecasts()[0]["status"] == "pending_actual"

    # Now add a causal forecast (issued BEFORE 2026-01-08 15:00+07) + an unmatched product forecast
    causal = _make_record(
        batch_id="b-causal",
        forecasted_at_utc="2026-01-08T03:00:00+00:00",
        target_effective_at_local="2026-01-08 15:00:00+07:00",
        scenario_no_bog=20800.0,
    )
    unmatched = _make_record(
        batch_id="b-no-actual",
        product_id="diesel_005s",
        forecasted_at_utc="2026-01-08T03:00:00+00:00",
        target_effective_at_local="2026-01-08 15:00:00+07:00",
        scenario_no_bog=18800.0,
    )
    store.insert_many([causal, unmatched])

    res_mixed = reconcile_forecasts_with_actuals(store, actuals, tolerance_hours=48.0)
    assert res_mixed["newly_matched_count"] == 1
    assert res_mixed["rejected_non_causal_count"] == 1
    assert res_mixed["skipped_no_match_count"] == 1


def test_idempotent_duplicate_reconciliation_run(tmp_path: Path) -> None:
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
    first = reconcile_forecasts_with_actuals(store, actuals)
    second = reconcile_forecasts_with_actuals(store, actuals)

    assert first["newly_matched_count"] == 1
    assert second["newly_matched_count"] == 0
    assert second["rejected_non_causal_count"] == 0
    assert second["skipped_no_match_count"] == 0


def test_metrics_breakdowns_and_pipeline_health_and_run_history(tmp_path: Path) -> None:
    store = ForecastLogStore(tmp_path / "forecast_log.db")

    r1 = _make_record(
        batch_id="b1",
        product_id="gasoline_ron95_iii",
        unit_code="VND/liter",
        horizon=1,
        model_version="sarimax-t31-tuned-v1",
        scenario_no_bog=20800.0,
    )
    r2 = _make_record(
        batch_id="b2",
        product_id="fuel_oil_35s",
        unit_code="VND/kg",
        horizon=2,
        model_version="xgboost-t31-tuned-v1",
        model_role="backup",
        latest_domestic_price=16000.0,
        scenario_no_bog=16300.0,
    )
    store.insert_many([r1, r2])

    store.log_pipeline_execution(
        job_type="forecast_trigger",
        started_at_utc="2026-01-06T08:00:00+00:00",
        finished_at_utc="2026-01-06T08:00:01+00:00",
        duration_ms=420,
        status="success",
        trigger_reason="brent_updated",
        trigger_fingerprint="fp-1",
    )
    store.log_pipeline_execution(
        job_type="reconciliation",
        started_at_utc="2026-01-07T09:00:00+00:00",
        finished_at_utc="2026-01-07T09:00:02+00:00",
        duration_ms=1500,
        status="failed",
        trigger_reason="scheduled",
        retry_count=2,
        error_message="Connection timeout loading official prices",
    )

    actuals = pd.DataFrame(
        [
            {
                "product_id": "gasoline_ron95_iii",
                "effective_at_local": "2026-01-08 15:00:00+07:00",
                "price_value": 20700.0,
            },
            {
                "product_id": "fuel_oil_35s",
                "effective_at_local": "2026-01-08 15:00:00+07:00",
                "price_value": 16000.0,
            },
        ]
    )
    reconcile_forecasts_with_actuals(store, actuals)

    metrics = compute_live_monitoring_metrics(store)
    assert metrics["by_product"]["gasoline_ron95_iii"]["mae"] == 100.0
    assert metrics["by_product"]["fuel_oil_35s"]["mae"] == 300.0
    assert metrics["by_horizon"]["1"]["mae"] == 100.0
    assert metrics["by_horizon"]["2"]["mae"] == 300.0
    assert metrics["by_model_version"]["sarimax-t31-tuned-v1"]["mae"] == 100.0
    assert metrics["by_model_version"]["xgboost-t31-tuned-v1"]["mae"] == 300.0

    combo_key = "gasoline_ron95_iii|h=1|sarimax-t31-tuned-v1"
    assert combo_key in metrics["by_product_horizon_model"]
    assert metrics["by_product_horizon_model"][combo_key]["mae"] == 100.0
    assert metrics["by_product_horizon_model"][combo_key]["horizon"] == 1

    health = metrics["pipeline_health"]
    assert health["total_runs"] == 2
    assert health["failed_runs"] == 1
    assert health["success_runs"] == 1
    assert health["last_error"] == "Connection timeout loading official prices"

    runs = store.list_reconciliation_runs(limit=10)
    assert len(runs) == 1
    assert runs[0]["matched_count"] == 2
    assert runs[0]["total_reconciled_count"] == 2

    failed_execs = store.list_pipeline_executions(status="failed", limit=10)
    assert len(failed_execs) == 1
    assert failed_execs[0]["retry_count"] == 2


def test_mysql_005_migration_contains_all_hardening_ddl() -> None:
    sql_path = Path("database/mysql/005_forecast_monitoring_hardening.sql")
    assert sql_path.exists()
    content = sql_path.read_text(encoding="utf-8")
    for fragment in (
        "ALTER TABLE forecast_log",
        "latest_domestic_effective_at_local",
        "input_snapshot_json",
        "execution_duration_ms",
        "trigger_fingerprint",
        "error_metadata_json",
        "(horizon, model_version)",
        "(trigger_fingerprint, product_id)",
        "CREATE TABLE IF NOT EXISTS pipeline_execution_log",
    ):
        assert fragment in content
