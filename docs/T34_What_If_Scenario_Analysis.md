
# T34 — What-if Scenario Analysis

## 1. Task Overview

- Owner: M4 — ML & Explainability
- Task: T34
- Implementation status: Completed
- Review status: Pending team review
- Dataset run ID: `28b22922e761cb08a8d8`
- Primary model: `xgboost_tuned`
- Backup model: `sarimax_tuned`
- Independent final test: Locked
- Production readiness: Not established

T34 implements conditional what-if scenario analysis for
domestic retail fuel price forecasting in PetroTwin.

The implementation evaluates hypothetical changes in Brent
crude oil prices, USD/VND exchange rates, and stabilization
fund spending assumptions.

Scenario results represent conditional model responses.
They must not be interpreted as official retail prices,
verified policy outcomes, or causal estimates.

## 2. Objectives

The objectives of T34 are:

1. Generate configurable market shock scenarios.
2. Produce forecasts under individual and combined shocks.
3. Preserve fitted model parameters and actual history.
4. Compare scenario forecasts against an unchanged baseline.
5. Compare XGBoost and SARIMAX sensitivity.
6. Simulate illustrative BOG spending assumptions.
7. Evaluate scenario coverage across development folds.
8. Preserve reproducibility and auditability.
9. Prevent hypothetical forecasts from contaminating
   subsequent model history.

## 3. Dependencies

T34 builds upon the following previous tasks:

| Task | Dependency |
|---|---|
| T20 | Time-series problem specification |
| T21 | Temporal validation strategy |
| T22 | Feature engineering |
| T23 | Baseline forecasting |
| T24 | Evaluation metrics |
| T25 | Baseline benchmark |
| T30 | SARIMAX and XGBoost implementations |
| T31 | Hyperparameter tuning |
| T32 | Model evaluation and selection |
| T32b | BOG probability and scenario estimation |
| T33 | SHAP explainability |

T34 does not change the model selection decision from T32.

The selected primary and backup models remain provisional
until team review and independent evaluation are completed.

## 4. Model Configuration

| Property | Primary model | Backup model |
|---|---|---|
| Model name | xgboost_tuned | sarimax_tuned |
| Model family | XGBoost | SARIMAX |
| Model version | xgboost-t31-tuned-v1 | sarimax-t31-tuned-v1 |
| Configuration | reports/t31/xgboost_best.yaml | reports/t31/sarimax_best.yaml |
| Forecast horizon | 1 | 1 |

Model configurations are inherited from T31.

The model selection decision is loaded from:

`reports/t32/selection_decision.json`

Scenario evaluation does not perform hyperparameter tuning,
model reselection, or refitting between hypothetical
scenarios.

## 5. Implementation Structure

```text
configs/
    scenarios.yaml

src/petrotwin/scenarios/
    __init__.py
    market_scenarios.py
    scenario_engine.py
    bog_what_if.py
    comparison.py

src/petrotwin/evaluation/
    what_if_benchmark.py

tests/unit/
    test_market_scenarios.py
    test_scenario_engine.py
    test_bog_what_if.py
    test_scenario_comparison.py
    test_what_if_benchmark.py

reports/t34/

docs/
    T34_What_If_Scenario_Analysis.md
```

### 5.1 MarketScenarioGenerator

Responsible for:

- Generating the factorial market scenario grid.
- Applying percentage shocks to market variables.
- Preserving original market values.
- Preserving missing observations.
- Rejecting invalid shock configurations.
- Rejecting invalid market values.
- Preventing duplicate product-event inputs.

### 5.2 ScenarioEngine

Responsible for:

- Accepting fitted forecasting models.
- Constructing scenario-specific prediction inputs.
- Excluding current target and current BOG labels.
- Validating temporal boundaries.
- Producing one-step scenario forecasts.
- Matching forecasts to their baseline.
- Calculating absolute and percentage price changes.
- Identifying fallback and unavailable market shocks.

The engine does not explicitly call model fitting or
history update methods during scenario generation.

