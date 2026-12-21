"""Unit & optional live integration tests for PetroTwin TiDB Cloud / MySQL database layer."""

from __future__ import annotations

import os
import ssl
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.pool import StaticPool

from petrotwin.db.migrations import (
    MigrationChecksumError,
    discover_migrations,
    run_migrations,
    split_sql_statements,
)
from petrotwin.db.tidb import (
    DatabaseConfig,
    TiDBForecastLogStore,
    build_ssl_context,
    create_forecast_log_store,
    create_tidb_engine,
    is_tidb_configured,
)
from petrotwin.monitoring.forecast_log import ForecastLogRecord, ForecastLogStore


def _create_sqlite_emulated_tidb_engine():
    """In-memory SQLAlchemy engine with 004+005 columns for unit-testing TiDBForecastLogStore SQL.

    NOTE: This verifies SQLAlchemy Core query logic and store contracts offline;
    it is NOT a live TiDB Cloud verification (see test_live_tidb_connection_and_roundtrip).
    """
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        future=True,
    )
    with engine.begin() as conn:
        conn.execute(
            text(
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
                    trigger_fingerprint TEXT NULL,
                    execution_duration_ms INTEGER NULL,
                    brent_usd_per_barrel REAL NOT NULL,
                    brent_observation_date TEXT NOT NULL,
                    usd_vnd_rate REAL NOT NULL,
                    fx_observation_date TEXT NOT NULL,
                    input_snapshot_json TEXT NULL,
                    latest_domestic_price REAL NULL,
                    latest_domestic_effective_at_local TEXT NULL,
                    scenario_no_bog REAL NOT NULL,
                    scenario_with_bog REAL NULL,
                    assumed_bog_amount REAL NULL,
                    scenario_delta REAL NULL,
                    bog_probability REAL NULL,
                    bog_predicted_label TEXT NULL,
                    explanation_json TEXT NULL,
                    actual_price REAL NULL,
                    actual_effective_at_local TEXT NULL,
                    abs_error REAL NULL,
                    squared_error REAL NULL,
                    pct_error REAL NULL,
                    reconciled_at_utc TEXT NULL,
                    status TEXT NOT NULL DEFAULT 'pending_actual',
                    error_metadata_json TEXT NULL
                )
                """
            )
        )
        conn.execute(
            text(
                """
                CREATE TABLE forecast_reconciliation_run (
                    reconciliation_id TEXT PRIMARY KEY,
                    reconciled_at_utc TEXT NOT NULL,
                    matched_count INTEGER NOT NULL,
                    total_reconciled_count INTEGER NOT NULL,
                    mae REAL NULL,
                    rmse REAL NULL,
                    mape REAL NULL,
                    directional_accuracy REAL NULL,
                    retrain_recommended INTEGER NOT NULL DEFAULT 0,
                    notes TEXT NULL
                )
                """
            )
        )
        conn.execute(
            text(
                """
                CREATE TABLE pipeline_execution_log (
                    run_id TEXT PRIMARY KEY,
                    job_type TEXT NOT NULL,
                    started_at_utc TEXT NOT NULL,
                    finished_at_utc TEXT NULL,
                    duration_ms INTEGER NULL,
                    status TEXT NOT NULL,
                    trigger_reason TEXT NULL,
                    trigger_fingerprint TEXT NULL,
                    batch_id TEXT NULL,
                    error_message TEXT NULL,
                    retry_count INTEGER NOT NULL DEFAULT 0
                )
                """
            )
        )
    return engine


def test_database_config_from_unified_env_and_url() -> None:
    assert DatabaseConfig.from_env({}) is None
    assert is_tidb_configured({}) is False

    cfg = DatabaseConfig.from_env(
        {
            "PETROTWIN_DB_HOST": "gateway01.ap-southeast-1.prod.aws.tidbcloud.com",
            "PETROTWIN_DB_PORT": "4000",
            "PETROTWIN_DB_NAME": "petrotwin",
            "PETROTWIN_DB_USER": "user.root",
            "PETROTWIN_DB_PASSWORD": "secret",
            "PETROTWIN_DB_SSL": "true",
        }
    )
    assert cfg is not None
    assert cfg.host == "gateway01.ap-southeast-1.prod.aws.tidbcloud.com"
    assert cfg.port == 4000
    assert cfg.ssl_required is True
    assert cfg.to_sqlalchemy_url().drivername == "mysql+pymysql"

    # DATABASE_URL fallback parses into the same DatabaseConfig
    url_cfg = DatabaseConfig.from_env(
        {"DATABASE_URL": "mysql+pymysql://u:p@db.tidbcloud.com:4000/petrotwin?ssl_verify_cert=true"}
    )
    assert url_cfg is not None
    assert url_cfg.host == "db.tidbcloud.com"
    assert url_cfg.port == 4000
    assert url_cfg.ssl_required is True

    # PETROTWIN_USE_SQLITE overrides cleanly for tests
    assert DatabaseConfig.from_env({"PETROTWIN_DB_HOST": "x", "PETROTWIN_USE_SQLITE": "true"}) is None


def test_build_ssl_context_enforces_strict_verification(tmp_path: Path) -> None:
    ctx = build_ssl_context(None)
    assert ctx.check_hostname is True
    assert ctx.verify_mode == ssl.CERT_REQUIRED

    with pytest.raises(FileNotFoundError, match="CA certificate bundle not found"):
        build_ssl_context(str(tmp_path / "missing-ca.pem"))


def test_create_tidb_engine_and_factory_sqlite_fallback(tmp_path: Path) -> None:
    cfg = DatabaseConfig(
        host="gateway01.example.tidbcloud.com",
        port=4000,
        database="petrotwin",
        user="u",
        password="p",
        ssl_required=True,
        ssl_ca=None,
    )
    engine = create_tidb_engine(cfg)
    try:
        assert engine.url.drivername == "mysql+pymysql"
        assert engine.pool._pre_ping is True
    finally:
        engine.dispose()

    store = create_forecast_log_store(tmp_path / "local.db", env={})
    assert isinstance(store, ForecastLogStore)
    assert store.ping() is True
    store.close()


def test_tidb_forecast_log_store_crud_reconcile_and_pipeline_log() -> None:
    engine = _create_sqlite_emulated_tidb_engine()
    store = TiDBForecastLogStore(engine)
    try:
        assert store.ping() is True
        rec = ForecastLogRecord.create(
            batch_id="batch-1",
            forecasted_at_utc="2026-03-01T08:00:00+00:00",
            target_effective_at_local="2026-03-05T15:00:00+07:00",
            product_id="gasoline_e5_ron92_ii",
            unit_code="VND/liter",
            horizon=1,
            package_id="petrotwin-m4-v1",
            package_version="1.0.0",
            model_version="sarimax-t31-tuned-v1",
            model_role="primary",
            dataset_run_id="run-1",
            trigger_source="api_on_demand",
            trigger_fingerprint="fp-abc123",
            execution_duration_ms=42,
            brent_usd_per_barrel=80.5,
            brent_observation_date="2026-02-28",
            usd_vnd_rate=25400.0,
            fx_observation_date="2026-02-28",
            latest_domestic_price=20000.0,
            scenario_no_bog=20500.0,
            scenario_with_bog=19500.0,
            assumed_bog_amount=1000.0,
            scenario_delta=-1000.0,
            bog_probability=0.05,
            bog_predicted_label="NO_SPEND",
            explanation={"status": "unavailable"},
        )
        fid = store.insert_record(rec)
        assert store.has_trigger_fingerprint("fp-abc123") is True
        assert store.has_trigger_fingerprint("fp-missing") is False
        assert store.count_summary() == {"total": 1, "pending_actual": 1, "reconciled": 0}

        # Immutable reconciliation: first succeeds, second is idempotent no-op
        assert (
            store.update_reconciliation(
                forecast_id=fid,
                actual_price=20400.0,
                actual_effective_at_local="2026-03-05T15:00:00+07:00",
                abs_error=100.0,
                squared_error=10000.0,
                pct_error=0.49,
                reconciled_at_utc="2026-03-05T09:00:00+00:00",
            )
            is True
        )
        assert (
            store.update_reconciliation(
                forecast_id=fid,
                actual_price=99999.0,
                actual_effective_at_local="2026-03-05T15:00:00+07:00",
                abs_error=1.0,
                squared_error=1.0,
                pct_error=0.01,
                reconciled_at_utc="2026-03-06T09:00:00+00:00",
            )
            is False
        )
        reconciled = store.get_reconciled_forecasts(product_id="gasoline_e5_ron92_ii")
        assert len(reconciled) == 1
        assert reconciled[0]["actual_price"] == 20400.0
        assert reconciled[0]["explanation"] == {"status": "unavailable"}

        store.log_reconciliation_run(
            reconciliation_id="rec-1",
            reconciled_at_utc="2026-03-05T09:00:00+00:00",
            matched_count=1,
            total_reconciled_count=1,
            mae=100.0,
            rmse=100.0,
            mape=0.49,
            directional_accuracy=1.0,
            retrain_recommended=False,
            notes="unit test",
        )
        runs = store.list_reconciliation_runs(limit=10)
        assert len(runs) == 1
        assert runs[0]["retrain_recommended"] is False

        store.log_pipeline_execution(
            run_id="pipe-1",
            job_type="forecast_trigger",
            started_at_utc="2026-03-05T08:00:00+00:00",
            finished_at_utc="2026-03-05T08:00:02+00:00",
            duration_ms=2000,
            status="success",
            trigger_reason="brent_changed",
            trigger_fingerprint="fp-abc123",
            batch_id="batch-1",
            retry_count=0,
        )
        execs = store.list_pipeline_executions(job_type="forecast_trigger")
        assert len(execs) == 1
        assert execs[0]["status"] == "success"
    finally:
        store.close()


def test_discover_migrations_order_and_runner_idempotency(tmp_path: Path) -> None:
    repo_migs = discover_migrations("database/mysql")
    assert [m.version for m in repo_migs] == ["001", "002", "003", "004", "005", "006", "007"]
    assert all(len(split_sql_statements(m.sql)) >= 1 for m in repo_migs)

    # Test idempotent tracking + checksum drift guard against mock SQLAlchemy engine
    mig_dir = tmp_path / "migs"
    mig_dir.mkdir()
    (mig_dir / "001_first.sql").write_text("CREATE TABLE t1 (id INT);", encoding="utf-8")

    conn = MagicMock()
    applied_rows: list[dict[str, str]] = []

    def _exec(stmt, params=None):
        sql_str = str(stmt)
        res = MagicMock()
        if "SELECT version, checksum_sha256 FROM schema_migrations" in sql_str:
            res.mappings.return_value.all.return_value = list(applied_rows)
        elif "INSERT INTO schema_migrations" in sql_str and params:
            applied_rows.append(
                {"version": params["version"], "checksum_sha256": params["checksum"]}
            )
        return res

    conn.execute.side_effect = _exec
    engine = MagicMock()
    engine.begin.return_value.__enter__.return_value = conn

    first = run_migrations(engine, migrations_dir=mig_dir, dry_run=False)
    assert first["applied"] == ["001_first.sql"]
    assert first["skipped"] == []

    second = run_migrations(engine, migrations_dir=mig_dir, dry_run=False)
    assert second["applied"] == []
    assert second["skipped"] == ["001_first.sql"]

    # Mutate file -> checksum drift must raise MigrationChecksumError
    (mig_dir / "001_first.sql").write_text("CREATE TABLE t1 (id BIGINT);", encoding="utf-8")
    with pytest.raises(MigrationChecksumError, match="Checksum mismatch"):
        run_migrations(engine, migrations_dir=mig_dir, dry_run=False)


@pytest.mark.skipif(
    os.getenv("PETROTWIN_LIVE_TIDB_TEST", "").strip() != "1"
    or not os.getenv("PETROTWIN_DB_HOST")
    or not os.getenv("PETROTWIN_DB_PASSWORD"),
    reason="Live TiDB Cloud integration test requires PETROTWIN_LIVE_TIDB_TEST=1 and PETROTWIN_DB_* credentials.",
)
def test_live_tidb_connection_and_roundtrip() -> None:
    cfg = DatabaseConfig.from_env()
    assert cfg is not None
    store = TiDBForecastLogStore.from_config(cfg)
    try:
        assert store.ping() is True
    finally:
        store.close()
