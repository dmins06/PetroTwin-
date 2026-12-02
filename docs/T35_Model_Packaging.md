
# T35 - Model Packaging

## 1. Task Information

| Field | Value |
|---|---|
| Task | T35 |
| Owner | M4 - ML and Explainability |
| Package ID | petrotwin-m4-v1 |
| Package version | 1.0.0 |
| Implementation status | Completed |
| Development verification | Passed |
| Team review | Pending |
| Production ready | No |

## 2. Objective

T35 packages the selected forecasting models,
BOG components, feature definitions, runtime
dependencies and verification metadata into a
reproducible development-stage model package.

The package provides a unified loading and inference
interface for downstream PetroTwin integration.

T35 reuses the model configurations and evaluation
decisions established in T30-T34.

No additional hyperparameter tuning, model reselection
or independent final-test evaluation is performed.

## 3. Previous Task Dependencies

| Task | Contribution |
|---|---|
| T30 | SARIMAX and XGBoost implementation |
| T31 | Hyperparameter tuning |
| T32 | Model evaluation and selection |
| T32b | BOG probability and scenarios |
| T33 | SHAP explainability |
| T34 | Market what-if scenario analysis |

## 4. Model Selection

| Role | Model |
|---|---|
| Primary | XGBoost tuned |
| Backup | SARIMAX tuned |
| Operational fallback | Naive Persistence |
| BOG probability | Logistic Regression |
| BOG scenario | Historical Positive Median |

The selected primary model is based on the lowest
pooled expanding-window MAE from T32.

SARIMAX is retained as the backup because of its
competitive performance and rolling-window robustness.

The selection remains pending team review.

Automatic primary-to-backup switching is not
implemented by the package.

## 5. Training Dataset

| Field | Value |
|---|---|
| Dataset run ID | 28b22922e761cb08a8d8 |
| Training scope | Full development |
| Training observations | 1148 |
| Product count | 9 |
| Training start | 2018-08-22 |
| Training end | 2025-12-31 15:00:00 +07:00 |
| Exclusive cutoff | 2026-01-01 |
| Final test locked | True |
| Independent test evaluated | False |

BOG training contains:

- 349 NO_SPEND labels.
- 111 SPEND labels.
- 688 unknown labels.
- 460 supervised observations.

Unknown BOG labels are not converted into NO_SPEND.

## 6. Implementation Structure

    configs/
        model_package.yaml

    src/petrotwin/models/packaging/
        __init__.py
        manifest.py
        builder.py
        loader.py
        inference.py
        verification.py

    tests/unit/
        test_model_package.py
        test_model_loader.py
        test_package_inference.py

    docs/
        MODEL_CARD.md
        T35_Model_Packaging.md

    reports/t35/
        metadata.json
        package_summary.json
        roundtrip_verification.json

## 7. Component Responsibilities

### 7.1 Configuration

configs/model_package.yaml defines:

- Package identity and version.
- Development training cutoff.
- Selected model configurations.
- Serialization settings.
- Forecast input requirements.
- Verification tolerances.
- Dependency requirements.
- Safety policies and limitations.

### 7.2 Manifest

manifest.py provides:

- Configuration validation.
- Model selection validation.
- Input provenance hashes.
- Artifact SHA-256 hashes.
- Runtime dependency metadata.
- Git revision and working-tree metadata.
- JSON serialization.
- Package manifest construction.

### 7.3 Builder

builder.py provides:

- Development dataset loading.
- Training metadata generation.
- Selected price model fitting.
- BOG feature preparation.
- BOG model fitting.
- Model serialization.
- Feature schema generation.
- Model metadata generation.
- Synthetic forecast event construction.
- Package verification.
- Local package publication.
- T35 report generation.

The package is constructed in a temporary staging
directory before publication.

Existing package directories are protected against
silent overwrite.

### 7.4 Loader

loader.py provides:

- Explicit trust confirmation.
- Manifest validation.
- Artifact integrity verification.
- Runtime dependency compatibility checks.
- Feature schema validation.
- Fitted model loading.
- Model role access.

Packages without successful round-trip verification
are rejected by default.

The builder explicitly enables temporary unverified
loading for its internal verification stage.

Joblib artifacts must only be loaded from trusted
sources.

### 7.5 Inference

inference.py provides the PackageInference interface:

- predict_price
- predict_bog_probability
- predict_bog_scenario
- explain_price
- run_market_scenarios

The price inference interface validates required
columns, rejects current target columns and preserves
actual model history.

BOG probability inference requires engineered features.

SHAP and market scenario engines are initialized
after model loading.

### 7.6 Verification

verification.py provides:

- Synthetic BOG feature construction.
- Prediction comparison.
- BOG probability round-trip verification.
- BOG scenario round-trip verification.
- Complete package round-trip verification.
- SHAP additivity verification.
- Market scenario verification.
- History preservation checks.
- Input immutability checks.

## 8. Package Build Workflow

1. Load and validate package configuration.
2. Validate the proposed model selection.
3. Load the development dataset.
4. Fit the selected models.
5. Generate model metadata and feature schema.
6. Serialize fitted model components.
7. Generate package documentation and dependencies.
8. Generate the initial manifest.
9. Load the temporary package.
10. Execute round-trip verification.
11. Finalize the manifest.
12. Load the verified package with the strict loader.
13. Publish the local package.
14. Export T35 reports.

## 9. Build Instructions

Run from the repository root with the project
environment and required development data available:

    python -m petrotwin.models.packaging.builder

An alternative configuration can be supplied:

    python -m petrotwin.models.packaging.builder --config configs/model_package.yaml

Expected completion message:

    T35 MODEL PACKAGE BUILD PASS

The builder rejects an existing package directory.

Do not overwrite or remove an existing package
without preserving any required artifacts.

## 10. Generated Model Package

Default output directory:

    artifacts/models/petrotwin-m4-v1/

Package contents:

| File | Purpose |
|---|---|
| xgboost.joblib | Primary forecasting model |
| sarimax.joblib | Backup forecasting model |
| bog_probability.joblib | BOG probability model |
| bog_scenario.joblib | BOG scenario estimator |
| manifest.json | Provenance and integrity metadata |
| feature_schema.json | Input and feature definitions |
| requirements.json | Runtime dependency metadata |
| model_card.md | Model documentation |

The initial verified local build produced eight
package files with a total size of 883813 bytes.

The exact package size and artifact hashes may
vary between builds.

Generated binary model artifacts are not committed
to Git.

## 11. Package Usage

### 11.1 Load Package

    from petrotwin.models.packaging.loader import (
        load_model_package,
    )

    from petrotwin.models.packaging.inference import (
        PackageInference,
    )

    package = load_model_package(
        "artifacts/models/petrotwin-m4-v1",
        trusted=True,
    )

    inference = PackageInference(package)

Only use trusted=True for artifacts from a trusted
source.

### 11.2 Price Forecasting

    primary_predictions = inference.predict_price(
        forecast_inputs,
        role="primary",
    )

    backup_predictions = inference.predict_price(
        forecast_inputs,
        role="backup",
    )

The forecast_inputs DataFrame must contain:

- product_id
- effective_at_local
- brent_usd_per_barrel
- usd_vnd_rate
- brent_observation_date
- fx_observation_date

unit_code is optional metadata for price inference.

Inputs must represent one forecast event with
unique products.

Current target values must not be included.

### 11.3 BOG Probability

    probabilities = inference.predict_bog_probability(
        engineered_bog_features,
    )

Required feature definitions are recorded in
feature_schema.json.

Raw-input BOG feature generation is not integrated
into the packaged inference interface.

### 11.4 BOG Scenario

    scenarios = inference.predict_bog_scenario(
        bog_forecast_inputs,
    )

The input must contain the required forecast
metadata, predicted price and spending probability.

### 11.5 SHAP Explainability

    local, features = inference.explain_price(
        forecast_inputs,
    )

### 11.6 Market What-if Scenarios

    scenarios = inference.run_market_scenarios(
        forecast_inputs,
        role="primary",
    )

The scenario engine evaluates nine combinations
of Brent and USD/VND changes.

The development scenario engine retains its
development-period restrictions.

The variables in these usage examples represent
caller-provided DataFrames.

## 12. Round-trip Verification Results

Synthetic event:

    2025-12-31 18:00:00 +07:00

Representative products:

- diesel_005s_ii
- gasoline_e5_ron92_ii
- gasoline_ron95_iii
- kerosene_ko

| Component | Maximum absolute error | Status |
|---|---:|---|
| XGBoost | 0.0 | PASS |
| SARIMAX | 0.0 | PASS |
| BOG probability | 0.0 | PASS |
| BOG scenario | 0.0 | PASS |

Price and BOG scenario absolute tolerance: 0.01.

BOG probability absolute tolerance: 1e-10.

Relative tolerance: 0.0.

### 12.1 Explainability Verification

| Metric | Value |
|---|---:|
| Local explanations | 4 |
| Feature explanations | 172 |
| Maximum additivity error | 0.005472242832183838 |
| Additivity tolerance | 0.1 |
| Status | PASS |

### 12.2 Market Scenario Verification

| Model | Scenario count | Prediction rows |
|---|---:|---:|
| XGBoost | 9 | 36 |
| SARIMAX | 9 | 36 |
| Total | - | 72 |

