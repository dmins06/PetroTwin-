"""Unit and API tests for T33 Q1-Q6 contract, T43 schemas, and T44 backend inference."""

from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from backend.app.main import create_app
from backend.app.service import PetroTwinForecastService
from petrotwin.models.explainability.explanation_layer import build_automated_explanation

UNIFIED_Q_KEYS = {
    "q1_brent_impact",
    "q2_usd_vnd_impact",
    "q3_historical_price_impact",
    "q4_bog_usage_reason",
    "q5_scenario_difference",
    "q6_reliability_and_limitations",
}


def _make_service(
    tmp_path: Path,
    *,
    pkg_dir: Path | None = None,
    auto_load: bool = True,
) -> PetroTwinForecastService:
    repo_root = Path(__file__).resolve().parents[2]
    resolved_pkg = pkg_dir if pkg_dir is not None else (repo_root / "artifacts" / "models" / "petrotwin-m4-v1")
    if pkg_dir is None and not (resolved_pkg / "manifest.json").exists():
        pytest.skip("T35 model package artifacts/models/petrotwin-m4-v1 not built locally.")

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
  raw_brent_path: {(repo_root / "data" / "raw" / "brent_crude_prices.csv").as_posix()}
  raw_fx_path: {(repo_root / "data" / "raw" / "usd_vnd_rates.csv").as_posix()}
  raw_domestic_path: {(repo_root / "data" / "raw" / "data_price_petro.csv").as_posix()}
trigger:
  state_path: {(tmp_path / "trigger_state.json").as_posix()}
  watched_sources: [brent, fx]
  skip_when_unchanged: true
  default_products: [gasoline_e10_ron95_iii, gasoline_e5_ron92_ii, diesel_0001s_v, diesel_005s_ii]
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
    return PetroTwinForecastService(config_path=cfg_path, repo_root=repo_root, auto_load=auto_load)


@pytest.fixture()
def api_bundle(tmp_path: Path) -> tuple[PetroTwinForecastService, TestClient]:
    svc = _make_service(tmp_path)
    app = create_app(service=svc)
    return svc, TestClient(app)


# ---------------------------------------------------------------------------
# 1. Unit tests for build_automated_explanation() Q1-Q6 & reliability modes
# ---------------------------------------------------------------------------


def _sample_local_and_features() -> tuple[pd.Series, pd.DataFrame, pd.Series, pd.Series]:
    local_row = pd.Series(
        {
            "product_id": "gasoline_ron95_iii",
            "effective_at_local": "2025-12-31T18:00:00+07:00",
            "unit_code": "VND/liter",
            "y_pred": 20500.0,
            "base_value": 20000.0,
        }
    )
    feat_rows = pd.DataFrame(
        {
            "feature_name": ["brent_usd_per_barrel", "usd_vnd_rate", "price_value_lag_1"],
            "feature_group": ["brent", "exchange_rate", "domestic_price_history"],
            "shap_value": [320.0, -45.0, 225.0],
        }
    )
    bog_row = pd.Series({"p_spend": 0.18})
    scen_row = pd.Series(
        {
            "no_bog_price": 20500.0,
            "with_bog_price": 20200.0,
            "scenario_delta": -300.0,
            "assumed_bog_amount": 300.0,
        }
    )
    return local_row, feat_rows, bog_row, scen_row


