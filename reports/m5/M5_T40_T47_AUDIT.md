# PetroTwin — Phase 5 (T40–T47) Technical Implementation Audit

**Audit Date:** 2026-12-02  
**Audited Branch:** `son-branch` (`HEAD = 8dde088`)  
**Working Tree Status (pre-report):** Clean (0 modified files, 0 untracked files)  
**Model Package Audited:** `artifacts/models/petrotwin-m4-v1` (`v1.0.0`, `roundtrip_verified = True`, `final_test_locked = True`, `production_ready = False`)  
**Dataset Scope Audited:** Development run `28b22922e761cb08a8d8` (`1,148` rows, `2018-08-22` to `2025-12-31 15:00:00+07:00`; `final_test` 2026 strictly locked & untouched)

---

## A. Executive Summary

Phase 5 (T40–T47) on `son-branch` has a **substantial working vertical slice** already implemented across MLOps (`src/petrotwin/monitoring/`), independent metric reconciliation (`src/petrotwin/evaluation/independent_reconciliation.py`), FastAPI (`backend/app/`), Streamlit (`dashboard/`), MySQL DDL (`database/mysql/004_forecast_monitoring.sql`), and 9 passing Phase 5 unit/integration tests (`tests/unit/test_phase5_mlops_monitoring.py`, `tests/integration/test_phase5_e2e.py`). Real end-to-end execution against the verified T35 package (`petrotwin-m4-v1`) succeeds on Linux CPU (`337.1 ms` package load, `3,316.7 ms` for 4 products unified Price + BOG + TreeSHAP + SQLite logging).

However, **none of T40–T47 is fully production-hardened yet** — every task except T42 (which is `PARTIAL` due to pooled-only automation) has concrete **correctness, governance, integration, or operational gaps** that must be remediated before Phase 5 sign-off:

1. **T14 → T40 Scheduled Workflow Disconnected & Non-Idempotent Under Explicit Dispatch**: `.github/workflows/petrotwin-update.yml` runs `petrotwin.collectors.runner` and commits raw CSVs, but **never invokes `petrotwin.monitoring.trigger_cli`**. Furthermore, `MarketChangeTrigger.evaluate(explicit_changed_sources=...)` bypasses `trigger_state.json` fingerprint deduplication, and `trigger_cli.py` acquires **no file/process lock**, allowing duplicate or concurrent forecast runs.
2. **Silent Proxy Timestamp Rewrite in SHAP Inference (`backend/app/service.py:L352-362`)**: For any 2026 target timestamp, `service.py` catches `"Final test is locked"` from `XGBoostSHAPExplainer` and silently rewrites `effective_at_local` to `2025-12-31 18:00:00+07:00` and market dates to `2025-12-30` **without disclosing the proxy override** in the API response.
3. **T33 vs. T43/T45 Specification Mismatch on 6th XAI Question**: `src/petrotwin/models/explainability/explanation_layer.py` (T33) truthfully marks Q6 as `NOT VERIFIED` (`t33_completion_status = "PARTIALLY_COMPLETE_BLOCKED"`), whereas `backend/app/service.py:L461-479` silently remaps the 5 answers into 6 keys (`q1_top_driver` + `q2..q6`) and drops `specification_status`.
4. **Missing Operational Endpoints, Schema Columns & Monitoring Breakdowns (T41/T44)**: Missing `/ready` (HTTP 503 readiness probe), missing `GET /api/v1/monitoring/reconciliation/history`, missing `execution_duration_ms` / `domestic_price_effective_at_local` / `input_snapshot_json` in `forecast_log`, missing `by_horizon` and `by_model_version` MAE/RMSE breakdowns in `reconciler.py`, and missing MySQL runtime adapter (only SQLite is wired in runtime).
5. **Incomplete E2E Test Coverage (T47)**: `tests/integration/test_phase5_e2e.py` has only 3 tests (happy path + 2 validation checks) and does **not** test: concurrent/duplicate trigger prevention, Brent-only / FX-only / both-in-one-cycle trigger matrix, package-unavailable HTTP 503 readiness, rollback recovery, failure retry/logging, or dashboard graceful degradation.

**Overall Phase 5 Readiness:** **PARTIAL (Core vertical slice operational; P0/P1 remediation required before production handover).**

---

## B. Task Status Matrix (T40–T47)

