"""HTTP client connecting the T46 Streamlit dashboard to the T44 FastAPI backend."""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

import httpx


class PetroTwinAPIClient:
    """Typed HTTP wrapper over the PetroTwin FastAPI endpoints with bounded transient retry."""

    def __init__(
        self,
        base_url: str = "http://127.0.0.1:8000",
        timeout: float = 30.0,
        max_retries: int = 2,
        backoff_seconds: float = 0.25,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.max_retries = max(1, int(max_retries))
        self.backoff_seconds = float(backoff_seconds)
        self._sleep = sleep_fn

    def _request(self, method: str, path: str, **kwargs: Any) -> dict[str, Any]:
        url = f"{self.base_url}{path}"
        last_exc: Exception | None = None
        for attempt in range(1, self.max_retries + 1):
            try:
                with httpx.Client(timeout=self.timeout) as client:
                    resp = client.request(method, url, **kwargs)
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                last_exc = exc
                if attempt < self.max_retries:
                    self._sleep(self.backoff_seconds * attempt)
                    continue
                raise RuntimeError(f"API {method} {path} transport error: {exc}") from exc

            if resp.status_code >= 500 and attempt < self.max_retries:
                self._sleep(self.backoff_seconds * attempt)
                continue

            if resp.status_code >= 400:
                try:
                    body = resp.json()
                except ValueError:
                    body = {"detail": resp.text}
                raise RuntimeError(f"API {method} {path} failed ({resp.status_code}): {body}")
            return resp.json()

        raise RuntimeError(f"API {method} {path} failed after retries: {last_exc}")

    def get_health(self) -> dict[str, Any]:
        return self._request("GET", "/health")

    def get_ready(self) -> dict[str, Any]:
        return self._request("GET", "/ready")

    def get_status(self) -> dict[str, Any]:
        return self._request("GET", "/status")

    def get_products(self) -> dict[str, Any]:
        return self._request("GET", "/api/v1/products")

    def create_forecast(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self._request("POST", "/api/v1/forecast", json=payload)

    def get_forecast_history(
        self, *, product_id: str | None = None, limit: int = 100, official_tail: int = 40
    ) -> dict[str, Any]:
        params: dict[str, Any] = {"limit": limit, "official_tail": official_tail}
        if product_id:
            params["product_id"] = product_id
        return self._request("GET", "/api/v1/forecasts/history", params=params)

    def get_monitoring_metrics(self, *, product_id: str | None = None) -> dict[str, Any]:
        params: dict[str, Any] = {}
        if product_id:
            params["product_id"] = product_id
        return self._request("GET", "/api/v1/monitoring/metrics", params=params)

    def get_reconciliation_history(self, *, limit: int = 50) -> dict[str, Any]:
        return self._request(
            "GET", "/api/v1/monitoring/reconciliation/history", params={"limit": int(limit)}
        )

    def reconcile_actuals(self, *, tolerance_hours: float = 48.0) -> dict[str, Any]:
        return self._request(
            "POST", "/api/v1/monitoring/reconcile", json={"tolerance_hours": tolerance_hours}
        )
