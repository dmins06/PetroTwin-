"""Unit and API integrity tests for T33 Q6, T43 contract, and T44 backend hardening."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from backend.app.main import create_app
from backend.app.service import PetroTwinForecastService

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

    cfg_path = tmp_path / "mlops_test.yaml"
    tmp_path.mkdir(parents=True, exist_ok=True)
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
    return PetroTwinForecastService(config_path=cfg_path, repo_root=repo_root, auto_load=auto_load)


@pytest.fixture()
def api_bundle(tmp_path: Path) -> tuple[PetroTwinForecastService, TestClient]:
    svc = _make_service(tmp_path)
    app = create_app(service=svc)
    return svc, TestClient(app)


def test_2026_xgboost_forecast_preserves_timestamp_and_runs_real_treeshap(
    api_bundle: tuple[PetroTwinForecastService, TestClient],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    svc, client = api_bundle
    assert svc.inference is not None

    seen_years: list[int] = []
    orig_predict = svc.inference.predict_price
    orig_explain = svc.inference.explain_price

    def spy_predict(df: pd.DataFrame, *args, **kwargs):
        ts = pd.to_datetime(df["effective_at_local"], utc=True).dt.tz_convert("Asia/Ho_Chi_Minh")
        seen_years.extend(int(y) for y in ts.dt.year.tolist())
        return orig_predict(df, *args, **kwargs)

    explain_years: list[int] = []

    def spy_explain(df: pd.DataFrame, *args, **kwargs):
        ts = pd.to_datetime(df["effective_at_local"], utc=True).dt.tz_convert("Asia/Ho_Chi_Minh")
        explain_years.extend(int(y) for y in ts.dt.year.tolist())
        return orig_explain(df, *args, **kwargs)

    monkeypatch.setattr(svc.inference, "predict_price", spy_predict)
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
            "model_role": "backup",
            "persist_to_log": True,
        },
    )
    assert resp.status_code == 200
    body = resp.json()

    # Verify both predict_price and explain_price ran ONLY with 2026 (zero 2025 proxy rewrite)
    assert seen_years == [2026]
    assert explain_years == [2026]

    # Top-level T43/T44 metadata
    assert body["dataset_run_id"] == "28b22922e761cb08a8d8"
    assert body["timezone"] == "Asia/Ho_Chi_Minh"
    assert body["currency"] == "VND"
    assert isinstance(body["execution_duration_ms"], int) and body["execution_duration_ms"] >= 0

    fc = body["forecasts"][0]
    assert fc["horizon"] == 1
    assert fc["scenario_no_bog"]["predicted_price"] > 0
    assert fc["bog_probability"]["p_spend"] is not None
    assert fc["component_status"]["price"] == "available"
    assert fc["component_status"]["explanation"] == "available"

    expl = fc["explanation"]
    assert expl["status"] == "available"
    assert expl["unavailable_reason"] is None
    assert expl["explainer_model"] == "xgboost-t31-tuned-v1"
    assert expl["base_value"] is not None
    assert expl["y_pred_explained"] is not None
    assert expl["top_driver"] is not None
    assert expl["causal_interpretation"] is False
    assert set(expl["contributions_vnd"].keys()) == {
        "brent_and_combined",
        "exchange_rate",
        "domestic_price_history",
    }
    assert len(expl["top_features"]) > 0
    assert set(expl["answers"].keys()) == UNIFIED_Q_KEYS
    assert expl["specification_status"]["verified_count"] == 6
    assert "q6_reliability_and_limitations" in expl["specification_status"]["supplementary_questions"]
    assert "không phải quan hệ nhân quả" in expl["answers"]["q1_brent_impact"]
    assert "USD/VND" in expl["answers"]["q2_usd_vnd_impact"]
    assert "lịch sử giá" in expl["answers"]["q3_historical_price_impact"]
    assert "P(SPEND)" in expl["answers"]["q4_bog_usage_reason"]
    assert "Kịch bản" in expl["answers"]["q5_scenario_difference"]
    assert (
        "SHAP mô tả mức đóng góp của feature trong mô hình, không chứng minh quan hệ nhân quả "
        "và không phải khoảng tin cậy thống kê đã hiệu chuẩn."
    ) in expl["answers"]["q6_reliability_and_limitations"]


def test_2026_sarimax_primary_never_uses_xgboost_shap_and_keeps_q4_to_q6_grounded(
    api_bundle: tuple[PetroTwinForecastService, TestClient],
) -> None:
    _, client = api_bundle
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
            "persist_to_log": False,
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    fc = body["forecasts"][0]
    assert fc["scenario_no_bog"]["predicted_price"] > 0
    assert fc["component_status"]["price"] == "available"
    assert fc["component_status"]["explanation"] == "unavailable"

    expl = fc["explanation"]
    assert expl["status"] == "unavailable"
    assert expl["explainer_model"] is None
    assert expl["base_value"] is None
    assert expl["y_pred_explained"] is None
    assert expl["contributions_vnd"] == {}
    assert expl["top_features"] == []
    assert expl["causal_interpretation"] is False
    assert expl["unavailable_reason"] is not None
    assert "XGBoost" in expl["unavailable_reason"]
    assert set(expl["answers"].keys()) == UNIFIED_Q_KEYS
    assert "không khả dụng" in expl["answers"]["q1_brent_impact"]
    assert "P(SPEND)" in expl["answers"]["q4_bog_usage_reason"]
    assert "SHAP mô tả mức đóng góp của feature trong mô hình" in expl["answers"]["q6_reliability_and_limitations"]


def test_missing_market_observation_dates_rejected_with_http_400(
    api_bundle: tuple[PetroTwinForecastService, TestClient],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    svc, client = api_bundle
    monkeypatch.setattr(
        svc.trigger,
        "read_current_snapshot",
        lambda: SimpleNamespace(
            brent_value=75.0,
            brent_date=None,
            fx_value=25400.0,
            fx_date=None,
        ),
    )

    resp_missing_brent_date = client.post(
        "/api/v1/forecast",
        json={
            "product_ids": ["gasoline_ron95_iii"],
            "brent_usd_per_barrel": 75.0,
            "usd_vnd_rate": 25400.0,
            "fx_observation_date": "2026-01-06",
            "persist_to_log": False,
        },
    )
    assert resp_missing_brent_date.status_code == 400
    assert "brent_observation_date" in resp_missing_brent_date.json()["error"]["message"]

    resp_missing_fx_date = client.post(
        "/api/v1/forecast",
        json={
            "product_ids": ["gasoline_ron95_iii"],
            "brent_usd_per_barrel": 75.0,
            "brent_observation_date": "2026-01-06",
            "usd_vnd_rate": 25400.0,
            "persist_to_log": False,
        },
    )
    assert resp_missing_fx_date.status_code == 400
    assert "fx_observation_date" in resp_missing_fx_date.json()["error"]["message"]


def test_ready_endpoint_returns_200_when_loaded_and_503_when_missing(
    api_bundle: tuple[PetroTwinForecastService, TestClient],
    tmp_path: Path,
) -> None:
    _, loaded_client = api_bundle
    ok_resp = loaded_client.get("/ready")
    assert ok_resp.status_code == 200
    ok_body = ok_resp.json()
    assert ok_body["ready"] is True
    assert ok_body["status"] == "ready"
    assert ok_body["package_loaded"] is True
    assert ok_body["package_id"] == "petrotwin-m4-v1"

    missing_svc = _make_service(
        tmp_path / "missing_pkg_case",
        pkg_dir=tmp_path / "nonexistent_package",
        auto_load=True,
    )
    missing_client = TestClient(create_app(service=missing_svc))
    fail_resp = missing_client.get("/ready")
    assert fail_resp.status_code == 503
    fail_body = fail_resp.json()
    assert fail_body["ready"] is False
    assert fail_body["status"] == "not_ready"
    assert fail_body["package_loaded"] is False
    assert fail_body["error"]["code"] == "SERVICE_UNAVAILABLE"


def test_reconciliation_history_endpoint_returns_logged_runs(
    api_bundle: tuple[PetroTwinForecastService, TestClient],
) -> None:
    _, client = api_bundle
    empty_resp = client.get("/api/v1/monitoring/reconciliation/history")
    assert empty_resp.status_code == 200
    assert empty_resp.json()["count"] == 0

    rec_resp = client.post("/api/v1/monitoring/reconcile", json={"tolerance_hours": 48.0})
    assert rec_resp.status_code == 200
    rec_id = rec_resp.json()["reconciliation_id"]

    hist_resp = client.get("/api/v1/monitoring/reconciliation/history", params={"limit": 10})
    assert hist_resp.status_code == 200
    hist_body = hist_resp.json()
    assert hist_body["count"] == 1
    assert hist_body["runs"][0]["reconciliation_id"] == rec_id
    assert isinstance(hist_body["runs"][0]["retrain_recommended"], bool)


@pytest.mark.parametrize(
    "failing_method,expected_unavailable_component,model_role",
    [
        ("predict_bog_probability", "bog_probability", "primary"),
        ("predict_bog_scenario", "bog_scenario", "primary"),
        ("explain_price", "explanation", "backup"),
    ],
)
def test_component_failure_isolation_preserves_price_forecast(
    api_bundle: tuple[PetroTwinForecastService, TestClient],
    monkeypatch: pytest.MonkeyPatch,
    failing_method: str,
    expected_unavailable_component: str,
    model_role: str,
) -> None:
    svc, client = api_bundle
    assert svc.inference is not None

    def _boom(*_args, **_kwargs):
        raise RuntimeError(f"Simulated failure in {failing_method}")

    monkeypatch.setattr(svc.inference, failing_method, _boom)

    resp = client.post(
        "/api/v1/forecast",
        json={
            "product_ids": ["gasoline_ron95_iii"],
            "target_effective_at_local": "2025-12-31T18:00:00+07:00",
            "brent_usd_per_barrel": 74.2,
            "brent_observation_date": "2025-12-30",
            "usd_vnd_rate": 25400.0,
            "fx_observation_date": "2025-12-30",
            "model_role": model_role,
            "persist_to_log": False,
        },
    )
    assert resp.status_code == 200
    assert "Traceback" not in resp.text
    fc = resp.json()["forecasts"][0]
    assert fc["scenario_no_bog"]["predicted_price"] > 0
    assert fc["component_status"]["price"] == "available"
    assert fc["component_status"][expected_unavailable_component] == "unavailable"

    if expected_unavailable_component == "bog_probability":
        assert fc["bog_probability"]["p_spend"] is None
        assert fc["bog_probability"]["confidence_band"] == "unavailable"
    elif expected_unavailable_component == "bog_scenario":
        assert fc["scenario_with_bog"]["available"] is False
        assert fc["scenario_with_bog"]["predicted_price"] is None
    elif expected_unavailable_component == "explanation":
        assert fc["explanation"]["status"] == "unavailable"
        assert "Simulated failure in explain_price" in (fc["explanation"]["unavailable_reason"] or "")
        assert fc["explanation"]["contributions_vnd"] == {}
        assert set(fc["explanation"]["answers"].keys()) == UNIFIED_Q_KEYS


def test_all_four_target_products_verified_through_api(
    api_bundle: tuple[PetroTwinForecastService, TestClient],
) -> None:
    _, client = api_bundle
    target_products = [
        "gasoline_e10_ron95_iii",
        "gasoline_e5_ron92_ii",
        "diesel_0001s_v",
        "diesel_005s_ii",
    ]
    resp = client.post(
        "/api/v1/forecast",
        json={
            "product_ids": target_products,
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
    returned_pids = [item["product_id"] for item in body["forecasts"]]
    assert returned_pids == target_products
    by_pid = {item["product_id"]: item for item in body["forecasts"]}
    assert (
        by_pid["gasoline_e5_ron92_ii"]["scenario_no_bog"]["predicted_price"]
        < by_pid["gasoline_e10_ron95_iii"]["scenario_no_bog"]["predicted_price"]
    )
    for item in body["forecasts"]:
        assert item["scenario_no_bog"]["predicted_price"] > 0
        assert item["horizon"] == 1
        assert "explanation" in item
        assert set(item["explanation"]["answers"].keys()) == UNIFIED_Q_KEYS
        assert item["explanation"]["causal_interpretation"] is False
