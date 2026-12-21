"""Unit tests for M2 (E5/E10 quarantine), M5 (TiDB trigger_cli), M6 (latest forecast API), and DB registry."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend.app.main import create_app
from petrotwin.data.pipeline import _validate_cross_product_e5_e10
from petrotwin.db.tidb import TiDBForecastLogStore
from petrotwin.monitoring.forecast_log import ForecastLogRecord, ForecastLogStore
from petrotwin.monitoring.mlops import MarketChangeTrigger
from petrotwin.monitoring.trigger_cli import main as trigger_cli_main
from tests.unit.test_t33_q6_and_api import _make_service
from tests.unit.test_tidb_live_price_serving import _create_emulated_tidb_engine_with_views

# ---------------------------------------------------------------------------
# M2: E5 RON92-II <= E10 RON95-III cross-product validation & quarantine
# ---------------------------------------------------------------------------


def test_m2_e5_gt_e10_quarantines_violating_pair_without_altering_prices() -> None:
    rows = [
        # Valid COMECO period: E5 (17840) < E10 (18580)
        {
            "product_id": "gasoline_e5_ron92_ii",
            "effective_at_local": "2026-12-03T15:00:00+07:00",
            "unit_code": "VND/liter",
            "price_value": "17840",
            "_source_file": "comeco_fuel_prices.csv",
            "_source_row_number": 10,
        },
        {
            "product_id": "gasoline_e10_ron95_iii",
            "effective_at_local": "2026-12-03T15:00:00+07:00",
            "unit_code": "VND/liter",
            "price_value": "18580",
            "_source_file": "comeco_fuel_prices.csv",
            "_source_row_number": 11,
        },
        # Violating period: E5 (25010) > E10 (24860), plus diesel must stay intact
        {
            "product_id": "gasoline_e5_ron92_ii",
            "effective_at_local": "2026-10-22T15:00:00+07:00",
            "unit_code": "VND/liter",
            "price_value": "25010",
            "_source_file": "data_price_petro.csv",
            "_source_row_number": 100,
        },
        {
            "product_id": "gasoline_e10_ron95_iii",
            "effective_at_local": "2026-10-22T15:00:00+07:00",
            "unit_code": "VND/liter",
            "price_value": "24860",
            "_source_file": "data_price_petro.csv",
            "_source_row_number": 101,
        },
        {
            "product_id": "diesel_005s_ii",
            "effective_at_local": "2026-10-22T15:00:00+07:00",
            "unit_code": "VND/liter",
            "price_value": "29200",
            "_source_file": "data_price_petro.csv",
            "_source_row_number": 102,
        },
    ]

    canonical, quarantine, violation_periods = _validate_cross_product_e5_e10(
        rows, "data_price_petro.csv"
    )
    assert violation_periods == 1
    assert len(quarantine) == 2
    assert all(q["reason_code"] == "cross_product_price_inversion_e5_gt_e10" for q in quarantine)
    assert len(canonical) == 3
    # Valid period & diesel remain intact with untouched prices
    canonical_keys = {(r["product_id"], r["effective_at_local"], r["price_value"]) for r in canonical}
    assert ("gasoline_e5_ron92_ii", "2026-12-03T15:00:00+07:00", "17840") in canonical_keys
    assert ("gasoline_e10_ron95_iii", "2026-12-03T15:00:00+07:00", "18580") in canonical_keys
    assert ("diesel_005s_ii", "2026-10-22T15:00:00+07:00", "29200") in canonical_keys


# ---------------------------------------------------------------------------
# M6: GET /api/v1/forecasts/latest (SQLite & TiDB stores)
# ---------------------------------------------------------------------------


def _sample_record(
    *,
    forecast_id: str,
    product_id: str,
    forecasted_at_utc: str,
    scenario_no_bog: float,
    model_role: str = "primary",
    trigger_fingerprint: str = "fp-1",
) -> ForecastLogRecord:
    rec = ForecastLogRecord.create(
        batch_id="batch-persisted-1",
        forecasted_at_utc=forecasted_at_utc,
        target_effective_at_local="2026-12-10T15:00:00+07:00",
        product_id=product_id,
        unit_code="VND/liter",
        horizon=1,
        package_id="petrotwin-m4-v1",
        package_version="1.0.0",
        model_version="sarimax-t31-tuned-v1" if model_role == "primary" else "xgboost-t31-tuned-v1",
        model_role=model_role,
        dataset_run_id="run-current-20261203",
        trigger_source="t14_event_changed_brent",
        trigger_fingerprint=trigger_fingerprint,
        brent_usd_per_barrel=78.45,
        brent_observation_date="2026-12-06",
        usd_vnd_rate=25695.0,
        fx_observation_date="2026-12-07",
        latest_domestic_price=17840.0,
        scenario_no_bog=scenario_no_bog,
        scenario_with_bog=None,
        assumed_bog_amount=None,
        scenario_delta=None,
        bog_probability=0.0002,
        bog_predicted_label="NO_SPEND",
        explanation={"status": "unavailable", "unavailable_reason": "Final test is locked."},
    )
    return ForecastLogRecord(**{**rec.__dict__, "forecast_id": forecast_id})


def test_m6_latest_forecasts_endpoint_returns_newest_per_product_for_tidb_and_sqlite(
    tmp_path: Path,
) -> None:
    # 1. TiDB store: empty -> available=False; populated -> newest per product
    svc = _make_service(tmp_path / "tidb", auto_load=False)
    svc.store.close()
    svc.store = TiDBForecastLogStore(_create_emulated_tidb_engine_with_views(populate=True))
    client = TestClient(create_app(service=svc))
    try:
        empty_resp = client.get("/api/v1/forecasts/latest")
        assert empty_resp.status_code == 200
        assert empty_resp.json()["available"] is False
        assert empty_resp.json()["forecasts"] == []

        svc.store.insert_many(
            [
                _sample_record(
                    forecast_id="fc-old-e5",
                    product_id="gasoline_e5_ron92_ii",
                    forecasted_at_utc="2026-12-07T08:00:00+00:00",
                    scenario_no_bog=18100.0,
                ),
                _sample_record(
                    forecast_id="fc-new-e5",
                    product_id="gasoline_e5_ron92_ii",
                    forecasted_at_utc="2026-12-08T02:00:00+00:00",
                    scenario_no_bog=18250.0,
                ),
                _sample_record(
                    forecast_id="fc-new-e10",
                    product_id="gasoline_e10_ron95_iii",
                    forecasted_at_utc="2026-12-08T02:00:00+00:00",
                    scenario_no_bog=18900.0,
                ),
                _sample_record(
                    forecast_id="fc-backup-e5",
                    product_id="gasoline_e5_ron92_ii",
                    forecasted_at_utc="2026-12-08T01:00:00+00:00",
                    scenario_no_bog=18400.0,
                    model_role="backup",
                ),
            ]
        )

        resp = client.get("/api/v1/forecasts/latest", params={"model_role": "primary"})
        assert resp.status_code == 200
        body = resp.json()
        assert body["available"] is True
        assert body["source"] == "persisted_log"
        by_pid = {f["product_id"]: f for f in body["forecasts"]}
        assert by_pid["gasoline_e5_ron92_ii"]["forecast_id"] == "fc-new-e5"
        assert by_pid["gasoline_e5_ron92_ii"]["scenario_no_bog"]["predicted_price"] == 18250.0
        assert by_pid["gasoline_e10_ron95_iii"]["forecast_id"] == "fc-new-e10"

        backup_resp = client.get("/api/v1/forecasts/latest", params={"model_role": "backup"})
        assert backup_resp.status_code == 200
        assert len(backup_resp.json()["forecasts"]) == 1
        assert backup_resp.json()["forecasts"][0]["forecast_id"] == "fc-backup-e5"
    finally:
        svc.close()

    # 2. SQLite store parity
    sqlite_store = ForecastLogStore(tmp_path / "sqlite" / "forecast_log.db")
    try:
        sqlite_store.insert_many(
            [
                _sample_record(
                    forecast_id="sq-old",
                    product_id="gasoline_e5_ron92_ii",
                    forecasted_at_utc="2026-12-07T08:00:00+00:00",
                    scenario_no_bog=18000.0,
                ),
                _sample_record(
                    forecast_id="sq-new",
                    product_id="gasoline_e5_ron92_ii",
                    forecasted_at_utc="2026-12-08T02:00:00+00:00",
                    scenario_no_bog=18300.0,
                ),
            ]
        )
        latest_sq = sqlite_store.list_latest_forecasts_per_product(model_role="primary")
        assert len(latest_sq) == 1
        assert latest_sq[0]["forecast_id"] == "sq-new"
    finally:
        sqlite_store.close()


# ---------------------------------------------------------------------------
# M5: trigger_cli.py uses create_forecast_log_store (TiDB) for dedup & telemetry
# ---------------------------------------------------------------------------


def test_m5_trigger_cli_persists_telemetry_and_reconciles_against_tidb_store(
    tmp_path: Path,
) -> None:
    engine = _create_emulated_tidb_engine_with_views(populate=True)
    tidb_store = TiDBForecastLogStore(engine)
    # Create minimal mlops config pointing to real raw CSVs
    repo_root = Path(__file__).resolve().parents[2]
    cfg_path = tmp_path / "mlops_m5.yaml"
    cfg_path.write_text(
        f"""
