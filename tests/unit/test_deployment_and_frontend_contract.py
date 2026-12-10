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
