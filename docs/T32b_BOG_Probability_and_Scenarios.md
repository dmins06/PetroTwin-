
# T32b - BOG Probability Modeling and Price Scenarios

## 1. Objective

T32b implements a provisional probability model for spending from the
Vietnamese petroleum price stabilization fund (BOG), together with
illustrative price scenarios under alternative BOG spending assumptions.

The implementation extends the PetroTwin forecasting pipeline and
reuses the validation strategy, feature engineering, evaluation metrics,
and selected price forecasting model from previous tasks.

Dependencies:

- T20: Time-series problem specification.
- T21: Time-series validation strategy.
- T22: Feature engineering.
- T24: Evaluation metrics.
- T30: SARIMAX and XGBoost implementation.
- T31: Hyperparameter tuning.
- T32: Model evaluation and selection.

## 2. Dataset and Target Definition

Dataset run ID:

`28b22922e761cb08a8d8`

Development period:

2018-08-22 to 2025-12-31.

The 2026 final test remains locked and is not used for model fitting,
model selection, or evaluation.

### 2.1 Development Label Distribution

| Observed label | Count |
|---|---:|
| NO_SPEND | 349 |
| SPEND | 111 |
| Unknown | 688 |
| Total | 1148 |

The target column is `stabilization_fund_subsidy`.

Observed binary label semantics:

- 0: Verified zero spending (NO_SPEND).
- 1: Verified positive spending (SPEND).
- NULL: Unknown or unverified spending status.

Missing labels are excluded from supervised training and metric
calculations. They are never converted into negative labels.

### 2.2 Three-Class Schema Limitation

The original BOG class schema contains:

- NO_ACTION
- SPEND
- CONTRIBUTE

However, the available annotations do not distinguish zero spending
from contribution to the stabilization fund.

Therefore, T32b implements a binary spending probability model:

P(SPEND) + P(NO_SPEND) = 1.

The output fields `p_no_action` and `p_contribute` remain NULL.

The NO_ACTION class name retained in T24 metric structures is a
schema compatibility alias for the observed zero-spending class.
It must not be interpreted as verified NO_ACTION.

A calibrated three-class model cannot be established from the
current dataset.

## 3. Probability Models

### 3.1 Historical Frequency Baseline

The baseline estimates spending probability using historical
verified training labels with Laplace smoothing.

Formula:

P(SPEND) = (N_spend + alpha) / (N_labeled + 2 * alpha)

Configuration:

- Smoothing alpha: 1.0.
- Classification threshold: 0.5.
- Model version: bog-frequency-v1.

The baseline is fitted separately for each validation fold.

### 3.2 Logistic Regression

The primary candidate is a binary Logistic Regression model.

Configuration:

| Parameter | Value |
|---|---|
| C | 1.0 |
| Solver | lbfgs |
| Maximum iterations | 1000 |
| Random state | 42 |
| Class weight | None |
| Minimum labeled samples | 30 |
| Minimum samples per class | 5 |
| Classification threshold | 0.5 |

Model name:

`bog_logistic_regression`

Model version:

`bog-logistic-regression-v1`

### 3.3 Preprocessing

Numeric features:

- Training-only median imputation.
- StandardScaler fitted on labeled training rows.

Categorical features:

- One-hot encoding of product_id.
- Unknown product categories are handled without refitting.

Current-event price targets and BOG outcomes are excluded
from the predictor set.

### 3.4 Feature Groups

The model uses the following feature groups:

- Brent crude oil price.
- USD/VND exchange rate.
- Historical domestic fuel prices.
- Historical domestic price changes.
- Lagged international market observations.
- Historical BOG spending amounts.
- Historical BOG spending classes.
- Recent spending and zero-spending counts.
- Historical known-label counts.
- Last known historical BOG amount.
- Product identity.

The exact feature list is defined in `configs/bog.yaml`.

All historical target-derived features are shifted backward.

### 3.5 Fallback Policy

