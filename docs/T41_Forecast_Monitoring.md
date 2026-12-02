# T41 — Forecast Storage (`forecast_log`) & Monitoring Plan

## 1. Task Information

| Field | Value |
|---|---|
| Task | T41 (Phase 5 · Forecast Monitoring) |
| Owner | M5 — Nguyễn Văn Sơn |
| Collaborators | M2, M3, M4 |
| Dependencies | T24 (Metrics), T35 (Model Package), T40 (MLOps) |
| MySQL DDL | `database/mysql/004_forecast_monitoring.sql` |
| Python Store & Reconciler | `src/petrotwin/monitoring/forecast_log.py`, `src/petrotwin/monitoring/reconciler.py` |

---

## 2. `forecast_log` Schema (Continuous Intra-Period Forecasts)

Every time a forecast is generated between two official price adjustment periods (triggered by T14 Brent/USD-VND updates or via API), one immutable row per product is persisted to `forecast_log`:

| Column Group | Fields | Purpose |
|---|---|---|
| **Identity & Provenance** | `forecast_id`, `batch_id`, `forecasted_at_utc`, `target_effective_at_local`, `product_id`, `unit_code`, `horizon` | Unique trace of every intra-period forecast and target adjustment date. |
| **Model & Data Version** | `package_id`, `package_version`, `model_version`, `model_role`, `dataset_run_id`, `trigger_source` | Exact version lineage for audit & rollback. |
| **Input Snapshot** | `brent_usd_per_barrel`, `brent_observation_date`, `usd_vnd_rate`, `fx_observation_date`, `latest_domestic_price` | Reconstructs the exact market state used at forecast time (prevents look-ahead bias). |
| **2 Scenarios & BOG** | `scenario_no_bog`, `scenario_with_bog`, `assumed_bog_amount`, `scenario_delta`, `bog_probability`, `bog_predicted_label` | Stores Scenario 1 (No BOG), Scenario 2 (With BOG), delta, and estimated `P(SPEND)`. |
| **XAI Payload** | `explanation_json` | Serialized non-causal TreeSHAP + 6-question explanation snapshot for the Dashboard. |
| **Actual Reconciliation** | `actual_price`, `actual_effective_at_local`, `abs_error`, `squared_error`, `pct_error`, `reconciled_at_utc`, `status` | Populated automatically once the official MOIT price is published (`pending_actual` → `reconciled`). |

---

## 3. Automatic Actual-vs-Forecast Reconciliation

- `reconcile_forecasts_with_actuals()` loads newly published official prices from `data/processed/` (matching `product_id` and `effective_at_local` within a configurable window, default `±48h`).
- **Strict No-Leakage / No-Fabrication Rule:** Forecasts without a published official price stay `pending_actual` and are **strictly excluded** from MAE, RMSE, MAPE, and Directional Accuracy calculations.
- Each reconciliation run logs summary metrics (`mae`, `rmse`, `mape`, `directional_accuracy`, `retrain_recommended`) to `forecast_reconciliation_run`.

---

## 4. Monitoring Signals (Freshness, Drift & Alerts)

| Signal | Threshold (`configs/mlops.yaml`) | Alert Code |
|---|---|---|
| Brent data freshness | `age_days > 5` | `STALE_BRENT_DATA` |
| USD/VND data freshness | `age_days > 5` | `STALE_FX_DATA` |
| Domestic fuel price freshness | `age_days > 14` | `STALE_DOMESTIC_DATA` |
| Error drift (MAE / RMSE) | `MAE > 450 VND/L` or `RMSE > 600 VND/L` (`valid_n >= 8`) | `RETRAIN_RECOMMENDED` |
| Pending actuals | `reconciled == 0` and `pending_actual > 0` | `AWAITING_ACTUALS` |