schema_version: petrotwin-mlops-v1
package:
  registry_path: {(tmp_path / "registry.json").as_posix()}
  default_package_id: petrotwin-m4-v1
  default_package_dir: {(repo_root / "artifacts" / "models" / "petrotwin-m4-v1").as_posix()}
  package_config_path: {(repo_root / "configs" / "model_package.yaml").as_posix()}
data:
  processed_dir: {(repo_root / "data" / "processed").as_posix()}
  raw_brent_path: {(repo_root / "data" / "raw" / "brent_crude_prices.csv").as_posix()}
  raw_fx_path: {(repo_root / "data" / "raw" / "usd_vnd_rates.csv").as_posix()}
  raw_domestic_path: {(repo_root / "data" / "raw" / "data_price_petro.csv").as_posix()}
trigger:
  state_path: {(tmp_path / "trigger_state.json").as_posix()}
  lock_name: test_m5_tidb_trigger
  retry_max_attempts: 1
  retry_backoff_seconds: 0.0
  default_products: [gasoline_e5_ron92_ii]
retrain_policy:
  auto_retrain_on_new_data: false
  min_official_periods_between_retrains: 4
  mae_threshold_vnd: 450.0
  rmse_threshold_vnd: 600.0
  min_reconciled_records_for_error_trigger: 8
  require_human_approval: true
