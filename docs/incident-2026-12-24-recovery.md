# PetroTwin Incident Recovery Report — 2026-12-24

**Branch:** `fix/pipeline-recovery`
**Incident Date:** 2026-12-24
**Temporary Mitigation Status:** Production restored by rolling back `dataset_current_pointer` to `d9e38dd3480ce075d21b`.
**Preserved Failed Datasets:** `49483a1b051a33df3499`, `6699b0c4cfb765298ece` (retained untouched for audit/backfill).

---

## 1. Root Cause Analysis (RCA)

The 24/12/2026 production outage was caused by a **chain of four interacting defects**:

1. **Algolab FX Collector (`src/petrotwin/collectors/fx.py`) — Primary Trigger**
   - Algolab updated its Vietnamese number formatting to use a dot thousands separator (`25.719` instead of `25,719`) both in the JSON-LD `Dataset.description` and on the visible page (`25.719 -3 -0,01% 23/12/2026`).
   - `_parse_algolab_html()` only checked `{rate:,}` (`25,719`) and `{rate}` (`25719`) against the visible text, causing `display_rate` to be `None` and raising:
     `FXSourceSchemaError: Algolab Dataset values do not match the visible page`.
   - Live reproduction confirmed this exact error on `2026-12-24T16:11:33Z`.

2. **COMECO Collector (`src/petrotwin/collectors/comeco.py`) — Fragile Single-Heading Anchor**
   - On live probe `2026-12-24`, COMECO returned HTTP 200 and parsed cleanly (`2026-12-24 15:00`, all 4 target products).
   - However, `_parse_comeco_html()` previously relied solely on `soup.find(string=re.compile(r"Giá\s+bán\s+lẻ\s+xăng\s+dầu", re.I))`. If the heading text was split across child tags or renamed (or during a transient/challenge HTML response), it failed immediately with:
     `ValueError: Could not find 'Giá bán lẻ xăng dầu' section header in COMECO page.`

3. **Data Pipeline & Loader (`src/petrotwin/data/pipeline.py`, `src/petrotwin/data/mysql_loader.py`) — Critical Amplification Bug**
   - Because `configs/collectors.yaml` had `fx.optional: true`, when FX became stale (`age_days > max_age_days`), `pipeline.py` executed:
     ```python
     market_input = brent + ([] if fx_is_stale else fx)
     ```
     This **silently dropped ALL 2,436 historical USD/VND observations** from `market_observation.csv` and `fuel_market_panel.csv`!
   - `mysql_loader.py` accepted `validated_with_optional_source_stale` and `validated_with_optional_source_missing` without verifying that `algolab_sbv_central_rate` / observed `usd_vnd_sbv_reference` rows or all 4 target fuel products were present. As a result, it advanced `dataset_current_pointer` to a dataset with **zero USD/VND rows**.

4. **Backend Health Check Coupling (`backend/app/service.py`, `backend/app/main.py`) — Outage Multiplier**
   - `GET /health` called `self.get_freshness()` unguarded.
   - `_fetch_tidb_latest_market_observations()` raised `RuntimeError("missing required Brent or USD/VND observations")`.
   - FastAPI's global `RuntimeError` handler converted this into **HTTP 503 SERVICE_UNAVAILABLE**, causing Render's health check (`/health`) to fail deployment and Vercel frontend to lose API connectivity.
   - T40 Forecast failed due to missing `usd_vnd_sbv_reference`, while T41 Reconciliation continued working independently because it only depends on domestic fuel observations and `forecast_log`.

---

## 2. Conclusion on `son-branch` Merge (`83fb9fd`)

**Evidence-based A/B Verification (`git diff 490ad57..83fb9fd`):**
- Zero lines changed in:
  - `src/petrotwin/collectors/fx.py`
  - `src/petrotwin/collectors/comeco.py`
  - `src/petrotwin/collectors/brent.py`
  - `src/petrotwin/collectors/runner.py`
  - `src/petrotwin/collectors/change_detector.py`
  - `src/petrotwin/data/`
  - `src/petrotwin/db/`
  - `backend/`
  - `configs/`
  - `.github/`
  - `render.yaml`
- The only Python file added in `83fb9fd` is `src/petrotwin/collectors/fx_google_finance.py` (with `tests/unit/test_fx_google_finance_collector.py`). Repository-wide grep confirms it is **never imported or invoked** anywhere in collectors, pipeline, backend, or workflows.
- All other changes in `83fb9fd` are strictly under `frontend/` (Liquid Glass UI).