### 5.3 BOGWhatIfEngine

Responsible for:

- Reusing the historical BOG scenario estimator from T32b.
- Constructing NO_SPEND and SPEND scenarios.
- Matching historical spending amounts by product and unit.
- Preserving unsupported spending scenarios as unavailable.
- Rejecting invalid spending assumptions.
- Calculating combined market and BOG price differences.

### 5.4 Scenario Comparison

Responsible for:

- Product-level market sensitivity summaries.
- Fold-level market sensitivity summaries.
- Paired model sensitivity comparisons.
- Market interaction analysis.
- Combined BOG scenario summaries.
- Exclusion of invalid sensitivity observations.

### 5.5 What-if Benchmark

Responsible for:

- Loading the frozen development dataset.
- Validating model selection and configuration.
- Running expanding and rolling validation folds.
- Reproducing T32 baseline predictions.
- Updating model history with actual observations only.
- Generating scenario reports and metadata.

## 6. Market Scenario Design

### 6.1 Shock Levels

Brent crude oil price shocks:

- -15%
- 0%
- +15%

USD/VND exchange rate shocks:

- -2%
- 0%
- +2%

The scenario grid contains nine market scenarios.

| Scenario ID | Brent change | USD/VND change | Type |
|---|---:|---:|---|
| brent_-15_fx_-2 | -15% | -2% | Combined |
| brent_-15_fx_+0 | -15% | 0% | Brent only |
| brent_-15_fx_+2 | -15% | +2% | Combined |
| brent_+0_fx_-2 | 0% | -2% | FX only |
| brent_+0_fx_+0 | 0% | 0% | Baseline |
| brent_+0_fx_+2 | 0% | +2% | FX only |
| brent_+15_fx_-2 | +15% | -2% | Combined |
| brent_+15_fx_+0 | +15% | 0% | Brent only |
| brent_+15_fx_+2 | +15% | +2% | Combined |

The shock levels are illustrative design assumptions.

They are not estimated confidence intervals, calibrated
market forecasts, or probability-weighted scenarios.

### 6.2 Market Transformation

For an original Brent price B and percentage shock s_B:

    B_scenario = B * (1 + s_B / 100)

For an original exchange rate F and percentage shock s_F:

    F_scenario = F * (1 + s_F / 100)

Original market observations and observation dates are
preserved for audit purposes.

Missing observations are not replaced by arbitrary
scenario values.

### 6.3 Baseline

The baseline scenario is:

`brent_+0_fx_+0`

Both market variables remain unchanged.

The baseline must reproduce the corresponding T32
out-of-fold prediction.

The benchmark uses an absolute reference tolerance of
0.01 in the corresponding price unit.

## 7. Scenario Price Differences

Let P_0 denote the baseline forecast.

Let P_s denote the scenario forecast.

The signed price difference is:

    Delta_P = P_s - P_0

The percentage difference is:

    Delta_P_pct = (P_s - P_0) / P_0 * 100

The absolute magnitude is:

    Absolute_Delta_P = abs(Delta_P)

Positive values indicate an increase relative to the
model baseline.

Negative values indicate a decrease relative to the
model baseline.

These values are not forecast errors because hypothetical
scenario outcomes are not observed ground-truth prices.

## 8. Market Interaction Analysis

Combined market shocks may produce responses that differ
from the sum of individual market responses.

The interaction difference is defined as:

    Interaction =
        Delta_P_combined
        - Delta_P_Brent_only
        - Delta_P_FX_only

An interaction value of zero indicates an additive
response for the evaluated scenario.

A nonzero interaction indicates a departure from
additivity in the model response.

Interaction analysis requires valid predictions for
the combined scenario and both individual scenarios.

It does not establish economic or policy causality.

## 9. BOG What-if Simulation

### 9.1 Scenario Actions

Each market scenario is combined with two illustrative
BOG actions:

- NO_SPEND
- SPEND

Therefore:

    9 market scenarios * 2 BOG actions = 18 scenarios

per product, forecast event, and model.