monitoring:
  db_path: {(tmp_path / "unused_sqlite.db").as_posix()}
  timezone: Asia/Ho_Chi_Minh
""",
        encoding="utf-8",
    )

    class _FakeService:
        def run_triggered_batch(self, **kwargs):
            return {"batch_id": "batch-m5-1", "forecasts": [{"product_id": "gasoline_e5_ron92_ii"}]}

    try:
        with (
            patch(
                "petrotwin.monitoring.trigger_cli.create_forecast_log_store",
                return_value=tidb_store,
            ),
            patch(
                "petrotwin.monitoring.trigger_cli._create_forecast_service",
                return_value=_FakeService(),
            ),
            patch.object(tidb_store, "close", lambda: None),
        ):
            rc = trigger_cli_main(["--config", str(cfg_path), "--reconcile"])
            assert rc == 0

        execs = tidb_store.list_pipeline_executions(limit=10)
        job_types = {e["job_type"] for e in execs}
        assert "forecast_trigger" in job_types
        assert "reconciliation" in job_types
        assert not (tmp_path / "unused_sqlite.db").exists()
    finally:
        tidb_store.close()


# ---------------------------------------------------------------------------
# COMECO domestic trigger, persistent 006 TiDB registry & rollback
# ---------------------------------------------------------------------------


def test_comeco_domestic_trigger_coalescing_dedup_restart_recovery_and_db_registry(
    tmp_path: Path,
) -> None:
    # 1. MarketChangeTrigger detects COMECO domestic_fuel changes and deduplicates repeats
    brent_csv = tmp_path / "brent.csv"
    fx_csv = tmp_path / "fx.csv"
    comeco_csv = tmp_path / "comeco.csv"
    brent_csv.write_text("date,price_usd_per_barrel\n2026-12-01,98.28\n", encoding="utf-8")
    fx_csv.write_text("date,rate_vnd_per_usd\n2026-12-07,25695\n", encoding="utf-8")
    comeco_csv.write_text(
        "effective_date,effective_time,product_name,price_vnd_per_liter\n"
        "2026-12-03,15:00,Xăng E5 RON 92-II,17840\n",
        encoding="utf-8",
    )
    trigger = MarketChangeTrigger(
        state_path=tmp_path / "state.json",
        brent_csv=brent_csv,
        fx_csv=fx_csv,
        domestic_csv=comeco_csv,
    )
    first = trigger.evaluate()
    assert first.should_trigger is True
    assert set(first.changed_sources) == {"brent", "fx", "domestic_fuel"}
    trigger.record_triggered(first.snapshot, forecast_batch_id="b1")

    # Unchanged repeat -> skipped
    repeat = trigger.evaluate()
    assert repeat.should_trigger is False

    # COMECO-only update -> triggers domestic_fuel
    comeco_csv.write_text(
        "effective_date,effective_time,product_name,price_vnd_per_liter\n"
        "2026-12-03,15:00,Xăng E5 RON 92-II,17840\n"
        "2026-12-10,15:00,Xăng E5 RON 92-II,18100\n",
        encoding="utf-8",
    )
    comeco_ev = trigger.evaluate(explicit_changed_sources=["domestic_fuel"])
    assert comeco_ev.should_trigger is True
    assert comeco_ev.changed_sources == ["domestic_fuel"]

    # 2. Persistent TiDB 006 tables: idempotent enqueue, restart recovery, training_run & model_registry rollback
    store = TiDBForecastLogStore(_create_emulated_tidb_engine_with_views(populate=True))
    try:
        j1, created1 = store.enqueue_training_job(
            event_fingerprint=comeco_ev.snapshot.trigger_fingerprint,
            changed_sources=["brent", "fx", "domestic_fuel"],
            dataset_run_id="run-1",
            max_attempts=3,
        )
        j2, created2 = store.enqueue_training_job(
            event_fingerprint=comeco_ev.snapshot.trigger_fingerprint,
            changed_sources=["brent", "fx", "domestic_fuel"],
            dataset_run_id="run-1",
            max_attempts=3,
        )
        assert created1 is True and created2 is False and j1 == j2

        # Claim job (simulate crash while status='running'), then recover on restart
        claimed1 = store.claim_next_training_job(lock_owner="worker-1", recover_stale_running=False)
        assert claimed1 is not None and claimed1["job_id"] == j1 and claimed1["attempt_count"] == 1
        assert store.claim_next_training_job(lock_owner="worker-2", recover_stale_running=False) is None

        recovered = store.claim_next_training_job(lock_owner="worker-2", recover_stale_running=True)
        assert recovered is not None and recovered["job_id"] == j1 and recovered["attempt_count"] == 2

        # Persistent DB model_registry promotion + rollback
        store.promote_model_registry_entry(
            package_id="pkg-v1",
            package_version="1.0.0",
            package_dir="artifacts/models/pkg-v1",
            dataset_run_id="run-1",
            manifest_sha256="a" * 64,
            notes="champion",
        )
        store.promote_model_registry_entry(
            package_id="pkg-v2",
            package_version="2.0.0",
            package_dir="artifacts/models/pkg-v2",
            dataset_run_id="run-2",
            manifest_sha256="b" * 64,
            notes="challenger",
        )
        assert store.get_active_model_registry_entry()["package_id"] == "pkg-v2"
        assert store.get_previous_model_registry_entry()["package_id"] == "pkg-v1"
        restored = store.rollback_model_registry(reason="test_rollback")
        assert restored["package_id"] == "pkg-v1"
        assert store.get_active_model_registry_entry()["package_id"] == "pkg-v1"
    finally:
        store.close()


def test_production_frontend_has_no_auto_preview_fallback_in_prod() -> None:
    repo_root = Path(__file__).resolve().parents[2]
    src = (repo_root / "frontend" / "src" / "components" / "PetroTwinWorkspace.tsx").read_text(
        encoding="utf-8"
    )
    assert "nextjs_auto_preview" not in src
    assert 'process.env.NODE_ENV !== "production"' in src
