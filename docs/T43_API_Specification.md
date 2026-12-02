# T43 — API Specification & Data Contract

## 1. Task Information

| Field | Value |
|---|---|
| Task | T43 (Phase 5 · API Specification) |
| Owner | M5 — Nguyễn Văn Sơn |
| Collaborator | M4 |
| Dependencies | T35 (`petrotwin-m4-v1`), T40 (`configs/mlops.yaml`) |
| Implementation | `backend/app/schemas.py`, `backend/app/service.py`, `backend/app/main.py` |

---

## 2. General Conventions

- **Base URL (local):** `http://127.0.0.1:8000`
- **Content-Type:** `application/json; charset=utf-8`
- **Timezone:** All local adjustment timestamps use ISO-8601 with `+07:00` (`Asia/Ho_Chi_Minh`); system audit timestamps use UTC (`Z` / `+00:00`).
- **Units:**
  - Domestic fuel price: `VND/liter` (except `fuel_oil_35s` in `VND/kg`)
  - Brent crude oil: `USD/barrel`
  - Exchange rate: `VND/USD`
- **Error Envelope:**
  ```json
  {
    "error": {
      "code": "VALIDATION_ERROR",
      "message": "brent_usd_per_barrel must be > 0",
      "details": {}
    }
  }
  ```

---

## 3. Endpoints Summary

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/health` | Liveness/readiness check, loaded model package status, basic freshness |
| `GET` | `/status` | Detailed MLOps registry status, active/previous versions, data freshness, retrain policy |
| `GET` | `/api/v1/products` | Supported fuel products, latest official prices, latest Brent & USD/VND snapshot |
| `POST` | `/api/v1/forecast` | Unified inference: `scenario_no_bog`, `scenario_with_bog`, `bog_probability`, and 6-factor `explanation` (XAI), persisted to `forecast_log` |
| `GET` | `/api/v1/forecasts/history` | Continuous intra-period forecast history + market input series + official actual prices for Dashboard charts |
| `GET` | `/api/v1/monitoring/metrics` | Live reconciled actual-vs-forecast MAE/RMSE/MAPE + T42 independent benchmark audit + drift/freshness alerts |
| `POST` | `/api/v1/monitoring/reconcile` | Trigger actual-vs-forecast reconciliation against newly published official prices |

---

## 4. Core Endpoint Contract: `POST /api/v1/forecast`

### 4.1 Request Payload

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

- `product_ids`: optional list (defaults to the 4 primary retail products if omitted).
- `target_effective_at_local`: optional ISO-8601 timestamp in `+07:00` (defaults to next Thursday 15:00 `+07:00`).
- `brent_usd_per_barrel`, `usd_vnd_rate`: optional positive floats (defaults to latest observed values from `data/raw/`).
- `model_role`: `"primary"` (`sarimax_tuned`) or `"backup"` (`xgboost_tuned`).

### 4.2 Response Payload (4 Required Fields per Product)

```json
{
  "batch_id": "batch-8a1f2c3d4e5f",
  "forecasted_at_utc": "2026-12-02T10:45:00+00:00",
  "package_id": "petrotwin-m4-v1",
  "package_version": "1.0.0",
  "model_role": "primary",
  "model_version": "sarimax-t31-tuned-v1",
  "dataset_run_id": "28b22922e761cb08a8d8",
  "disclaimer": "Educational/research forecast. Not an official MOIT price; SHAP explains model association, not causality.",
  "inputs_used": {
    "target_effective_at_local": "2026-01-08T15:00:00+07:00",
    "brent_usd_per_barrel": 76.45,
    "brent_observation_date": "2026-01-06",
    "usd_vnd_rate": 25420.0,
    "fx_observation_date": "2026-01-06"
  },
  "forecasts": [
    {
      "forecast_id": "fc-1234abcd5678",
      "product_id": "gasoline_ron95_iii",
      "unit_code": "VND/liter",
      "target_effective_at_local": "2026-01-08T15:00:00+07:00",
      "latest_domestic_price": 20540.0,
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
        "assumption_note": "Illustrative conditional scenario using historical positive median BOG subsidy; pre-BOG formula is unverified."
      },
      "bog_probability": {
        "p_spend": 0.142,
        "p_no_spend": 0.858,
        "threshold": 0.5,
        "predicted_label": "NO_SPEND",
        "confidence_band": "low",
        "calibration_verified": false,
        "provisional_note": "Provisional binary P(SPEND) model; 2024-2025 validation contained 0 SPEND labels."
      },
      "explanation": {
        "causal_interpretation": false,
        "explainer_model": "xgboost-t31-tuned-v1",
        "base_value": 20490.2,
        "y_pred_explained": 20688.5,
        "top_driver": {
          "group": "brent",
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
        "answers": {
          "q1_brent_impact": "...",
          "q2_usd_vnd_impact": "...",
          "q3_historical_price_impact": "...",
          "q4_bog_usage_reason": "...",
          "q5_scenario_difference": "...",
          "q6_stability_and_scope_note": "..."
        }
      }
    }
  ]
}
```

---

## 5. HTTP Status Codes

| Code | Meaning |
|---|---|
| `200 OK` | Request succeeded |
| `400 Bad Request` | Invalid business parameter (e.g., unknown `product_id` or `model_role`) |
| `422 Unprocessable Entity` | Schema validation failed (e.g., negative Brent/FX or forbidden target field) |
| `503 Service Unavailable` | Model package not loaded or failed integrity verification |
