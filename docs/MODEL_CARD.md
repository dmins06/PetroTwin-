
# PetroTwin M4 Model Card

## 1. Model Package Information

| Field | Value |
|---|---|
| Package name | petrotwin-m4 |
| Package ID | petrotwin-m4-v1 |
| Package version | 1.0.0 |
| Owner | M4 - ML and Explainability |
| Status | Development candidate |
| Model selection | Proposed, pending team review |
| Serialization | Joblib |
| Production ready | No |

## 2. Intended Use

The PetroTwin M4 model package supports:

- One-step-ahead domestic retail fuel price forecasting.
- Forecasting using historical retail prices, Brent crude
  oil prices and USD/VND exchange rates.
- Primary and backup model inference.
- Provisional binary BOG spending probability estimation.
- Illustrative BOG spending scenarios.
- SHAP-based model explanations.
- Brent and USD/VND what-if scenario analysis.
- Integration testing with downstream PetroTwin modules.

The package is intended for development, evaluation and
controlled integration testing.

It is not an approved production forecasting system.

## 3. Model Architecture

| Role | Model | Version |
|---|---|---|
| Primary | SARIMAX tuned | sarimax-t31-tuned-v1 |
| Backup | XGBoost tuned | xgboost-t31-tuned-v1 |
| Operational fallback | Naive Persistence | Last observed price strategy |
| BOG probability | Logistic Regression | bog-logistic-regression-v1 |
| BOG scenario | Historical Positive Median | bog-scenario-median-v1 |

SARIMAX tuned is the proposed primary model because it achieved
the lowest pooled expanding-window MAE (352.1886 VND/L, +5.00% vs Naive
Persistence) and RMSE (459.3327 VND/L) on Linux, and also beats Naive
Persistence under rolling-window validation (363.9011 vs 374.5825 VND/L,
+2.85%).

XGBoost tuned is retained as the backup model (expanding MAE 357.2225
VND/L, +3.64% vs Naive Persistence) and powers TreeSHAP feature
explainability in T33. Under rolling-window validation, XGBoost tuned
(397.8610 VND/L) underperforms Naive Persistence (-6.21%) due to smaller
training windows.

Note on cross-OS reproducibility: XGBoost `hist` with `subsample < 1.0`
and `colsample_bytree < 1.0` exhibits platform-dependent C++ STL RNG
behavior between Windows MSVC and Linux libstdc++; all benchmarks and
package artifacts in this candidate are reproduced consistently on Linux
(Python 3.13, `xgboost 3.4.1`, `statsmodels 0.15.0`).

The primary and backup roles are selected explicitly by
the caller. Automatic switching between these roles is
not implemented in this package.

Naive Persistence is not serialized as a separate artifact.

## 4. Training Data

| Field | Value |
|---|---|
| Dataset run ID | 28b22922e761cb08a8d8 |
| Training scope | Full development dataset |
| Training observations | 1148 |
| Training start | 2018-08-22 |
| Training end | 2025-12-31 15:00:00 +07:00 |
| Exclusive training cutoff | 2026-01-01 |
| Product count | 9 |
| Timezone | Asia/Ho_Chi_Minh |
| Final test locked | Yes |
| Independent final test evaluated | No |

The selected T31 hyperparameters are reused without
additional hyperparameter tuning or model reselection.

The package does not use 2026 observations for training.

### 4.1 BOG Training Labels

| Label | Observations |
|---|---:|
| NO_SPEND | 349 |
| SPEND | 111 |
| Unknown / missing | 688 |
| Total | 1148 |

Only the 460 labeled observations are used as supervised
targets for BOG probability training.

Missing labels are preserved and are not converted to
NO_SPEND.

## 5. Forecast Definition

- Target: official post-adjustment domestic retail fuel price.
- Forecast horizon: one next adjustment event.
- Target column: price_value.
- Product identifier: product_id.
- Event timestamp: effective_at_local.
- Historical forecast origin: effective_at_local minus one second.
- Market availability policy: historical prior-day proxy.
- Maximum FX age: seven days.
- Missing market values are preserved.
- Predictions must be finite and positive.
- Predictions do not automatically update actual history.