### 9.2 Spending Amount Estimation

The implementation reuses the T32b
BOGScenarioEstimator.

Spending amounts are estimated using the historical
median of positive spending observations from the
training fold.

The estimator requires:

- Matching product identifiers.
- Matching price and spending units.
- Sufficient positive spending observations.
- Valid positive spending amounts.

The minimum positive training sample requirement is
inherited from the T32b configuration.

### 9.3 Illustrative Price Assumption

The retail price forecast is treated as an illustrative
NO_SPEND reference.

Let P_s be the market scenario forecast and A be the
historical assumed spending amount.

    P_NO_SPEND = P_s

    P_SPEND = P_s - A

The BOG-only difference is:

    Delta_BOG = P_SPEND - P_s

The combined difference is:

    Delta_combined = P_BOG_scenario - P_0

The selected forecasting models predict retail prices,
not independently verified pre-BOG prices.

Therefore, subtracting the assumed spending amount is
an illustrative arithmetic transformation only.

The true pre-BOG price formula has not been verified.

The implementation does not establish that the reference
price excludes previous or embedded BOG effects.

### 9.4 Unsupported Scenarios

SPEND scenarios remain unavailable when:

- Historical spending support is insufficient.
- Product or unit matching is unavailable.
- The adjusted scenario price is non-positive.

Unavailable scenario prices are represented as missing
values rather than fabricated prices.

### 9.5 BOG Probability

T34 does not re-estimate BOG action probabilities under
market shocks.

NO_SPEND and SPEND are conditional assumptions, not
predicted regulatory decisions.

CONTRIBUTE and verified NO_ACTION scenarios are not
supported by the current implementation.

## 10. Temporal Validation and Leakage Prevention

### 10.1 Development Dataset

Dataset run ID:

`28b22922e761cb08a8d8`

Development observations: 1,148.

Independent final test observations from 2026 remain
excluded from T34 model fitting and evaluation.

### 10.2 Forecast Origin

Historical forecast origin:

    effective_at_local - 1 second

The historical market availability policy uses a
prior-day observation proxy.

Historical point-in-time availability has not been
independently verified.

The benchmark must not be described as a fully verified
real-time replay.

### 10.3 Walk-forward Procedure

For each validation mode and fold:

1. Fit the BOG spending estimator using training data.
2. Fit the forecasting model using training data.
3. Process validation events chronologically.
4. Generate nine market scenarios for the current event.
5. Produce scenario forecasts from the fitted model.
6. Generate combined BOG scenarios.
7. Record scenario predictions and audit metadata.
8. Update model history using observed actuals only.
9. Continue to the next event.

Hypothetical scenario prices are never used as actual
history updates.

### 10.4 Validation Folds

| Fold | Expanding validation rows | Rolling validation rows |
|---|---:|---:|
| Fold 1 | 105 | 105 |
| Fold 2 | 118 | 118 |
| Fold 3 | 130 | 130 |
| Fold 4 | 163 | 163 |
| Total | 516 | 516 |

The benchmark contains eight validation folds and
sixteen model-fold combinations.

## 11. Sensitivity Eligibility

A market scenario is eligible for sensitivity analysis
when:

- Its forecast does not use fallback.
- Its baseline forecast does not use fallback.
- The requested Brent shock is available.
- The requested FX shock is available.

The FX staleness rule is inherited from the forecasting
model configuration.

Excluded observations remain in detailed reports.

They are not treated as zero-sensitivity observations.

Coverage is calculated as:

    Coverage = Valid_N / Total_N * 100

Paired model comparisons require both model responses
to be valid.

Combined BOG sensitivity requires a valid market
scenario and an available BOG scenario.

## 12. Benchmark Results

### 12.1 Overall Results

| Metric | Result |
|---|---:|
| Development observations | 1,148 |
| Validation modes | 2 |
| Validation folds | 8 |
| Model-fold combinations | 16 |
| Successful model-fold combinations | 16 |
| Market scenarios per observation | 9 |
| Market predictions | 18,576 |
| Baseline predictions | 2,064 |
| Paired model comparisons | 9,288 |
| Market interactions | 8,256 |
| Combined BOG scenarios | 37,152 |
| Maximum T32 reference error | 0.0 |

