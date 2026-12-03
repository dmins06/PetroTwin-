# PetroTwin — Pre-Staging Readiness Report

**Date:** 2026-12-03  
**Repository:** `dmins06/PetroTwin-` (`/home/dmin/PetroTwin-`)  
**Branch:** `son-branch` (`HEAD = 8dde088` + audited uncommitted changes; **NO COMMIT / NO PUSH / NO MERGE**)  
**Execution Mode:** Strict Single-Agent Hardening & Verification  
**Final Decision:** **`LOCALLY VERIFIED — STAGING BLOCKED`** *(never claiming `PRODUCTION READY`)*

---

## 1. Branch & HEAD
- **Status:** `PASS`
- **Branch:** `son-branch`
- **HEAD:** `8dde088` (uncommitted working tree changes preserved; zero commits, pushes, merges, or history rewrites performed).

## 2. Python Runtime Thực Tế
- **Status:** `PASS`
- **Verified Serving/Test Runtime:** `/usr/bin/python3.13` (`Python 3.13.15`) — exact match with `artifacts/models/petrotwin-m4-v1/requirements.json`.
- **Existing `.venv`:** Preserved untouched at `Python 3.12.3` (`.venv/bin/ruff` used for linting; API `/ready` correctly returns `HTTP 503` on Python 3.12 mismatch).

## 3. Model Package Identity
- **Status:** `PASS`
- **Artifact:** `artifacts/models/petrotwin-m4-v1` (`v1.0.0`, untouched; `roundtrip_verified = True`, `final_test_locked = True`, `production_ready = False`).
- **Models:** Primary `sarimax-t31-tuned-v1`, Backup `xgboost-t31-tuned-v1`.

## 4. Ruff Result
- **Status:** `PASS`
- **Command:** `.venv/bin/ruff check backend/app/ dashboard/ src/petrotwin/evaluation/independent_reconciliation.py src/petrotwin/models/explainability/explanation_layer.py src/petrotwin/monitoring/ tests/unit/test_phase5_mlops_monitoring.py tests/unit/test_t40_mlops_trigger.py tests/unit/test_t41_forecast_monitoring_hardening.py tests/unit/test_t41_monitoring.py tests/unit/test_t42_independent_reconciliation.py tests/unit/test_backend_xai_integrity.py tests/unit/test_t33_q6_and_api.py tests/unit/test_dashboard_client.py tests/unit/test_t31_t35_remediation.py tests/integration/test_phase5_e2e.py`
- **Result:** `All checks passed!` (**0 errors**, `pyproject.toml` unchanged).

## 5. Regression Test Result
- **Status:** `PASS`
- **Command:** `PYTHONPATH=.:src /usr/bin/python3.13 -m pytest -q`
- **Result:** **930 passed, 0 failed, 0 errors, 0 skipped** in `259.19s (0:04:19)`.
- Includes newly hardened assertions for:
  - `.github/workflows/petrotwin-update.yml` Python `3.13` + runtime verification step (`test_t40_mlops_trigger.py`).
  - Structured `used_fallback` & `fallback_reason` on all 4 target products (`test_t33_q6_and_api.py`).
  - `GET /ready` returning `HTTP 503` when `forecast_log` DB is unreachable (`test_t33_q6_and_api.py`).

## 6. Independent Reconciliation Result
- **Status:** `PASS`
- **Command:** `PYTHONPATH=.:src /usr/bin/python3.13 -m petrotwin.evaluation.independent_reconciliation`
- **Result (`reconciled_at_utc: 2026-12-03T08:58:07.358684+00:00`):** `overall_status = "PASS"`, `row_count = 6192`, `24/24` pooled, `96/96` per-fold, `156/156` per-product, `6/6` BOG, `8/8` M3/M4 consistency, `max_*_diff = 0.0`, `0` leakage/causality/duplicate/boundary violations.

## 7. API Smoke Test & Contract Result
- **Status:** `PASS`
- **Live HTTP Verification (`/usr/bin/python3.13`, `uvicorn backend.app.main:app`, isolated temp `PETROTWIN_MLOPS_CONFIG`):**
  - `GET /health` -> `HTTP 200`
  - `GET /ready` -> `HTTP 200` (`ready = true`, `package_id = petrotwin-m4-v1`)
  - `GET /api/v1/products` -> `HTTP 200`, `default_products = ["gasoline_e10_ron95_iii", "gasoline_e5_ron92_ii", "diesel_0001s_v", "diesel_005s_ii"]`
  - `POST /api/v1/forecast` (`{"persist_to_log": false}`) -> `HTTP 200` returning all 4 target products with structured `used_fallback`, `fallback_reason`, `component_status`, BOG, and Q1–Q6 explanation.