The Logistic Regression model falls back to the Historical
Frequency baseline when training data does not satisfy the
minimum labeled-sample or class-support requirements.

No verified training labels results in an explicit error.

Fallback status and fallback reason are retained in predictions.

## 4. Validation Strategy

### 4.1 Official Validation

The official validation follows T21.

| Fold | Period | Evaluation rows | Known labels |
|---|---|---:|---:|
| 1 | 2024 H1 | 105 | 0 |
| 2 | 2024 H2 | 118 | 5 |
| 3 | 2025 H1 | 130 | 130 |
| 4 | 2025 H2 | 163 | 140 |
| Total | 2024-2025 | 516 | 275 |

Both expanding-window and rolling-window validation are used.

All 275 verified evaluation labels represent NO_SPEND.

The remaining 241 labels are unknown.

Consequently, official validation cannot establish the model's
ability to identify positive spending events.

### 4.2 Supplementary Historical Validation

An additional expanding-window evaluation is performed on
historical years containing verified spending events.

| Year | Evaluation rows | Known labels | SPEND |
|---|---:|---:|---:|
| 2021 | 96 | 88 | 68 |
| 2022 | 136 | 23 | 12 |
| 2023 | 148 | 30 | 6 |
| Total | 380 | 141 | 86 |

This evaluation is supplementary development evidence and
does not replace an independent final test.

### 4.3 Forecast Origin and Leakage Prevention

The historical forecast origin is simulated as:

forecast_origin = effective_at_local - 1 second.

Market observations are aligned using the historical prior-day
availability proxy.

Historical features use previous observations only.

Model fitting, imputation, scaling, encoding, and scenario
amount estimation are restricted to the training fold.

Earlier evaluation outcomes may be used as historical inputs
for subsequent evaluation events under the retrospective
walk-forward assumption.

Feature perturbation tests verify that changing current or
future targets does not affect the audited earlier predictors.

Historical availability timestamps are unavailable for BOG
annotations and market observations.

Full point-in-time correctness is therefore not verified.

## 5. Evaluation Metrics

Primary metric:

- Brier Score.

Secondary metrics:

- Log Loss.
- Accuracy.
- Macro Precision.
- Macro Recall.
- Macro F1.
- Binary SPEND F1.
- Per-class metrics.
- Confusion matrix.

The implementation reuses `compute_bog_metrics` from T24.

Unknown labels are excluded from metric calculations.

Folds without verified labels are marked `not_evaluable`.

Single-class evaluation results are marked
`undefined_single_class`.

Results with two observed classes and an unsupported third
schema class are marked `provisional_missing_class`.

## 6. Official Validation Results

| Mode | Model | Brier Score | Log Loss | Accuracy |
|---|---|---:|---:|---:|
| Expanding | Logistic Regression | 0.0001 | 0.0030 | 1.0000 |
| Expanding | Historical Frequency | 0.2290 | 0.6481 | 0.5091 |
| Rolling | Logistic Regression | 0.0000 | 0.0034 | 1.0000 |
| Rolling | Historical Frequency | 0.0176 | 0.1064 | 1.0000 |

Each model and validation mode contains:

- 516 predictions.
- 275 verified labels.
- 241 unknown labels.
- Zero verified SPEND evaluation samples.

The reported rolling Brier Score of 0.0000 is rounded.

The high official accuracy must not be interpreted as evidence
of perfect spending prediction or independent calibration.

## 7. Supplementary Historical Results

| Metric | Logistic Regression | Historical Frequency |
|---|---:|---:|
| Brier Score | 0.1416 | 0.2645 |
| Log Loss | 0.5553 | 0.7259 |
| Accuracy | 0.8227 | 0.6099 |
| SPEND Precision | 0.9420 | 0.6099 |
| SPEND Recall | 0.7558 | 1.0000 |
| SPEND F1 | 0.8387 | 0.7577 |
| Macro Recall | 0.8415 | 0.5000 |