Historical point-in-time availability has not been verified.

The historical forecast origin is a retrospective proxy
and does not establish real-world information availability
before official price announcements.

## 6. Model Features

### 6.1 XGBoost

The fitted XGBoost model uses 43 transformed features,
including historical price features, market features
and product encoding.

The model preserves missing numeric market values and
uses the fitted feature transformation pipeline.

### 6.2 SARIMAX

SARIMAX uses product-specific time-series models with
Brent and USD/VND exogenous variables.

Five products have fitted SARIMAX estimators in the
full development package.

Products with insufficient training history rely on
the existing model fallback policy.

### 6.3 BOG Probability

The BOG probability model uses 21 configured point-in-time-safe features
(including abnormal market/price movement indicators:
`price_increase_zscore_lag_1`, `price_increase_positive_lag_1`,
`brent_pct_change_since_previous_event`, and
`fx_pct_change_since_previous_event`).

Current retail prices, current price changes, current BOG
labels and current BOG amounts are excluded from predictors.

The packaged BOG probability interface requires engineered
features rather than raw market inputs.

## 7. Inherited Validation Results

The following results are inherited from the T32 model
evaluation and selection benchmark (reproduced on Linux).

The primary comparison excludes the fuel_oil product
because of its insufficient history and unit concerns.

### 7.1 Expanding-Window Validation

| Model | MAE | RMSE |
|---|---:|---:|
| SARIMAX tuned | 352.1886 | 459.3327 |
| XGBoost tuned | 357.2225 | 471.2153 |
| SARIMAX default | 362.2858 | 474.1994 |
| Naive Persistence | 370.7184 | 489.1006 |
| Seasonal Naive | 374.2913 | 497.9215 |
| XGBoost default | 379.2929 | 494.4558 |

### 7.2 Rolling-Window Validation

| Model | MAE |
|---|---:|
| SARIMAX tuned | 363.9011 |
| SARIMAX default | 371.5751 |
| Naive Persistence | 374.5825 |
| Seasonal Naive | 378.1553 |
| XGBoost tuned | 397.8610 |
| XGBoost default | 405.1599 |

The primary comparison metric is MAE.

SARIMAX tuned improves expanding-window MAE by
approximately 5.00% and rolling-window MAE by 2.85%
relative to Naive Persistence.

XGBoost tuned improves expanding-window MAE by
approximately 3.64% relative to Naive Persistence,
but performs worse than Naive Persistence under
rolling-window validation (-6.21%).

The small expanding-window MAE difference between
SARIMAX and XGBoost does not establish statistical
significance.

These metrics describe earlier validation benchmarks,
not an independent evaluation of the final fitted package.

## 8. BOG Modeling Limitations

The probability model supports two observed classes:

- NO_SPEND
- SPEND

NO_SPEND does not distinguish between NO_ACTION
and CONTRIBUTE.

Unsupported class probabilities remain unavailable.

The probability outputs are provisional and have not
been independently calibrated.

BOG spending amounts are estimated using historical
positive spending medians for supported product-unit pairs.

The scenario estimator uses the post-adjustment retail
forecast as an illustrative no-BOG reference.

The actual pre-BOG pricing formula has not been verified.

BOG scenarios must not be interpreted as official policy
decisions or verified causal effects.

## 9. Explainability

TreeSHAP is used to explain fitted XGBoost predictions.

The SHAP explainer is initialized after model loading
and is not serialized separately.

SHAP values describe model feature contributions.

They do not establish causal relationships.

Fallback predictions are not treated as direct
XGBoost explanations.

## 10. What-if Scenario Analysis

The package supports nine market scenarios generated
from combinations of:

- Brent changes: -15%, 0%, +15%.
- USD/VND changes: -2%, 0%, +2%.