def test_explanation_layer_q1_to_q6_normal_fallback_stale_and_no_shap() -> None:
    local_row, feat_rows, bog_row, scen_row = _sample_local_and_features()
    stability = {"n_folds": 4, "n_pairs": 6, "mean_spearman_rho": 0.8008}

    # (a) Normal direct mode with fresh data and SHAP available
    normal = build_automated_explanation(
        local_row=local_row,
        feature_rows=feat_rows,
        bog_row=bog_row,
        scenario_row=scen_row,
        stability=stability,
        reliability_context={
            "used_fallback": False,
            "data_freshness": {
                "any_stale": False,
                "sources": {
                    "brent": {"age_days": 1.0, "stale": False},
                    "fx": {"age_days": 1.0, "stale": False},
                },
            },
            "shap_available": True,
            "scenario_with_bog_available": True,
            "calibration_verified": False,
        },
    )
    assert normal["causal_interpretation"] is False
    assert set(normal["answers"].keys()) == UNIFIED_Q_KEYS
    assert normal["contributions_vnd"]["brent_and_combined"] == pytest.approx(320.0)
    assert "dự báo trực tiếp" in normal["answers"]["q6_reliability_and_limitations"]
    assert "0.8008" in normal["answers"]["q6_reliability_and_limitations"]
    assert "calibration_verified=False" in normal["answers"]["q6_reliability_and_limitations"]
    assert normal["specification_status"]["t33_completion_status"] == "DONE_WITH_SUPPLEMENTARY_Q6"

    # (b) Fallback mode + stale freshness
    fallback_stale = build_automated_explanation(
        local_row=local_row,
        feature_rows=None,
        bog_row=bog_row,
        scenario_row=None,
        stability=stability,
        reliability_context={
            "used_fallback": True,
            "fallback_reason": "insufficient_history_naive_persistence",
            "data_freshness": {
                "any_stale": True,
                "sources": {
                    "brent": {"age_days": 9.5, "stale": True},
                    "fx": {"age_days": 8.0, "stale": True},
                },
            },
            "shap_available": False,
            "shap_unavailable_reason": "Fallback prediction does not produce TreeSHAP.",
            "scenario_with_bog_available": False,
            "calibration_verified": False,
        },
    )
    assert fallback_stale["contributions_vnd"] == {}
    assert fallback_stale["base_value"] is None
    q6_fb = fallback_stale["answers"]["q6_reliability_and_limitations"]
    assert "đang dùng fallback" in q6_fb
    assert "insufficient_history_naive_persistence" in q6_fb
    assert "stale" in q6_fb
    assert "Brent trễ 9.5 ngày" in q6_fb
    assert "USD/VND trễ 8.0 ngày" in q6_fb
    assert "không khả dụng" in q6_fb
    assert "không phải quan hệ nhân quả" in q6_fb

    # (c) SHAP unavailable (2026 lock) -> zero fabricated SHAP values, Q4-Q6 still grounded
    no_shap = build_automated_explanation(
        local_row=local_row,
        feature_rows=None,
        bog_row=bog_row,
        scenario_row=scen_row,
        stability=stability,
        reliability_context={
            "used_fallback": False,
            "shap_available": False,
            "shap_unavailable_reason": "Final test is locked.",
            "scenario_with_bog_available": True,
            "calibration_verified": False,
        },
    )
    assert no_shap["contributions_vnd"] == {}
    assert no_shap["base_value"] is None
    for q_key in ("q1_brent_impact", "q2_usd_vnd_impact", "q3_historical_price_impact"):
        assert "không khả dụng" in no_shap["answers"][q_key]
        assert "Final test is locked." in no_shap["answers"][q_key]
        assert "không tạo giá trị SHAP giả lập" in no_shap["answers"][q_key]
    assert "18.0%" in no_shap["answers"]["q4_bog_usage_reason"]
    assert "-300.0" in no_shap["answers"]["q5_scenario_difference"]
    assert "Final test is locked." in no_shap["answers"]["q6_reliability_and_limitations"]


# ---------------------------------------------------------------------------
# 2. FastAPI /health, /ready (200 & 503), and reconciliation history
# ---------------------------------------------------------------------------


