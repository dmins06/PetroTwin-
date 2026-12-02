# T42 — Independent Metric Reconciliation Report

## 1. Task Information

| Field | Value |
|---|---|
| Task | T42 (Phase 5 · Independent Metric Reconciliation) |
| Owner | M5 — Nguyễn Văn Sơn |
| Collaborators | M3, M4 |
| Dependencies | T24, T32, T32b |
| Script | `src/petrotwin/evaluation/independent_reconciliation.py` |
| Generated Artifacts | `reports/t42/reconciliation_summary.json`, `reports/t42/price_metrics_reconciliation.csv`, `reports/t42/bog_metrics_reconciliation.csv` |

---

## 2. Audit Methodology

M5 independently recomputed all pooled regression and BOG probability metrics directly from M3/M4's saved out-of-fold (OOF) prediction files using standalone NumPy formulas (without invoking M3's `compute_regression_metrics` or `compute_bog_metrics`):

1. **Denominator verification:** Checked `total_n`, `valid_n`, `null_label_count`, zero-actual exclusion for MAPE, and `directional_valid_n`.
2. **Horizon & Cutoff verification:** Verified all predictions use `horizon == 1`, strictly satisfy `forecast_origin_local < effective_at_local` (no look-ahead leakage), and respect the locked final test cutoff (`effective_at_local < 2026-01-01`).
3. **Tolerance check:** Compared recomputed MAE, RMSE, MAPE, Directional Accuracy, Accuracy, Brier Score, and Log-loss against `reports/t32/metrics_pooled.csv` and `reports/t32b/metrics_pooled.csv` at tolerance `1e-4`.

---

## 3. Reconciliation Results

### 3.1 Integrity Checks

| Check | Result | Evidence |
|---|---|---|
| Total OOF rows checked (T32) | 6,192 | `reports/t32/comparison_oof_predictions.csv` |
| Unique horizons | `[1]` (**PASS**) | All predictions are 1-step-ahead |
| Locked test cutoff (`< 2026-01-01`) | **0 violations (PASS)** | Max `effective_at_local = 2025-12-31 15:00:00+07:00` |
| Origin causality (`origin < effective_at`) | **0 violations (PASS)** | Zero look-ahead violations |

### 3.2 Price Forecasting Metrics (T32 Pooled — 24 / 24 MATCH)

| Scope | Mode | Model | Valid N | Reported MAE | Recomputed MAE | Diff | Reported RMSE | Recomputed RMSE | Status |
|---|---|---|---:|---:|---:|---:|---:|---:|---|
| `excluding_fuel_oil` | expanding | `sarimax_tuned` (Primary) | 515 | 352.1886 | 352.1886 | 0.0 | 459.3327 | 459.3327 | **MATCH** |
| `excluding_fuel_oil` | expanding | `xgboost_tuned` (Backup) | 515 | 357.2225 | 357.2225 | 0.0 | 471.2153 | 471.2153 | **MATCH** |
| `excluding_fuel_oil` | expanding | `naive_persistence` (Baseline) | 515 | 370.7184 | 370.7184 | 0.0 | 489.1006 | 489.1006 | **MATCH** |
| `excluding_fuel_oil` | rolling | `sarimax_tuned` (Primary) | 515 | 363.9011 | 363.9011 | 0.0 | 490.6231 | 490.6231 | **MATCH** |
| `excluding_fuel_oil` | rolling | `xgboost_tuned` (Backup) | 515 | 397.8610 | 397.8610 | 0.0 | 519.8497 | 519.8497 | **MATCH** |
| `excluding_fuel_oil` | rolling | `naive_persistence` (Baseline) | 515 | 374.5825 | 374.5825 | 0.0 | 510.1637 | 510.1637 | **MATCH** |

Full 24-row reconciliation (covering `excluding_fuel_oil` and `t25_compatible` scopes across all 6 models and both modes) is saved in `reports/t42/price_metrics_reconciliation.csv`. Maximum absolute difference across MAE, RMSE, and MAPE is **`0.0`**.

### 3.3 BOG Probability Metrics (T32b Pooled — 6 / 6 MATCH)

| Scope | Mode | Model | Total N | Valid N | Reported Brier | Recomputed Brier | Reported Log-loss | Recomputed Log-loss | Status |
|---|---|---|---:|---:|---:|---:|---:|---:|---|
| `official` | expanding | `bog_logistic_regression` | 516 | 275 | 0.0000 | 0.0000 | 0.0028 | 0.0028 | **MATCH** |
| `official` | rolling | `bog_logistic_regression` | 516 | 275 | 0.0011 | 0.0011 | 0.0066 | 0.0066 | **MATCH** |
| `supplementary_historical` | historical_expanding | `bog_logistic_regression` | 380 | 141 | 0.1638 | 0.1638 | 0.6996 | 0.6996 | **MATCH** |

Full 6-row reconciliation is saved in `reports/t42/bog_metrics_reconciliation.csv`. Maximum absolute difference across Accuracy, Brier Score, and Log-loss is **`0.0`**.

---

## 4. Key Audit Notes & Limitations for Downstream Reporting

1. **Zero Discrepancies:** All 24 price metric rows and 6 BOG metric rows match to 4 decimal places (`max_diff = 0.0`).
2. **BOG Single-Class Caveat:** In the `official` 2024–2025 validation window, all 275 labeled observations are `NO_SPEND` (`spend_support = 0`, `unknown_support = 241`). Therefore, BOG probability remains **provisional** and must be presented with calibration disclaimers on the API and Dashboard.
3. **Final Test Lock:** Independent 2026 final test remains locked and untouched.

## 5. How to Reproduce

```bash
PYTHONPATH=src python -m petrotwin.evaluation.independent_reconciliation
```
