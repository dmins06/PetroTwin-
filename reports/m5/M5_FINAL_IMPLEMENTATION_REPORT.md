# PetroTwin — Final Project Handover & M5 Implementation Report (T33 Q6 + T40–T47)

**Date:** 2026-12-03  
**Repository:** `dmins06/PetroTwin-`  
**Branch:** `son-branch` (`HEAD = 8dde088` + audited uncommitted changes; **not committed, pushed, or merged**)  
**Target Products:** `gasoline_e10_ron95_iii`, `gasoline_e5_ron92_ii`, `diesel_0001s_v`, `diesel_005s_ii`  
**Core Models:** `sarimax_tuned` (Primary: `sarimax-t31-tuned-v1`), `xgboost_tuned` (Backup: `xgboost-t31-tuned-v1`)  
**Packaged Model Artifact:** `artifacts/models/petrotwin-m4-v1` (`v1.0.0`, `roundtrip_verified = True`, `final_test_locked = True`, `production_ready = False`)

---

## 1. Executive Summary

All remaining Phase 3 explanation specification work (T33 Q6) and Phase 5 MLOps, logging, reconciliation, inference API, dashboard integration, and E2E verification tasks (**T40–T47**) have been implemented, integrated across agents, and verified on `son-branch` while preserving all historical M3/M4 benchmark artifacts, `artifacts/models/petrotwin-m4-v1/`, and the locked 2026 `final_test` dataset.