**Verdict:** `son-branch` (`83fb9fd`) had **ZERO direct or indirect impact** on the 24/12/2026 production incident. It must **NOT** be reverted.

---

## 3. Incident Timeline

| Time / Event | Detail |
|---|---|
| Pre-incident | Active dataset `d9e38dd3480ce075d21b` (Brent latest `2026-12-15`, USD/VND latest `2026-12-11`). |
| 2026-12-24 | Algolab displays rate with dot thousands separator (`25.719`); `fx.py` raises `FXSourceSchemaError`. |
| 2026-12-24 | Workflows #64, #65, #66 fail; failed datasets `49483a1b051a33df3499` and `6699b0c4cfb765298ece` produced missing USD/VND. |
| 2026-12-24 | `dataset_current_pointer` moved to USD/VND-less dataset → `/health` HTTP 503 → Render deploy fails → Vercel frontend loses API. |
| Recovery (temp) | `dataset_current_pointer` rolled back to `d9e38dd3480ce075d21b`; Render API recovered. |
| Fix (`fix/pipeline-recovery`) | Collectors fixed, pipeline Last Known Good preserved, Data Quality Gate enforced, `/live` `/health` `/ready` separated, regression tests added. |

---

## 4. Pipeline Architecture: Before vs After

### Before
```text
Algolab FX (dot sep) -> FAIL -> stale (>7d) -> pipeline drops ALL FX rows (market_input = brent + [])
  -> mysql_loader accepts missing FX & missing target products -> dataset_current_pointer updated
  -> GET /health calls get_freshness() unguarded -> RuntimeError -> HTTP 503 -> Render deploy fails
```

### After
```text
Algolab FX (supports 25,719 / 25.719 / 25719 + strict visible-page match)
COMECO (split inline heading + 'Giá điều chỉnh từ ...' banner fallback + strict 4-product check)
  -> pipeline preserves Last Known Good FX rows even when stale (market_input = brent + fx) with explicit stale warning
  -> mysql_loader Data Quality Gate REQUIRES:
       - eia_fred + observed brent_dated_usd_bbl rows
       - algolab_sbv_central_rate + observed usd_vnd_sbv_reference rows
       - all 4 target fuel products (E10 RON95-III, E5 RON92-II, DO 0,001S-V, DO 0,05S-II)
       - SHA-256, schema, temporal leakage & reconciliation checks
     -> fails closed before touching dataset_current_pointer
  -> FastAPI endpoints separated:
       - GET /live   : process liveness only (HTTP 200, no DB/freshness call)
       - GET /health : diagnostics + dependency status (HTTP 200 with status="degraded" on freshness error)
       - GET /ready  : strict readiness (model + DB + Brent & USD/VND present; HTTP 503 if not ready)
```

---

## 5. Files Changed

- `src/petrotwin/collectors/fx.py` — Accept Vietnamese dot thousands separator (`25.719`) when confirming JSON-LD Dataset values against visible page text; strict consistency check preserved.
- `src/petrotwin/collectors/comeco.py` — Handle empty HTML explicitly, match heading split across inline tags, and fall back to `"Giá điều chỉnh từ ..."` banner anchor while keeping strict date/time/4-product validation.
- `src/petrotwin/data/pipeline.py` — Preserve valid historical USD/VND rows (Last Known Good) when `fx_is_stale` is `True`, keeping original provenance and explicit `optional_sources_stale` warnings.
- `src/petrotwin/data/mysql_loader.py` — Enforce Data Quality Gate requiring `algolab_sbv_central_rate`, observed `brent_dated_usd_bbl` & `usd_vnd_sbv_reference` rows, and all 4 required target fuel products before advancing `dataset_current_pointer`.
- `backend/app/schemas.py` — Add `LiveResponse` and backward-compatible `freshness_error` & `dependencies` fields on `HealthResponse`.
- `backend/app/service.py` — Add `get_liveness()`, make `get_health()` degrade gracefully on freshness/DB errors instead of crashing with HTTP 503, and make `get_readiness()` verify required market observations in TiDB mode.
- `backend/app/main.py` — Add `GET /live` endpoint.
- `tests/unit/test_fx_collector.py` — Add regression tests for `25.719` dot separator and strict visible-page mismatch rejection.
- `tests/unit/test_comeco_collector.py` — Add regression tests for split-tag heading and renamed header banner fallback.
- `tests/unit/test_pipeline_t14.py` — Verify stale optional FX preserves Last Known Good rows (`market_observation_rows == 2`) with stale status.
- `tests/unit/test_mysql_loader.py` — Align synthetic fixture with 4 target products; add regression tests verifying missing FX source, missing observed FX rows, and missing target products are rejected.
- `tests/unit/test_deployment_and_frontend_contract.py` — Add failure-mode tests for `/live`, `/health`, `/ready` under TiDB disconnect, missing USD/VND, stale data, and unloaded model package.
- `tests/integration/test_pipeline_integration.py` — Align 4 legacy integration tests with Last Known Good FX preservation and Data Quality Gate requirements.
- `docs/incident-2026-12-24-recovery.md` — This recovery report.

