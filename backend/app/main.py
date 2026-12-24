"""FastAPI application entrypoint for PetroTwin (T44)."""

from __future__ import annotations

import json
import logging
import os
import time
import uuid
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

logger = logging.getLogger("petrotwin.api")


def _parse_cors_origins() -> list[str]:
    raw = os.environ.get("PETROTWIN_CORS_ORIGINS", "*").strip()
    if not raw or raw == "*":
        return ["*"]
    origins = [origin.strip() for origin in raw.split(",") if origin.strip()]
    return origins or ["*"]

from backend.app.schemas import (
    ForecastRequest,
    ForecastResponse,
    HealthResponse,
    LiveResponse,
    ReadyResponse,
    ReconcileRequest,
    ReconciliationHistoryResponse,
)
from backend.app.service import PetroTwinForecastService


def create_app(service: PetroTwinForecastService | None = None) -> FastAPI:
    """Application factory supporting dependency injection for unit/integration tests."""

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if not hasattr(app.state, "service") or app.state.service is None:
            cfg_path = os.environ.get("PETROTWIN_MLOPS_CONFIG", "configs/mlops.yaml")
            app.state.service = PetroTwinForecastService(config_path=cfg_path, auto_load=True)
        try:
            yield
        finally:
            svc: PetroTwinForecastService | None = getattr(app.state, "service", None)
            if svc is not None:
                svc.close()

    app = FastAPI(
        title="PetroTwin Forecasting & Monitoring API",
        version="1.0.0",
        description=(
            "Vietnamese domestic fuel price forecasting API serving T35 verified model packages "
            "(Price + BOG probability + 2 BOG scenarios + TreeSHAP XAI) and T41 monitoring."
        ),
        lifespan=lifespan,
    )

    if service is not None:
        app.state.service = service

    @app.middleware("http")
    async def _structured_request_logging(request: Request, call_next: Any) -> Any:
        req_id = request.headers.get("x-request-id") or uuid.uuid4().hex[:12]
        t0 = time.perf_counter()
        try:
            response = await call_next(request)
        except Exception:
            logger.exception("Unhandled API error on %s %s", request.method, request.url.path)
            response = JSONResponse(
                status_code=500,
                content={
                    "error": {
                        "code": "INTERNAL_SERVER_ERROR",
                        "message": "Internal server error.",
                        "details": {},
                    }
                },
            )
        duration_ms = max(0, round((time.perf_counter() - t0) * 1000))
        response.headers["X-Request-ID"] = req_id
        logger.info(
            json.dumps(
                {
                    "event": "http_request",
                    "request_id": req_id,
                    "method": request.method,
                    "path": request.url.path,
                    "status_code": response.status_code,
                    "duration_ms": duration_ms,
                }
            )
        )
        return response

    cors_origins = _parse_cors_origins()
    app.add_middleware(
        CORSMiddleware,
        allow_origins=cors_origins,
        allow_credentials=cors_origins != ["*"],
        allow_methods=["*"],
        allow_headers=["*"],
    )

    def _get_service(request: Request) -> PetroTwinForecastService:
        svc: PetroTwinForecastService | None = getattr(request.app.state, "service", None)
        if svc is None:
            raise HTTPException(
                status_code=503,
                detail="PetroTwinForecastService is not initialized.",
            )
        return svc

    @app.exception_handler(ValueError)
    async def _value_error_handler(_request: Request, exc: ValueError) -> JSONResponse:
        return JSONResponse(
            status_code=400,
            content={"error": {"code": "BAD_REQUEST", "message": str(exc), "details": {}}},
        )

    @app.exception_handler(RuntimeError)
    async def _runtime_error_handler(_request: Request, exc: RuntimeError) -> JSONResponse:
        return JSONResponse(
            status_code=503,
            content={"error": {"code": "SERVICE_UNAVAILABLE", "message": str(exc), "details": {}}},
        )

    @app.exception_handler(Exception)
    async def _unhandled_error_handler(request: Request, _exc: Exception) -> JSONResponse:
        logger.exception("Unhandled API error on %s %s", request.method, request.url.path)
        return JSONResponse(
            status_code=500,
            content={
                "error": {
                    "code": "INTERNAL_SERVER_ERROR",
                    "message": "Internal server error.",
                    "details": {},
                }
            },
        )

    @app.get("/live", response_model=LiveResponse, tags=["System"])
    def live(request: Request) -> dict[str, Any]:
        svc: PetroTwinForecastService | None = getattr(request.app.state, "service", None)
        if svc is not None:
            return svc.get_liveness()
        from datetime import UTC, datetime

        return {
            "alive": True,
            "status": "alive",
            "service": "petrotwin-api",
            "checked_at_utc": datetime.now(UTC).isoformat(),
        }

    @app.get("/health", response_model=HealthResponse, tags=["System"])
    def health(request: Request) -> dict[str, Any]:
        return _get_service(request).get_health()

    @app.get(
        "/ready",
        response_model=ReadyResponse,
        responses={503: {"description": "Model package is not loaded or failed verification."}},
        tags=["System"],
    )
    def ready(request: Request) -> Any:
        readiness = _get_service(request).get_readiness()
        if not readiness["ready"]:
            return JSONResponse(
                status_code=503,
                content={
                    **readiness,
                    "error": {
                        "code": "SERVICE_UNAVAILABLE",
                        "message": readiness["reason"] or "Model package not loaded.",
                        "details": {},
                    },
                },
            )
        return readiness

    @app.get("/status", tags=["System"])
    def status(request: Request) -> dict[str, Any]:
        return _get_service(request).get_status()

    @app.get("/api/v1/products", tags=["Reference"])
    def list_products(request: Request) -> dict[str, Any]:
        return _get_service(request).get_products_overview()

    @app.post("/api/v1/forecast", response_model=ForecastResponse, tags=["Forecast"])
    def create_forecast(payload: ForecastRequest, request: Request) -> dict[str, Any]:
        svc = _get_service(request)
        return svc.predict_unified(
            product_ids=payload.product_ids,
            target_effective_at_local=payload.target_effective_at_local,
            brent_usd_per_barrel=payload.brent_usd_per_barrel,
            brent_observation_date=payload.brent_observation_date,
            usd_vnd_rate=payload.usd_vnd_rate,
            fx_observation_date=payload.fx_observation_date,
            model_role=payload.model_role,
            persist_to_log=payload.persist_to_log,
            trigger_source=payload.trigger_source,
        )

    @app.get("/api/v1/forecasts/latest", tags=["Forecast"])
    def latest_forecasts(
        request: Request,
        model_role: str | None = Query(default=None),
    ) -> dict[str, Any]:
        return _get_service(request).get_latest_forecasts(model_role=model_role)

    @app.get("/api/v1/forecasts/history", tags=["Forecast"])
    def forecast_history(
        request: Request,
        product_id: str | None = Query(default=None),
        limit: int = Query(default=500, ge=1, le=5000),
        official_tail: int = Query(default=500, ge=5, le=2000),
    ) -> dict[str, Any]:
        return _get_service(request).get_forecast_history(
            product_id=product_id, limit=limit, official_tail=official_tail
        )

    @app.get("/api/v1/monitoring/metrics", tags=["Monitoring"])
    def monitoring_metrics(
        request: Request,
        product_id: str | None = Query(default=None),
    ) -> dict[str, Any]:
        return _get_service(request).get_monitoring_metrics(product_id=product_id)

    @app.post("/api/v1/monitoring/reconcile", tags=["Monitoring"])
    def reconcile_actuals(
        request: Request,
        payload: ReconcileRequest | None = None,
    ) -> dict[str, Any]:
        tol = payload.tolerance_hours if payload is not None else 48.0
        return _get_service(request).run_reconciliation(tolerance_hours=tol)

    @app.get(
        "/api/v1/monitoring/reconciliation/history",
        response_model=ReconciliationHistoryResponse,
        tags=["Monitoring"],
    )
    def reconciliation_history(
        request: Request,
        limit: int = Query(default=50, ge=1, le=500),
    ) -> dict[str, Any]:
        return _get_service(request).get_reconciliation_history(limit=limit)

    return app


app = create_app()