All sixteen model-fold combinations passed.

The unchanged market scenario reproduced the T32
reference predictions exactly in the observed run.

### 12.2 Market Sensitivity Coverage

| Mode | Model | Total | Valid | Excluded | Coverage |
|---|---|---:|---:|---:|---:|
| Expanding | XGBoost | 4644 | 4272 | 372 | 91.9897% |
| Expanding | SARIMAX | 4644 | 4044 | 600 | 87.0801% |
| Rolling | XGBoost | 4644 | 4272 | 372 | 91.9897% |
| Rolling | SARIMAX | 4644 | 4044 | 600 | 87.0801% |

Overall market sensitivity:

- Total observations: 18,576
- Valid observations: 16,632
- Excluded observations: 1,944
- Coverage: approximately 89.53%

Coverage includes baseline scenario rows.

XGBoost provides approximately 4.91 percentage points
higher sensitivity coverage than SARIMAX.

Higher coverage does not establish superior scenario
accuracy.

### 12.3 Fold-level Sensitivity Results

The following counts are identical across expanding
and rolling modes in the observed benchmark.

| Fold | Total per model | XGBoost valid | SARIMAX valid |
|---|---:|---:|---:|
| Fold 1 | 945 | 936 | 936 |
| Fold 2 | 1062 | 936 | 936 |
| Fold 3 | 1170 | 1140 | 912 |
| Fold 4 | 1467 | 1260 | 1260 |
| Total | 4644 | 4272 | 4044 |

The detailed reasons for exclusion are retained in
scenario coverage and fold audit reports.

Fallback and unavailable-shock counts may overlap.

They must not be added together as independent
exclusion counts.

### 12.4 BOG Scenario Coverage

| Metric | Count |
|---|---:|
| Combined scenarios | 37,152 |
| NO_SPEND scenarios | 18,576 |
| SPEND scenarios | 18,576 |
| Available SPEND scenarios | 8,568 |
| Unavailable SPEND scenarios | 10,008 |

Available SPEND coverage is approximately 46.12%.

Unavailable SPEND coverage is approximately 53.88%.

BOG availability does not imply valid market sensitivity,
verified policy outcomes, or accurate spending estimates.

The limited spending coverage is a major constraint of
the current scenario analysis.

## 13. Example: RON95 Market Sensitivity

The following results are obtained from the first
expanding-fold validation event.

Unit: VND/liter.

| Brent shock | FX shock | XGBoost delta | SARIMAX delta |
|---:|---:|---:|---:|
| 0% | 0% | 0.0000 | 0.0000 |
| 0% | +2% | 9.4688 | 54.3353 |
| 0% | -2% | -17.9395 | -54.3353 |
| +15% | 0% | 727.4395 | 1195.1626 |
| +15% | +2% | 727.4395 | 1249.4980 |
| +15% | -2% | 706.5762 | 1140.8273 |
| -15% | 0% | -409.5469 | -1195.1626 |
| -15% | +2% | -409.5469 | -1140.8273 |
| -15% | -2% | -427.4863 | -1249.4980 |

Both models agree on the direction of price changes
for these eight non-baseline scenarios.

SARIMAX exhibits a larger absolute response in this
example.

XGBoost exhibits asymmetric and nonlinear responses.

These observations describe one validation event only.

They must not be generalized to every product or
forecast event without examining aggregate reports.

## 14. Generated Reports

All reports are generated under:

`reports/t34/`

