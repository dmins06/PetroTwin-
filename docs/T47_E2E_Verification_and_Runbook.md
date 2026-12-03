# T47 — End-to-End Verification Record & Operational Runbook

## 1. Task Information

| Field | Value |
|---|---|
| Task | T47 (Phase 5 · End-to-End Verification & Operational Handover) |
| Branch | `son-branch` |
| Model Package | `artifacts/models/petrotwin-m4-v1` (`v1.0.0`, `roundtrip_verified = True`, `final_test_locked = True`, `production_ready = False`) |
| Default Target Products | `gasoline_e10_ron95_iii`, `gasoline_e5_ron92_ii`, `diesel_0001s_v`, `diesel_005s_ii` |
| Test Suites | `tests/integration/test_phase5_e2e.py`, `tests/unit/test_phase5_mlops_monitoring.py`, `tests/unit/test_t40_mlops_trigger.py`, `tests/unit/test_t41_forecast_monitoring_hardening.py`, `tests/unit/test_t42_independent_reconciliation.py`, `tests/unit/test_backend_xai_integrity.py`, `tests/unit/test_bog_decision_logic.py`, `frontend/src/lib/api.test.ts` |

---

## 2. Integrated End-to-End Architecture

```text
T14 Scheduled Collection (.github/workflows/petrotwin-update.yml)
  └─> petrotwin.collectors.runner (Brent, USD/VND, Domestic fuel)
        └─> T40 petrotwin.monitoring.trigger_cli (file_lock + cycle fingerprint dedup + bounded retry)
              ├─> Unchanged or lock busy -> Skip (0 duplicate forecasts)
              └─> Brent OR FX OR Both changed -> Single batch via T35 Model Package (petrotwin-m4-v1)
                    ├─> Price Forecast (primary: sarimax_tuned | backup: xgboost_tuned | fallback: naive_persistence)
                    ├─> BOG Probability (logistic_regression, provisional calibration_verified=False)
                    ├─> BOG Scenarios (Scenario 1 No-BOG vs Scenario 2 With-BOG)
                    ├─> XAI Q1–Q6 (TreeSHAP when <2026; explicit status="unavailable" for >=2026 without timestamp fabrication)
                    └─> T41 ForecastLogStore (SQLite / MySQL 005 hardening schema, immutable original forecast)
                          └─> Official MOIT Price Publication -> Causal, Idempotent Reconciliation -> Live MAE/RMSE (by product/horizon/model_version)
                                └─> T42 Independent Audit + T43/T44 FastAPI (/health, /ready, /status, /api/v1/*) + T45/T46 Next.js 15 Trading Terminal
```

---

## 3. Operational Deployment & Runbook

### 3.1 Environment & Dependencies
```bash
git checkout son-branch
PYTHONPATH=.:src /usr/bin/python3.13 -m petrotwin.evaluation.independent_reconciliation
```
> **Important Python Runtime Note**: The protected artifact `artifacts/models/petrotwin-m4-v1/requirements.json` pins `Python 3.13.15` (`scikit-learn 1.9.0`, `pandas 3.0.3`, `numpy 2.5.1`, `xgboost 3.4.1`, `shap 0.54.1`, `statsmodels 0.15.0`). On this host, `/usr/bin/python3.13` (`Python 3.13.15`) is the matching production/verification runtime (while `.venv` uses `Python 3.12.3` and triggers the `HTTP 503` readiness guard `Python version mismatch.` unless the package is explicitly rebuilt for 3.12). `.github/workflows/petrotwin-update.yml` is synchronized to `python-version: "3.13"` with an explicit `Verify Python 3.13 runtime alignment` step.

### 3.2 Environment Variables & Secrets Management
- Never hardcode secrets in repository files, YAML configs, or workflows.
- **GitHub Actions / T14–T40 Pipeline Secrets**:
  - `PETROTWIN_DB_HOST`, `PETROTWIN_DB_PORT`, `PETROTWIN_DB_NAME`, `PETROTWIN_DB_USER`, `PETROTWIN_DB_PASSWORD` (MySQL / TiDB publishing).
  - `PETROTWIN_DISPATCH_TOKEN` (repository dispatch + `state/detector` updates).
- **Local / Service Runtime Env Vars**:
  - `PETROTWIN_MLOPS_CONFIG` (defaults to `configs/mlops.yaml`).
  - `NEXT_PUBLIC_API_BASE_URL` (used by official Next.js frontend; e.g. `http://127.0.0.1:8000` locally or Render URL in production).
  - `PETROTWIN_LOCK_DIR` (optional override for `petrotwin.collectors.locks` directory; defaults to `logs/locks/`).

### 3.3 Database Migrations (MySQL & SQLite)
- **MySQL**: Apply additive migrations in chronological order (`001_initial_schema.sql` .. `004_forecast_monitoring.sql` → `005_forecast_monitoring_hardening.sql`). Migration `005` adds `latest_domestic_effective_at_local`, `input_snapshot_json`, `execution_duration_ms`, `trigger_fingerprint`, `error_metadata_json`, and creates `pipeline_execution_log` without modifying or deleting historical rows. *(Note: On MySQL 8.0, `ALTER TABLE ... ADD COLUMN` is not re-runnable idempotently without a migration tracker and commits DDL implicitly; apply once in staging.)*
- **SQLite**: `ForecastLogStore` (`src/petrotwin/monitoring/forecast_log.py`) automatically runs non-destructive `PRAGMA table_info(forecast_log)` checks and additive `ALTER TABLE` upgrades at startup while preserving existing rows.

