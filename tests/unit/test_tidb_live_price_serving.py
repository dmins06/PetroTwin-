"""Tests for TiDB read-only domestic fuel price serving, SQLite CSV fallback, and fail-closed errors."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.pool import StaticPool

from backend.app.main import create_app
from backend.app.service import PetroTwinForecastService
from petrotwin.db.tidb import TiDBForecastLogStore
from petrotwin.monitoring.forecast_log import ForecastLogStore
from tests.unit.test_t33_q6_and_api import _make_service


def _create_emulated_tidb_engine_with_views(*, populate: bool = True):
    """Create an in-memory SQLAlchemy engine emulating TiDB tables and current views."""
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
        conn.execute(
            text(
                """
                CREATE TABLE training_job (
                    job_id TEXT PRIMARY KEY,
                    event_fingerprint TEXT NOT NULL UNIQUE,
                    changed_sources_json TEXT NOT NULL,
                    dataset_run_id TEXT NULL,
                    status TEXT NOT NULL DEFAULT 'queued',
                    attempt_count INTEGER NOT NULL DEFAULT 0,
                    max_attempts INTEGER NOT NULL DEFAULT 3,
                    lock_owner TEXT NULL,
                    created_at_utc TEXT NOT NULL,
                    started_at_utc TEXT NULL,
                    finished_at_utc TEXT NULL,
                    error_message TEXT NULL
                )
                """
            )
        )
        conn.execute(
            text(
                """
                CREATE TABLE training_run (
                    training_run_id TEXT PRIMARY KEY,
                    job_id TEXT NULL,
                    started_at_utc TEXT NOT NULL,
                    finished_at_utc TEXT NULL,
                    dataset_run_id TEXT NOT NULL,
                    candidate_package_id TEXT NOT NULL,
                    candidate_package_dir TEXT NOT NULL,
                    sarimax_mae REAL NULL,
                    sarimax_rmse REAL NULL,
                    xgboost_mae REAL NULL,
                    xgboost_rmse REAL NULL,
                    challenger_mae REAL NULL,
                    challenger_rmse REAL NULL,
                    champion_mae REAL NULL,
                    champion_rmse REAL NULL,
                    eval_valid_n INTEGER NOT NULL DEFAULT 0,
                    covered_products_json TEXT NOT NULL,
                    promotion_approved INTEGER NOT NULL DEFAULT 0,
                    promotion_reason TEXT NULL,
                    status TEXT NOT NULL,
                    metrics_json TEXT NULL,
                    error_message TEXT NULL
                )
                """
            )
        )
        conn.execute(
            text(
                """
                CREATE TABLE model_registry (
                    registry_entry_id TEXT PRIMARY KEY,
                    package_id TEXT NOT NULL,
                    package_version TEXT NOT NULL,
                    package_dir TEXT NOT NULL,
                    artifact_uri TEXT NULL,
                    artifact_sha256 TEXT NULL,
                    dataset_run_id TEXT NOT NULL,
                    manifest_sha256 TEXT NOT NULL,
                    role_state TEXT NOT NULL,
                    promoted_at_utc TEXT NOT NULL,
                    notes TEXT NULL
                )
                """
            )
        )
        conn.execute(
            text(
                """
                CREATE TABLE dataset_current_pointer (
                    singleton_id INTEGER PRIMARY KEY,
                    run_id TEXT NOT NULL,
                    updated_at_utc TEXT NOT NULL
                )
                """
            )
        )
        conn.execute(
            text(
                """
                CREATE TABLE fuel_price_observation (
                    run_id TEXT NOT NULL,
                    product_id TEXT NOT NULL,
                    source_record_date TEXT NOT NULL,
                    effective_at_local TEXT NOT NULL,
                    local_timezone TEXT NOT NULL DEFAULT 'Asia/Ho_Chi_Minh',
                    snapshot_id TEXT NOT NULL,
                    price_value REAL NULL,
                    unit_code TEXT NOT NULL,
                    PRIMARY KEY (run_id, product_id, effective_at_local, snapshot_id)
                )
                """
            )
        )
        conn.execute(
            text(
                """
                CREATE TABLE fuel_market_panel (
                    run_id TEXT NOT NULL,
                    product_id TEXT NOT NULL,
                    effective_at_local TEXT NOT NULL,
                    local_timezone TEXT NOT NULL DEFAULT 'Asia/Ho_Chi_Minh',
                    target_snapshot_id TEXT NOT NULL,
                    price_value REAL NULL,
                    unit_code TEXT NOT NULL,
                    brent_usd_per_barrel REAL NULL,
                    usd_vnd_rate REAL NULL,
                    PRIMARY KEY (run_id, product_id, effective_at_local, target_snapshot_id)
                )
                """
            )
        )
        conn.execute(
            text(
                """
                CREATE TABLE market_observation (
                    run_id TEXT NOT NULL,
                    series_id TEXT NOT NULL,
                    observation_date TEXT NOT NULL,
                    snapshot_id TEXT NOT NULL,
                    value REAL NULL,
                    unit_code TEXT NOT NULL,
                    observation_status TEXT NOT NULL,
                    retrieved_at_utc TEXT NULL,
                    PRIMARY KEY (run_id, series_id, observation_date, snapshot_id)
                )
                """
            )
        )
        conn.execute(
            text(
                """
                CREATE VIEW v_current_fuel_price_observation AS
                SELECT o.*
                FROM fuel_price_observation o
                JOIN dataset_current_pointer c
                  ON c.singleton_id = 1 AND c.run_id = o.run_id
                """
            )
        )
        conn.execute(
            text(
                """
                CREATE VIEW v_current_fuel_market_panel AS
                SELECT p.*
                FROM fuel_market_panel p
                JOIN dataset_current_pointer c
                  ON c.singleton_id = 1 AND c.run_id = p.run_id
                """
            )
        )
        conn.execute(
            text(
                """
                CREATE VIEW v_current_market_observation AS
                SELECT m.*
                FROM market_observation m
                JOIN dataset_current_pointer c
                  ON c.singleton_id = 1 AND c.run_id = m.run_id
                """
            )
        )

        if populate:
            conn.execute(
                text(
                    """
                    INSERT INTO dataset_current_pointer (singleton_id, run_id, updated_at_utc)
                    VALUES (1, 'run-current-20261203', '2026-12-03 08:30:00')
                    """
                )
            )
            # Stale historical run (must NOT be returned by v_current_* views)
            conn.execute(
                text(
                    """
                    INSERT INTO fuel_price_observation
                        (run_id, product_id, source_record_date, effective_at_local, local_timezone, snapshot_id, price_value, unit_code)
                    VALUES
                        ('run-old-20261022', 'gasoline_e5_ron92_ii', '2026-10-22', '2026-10-22 15:00:00', 'Asia/Ho_Chi_Minh', 'snap-old', 19999.0, 'VND/liter')
                    """
                )
            )
            # Current run observations (earlier period + latest 2026-12-03 period)
            conn.execute(
                text(
                    """
                    INSERT INTO fuel_price_observation
                        (run_id, product_id, source_record_date, effective_at_local, local_timezone, snapshot_id, price_value, unit_code)
                    VALUES
                        ('run-current-20261203', 'gasoline_e10_ron95_iii', '2026-11-26', '2026-11-26 15:00:00', 'Asia/Ho_Chi_Minh', 'snap-a', 18300.0, 'VND/liter'),
                        ('run-current-20261203', 'gasoline_e5_ron92_ii',   '2026-11-26', '2026-11-26 15:00:00', 'Asia/Ho_Chi_Minh', 'snap-a', 17600.0, 'VND/liter'),
                        ('run-current-20261203', 'gasoline_e10_ron95_iii', '2026-12-03', '2026-12-03 15:00:00', 'Asia/Ho_Chi_Minh', 'snap-b', 18580.0, 'VND/liter'),
                        ('run-current-20261203', 'gasoline_e5_ron92_ii',   '2026-12-03', '2026-12-03 15:00:00', 'Asia/Ho_Chi_Minh', 'snap-b', 17840.0, 'VND/liter'),
                        ('run-current-20261203', 'diesel_0001s_v',         '2026-12-03', '2026-12-03 15:00:00', 'Asia/Ho_Chi_Minh', 'snap-b', 26880.0, 'VND/liter'),
                        ('run-current-20261203', 'diesel_005s_ii',         '2026-12-03', '2026-12-03 15:00:00', 'Asia/Ho_Chi_Minh', 'snap-b', 24780.0, 'VND/liter')
                    """
                )
            )
            # Market panel rows keyed by (run_id, product_id, effective_at_local, target_snapshot_id)
            # Include an extra mismatched snapshot row to prove join respects target_snapshot_id.
            conn.execute(
                text(
                    """
                    INSERT INTO fuel_market_panel
                        (run_id, product_id, effective_at_local, local_timezone, target_snapshot_id, price_value, unit_code, brent_usd_per_barrel, usd_vnd_rate)
                    VALUES
                        ('run-current-20261203', 'gasoline_e5_ron92_ii', '2026-11-26 15:00:00', 'Asia/Ho_Chi_Minh', 'snap-a',     17600.0, 'VND/liter', 73.25, 25310.0),
                        ('run-current-20261203', 'gasoline_e5_ron92_ii', '2026-11-26 15:00:00', 'Asia/Ho_Chi_Minh', 'snap-other', 17600.0, 'VND/liter', 99.99, 99999.0),
                        ('run-current-20261203', 'gasoline_e5_ron92_ii', '2026-12-03 15:00:00', 'Asia/Ho_Chi_Minh', 'snap-b',     17840.0, 'VND/liter', 74.80, 25420.0)
                    """
                )
            )
            # Market observations (including an old run and an explicit 'missing' Brent row)
            conn.execute(
                text(
                    """
                    INSERT INTO market_observation
                        (run_id, series_id, observation_date, snapshot_id, value, unit_code, observation_status, retrieved_at_utc)
                    VALUES
                        ('run-old-20261022',     'brent_dated_usd_bbl',   '2026-10-20', 'snap-old', 65.00,   'USD/bbl', 'observed', '2026-10-21T03:00:00Z'),
                        ('run-current-20261203', 'brent_dated_usd_bbl',   '2026-12-06', 'snap-m1',  78.45,   'USD/bbl', 'observed', '2026-12-07T03:00:00Z'),
                        ('run-current-20261203', 'brent_dated_usd_bbl',   '2026-12-07', 'snap-m2',  NULL,    'USD/bbl', 'missing',  '2026-12-08T03:00:00Z'),
                        ('run-current-20261203', 'usd_vnd_sbv_reference', '2026-12-07', 'snap-m1',  25695.0, 'VND/USD', 'observed', '2026-12-07T11:52:16Z')
                    """
                )
            )

    return engine


def _make_tidb_service(
    tmp_path: Path,
    *,
    populate: bool = True,
) -> tuple[PetroTwinForecastService, TestClient]:
    svc = _make_service(tmp_path)
    svc.store.close()
    engine = _create_emulated_tidb_engine_with_views(populate=populate)
    svc.store = TiDBForecastLogStore(engine)
    app = create_app(service=svc)
    return svc, TestClient(app)


def test_tidb_products_history_freshness_and_forecast_use_current_views(tmp_path: Path) -> None:
    svc, client = _make_tidb_service(tmp_path, populate=True)
    try:
        # 1. /api/v1/products returns latest prices, units, and effective date from TiDB view
        prod_resp = client.get("/api/v1/products")
        assert prod_resp.status_code == 200
        products_by_id = {p["product_id"]: p for p in prod_resp.json()["products"]}
        assert products_by_id["gasoline_e10_ron95_iii"]["latest_price"] == 18580.0
        assert products_by_id["gasoline_e5_ron92_ii"]["latest_price"] == 17840.0
        assert products_by_id["diesel_0001s_v"]["latest_price"] == 26880.0
        assert products_by_id["diesel_005s_ii"]["latest_price"] == 24780.0
        for pid in ("gasoline_e10_ron95_iii", "gasoline_e5_ron92_ii", "diesel_0001s_v", "diesel_005s_ii"):
            assert products_by_id[pid]["unit_code"] == "VND/liter"
            assert products_by_id[pid]["latest_effective_at_local"] == "2026-12-03T15:00:00+07:00"
        # latest_market comes from TiDB v_current_market_observation (ignoring 'missing' rows)
        latest_market = prod_resp.json()["latest_market"]
        assert latest_market["brent_usd_per_barrel"] == 78.45
        assert latest_market["brent_observation_date"] == "2026-12-06"
        assert latest_market["usd_vnd_rate"] == 25695.0
        assert latest_market["fx_observation_date"] == "2026-12-07"

        # 2. /api/v1/forecasts/history uses TiDB actuals + exact snapshot-keyed Brent/FX join
        hist_e5 = client.get("/api/v1/forecasts/history", params={"product_id": "gasoline_e5_ron92_ii"})
        assert hist_e5.status_code == 200
        actuals_e5 = hist_e5.json()["official_actuals"]
        assert len(actuals_e5) == 2
        assert actuals_e5[0]["effective_at_local"] == "2026-11-26T15:00:00+07:00"
        assert actuals_e5[0]["price_value"] == 17600.0
        assert actuals_e5[0]["brent_usd_per_barrel"] == 73.25
        assert actuals_e5[0]["usd_vnd_rate"] == 25310.0
        assert actuals_e5[1]["effective_at_local"] == "2026-12-03T15:00:00+07:00"
        assert actuals_e5[1]["price_value"] == 17840.0
        assert actuals_e5[1]["brent_usd_per_barrel"] == 74.80
        assert actuals_e5[1]["usd_vnd_rate"] == 25420.0

        # Product without market panel row still returns observation with None Brent/FX
        hist_d = client.get("/api/v1/forecasts/history", params={"product_id": "diesel_0001s_v"})
        assert hist_d.status_code == 200
        actuals_d = hist_d.json()["official_actuals"]
        assert len(actuals_d) == 1
        assert actuals_d[0]["price_value"] == 26880.0
        assert actuals_d[0]["brent_usd_per_barrel"] is None
        assert actuals_d[0]["usd_vnd_rate"] is None

        # 3. Domestic, Brent, and FX freshness come from TiDB current views, not old CSVs
        freshness = svc.get_freshness()
        dom = freshness["sources"]["domestic_fuel"]
        brent_f = freshness["sources"]["brent"]
        fx_f = freshness["sources"]["fx"]
        assert dom["latest_date"] == "2026-12-03"
        assert dom["status"] in {"fresh", "stale"}
        assert brent_f["latest_date"] == "2026-12-06"
        assert brent_f["ingested_at_utc"] == "2026-12-07T03:00:00Z"
        assert fx_f["latest_date"] == "2026-12-07"
        assert fx_f["ingested_at_utc"] == "2026-12-07T11:52:16Z"

        status_resp = client.get("/status")
        assert status_resp.status_code == 200
        status_sources = status_resp.json()["freshness"]["sources"]
        assert status_sources["domestic_fuel"]["latest_date"] == "2026-12-03"
        assert status_sources["brent"]["latest_date"] == "2026-12-06"
        assert status_sources["fx"]["latest_date"] == "2026-12-07"

        # 4. /api/v1/forecast without explicit Brent/FX uses TiDB v_current_market_observation
        fc_resp = client.post(
            "/api/v1/forecast",
            json={
                "product_ids": ["gasoline_e10_ron95_iii", "gasoline_e5_ron92_ii", "diesel_0001s_v", "diesel_005s_ii"],
                "persist_to_log": True,
            },
        )
        assert fc_resp.status_code == 200
        inputs_used = fc_resp.json()["inputs_used"]
        assert inputs_used["brent_usd_per_barrel"] == 78.45
        assert inputs_used["brent_observation_date"] == "2026-12-06"
        assert inputs_used["usd_vnd_rate"] == 25695.0
        assert inputs_used["fx_observation_date"] == "2026-12-07"
        fc_by_id = {f["product_id"]: f for f in fc_resp.json()["forecasts"]}
        assert fc_by_id["gasoline_e10_ron95_iii"]["latest_domestic_price"] == 18580.0
        assert fc_by_id["gasoline_e5_ron92_ii"]["latest_domestic_price"] == 17840.0
        assert fc_by_id["diesel_0001s_v"]["latest_domestic_price"] == 26880.0
        assert fc_by_id["diesel_005s_ii"]["latest_domestic_price"] == 24780.0
    finally:
        svc.close()


def test_sqlite_dev_mode_keeps_csv_fallback(tmp_path: Path) -> None:
    svc = _make_service(tmp_path)
    assert isinstance(svc.store, ForecastLogStore)
    client = TestClient(create_app(service=svc))
    try:
        prod_resp = client.get("/api/v1/products")
        assert prod_resp.status_code == 200
        assert len(prod_resp.json()["products"]) >= 4

        hist_resp = client.get("/api/v1/forecasts/history", params={"product_id": "gasoline_e5_ron92_ii"})
        assert hist_resp.status_code == 200
        assert len(hist_resp.json()["official_actuals"]) > 0

        freshness = svc.get_freshness()
        assert freshness["sources"]["domestic_fuel"]["latest_date"] is not None
    finally:
        svc.close()


def test_tidb_empty_view_returns_service_error_without_csv_fallback(tmp_path: Path) -> None:
    svc, client = _make_tidb_service(tmp_path, populate=False)
    try:
        for method, path, kwargs in (
            ("GET", "/api/v1/products", {}),
            ("GET", "/api/v1/forecasts/history", {}),
            ("GET", "/api/v1/forecasts/history", {"params": {"product_id": "gasoline_e5_ron92_ii"}}),
            ("GET", "/status", {}),
            (
                "POST",
                "/api/v1/forecast",
                {
                    "json": {
                        "product_ids": ["gasoline_e5_ron92_ii"],
                        "brent_usd_per_barrel": 74.8,
                        "brent_observation_date": "2026-12-02",
                        "usd_vnd_rate": 25420.0,
                        "fx_observation_date": "2026-12-02",
                        "persist_to_log": False,
                    }
                },
            ),
        ):
            resp = client.request(method, path, **kwargs)
            assert resp.status_code == 503, f"Expected 503 for {method} {path}, got {resp.status_code}"
            body = resp.json()
            assert body["error"]["code"] == "SERVICE_UNAVAILABLE"
            assert (
                "v_current_fuel_price_observation" in body["error"]["message"]
                or "v_current_market_observation" in body["error"]["message"]
            )
            assert "2026-10-22" not in resp.text
    finally:
        svc.close()


def test_tidb_query_error_returns_service_error_without_csv_fallback_or_secrets(tmp_path: Path) -> None:
    svc, client = _make_tidb_service(tmp_path, populate=True)
    secret_sentinel = "super-secret-tidb-password-123"
    err = OperationalError(
        "SELECT ...",
        {},
        Exception(f"Access denied for password {secret_sentinel}"),
    )
    try:
        with (
            patch.object(svc.store, "list_latest_domestic_prices", side_effect=err),
            patch.object(svc.store, "get_latest_domestic_effective_at", side_effect=err),
            patch.object(svc.store, "list_current_domestic_observations", side_effect=err),
            patch.object(svc.store, "get_latest_market_observations", side_effect=err),
        ):
            for method, path, kwargs in (
                ("GET", "/api/v1/products", {}),
                ("GET", "/api/v1/forecasts/history", {"params": {"product_id": "gasoline_e5_ron92_ii"}}),
                ("GET", "/status", {}),
                (
                    "POST",
                    "/api/v1/forecast",
                    {
                        "json": {
                            "product_ids": ["gasoline_e5_ron92_ii"],
                            "brent_usd_per_barrel": 74.8,
                            "brent_observation_date": "2026-12-02",
                            "usd_vnd_rate": 25420.0,
                            "fx_observation_date": "2026-12-02",
                            "persist_to_log": False,
                        }
                    },
                ),
            ):
                resp = client.request(method, path, **kwargs)
                assert resp.status_code == 503
                body = resp.json()
                assert body["error"]["code"] == "SERVICE_UNAVAILABLE"
                assert "OperationalError" in body["error"]["message"]
                assert secret_sentinel not in resp.text
                assert "2026-10-22" not in resp.text
    finally:
        svc.close()