def test_health_and_ready_200_vs_503(
    api_bundle: tuple[PetroTwinForecastService, TestClient],
    tmp_path: Path,
) -> None:
    _, client = api_bundle
    health = client.get("/health")
    assert health.status_code == 200
    h_body = health.json()
    assert h_body["status"] == "ok"
    assert h_body["package_loaded"] is True
    assert h_body["dataset_run_id"] == "28b22922e761cb08a8d8"

    ready_ok = client.get("/ready")
    assert ready_ok.status_code == 200
    r_body = ready_ok.json()
    assert r_body["ready"] is True
    assert r_body["status"] == "ready"
    assert r_body["package_loaded"] is True
    assert r_body["package_id"] == "petrotwin-m4-v1"

    missing_svc = _make_service(
        tmp_path / "missing_pkg",
        pkg_dir=tmp_path / "nonexistent_pkg_dir",
        auto_load=True,
    )
    missing_client = TestClient(create_app(service=missing_svc))
    ready_fail = missing_client.get("/ready")
    assert ready_fail.status_code == 503
    fail_body = ready_fail.json()
    assert fail_body["ready"] is False
    assert fail_body["status"] == "not_ready"
    assert fail_body["package_loaded"] is False
    assert fail_body["error"]["code"] == "SERVICE_UNAVAILABLE"

    # Also verify /ready returns 503 when forecast_log DB is unreachable
    svc, _ = api_bundle
    orig_connect = svc.store._connect

    def _broken_db():
        raise OSError("Simulated SQLite DB unreachable")

    svc.store._connect = _broken_db  # type: ignore[method-assign]
    try:
        db_fail = client.get("/ready")
        assert db_fail.status_code == 503
        db_body = db_fail.json()
        assert db_body["ready"] is False
        assert db_body["status"] == "not_ready"
        assert db_body["package_loaded"] is True
        assert "database unavailable" in db_body["reason"].lower()
    finally:
        svc.store._connect = orig_connect  # type: ignore[method-assign]


def test_reconciliation_history_returns_logged_runs(
    api_bundle: tuple[PetroTwinForecastService, TestClient],
) -> None:
    _, client = api_bundle
    rec = client.post("/api/v1/monitoring/reconcile", json={"tolerance_hours": 48.0})
    assert rec.status_code == 200
    rec_id = rec.json()["reconciliation_id"]

    hist = client.get("/api/v1/monitoring/reconciliation/history", params={"limit": 10})
    assert hist.status_code == 200
    body = hist.json()
    assert body["count"] >= 1
    assert any(run["reconciliation_id"] == rec_id for run in body["runs"])


# ---------------------------------------------------------------------------
# 3. POST /api/v1/forecast: 2026 XAI lock (no 2025 rewrite), isolation, defaults
# ---------------------------------------------------------------------------


