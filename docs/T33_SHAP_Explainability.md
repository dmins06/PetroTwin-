
# T33 – SHAP Explainability

## 1. Task Information

| Item | Value |
|---|---|
| Task | T33 – SHAP Explainability |
| Owner | M4 – Machine Learning & Explainability |
| Status | Implemented and validated, pending team review |
| Dataset run ID | 28b22922e761cb08a8d8 |
| Selected model | xgboost_tuned |
| Model version | xgboost-t31-tuned-v1 |
| SHAP version | 0.54.1 |
| XGBoost version | 3.4.1 |
| Explanation method | TreeSHAP |
| Feature perturbation | tree_path_dependent |
| Model output | raw |

## 2. Objectives

T33 provides explainability for the XGBoost forecasting
model proposed in T32.

The main objectives are:

- Explain individual domestic fuel price predictions.
- Identify important features at the global level.
- Compare feature importance across validation folds.
- Analyze feature importance by fuel product.
- Aggregate contributions into interpretable feature groups.
- Expose missing features and market data staleness.
- Preserve the original forecasting behavior.
- Provide explanation outputs for downstream integration.
- Avoid causal interpretations of model attributions.

## 3. Dependencies

T33 builds on the following tasks:

| Task | Dependency |
|---|---|
| T20 | Modeling and forecasting specification |
| T21 | Temporal validation strategy |
| T22 | Feature engineering |
| T24 | Evaluation metrics |
| T25 | Benchmark and validation contracts |
| T30 | XGBoost forecasting implementation |
| T31 | Tuned XGBoost configuration |
| T32 | Model evaluation and selection |
| T32b | BOG probability and scenario modeling context |

The primary model remains proposed pending team review.

SARIMAX remains the proposed backup model, while
naive persistence remains the operational fallback
defined in T32.

T33 explains direct XGBoost predictions only.

## 4. Implementation

### 4.1. Prediction interface

The XGBoost prediction interface was refactored to expose:

```python
prepare_prediction_matrix(data)
```

The method returns:

- Current engineered feature rows.
- The numerical feature matrix used for prediction.

The existing predict() interface remains available.

This refactoring allows SHAP to access the same feature
representation used by XGBoost.

### 4.2. SHAP explainer

Implementation:

```text
src/petrotwin/models/explainability/shap_explainer.py
```

Main interface:

```python
XGBoostSHAPExplainer(model, config_path)
```

The model must be fitted before creating the explainer.

The explainer provides:

```python
local, features = explainer.explain(data)
```

The local output contains prediction-level explanations.

The features output contains individual feature values
and their SHAP contributions.

The explanation process does not update model history.

### 4.3. Explanation workflow

1. Fit XGBoost using training data only.
2. Prepare the next-event feature matrix.
3. Generate the original model prediction.
4. Identify direct and fallback predictions.
5. Compute TreeSHAP for direct predictions.
6. Validate SHAP additivity.
7. Generate local feature explanations.
8. Record missingness and market data staleness.
9. Reveal the actual price after prediction.
10. Update model history for subsequent events.

### 4.4. Additivity

For a direct XGBoost prediction:

    prediction = base_value + sum(SHAP values)

Positive SHAP values increase the prediction relative
to the model base value.

Negative SHAP values decrease the prediction relative
to the model base value.

The base value is model-specific and may differ
between validation folds.

The absolute additivity tolerance is 0.1 VND.

An explicit numerical additivity check is implemented
against the reported XGBoost prediction.

The SHAP library's internal additivity check is disabled
in favor of this explicit validation.

### 4.5. Missing features

Missing numerical features are preserved as NaN.

The explanation output includes:

- feature_missing
- missing_feature_count
- missing_feature_rate
- brent_age_days
- fx_age_days
- brent_usd_per_barrel_missing
- usd_vnd_rate_missing

Missingness and market staleness are data-quality
diagnostics, not necessarily direct model predictors.

### 4.6. Fallback policy

Fallback predictions do not receive XGBoost SHAP values.

Their explanation status is:

    fallback_not_explained

The fallback method and reason remain available.

SHAP base values and contributions are null for fallback
predictions.

## 5. Validation Methodology

The benchmark uses the same development dataset and
temporal validation strategy as T32.

Development period:

- Start: 2018-08-22
- End: 2025-12-31
- Development observations: 1,148

Validation modes:

- Expanding window
- Rolling window

The independent 2026 final test remains locked.

Each evaluation event uses the historical simulated
forecast origin:

    forecast_origin = effective_at_local - 1 second

Market alignment follows the historical prior-day proxy.

Historical market availability timestamps are not
independently verified.

Explanations are generated before revealing the current
event's actual price.

