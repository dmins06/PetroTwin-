"""Regression tests for BOG decision logic, threshold lookup, and failure isolation."""

from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest
import yaml
from fastapi.testclient import TestClient

from backend.app.main import create_app
from backend.app.service import PetroTwinForecastService

REPO_ROOT = Path(__file__).resolve().parents[2]


def _make_isolated_service(tmp_path: Path) -> PetroTwinForecastService:
    raw = yaml.safe_load((REPO_ROOT / "configs" / "mlops.yaml").read_text(encoding="utf-8"))
    raw["package"]["registry_path"] = str(tmp_path / "registry.json")
    raw["trigger"]["state_path"] = str(tmp_path / "trigger_state.json")
    raw["monitoring"]["db_path"] = str(tmp_path / "forecast_log.db")
    raw["logging"]["log_file"] = str(tmp_path / "mlops.log")
    cfg_path = tmp_path / "mlops.yaml"
    cfg_path.write_text(yaml.safe_dump(raw, sort_keys=False), encoding="utf-8")
    return PetroTwinForecastService(config_path=cfg_path, repo_root=REPO_ROOT, auto_load=True)


def _forecast_payload(product_ids: list[str]) -> dict:
    return {
        "product_ids": product_ids,
        "target_effective_at_local": "2026-01-08T15:00:00+07:00",
        "brent_usd_per_barrel": 76.5,
        "brent_observation_date": "2026-01-06",
        "usd_vnd_rate": 25420.0,
        "fx_observation_date": "2026-01-06",
        "model_role": "primary",
        "persist_to_log": False,
    }


def test_bog_no_spend_disables_with_bog_scenario_while_preserving_p_spend(tmp_path: Path) -> None:
    svc = _make_isolated_service(tmp_path)
    try:
        with TestClient(create_app(service=svc)) as client:
            resp = client.post("/api/v1/forecast", json=_forecast_payload(["gasoline_e5_ron92_ii"]))
            assert resp.status_code == 200
            fc = resp.json()["forecasts"][0]
            assert fc["scenario_no_bog"]["predicted_price"] > 0
            assert fc["bog_probability"]["predicted_label"] == "NO_SPEND"
            assert fc["bog_probability"]["p_spend"] is not None
            assert fc["bog_probability"]["p_spend"] < fc["bog_probability"]["threshold"]
            assert fc["scenario_with_bog"]["available"] is False
            assert fc["scenario_with_bog"]["predicted_price"] is None
            assert fc["scenario_with_bog"]["assumed_bog_amount"] is None
            assert "NO_SPEND" in fc["scenario_with_bog"]["assumption_note"]
    finally:
        svc.close()


def test_bog_spend_with_sufficient_history_exposes_with_bog_scenario(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    svc = _make_isolated_service(tmp_path)
    try:
        orig_predict = svc.inference.predict_bog_probability

        def _force_spend(features: pd.DataFrame) -> pd.DataFrame:
            df = orig_predict(features).copy()
            df["p_spend"] = 0.72
            df["p_no_spend"] = 0.28
            df["predicted_spend"] = 1
            return df

        monkeypatch.setattr(svc.inference, "predict_bog_probability", _force_spend)
        with TestClient(create_app(service=svc)) as client:
            resp = client.post("/api/v1/forecast", json=_forecast_payload(["gasoline_e5_ron92_ii"]))
            assert resp.status_code == 200
            fc = resp.json()["forecasts"][0]
            assert fc["bog_probability"]["predicted_label"] == "SPEND"
            assert fc["bog_probability"]["p_spend"] == pytest.approx(0.72)
            assert fc["scenario_with_bog"]["available"] is True
            assert fc["scenario_with_bog"]["predicted_price"] is not None
            assert fc["scenario_with_bog"]["assumed_bog_amount"] > 0
            assert fc["scenario_with_bog"]["predicted_price"] < fc["scenario_no_bog"]["predicted_price"]
    finally:
        svc.close()


def test_bog_spend_with_insufficient_history_marks_scenario_unavailable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    svc = _make_isolated_service(tmp_path)
    try:
        orig_predict = svc.inference.predict_bog_probability

        def _force_spend(features: pd.DataFrame) -> pd.DataFrame:
            df = orig_predict(features).copy()
            df["p_spend"] = 0.81
            df["p_no_spend"] = 0.19
            df["predicted_spend"] = 1
            return df

        monkeypatch.setattr(svc.inference, "predict_bog_probability", _force_spend)
        with TestClient(create_app(service=svc)) as client:
            resp = client.post("/api/v1/forecast", json=_forecast_payload(["diesel_0001s_v"]))
            assert resp.status_code == 200
            fc = resp.json()["forecasts"][0]
            assert fc["bog_probability"]["predicted_label"] == "SPEND"
            assert fc["scenario_with_bog"]["available"] is False
            assert fc["scenario_with_bog"]["predicted_price"] is None
            assert "insufficient historical" in fc["scenario_with_bog"]["assumption_note"].lower()
    finally:
        svc.close()


def test_bog_uses_configured_model_threshold_not_hardcoded_half(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    svc = _make_isolated_service(tmp_path)
    try:
        monkeypatch.setattr(svc.package.bog_probability, "threshold", 0.30)
        orig_predict = svc.inference.predict_bog_probability

        def _mid_prob(features: pd.DataFrame) -> pd.DataFrame:
            df = orig_predict(features).copy()
            df["p_spend"] = 0.35
            df["p_no_spend"] = 0.65
            df["predicted_spend"] = 1
            return df

        monkeypatch.setattr(svc.inference, "predict_bog_probability", _mid_prob)
        with TestClient(create_app(service=svc)) as client:
            resp = client.post("/api/v1/forecast", json=_forecast_payload(["gasoline_e5_ron92_ii"]))
            assert resp.status_code == 200
            fc = resp.json()["forecasts"][0]
            assert fc["bog_probability"]["threshold"] == pytest.approx(0.30)
            assert fc["bog_probability"]["predicted_label"] == "SPEND"
            assert fc["scenario_with_bog"]["available"] is True
    finally:
        svc.close()


def test_bog_missing_probability_or_scenario_failure_preserves_base_forecast(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    svc = _make_isolated_service(tmp_path)
    try:
        monkeypatch.setattr(
            svc.inference,
            "predict_bog_probability",
            lambda _f: (_ for _ in ()).throw(RuntimeError("BOG model missing")),
        )
        with TestClient(create_app(service=svc)) as client:
            resp = client.post("/api/v1/forecast", json=_forecast_payload(["gasoline_e5_ron92_ii"]))
            assert resp.status_code == 200
            fc = resp.json()["forecasts"][0]
            assert fc["scenario_no_bog"]["predicted_price"] > 0
            assert fc["component_status"]["price"] == "available"
            assert fc["component_status"]["bog_probability"] == "unavailable"
            assert fc["scenario_with_bog"]["available"] is False
    finally:
        svc.close()