- **Hardening Applied:**
  - Added additive `used_fallback: bool = False` and `fallback_reason: str | None = None` to `ProductForecastItem` ([schemas.py](file:///home/dmin/PetroTwin-/backend/app/schemas.py), [service.py](file:///home/dmin/PetroTwin-/backend/app/service.py)).
  - Added live SQLite `SELECT 1` connectivity check inside `get_readiness()` so `GET /ready` returns `HTTP 503` when the `forecast_log` DB is unreachable.

## 8. Dashboard Visual Test Result
- **Local HTTP + Log + Code Audit Status:** `PASS`
  - Live `streamlit run dashboard/app.py --server.headless true` on `/usr/bin/python3.13`: `GET /_stcore/health` -> `HTTP 200 ("ok")`, `GET /` -> `HTTP 200`, `streamlit_log_has_traceback = false`.
  - Audited [app.py](file:///home/dmin/PetroTwin-/dashboard/app.py): verified Overview, Q1–Q6 expanders, 4-product selector, Forecast + newly added explicit `st.warning(...)` fallback badge, BOG illustrative caveats, unavailable-SHAP banner, Forecast history, Reconciliation tabs, Data freshness, Model status, and API error/empty states (no fabricated data on API error).
- **Interactive Browser Visual Inspection Status:** `BLOCKED`
  - `chromium`, `google-chrome`, and `playwright` are not installed on this host, and strict single-agent mode prohibits delegating to a browser subagent. Visual rendering/responsiveness in a real browser remains unverified until run on a workstation with a browser.

## 9. MySQL Migration 005 Result
- **Static SQL & Schema Alignment Audit:** `PASS`
  - Reviewed `001`–`005` execution order (`001_initial_schema.sql` -> `002_seed_reference_data.sql` -> `003_reconcile_run.sql` -> `004_forecast_monitoring.sql` -> `005_forecast_monitoring_hardening.sql`).
  - Verified all `AFTER <col>` targets exist in `004`, additive `NULL`-default columns preserve historical rows, `DATETIME(6)` UTC + ISO-8601 `+07:00` local strings match `004`, and `pipeline_execution_log` uses `CREATE TABLE IF NOT EXISTS` with `InnoDB` + `utf8mb4`.
  - **Operational Note (Idempotency & Rollback):** `ALTER TABLE forecast_log ADD COLUMN ...` is not idempotent if re-executed twice on MySQL 8.0 (raises `ER_DUP_FIELDNAME 1060`) and triggers an implicit DDL commit. Apply once via migration tracking in staging; application rollback is non-breaking because all new columns are nullable.
- **Live MySQL Server Execution & Before/After Verification:** `BLOCKED`
  - `mysql`, `mysqld`, and `docker` are not installed on this host and no `PETROTWIN_DB_*` staging credentials exist locally. SQLite tests are **not** counted as live MySQL execution.

## 10. GitHub Actions & Secrets Result
- **Local Workflow Sync, YAML Validation & Security Audit:** `PASS`
  - Updated [.github/workflows/petrotwin-update.yml](file:///home/dmin/PetroTwin-/.github/workflows/petrotwin-update.yml) from `python-version: "3.12"` to `"3.13"` and added `Verify Python 3.13 runtime alignment` (enforces `3.13.x` and logs `requirements.json` comparison without bypassing `verify_dependencies()`).
  - Verified `.github/workflows/petrotwin-detect.yml` and `.github/workflows/collector-live-check.yml` do not load `petrotwin-m4-v1` or run inference/reconciliation.
  - Validated YAML syntax across all 3 workflows (`PyYAML`) + unit test `test_t40_workflow_yaml_wires_trigger_cli_and_mlops_config_defaults` PASS.
  - Audited secrets/security: zero hardcoded credentials; `PETROTWIN_DB_PASSWORD` and `PETROTWIN_DISPATCH_TOKEN` referenced via `${{ secrets.* }}`; `PETROTWIN_DB_HOST/PORT/NAME/USER` via `${{ vars.* }}`; explicit missing-secret validation; no secret echoed to logs; minimal `permissions` (`contents: write` only on `petrotwin-update.yml` for CSV commit, `contents: read` on `petrotwin-detect.yml`); `concurrency` prevents overlap; `auto_retrain_on_new_data: false`.
- **Live GitHub Actions Runner Execution:** `BLOCKED`
  - Requires GitHub repository access and configured secrets/vars:
    - Repository Variables: `PETROTWIN_DB_HOST`, `PETROTWIN_DB_PORT` (default `4000`), `PETROTWIN_DB_NAME` (default `petrotwin`), `PETROTWIN_DB_USER`.
    - Repository Secrets: `PETROTWIN_DB_PASSWORD`, `PETROTWIN_DISPATCH_TOKEN` (`Contents: Read/Write`, `Actions: Read`).

## 11–14. Forecast, Fallback, BOG & XAI Summary (4 Target Products)

| Product ID | No-BOG (VND/L) | Fallback Status | With-BOG (VND/L) | `p_spend` | XAI Status (`>=2026`) |
|---|---:|---|---:|---:|---|
| `gasoline_e10_ron95_iii` | `18800.0` | `used_fallback=True` (`insufficient_history`) | `unavailable` (`null`) | `0.000168` | `unavailable` (2026 lock, non-causal) |
| `gasoline_e5_ron92_ii` | `20961.58` | `used_fallback=False` | `19911.58` (assumed `-1050.0`) | `0.000225` | `unavailable` (2026 lock, non-causal) |
| `diesel_0001s_v` | `19908.2` | `used_fallback=False` | `unavailable` (`null`) | `0.000084` | `unavailable` (2026 lock, non-causal) |
| `diesel_005s_ii` | `19266.7` | `used_fallback=False` | `18966.7` (assumed `-300.0`) | `0.000083` | `unavailable` (2026 lock, non-causal) |

- **E10 Fallback Root Cause (`PASS` — diagnosed & surfaced):** In `src/petrotwin/models/sarimax/model.py:227-230`, `len(group) < self.min_train_samples` marks `gasoline_e10_ron95_iii` in `fit_failures_ = "insufficient_history"` during M4 training (protected historical data/package constraint, not an inference bug). Now explicitly surfaced via `used_fallback`/`fallback_reason` in API and `st.warning` banner in Dashboard.
- **BOG Integrity (`PASS`):** Clearly distinguishes illustrative conditional scenarios (`assumed_bog_amount`, `assumption_note`) from observed data; returns `available = false` (`null`) when historical SPEND samples are insufficient; `calibration_verified = false` disclosed everywhere.
- **XAI Integrity (`PASS`):** `causal_interpretation = false`, zero fabricated SHAP values when `>=2026` lock is active, canonical Q1–Q6 keys preserved.

## 15. Protected Assets Status
- **Status:** `PASS`
- `data/`, `artifacts/models/petrotwin-m4-v1/`, `reports/t30/`, `reports/t31/`, `reports/t32/`, `reports/t32b/`, `reports/t34/`, `reports/t35/` are 100% unmodified (`git status --porcelain` empty); `auto_retrain_on_new_data: false` preserved.

## 16. Remaining Blockers (Why Staging Is Blocked Locally)
1. **Live MySQL Migration 005 Execution (`BLOCKED`):** No local MySQL/Docker instance or staging DB credentials.
2. **Live GitHub Actions Execution (`BLOCKED`):** No GitHub Actions runner/secrets access (`PETROTWIN_DB_*`, `PETROTWIN_DISPATCH_TOKEN`) to trigger live `workflow_dispatch` / `repository_dispatch`.
3. **Interactive Browser Visual QA (`BLOCKED`):** No browser binary/Playwright available locally in single-agent mode.

## 17. Recommended Next Steps for Staging Unblock
1. Review & approve commit/push of `son-branch` changes.
2. Execute `001`–`005` migrations on a staging MySQL/TiDB instance and capture before/after row-count & schema proof.
3. Configure GitHub repository variables/secrets per Section 10 checklist and run a staging `workflow_dispatch` on `petrotwin-update.yml`.
4. Open Streamlit (`http://127.0.0.1:8501`) in a desktop & mobile-width browser against the Python `3.13.15` FastAPI backend to verify visual layout across all 4 products (including the E10 fallback warning banner).