## 6. Benchmark Results

### 6.1. Explanation coverage

| Mode | Fold | Predictions | Explained | Fallback |
|---|---|---:|---:|---:|
| Expanding | 1 | 105 | 104 | 1 |
| Expanding | 2 | 118 | 104 | 14 |
| Expanding | 3 | 130 | 130 | 0 |
| Expanding | 4 | 163 | 140 | 23 |
| Rolling | 1 | 105 | 104 | 1 |
| Rolling | 2 | 118 | 104 | 14 |
| Rolling | 3 | 130 | 130 | 0 |
| Rolling | 4 | 163 | 140 | 23 |
| Total | All | 1032 | 956 | 76 |

Overall explanation coverage:

    956 / 1032 = 92.6357%

Fallback rate:

    76 / 1032 = 7.3643%

All eight validation folds completed successfully.

### 6.2. Explanation integrity

| Metric | Result |
|---|---:|
| Prediction rows | 1032 |
| Explained rows | 956 |
| Fallback rows | 76 |
| Feature explanation rows | 38572 |
| Top-k explanation rows | 9560 |
| Maximum additivity error | 0.02153194 |
| Additivity tolerance | 0.1 |
| Maximum T32 reference error | 0.0 |
| T32 reference reproduction | PASS |
| Explanation integrity | PASS |

The benchmark reproduced all 1,032 reference predictions
from T32 without numerical prediction differences.

This confirms unchanged forecasting behavior on the
evaluated development benchmark.

### 6.3. Maximum additivity error by fold

| Mode | Fold | Maximum error |
|---|---|---:|
| Expanding | 1 | 0.01145905 |
| Expanding | 2 | 0.01431108 |
| Expanding | 3 | 0.01188044 |
| Expanding | 4 | 0.01569611 |
| Rolling | 1 | 0.01973459 |
| Rolling | 2 | 0.02003789 |
| Rolling | 3 | 0.02153194 |
| Rolling | 4 | 0.01276985 |

All evaluated direct predictions satisfy the configured
additivity tolerance.

## 7. Global Feature Importance

Global feature importance is calculated using the mean
absolute SHAP value:

    importance(feature) = mean(abs(SHAP(feature)))

Expanding and rolling results are reported separately.

Fuel oil is excluded from the primary importance scope
to remain consistent with T32.

### 7.1. Expanding window

| Rank | Feature | Mean absolute SHAP | Share (%) |
|---:|---|---:|---:|
| 1 | price_value_lag_1 | 1126.3903 | 51.4131 |
| 2 | brent_usd_per_barrel | 276.7179 | 12.6305 |
| 3 | product_id_gasoline_ron95_iii | 112.6049 | 5.1397 |
| 4 | brent_vnd_implied | 84.2008 | 3.8433 |
| 5 | product_id_kerosene_ko | 60.8920 | 2.7794 |
| 6 | brent_usd_per_barrel_lag_2 | 57.4766 | 2.6235 |
| 7 | price_value_rolling_mean_3 | 55.1258 | 2.5162 |
| 8 | usd_vnd_rate_lag_1 | 41.6105 | 1.8993 |
| 9 | product_id_gasoline_e5_ron92_ii | 27.8699 | 1.2721 |
| 10 | brent_usd_per_barrel_rolling_std_7 | 25.6116 | 1.1690 |

### 7.2. Rolling window

| Rank | Feature | Mean absolute SHAP | Share (%) |
|---:|---|---:|---:|
| 1 | price_value_lag_1 | 1276.9179 | 47.8627 |
| 2 | brent_vnd_implied | 267.1767 | 10.0146 |
| 3 | brent_usd_per_barrel | 191.0777 | 7.1622 |
| 4 | product_id_gasoline_ron95_iii | 96.5230 | 3.6180 |
| 5 | brent_usd_per_barrel_lag_2 | 83.8091 | 3.1414 |
| 6 | price_value_rolling_mean_3 | 66.6744 | 2.4992 |
| 7 | usd_vnd_rate_lag_1 | 45.2816 | 1.6973 |
| 8 | usd_vnd_rate_rolling_mean_3 | 44.9605 | 1.6853 |
| 9 | usd_vnd_rate_lag_2 | 41.8279 | 1.5678 |
| 10 | product_id_gasoline_e5_ron92_ii | 40.5493 | 1.5199 |

### 7.3. Interpretation

The previous domestic fuel price is the most important
individual feature in both validation modes.

International Brent prices and Brent prices converted
into VND also contribute substantially to model outputs.

Feature importance differs between expanding and rolling
training windows.

These findings describe model behavior rather than
causal relationships in fuel price regulation.

One-hot feature availability may differ across folds.

