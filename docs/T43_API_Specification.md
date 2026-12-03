# T43 — API Specification & Data Contract

## 1. Task Information

| Field | Value |
|---|---|
| Task | T43 (Phase 5 · API Specification) |
| Owner | M5 — Nguyễn Văn Sơn |
| Collaborator | M4 |
| Dependencies | T33 (`docs/T33_Q6_Specification.md`), T35 (`petrotwin-m4-v1`), T40 (`configs/mlops.yaml`) |
| Implementation | `backend/app/schemas.py`, `backend/app/service.py`, `backend/app/main.py` |

---

## 2. General Conventions

- **Base URL (local):** `http://127.0.0.1:8000`
- **Content-Type:** `application/json; charset=utf-8`
- **Timezone:** `Asia/Ho_Chi_Minh` (`+07:00`) for all local adjustment timestamps; UTC (`+00:00`) for system audit timestamps (`forecasted_at_utc`, `checked_at_utc`, `reconciled_at_utc`).
- **Currency & Units:**
  - Currency: `VND`
  - Domestic fuel price: `VND/liter` (except `fuel_oil_35s` in `VND/kg`)
  - Brent crude oil: `USD/barrel`
  - Exchange rate: `VND/USD`
- **Error Envelopes (`400` / `422` / `503`):**
  - `400 BAD_REQUEST` (business validation error):
    ```json
    {
      "error": {
        "code": "BAD_REQUEST",
        "message": "Valid brent_observation_date is required (neither provided in request nor available in market snapshot).",
        "details": {}
      }
    }
    ```
  - `422 Unprocessable Entity` (FastAPI/Pydantic schema validation error):
    ```json
    {
      "detail": [
        {
          "type": "greater_than",
          "loc": ["body", "brent_usd_per_barrel"],
          "msg": "Input should be greater than 0"
        }
      ]
    }
    ```
  - `503 SERVICE_UNAVAILABLE` (model package missing or unverified):
    ```json
    {
      "error": {
        "code": "SERVICE_UNAVAILABLE",
        "message": "Model package not loaded.",
        "details": {}
      }
    }
    ```

---