The Logistic Regression model reduces the reported Brier Score
by approximately 46.47 percent compared with the baseline.

It also improves accuracy by 21.28 percentage points.

### 7.1 Binary Confusion Matrix

Logistic Regression:

| Actual / Predicted | NO_SPEND | SPEND |
|---|---:|---:|
| NO_SPEND | 51 | 4 |
| SPEND | 21 | 65 |

Historical Frequency:

| Actual / Predicted | NO_SPEND | SPEND |
|---|---:|---:|
| NO_SPEND | 0 | 55 |
| SPEND | 0 | 86 |

The baseline achieves perfect SPEND recall by predicting SPEND
for every verified historical evaluation sample.

Logistic Regression provides a more balanced classification
result, but misses 21 verified spending events.

### 7.2 Provisional Model Recommendation

Recommended primary BOG model:

`bog_logistic_regression`

Recommended fallback:

`historical_frequency`

The recommendation is based on development validation and
remains subject to team review.

It does not establish production readiness.

## 8. Fallback Analysis

The Logistic Regression model activates fallback in:

`rolling_fold_4`

Reason:

`insufficient_class_support`

Fallback predictions:

163 out of 516 rolling predictions.

Fallback rate:

31.59 percent.

No fallback is activated in the expanding or supplementary
historical evaluations.

## 9. BOG Price Scenario Estimator

### 9.1 Price Reference

The scenario estimator uses out-of-fold predictions from
the proposed T32 primary price model:

`xgboost_tuned`

Price model version:

`xgboost-t31-tuned-v1`

The underlying forecast predicts post-adjustment retail prices.

It is not a verified pre-BOG price forecast.

### 9.2 Historical Spending Amount

The assumed spending amount is estimated as the median of
positive verified historical spending amounts.

Estimation is:

- Training-fold-specific.
- Product-specific.
- Unit-specific.

A minimum of five positive historical samples is required.

Unsupported products or units do not receive an invented
spending amount.

### 9.3 Illustrative Scenario Formula

Let:

- P_ref: Reference retail price forecast.
- A_bog: Assumed historical spending amount.

Under the explicit reference-as-no-BOG proxy assumption:

P_no_bog = P_ref

P_with_bog = P_ref - A_bog

Scenario_delta = P_with_bog - P_no_bog

Therefore:

Scenario_delta = -A_bog

The formulas are illustrative assumptions, not verified
regulatory price decomposition formulas.

The reference forecast may already reflect historical BOG
effects. Consequently, the scenario must not be interpreted
as a verified counterfactual or causal estimate.

### 9.4 Example

Assumed reference forecast:

20,000 VND/liter.

Assumed BOG spending:

300 VND/liter.

Illustrative results:

- No-BOG proxy price: 20,000 VND/liter.
- With-BOG scenario price: 19,700 VND/liter.
- Scenario delta: -300 VND/liter.

### 9.5 Scenario Validation

| Status | Rows |
|---|---:|
| illustrative_assumption_only | 476 |
| insufficient_spending_history | 556 |
| Total | 1032 |

For unsupported scenarios, the spending amount, With-BOG
price, and scenario delta remain NULL.

The No-BOG field remains a reference-price proxy.

No causal interpretation or production-readiness claim is made.

## 10. Implementation Files

Configuration:

- configs/bog.yaml

Models:

- src/petrotwin/models/bog/__init__.py
- src/petrotwin/models/bog/model.py
- src/petrotwin/models/bog/scenarios.py

Evaluation:

- src/petrotwin/evaluation/bog_benchmark.py

Tests:

- tests/unit/test_bog_model.py
- tests/unit/test_bog_scenarios.py
- tests/unit/test_bog_benchmark.py

Documentation:

- docs/T32b_BOG_Probability_and_Scenarios.md

## 11. Generated Reports

Output directory:

`reports/t32b/`