| Task | Status | Summary Verdict |
|---|---|---|
| **T40** | **PARTIAL** | Core registry, fingerprint trigger, CLI hook, and non-auto-retrain policy exist, but CI workflow wiring, concurrency lock, explicit-source dedup, and retry/error logging are missing. |
| **T41** | **PARTIAL** | SQLite store, MySQL DDL (`004_forecast_monitoring.sql`), reconciliation, and freshness check exist, but execution duration, `by_horizon`/`by_model_version` metrics, immutability guard, and MySQL runtime adapter are missing. |
| **T42** | **PARTIAL** | Independent NumPy audit passes 24/24 pooled price & 6/6 pooled BOG rows (`0.0` diff), but `independent_reconciliation.py` omits per-fold (96), per-product (156), duplicate-key, and M3 T25 checks. |
| **T43** | **PARTIAL** | Pydantic v2 contract in `backend/app/schemas.py` covers 4 core blocks, but omits `horizon`, explicit `timezone`/`currency`, SHAP proxy disclosure, `specification_status`, and `/ready` + reconciliation history contracts. |
| **T44** | **PARTIAL** | 7 FastAPI endpoints run against real T35 package (337 ms load, 3.3s 4-product inference), but lacks `/ready`, reconciliation history endpoint, failure isolation, and silently rewrites 2026 timestamps for SHAP. |
| **T45** | **PARTIAL** | 4-area Streamlit UI (`dashboard/app.py`) renders timeline, 2 BOG scenarios, XAI, and T42 table, but invents/remaps Q6 (`q1_top_driver`) without surfacing T33's unresolved Q6 status and lacks historical forecast selector. |
| **T46** | **PARTIAL** | Dashboard consumes 6 backend endpoints via `PetroTwinAPIClient` (not a mockup), but lacks empty-state/API-failure isolation per panel, historical forecast picker, reconciliation history table, and automated UI/client tests. |
| **T47** | **PARTIAL** | 9 Phase 5 tests pass, and `docs/T47_E2E_Verification_and_Runbook.md` exists, but 8 of 12 required E2E operational scenarios (dedup, concurrency, retry, rollback, 503 readiness, UI failure) are untested. |

### Detailed Per-Task Evidence

#### T40 — MLOps Architecture & Forecast Triggering (`PARTIAL`)
- **Evidence**:
  - `configs/mlops.yaml` (`petrotwin-mlops-v1`)
  - `src/petrotwin/monitoring/mlops.py`: `ModelPackageRegistry` (promote/rollback, atomic JSON write), `MarketChangeTrigger` (Brent/FX CSV SHA-256 fingerprints), `RetrainPolicyEvaluator` (`auto_retrain_on_new_data: false` enforced by `ValueError`)
  - `src/petrotwin/monitoring/trigger_cli.py`: CLI hook with `--changed-sources`, `--force`, `--dry-run`, `--reconcile`
  - `.github/workflows/petrotwin-detect.yml` (30-min cron) & `.github/workflows/petrotwin-update.yml` (T14 runner)
  - `tests/unit/test_phase5_mlops_monitoring.py`: 3 unit tests PASS
- **Verified**: Version registry + rollback; skip when unchanged (snapshot mode); controlled retrain policy never auto-retrains on market data.
- **Missing**:
  1. `.github/workflows/petrotwin-update.yml` does **not** call `petrotwin.monitoring.trigger_cli`.
  2. `MarketChangeTrigger.evaluate(explicit_changed_sources=...)` (`mlops.py:L299-313`) skips fingerprint check against `last_state` → duplicate T14 dispatch causes duplicate forecasts.
  3. No concurrency lock (existing `src/petrotwin/collectors/locks.py` is not used by `trigger_cli.py`).
  4. No structured JSON logging handler configured, no retry/backoff or failed-job persistence.
  5. `ModelPackageRegistry.compute_manifest_sha256` (`mlops.py:L76-78`) hashes raw bytes instead of CRLF-normalized text.
- **Risk**: Duplicate or overlapping forecast batches in scheduled execution; silent drift between T14 ingestion and M5 inference.
- **Next Action**: Wire `trigger_cli` into `petrotwin-update.yml`, enforce fingerprint dedup even with `--changed-sources`, acquire file lock via `collectors/locks.py`, and add retry + structured error logging.

#### T41 — Forecast Logging & Monitoring (`PARTIAL`)
- **Evidence**:
  - `src/petrotwin/monitoring/forecast_log.py`: `ForecastLogRecord`, `ForecastLogStore` (SQLite tables `forecast_log`, `forecast_reconciliation_run`)
  - `database/mysql/004_forecast_monitoring.sql`: MySQL InnoDB mirror DDL
  - `src/petrotwin/monitoring/reconciler.py`: `reconcile_forecasts_with_actuals`, `compute_live_monitoring_metrics`, `compute_data_freshness`
  - `tests/unit/test_phase5_mlops_monitoring.py`: 2 unit tests PASS
- **Verified**: Immutable preservation of `scenario_no_bog`/`scenario_with_bog` during reconciliation; continuous intra-period forecasts stored with `batch_id`, `forecast_id`, `model_version`, `package_version`, Brent/FX values & dates; pending forecasts excluded from live MAE/RMSE.
- **Missing**:
  1. Missing `execution_duration_ms`, `latest_domestic_effective_at_local`, `input_snapshot_json`, and `error_message` columns in `forecast_log` (both SQLite & MySQL).
  2. `compute_live_monitoring_metrics()` computes only `overall` and `by_product` — missing `by_horizon` and `by_model_version` breakdowns.
  3. `update_reconciliation()` uses `WHERE forecast_id = ?` without `AND status = 'pending_actual'` (could overwrite an already-reconciled row).
  4. `reconcile_forecasts_with_actuals()` (`reconciler.py:L97`) uses `abs(effective_at_dt - target_dt) <= tolerance_hours` without verifying `effective_at_dt >= forecasted_at_utc` (risk of matching a prior official price).
  5. No `list_reconciliation_runs()` reader in `ForecastLogStore` and no MySQL runtime implementation (only SQLite in `ForecastLogStore`).
- **Next Action**: Add additive migration `005_forecast_monitoring_hardening.sql` + SQLite schema update, add `AND status = 'pending_actual'` + causality check in reconciliation, and add `by_horizon`/`by_model_version` metrics.

