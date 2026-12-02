
# T32 - Model Evaluation and Selection

## 1. Objective

Compare baseline, default, and tuned forecasting models
under identical chronological validation conditions.

Select a primary forecasting model and propose a backup
model for subsequent explainability and packaging tasks.

## 2. Evaluation inputs

- Dataset run ID: 28b22922e761cb08a8d8
- T30 comparison predictions: 4128 rows
- T31 selected predictions: 2064 rows
- Total predictions: 6192 rows
- Model variants: 6
- Validation observations per model and mode: 516
- Forecast horizon: one adjustment event

The module reuses existing out-of-fold predictions
without retraining models.

## 3. Evaluation protocol

Follow T21 validation strategy and T24 metric specification.

- Primary validation: expanding window.
- Supplementary validation: rolling window.
- Rolling lookback: 730 days.
- Four chronological folds per mode.
- Primary metric: pooled MAE.
- Secondary metrics: RMSE, MAPE, directional accuracy.
- Include fallback predictions in evaluation.
- Verify identical evaluation keys and reference prices.
- Verify source dataset snapshot hashes.
- Keep Final Test 2026 locked.

Primary metric scope excludes fuel_oil_35s because its
measurement unit remains unverified.

The T25-compatible scope retains all observations.

## 4. Evaluation results

| Model | Expanding MAE | Expanding RMSE | Rolling MAE |
|---|---:|---:|---:|
| XGBoost Tuned | 349.0428 | 466.2050 | 397.4589 |
| SARIMAX Tuned | 352.1885 | 459.3326 | 363.9010 |
| SARIMAX Default | 362.2888 | 474.2056 | 371.5776 |
| Naive Persistence | 370.7184 | 489.1006 | 374.5825 |
| Seasonal Naive | 374.2913 | 497.9215 | 378.1553 |
| XGBoost Default | 380.3091 | 500.5398 | 411.6674 |

Unit: VND/liter.

Primary metric scope: excluding_fuel_oil.

Each model and validation mode contains 515 evaluated
observations under the primary metric scope.

## 5. Model selection

### Primary model

- Model: XGBoost Tuned
- Version: xgboost-t31-tuned-v1
- Expanding MAE: 349.0428
- Expanding RMSE: 466.2050
- Rolling MAE: 397.4589
- Rolling RMSE: 527.2831
- Expanding improvement over baseline: 5.85%
- Rolling improvement over baseline: -6.11%

XGBoost Tuned achieves the lowest pooled MAE under
the primary expanding-window validation strategy.

However, its rolling-window MAE is worse than the
naive persistence baseline.

### Backup model

- Model: SARIMAX Tuned
- Version: sarimax-t31-tuned-v1
- Expanding MAE: 352.1885
- Expanding RMSE: 459.3326
- Rolling MAE: 363.9010
- Rolling RMSE: 490.6231
- Expanding improvement over baseline: 5.00%
- Rolling improvement over baseline: 2.85%

SARIMAX Tuned outperforms the baseline in both
validation modes and achieves lower RMSE than
XGBoost Tuned in both modes.

### Operational fallback

Naive Persistence is proposed as the operational
fallback when model inference is unavailable.

The backup and fallback policies require team review.

## 6. Interpretation

The expanding-window MAE difference between the
two tuned models is only 3.1457 VND/liter.

XGBoost Tuned ranks first according to the primary
selection metric.

SARIMAX Tuned demonstrates better observed robustness
across the two validation modes.

The difference in MAE does not establish statistical
significance or independent generalization performance.

## 7. Error analysis

The evaluation module exports:

- Mean signed error.
- Median absolute error.
- 90th percentile absolute error.
- Maximum absolute error.
- Overprediction and underprediction counts.
- Fallback counts and metrics.
- Per-product and per-fold metrics.
- Mean and standard deviation across folds.

Detailed results are available in reports/t32.

## 8. Deliverables

- configs/model_selection.yaml
- src/petrotwin/evaluation/model_selection.py
- tests/unit/test_model_selection.py
- reports/t32/comparison_oof_predictions.csv
- reports/t32/metrics_pooled.csv
- reports/t32/metrics_per_fold.csv
- reports/t32/metrics_per_product.csv
- reports/t32/metrics_summary.csv
- reports/t32/model_ranking.csv
- reports/t32/error_analysis.csv
- reports/t32/fallback_analysis.csv
- reports/t32/selection_decision.json
- reports/t32/metadata.json

## 9. Reproducibility

Run evaluation:

    python -m petrotwin.evaluation.model_selection

Run tests:

    python -m pytest tests/unit/test_model_selection.py -v

## 10. Validation evidence

- Model selection execution: PASS
- Comparable model variants: 6
- Comparable predictions per model: 1032
- Total predictions: 6192
- Required report files: 10
- Dataset snapshot verification: PASS
- Final Test 2026: locked

## 11. Limitations

- Selection uses development validation results.
- Rolling validation overlaps tuning periods.
- Historical market availability uses a prior-day proxy.
- Full point-in-time availability is not verified.
- T30 forecast origins are reconstructed.
- Fuel oil measurement unit remains unverified.
- No independent final test has been performed.
- Production readiness has not been established.
- Backup and tie-break policies are proposed.
- XGBoost rolling-window degradation requires review.

## 12. Handoff

Selection status: proposed_pending_review.

Use XGBoost Tuned as the proposed primary model
for subsequent SHAP explainability work.

Retain SARIMAX Tuned as the proposed backup model.

Do not unlock Final Test 2026 without authorization.


---

## Audit Remediation & Linux Verification Update

- **Linux-Reproduced Selection Outcome (`excluding_fuel_oil`, 515 validation obs)**:
  - **Rank 1 (`primary_model`)**: `sarimax_tuned` — Expanding MAE `352.1886` (`+5.00%` vs Naive Persistence `370.7184`), RMSE `459.3327`; Rolling MAE `363.9011` (`+2.85%` vs Naive `374.5825`, `rolling_worse_than_baseline = false`).
  - **Rank 2 (`backup_model`)**: `xgboost_tuned` — Expanding MAE `357.2225` (`+3.64%` vs Naive), RMSE `471.2153`; Rolling MAE `397.8610` (`-6.21%` vs Naive, `rolling_worse_than_baseline = true`).
  - **Operational Fallback**: `naive_persistence`.
- **Justification**: `sarimax_tuned` achieves both the lowest expanding-window MAE/RMSE and beats the naive baseline on rolling windows without degradation, while `xgboost_tuned` is preserved as backup and TreeSHAP explainability target.
- **OS-Independent Integrity**: `test_model_selection.py` (including SHA-256 metadata integrity checks) passes on Linux without weakening assertions. `final_test` (2026) remains locked.
