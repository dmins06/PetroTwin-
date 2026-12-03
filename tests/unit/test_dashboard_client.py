"""Unit tests for T46 PetroTwinAPIClient (success, retries, HTTP 4xx/5xx, transport errors)."""

from __future__ import annotations

import httpx
import pytest

from dashboard.api_client import PetroTwinAPIClient


class _DummyResponse:
    def __init__(self, status_code: int, payload: dict | None = None, text: str = "") -> None:
        self.status_code = status_code
        self._payload = payload
        self.text = text

    def json(self) -> dict:
        if self._payload is None:
            raise ValueError("No JSON")
        return self._payload


def test_api_client_success_endpoints(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, str]] = []

    class _DummyClient:
        def __init__(self, *args, **kwargs) -> None:
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def request(self, method: str, url: str, **kwargs):
            calls.append((method, url))
            return _DummyResponse(200, {"ok": True, "url": url})

    monkeypatch.setattr(httpx, "Client", _DummyClient)
    client = PetroTwinAPIClient(base_url="http://127.0.0.1:8000/", sleep_fn=lambda _: None)

    assert client.get_health()["ok"] is True
    assert client.get_ready()["ok"] is True
    assert client.get_status()["ok"] is True
    assert client.get_products()["ok"] is True
    assert client.get_forecast_history(product_id="gasoline_e5_ron92_ii")["ok"] is True
    assert client.get_monitoring_metrics(product_id="diesel_005s_ii")["ok"] is True
    assert client.get_reconciliation_history(limit=20)["ok"] is True
    assert client.reconcile_actuals(tolerance_hours=24.0)["ok"] is True
    assert client.create_forecast({"product_ids": ["diesel_005s_ii"]})["ok"] is True
    assert len(calls) == 9


def test_api_client_retries_transient_503_and_transport_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    attempts = {"n": 0}

    class _FlakyClient:
        def __init__(self, *args, **kwargs) -> None:
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def request(self, method: str, url: str, **kwargs):
            attempts["n"] += 1
            if attempts["n"] == 1:
                raise httpx.ConnectTimeout("timeout")
            if attempts["n"] == 2:
                return _DummyResponse(503, {"error": {"code": "SERVICE_UNAVAILABLE"}})
            return _DummyResponse(200, {"status": "ready"})

    monkeypatch.setattr(httpx, "Client", _FlakyClient)
    client = PetroTwinAPIClient(max_retries=3, backoff_seconds=0.0, sleep_fn=lambda _: None)
    assert client.get_ready() == {"status": "ready"}
    assert attempts["n"] == 3


def test_api_client_does_not_retry_400_validation_error(monkeypatch: pytest.MonkeyPatch) -> None:
    attempts = {"n": 0}

    class _BadReqClient:
        def __init__(self, *args, **kwargs) -> None:
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def request(self, method: str, url: str, **kwargs):
            attempts["n"] += 1
            return _DummyResponse(400, {"error": {"code": "BAD_REQUEST", "message": "Invalid"}})

    monkeypatch.setattr(httpx, "Client", _BadReqClient)
    client = PetroTwinAPIClient(max_retries=3, sleep_fn=lambda _: None)
    with pytest.raises(RuntimeError, match="400"):
        client.create_forecast({"product_ids": ["unknown"]})
    assert attempts["n"] == 1