**Untouched (by design):**
- `frontend/` (Liquid Glass UI, animations, API contract preserved)
- `src/petrotwin/collectors/brent.py` (working correctly)
- `artifacts/` & model packages (Champion model unchanged, no retraining)
- `.github/workflows/*.yml` (remain paused/disabled pending approval)
- Production TiDB database and `data/raw/*.csv` (no writes performed without approval)

---

## 6. Historical Data Backfill & Candidate Dataset (Isolated Local Staging)

Executed in an isolated staging workspace (`PETROTWIN_USE_SQLITE=1`, no production TiDB writes, no tracked `data/raw/*.csv` mutated):

### Brent Crude Oil (`DCOILBRENTEU` — FRED)
- **Previous latest:** `2026-12-15` (2,170 rows)
- **Recovered (+5 weekday observations → 2,175 rows, latest `2026-12-22`):**
  - `2026-12-16`: `85.39`
  - `2026-12-17`: `92.59`
  - `2026-12-18`: `90.39`
  - `2026-12-21`: `92.01`
  - `2026-12-22`: `93.05`
- **Not yet published by FRED:** `2026-12-23`, `2026-12-24`.

### USD/VND SBV Central Reference Rate (Algolab UDF API)
- **Previous latest:** `2026-12-11` (2,436 rows)
- **Recovered (+7 weekday observations → 2,443 rows, latest `2026-12-23`):**
  - `2026-12-14`: `25,704`
  - `2026-12-15`: `25,701`
  - `2026-12-16`: `25,707`
  - `2026-12-17`: `25,717`
  - `2026-12-21`: `25,720`
  - `2026-12-22`: `25,722`
  - `2026-12-23`: `25,719`
- **Unrecoverable / absent from Algolab (NOT interpolated):** `2026-12-18`, `2026-12-24`.

### COMECO Retail Fuel Prices
- **Latest live announcement:** `2026-12-24 15:00` (+4 rows, all 4 target products valid):
  - `Dầu DO 0,001S-V`: `24,450 đ`
  - `Dầu DO 0,05S-II`: `22,350 đ`
  - `Xăng E10 RON 95-III`: `18,630 đ`
  - `Xăng E5 RON 92-II`: `17,900 đ`

### Verified Candidate Dataset
- **`run_id`:** `8664809fb37fa33b7463`
- **`publication_status`:** `validated_with_quarantine`
- **Data Quality Gate (`mysql_loader` offline preflight):** `Preflight OK` (5 sources, 565 verified manual annotations, 0 DB writes)
- **Outputs & SHA-256:**
  - `market_observation.csv`: `4,618` rows (`2ee11b5d277731c6942f5c0268bac5bef67fb384657b52807cdc23d93afc66b2`)
  - `fuel_price_observation.csv`: `1,418` rows (`3580451683fab8e42dbf7186e45dd002b5bb92b95d554f781985e1e053af178d`)
  - `fuel_market_panel.csv`: `1,418` rows (`c007dc7b6fa47edbeaf3fc90bc244998b1a3ccdca190270f437b0d0c5e5525df`)
  - `quarantine.csv`: `72` rows (`79810a489f95c620792ccac9b97b218a2f175bc02de3ade9b3f423470fcbdbcc`)

---

## 7. Final Validation & Test Results

