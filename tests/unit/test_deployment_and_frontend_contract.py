"""Automated verification of Render, Vercel, frontend contracts, and backend production middleware."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import MagicMock

import yaml
from fastapi.testclient import TestClient

from backend.app.main import create_app

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_render_blueprint_configuration() -> None:
    render_path = REPO_ROOT / "render.yaml"
    assert render_path.is_file()
    doc = yaml.safe_load(render_path.read_text(encoding="utf-8"))
    svc = doc["services"][0]
    assert svc["type"] == "web"
    assert svc["runtime"] == "python"
    assert svc["healthCheckPath"] == "/health"
    assert "--host 0.0.0.0" in svc["startCommand"]
    assert "$PORT" in svc["startCommand"]
    env_map = {item["key"]: item for item in svc["envVars"]}
    assert env_map["PYTHON_VERSION"]["value"] == "3.13.15"
    assert env_map["PETROTWIN_DB_SSL"]["value"] == "true"
    assert env_map["PETROTWIN_DB_PASSWORD"]["sync"] is False
    assert "value" not in env_map["PETROTWIN_DB_PASSWORD"]


def test_frontend_vercel_and_contract_integrity() -> None:
    fe = REPO_ROOT / "frontend"
    pkg = json.loads((fe / "package.json").read_text(encoding="utf-8"))
    assert "next" in pkg["dependencies"]
    assert "react" in pkg["dependencies"]
    for script in ("dev", "build", "start", "lint", "typecheck", "test"):
        assert script in pkg["scripts"]

    vercel = json.loads((fe / "vercel.json").read_text(encoding="utf-8"))
    assert vercel["framework"] == "nextjs"
    assert vercel["buildCommand"] == "npm run build"

    tsconfig = json.loads((fe / "tsconfig.json").read_text(encoding="utf-8"))
    assert tsconfig["compilerOptions"]["strict"] is True

    api_ts = (fe / "src" / "lib" / "api.ts").read_text(encoding="utf-8")
    assert "NEXT_PUBLIC_API_BASE_URL" in api_ts
    assert "PETROTWIN_DB_PASSWORD" not in api_ts
    assert "mysql+pymysql" not in api_ts

    sidebar_tsx = (fe / "src" / "components" / "TradingSidebar.tsx").read_text(encoding="utf-8")
    workspace_tsx = (fe / "src" / "components" / "PetroTwinWorkspace.tsx").read_text(encoding="utf-8")
    for section_id in (
        '"overview"',
        '"market"',
        '"forecast"',
        '"bog"',
        '"history"',
        '"reconciliation"',
        '"performance"',
        '"monitoring"',
        '"data-quality"',
        '"health"',
    ):
        assert section_id in sidebar_tsx
    assert '"xai"' not in sidebar_tsx
    assert "XaiPanel" not in workspace_tsx
    assert "used_fallback" in workspace_tsx
    assert "FallbackBanner" in workspace_tsx
    assert "StaleDataBanner" not in workspace_tsx
    assert "Click RUN FORECAST" not in workspace_tsx
    assert "MarketTerminalView" in workspace_tsx
    market_tsx = (fe / "src" / "components" / "MarketTerminalView.tsx").read_text(encoding="utf-8")
    assert "Click RUN FORECAST" not in market_tsx
    assert "PriceChart" in market_tsx
    assert "ForecastExplanationPanel" in market_tsx


def test_backend_request_id_cors_and_safe_500_without_traceback(monkeypatch) -> None:
    monkeypatch.setenv("PETROTWIN_CORS_ORIGINS", "https://petrotwin.vercel.app")
    fake_svc = MagicMock()
    fake_svc.get_health.side_effect = ZeroDivisionError("sensitive internal detail")
    app = create_app(service=fake_svc)

    with TestClient(app, raise_server_exceptions=False) as client:
        resp = client.get("/health", headers={"Origin": "https://petrotwin.vercel.app"})
        assert resp.status_code == 500
        assert "X-Request-ID" in resp.headers
        assert resp.headers.get("access-control-allow-origin") == "https://petrotwin.vercel.app"
        body = resp.json()
        assert body["error"]["code"] == "INTERNAL_SERVER_ERROR"
        assert "sensitive internal detail" not in resp.text
        assert "Traceback" not in resp.text


def _make_stub_service(
    *,
    loaded: bool = True,
    using_tidb: bool = True,
    ping_exc: Exception | None = None,
    freshness_result: dict | None = None,
    freshness_exc: Exception | None = None,
    market_exc: Exception | None = None,
):
    from types import SimpleNamespace
    from backend.app.service import PetroTwinForecastService

    svc = PetroTwinForecastService.__new__(PetroTwinForecastService)
    svc.package = (
        SimpleNamespace(
            package_id="petrotwin-m4-v1",
            package_version="1.0.0",
            manifest={
                "models": {
                    "primary": {"model_version": "sarimax-v1"},
                    "backup": {"model_version": "xgb-v1"},
                },
                "dataset": {"dataset_run_id": "d9e38dd3480ce075d21b"},
            },
        )
        if loaded
        else None
    )
    svc.inference = object() if loaded else None
    svc._load_error = None if loaded else "Model package not loaded."
    svc._rollback_info = None
    svc.store = MagicMock()
    if ping_exc is not None:
        svc.store.ping.side_effect = ping_exc
    else:
        svc.store.ping.return_value = True
    svc.store.get_active_model_registry_entry.return_value = None
    svc._using_tidb = lambda: using_tidb

    if freshness_exc is not None:
        svc.get_freshness = MagicMock(side_effect=freshness_exc)
    else:
        svc.get_freshness = MagicMock(
            return_value=freshness_result or {"any_stale": False, "sources": {}}
        )

    if market_exc is not None:
        svc._fetch_tidb_latest_market_observations = MagicMock(side_effect=market_exc)
    else:
        svc._fetch_tidb_latest_market_observations = MagicMock(
            return_value={
                "brent_dated_usd_bbl": {"observation_date": "2026-12-22", "value": 93.05},
                "usd_vnd_sbv_reference": {"observation_date": "2026-12-23", "value": 25719.0},
            }
        )
    return svc


def test_live_health_ready_when_tidb_disconnected() -> None:
    svc = _make_stub_service(
        loaded=True,
        using_tidb=True,
        ping_exc=RuntimeError("TiDB connection lost"),
        freshness_exc=RuntimeError("TiDB connection lost"),
    )
    app = create_app(service=svc)
    with TestClient(app) as client:
        live = client.get("/live")
        assert live.status_code == 200
        assert live.json()["alive"] is True

        health = client.get("/health")
        assert health.status_code == 200
        h_body = health.json()
        assert h_body["status"] == "degraded"
        assert h_body["dependencies"]["database"] == "unavailable"
        assert h_body["dependencies"]["data_freshness"] == "degraded"
        assert "TiDB connection lost" in (h_body["freshness_error"] or "")

        ready = client.get("/ready")
        assert ready.status_code == 503
        assert ready.json()["ready"] is False
        assert "database unavailable" in (ready.json()["reason"] or "").lower()


def test_live_health_ready_when_usd_vnd_missing_in_tidb() -> None:
    """Regression for 2026-12-24: missing USD/VND must NOT crash /health with 503,
    but /ready MUST return 503 to prevent false readiness."""
    missing_err = RuntimeError(
        "TiDB view v_current_market_observation is missing required Brent or USD/VND observations."
    )
    svc = _make_stub_service(
        loaded=True,
        using_tidb=True,
        freshness_exc=missing_err,
        market_exc=missing_err,
    )
    app = create_app(service=svc)
    with TestClient(app) as client:
        assert client.get("/live").status_code == 200

        health = client.get("/health")
        assert health.status_code == 200
        h_body = health.json()
        assert h_body["status"] == "degraded"
        assert h_body["dependencies"]["database"] == "ok"
        assert h_body["dependencies"]["data_freshness"] == "degraded"
        assert "USD/VND" in (h_body["freshness_error"] or "")

        ready = client.get("/ready")
        assert ready.status_code == 503
        assert ready.json()["ready"] is False
        assert "USD/VND" in (ready.json()["reason"] or "")


def test_live_health_ready_when_data_is_stale() -> None:
    svc = _make_stub_service(
        loaded=True,
        using_tidb=True,
        freshness_result={"any_stale": True, "sources": {}},
    )
    app = create_app(service=svc)
    with TestClient(app) as client:
        assert client.get("/live").status_code == 200

        health = client.get("/health")
        assert health.status_code == 200
        h_body = health.json()
        assert h_body["status"] == "ok"
        assert h_body["any_data_stale"] is True
        assert h_body["dependencies"]["data_freshness"] == "stale"

        ready = client.get("/ready")
        assert ready.status_code == 200
        assert ready.json()["ready"] is True


def test_live_health_ready_when_model_not_loaded() -> None:
    svc = _make_stub_service(loaded=False, using_tidb=True)
    app = create_app(service=svc)
    with TestClient(app) as client:
        assert client.get("/live").status_code == 200

        health = client.get("/health")
        assert health.status_code == 200
        h_body = health.json()
        assert h_body["status"] == "degraded"
        assert h_body["package_loaded"] is False
        assert h_body["dependencies"]["model_package"] == "unavailable"

        ready = client.get("/ready")
        assert ready.status_code == 503
        assert ready.json()["ready"] is False
        assert ready.json()["package_loaded"] is False