| Report | Purpose |
|---|---|
| fold_audit.csv | Fold and model execution audit |
| scenario_coverage.csv | Sensitivity eligibility coverage |
| baseline_reproduction.csv | T32 baseline verification |
| market_sensitivity.csv | Product-level market sensitivity |
| market_sensitivity_per_fold.csv | Fold-level sensitivity |
| model_comparison_summary.csv | Aggregated model comparison |
| market_interaction_summary.csv | Aggregated interaction analysis |
| bog_scenario_summary.csv | Aggregated BOG scenarios |
| market_predictions.csv | Detailed market forecasts |
| model_comparison.csv | Detailed paired model comparisons |
| market_interactions.csv | Detailed interaction results |
| bog_scenarios.csv | Detailed combined BOG scenarios |
| metadata.json | Configuration, hashes, and limitations |

Reports preserve model versions, scenario identifiers,
validation context, and relevant eligibility flags.

## 15. Repository Storage Policy

The following generated reports are excluded from Git
because of their size:

| File | Approximate size |
|---|---:|
| market_predictions.csv | 6.987 MB |
| model_comparison.csv | 3.598 MB |
| market_interactions.csv | 3.570 MB |
| bog_scenarios.csv | 23.081 MB |

Approximately 37.24 MB of detailed generated reports
are excluded from version control.

Compact summaries, baseline verification, fold audits,
and metadata remain tracked.

The excluded reports can be regenerated locally using
the benchmark command and the frozen dataset snapshot.

The benchmark test fixture regenerates missing reports
when the required dataset and dependencies are available.

## 16. Reproduction Instructions

Run from the repository root with the project virtual
environment activated.

### 16.1 Run Benchmark

```powershell
python -m petrotwin.evaluation.what_if_benchmark
```

Expected completion message:

```text
T34 WHAT-IF BENCHMARK PASS
```

### 16.2 Run T34 Tests

```powershell
python -m pytest `
    tests/unit/test_market_scenarios.py `
    tests/unit/test_scenario_engine.py `
    tests/unit/test_bog_what_if.py `
    tests/unit/test_scenario_comparison.py `
    tests/unit/test_what_if_benchmark.py `
    -q
```

Observed result:

```text
126 passed in 7.31s
```

### 16.3 Run Regression Tests

```powershell
python -m pytest `
    tests/unit/test_sarimax.py `
    tests/unit/test_market_alignment.py `
    tests/unit/test_xgboost.py `
    tests/unit/test_feature_engineering.py `
    tests/unit/test_benchmark_t25.py `
    tests/unit/test_model_benchmark.py `
    tests/unit/test_model_comparison.py `
    tests/unit/test_model_tuning.py `
    tests/unit/test_model_selection.py `
    tests/unit/test_metrics_t24.py `
    tests/unit/test_bog_model.py `
    tests/unit/test_bog_scenarios.py `
    tests/unit/test_bog_benchmark.py `
    tests/unit/test_shap_explainer.py `
    tests/unit/test_shap_benchmark.py `
    tests/unit/test_market_scenarios.py `
    tests/unit/test_scenario_engine.py `
    tests/unit/test_bog_what_if.py `
    tests/unit/test_scenario_comparison.py `
    tests/unit/test_what_if_benchmark.py `
    -q
