# T40 — MLOps Workflow, Versioning, Event-Driven Trigger & Controlled Retrain Policy

## 1. Task Information

| Field | Value |
|---|---|
| Task | T40 (Phase 5 · MLOps) |
| Owner | M5 — Nguyễn Văn Sơn |
| Collaborators | M1, M2, M4 |
| Dependency | T35 (`petrotwin-m4-v1` model package) |
| Config | `configs/mlops.yaml` |
| Implementation | `src/petrotwin/monitoring/mlops.py`, `src/petrotwin/monitoring/trigger_cli.py` |

---

## 2. End-to-End MLOps Architecture

```mermaid
flowchart LR
    T14["T14 Scheduled/Event Collector\n(Brent, USD/VND, Comeco)"] --> DET{"MarketChangeTrigger\nBrent or USD/VND changed?"}
    DET -- "No (unchanged)" --> SKIP["Skip forecast\n(avoid redundant run)"]
    DET -- "Yes (Brent / FX / Both)" --> LOAD["ModelPackageRegistry\nLoad verified active package\n(SHA-256 + roundtrip check)"]
    LOAD --> INF["Unified Inference\nPrice + BOG Prob + BOG Scenario + SHAP/XAI"]
    INF --> LOG["T41 forecast_log\nPersist intra-period snapshot"]
    LOG --> API["T44 FastAPI Backend"]
    API --> DASH["T46 Streamlit Dashboard"]

    ACT["Official Price Published\n(Comeco / MOIT)"] --> REC["T41 Auto-Reconciler\nMatch actuals -> MAE / RMSE"]
    REC --> GATE{"RetrainPolicyEvaluator\nN>=4 periods OR\nMAE/RMSE > threshold?"}
    GATE -- "No" --> KEEP["Keep active model version\n(No auto-retrain)"]
    GATE -- "Yes" --> REVIEW["Human Review & Approval\n(M3/M4/M5)"]
    REVIEW --> BUILD["Rebuild T35 Package\nVerify roundtrip & promote"]
    BUILD --> LOAD
```

---

## 3. Model & Data Version Management

1. **Deterministic Package Build (from T35):**
   - Binary `.joblib` files are excluded from Git.
   - Any environment reproduces `artifacts/models/petrotwin-m4-v1` deterministically via:
     ```bash
     python -m petrotwin.models.packaging.builder --config configs/model_package.yaml
     ```
2. **Active Pointer & Registry (`artifacts/models/registry.json`):**
   - `ModelPackageRegistry.register_and_promote()` verifies `manifest.json` exists, computes its SHA-256 digest, checks `roundtrip_verified == true`, promotes it to `active`, and preserves the prior active entry in `previous`.
   - Every forecast logged in `forecast_log` records `package_id`, `package_version`, `model_version`, `model_role`, and `dataset_run_id` for full traceability.
3. **Rollback Procedure:**
   - If a newly promoted package fails health checks, produces invalid outputs, or degrades live MAE/RMSE, run:
     ```python
     from petrotwin.monitoring.mlops import ModelPackageRegistry
     registry = ModelPackageRegistry("artifacts/models/registry.json")
     registry.rollback(reason="live_error_regression")
     ```
   - Rollback atomically swaps `active` back to `previous` (verified on disk before swap) and appends an audit record to `history`.

---

## 4. Event-Driven Forecast Trigger (T14 Integration)

- **Trigger Rule:** Whenever T14 (`petrotwin-update.yml` / `petrotwin.collectors.runner`) runs:
  - `MarketChangeTrigger` inspects `changed_sources` (or fingerprints of the latest valid Brent & USD/VND rows).
  - **Trigger forecast** if `brent` changed, `fx` (USD/VND) changed, or both changed.
  - **Skip forecast** if neither changed (`reason="unchanged_brent_and_fx_skipped"`), preventing duplicate forecast rows in `forecast_log`.
- **CLI Hook:**
  ```bash
  python -m petrotwin.monitoring.trigger_cli --changed-sources brent fx
  ```
  - Exit code `0` on both successful forecast trigger and clean no-op skip; non-zero on error.

---

## 5. Controlled Retrain Policy (Anti-Thrashing Guardrail)

| Rule | Configuration (`configs/mlops.yaml`) | Rationale |
|---|---|---|
| Auto-retrain on every new raw data arrival | **`auto_retrain_on_new_data: false`** (hard-enforced in code) | Prevents model instability, unverified drift, and leakage from intra-period noise. |
| Periodic cadence trigger | `min_official_periods_between_retrains: 4` | Only consider retraining after at least 4 newly published official domestic adjustment periods. |
| Error-based trigger | `mae_threshold_vnd: 450.0`, `rmse_threshold_vnd: 600.0` (requiring `>= 8` reconciled records) | Alerts team if live out-of-sample error materially exceeds the T32 benchmark (352.19 VND/liter expanding MAE). |
| Promotion gate | `require_human_approval: true` | M3/M4/M5 must inspect walk-forward metrics and round-trip verification before promoting a new package version. |

---

## 6. Environment, Logging & Failure Handling

- **Environment:** Python >= 3.11 (3.13.15 for `petrotwin-m4-v1`), dependencies in `pyproject.toml` (`pip install -e ".[models,api,mysql,dev]"`), official UI in `frontend/` (Next.js), secrets in `.env` only.
- **Logging:** Structured logs written to stdout and `artifacts/monitoring/mlops.log`.
- **Failure Handling:**
  - If `primary` model (`sarimax_tuned`) cannot produce a forecast for a product, T35 records fallback behavior; API surfaces `model_role` and `fallback_used` transparently.
  - If market inputs fail validation (non-positive Brent/FX, missing required columns, or forbidden target columns), inference raises a controlled `422` validation error without corrupting `forecast_log`.
