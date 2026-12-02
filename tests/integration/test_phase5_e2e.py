"""End-to-end integration tests for Phase 5 API (T44), Monitoring (T41), and Dashboard Client (T46/T47)."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.app.main import create_app
from backend.app.service import PetroTwinForecastService


@pytest.fixture()
def isolated_client(tmp_path: Path) -> TestClient:
    """Create a FastAPI TestClient wired to the real T35 model package and an isolated SQLite DB."""
    repo_root = Path(__file__).resolve().parents[2]
    pkg_dir = repo_root / "artifacts" / "models" / "petrotwin-m4-v1"
    if not (pkg_dir / "manifest.json").exists():
        pytest.skip("T35 model package artifacts/models/petrotwin-m4-v1 not built locally.")

    cfg_path = tmp_path / "mlops_test.yaml"
    cfg_path.write_text(
        f"""
schema_version: petrotwin-mlops-v1
package:
  registry_path: {(tmp_path / "registry.json").as_posix()}
  default_package_id: petrotwin-m4-v1
  default_package_dir: {pkg_dir.as_posix()}
  package_config_path: {(repo_root / "configs" / "model_package.yaml").as_posix()}
  default_model_role: primary
  fallback_model_role: backup
data:
  processed_dir: {(repo_root / "data" / "processed").as_posix()}
  current_pointer: {(repo_root / "data" / "processed" / "current.json").as_posix()}
  raw_brent_path: {(repo_root / "data" / "raw" / "brent_crude_prices.csv").as_posix()}
  raw_fx_path: {(repo_root / "data" / "raw" / "usd_vnd_rates.csv").as_posix()}
  raw_domestic_path: {(repo_root / "data" / "raw" / "data_price_petro.csv").as_posix()}
trigger:
  state_path: {(tmp_path / "trigger_state.json").as_posix()}
  watched_sources: [brent, fx]
  skip_when_unchanged: true
  default_products: [gasoline_ron95_iii, gasoline_e5_ron92_ii, diesel_005s_ii, kerosene_ko]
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
""",
        encoding="utf-8",
    )

    service = PetroTwinForecastService(
        config_path=cfg_path, repo_root=repo_root, auto_load=True
    )
    app = create_app(service=service)
    return TestClient(app)


def test_e2e_health_status_and_products(isolated_client: TestClient) -> None:
    health = isolated_client.get("/health")
    assert health.status_code == 200
    h = health.json()
    assert h["status"] == "ok"
    assert h["package_loaded"] is True
    assert h["package_id"] == "petrotwin-m4-v1"

    status = isolated_client.get("/status")
    assert status.status_code == 200
    s = status.json()
    assert s["retrain_policy"]["auto_retrain_allowed"] is False
    assert s["registry"]["active"]["package_id"] == "petrotwin-m4-v1"

    products = isolated_client.get("/api/v1/products")
    assert products.status_code == 200
    p = products.json()
    assert len(p["products"]) >= 4
    assert p["latest_market"]["brent_usd_per_barrel"] > 0


def test_e2e_unified_forecast_logging_history_and_monitoring(isolated_client: TestClient) -> None:
    payload = {
        "product_ids": ["gasoline_ron95_iii", "diesel_005s_ii"],
        "target_effective_at_local": "2026-01-08T15:00:00+07:00",
        "brent_usd_per_barrel": 76.5,
        "brent_observation_date": "2026-01-06",
        "usd_vnd_rate": 25420.0,
        "fx_observation_date": "2026-01-06",
        "model_role": "primary",
        "persist_to_log": True,
        "trigger_source": "e2e_test",
    }
    resp = isolated_client.post("/api/v1/forecast", json=payload)
    assert resp.status_code == 200
    body = resp.json()
    assert len(body["forecasts"]) == 2

    fc = body["forecasts"][0]
    assert fc["product_id"] == "gasoline_ron95_iii"
    # Verify all 4 required T43 fields
    assert fc["scenario_no_bog"]["predicted_price"] > 0
    assert fc["scenario_with_bog"]["available"] is True
    assert fc["scenario_with_bog"]["predicted_price"] < fc["scenario_no_bog"]["predicted_price"]
    assert 0.0 <= fc["bog_probability"]["p_spend"] <= 1.0
    assert fc["explanation"]["causal_interpretation"] is False
    expected_q_keys = {
        "q1_top_driver",
        "q2_brent_impact",
        "q3_usd_vnd_impact",
        "q4_historical_price_impact",
        "q5_bog_usage_reason",
        "q6_scenario_difference",
    }
    assert set(fc["explanation"]["answers"].keys()) == expected_q_keys
    assert all(
        "NOT VERIFIED" not in text for text in fc["explanation"]["answers"].values()
    )

    # Verify history endpoint returns logged forecasts + official actuals
    hist = isolated_client.get(
        "/api/v1/forecasts/history", params={"product_id": "gasoline_ron95_iii"}
    )
    assert hist.status_code == 200
    hdata = hist.json()
    assert len(hdata["continuous_forecasts"]) == 1
    assert len(hdata["official_actuals"]) > 0

    # Verify monitoring metrics endpoint includes T42 audit
    mon = isolated_client.get("/api/v1/monitoring/metrics")
    assert mon.status_code == 200
    mdata = mon.json()
    assert mdata["live_monitoring"]["counts"]["total"] == 2
    assert mdata["independent_audit_t42"]["summary"]["overall_status"] == "PASS"

    # Verify reconcile endpoint runs cleanly
    rec = isolated_client.post("/api/v1/monitoring/reconcile", json={"tolerance_hours": 48.0})
    assert rec.status_code == 200


def test_e2e_validation_rejects_invalid_inputs(isolated_client: TestClient) -> None:
    bad_brent = isolated_client.post(
        "/api/v1/forecast",
        json={"product_ids": ["gasoline_ron95_iii"], "brent_usd_per_barrel": -5.0},
    )
    assert bad_brent.status_code == 422

    bad_prod = isolated_client.post(
        "/api/v1/forecast",
        json={"product_ids": ["unknown_fuel_xyz"]},
    )
    assert bad_prod.status_code == 400