Pooled feature importance is calculated over available
attributions for each feature. Consequently, feature
sample counts may differ.

Importance shares should be interpreted together with
their corresponding sample counts.

## 8. Feature Group Importance

Features are classified into:

- domestic_price_history
- brent
- exchange_rate
- combined_market
- product_identity
- other

For each prediction, signed SHAP values are summed
within each feature group.

Group importance is calculated as the mean absolute
value of these signed group sums.

This differs from summing individual mean absolute
SHAP values because positive and negative contributions
within a group may cancel each other.

### 8.1. Expanding window

| Rank | Group | Mean absolute group SHAP |
|---:|---|---:|
| 1 | domestic_price_history | 1164.4261 |
| 2 | brent | 200.0339 |
| 3 | product_identity | 150.9683 |
| 4 | exchange_rate | 92.5192 |
| 5 | combined_market | 83.6081 |

### 8.2. Rolling window

| Rank | Group | Mean absolute group SHAP |
|---:|---|---:|
| 1 | domestic_price_history | 1401.2995 |
| 2 | combined_market | 269.1336 |
| 3 | exchange_rate | 143.0713 |
| 4 | brent | 125.1124 |
| 5 | product_identity | 116.0498 |

Each reported group has 478 explained predictions
per validation mode.

Domestic price history is the most important feature
group in both validation modes.

## 9. Local Explanation Example

The following example is taken from the first event
of expanding fold 1 for gasoline_ron95_iii.

| Item | Value |
|---|---:|
| Base value | 19484.158203 |
| SHAP sum | 2581.357119 |
| Reconstructed prediction | 22065.515322 |
| XGBoost prediction | 22065.519531 |
| Additivity error | 0.004210 |
| Brent age | 1 day |
| FX age | 1 day |
| Missing features | 0 |

The explanation reconstructs the original prediction
within the configured tolerance.

The positive total SHAP contribution indicates that
the feature values increase this prediction relative
to the fitted model's base value.

## 10. BOG Explainability

BOG probability and illustrative price scenarios
are implemented separately in T32b.

BOG is not a direct predictor in the selected
XGBoost model.

Therefore, T33 does not assign fabricated BOG SHAP
values to the XGBoost price prediction.

BOG scenario results must be interpreted separately
from XGBoost feature attributions.

## 11. Generated Reports

Output directory:

```text
reports/t33/
```

| File | Description |
|---|---|
| local_explanations.csv | Prediction-level explanations |
| feature_explanations.csv | Complete feature attributions |
| local_top_k.csv | Top 10 features per direct prediction |
| global_importance.csv | Global feature importance |
| importance_per_fold.csv | Fold-level importance |
| importance_per_product.csv | Product-level importance |
| feature_group_importance.csv | Global group importance |
| feature_group_per_fold.csv | Fold-level group importance |
| fallback_manifest.csv | Fallback predictions and reasons |
| explanation_coverage.csv | Coverage and data-quality metrics |
| metadata.json | Versions, hashes and validation metadata |

The complete report set is reproducible by running
the SHAP benchmark with the required development
snapshot and model configuration.

### Report retention policy

The following detailed reports are generated locally
and excluded from Git:

- feature_explanations.csv
- local_top_k.csv

They can be regenerated using the SHAP benchmark.

The remaining nine reports are retained in Git
as compact benchmark evidence.

The benchmark test fixture regenerates detailed
reports when they are missing.

Reproduction requires the frozen development snapshot,
model dependencies and reference T32 reports.

## 12. Testing

### 12.1. SHAP explainer tests

Command:

```powershell
python -m pytest tests/unit/test_shap_explainer.py -q
```

Result:

    35 passed in 8.41s

### 12.2. SHAP benchmark tests

Command:

```powershell
python -m pytest tests/unit/test_shap_benchmark.py -q
```

Result:

    39 passed in 4.57s

### 12.3. Combined T33 tests

Result:

    74 passed in 8.00s

### 12.4. Selected M3 and M4 regression suite

Result:

    291 passed in 26.76s

The selected regression suite includes validation,
feature engineering, metrics, SARIMAX, XGBoost,
model tuning, model selection, BOG and SHAP tests.

This is not a full repository test result.

The full Windows test suite remains subject to the
previously identified fcntl compatibility limitation.

Some tests require the frozen development dataset and
generated benchmark reports.

## 13. Reproduction

Run from the repository root with the required
Python environment and development snapshot available.

```powershell
python -m petrotwin.evaluation.shap_benchmark
```

Then execute:

```powershell
python -m pytest tests/unit/test_shap_explainer.py tests/unit/test_shap_benchmark.py -q
```

Expected benchmark result:

    T32 reference reproduction: PASS
    Explanation integrity: PASS
    T33 SHAP BENCHMARK PASS