### 3.4 Starting FastAPI & Official Next.js Frontend
1. **Backend (T44)**:
   ```bash
   PYTHONPATH=.:src /usr/bin/python3.13 -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8000
   ```
   - Liveness: `GET /health`
   - Readiness: `GET /ready` (returns `HTTP 200` only when `petrotwin-m4-v1` passes hash & dependency verification and DB ping succeeds; returns `HTTP 503` otherwise)
   - Full monitoring: `GET /status`, `GET /api/v1/monitoring/metrics`, `GET /api/v1/monitoring/reconciliation/history`
2. **Official Frontend (Next.js 15 Trading Terminal)**:
   ```bash
   cd frontend
   NEXT_PUBLIC_API_BASE_URL=http://127.0.0.1:8000 npm run dev
   ```
   *(Legacy Streamlit `dashboard/` has been retired.)*
3. **Manual Trigger / Dry-Run / Reconciliation CLI**:
   ```bash
   PYTHONPATH=.:src /usr/bin/python3.13 -m petrotwin.monitoring.trigger_cli --dry-run
   PYTHONPATH=.:src /usr/bin/python3.13 -m petrotwin.monitoring.trigger_cli --reconcile
   ```

---

## 4. Failure Diagnosis, Recovery & Rollback

| Failure Mode | Observable Signal | Root Cause & Immediate Recovery |
|---|---|---|
| **Model package missing or Python/dep mismatch** | `GET /ready` returns `HTTP 503`; `/status` shows `load_error` | Rebuild package in target Python environment via `PYTHONPATH=.:src python3 -m petrotwin.models.packaging.builder` and restart FastAPI. |
| **Concurrent trigger invocation** | `trigger_cli` exits `0` with `status="skipped_lock_busy"`, logged in `pipeline_execution_log` | Expected contention protection (`file_lock`); verify no stale hung process holds `logs/locks/forecast_trigger.lock`. |
| **Transient inference / I/O error in trigger** | `pipeline_execution_log` shows `retry_count > 0` or `status="failed"`; `trigger_state.json` is NOT advanced | `trigger_cli` automatically retries transient errors (`RuntimeError`, `OSError`, `TimeoutError`, `ConnectionError`) up to `retry_max_attempts=3`. Re-running `trigger_cli` recovers automatically because `trigger_state.json` only advances on success. |
| **Permanent configuration / bad input error** | `status="failed"` immediately (`retry_count=0`), HTTP `400`/`422` | Fix malformed input/config; `auto_retrain_on_new_data: false` prevents accidental model mutation. |
| **Model regression after new package promotion** | Elevated live MAE/RMSE in `/api/v1/monitoring/metrics` or `RETRAIN_RECOMMENDED` alert | Roll back atomically:<br>`python3 -c 'from petrotwin.monitoring.mlops import ModelPackageRegistry; ModelPackageRegistry("artifacts/models/registry.json").rollback(reason="post_deploy_regression")'`<br>Then call `load_active_package()` / restart FastAPI. |
| **2026 TreeSHAP unavailable** | `explanation.status="unavailable"` in `/api/v1/forecast` & warning banner in Dashboard Area 3 | Expected by design while T33/T35 `final_test >= 2026` lock is active in `XGBoostSHAPExplainer`; price forecast, BOG, and Q4–Q6 continue cleanly with zero fabricated SHAP values. |

---

## 5. Protected Asset & Data Integrity Verification

Before promoting or shipping changes, confirm:
1. `data/` and locked `final_test` (`>= 2026-01-01`) remain unmodified (`git status --porcelain data/` is clean).
2. M3/M4 benchmark artifacts (`reports/t30`, `reports/t31`, `reports/t32`, `reports/t32b`, `reports/t34`, `reports/t35`) remain valid and `PYTHONPATH=.:src /usr/bin/python3.13 -m petrotwin.evaluation.independent_reconciliation` returns `"overall_status": "PASS"` (`0.0` max MAE/RMSE/Brier diff).
3. `configs/mlops.yaml` enforces `auto_retrain_on_new_data: false`.
4. All 5 E2E test functions covering 12 operational scenarios in `tests/integration/test_phase5_e2e.py` pass on `/usr/bin/python3.13` without weak or skipped assertions.

---

## 6. M5 Post-Deploy Sign-Off Checklist

- **Owner:** M5 — Nguyễn Văn Sơn (`sonnny06`)
- **Verified against `main` (`ea619c8`):**
  - T40–T42 MLOps trigger, `forecast_log` hardening (`005_forecast_monitoring_hardening.sql`), and T42 independent reconciliation (`24/24` price + `6/6` BOG MATCH).
  - T43–T44 FastAPI backend live contract (`/health`, `/ready`, `/status`, `/api/v1/forecast`, `/api/v1/forecasts/history`, `/api/v1/monitoring/metrics`).
  - T45–T46 Official Next.js 15 Trading Terminal (`frontend/`) replacing legacy Streamlit `dashboard/`.
  - T47 E2E verification and Render/Vercel deployment runbook aligned.