#### T42 — Independent Metric Reconciliation (`PARTIAL`)
- **Evidence**:
  - `src/petrotwin/evaluation/independent_reconciliation.py`
  - `reports/t42/{price_metrics_reconciliation.csv, bog_metrics_reconciliation.csv, reconciliation_summary.json}`
  - Independent audit executed during this review (see Section G).
- **Verified**: Pure NumPy recalculation matches 24/24 pooled T32 price rows (`max_mae_diff = 0.0`, `max_rmse_diff = 0.0`) and 6/6 pooled T32b BOG rows (`max_brier_diff = 0.0`, `max_log_loss_diff = 0.0`), plus `cutoff_ok = True` (0 rows in 2026) and `origin_causality_ok = True`.
- **Missing**:
  1. `independent_reconciliation.py` does not verify `reports/t32/metrics_per_fold.csv` (96 rows) or `metrics_per_product.csv` (156 rows).
  2. Does not explicitly assert zero duplicate prediction keys in OOF CSVs or non-overlapping fold boundaries.
  3. Does not reconcile M3 T25 baseline reports (`reports/t25/` does not exist on this branch; T25 baselines are embedded in `reports/t30/comparison_pooled.csv` and `reports/t32/metrics_pooled.csv`).
- **Next Action**: Extend `independent_reconciliation.py` to also reconcile `metrics_per_fold.csv`, `metrics_per_product.csv`, duplicate keys, and fold boundaries.

#### T43 — Forecast API Contract (`PARTIAL`)
- **Evidence**: `backend/app/schemas.py`, `docs/T43_API_Specification.md`, `backend/app/main.py`
- **Verified**: Pydantic v2 strict `extra="forbid"` request validation (`gt=0` on Brent/FX, non-empty unique `product_ids`), structured `scenario_no_bog`, `scenario_with_bog`, `bog_probability` (explicit `calibration_verified: false` & `provisional_note`), `explanation` (`causal_interpretation: false`), `disclaimer`, and structured `400`/`503` error envelopes.
- **Missing**:
  1. `horizon` omitted from `ProductForecastItem` / `ForecastResponse`.
  2. Explicit `timezone` (`Asia/Ho_Chi_Minh`) and `currency` (`VND`) fields omitted.
  3. `explanation` omits `specification_status` (hides T33 Q6 unresolved status) and omits `used_proxy_timestamp: bool` (hides the 2026 SHAP timestamp override).
  4. Missing `/ready` response schema and `GET /api/v1/monitoring/reconciliation/history` contract.
- **Next Action**: Add `horizon`, `timezone`, `currency`, `specification_status`, `used_proxy_timestamp`, `/ready`, and reconciliation history schemas to `backend/app/schemas.py` and `docs/T43_API_Specification.md`.

#### T44 — Inference API Implementation Readiness (`PARTIAL`)
- **Evidence**: `backend/app/main.py`, `backend/app/service.py`, `tests/integration/test_phase5_e2e.py` (3/3 PASS)
- **Verified**: Live execution of all 3 components together (`sarimax_tuned` / `xgboost_tuned` price + `bog_probability` + `bog_scenario` + TreeSHAP) against real `artifacts/models/petrotwin-m4-v1`: load `337.1 ms`, 4-product unified inference `3,316.7 ms`.
- **Missing**:
  1. No `GET /ready` endpoint returning HTTP `503` when model package is missing/corrupt (`/health` returns HTTP `200` even when `package_loaded: false`).
  2. No `GET /api/v1/monitoring/reconciliation/history` endpoint.
  3. **Silent 2026 SHAP proxy override** (`service.py:L352-362`) rewrites `effective_at_local` to `2025-12-31 18:00:00+07:00` and market dates to `2025-12-30` without flagging it in response.
  4. **Hardcoded `"2025-12-30"` fallback** (`service.py:L293,L295`) if market observation dates are `None`.
  5. `_load_dev_history()` (`service.py:L113`) filters official history to `year < 2026`, so live 2026 BOG lag features cannot incorporate 2026 official adjustments once published.
  6. No component-level failure isolation (if SHAP or BOG fails, the entire `/api/v1/forecast` fails).
- **Next Action**: Add `/ready` (503 on unload) and `/api/v1/monitoring/reconciliation/history`, fix `XGBoostSHAPExplainer` live-inference mode cleanly (or explicitly disclose proxy), remove `"2025-12-30"` hardcode, and add failure isolation + duration timing.

#### T45 — Dashboard Wireframe & Data Mapping (`PARTIAL`)
- **Evidence**: `docs/T45_Dashboard_Design.md`, `dashboard/app.py` (Streamlit + Altair)
- **Verified**: All 3 required areas + Area 4 (Monitoring & T42 Audit) are implemented with real Altair charts, scenario cards, non-causal disclaimers, and conditional BOG warnings.
- **Missing / Discrepancy**:
  1. **Unresolved Q6 masked**: `dashboard/app.py:L471-478` displays 6 hardcoded question expanders (`q1_top_driver` .. `q6_scenario_difference`) produced by `service.py`'s remapping, hiding that T33's formal specification only verified 5 questions and marked Q6 `NOT VERIFIED`.
  2. **No historical forecast selector**: Area 2 & Area 3 always display either `st.session_state["latest_forecast"]` or `continuous_list[0]` — user cannot select an earlier logged forecast to inspect its historical scenarios/SHAP.
  3. **Unit formatting**: `dashboard/app.py:L334` hardcodes `VND/lít` on the chart Y-axis even if `fuel_oil_35s` (`VND/kg`) is selected.