| File | Purpose |
|---|---|
| oof_predictions.csv | Out-of-fold BOG probabilities |
| metrics_per_fold.csv | Fold-level metrics |
| metrics_per_product.csv | Product-level metrics |
| metrics_pooled.csv | Pooled validation metrics |
| scenario_predictions.csv | Illustrative price scenarios |
| metadata.json | Dataset lineage and safety flags |

Total BOG prediction rows: 2824.

Total scenario prediction rows: 1032.

Metadata records the dataset run ID, configuration hashes,
price prediction input hash, evaluation scope, and limitations.

## 12. Reproduction

From the repository root with the Python environment activated:

```bash
python -m petrotwin.evaluation.bog_benchmark
```

Expected benchmark completion message:

T32b BOG BENCHMARK PASS

The frozen processed dataset and T32 comparison reports
must be available before running the benchmark.

Run the T32b test suite:

```bash
python -m pytest tests/unit/test_bog_model.py tests/unit/test_bog_scenarios.py tests/unit/test_bog_benchmark.py -q
```

## 13. Testing Results

Local environment:

- Windows.
- Python 3.13.7.
- pytest 9.2.0.

| Test suite | Passed |
|---|---:|
| BOG probability model | 18 |
| BOG scenario estimator | 31 |
| BOG benchmark | 35 |
| Total T32b | 84 |

T32b combined test execution:

84 passed in 5.41 seconds.

Selected M3/M4 regression suite:

217 passed in 19.61 seconds.

The benchmark test suite includes snapshot-dependent
report regression checks.

The full repository test suite is not verified on Windows
because of the existing platform-specific fcntl dependency.

## 14. Limitations

1. Missing BOG labels remain unknown.
2. Zero spending does not distinguish NO_ACTION from CONTRIBUTE.
3. Three-class BOG probabilities are not identifiable.
4. Official validation contains no verified SPEND samples.
5. Historical availability timestamps are unavailable.
6. Full point-in-time correctness is not verified.
7. Independent probability calibration is not verified.
8. The price scenario formula is an illustrative assumption.
9. Scenario estimates must not be interpreted causally.
10. The 2026 independent final test remains locked.
11. The T32 price model selection remains subject to review.
12. Production readiness has not been established.

## 15. Completion Status

Implemented and locally verified:

- Binary BOG spending probability model.
- Historical Frequency baseline.
- Training-only preprocessing.
- Historical BOG feature integration.
- Insufficient-data fallback.
- Official expanding and rolling validation.
- Supplementary historical validation.
- Illustrative No-BOG and With-BOG price scenarios.
- Benchmark reports and metadata.
- Unit and selected regression tests.

Blocked by current data and specification limitations:

- Verified three-class probability modeling.
- Independent probability calibration.
- Verified pre-BOG regulatory price decomposition.
- Full point-in-time verification.

T32b implementation status:

Completed for the supported provisional scope.

Review status:

Pending team review.

Production status:

Not production-ready.


---

## Audit Remediation & Linux Verification Update

- **Abnormal Market & Price Movement Features Added** (`configs/bog.yaml`, 21 point-in-time-safe features total):
  - `price_increase_zscore_lag_1`
  - `price_increase_positive_lag_1`
  - `brent_pct_change_since_previous_event`
  - `fx_pct_change_since_previous_event`
- **Honest Validation Performance (No Label Fabrication)**:
  - Official 2024–2025 validation folds (`275` labeled obs, `0` observed `SPEND` events): status remains explicitly `undefined_single_class` (calibration cannot be verified on 2024–2025 alone).
  - Supplementary historical expanding folds (2021–2023, `141` labeled obs, `86` `SPEND` events): `bog_logistic_regression` achieves Brier `0.1638` and accuracy `0.8085` vs `historical_frequency` baseline Brier `0.2645` and accuracy `0.6099`.
  - Dual scenarios (`Scenario 1: No BOG` vs `Scenario 2: With BOG`) remain labeled `illustrative_assumption_only` / `insufficient_spending_history` where appropriate (`pre_bog_formula_verified = false`, `causal_interpretation = false`).