## 3. Endpoints Summary

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/health` | Liveness check, loaded model package metadata, basic freshness (`200 OK`) |
| `GET` | `/ready` | Strict readiness probe: `200 OK` (`ready: true`) when model package is loaded; `503 Service Unavailable` (`ready: false` + error envelope) when unloaded/missing |
| `GET` | `/status` | Detailed MLOps registry status, active/previous versions, data freshness, log counts, retrain policy |
| `GET` | `/api/v1/products` | Supported fuel products, latest official prices, latest Brent & USD/VND snapshot |
| `POST` | `/api/v1/forecast` | Unified inference: `scenario_no_bog`, `scenario_with_bog`, `bog_probability`, and unified Q1–Q6 `explanation` (XAI) with component failure isolation, persisted to `forecast_log` |
| `GET` | `/api/v1/forecasts/history` | Continuous intra-period forecast history + market input series + official actual prices for Dashboard charts |
| `GET` | `/api/v1/monitoring/metrics` | Live reconciled actual-vs-forecast MAE/RMSE/MAPE (`overall`, `by_product`, `by_horizon`, `by_model_version`) + T42 independent benchmark audit + drift/freshness alerts |
| `POST` | `/api/v1/monitoring/reconcile` | Trigger actual-vs-forecast reconciliation against newly published official prices |
| `GET` | `/api/v1/monitoring/reconciliation/history` | List logged reconciliation runs (`limit` 1–500, default `50`) ordered newest-first |

---

## 4. Core Endpoint Contract: `POST /api/v1/forecast`

### 4.1 Request Payload (`ForecastRequest`, `extra="forbid"`)

```json
{
  "product_ids": ["gasoline_ron95_iii", "gasoline_e5_ron92_ii"],
  "target_effective_at_local": "2026-01-08T15:00:00+07:00",
  "brent_usd_per_barrel": 76.45,
  "brent_observation_date": "2026-01-06",
  "usd_vnd_rate": 25420.0,
  "fx_observation_date": "2026-01-06",
  "model_role": "primary",
  "persist_to_log": true,
  "trigger_source": "api_on_demand"
}
```

- `product_ids`: optional non-empty unique list of supported product IDs (validated against package `known_products`/`history_products`; defaults to `configs/mlops.yaml` `trigger.default_products`).
- `target_effective_at_local`: optional ISO-8601 timestamp in `+07:00` (defaults to next Thursday 15:00 `+07:00`).
- `brent_usd_per_barrel`, `usd_vnd_rate`: optional positive floats (`gt=0`; default to latest observed values from `data/raw/`).
- `brent_observation_date`, `fx_observation_date`: optional `YYYY-MM-DD` strings; default to latest market snapshot date. If neither provided nor available in snapshot, returns `400 BAD_REQUEST` (no hardcoded date fallback).
- `model_role`: `"primary"` (`sarimax_tuned`) or `"backup"` (`xgboost_tuned`).

### 4.2 Response Payload (`ForecastResponse`)

```json
{
  "batch_id": "batch-8a1f2c3d4e5f",
  "forecasted_at_utc": "2026-12-02T10:45:00+00:00",
  "timezone": "Asia/Ho_Chi_Minh",
  "currency": "VND",
  "package_id": "petrotwin-m4-v1",
  "package_version": "1.0.0",
  "model_role": "primary",
  "model_version": "sarimax-t31-tuned-v1",
  "dataset_run_id": "28b22922e761cb08a8d8",
  "execution_duration_ms": 842,
  "disclaimer": "PetroTwin is an educational and research project. Forecasts are conditional estimates based on historical data and modeling assumptions — not official MOIT prices. SHAP values explain model feature associations, not causal effects.",
  "inputs_used": {
    "target_effective_at_local": "2025-12-31T18:00:00+07:00",
    "brent_usd_per_barrel": 76.45,
    "brent_observation_date": "2025-12-30",
    "usd_vnd_rate": 25420.0,
    "fx_observation_date": "2025-12-30"
  },
  "forecasts": [
    {
      "forecast_id": "fc-1234abcd5678",
      "product_id": "gasoline_ron95_iii",
      "horizon": 1,
      "unit_code": "VND/liter",
      "target_effective_at_local": "2025-12-31 18:00:00+07:00",
      "latest_domestic_price": 20540.0,
      "component_status": {
        "price": "available",
        "bog_probability": "available",
        "bog_scenario": "available",
        "explanation": "available"
      },
      "scenario_no_bog": {
        "predicted_price": 20715.4,
        "unit_code": "VND/liter",
        "model_version": "sarimax-t31-tuned-v1",
        "model_role": "primary"
      },
      "scenario_with_bog": {
        "available": true,
        "predicted_price": 20415.4,
        "assumed_bog_amount": 300.0,
        "scenario_delta": -300.0,
        "unit_code": "VND/liter",
        "assumption_note": "Illustrative conditional scenario using historical positive median BOG subsidy; pre-BOG base price formula is not independently verified."
      },
      "bog_probability": {
        "p_spend": 0.142,
        "p_no_spend": 0.858,
        "threshold": 0.5,
        "predicted_label": "NO_SPEND",
        "confidence_band": "low",
        "calibration_verified": false,
        "provisional_note": "Provisional binary P(SPEND) model; 2024-2025 validation contained 0 SPEND labels and probability calibration is not independently verified."
      },
      "explanation": {
        "status": "available",
        "unavailable_reason": null,
        "causal_interpretation": false,
        "explainer_model": "xgboost-t31-tuned-v1",
        "base_value": 20490.2,
        "y_pred_explained": 20688.5,
        "top_driver": {
          "group": "brent_and_combined",
          "contribution_vnd": 142.3
        },
        "contributions_vnd": {
          "brent_and_combined": 142.3,
          "exchange_rate": 38.5,
          "domestic_price_history": 17.5
        },
        "top_features": [
          {"feature_name": "brent_usd_per_barrel", "feature_group": "brent", "shap_value": 98.4}
        ],
        "specification_status": {
          "original_verified_questions": [
            "q1_brent_impact",
            "q2_usd_vnd_impact",
            "q3_historical_price_impact",
            "q4_bog_usage_reason",
            "q5_scenario_difference"
          ],
          "supplementary_questions": [
            "q6_reliability_and_limitations"
          ],
          "verified_questions": [
            "q1_brent_impact",
            "q2_usd_vnd_impact",
            "q3_historical_price_impact",
            "q4_bog_usage_reason",
            "q5_scenario_difference",
            "q6_reliability_and_limitations"
          ],
          "unresolved_questions": [],
          "verified_count": 6,
          "unresolved_count": 0,
          "q6_spec_source": "supplementary_specification",
          "q6_spec_doc": "docs/T33_Q6_Specification.md",
          "t33_completion_status": "DONE_WITH_SUPPLEMENTARY_Q6"
        },
        "answers": {
          "q1_brent_impact": "...",
          "q2_usd_vnd_impact": "...",
          "q3_historical_price_impact": "...",
          "q4_bog_usage_reason": "...",
          "q5_scenario_difference": "...",
          "q6_reliability_and_limitations": "..."
        }
      }
    }
  ]
}
```

### 4.3 Missing-Data, 2026 Lock & Failure Isolation Behavior

- **TreeSHAP on `>=2026` events (T33/T35 development lock):**
  - The backend **never** rewrites 2026 timestamps to 2025 or fabricates SHAP values.
  - `explanation.status` is set to `"unavailable"`, `unavailable_reason` explicitly cites the T33/T35 2026 lock, `base_value = null`, `y_pred_explained = null`, `top_driver = null`, `contributions_vnd = {}`, `top_features = []`, and `component_status.explanation = "unavailable"`.
  - `answers.q1_brent_impact`, `q2_usd_vnd_impact`, `q3_historical_price_impact` explicitly state unavailability; `q4_bog_usage_reason`, `q5_scenario_difference`, and `q6_reliability_and_limitations` remain grounded in real runtime outputs.
- **Component Failure Isolation:**
  - Price inference is required (`400`/`503` on error).
  - Non-critical components (`bog_probability`, `bog_scenario`, `explanation`) are isolated: if any fails independently, the endpoint still returns `200 OK` with valid `scenario_no_bog`, `null`/degraded fields for the affected component, and `component_status.<component> = "unavailable"`.

---

## 5. Additional Operational Endpoints

### 5.1 `GET /ready`
- **`200 OK`** when model package is loaded:
  ```json
  {
    "ready": true,
    "status": "ready",
    "service": "petrotwin-api",
    "checked_at_utc": "2026-12-02T10:45:00+00:00",
    "package_loaded": true,
    "package_id": "petrotwin-m4-v1",
    "package_version": "1.0.0",
    "reason": null
  }
  ```
- **`503 Service Unavailable`** when package is missing/unloaded (includes both `ready: false` and structured `error` envelope).

### 5.2 `GET /api/v1/monitoring/reconciliation/history?limit=50`
```json
{
  "count": 1,
  "runs": [
    {
      "reconciliation_id": "rec-1234567890ab",
      "reconciled_at_utc": "2026-12-02T10:46:00+00:00",
      "matched_count": 2,
      "total_reconciled_count": 2,
      "mae": 115.2,
      "rmse": 130.4,
      "mape": 0.56,
      "directional_accuracy": 1.0,
      "retrain_recommended": false,
      "notes": "..."
    }
  ]
}
```

### 5.3 `GET /health`, `GET /status`, and `GET /api/v1/products`
- **`GET /health`**: Returns `HealthResponse` (`status`: `"ok" | "degraded"`, `service`, `checked_at_utc`, `package_loaded`, `package_id`, `package_version`, `primary_model_version`, `backup_model_version`, `dataset_run_id`, `any_data_stale`).
- **`GET /status`**: Returns `health`, `registry` (`active`, `previous`, `history_count`), `freshness` (per-source `latest_date`, `age_days`, `stale`), `forecast_log_summary`, `retrain_policy`, `alerts`, and `load_error`.
- **`GET /api/v1/products`**: Returns `products` (latest official domestic price & unit per `product_id`), `default_products`, and `latest_market` (`brent_usd_per_barrel`, `brent_observation_date`, `usd_vnd_rate`, `fx_observation_date`).

### 5.4 `GET /api/v1/forecasts/history`, `GET /api/v1/monitoring/metrics`, and `POST /api/v1/monitoring/reconcile`
- **`GET /api/v1/forecasts/history`** (`product_id?`, `limit=100`, `official_tail=40`): Returns `continuous_forecasts` from `forecast_log` and `official_actuals` tail series.
- **`GET /api/v1/monitoring/metrics`** (`product_id?`): Returns:
  - `live_monitoring`: `counts`, `overall`, `by_product`, `by_horizon`, `by_model_version`, `by_product_horizon_model`, `pipeline_health`, `retrain_policy`, `alerts`.
  - `freshness`: Brent, USD/VND, and domestic fuel staleness report.
  - `independent_audit_t42`: `summary` and `price_metrics` from `reports/t42/`.
  - `disclaimer`: Research/non-causal disclaimer.
- **`POST /api/v1/monitoring/reconcile`** (`{"tolerance_hours": 48.0}`): Matches `pending_actual` forecasts causally (`effective_at_dt >= forecasted_at_utc`) against official prices, logs a `forecast_reconciliation_run` record, and returns `reconciliation_id`, `newly_matched_count`, `rejected_non_causal_count`, `skipped_no_match_count`, and updated `metrics`.

---

## 6. HTTP Status Codes

| Code | Meaning |
|---|---|
| `200 OK` | Request succeeded |
| `400 Bad Request` | Invalid business parameter (e.g., unknown `product_id`, invalid `model_role`, or missing market observation dates) |
| `422 Unprocessable Entity` | Schema validation failed (e.g., negative Brent/FX, duplicate `product_ids`, or extra forbidden field) |
| `503 Service Unavailable` | Model package not loaded or failed integrity verification (`/ready` or `/api/v1/forecast`) |