```

Observed result:

```text
417 passed in 25.54s
```

The regression suite covers the selected forecasting,
evaluation, BOG, explainability, and scenario modules.

It is not a full repository-wide CI result.

## 17. Verification Checklist

- [x] Nine market scenarios implemented.
- [x] Individual market shocks implemented.
- [x] Combined market shocks implemented.
- [x] Baseline scenario implemented.
- [x] XGBoost scenario forecasting implemented.
- [x] SARIMAX scenario forecasting implemented.
- [x] BOG NO_SPEND and SPEND scenarios implemented.
- [x] Unsupported BOG scenarios preserved.
- [x] Model sensitivity comparison implemented.
- [x] Market interaction analysis implemented.
- [x] Fallback exclusion implemented.
- [x] Missing market shock handling implemented.
- [x] Actual target exclusion tested.
- [x] Input immutability tested.
- [x] Historical state preservation smoke-tested.
- [x] Expanding validation completed.
- [x] Rolling validation completed.
- [x] All 16 model-fold combinations passed.
- [x] T32 baseline reproduced.
- [x] 126 T34 tests passed.
- [x] 417 selected regression tests passed.
- [x] Report metadata generated.
- [x] Independent final test remains locked.
- [ ] Team review completed.
- [ ] Full repository CI verified.
- [ ] Production deployment approved.

## 18. Limitations

1. Market shock magnitudes are illustrative assumptions.

2. Historical market point-in-time availability has not
   been independently verified.

3. Historical forecast origins use an effective-time
   proxy rather than verified announcement timestamps.

4. Scenario results do not have observed counterfactual
   ground-truth prices.

5. Scenario price differences are not causal estimates.

6. BOG spending assumptions are estimated from historical
   positive training observations.

7. The pre-BOG retail price formula is not verified.

8. BOG is not a direct predictor in the selected
   XGBoost model.

9. BOG probabilities are not re-estimated under market
   shocks.

10. More than half of SPEND scenarios are unavailable.

11. The benchmark evaluates one-step scenarios only.

12. The independent final test remains locked.

13. Benchmark row-count expectations are specific to
    the current frozen dataset and validation design.

14. Detailed report regeneration requires the local
    dataset snapshot and compatible dependencies.

15. Individual reporting save flags are not currently
    implemented as independent output switches.

16. Full repository CI has not been verified.
    Previous Windows test collection encountered
    platform-specific fcntl dependencies in ingestion
    modules.

17. Model state preservation was smoke-tested, but
    arbitrary external model implementations are not
    guaranteed to be side-effect free.

18. Fuel oil remains included for compatibility with
    T32 prediction keys. Its unit ambiguity requires
    separate consideration when interpreting results.

19. Production readiness has not been established.

## 19. Integration Handoff

The scenario package exposes:

- MarketScenarioGenerator
- ScenarioEngine
- BOGWhatIfEngine
- summarize_market_scenarios
- compare_model_sensitivity
- calculate_market_interactions
- summarize_bog_scenarios

These interfaces can support subsequent packaging and
integration work.

Downstream consumers should preserve:

- Model name and version.
- Forecast origin.
- Product and unit identifiers.
- Scenario identifiers.
- Baseline forecasts.
- Sensitivity eligibility flags.
- BOG availability flags.
- Assumption and limitation metadata.

Scenario outputs must be stored and displayed separately
from actual retail prices and operational forecasts.

Integration with continuous event-driven forecasting,
backend APIs, and dashboard components requires further
work and interface review.

## 20. Conclusion

T34 implements a reproducible development-stage
what-if scenario analysis framework for PetroTwin.

The benchmark generated 18,576 market predictions and
37,152 combined BOG scenarios across sixteen model-fold
combinations.

All baseline predictions reproduced the T32 reference
with a maximum absolute difference of 0.0.

The implementation passed 126 T34 tests and 417 selected
regression tests.

The framework supports conditional model sensitivity
analysis while preserving explicit limitations regarding
market availability, BOG assumptions, causal
interpretation, and production readiness.

T34 implementation and local verification are complete.

The task remains pending team review and integration
approval.


---

## Audit Remediation & Linux Verification Update

- **Alignment with T32 Selection & Linux Reproducibility**: Updated `configs/scenarios.yaml` and `src/petrotwin/evaluation/what_if_benchmark.py` for `primary_model = sarimax_tuned` and `backup_model = xgboost_tuned`; all 16 model-fold combinations reproduce T32 baseline predictions with `reference_error = 0.00000000`.
- **Configurable Multi-Level BOG Calibration Grid**: Added `BOGWhatIfEngine.run_calibration_grid()` (`src/petrotwin/scenarios/bog_what_if.py`) supporting configurable hypothetical `SPEND` (`0, 150, 300, 500, 700` VND/L) and `CONTRIBUTE` (`300` VND/L) levels with strict bounds validation, non-positive price rejection, and explicit `scenario_only = true`, `causal_interpretation = false` flags, persisted to `reports/t34/bog_calibration_grid.csv`.