- **Next Action**: Surface `specification_status` transparently in Area 3 (marking Q6 unresolved until product spec confirms it), add a historical forecast selector in Area 2/3, and dynamically bind Y-axis unit to `unit_code`.

#### T46 — Dashboard/API Integration Readiness (`PARTIAL`)
- **Evidence**: `dashboard/api_client.py` (`PetroTwinAPIClient` via `httpx`), `dashboard/app.py`
- **Verified**: Real HTTP integration (not a UI mockup) consuming `/status`, `/api/v1/products`, `POST /api/v1/forecast`, `/api/v1/forecasts/history`, `/api/v1/monitoring/metrics`, `POST /api/v1/monitoring/reconcile`; handles initial backend connection error gracefully (`st.error` + return); converts timestamps to `Asia/Ho_Chi_Minh`; surfaces stale-data warning.
- **Missing**:
  1. `client.get_forecast_history()` and `client.get_monitoring_metrics()` (`dashboard/app.py:L177-178`) are **not wrapped in `try/except`** — a transient API error crashes the whole Streamlit page instead of showing a graceful panel error state.
  2. No `PetroTwinAPIClient` unit tests or mocked failure-state tests.
  3. Does not display `by_horizon` / `by_model_version` metrics or reconciliation run history (pending T41/T44).
- **Next Action**: Wrap secondary API calls in per-panel error handling, add `tests/unit/test_dashboard_client.py`, and render reconciliation history + model-version metric filters.

#### T47 — End-to-End Testing & Operational Handover (`PARTIAL`)
- **Evidence**: `tests/integration/test_phase5_e2e.py` (3 tests PASS), `tests/unit/test_phase5_mlops_monitoring.py` (6 tests PASS), `docs/T47_E2E_Verification_and_Runbook.md`
- **Verified**: 9/9 Phase 5 tests pass cleanly in `21.24s` against the real T35 package.
- **Missing**: 8 of 12 mandatory operational E2E test scenarios are not yet implemented (see Section H).

---

## C. Architecture Diagram (Current vs. Required Hardening)

```mermaid
flowchart TD
    subgraph T14["T14 Scheduled Data Collection (GitHub Actions)"]
        CRON["petrotwin-detect.yml<br/>(Cron every 30 min)"] --> DET["change_detector.py<br/>(Brent / FX / Domestic)"]
        DET -- "repository_dispatch" --> UPD["petrotwin-update.yml<br/>collectors.runner -> data/raw/*.csv"]
    end

    subgraph T40["T40 MLOps Trigger & Concurrency Control"]
        UPD -. "MISSING WIRING (P0)" .-> LOCK["File/Process Lock<br/>(collectors/locks.py — MISSING)"]
        LOCK --> TRIG["trigger_cli.py -> MarketChangeTrigger<br/>(Snapshot Fingerprint Dedup)"]
        TRIG -- "Neither Brent nor FX changed" --> SKIP["Skip Forecast Run (Idempotent)"]
        TRIG -- "Brent OR FX OR Both changed (1 run)" --> SVC["PetroTwinForecastService<br/>(backend/app/service.py)"]
    end

    subgraph T35_T44["T35 Package & T44 Unified Inference"]
        REG["ModelPackageRegistry<br/>(artifacts/models/registry.json)<br/>Promote / Rollback"] --> LOAD["load_model_package(trusted=True)<br/>artifacts/models/petrotwin-m4-v1"]
        LOAD --> SVC
        SVC --> P1["Price Model<br/>primary: sarimax_tuned<br/>backup: xgboost_tuned"]
        SVC --> P2["BOG Probability<br/>bog_logistic_regression"]
        P1 & P2 --> P3["BOG Scenarios<br/>No-BOG vs With-BOG"]
        P1 --> P4["TreeSHAP + Explanation Layer<br/>(Non-causal, Q1-Q5 Verified / Q6 Blocked)"]
    end

    subgraph T41_T42["T41 Logging, Reconciliation & T42 Monitoring"]
        P1 & P2 & P3 & P4 --> LOG["ForecastLogStore<br/>SQLite / MySQL forecast_log<br/>(Append-only predictions)"]
        OFFICIAL["Official MOIT Price<br/>Publication"] --> REC["reconciler.py<br/>Match pending_actual -> Update error<br/>(Preserve original prediction)"]
        LOG --> REC
        REC --> MON["Live MAE / RMSE Monitoring<br/>(Overall, Product, Horizon, Model Version)"]
        MON --> GATE["RetrainPolicyEvaluator<br/>auto_retrain=False<br/>Cadence >= 4 periods OR MAE/RMSE breach"]
        GATE -- "Human Approval Required" --> RETRAIN["Controlled Offline Retrain<br/>Walk-forward Validation -> T35 Build -> Promote"]
        RETRAIN --> REG
    end

    subgraph T43_T46["T43/T44 FastAPI & T45/T46 Streamlit"]
        SVC --> API["FastAPI (backend/app/main.py)<br/>/health, /ready (MISSING), /status,<br/>/api/v1/forecast, /forecasts/history,<br/>/monitoring/metrics, /monitoring/reconcile"]
        LOG --> API
        API --> UI["Streamlit Dashboard (dashboard/app.py)<br/>Area 1 Timeline | Area 2 BOG Scenarios<br/>Area 3 XAI | Area 4 Monitoring & T42"]
    end
```