| Verification | Environment / Command | Result |
|---|---|---|
| Python 3.13.15 + pinned Champion model deps (`shap==0.54.1`, `xgboost==3.4.1`, `scikit-learn==1.9.0`, `statsmodels==0.15.0`, `pandas==3.0.3`, `numpy==2.5.1`) | `.venv` via `uv` | **PASS** (93 packages) |
| Live Algolab FX & COMECO collectors | `fx._fetch_rate()`, `comeco._parse_comeco_html()` | **PASS** (`25719 @ 2026-12-23`, `4 products @ 2026-12-24 15:00`) |
| Full backend, API, TiDB, T40/T41, XAI, model package, collector, pipeline, loader & integration suite | `.venv/bin/pytest` (29 test modules) | **542 passed, 0 failed, 1 skipped** (70.6s) |
| `/live`, `/health`, `/ready` failure-mode tests (TiDB disconnect, missing USD/VND, stale data, unloaded model) | `tests/unit/test_deployment_and_frontend_contract.py` | **PASS** (all 7 tests) |
| Frontend `npm ci` + unit tests + TypeScript + Next.js production build | `cd frontend && npm ci && npm test && npm run typecheck && npm run build` | **PASS** (0 vulnerabilities, 16/16 Vitest passed, `tsc --noEmit` 0 errors, `next build` succeeded, Liquid Glass untouched) |
| Staging T40 Forecast + T41 Reconciliation E2E + Idempotency | `petrotwin.monitoring.trigger_cli --reconcile` (SQLite isolated) | **PASS** (Run 1: 4 forecasts `batch-338c6a150d25`, Run 2: skipped `t14_event_duplicate_snapshot_skipped`, 0 duplicates, `retrain_recommended=false`) |

---

## 8. Remaining Limitations & Blockers

1. **No code or build blockers remain.** All 542 backend/integration tests and 16/16 frontend tests + production build pass.
2. Dates `2026-12-18` and `2026-12-24` for SBV central USD/VND rate are absent from Algolab and remain absent (never interpolated).
3. `2026-12-23` and `2026-12-24` Brent observations are not yet published by FRED.
4. `render.yaml` keeps `healthCheckPath: /health` (returns HTTP 200 with `status: "degraded"` on freshness degradation instead of crashing container deployment). Monitoring should alert on `/health` (`status != "ok"`) and `/ready` (HTTP 503).
5. Production rollout (pushing `fix/pipeline-recovery`, merging to `main`, writing backfill to TiDB, and re-enabling GitHub Actions) is **paused pending explicit user approval**.

---

## 9. Production Rollout Checklist

- [ ] User reviews and approves diffs on `fix/pipeline-recovery`.
- [ ] Run full CI test suite (including `shap`-dependent API tests and frontend build).
- [ ] Commit and open PR from `fix/pipeline-recovery` to `main`.
- [ ] Run approved backfill (without `--dry-run`) in a staging/local pass first:
  1. `python -m petrotwin.collectors.brent --backfill --start-date 2026-12-15 --end-date 2026-12-24`
  2. `python -m petrotwin.collectors.fx --backfill --start-date 2026-12-11 --end-date 2026-12-24`
  3. `python -m petrotwin.collectors.comeco`
  4. `python -m petrotwin.data.pipeline --raw-dir data/raw`
  5. `python -m petrotwin.data.mysql_loader` (offline preflight — must print `Preflight OK`)
- [ ] After explicit approval, publish candidate dataset with `python -m petrotwin.data.mysql_loader --load`.
- [ ] Verify `/live` (200), `/health` (200, `status: "ok"`), `/ready` (200, `ready: true`).
- [ ] Re-enable GitHub Actions workflows (`petrotwin-detect.yml`, `petrotwin-update.yml`) one at a time and observe the first run.

---

## 10. Rollback Plan

If the new candidate dataset or deployment shows any anomaly:
1. Repoint `dataset_current_pointer` back to last known good run `d9e38dd3480ce075d21b` inside a transaction (`UPDATE dataset_current_pointer SET run_id = 'd9e38dd3480ce075d21b', updated_at_utc = UTC_TIMESTAMP(6) WHERE singleton_id = 1;`).
2. Keep failed run rows intact for forensic audit (never delete historical rows).
3. Disable `petrotwin-detect.yml` and `petrotwin-update.yml` until diagnosed.
4. Confirm Render `/health` and `/ready` return HTTP 200.

---

## 11. Suggested Conventional Commit Messages

- `fix(collectors): support Algolab dot separator and resilient COMECO anchors`
- `fix(pipeline): preserve Last Known Good FX rows and enforce loader quality gate`
- `feat(api): add /live endpoint and decouple /health from freshness errors`
- `test: add regression tests for 2026-12-24 incident and data quality gate`
- `docs(incident): add 2026-12-24 recovery report and rollout checklist`
