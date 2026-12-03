"""Pydantic v2 request/response contracts for PetroTwin FastAPI backend (T43/T44)."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class ForecastRequest(BaseModel):
    """Unified inference request payload for POST /api/v1/forecast."""

    model_config = ConfigDict(extra="forbid")

    product_ids: list[str] | None = Field(
        default=None,
        description="List of fuel product IDs to forecast. Defaults to the 4 primary retail products.",
    )
    target_effective_at_local: str | None = Field(
        default=None,
        description="Target adjustment timestamp in ISO-8601 (+07:00). Defaults to next Thursday 15:00+07:00.",
    )
    brent_usd_per_barrel: float | None = Field(
        default=None,
        gt=0,
        description="Brent crude oil price (USD/barrel). Defaults to latest observed value.",
    )
    brent_observation_date: str | None = Field(
        default=None,
        description="Observation date (YYYY-MM-DD) for Brent price.",
    )
    usd_vnd_rate: float | None = Field(
        default=None,
        gt=0,
        description="USD/VND exchange rate. Defaults to latest observed value.",
    )
    fx_observation_date: str | None = Field(
        default=None,
        description="Observation date (YYYY-MM-DD) for USD/VND rate.",
    )
    model_role: Literal["primary", "backup"] = Field(
        default="primary",
        description="Model role: 'primary' (SARIMAX tuned) or 'backup' (XGBoost tuned).",
    )
    persist_to_log: bool = Field(
        default=True,
        description="Whether to persist generated forecasts into T41 forecast_log.",
    )
    trigger_source: str = Field(
        default="api_on_demand",
        min_length=1,
        max_length=64,
        description="Origin of the forecast trigger (e.g. api_on_demand, t14_event, dashboard_manual).",
    )

    @field_validator("product_ids")
    @classmethod
    def _validate_products(cls, v: list[str] | None) -> list[str] | None:
        if v is None:
            return None
        if len(v) == 0:
            raise ValueError("product_ids cannot be an empty list.")
        cleaned = [p.strip() for p in v]
        if any(not p for p in cleaned):
            raise ValueError("product_ids contains empty string.")
        if len(set(cleaned)) != len(cleaned):
            raise ValueError("product_ids contains duplicate entries.")
        return cleaned


class ScenarioNoBog(BaseModel):
    predicted_price: float
    unit_code: str
    model_version: str
    model_role: str


class ScenarioWithBog(BaseModel):
    available: bool
    predicted_price: float | None = None
    assumed_bog_amount: float | None = None
    scenario_delta: float | None = None
    unit_code: str
    assumption_note: str


class BogProbabilityResult(BaseModel):
    p_spend: float | None = None
    p_no_spend: float | None = None
    threshold: float = 0.5
    predicted_label: str | None = None
    confidence_band: str
    calibration_verified: bool = False
    provisional_note: str


class TopDriver(BaseModel):
    group: str
    contribution_vnd: float


class FeatureContribution(BaseModel):
    feature_name: str
    feature_group: str
    shap_value: float


class SpecificationStatus(BaseModel):
    original_verified_questions: list[str]
    supplementary_questions: list[str]
    verified_questions: list[str]
    unresolved_questions: list[str]
    verified_count: int
    unresolved_count: int
    q6_spec_source: str
    q6_spec_doc: str
    t33_completion_status: str


class ExplanationResult(BaseModel):
    status: Literal["available", "unavailable"]
    unavailable_reason: str | None = None
    causal_interpretation: bool = False
    explainer_model: str
    base_value: float | None = None
    y_pred_explained: float | None = None
    top_driver: TopDriver | None = None
    contributions_vnd: dict[str, float]
    top_features: list[FeatureContribution]
    specification_status: SpecificationStatus
    answers: dict[str, str]


class ProductForecastItem(BaseModel):
    forecast_id: str
    product_id: str
    horizon: int = 1
    unit_code: str
    target_effective_at_local: str
    latest_domestic_price: float | None = None
    used_fallback: bool = False
    fallback_reason: str | None = None
    component_status: dict[str, str]
    scenario_no_bog: ScenarioNoBog
    scenario_with_bog: ScenarioWithBog
    bog_probability: BogProbabilityResult
    explanation: ExplanationResult


class ForecastResponse(BaseModel):
    batch_id: str
    forecasted_at_utc: str
    timezone: str = "Asia/Ho_Chi_Minh"
    currency: str = "VND"
    package_id: str
    package_version: str
    model_role: str
    model_version: str
    dataset_run_id: str
    execution_duration_ms: int
    disclaimer: str
    inputs_used: dict[str, Any]
    forecasts: list[ProductForecastItem]


class HealthResponse(BaseModel):
    status: Literal["ok", "degraded"]
    service: str
    checked_at_utc: str
    package_loaded: bool
    package_id: str | None = None
    package_version: str | None = None
    primary_model_version: str | None = None
    backup_model_version: str | None = None
    dataset_run_id: str | None = None
    any_data_stale: bool


class ReadyResponse(BaseModel):
    ready: bool
    status: Literal["ready", "not_ready"]
    service: str
    checked_at_utc: str
    package_loaded: bool
    package_id: str | None = None
    package_version: str | None = None
    reason: str | None = None


class ReconciliationRunItem(BaseModel):
    reconciliation_id: str
    reconciled_at_utc: str
    matched_count: int
    total_reconciled_count: int
    mae: float | None = None
    rmse: float | None = None
    mape: float | None = None
    directional_accuracy: float | None = None
    retrain_recommended: bool
    notes: str | None = None


class ReconciliationHistoryResponse(BaseModel):
    count: int
    runs: list[ReconciliationRunItem]


class ReconcileRequest(BaseModel):
    tolerance_hours: float = Field(default=48.0, gt=0, le=336.0)
