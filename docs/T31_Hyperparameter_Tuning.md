
# T31 - Hyperparameter Tuning

## 1. Objective

Optimize SARIMAX and XGBoost hyperparameters using
chronological validation and MAE as the primary metric.

Reuse the forecasting implementations delivered in T30.

## 2. Dataset

- Dataset run ID: 28b22922e761cb08a8d8
- Development data: before 2026
- Validation periods: 2024H1 to 2025H2
- Final Test 2026: locked
- Forecast horizon: one adjustment event
- Random seed: 42

## 3. Tuning methodology

### SARIMAX

Bounded Grid Search over eight ARIMA orders,
including the original T30 configuration.

Seasonal order remains (0, 0, 0, 0).

### XGBoost

Optuna TPE optimization with 15 trials,
including the original T30 configuration.

Search parameters:

- n_estimators
- max_depth
- learning_rate
- min_child_weight
- subsample
- colsample_bytree
- reg_alpha
- reg_lambda

## 4. Validation protocol

- Four expanding-window folds for tuning.
- Four rolling-window folds for robustness checks.
- Fit preprocessing within each training fold.
- Walk-forward prediction with causal history updates.
- Include fallback predictions in evaluation.
- Require complete prediction coverage.
- Exclude fuel oil from optimization metrics
  because its measurement unit remains unverified.

## 5. Results

### Expanding Window

| Model | T30 MAE | T31 MAE | Improvement |
|---|---:|---:|---:|
| SARIMAX | 362.2888 | 352.1885 | 2.79% |
| XGBoost | 380.3091 | 349.0428 | 8.22% |

### Rolling Window

| Model | T30 MAE | T31 MAE | Improvement |
|---|---:|---:|---:|
| SARIMAX | 371.5776 | 363.9010 | 2.07% |
| XGBoost | 411.6674 | 397.4589 | 3.45% |

MAE unit: VND/liter.

Each model and validation mode contains 515
evaluated observations after excluding fuel oil.

## 6. Selected configurations

### SARIMAX

- Candidate: sarimax_grid_004
- Version: sarimax-t31-tuned-v1
- Order: (2, 1, 0)
- Seasonal order: (0, 0, 0, 0)

### XGBoost

- Candidate: xgboost_trial_011
- Version: xgboost-t31-tuned-v1
- n_estimators: 200
- max_depth: 3
- learning_rate: 0.05238389211546644
- min_child_weight: 7
- subsample: 0.7342183447506082
- colsample_bytree: 0.9788982386144682
- reg_alpha: 0.9961271210523057
- reg_lambda: 7.259309546783261

The complete configurations are stored in
reports/t31/sarimax_best.yaml and
reports/t31/xgboost_best.yaml.

## 7. Deliverables

- configs/tuning.yaml
- src/petrotwin/models/tuning/
- tests/unit/test_model_tuning.py
- reports/t31/trial_history.csv
- reports/t31/trial_fold_metrics.csv
- reports/t31/optuna_trials.csv
- reports/t31/best_models_summary.csv
- reports/t31/selected_oof_predictions.csv
- reports/t31/robustness_fold_metrics.csv
- reports/t31/sarimax_best.yaml
- reports/t31/xgboost_best.yaml
- reports/t31/metadata.json

## 8. Reproducibility

Install dependencies:

    python -m pip install -e ".[models,dev]"

Run smoke test:

    python -m petrotwin.models.tuning.search --smoke

Run full tuning:

    python -m petrotwin.models.tuning.search

Run tests:

    python -m pytest tests/unit/test_model_tuning.py -v

Observed software versions:

- Python 3.13.7
- Optuna 5.1.0
- XGBoost 3.4.1
- statsmodels 0.15.0
- scikit-learn 1.9.1

## 9. Validation evidence

- Smoke test: PASS
- Full tuning: PASS
- SARIMAX candidates completed: 8
- XGBoost trials completed: 15
- Selected OOF predictions: 2064
- Initial T31 tests: 22 passed
- Initial focused regression suite: 98 passed

## 10. Limitations

- Historical market availability uses a prior-day proxy.
- Full point-in-time availability is not verified.
- Tuning scores are not independent test scores.
- Rolling validation overlaps the tuning periods.
- Fuel oil measurement unit remains unverified.
- Fallback predictions are included in reported metrics.
- The search budget does not guarantee a global optimum.
- Final Test 2026 remains locked.
- Continuous production inference is not validated here.

## 11. Handoff to T32

XGBoost achieves the lowest expanding-window MAE.

SARIMAX achieves lower rolling-window MAE and
lower RMSE in both validation modes.

Final model selection is deferred to T32.


---

## Audit Remediation & Linux Verification Update

- **Train vs. Validation Overfitting Control**: Added explicit in-sample `train_mae`, `train_rmse`, `val_train_mae_gap`, and `overfit_ratio` metrics per fold (`reports/t31/trial_fold_metrics.csv`) and per candidate trial (`reports/t31/trial_history.csv`) for both `SARIMAXModel` and `XGBoostModel`, computed strictly on `fold.train_df` vs `fold.eval_df`.
- **Portable POSIX Paths & OS-Independent Hashing**: Normalized `best_config` paths in `reports/t31/metadata.json` to POSIX slashes (`/`) and updated `file_sha256` to normalize CRLF/LF on text files while preserving raw-byte hashing on binaries.
- **Cross-OS Reproducibility Finding**: Identified that XGBoost `hist` with `subsample < 1.0` and `colsample_bytree < 1.0` uses platform-specific C++ STL random distributions (Windows MSVC vs. Linux libstdc++). All T30–T35 benchmarks were regenerated consistently on Linux (Python 3.13, `xgboost 3.4.1`, `optuna 5.1.0`, `statsmodels 0.15.0`).
- **Final Test Lock**: `final_test` (2026) remained strictly excluded and untouched throughout tuning.