Key achievements:
- Resolved T33 Q6 transparently via a formal supplementary specification ([T33_Q6_Specification.md](file:///home/dmin/PetroTwin-/docs/T33_Q6_Specification.md)) grounded in model fallback status, market freshness, BOG calibration/support limits, and TreeSHAP availability/fold stability — eliminating placeholders and backend remapping hacks.
- Completed event-driven MLOps orchestration connecting T14 collector runs to T40 triggering with per-source + cycle SHA-256 deduplication, kernel file locks, bounded retries, and `auto_retrain_on_new_data: false`.
- Hardened T41 logging (`005_forecast_monitoring_hardening.sql` + SQLite auto-migration), immutable/idempotent causal actual-price reconciliation, and T42 full-scope independent metric reconciliation (`0.0` discrepancy across pooled, per-fold, per-product, BOG, and M3 baseline tables).
- Hardened T43/T44 FastAPI backend (`/ready` 200 vs 503, `/api/v1/monitoring/reconciliation/history`, component failure isolation, zero 2026→2025 SHAP timestamp fabrication) and T45/T46 Streamlit dashboard.
- Automated all 12 T47 operational E2E scenarios and all 4 target retail products; completed final single-agent verification on host `/usr/bin/python3.13` (`Python 3.13.15`, matching `petrotwin-m4-v1`) with **930/930 tests passing** (`206.06s`), **0 Ruff lint issues**, and **200 OK** HTTP health/readiness/forecast smoke checks on both FastAPI and Streamlit. See [FINAL_VERIFICATION_REPORT.md](file:///home/dmin/PetroTwin-/reports/m5/FINAL_VERIFICATION_REPORT.md).

---

## 2. Q6 Original Specification Investigation

A full search across repository docs (`docs/`), code (`src/`, `backend/`, `dashboard/`), `README.md`, and `git log` established:
1. **Original Source**: `docs/T20_Time_Series_Problem_Specification.md` Section 9 (*Explainable AI (XAI) Specification*, lines 245–260) enumerates **5 explanation categories**: Brent change attribution, USD/VND exchange-rate attribution, domestic price history contribution, BOG `P(SPEND)`/`P(CONTRIBUTE)` drivers, and Scenario 1 vs Scenario 2 numeric delta (plus causal disclaimer & staleness visibility in Section 9.4).
2. **Finding**: **No official Q6 specification exists** anywhere in original M1–M4 repository documentation.
3. **Prior Defect Fixed**: Prior code left `q6_unresolved_specification = "NOT VERIFIED"` in `explanation_layer.py`, while `backend/app/service.py` had a conflicting `six_answers` remapping (`q1_top_driver` .. `q6_scenario_difference`) that masked the gap.

---

## 3. Q6 Final Specification & Implementation

- **Document**: `docs/T33_Q6_Specification.md` explicitly separates:
  - *Original Requirement (Q1–Q5)*: verified from `T20` Section 9.
  - *Supplementary Specification (Q6)*: `q6_reliability_and_limitations` — *"Mức độ tin cậy dữ liệu đầu vào, hỗ trợ lịch sử và giới hạn mô hình cho kỳ dự báo này như thế nào?"*.
  - *Implementation Decision*: canonical 6-key contract enforced across `explanation_layer.py`, `backend/app/schemas.py`, `backend/app/service.py`, `dashboard/app.py`, and tests.
- **Grounded Inputs (`reliability_context`)**: `used_fallback`, `fallback_reason`, `data_freshness` (`brent_age_days`, `fx_age_days`, `any_data_stale`), `scenario_with_bog_available`, `calibration_verified=False`, `shap_available`, `shap_unavailable_reason`, and `stability` (`mean_spearman_rho = 0.8008` across expanding folds).
- **Non-Causal & Missing-Data Discipline**: Never claims calibrated statistical confidence intervals; when local TreeSHAP cannot execute (e.g., `>=2026` lock), Q1–Q3 honestly state unavailability while Q4–Q6 synthesize grounded metadata.

---

## 4. Q1–Q6 Acceptance Results

| Key | Source Classification | Verified Behavior & Test Proof |
|---|---|---|
| `q1_brent_impact` | Original (T20 §9 / T33) | Reports Brent & `brent_vnd` SHAP attribution (`<2026`) or explicit `unavailable_reason` (`>=2026`) (`test_t33_q6_and_api.py`, `test_backend_xai_integrity.py`) |
| `q2_usd_vnd_impact` | Original (T20 §9 / T33) | Reports `exchange_rate` SHAP group + top feature or explicit unavailability without fabrication |
| `q3_historical_price_impact` | Original (T20 §9 / T33) | Reports `domestic_price_history` lag/rolling contribution or explicit unavailability |
| `q4_bog_usage_reason` | Original (T20 §9 / T32b) | Reports `P(SPEND)` + recorded surge/BOG signals (`brent_pct_change`, `fx_pct_change`, `bog_spend_count_3`) + provisional caveat |
| `q5_scenario_difference` | Original (T20 §9 / T32b) | Reports Scenario 1 vs Scenario 2 numeric diff or honest insufficiency note when historical SPEND samples lack |
| `q6_reliability_and_limitations` | **Supplementary (`T33_Q6_Specification.md`)** | Synthesizes fallback status, Brent/FX staleness ages, BOG support/calibration status, TreeSHAP fold stability (`0.8008`), non-causal caveat; `t33_completion_status == "DONE_WITH_SUPPLEMENTARY_Q6"` (`test_t31_t35_remediation.py`, `test_t33_q6_and_api.py`) |

---

## 5. Actual Subagent Assignments

1. **Agent 1 (`m5-mlops-engineer`) — T40**: Implemented `configs/mlops.yaml` (4 target products, lock, retries), `mlops.py` (per-source + cycle fingerprint, explicit-dispatch dedup, CRLF hash fix, JSON logging), `trigger_cli.py` (`file_lock`, bounded retry, permanent vs transient errors, `pipeline_execution_log`), `.github/workflows/petrotwin-update.yml`, `tests/unit/test_t40_mlops_trigger.py`.
2. **Agent 2 (`m5-data-engineer`) — T41**: Implemented `database/mysql/005_forecast_monitoring_hardening.sql`, `forecast_log.py` (non-destructive SQLite migration, immutable `update_reconciliation`, `list_reconciliation_runs`, `pipeline_execution_log`, `has_trigger_fingerprint`), `reconciler.py` (causal `effective_at_dt >= origin_dt` guard, `by_horizon` / `by_model_version` metrics), `tests/unit/test_t41_forecast_monitoring_hardening.py`, fixed timestamp setup in `test_phase5_mlops_monitoring.py`.
3. **Agent 3 (`m5-backend-xai-engineer`) — T33 Q6, T43, T44**: Created `docs/T33_Q6_Specification.md`, updated `explanation_layer.py`, `backend/app/{schemas.py,service.py,main.py}`, `docs/T43_API_Specification.md`, `tests/unit/test_backend_xai_integrity.py`, updated `tests/unit/test_t31_t35_remediation.py`. *(Final session quota hit on Agent 3 & Agent 4 after code edits completed; Orchestrator verified `test_t33_q6_and_api.py`, T42, T45/T46, T47, QA checks, and final reports directly.)*
4. **Main Orchestrator & QA Verification**: Integrated cross-agent interfaces, extended T42 (`independent_reconciliation.py`), updated T45/T46 (`dashboard/{api_client.py,app.py}`, `docs/T45_Dashboard_Design.md`, `tests/unit/test_dashboard_client.py`), implemented all 12 T47 E2E scenarios (`tests/integration/test_phase5_e2e.py`, `docs/T47_E2E_Verification_and_Runbook.md`), executed regression & protected asset checks.

---

## 6. T40–T47 Completion Status

| Task | Status | Implementation Evidence | Test Verification Evidence |
|---|---|---|---|
| **T33 (Q6)** | **DONE** *(Supplementary Spec)* | `docs/T33_Q6_Specification.md`, `explanation_layer.py`, `reports/t33/automated_explanations_sample.json` | `test_t31_t35_remediation.py`, `test_t33_q6_and_api.py`, `test_backend_xai_integrity.py` PASS (Python 3.13) |
| **T40** | **DONE** | `configs/mlops.yaml`, `mlops.py`, `trigger_cli.py`, `.github/workflows/petrotwin-update.yml` | `test_t40_mlops_trigger.py` + `test_phase5_mlops_monitoring.py` PASS on both Python 3.13 & 3.12 (`.venv`) |
| **T41** | **DONE** *(SQLite verified; MySQL DDL additive)* | `database/mysql/005_forecast_monitoring_hardening.sql`, `forecast_log.py`, `reconciler.py` | `test_t41_forecast_monitoring_hardening.py` + `test_t41_monitoring.py` PASS on both Python 3.13 & 3.12 (`.venv`) |
| **T42** | **DONE** | `src/petrotwin/evaluation/independent_reconciliation.py`, `reports/t42/*` | `test_t42_independent_reconciliation.py` + CLI PASS on Python 3.13 & 3.12 (`0.0` diff across 24+96+156+6+8 checks) |
| **T43** | **DONE** | `backend/app/schemas.py`, `docs/T43_API_Specification.md` | Verified by `test_backend_xai_integrity.py`, `test_t33_q6_and_api.py`, `test_phase5_e2e.py` (Python 3.13) |
| **T44** | **DONE** | `backend/app/main.py`, `backend/app/service.py` (`/health`, `/ready`, `/status`, `/api/v1/*`) | `test_backend_xai_integrity.py` (9/9 PASS), `test_t33_q6_and_api.py` PASS (Python 3.13) |
| **T45** | **DONE** | `docs/T45_Dashboard_Design.md`, `dashboard/app.py` | Static inspection, lint/syntax check, and contract alignment with `/api/v1/*` + Q1–Q6 verified |
| **T46** | **DONE** | `dashboard/api_client.py`, `dashboard/app.py` | `test_dashboard_client.py` (3/3 PASS on Python 3.12 & 3.13) + `TestClient` integration in `test_phase5_e2e.py` |
| **T47** | **DONE** | `tests/integration/test_phase5_e2e.py` (12 scenarios), `docs/T47_E2E_Verification_and_Runbook.md` | `test_phase5_e2e.py` (5/5 test functions covering 12 scenarios + 4 products PASS on Python 3.13) |

---

## 7. Files Changed

**Modified (22):** `.github/workflows/petrotwin-update.yml`, `backend/app/main.py`, `backend/app/schemas.py`, `backend/app/service.py`, `configs/mlops.yaml`, `dashboard/api_client.py`, `dashboard/app.py`, `docs/T33_SHAP_Explainability.md`, `docs/T43_API_Specification.md`, `docs/T45_Dashboard_Design.md`, `docs/T47_E2E_Verification_and_Runbook.md`, `reports/t33/automated_explanations_sample.json`, `reports/t42/reconciliation_summary.json`, `src/petrotwin/evaluation/independent_reconciliation.py`, `src/petrotwin/models/explainability/explanation_layer.py`, `src/petrotwin/monitoring/forecast_log.py`, `src/petrotwin/monitoring/mlops.py`, `src/petrotwin/monitoring/reconciler.py`, `src/petrotwin/monitoring/trigger_cli.py`, `tests/integration/test_phase5_e2e.py`, `tests/unit/test_phase5_mlops_monitoring.py`, `tests/unit/test_t31_t35_remediation.py`.

**Added (Untracked):** `database/mysql/005_forecast_monitoring_hardening.sql`, `docs/T33_Q6_Specification.md`, `reports/m5/M5_T40_T47_AUDIT.md`, `reports/m5/P0_IMPLEMENTATION_REPORT.md`, `reports/m5/M5_FINAL_IMPLEMENTATION_REPORT.md`, `reports/m5/FINAL_VERIFICATION_REPORT.md`, `reports/m5/PRE_STAGING_READINESS_REPORT.md`, `reports/t42/price_per_fold_reconciliation.csv`, `reports/t42/price_per_product_reconciliation.csv`, `tests/unit/test_backend_xai_integrity.py`, `tests/unit/test_dashboard_client.py`, `tests/unit/test_t33_q6_and_api.py`, `tests/unit/test_t40_mlops_trigger.py`, `tests/unit/test_t41_forecast_monitoring_hardening.py`, `tests/unit/test_t41_monitoring.py`, `tests/unit/test_t42_independent_reconciliation.py`.

---

## 8. Database Migrations

- **MySQL (`database/mysql/005_forecast_monitoring_hardening.sql`)**: Additive `ALTER TABLE forecast_log` + `CREATE TABLE IF NOT EXISTS pipeline_execution_log` (non-destructive; zero historical data loss).
- **SQLite (`ForecastLogStore._migrate_schema`)**: Inspects `PRAGMA table_info(forecast_log)` on startup and executes idempotent `ALTER TABLE` upgrades. Tested directly on pre-005 32-column SQLite fixtures (`test_t41_forecast_monitoring_hardening.py`).

---

## 9. API Endpoints & Contracts

All endpoints match [T43_API_Specification.md](file:///home/dmin/PetroTwin-/docs/T43_API_Specification.md):
- `GET /health` (`HealthResponse`, HTTP 200)
- `GET /ready` (`ReadyResponse`, HTTP 200 when verified package loaded, HTTP 503 with structured error otherwise)
- `GET /status` (health + registry + freshness + log summary + retrain gate + alerts)
- `GET /api/v1/products` (exact `default_products` = 4 target products + latest market snapshot)
- `POST /api/v1/forecast` (`ForecastRequest` → `ForecastResponse` with `timezone`, `currency`, `execution_duration_ms`, `horizon`, `component_status`, `scenario_no_bog`, `scenario_with_bog`, `bog_probability`, and unified Q1–Q6 `explanation`)
- `GET /api/v1/forecasts/history` (logged intra-period series + official actuals)
- `GET /api/v1/monitoring/metrics` (live `overall`, `by_product`, `by_horizon`, `by_model_version`, freshness, T42 audit)
- `POST /api/v1/monitoring/reconcile` (causal & idempotent reconciliation)
- `GET /api/v1/monitoring/reconciliation/history` (`ReconciliationHistoryResponse`)

---

## 10. Workflow Integration

- `.github/workflows/petrotwin-update.yml`: After `Run T14 collection and database publishing` and committing updated `data/raw/*.csv`, runs `Run T40 forecast trigger and T41 reconciliation` invoking `python -m petrotwin.monitoring.trigger_cli --reconcile` (with `--changed-sources` parsed from `repository_dispatch` payload and safe fallback log if `petrotwin-m4-v1` is absent in ephemeral GitHub runners).

---

## 11. Dashboard Integration

- `dashboard/api_client.py` (`PetroTwinAPIClient`): Added bounded retry (`max_retries`, `backoff_seconds`) on `httpx.TimeoutException`/`TransportError` and HTTP `>=500`, plus `get_ready()` and `get_reconciliation_history()`.
- `dashboard/app.py`: Displays `/ready` HTTP 200 vs 503 status, data staleness age warnings, per-panel isolated `try/except` error handling, historical forecast selector, dynamic `unit_code` Y-axis, unified Q1–Q6 expanders with supplementary Q6 badge & unavailable-SHAP banner, and tabs for `forecast_log`, `by_horizon`/`by_model_version`, reconciliation run history, and T42 audit.

---

## 12. Test Commands & Actual Results (Final Post-Fix Run on Python 3.13.15)

1. **Ruff Lint Verification (`.venv/bin/ruff`)**:
   - Command: `.venv/bin/ruff check backend/app/ dashboard/ src/petrotwin/evaluation/independent_reconciliation.py src/petrotwin/models/explainability/explanation_layer.py src/petrotwin/monitoring/ tests/unit/test_phase5_mlops_monitoring.py tests/unit/test_t40_mlops_trigger.py tests/unit/test_t41_forecast_monitoring_hardening.py tests/unit/test_t41_monitoring.py tests/unit/test_t42_independent_reconciliation.py tests/unit/test_backend_xai_integrity.py tests/unit/test_t33_q6_and_api.py tests/unit/test_dashboard_client.py tests/unit/test_t31_t35_remediation.py tests/integration/test_phase5_e2e.py`
   - Result: **All checks passed (0 remaining issues)** without modifying `pyproject.toml`.
2. **Full Repository Suite (`/usr/bin/python3.13` — `Python 3.13.15`, matching `petrotwin-m4-v1`)**:
   - Command: `PYTHONPATH=.:src /usr/bin/python3.13 -m pytest -q`
   - Result: **930 passed, 0 failed, 0 errors, 0 skipped** in `259.19s (0:04:19)`.
3. **Focused Suites (`/usr/bin/python3.13` — post-Ruff-fix)**:
   - `tests/unit/test_t33_q6_and_api.py tests/unit/test_backend_xai_integrity.py tests/unit/test_t31_t35_remediation.py` → **26 passed** (`42.05s`).
   - `tests/unit/test_t40_mlops_trigger.py tests/unit/test_t41_forecast_monitoring_hardening.py tests/unit/test_t41_monitoring.py tests/unit/test_phase5_mlops_monitoring.py tests/unit/test_t42_independent_reconciliation.py` → **35 passed** (`13.51s`).
   - `tests/unit/test_dashboard_client.py tests/integration/test_phase5_e2e.py` → **8 passed** (`19.04s`).
4. **Live HTTP Startup & Health Smoke Check (`/usr/bin/python3.13`, isolated temp config)**:
   - `uvicorn backend.app.main:app`: `GET /health` (`200 ok`), `GET /ready` (`200`, `ready=true`, `package_id=petrotwin-m4-v1`), `GET /api/v1/products` (`200`), `POST /api/v1/forecast` (`200`, 4 target products: `gasoline_e10_ron95_iii=18800.0`, `gasoline_e5_ron92_ii=20961.58`, `diesel_0001s_v=19908.2`, `diesel_005s_ii=19266.7`).
   - `streamlit run dashboard/app.py --server.headless true`: `GET /_stcore/health` (`200 ok`), `GET /` (`200`).

---

## 13. Independent QA Results

- Cross-contract consistency audited across `explanation_layer.py`, `backend/app/schemas.py`, `backend/app/service.py`, `dashboard/app.py`, `forecast_log.py`, and `reconciler.py`: zero schema mismatches or missing fields remain.
- All 12 required T47 E2E operational scenarios and all 4 target products verified directly in `tests/integration/test_phase5_e2e.py` and `tests/unit/test_backend_xai_integrity.py`.

---

## 14. M3/M4 Regression Results

- Verified untouched & passing (`PYTHONPATH=.:src /usr/bin/python3.13 -m pytest -q`): **930/930 total repository tests PASS**, including all M3/M4 benchmark, selection, BOG, SHAP, what-if, and packaging suites.
- T42 independent audit confirms **0.0000** MAE/RMSE/MAPE/DirAcc/Brier/LogLoss diff against `reports/t32/*` and `reports/t32b/*`, plus `8/8 MATCH` on baseline M3 consistency.

---

## 15. Protected Asset Integrity Verification

- `git status --porcelain data/ artifacts/ reports/t30/ reports/t31/ reports/t32/ reports/t32b/ reports/t34/ reports/t35/` → **Empty** (100% untouched).
- `reports/t33/automated_explanations_sample.json` updated strictly to reflect the resolved Q6 contract (no T33 SHAP metrics, fold rankings, or charts modified).
- `final_test` (`>= 2026-01-01`): zero rows in training, tuning, selection, or benchmarks; TreeSHAP keeps its `final_test >= 2026` lock intact and returns `status = "unavailable"` for live `>=2026` events without timestamp rewriting.

---

## 16. Known Limitations (Honest Product & Data Reporting)

1. **Product-Level History & Fallback Realities**:
   - `gasoline_e5_ron92_ii` (`106` val rows, `0%` fallback, MAE `334.87`) and `diesel_005s_ii` (`106` val rows, `0%` fallback, MAE `339.43`) run full SARIMAX primary inference and support illustrative BOG scenarios (`bog_scenario` available).
   - `diesel_0001s_v` (`68` val rows, `58.82%` fallback in earlier folds, MAE `438.23`) fits in the full-development SARIMAX estimator, **but** lacks positive historical BOG `SPEND` samples (`scenario_with_bog.available = False`).
   - `gasoline_e10_ron95_iii` (`23` val rows, `100%` fallback, MAE `255.65`) is in SARIMAX `fit_failure_products` due to short history, so `primary` inference automatically falls back to `naive_persistence` (`used_fallback = True`, disclosed in Q6), and `scenario_with_bog.available = False`.
2. **BOG Modeling Limits**: `calibration_verified = False`, `pre_bog_formula_verified = False`, official 2024–2025 validation contained 0 `SPEND` observations, and `CONTRIBUTE (2)` labels remain absent.
3. **Environment Pin**: `petrotwin-m4-v1` requires Python `3.13.15` (`scikit-learn 1.9.0`) as recorded in `requirements.json`.

---

## 17. Remaining Blockers

- **Environment Parity in Default Shell / CI**: `.venv` uses `Python 3.12.3` while the protected package `artifacts/models/petrotwin-m4-v1` pins `Python 3.13.15` (`requirements.json`). Locally, `/usr/bin/python3.13` (`Python 3.13.15`) serves `/ready -> 200` cleanly, and `.github/workflows/petrotwin-update.yml` is synchronized to `python-version: "3.13"` with a runtime verification step. Live CI execution remains blocked offline due to missing runner secrets.
- **External Credentials / Live DB / Browser Inspection**: Live MySQL migration of `005_forecast_monitoring_hardening.sql` and live GitHub Actions dispatch require repository secrets (`PETROTWIN_DB_*`, `PETROTWIN_DISPATCH_TOKEN`). Streamlit HTTP startup & `/_stcore/health` (`200 ok`) were verified live, whereas visual DOM rendering inside a desktop browser was not inspected in this single-agent CLI session.

---

## 18. Deployment Instructions

1. Run with host `/usr/bin/python3.13` (`Python 3.13.15`, matching `artifacts/models/petrotwin-m4-v1/requirements.json`) or rebuild package on target environment if authorized (`PYTHONPATH=.:src python3 -m petrotwin.models.packaging.builder --config configs/model_package.yaml`).
2. Apply MySQL migrations `001`–`005` cleanly (`database/mysql/005_forecast_monitoring_hardening.sql`); SQLite `forecast_log.db` auto-migrates safely at startup.
3. Start FastAPI (`PYTHONPATH=.:src /usr/bin/python3.13 -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8000`) and verify `GET /ready` returns `HTTP 200`.
4. Start Streamlit (`PETROTWIN_API_URL=http://127.0.0.1:8000 PYTHONPATH=.:src /usr/bin/python3.13 -m streamlit run dashboard/app.py --server.port 8501`).
5. Trigger scheduled collection/forecasting via `/usr/bin/python3.13 -m petrotwin.monitoring.trigger_cli --reconcile` (or GitHub Actions `petrotwin-update.yml`).

---

## 19. Rollback Instructions

1. **Model Package Rollback**: Run `ModelPackageRegistry("artifacts/models/registry.json").rollback(reason="<reason>")` and restart FastAPI so `load_active_package()` loads the verified `previous` package.
2. **Code / Workflow Rollback**: Revert `son-branch` working tree changes selectively or restore `main` / prior commit (`4fc8411` or `8dde088`). Migration `005` is additive (`NULL`-default new columns + new table), so application rollback does not break database reads.

---

## 20. Final Operational Readiness Assessment

- **Engineering, Integration & Governance Readiness**: **`LOCALLY VERIFIED — STAGING BLOCKED`** using `/usr/bin/python3.13` (`Python 3.13.15`, matching `petrotwin-m4-v1`), with **`production_ready = False`** retained until live MySQL migration `005`, live GitHub Actions credentialed run, interactive browser visual check of Streamlit, and explicit user approval. See [PRE_STAGING_READINESS_REPORT.md](file:///home/dmin/PetroTwin-/reports/m5/PRE_STAGING_READINESS_REPORT.md).