---

## D. Database Design (Current vs. Proposed Hardening)

### Current Schema (`database/mysql/004_forecast_monitoring.sql` & `src/petrotwin/monitoring/forecast_log.py`)
- **`forecast_log`** (32 columns): `forecast_id` (PK), `batch_id`, `forecasted_at_utc`, `target_effective_at_local`, `product_id`, `unit_code`, `horizon`, `package_id`, `package_version`, `model_version`, `model_role`, `dataset_run_id`, `trigger_source`, `brent_usd_per_barrel`, `brent_observation_date`, `usd_vnd_rate`, `fx_observation_date`, `latest_domestic_price`, `scenario_no_bog`, `scenario_with_bog`, `assumed_bog_amount`, `scenario_delta`, `bog_probability`, `bog_predicted_label`, `explanation_json`, `actual_price`, `actual_effective_at_local`, `abs_error`, `squared_error`, `pct_error`, `reconciled_at_utc`, `status`.
- **`forecast_reconciliation_run`** (10 columns): `reconciliation_id` (PK), `reconciled_at_utc`, `matched_count`, `total_reconciled_count`, `mae`, `rmse`, `mape`, `directional_accuracy`, `retrain_recommended`, `notes`.

### Identified Schema & Operational Gaps
1. Missing `execution_duration_ms` (T41 monitoring requires forecast execution duration).
2. Missing `latest_domestic_effective_at_local` (stores domestic price scalar but not its publication timestamp).
3. Missing `input_snapshot_json` (for full reproducibility/audit of raw inputs & staleness flags).
4. Missing `trigger_fingerprint` (to enforce DB-level idempotency/deduplication alongside `trigger_state.json`).
5. Missing `pipeline_run_log` table to persist failed forecast/reconciliation jobs and retry attempts.
6. `update_reconciliation()` lacks `AND status = 'pending_actual'` immutability guard.

### Proposed Additive Migration (`database/mysql/005_forecast_monitoring_hardening.sql`)
```sql
ALTER TABLE forecast_log
    ADD COLUMN latest_domestic_effective_at_local VARCHAR(32) NULL AFTER latest_domestic_price,
    ADD COLUMN input_snapshot_json JSON NULL AFTER fx_observation_date,
    ADD COLUMN execution_duration_ms INT NULL AFTER trigger_source,
    ADD COLUMN trigger_fingerprint VARCHAR(64) NULL AFTER trigger_source,
    ADD KEY idx_forecast_log_horizon_model (horizon, model_version),
    ADD KEY idx_forecast_log_trigger_fp (trigger_fingerprint, product_id);

CREATE TABLE IF NOT EXISTS pipeline_execution_log (
    run_id            VARCHAR(64) NOT NULL PRIMARY KEY,
    job_type          VARCHAR(32) NOT NULL, -- 'forecast_trigger' | 'reconciliation'
    started_at_utc    DATETIME(6) NOT NULL,
    finished_at_utc   DATETIME(6) NULL,
    duration_ms       INT NULL,
    status            VARCHAR(32) NOT NULL, -- 'success' | 'skipped' | 'failed'
    trigger_reason    VARCHAR(128) NULL,
    error_message     TEXT NULL,
    retry_count       INT NOT NULL DEFAULT 0
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
```

---

## E. API Contract (Existing vs. Proposed Extensions)

### Endpoint Inventory
| Method & Path | Status | Notes |
|---|---|---|
| `GET /health` | Implemented | Always returns HTTP 200 (even when `status="degraded"`). |
| `GET /ready` | **MISSING** | Required: return HTTP `200` if `package_loaded` else HTTP `503`. |
| `GET /status` | Implemented | Returns health, registry, freshness, log counts, retrain policy, alerts. |
| `GET /api/v1/products` | Implemented | Returns product list, default products, latest Brent/FX. |
| `POST /api/v1/forecast` | Implemented | Unified Price + BOG Prob + 2 Scenarios + TreeSHAP. Missing `horizon`, `timezone`, `currency`, `used_proxy_timestamp`, `specification_status`. |
| `GET /api/v1/forecasts/history` | Implemented | Returns `continuous_forecasts` + `official_actuals`. |
| `GET /api/v1/monitoring/metrics` | Implemented | Returns live metrics (`overall`, `by_product`), freshness, T42 audit. Missing `by_horizon`, `by_model_version`. |
| `POST /api/v1/monitoring/reconcile` | Implemented | Triggers reconciliation against official prices. |
| `GET /api/v1/monitoring/reconciliation/history` | **MISSING** | Required to expose `forecast_reconciliation_run` history. |

### Example Request (`POST /api/v1/forecast`)
```json
{
  "product_ids": ["gasoline_ron95_iii"],
  "target_effective_at_local": "2026-01-08T15:00:00+07:00",
  "brent_usd_per_barrel": 76.5,
  "brent_observation_date": "2026-01-06",
  "usd_vnd_rate": 25420.0,
  "fx_observation_date": "2026-01-06",
  "model_role": "primary",
  "persist_to_log": true,
  "trigger_source": "t14_event"
}
```

