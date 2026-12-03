"""End-to-end integration tests for Phase 5 T40–T47 (all 12 operational scenarios + 4 default products + T46 client)."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

import httpx
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from backend.app.main import create_app
from backend.app.service import PetroTwinForecastService
from dashboard.api_client import PetroTwinAPIClient
from petrotwin.collectors.locks import file_lock
from petrotwin.monitoring import trigger_cli
from petrotwin.monitoring.mlops import ModelPackageRegistry

TARGET_FOUR_PRODUCTS = [
    "gasoline_e10_ron95_iii",
    "gasoline_e5_ron92_ii",
    "diesel_0001s_v",
    "diesel_005s_ii",
]

UNIFIED_Q_KEYS = {
    "q1_brent_impact",
    "q2_usd_vnd_impact",
    "q3_historical_price_impact",
    "q4_bog_usage_reason",
    "q5_scenario_difference",
    "q6_reliability_and_limitations",
}


def _write_isolated_mlops_cfg(
    tmp_path: Path,
    repo_root: Path,
    *,
    pkg_dir: Path | None = None,
    brent_csv: Path | None = None,
    fx_csv: Path | None = None,
    lock_name: str = "e2e_forecast_trigger",
) -> Path:
    resolved_pkg = pkg_dir if pkg_dir is not None else (repo_root / "artifacts" / "models" / "petrotwin-m4-v1")
    if pkg_dir is None and not (resolved_pkg / "manifest.json").exists():
        pytest.skip("T35 model package artifacts/models/petrotwin-m4-v1 not built locally.")

    raw_brent = brent_csv or (repo_root / "data" / "raw" / "brent_crude_prices.csv")
    raw_fx = fx_csv or (repo_root / "data" / "raw" / "usd_vnd_rates.csv")

    tmp_path.mkdir(parents=True, exist_ok=True)
    cfg_path = tmp_path / "mlops_test.yaml"
    cfg_path.write_text(
        f"""
schema_version: petrotwin-mlops-v1
package:
  registry_path: {(tmp_path / "registry.json").as_posix()}
  default_package_id: petrotwin-m4-v1
  default_package_dir: {resolved_pkg.as_posix()}
  package_config_path: {(repo_root / "configs" / "model_package.yaml").as_posix()}
  default_model_role: primary
  fallback_model_role: backup
data:
  processed_dir: {(repo_root / "data" / "processed").as_posix()}
  current_pointer: {(repo_root / "data" / "processed" / "current.json").as_posix()}
  raw_brent_path: {raw_brent.as_posix()}
  raw_fx_path: {raw_fx.as_posix()}
  raw_domestic_path: {(repo_root / "data" / "raw" / "data_price_petro.csv").as_posix()}
trigger:
  state_path: {(tmp_path / "trigger_state.json").as_posix()}
  lock_name: {lock_name}
  retry_max_attempts: 3
  retry_backoff_seconds: 0.0
  watched_sources: [brent, fx]
  skip_when_unchanged: true
  default_products:
    - gasoline_e10_ron95_iii
    - gasoline_e5_ron92_ii
    - diesel_0001s_v
    - diesel_005s_ii
retrain_policy:
  auto_retrain_on_new_data: false
  min_official_periods_between_retrains: 4
  mae_threshold_vnd: 450.0
  rmse_threshold_vnd: 600.0
  min_reconciled_records_for_error_trigger: 8
  require_human_approval: true
monitoring:
  db_path: {(tmp_path / "forecast_log.db").as_posix()}
  brent_max_age_days: 5
  fx_max_age_days: 5
  domestic_max_age_days: 14
  timezone: Asia/Ho_Chi_Minh
logging:
  level: INFO
  log_file: {(tmp_path / "mlops.log").as_posix()}
  structured_json: true