### 12.3 Safety Verification

| Check | Status |
|---|---|
| Current target rejection | PASS |
| History preservation | PASS |
| Input immutability | PASS |
| Strict loader | PASS |
| Overwrite protection | PASS |
| Original package preservation during rebuild | PASS |

Round-trip verification demonstrates serialization
consistency and inference functionality.

It does not measure independent forecasting accuracy.

## 13. Testing Results

### 13.1 T35 Tests

| Test file | Passed |
|---|---:|
| test_model_package.py | 63 |
| test_model_loader.py | 51 |
| test_package_inference.py | 69 |
| Total | 183 |

Combined result:

    183 passed in 14.45s

### 13.2 Regression Tests

| Test group | Passed |
|---|---:|
| Previous selected regression suite | 417 |
| T35 tests | 183 |
| Total | 600 |

Combined result:

    600 passed in 39.99s

Failed: 0.

Skipped: 0.

The selected regression suite covers the relevant
M3 and M4 modeling, evaluation, explainability,
scenario and packaging components.

### 13.3 Test Environment

- Operating system: Windows.
- Python: 3.13.7.
- Pytest: 9.2.0.

Package loading and inference tests require locally
generated model artifacts and relevant development
data.

These tests may be skipped or require additional
setup in environments without those artifacts.

The complete repository-wide unit test suite was
not executed because of previously identified
Windows compatibility issues involving fcntl.

Linux CI verification remains pending.

## 14. Generated Reports

| Report | Description |
|---|---|
| package_summary.json | Package build summary |
| roundtrip_verification.json | Verification results |
| metadata.json | Package manifest metadata |

Reports are stored under:

    reports/t35/

## 15. Security and Reproducibility

The package records:

- Model versions.
- Dataset provenance.
- Training cutoff.
- Input configuration hashes.
- Artifact SHA-256 hashes.
- Runtime dependency versions.
- Creation timestamp.
- Git revision.
- Git working-tree status.

Artifact hashes provide integrity checks but do not
authenticate the package publisher.

Runtime dependency compatibility is required.

The initial package was built during development
before the final T35 commit.

Its Git metadata must be interpreted accordingly.

## 16. Known Limitations

- Model selection remains pending team review.
- Independent final test remains locked.
- Historical point-in-time availability is unverified.
- Historical forecast origins use a retrospective proxy.
- Validation metrics are inherited from previous tasks.
- BOG probability calibration is unverified.
- BOG scenarios use illustrative assumptions.
- SHAP and what-if outputs are not causal estimates.
- Automatic primary-to-backup switching is not implemented.
- Continuous forecasting integration remains pending.
- SHAP and scenario verification checks functionality,
  not complete pre/post serialization equivalence.
- Package verification does not cover every product
  and every possible fallback condition.
- The full repository-wide test suite remains unverified.
- Package publication and report publication are not
  a single atomic transaction.
- Production readiness has not been established.

## 17. Deliverables

- Model package configuration.
- Manifest utilities.
- Model package builder.
- Model package loader.
- Packaged inference interface.
- Round-trip verification utilities.
- Model Card.
- Three T35 test files.
- Three T35 reports.
- T35 implementation documentation.

## 18. Conclusion

T35 implementation and selected regression testing
have been completed successfully.

The model package provides a verified development
candidate for downstream PetroTwin integration.

The independent final test remains locked.

Team review, live integration and production
approval remain pending.


---

## Audit Remediation & Linux Verification Update

- **Config-Driven Role Dispatch**: Updated `configs/model_package.yaml`, `builder.py`, `loader.py`, and `inference.py` to dispatch `primary` (`sarimax_tuned` / `sarimax.joblib`) and `backup` (`xgboost_tuned` / `xgboost.joblib`) by `model_family`, while TreeSHAP automatically targets the packaged `xgboost` role.
- **OS-Independent Manifest Hashing**: Text files (`.yaml`, `.json`, `.csv`, `.md`) normalize CRLF/LF before SHA-256 hashing; binary `.joblib` artifacts retain exact raw-byte SHA-256 verification.
- **Reproducible Package Build for M5 Handover**: Binary `.joblib` artifacts under `artifacts/models/` are excluded from Git by `.gitignore` to keep the repository lightweight. M5 can deterministically rebuild and verify the exact package (`artifacts/models/petrotwin-m4-v1`) on Linux without retraining/tuning changes via:
  ```bash
  PYTHONPATH=src python3 -m petrotwin.models.packaging.builder
  ```
  and load it directly via `load_model_package("artifacts/models/petrotwin-m4-v1", trusted=True)` + `PackageInference(package)` with zero retraining.