Scenario inference preserves fitted model parameters
and actual historical observations.

Scenario predictions do not update model history.

The results represent conditional model sensitivity,
not causal estimates or guaranteed future prices.

The existing development scenario engine retains its
development-period restrictions.

## 11. Package Artifacts

| Artifact | Purpose |
|---|---|
| sarimax.joblib | Fitted primary model |
| xgboost.joblib | Fitted backup model (and TreeSHAP target) |
| bog_probability.joblib | Fitted BOG probability model |
| bog_scenario.joblib | Fitted BOG scenario estimator |
| manifest.json | Package provenance and integrity metadata |
| feature_schema.json | Model input and feature definitions |
| requirements.json | Runtime dependency versions |
| model_card.md | Model documentation |

Model artifacts are generated locally and are not
committed to the Git repository.

## 12. Round-trip Verification

A synthetic post-training event is used to verify
serialization and deserialization without accessing
the independent final test.

The synthetic event occurs on:

2025-12-31 18:00:00 +07:00

It contains four representative fuel products.

| Verification | Result |
|---|---|
| XGBoost prediction round-trip | PASS |
| SARIMAX prediction round-trip | PASS |
| BOG probability round-trip | PASS |
| BOG scenario round-trip | PASS |
| SHAP initialization and additivity | PASS |
| Market scenario inference | PASS |
| Current target rejection | PASS |
| History preservation | PASS |
| Input immutability | PASS |

The observed maximum absolute round-trip error for
the four serialized model components is 0.0.

The observed SHAP maximum additivity error is
approximately 0.005472, below the tolerance of 0.1.

The verification event is synthetic and is not an
official fuel price adjustment.

This verification does not measure forecasting accuracy.

The verification does not cover every product,
fallback condition or production integration case.

The final generated package must run its own
round-trip verification and record the results.

## 13. Security and Reproducibility

- Load Joblib artifacts only from trusted sources.
- Explicit trust confirmation is required.
- Verify artifact SHA-256 hashes before loading.
- Verify runtime dependency compatibility.
- Preserve model versions and dataset provenance.
- Record the Git revision and working-tree status.
- Do not overwrite existing package versions silently.

Artifact hashes provide integrity checks but do not
authenticate the package publisher.

## 14. Out-of-Scope Use

The package must not be used as:

- An official fuel price announcement system.
- A verified government BOG decision system.
- A causal economic analysis tool.
- An independently calibrated probability system.
- A production-ready continuous forecasting service.
- A replacement for independent final-test evaluation.

## 15. Known Limitations

1. Model selection remains pending team review.
2. Independent final test remains locked.
3. Historical point-in-time availability is not verified.
4. Historical forecast origins use a retrospective proxy.
5. Validation metrics are inherited from earlier benchmarks.
6. BOG probability calibration is not independently verified.
7. BOG scenarios rely on illustrative assumptions.
8. SHAP and what-if results do not establish causal effects.
9. Serialized models require compatible runtime dependencies.
10. Continuous forecasting integration requires further review.
11. Automatic primary-to-backup switching is not implemented.
12. Raw-input BOG feature generation is not integrated into
    the packaged inference interface.
13. Development scenario restrictions remain in place.
14. Production readiness has not been established.

## 16. Related Project Documentation

- docs/MODELING.md
- docs/T30_SARIMAX_XGBoost_Implementation.md
- docs/T31_Hyperparameter_Tuning.md
- docs/T32_Model_Evaluation_and_Selection.md
- docs/T32b_BOG_Probability_and_Scenarios.md
- docs/T33_SHAP_Explainability.md
- docs/T34_What_If_Scenario_Analysis.md
- configs/model_package.yaml
- reports/t32/selection_decision.json

## 17. Approval Status

| Approval | Status |
|---|---|
| Development smoke tests | Passed |
| Synthetic round-trip verification | Passed |
| Team review | Pending |
| Independent final-test evaluation | Not performed |
| Production approval | Not granted |