""",
        encoding="utf-8",
    )
    return cfg_path


@pytest.fixture()
def isolated_env(tmp_path: Path) -> tuple[Path, Path, PetroTwinForecastService, TestClient]:
    """Create isolated MLOps config, real T35 service, and FastAPI TestClient."""
    repo_root = Path(__file__).resolve().parents[2]
    brent_csv = tmp_path / "brent_raw.csv"
    fx_csv = tmp_path / "fx_raw.csv"
    brent_csv.write_text("date,value\n2026-01-05,75.50\n", encoding="utf-8")
    fx_csv.write_text("date,value\n2026-01-05,25400.0\n", encoding="utf-8")

    cfg_path = _write_isolated_mlops_cfg(
        tmp_path,
        repo_root,
        brent_csv=brent_csv,
        fx_csv=fx_csv,
        lock_name=f"e2e_{tmp_path.name}",
    )
    service = PetroTwinForecastService(config_path=cfg_path, repo_root=repo_root, auto_load=True)
    app = create_app(service=service)
    return tmp_path, cfg_path, service, TestClient(app)


@pytest.fixture()
def isolated_client(isolated_env: tuple[Path, Path, PetroTwinForecastService, TestClient]) -> TestClient:
    return isolated_env[3]


def test_e2e_health_ready_status_and_four_default_products(isolated_client: TestClient) -> None:
    health = isolated_client.get("/health")
    assert health.status_code == 200
    h = health.json()
    assert h["status"] == "ok"
    assert h["package_loaded"] is True
    assert h["package_id"] == "petrotwin-m4-v1"

    ready = isolated_client.get("/ready")
    assert ready.status_code == 200
    assert ready.json()["ready"] is True

    status = isolated_client.get("/status")
    assert status.status_code == 200
    s = status.json()
    assert s["retrain_policy"]["auto_retrain_allowed"] is False
    assert s["registry"]["active"]["package_id"] == "petrotwin-m4-v1"

    products = isolated_client.get("/api/v1/products")
    assert products.status_code == 200
    p = products.json()
    assert p["default_products"] == TARGET_FOUR_PRODUCTS
    assert len(p["products"]) >= 4
    assert p["latest_market"]["brent_usd_per_barrel"] > 0


def test_e2e_unified_forecast_four_target_products_and_dashboard_client(
    isolated_env: tuple[Path, Path, PetroTwinForecastService, TestClient],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, _, _, client = isolated_env

    # Route PetroTwinAPIClient through FastAPI TestClient to test real T46 <-> T44 HTTP contract
    class _TestClientAdapter:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args: object) -> bool:
            return False

        def request(self, method: str, url: str, **kwargs: Any):
            path = url.replace("http://127.0.0.1:8000", "")
            return client.request(method, path, **kwargs)

    monkeypatch.setattr(httpx, "Client", _TestClientAdapter)
    api = PetroTwinAPIClient(base_url="http://127.0.0.1:8000", sleep_fn=lambda _: None)

    assert api.get_ready()["ready"] is True
    assert api.get_products()["default_products"] == TARGET_FOUR_PRODUCTS

    # Run inference via API client for all 4 target default products
    body = api.create_forecast(
        {
            "product_ids": TARGET_FOUR_PRODUCTS,
            "target_effective_at_local": "2026-01-08T15:00:00+07:00",
            "brent_usd_per_barrel": 76.5,
            "brent_observation_date": "2026-01-06",
            "usd_vnd_rate": 25420.0,
            "fx_observation_date": "2026-01-06",
            "model_role": "primary",
            "persist_to_log": True,
            "trigger_source": "e2e_test",
        }
    )
    assert body["timezone"] == "Asia/Ho_Chi_Minh"
    assert body["currency"] == "VND"
    assert body["dataset_run_id"] == "28b22922e761cb08a8d8"
    assert body["execution_duration_ms"] >= 0
    assert len(body["forecasts"]) == 4
    assert [f["product_id"] for f in body["forecasts"]] == TARGET_FOUR_PRODUCTS

    for fc in body["forecasts"]:
        assert fc["horizon"] == 1
        assert fc["scenario_no_bog"]["predicted_price"] > 0
        assert fc["component_status"]["price"] == "available"
        # 2026 target preserves real timestamp -> TreeSHAP unavailable honestly, Q1-Q6 intact
        expl = fc["explanation"]
        assert expl["status"] == "unavailable"
        assert expl["causal_interpretation"] is False
        assert set(expl["answers"].keys()) == UNIFIED_Q_KEYS
        assert expl["specification_status"]["t33_completion_status"] == "DONE_WITH_SUPPLEMENTARY_Q6"
        assert "NOT VERIFIED" not in expl["answers"]["q6_reliability_and_limitations"]

    hist = api.get_forecast_history(product_id="gasoline_e5_ron92_ii")
    assert len(hist["continuous_forecasts"]) == 1
    assert len(hist["official_actuals"]) > 0

    mon = api.get_monitoring_metrics()
    assert mon["live_monitoring"]["counts"]["total"] == 4
    assert mon["independent_audit_t42"]["summary"]["overall_status"] == "PASS"

    rec_hist = api.get_reconciliation_history()
    assert rec_hist["count"] == 0


def test_e2e_t47_trigger_matrix_dedup_concurrency_and_retry(
    isolated_env: tuple[Path, Path, PetroTwinForecastService, TestClient],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    tmp_path, cfg_path, svc, _ = isolated_env
    brent_csv = tmp_path / "brent_raw.csv"
    fx_csv = tmp_path / "fx_raw.csv"

    monkeypatch.setattr(trigger_cli, "_create_forecast_service", lambda _cfg: svc)

    # Scenario 2: Brent changed on initial cycle -> 1 batch (4 default products)
    assert trigger_cli.main(["--config", str(cfg_path)]) == 0
    out1 = json.loads(capsys.readouterr().out)
    assert out1["should_trigger"] is True
    assert out1["executed_forecasts"] == 4
    assert svc.store.count_summary()["total"] == 4

    # Scenario 1: No new Brent/FX data -> skips, 0 new rows
    assert trigger_cli.main(["--config", str(cfg_path)]) == 0
    out2 = json.loads(capsys.readouterr().out)
    assert out2["should_trigger"] is False
    assert out2["executed_forecasts"] == 0
    assert svc.store.count_summary()["total"] == 4

    # Scenario 5: Duplicate explicit T14 dispatch with unchanged CSVs -> skipped
    assert (
        trigger_cli.main(["--config", str(cfg_path), "--changed-sources", "brent", "fx"]) == 0
    )
    out3 = json.loads(capsys.readouterr().out)
    assert out3["should_trigger"] is False
    assert out3["reason"] == "t14_event_duplicate_snapshot_skipped"
    assert svc.store.count_summary()["total"] == 4

    # Scenario 3: FX-only updated -> exactly 1 batch
    fx_csv.write_text("date,value\n2026-01-05,25400.0\n2026-01-06,25460.0\n", encoding="utf-8")
    assert trigger_cli.main(["--config", str(cfg_path)]) == 0
    out4 = json.loads(capsys.readouterr().out)
    assert out4["should_trigger"] is True
    assert out4["changed_sources"] == ["fx"]
    assert out4["executed_forecasts"] == 4
    assert svc.store.count_summary()["total"] == 8

    # Scenario 4: Both Brent & FX updated in one cycle -> exactly 1 batch (not 2)
    brent_csv.write_text("date,value\n2026-01-05,75.50\n2026-01-07,78.10\n", encoding="utf-8")
    fx_csv.write_text(
        "date,value\n2026-01-05,25400.0\n2026-01-06,25460.0\n2026-01-07,25510.0\n",
        encoding="utf-8",
    )
    assert trigger_cli.main(["--config", str(cfg_path)]) == 0
    out5 = json.loads(capsys.readouterr().out)
    assert out5["should_trigger"] is True
    assert out5["changed_sources"] == ["brent", "fx"]
    assert out5["executed_forecasts"] == 4
    assert svc.store.count_summary()["total"] == 12

    # Scenario 6: Concurrent trigger execution while lock held -> skipped_lock_busy
    with file_lock(f"e2e_{tmp_path.name}", non_blocking=False):
        assert trigger_cli.main(["--config", str(cfg_path)]) == 0
        out6 = json.loads(capsys.readouterr().out)
        assert out6["status"] == "skipped_lock_busy"
        assert out6["executed_forecasts"] == 0
    assert svc.store.count_summary()["total"] == 12

    # Scenario 7a: Transient failure retries and succeeds without duplicate rows
    brent_csv.write_text(
        "date,value\n2026-01-05,75.50\n2026-01-07,78.10\n2026-01-08,79.00\n",
        encoding="utf-8",
    )
    orig_batch = svc.run_triggered_batch
    attempts = {"n": 0}

    def flaky_batch(**kwargs: Any):
        attempts["n"] += 1
        if attempts["n"] == 1:
            raise TimeoutError("transient timeout")
        return orig_batch(**kwargs)

    monkeypatch.setattr(svc, "run_triggered_batch", flaky_batch)
    assert trigger_cli.main(["--config", str(cfg_path)], sleep_fn=lambda _: None) == 0
    out7a = json.loads(capsys.readouterr().out)
    assert out7a["status"] == "success"
    assert out7a["retry_count"] == 1
    assert svc.store.count_summary()["total"] == 16

    # Scenario 7b: Permanent failure fails cleanly without mutating trigger_state & logs failure
    brent_csv.write_text(
        "date,value\n2026-01-05,75.50\n2026-01-07,78.10\n2026-01-08,79.00\n2026-01-09,80.00\n",
        encoding="utf-8",
    )
    state_before = (tmp_path / "trigger_state.json").read_text(encoding="utf-8")

    def broken_batch(**_kwargs: Any):
        raise ValueError("permanent bad input")

    monkeypatch.setattr(svc, "run_triggered_batch", broken_batch)
    assert trigger_cli.main(["--config", str(cfg_path)], sleep_fn=lambda _: None) == 1
    out7b = json.loads(capsys.readouterr().out)
    assert out7b["status"] == "failed"
    assert (tmp_path / "trigger_state.json").read_text(encoding="utf-8") == state_before
    failed_logs = svc.store.list_pipeline_executions(status="failed")
    assert len(failed_logs) >= 1


def test_e2e_t47_reconciliation_causality_immutability_and_missing_input(
    isolated_env: tuple[Path, Path, PetroTwinForecastService, TestClient],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, _, svc, client = isolated_env

    # Scenario 8: Invalid / missing inputs -> HTTP 422 / 400
    assert client.post("/api/v1/forecast", json={"brent_usd_per_barrel": -5.0}).status_code == 422
    assert (
        client.post("/api/v1/forecast", json={"product_ids": ["unknown_fuel_xyz"]}).status_code
        == 400
    )

    # Scenario 9: Causal & idempotent actual-price reconciliation preserving original prediction
    fc_resp = client.post(
        "/api/v1/forecast",
        json={
            "product_ids": ["gasoline_e5_ron92_ii"],
            "target_effective_at_local": "2026-01-08T15:00:00+07:00",
            "brent_usd_per_barrel": 76.0,
            "brent_observation_date": "2026-01-06",
            "usd_vnd_rate": 25400.0,
            "fx_observation_date": "2026-01-06",
            "persist_to_log": True,
        },
    ).json()
    orig_pred = fc_resp["forecasts"][0]["scenario_no_bog"]["predicted_price"]
    fc_id = fc_resp["forecasts"][0]["forecast_id"]

    # Backdate forecasted_at_utc slightly so 2026-01-08 is strictly post-forecast,
    # and include a pre-forecast row (2025-12-31) that MUST be rejected by causal guard.
    with sqlite3.connect(svc.store.db_path) as conn:
        conn.execute(
            "UPDATE forecast_log SET forecasted_at_utc = '2026-01-07T00:00:00+00:00' WHERE forecast_id = ?",
            (fc_id,),
        )

    from backend.app import service as svc_mod

    actuals = pd.DataFrame(
        [
            {
                "product_id": "gasoline_e5_ron92_ii",
                "effective_at_local": "2026-01-07 15:00:00+07:00",
                "effective_at_dt": pd.Timestamp("2025-12-31 15:00:00+07:00"),
                "price_value": 19000.0,
            },
            {
                "product_id": "gasoline_e5_ron92_ii",
                "effective_at_local": "2026-01-08 15:00:00+07:00",
                "effective_at_dt": pd.Timestamp("2026-01-08 15:00:00+07:00"),
                "price_value": 20100.0,
            },
        ]
    )
    monkeypatch.setattr(svc_mod, "load_official_prices", lambda _dir: actuals)

    rec1 = client.post("/api/v1/monitoring/reconcile", json={"tolerance_hours": 48.0})
    assert rec1.status_code == 200
    assert rec1.json()["newly_matched_count"] == 1

    # Second identical reconciliation is idempotent (0 newly matched) & preserves original pred
    rec2 = client.post("/api/v1/monitoring/reconcile", json={"tolerance_hours": 48.0})
    assert rec2.status_code == 200
    assert rec2.json()["newly_matched_count"] == 0

    rows = svc.store.get_reconciled_forecasts(product_id="gasoline_e5_ron92_ii")
    assert len(rows) == 1
    assert rows[0]["scenario_no_bog"] == pytest.approx(orig_pred)
    assert rows[0]["actual_price"] == pytest.approx(20100.0)

    mon = client.get("/api/v1/monitoring/metrics").json()["live_monitoring"]
    assert "1" in mon["by_horizon"]
    assert "sarimax-t31-tuned-v1" in mon["by_model_version"]
    assert client.get("/api/v1/monitoring/reconciliation/history").json()["count"] == 2


def test_e2e_t47_missing_package_503_and_registry_rollback(tmp_path: Path) -> None:
    repo_root = Path(__file__).resolve().parents[2]

    # Scenario 11: Missing model package -> GET /ready 503 & POST /api/v1/forecast 503
    cfg_missing = _write_isolated_mlops_cfg(
        tmp_path / "missing_case",
        repo_root,
        pkg_dir=tmp_path / "does_not_exist",
    )
    missing_svc = PetroTwinForecastService(config_path=cfg_missing, repo_root=repo_root, auto_load=True)
    missing_client = TestClient(create_app(service=missing_svc))
    assert missing_client.get("/ready").status_code == 503
    assert (
        missing_client.post(
            "/api/v1/forecast", json={"product_ids": ["gasoline_e5_ron92_ii"]}
        ).status_code
        == 503
    )

    # Scenario 12: Registry promote + rollback & verified service reload
    pkg_dir = repo_root / "artifacts" / "models" / "petrotwin-m4-v1"
    if not (pkg_dir / "manifest.json").exists():
        pytest.skip("T35 model package not built locally.")

    reg = ModelPackageRegistry(tmp_path / "rollback_reg.json")
    reg.register_and_promote(pkg_dir, notes="v1")
    fake_v2 = tmp_path / "pkg_v2"
    fake_v2.mkdir(parents=True, exist_ok=True)
    v1_manifest = json.loads((pkg_dir / "manifest.json").read_text(encoding="utf-8"))
    v1_manifest["package_version"] = "2.0.0-candidate"
    (fake_v2 / "manifest.json").write_text(json.dumps(v1_manifest), encoding="utf-8")
    reg.register_and_promote(fake_v2, notes="candidate v2")
    assert reg.get_active()["package_version"] == "2.0.0-candidate"

    restored = reg.rollback(reason="regression_e2e_test")
    assert restored["package_version"] == "1.0.0"
    assert reg.get_active()["package_version"] == "1.0.0"