def test_forecast_2026_preserves_timestamps_and_reports_unavailable_xai(
    api_bundle: tuple[PetroTwinForecastService, TestClient],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    svc, client = api_bundle
    assert svc.inference is not None

    observed_years: list[int] = []
    observed_brent_dates: list[str] = []
    orig_explain = svc.inference.explain_price

    def spy_explain(df: pd.DataFrame):
        ts = pd.to_datetime(df["effective_at_local"], utc=True).dt.tz_convert("Asia/Ho_Chi_Minh")
        observed_years.extend(int(y) for y in ts.dt.year.tolist())
        observed_brent_dates.extend(df["brent_observation_date"].astype(str).tolist())
        return orig_explain(df)

    monkeypatch.setattr(svc.inference, "explain_price", spy_explain)

    resp = client.post(
        "/api/v1/forecast",
        json={
            "product_ids": ["gasoline_ron95_iii"],
            "target_effective_at_local": "2026-01-08T15:00:00+07:00",
            "brent_usd_per_barrel": 76.5,
            "brent_observation_date": "2026-01-06",
            "usd_vnd_rate": 25420.0,
            "fx_observation_date": "2026-01-06",
            "model_role": "primary",
            "persist_to_log": True,
        },
    )
    assert resp.status_code == 200
    body = resp.json()

    assert observed_years == [2026]
    assert observed_brent_dates == ["2026-01-06"]
    assert body["inputs_used"]["brent_observation_date"] == "2026-01-06"
    assert body["inputs_used"]["fx_observation_date"] == "2026-01-06"
    assert body["timezone"] == "Asia/Ho_Chi_Minh"
    assert body["currency"] == "VND"
    assert body["dataset_run_id"] == "28b22922e761cb08a8d8"
    assert isinstance(body["execution_duration_ms"], int) and body["execution_duration_ms"] >= 0

    fc = body["forecasts"][0]
    assert fc["horizon"] == 1
    assert "2026-01-08" in fc["target_effective_at_local"]
    assert fc["component_status"]["price"] == "available"
    assert fc["component_status"]["explanation"] == "unavailable"
    assert fc["scenario_no_bog"]["predicted_price"] > 0

    expl = fc["explanation"]
    assert expl["status"] == "unavailable"
    assert expl["unavailable_reason"] is not None
    assert expl["base_value"] is None
    assert expl["y_pred_explained"] is None
    assert expl["top_driver"] is None
    assert expl["contributions_vnd"] == {}
    assert expl["top_features"] == []
    assert set(expl["answers"].keys()) == UNIFIED_Q_KEYS
    assert expl["specification_status"]["t33_completion_status"] == "DONE_WITH_SUPPLEMENTARY_Q6"


@pytest.mark.parametrize(
    "failing_method,expected_component",
    [
        ("predict_bog_probability", "bog_probability"),
        ("predict_bog_scenario", "bog_scenario"),
    ],
)
def test_forecast_isolates_bog_component_failures(
    api_bundle: tuple[PetroTwinForecastService, TestClient],
    monkeypatch: pytest.MonkeyPatch,
    failing_method: str,
    expected_component: str,
) -> None:
    svc, client = api_bundle
    assert svc.inference is not None

    def _fail(*_args, **_kwargs):
        raise RuntimeError(f"Injected failure in {failing_method}")

    monkeypatch.setattr(svc.inference, failing_method, _fail)

    resp = client.post(
        "/api/v1/forecast",
        json={
            "product_ids": ["gasoline_ron95_iii"],
            "target_effective_at_local": "2025-12-31T18:00:00+07:00",
            "brent_usd_per_barrel": 74.2,
            "brent_observation_date": "2025-12-30",
            "usd_vnd_rate": 25400.0,
            "fx_observation_date": "2025-12-30",
            "model_role": "primary",
            "persist_to_log": False,
        },
    )
    assert resp.status_code == 200
    fc = resp.json()["forecasts"][0]
    assert fc["scenario_no_bog"]["predicted_price"] > 0
    assert fc["component_status"]["price"] == "available"
    assert fc["component_status"][expected_component] == "unavailable"
    assert fc["component_status"]["explanation"] == "available"
    assert fc["explanation"]["status"] == "available"


def test_forecast_default_four_target_products(
    api_bundle: tuple[PetroTwinForecastService, TestClient],
) -> None:
    _, client = api_bundle
    expected_products = [
        "gasoline_e10_ron95_iii",
        "gasoline_e5_ron92_ii",
        "diesel_0001s_v",
        "diesel_005s_ii",
    ]
    resp = client.post(
        "/api/v1/forecast",
        json={
            "target_effective_at_local": "2026-01-08T15:00:00+07:00",
            "brent_usd_per_barrel": 76.5,
            "brent_observation_date": "2026-01-06",
            "usd_vnd_rate": 25420.0,
            "fx_observation_date": "2026-01-06",
            "model_role": "primary",
            "persist_to_log": False,
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert [f["product_id"] for f in body["forecasts"]] == expected_products
    by_pid = {fc["product_id"]: fc for fc in body["forecasts"]}
    assert by_pid["gasoline_e10_ron95_iii"]["used_fallback"] is True
    assert by_pid["gasoline_e10_ron95_iii"]["fallback_reason"] == "insufficient_history"
    for direct_pid in ("gasoline_e5_ron92_ii", "diesel_0001s_v", "diesel_005s_ii"):
        assert by_pid[direct_pid]["used_fallback"] is False
        assert by_pid[direct_pid]["fallback_reason"] is None

    for fc in body["forecasts"]:
        assert fc["horizon"] == 1
        assert fc["scenario_no_bog"]["predicted_price"] > 0
        assert set(fc["explanation"]["answers"].keys()) == UNIFIED_Q_KEYS
