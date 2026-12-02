# T47 — End-to-End Verification Record & Operational Runbook

## 1. Task Information

| Field | Value |
|---|---|
| Task | T47 (Phase 5 · End-to-End Verification & Handover) |
| Owner | M5 — Nguyễn Văn Sơn |
| Collaborators | M1, M2, M3, M4 |
| Dependencies | T14, T42, T46 |
| Test Suites | `tests/unit/test_phase5_mlops_monitoring.py`, `tests/integration/test_phase5_e2e.py` |

---

## 2. End-to-End Flow Verified

```text
T14 Market Data (Brent / USD-VND / Official Fuel Prices)
  └─> T40 MarketChangeTrigger (triggers only on Brent/FX change; skips if unchanged)
        └─> T35 Verified Model Package (petrotwin-m4-v1: SARIMAX primary, XGBoost backup, BOG prob/scenario, TreeSHAP)
              └─> T41 ForecastLogStore (persists continuous intra-period snapshot + auto-reconciles actuals -> MAE/RMSE)
                    └─> T42 Independent Metric Audit (24/24 price + 6/6 BOG MATCH, 0.0 max diff)
                          └─> T44 FastAPI Backend (/health, /status, /api/v1/forecast, /history, /monitoring/metrics)
                                └─> T46 Streamlit Dashboard (Time-series, 2 BOG scenarios + prob, 6-factor XAI, MAE/RMSE)
```

---

## 3. Step-by-Step Operational Runbook

### 3.1 Environment Setup

```powershell
git checkout son-branch
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e ".[models,api,dashboard,dev]"
```

### 3.2 Build Verified T35 Model Package (One-Time Local Step)

Binary `.joblib` artifacts are excluded from Git. Rebuild deterministically:

```powershell
python -m petrotwin.models.packaging.builder --config configs/model_package.yaml
```

Expected output: `T35 MODEL PACKAGE BUILD PASS` with 8 files under `artifacts/models/petrotwin-m4-v1/`.

### 3.3 Run Independent Metric Reconciliation (T42)

```powershell
python -m petrotwin.evaluation.independent_reconciliation
```

Expected output: `"overall_status": "PASS"` (`reports/t42/reconciliation_summary.json`).

### 3.4 Run Event-Driven Trigger Hook (T40 / T14 Integration)

```powershell
# Evaluate whether Brent or USD/VND changed and trigger forecast + log if changed:
python -m petrotwin.monitoring.trigger_cli --reconcile

# Dry-run check only (no side effects):
python -m petrotwin.monitoring.trigger_cli --dry-run
```

### 3.5 Start FastAPI Backend (T44)

```powershell
uvicorn backend.app.main:app --host 127.0.0.1 --port 8000
```

- Interactive Swagger UI: `http://127.0.0.1:8000/docs`
- Health check: `http://127.0.0.1:8000/health`

### 3.6 Start Streamlit Dashboard (T46)

In a second terminal (with `.venv` activated):

```powershell
streamlit run dashboard/app.py --server.port 8501
```

Open `http://localhost:8501` in your browser.

---

## 4. Troubleshooting Guide

| Symptom | Root Cause | Resolution |
|---|---|---|
| `GET /health` returns `"status": "degraded"` and `"package_loaded": false` | `artifacts/models/petrotwin-m4-v1/` has not been built locally yet. | Run `python -m petrotwin.models.packaging.builder`. |
| Dashboard shows connection error | FastAPI backend is not running or bound to a different port. | Start `uvicorn backend.app.main:app --port 8000` and confirm URL in sidebar. |
| `POST /api/v1/forecast` returns `422` | Invalid input (e.g. `brent_usd_per_barrel <= 0` or forbidden target field). | Supply positive numeric Brent/FX values and valid `product_ids`. |
| Live MAE/RMSE shows "Chờ giá thực tế" | Logged forecasts have not yet been matched to a newly published official MOIT price. | Click **Đối soát với giá điều hành mới nhất** in sidebar or `POST /api/v1/monitoring/reconcile` once new official prices are ingested. |
| Model degradation after promoting a new version | Newly built package performs worse than baseline. | Execute `ModelPackageRegistry("artifacts/models/registry.json").rollback(reason="...")` and restart FastAPI. |

---

## 5. Demo Script (For Team Acceptance)

1. Open `/health` and `/status` in Swagger UI (`http://127.0.0.1:8000/docs`) to show `petrotwin-m4-v1` loaded, freshness indicators, and `auto_retrain_allowed: false`.
2. Open Streamlit (`http://localhost:8501`), select **Xăng RON 95-III**, adjust Brent or USD/VND in the sidebar, and click **🚀 Tạo dự báo ngay**.
3. Walk through all 4 areas:
   - **Area 2:** Compare Scenario 1 (No BOG) vs Scenario 2 (With BOG), delta, and `P(SPEND)` bar (highlighting the provisional caveat).
   - **Area 1:** Inspect the time-series chart combining actual MOIT prices, continuous intra-period forecasts, and Brent/USD-VND movements.
   - **Area 3:** Expand the 6 XAI explanation cards and TreeSHAP group contribution chart (highlighting non-causal interpretation).
   - **Area 4:** Show `forecast_log` persistence and the T42 independent reconciliation tab (`24/24 MATCH`, `0.0` diff).