### Example Successful Response (Existing + `[PROPOSED]` additions marked)
```json
{
  "batch_id": "batch-a1b2c3d4e5f6",
  "forecasted_at_utc": "2026-12-02T16:26:00+00:00",
  "timezone": "Asia/Ho_Chi_Minh",
  "currency": "VND",
  "package_id": "petrotwin-m4-v1",
  "package_version": "1.0.0",
  "model_role": "primary",
  "model_version": "sarimax-t31-tuned-v1",
  "dataset_run_id": "28b22922e761cb08a8d8",
  "execution_duration_ms": 842,
  "disclaimer": "PetroTwin is an educational and research project...",
  "forecasts": [
    {
      "forecast_id": "fc-1234567890ab",
      "product_id": "gasoline_ron95_iii",
      "horizon": 1,
      "unit_code": "VND/liter",
      "target_effective_at_local": "2026-01-08 15:00:00+07:00",
      "scenario_no_bog": {
        "predicted_price": 20850.5,
        "unit_code": "VND/liter",
        "model_version": "sarimax-t31-tuned-v1",
        "model_role": "primary"
      },
      "scenario_with_bog": {
        "available": true,
        "predicted_price": 20550.5,
        "assumed_bog_amount": 300.0,
        "scenario_delta": -300.0,
        "unit_code": "VND/liter",
        "assumption_note": "Illustrative conditional scenario..."
      },
      "bog_probability": {
        "p_spend": 0.0412,
        "p_no_spend": 0.9588,
        "threshold": 0.5,
        "predicted_label": "NO_SPEND",
        "confidence_band": "low",
        "calibration_verified": false,
        "provisional_note": "Provisional binary P(SPEND) model..."
      },
      "explanation": {
        "causal_interpretation": false,
        "explainer_model": "xgboost-t31-tuned-v1",
        "used_proxy_timestamp": true,
        "specification_status": {
          "verified_count": 5,
          "unresolved_count": 1,
          "t33_completion_status": "PARTIALLY_COMPLETE_BLOCKED"
        },
        "contributions_vnd": {
          "brent_and_combined": 120.4,
          "exchange_rate": -15.2,
          "domestic_price_history": 410.0
        }
      }
    }
  ]
}
```
*(Fields `timezone`, `currency`, `execution_duration_ms`, `horizon`, `used_proxy_timestamp`, and `specification_status` are `[PROPOSED]` additions not yet in `backend/app/schemas.py`.)*

### Error Response Examples
- **Validation Error (`422` FastAPI / `400` ValueError)**: `{"error": {"code": "BAD_REQUEST", "message": "Unknown or unsupported product_ids: ['unknown_fuel_xyz']", "details": {}}}`
- **Model Unavailable (`503` RuntimeError / `/ready`)**: `{"error": {"code": "SERVICE_UNAVAILABLE", "message": "Model package not found at artifacts/models/petrotwin-m4-v1...", "details": {}}}`

---

## F. Dashboard Design & Field Mapping (`dashboard/app.py`)

```text
+-----------------------------------------------------------------------------------+
| [Sidebar] API URL | Product Filter | Model Role (Primary/Backup) | Manual Trigger |
|           Reconcile Button | [MISSING: Historical Forecast Selector]              |
+-----------------------------------------------------------------------------------+
| HEADER BAR: API/Model Status | Primary/Backup Versions | Brent/FX Freshness | Log |
| ALERTS: RETRAIN_RECOMMENDED / AWAITING_ACTUALS | Non-causal Research Disclaimer   |
+-----------------------------------------------------------------------------------+
| AREA 2: 2 BOG SCENARIOS & PROBABILITY                                             |
| [Scenario 1: No BOG]      | [Scenario 2: With BOG (delta)]  | [P(SPEND) Progress] |
+-----------------------------------------------------------------------------------+
| AREA 1: CONTINUOUS FORECAST TIMELINE                                              |
| [Altair Line Chart: Official Actuals + Continuous S1 + Continuous S2 (+07:00)]    |
| [Brent Input History + Intra-period Snapshots] | [USD/VND History + Snapshots]    |
+-----------------------------------------------------------------------------------+
| AREA 3: XAI EXPLANATION (TreeSHAP — Non-Causal)                                   |
| [Group Bar Chart + Top-6 Features Table] | [Expanders: Q1-Q5 Verified + Q6 Note]  |
+-----------------------------------------------------------------------------------+
| AREA 4: MONITORING & T42 AUDIT                                                    |
| [Live MAE] [Live RMSE] [Live MAPE] [Retrain Policy Gate]                          |
| Tabs: [forecast_log Table] | [T42 Independent Audit Table] | [MISSING: Rec Runs]  |
+-----------------------------------------------------------------------------------+
```