Expected development benchmark counts:

- 1032 predictions
- 956 explained predictions
- 76 fallback predictions
- 38572 feature attribution rows
- 9560 top-k rows

## 14. Downstream Integration

T33 exposes the following interface:

```python
from petrotwin.models.explainability import (
    XGBoostSHAPExplainer,
    calculate_global_importance,
    calculate_feature_group_importance,
)
```

Potential downstream dashboard components include:

- Global feature importance chart.
- Local prediction explanation.
- Positive and negative feature contributions.
- Product-level explanation analysis.
- Market data staleness indicators.
- Missing feature warnings.
- Fallback explanation status.
- Model version and forecast origin metadata.

Dashboard and API integration require coordination
with the responsible team member.

## 15. Limitations

- SHAP explains model behavior, not causal effects.
- Attributions depend on the fitted model.
- Correlated features may redistribute attribution.
- Feature availability may vary between folds.
- Fallback predictions are not explained by TreeSHAP.
- Historical market availability is not independently verified.
- Forecast origins are simulated historical event origins.
- Continuous market-triggered inference is not validated here.
- The primary model selection remains pending team review.
- The independent 2026 final test remains locked.
- BOG is not a direct predictor in the selected XGBoost model.
- Prediction matrix preparation currently occurs twice.
- Full repository CI has not been verified.
- Production readiness has not been established.

## 16. Acceptance Checklist

- [x] TreeSHAP implementation.
- [x] Global feature importance.
- [x] Local prediction explanations.
- [x] Per-fold importance.
- [x] Per-product importance.
- [x] Feature group importance.
- [x] Missingness diagnostics.
- [x] Market staleness diagnostics.
- [x] Fallback handling.
- [x] Additivity validation.
- [x] T32 reference reproduction.
- [x] Eight temporal validation folds.
- [x] SHAP smoke test.
- [x] 74 T33 tests passed.
- [x] 291 selected regression tests passed.
- [x] Independent final test remains locked.
- [ ] Team review and approval.
- [ ] Downstream integration validation.

## 17. Conclusion

T33 successfully implements TreeSHAP explainability
for the XGBoost model proposed in T32.

The benchmark explains 956 out of 1032 predictions,
achieving 92.64% explanation coverage.

All direct explanations satisfy the additivity tolerance.

All reference predictions from T32 are reproduced
without numerical prediction differences.

Domestic fuel price history is the most important
feature group in both temporal validation modes.

The implementation provides a foundation for T34
what-if analysis and T35 model packaging.

T33 is ready for team review within the documented
development validation scope.


---

## Audit Remediation & Linux Verification Update

- **Linux Reproducibility**: Regenerated T33 against Linux T32 reference predictions (`xgboost_tuned` in backup role) with `Maximum T32 reference error = 0.0` VND/L and `Maximum additivity error = 0.0185` (within `0.1` tolerance; `956` explained, `76` fallback).
- **SHAP Charts Generated** (`reports/figures/t33/`):
  - `shap_global_importance.png`
  - `shap_group_importance.png`
  - `shap_local_sample.png`
- **Fold-to-Fold Rank Stability** (`reports/t33/fold_rank_stability.json`): Pairwise Spearman rank correlation across the 4 expanding folds (`6` pairs): mean `0.8008`, min `0.6798`, max `0.8829`.
- **Automated Non-Causal Explanation Layer** (`src/petrotwin/models/explainability/explanation_layer.py`, sample in `reports/t33/automated_explanations_sample.json`):
  - Answers the 5 explicitly specified categories (Brent impact, USD/VND impact, historical price impact, BOG usage probability/reason, Scenario 1 vs Scenario 2 difference) with `causal_interpretation = false`.
  - **6th Question Resolution (`DONE_WITH_SUPPLEMENTARY_Q6` — [T33_Q6_Specification.md](file:///home/dmin/PetroTwin-/docs/T33_Q6_Specification.md))**: Repository audit (`docs/T20_Time_Series_Problem_Specification.md` Section 9, `docs/T33_SHAP_Explainability.md`, `git log`) confirmed only 5 XAI topics were defined in original M3/M4 documents. Rather than fabricating an original claim, a formally separated `[Supplementary Specification]` was authored in `docs/T33_Q6_Specification.md` defining **`q6_reliability_and_limitations`** (input data freshness/staleness, fallback status, historical BOG support, `calibration_verified=False`, TreeSHAP availability & fold Spearman rank stability, and non-causal/non-calibrated uncertainty bounds). Both `explanation_layer.py` and `reports/t33/automated_explanations_sample.json` now emit the unified Q1–Q6 schema cleanly.