### API-to-Dashboard Mapping & Discrepancies
- **Area 1**: `GET /api/v1/forecasts/history` → `official_actuals[].{effective_at_local, price_value, brent_usd_per_barrel, usd_vnd_rate}` & `continuous_forecasts[].{forecasted_at_utc, scenario_no_bog, scenario_with_bog, brent_usd_per_barrel, usd_vnd_rate}`. *Bug*: Y-axis hardcodes `VND/lít` instead of `unit_code` (`VND/kg` for `fuel_oil_35s`).
- **Area 2**: `POST /api/v1/forecast` or `continuous_forecasts[0]` → `scenario_no_bog`, `scenario_with_bog`, `bog_probability`.
- **Area 3**: `explanation.{contributions_vnd, top_features, answers}`. *Discrepancy*: Currently displays 6 answers via `service.py`'s remapping (`q1_top_driver` .. `q6_scenario_difference`), masking T33's `PARTIALLY_COMPLETE_BLOCKED` status for Q6.
- **Area 4**: `GET /api/v1/monitoring/metrics` → `live_monitoring.{overall, retrain_policy}` & `independent_audit_t42.{summary, price_metrics}`. *Missing*: `by_horizon`/`by_model_version` filters and reconciliation run history.

---

## G. Independent Metric Verification (T42)

Executed directly via pure-NumPy read-only audit against `reports/t32/comparison_oof_predictions.csv` (`6,192` rows) and `reports/t32b/oof_predictions.csv` (`2,824` rows):

| Audit Check | Scope | Records Checked | Mismatches | Max Abs Diff | Status |
|---|---|---:|---:|---:|---|
| T32 Pooled Price Metrics (MAE, RMSE, MAPE, DirAcc) | `excluding_fuel_oil` & `t25_compatible` × 2 modes × 6 models | 24 | 0 | `0.0000` | **PASS** |
| T32 Per-Fold Price Metrics | 4 folds × 2 modes × 6 models × 2 scopes | 96 | 0 | `0.0000` | **PASS** |
| T32 Per-Product Price Metrics | All products × 2 modes × 6 models | 156 | 0 | `0.0000` | **PASS** |
| T32b Pooled BOG Metrics (Acc, Brier, LogLoss) | Official + Supplementary | 6 | 0 | `0.0000` | **PASS** |
| Duplicate Key Check (T32 & T32b OOF) | `(mode, fold_id, model_name, product_id, effective_at_local)` | 9,016 | 0 | — | **PASS** |
| 2026 `final_test` Cutoff Lock | `effective_at_local < 2026-01-01` | 6,192 | 0 | Max `2025-12-31 15:00+07` | **PASS** |
| Forecast Origin Causality | `forecast_origin_local < effective_at_local` | 6,192 | 0 | — | **PASS** |
| Fold Boundaries (4 Expanding & 4 Rolling Folds) | Contiguous half-year eval windows (`105, 118, 130, 163`) | 8 folds | 0 overlaps | — | **PASS** |
| Null BOG Labels Excluded from Denominator | `y_true` NaN count in T32b OOF | 1,442 NaNs | 0 | — | **PASS** |

- **Discrepancies Found**: **0 numeric discrepancies** between M4 reported tables and independent recalculation.
- **Verification Limitation**: Standalone `reports/t25/` folder does not exist on `son-branch`, so M3 T25 baseline numbers are verified via `naive_persistence` and `seasonal_naive` rows inside `reports/t30/comparison_pooled.csv` and `reports/t32/metrics_pooled.csv` (`370.7184` expanding / `374.5825` rolling). Also `src/petrotwin/evaluation/independent_reconciliation.py` currently automates only the 24 pooled price rows + 6 pooled BOG rows, not the 96 per-fold / 156 per-product / duplicate checks verified above.

---

## H. End-to-End Test Matrix (T47)

| # | Test Scenario | Expected Result | Current Status | Missing Work |
|---|---|---|---|---|
| 1 | No new Brent/FX data | Trigger skips; 0 forecasts logged | **Unit-tested** (`test_phase5_mlops_monitoring.py`) | Add CLI E2E test via `trigger_cli.main` |
| 2 | Brent only updated | Exactly 1 forecast batch executed | **Unit-tested** | Add CLI + DB persistence assertion |
| 3 | FX only updated | Exactly 1 forecast batch executed | **MISSING** | Add explicit FX-only unit + CLI test |
| 4 | Both Brent & FX updated in 1 cycle | Exactly 1 batch (not 2) | **MISSING** | Add combined update trigger test |
| 5 | Duplicate scheduler / explicit dispatch | No duplicate forecast batch | **FAILS DESIGN** (`explicit_changed_sources` bypasses fingerprint) | Fix `mlops.py` + add dedup & lock concurrency test |
| 6 | Forecast failure & safe retry | Error logged, state not mutated, retry succeeds | **MISSING** | Add failure logging + retry test |
| 7 | Missing / invalid input | HTTP 422/400 structured error | **E2E-tested** (`test_phase5_e2e.py`) | Add missing market date / NaN input test |
| 8 | Official actual price published | Correct reconciliation, original pred preserved | **Unit-tested** | Add API E2E reconciliation + immutability test |
| 9 | Metric calculation reproducibility | Independent T42 matches M4 (`0.0` diff) | **Unit-tested** | Extend to per-fold, per-product, duplicates |
| 10 | Model package unavailable | `/ready` returns HTTP 503; `/api/v1/forecast` safe 503 | **MISSING** | Implement `/ready` + test missing package |
| 11 | Rollback to previous model version | Registry reverts active pointer & reloads cleanly | **Unit-tested** (registry only) | Add E2E reload & inference after rollback |
| 12 | Dashboard API failure / empty state | Graceful UI error/empty state without crash | **MISSING** | Wrap history/metrics calls + add client tests |

---

## I. Implementation Dependency Graph

```mermaid
flowchart LR
    P0A["P0.1: T40 Trigger Dedup,<br/>File Lock & CI Wiring"] --> P3A["P3.1: T47 Full E2E<br/>Operational Matrix"]
    P0B["P0.2: T44 Remove Silent<br/>SHAP 2026 Proxy & Fix Q6 Spec"] --> P1A["P1.1: T43/T44 Schema Hardening,<br/>/ready & Reconciliation History API"]
    P0C["P0.3: T41 Schema Hardening,<br/>Immutability & Horizon/Model Metrics"] --> P1A
    P0D["P0.4: T42 Extend Independent Audit<br/>(Per-Fold, Per-Product, Duplicates)"] --> P1A
    P1A --> P2A["P2.1: T45/T46 Dashboard Resilience,<br/>History Selector & Honest Q6 UI"]
    P2A --> P3A
```

---

## J. Prioritized Implementation Plan

### P0 — Critical Correctness & Data Governance
1. **T40 Trigger Deduplication, Locking & Workflow Wiring**
   - *Files*: `src/petrotwin/monitoring/mlops.py`, `src/petrotwin/monitoring/trigger_cli.py`, `.github/workflows/petrotwin-update.yml`
   - *Dependencies*: Existing `src/petrotwin/collectors/locks.py`
   - *Acceptance*: `explicit_changed_sources` still checks snapshot fingerprint; concurrent `trigger_cli` runs serialize/skip via lock; `petrotwin-update.yml` triggers `trigger_cli --reconcile` after T14 runner.
   - *Tests*: Duplicate dispatch, FX-only, Brent+FX single batch, concurrent lock contention.
2. **T44/T33 Governance Fixes (SHAP 2026 Proxy Disclosure & Q6 Transparency)**
   - *Files*: `backend/app/service.py`, `backend/app/schemas.py`, `src/petrotwin/models/explainability/shap_explainer.py`
   - *Dependencies*: T33 `explanation_layer.py`
   - *Acceptance*: No silent timestamp rewrite without `used_proxy_timestamp: true` (or clean live-inference mode); surface `specification_status` (`verified_count: 5`, `t33_completion_status: "PARTIALLY_COMPLETE_BLOCKED"`) without masking Q6; remove `"2025-12-30"` hardcoded date fallback.
   - *Tests*: Verify API response exposes `specification_status` and rejects/flags missing market dates.
3. **T41 Reconciliation Immutability & Temporal Causality Guard**
   - *Files*: `src/petrotwin/monitoring/forecast_log.py`, `src/petrotwin/monitoring/reconciler.py`, `database/mysql/005_forecast_monitoring_hardening.sql`
   - *Dependencies*: `004_forecast_monitoring.sql`
   - *Acceptance*: `WHERE forecast_id = ? AND status = 'pending_actual'`; require `actual_effective_at_local >= forecasted_at_utc`; add `execution_duration_ms`, `latest_domestic_effective_at_local`, `by_horizon`, `by_model_version`, and `list_reconciliation_runs()`.
   - *Tests*: Double-reconciliation immutability test; pre-forecast official price non-match test; `by_horizon`/`by_model_version` metric test.

### P1 — Core Inference & API Readiness
4. **T43/T44 Readiness Probe, Reconciliation History & Failure Isolation**
   - *Files*: `backend/app/main.py`, `backend/app/schemas.py`, `backend/app/service.py`, `docs/T43_API_Specification.md`
   - *Dependencies*: P0.2, P0.3
   - *Acceptance*: `GET /ready` returns HTTP `200` when loaded else `503`; `GET /api/v1/monitoring/reconciliation/history` returns logged runs; `ForecastResponse` includes `horizon`, `timezone`, `currency`, `execution_duration_ms`; SHAP/BOG failures isolated cleanly.
   - *Tests*: Missing-package 503 readiness test; reconciliation history endpoint test.
5. **T42 Full Independent Reconciliation Coverage**
   - *Files*: `src/petrotwin/evaluation/independent_reconciliation.py`
   - *Dependencies*: None
   - *Acceptance*: Automated checks cover pooled (24), per-fold (96), per-product (156), BOG (6), zero duplicates, and non-overlapping fold boundaries.
   - *Tests*: Unit tests for mismatch detection and duplicate detection.

### P2 — Dashboard & Monitoring Polish
6. **T45/T46 Dashboard Resilience, Historical Selector & Dynamic Units**
   - *Files*: `dashboard/app.py`, `dashboard/api_client.py`, `docs/T45_Dashboard_Design.md`
   - *Dependencies*: P1.4
   - *Acceptance*: Per-panel `try/except` on history/metrics calls; historical forecast selector for Area 2/3; dynamic Y-axis unit (`unit_code`); transparent Q6 unresolved badge; reconciliation run history tab.
   - *Tests*: `tests/unit/test_dashboard_client.py` (mocked HTTP 200/400/503/timeout).

### P3 — Operational Hardening & Handover
7. **T47 Complete E2E Matrix & Runbook Alignment**
   - *Files*: `tests/integration/test_phase5_e2e.py`, `docs/T47_E2E_Verification_and_Runbook.md`
   - *Dependencies*: P0–P2
   - *Acceptance*: All 12 scenarios in Section H automated and passing with zero skips/xfails; runbook documents rollback, retry, and `/ready` monitoring.
