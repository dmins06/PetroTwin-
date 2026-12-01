
"""Verified model package loading for T35."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import joblib

from petrotwin.models.xgboost import XGBoostModel
from petrotwin.models.sarimax import SARIMAXModel

from petrotwin.models.bog import (
    BOGProbabilityModel,
    BOGScenarioEstimator,
)

from petrotwin.models.packaging.manifest import (
    SCHEMA_VERSION,
    read_json,
    validate_filename,
    verify_dependencies,
    verify_artifact_hashes,
)


MODEL_TYPES = {
    "primary": XGBoostModel,
    "backup": SARIMAXModel,
    "bog_probability": BOGProbabilityModel,
    "bog_scenario": BOGScenarioEstimator,
}


ARTIFACT_NAMES = {
    "primary": "xgboost.joblib",
    "backup": "sarimax.joblib",
    "bog_probability": "bog_probability.joblib",
    "bog_scenario": "bog_scenario.joblib",
}


@dataclass
class LoadedModelPackage:
    """Container for verified fitted models."""

    package_dir: Path

    manifest: dict

    feature_schema: dict

    dependencies: dict

    models: dict

    @property
    def package_id(self) -> str:

        return self.manifest["package_id"]

    @property
    def package_version(self) -> str:

        return self.manifest["package_version"]

    @property
    def primary(self):

        return self.models["primary"]

    @property
    def backup(self):

        return self.models["backup"]

    @property
    def bog_probability(self):

        return self.models["bog_probability"]

    @property
    def bog_scenario(self):

        return self.models["bog_scenario"]

    def get_model(self, role: str):

        if role not in self.models:

            raise ValueError(
                f"Unknown model role: {role}"
            )

        return self.models[role]


def validate_manifest(manifest: dict) -> None:
    """Validate the supported development package."""

    if manifest.get("schema_version") != SCHEMA_VERSION:

        raise ValueError(
            "Unsupported manifest schema."
        )

    if manifest.get("package_status") != (
        "development_candidate"
    ):

        raise ValueError(
            "Unsupported package status."
        )

    if manifest.get("serialization") != "joblib":

        raise ValueError(
            "Unsupported serialization method."
        )

    if manifest.get("package_id") != "petrotwin-m4-v1":

        raise ValueError(
            "Unexpected package identifier."
        )

    if manifest.get("package_version") != "1.0.0":

        raise ValueError(
            "Unsupported package version."
        )

    required_flags = {
        "final_test_locked": True,
        "independent_test_evaluated": False,
        "point_in_time_verified": False,
        "causal_interpretation": False,
        "bog_calibration_verified": False,
        "pre_bog_formula_verified": False,
        "team_review_completed": False,
        "production_ready": False,
    }

    for key, expected in required_flags.items():

        if manifest.get(key) is not expected:

            raise ValueError(
                f"Invalid manifest policy: {key}"
            )

    dataset = manifest["dataset"]

    if dataset["training_cutoff_exclusive"] != (
        "2026-01-01"
    ):

        raise ValueError(
            "Unexpected training cutoff."
        )

    if dataset["training_scope"] != (
        "full_development"
    ):

        raise ValueError(
            "Unexpected training scope."
        )

    if manifest["training"]["training_n"] != 1148:

        raise ValueError(
            "Unexpected training row count."
        )

    if manifest["forecast"]["horizon"] != 1:

        raise ValueError(
            "Unsupported forecast horizon."
        )

    artifacts = manifest["artifacts"]

    expected_files = {
        *ARTIFACT_NAMES.values(),
        "feature_schema.json",
        "requirements.json",
        "model_card.md",
    }

    if set(artifacts) != expected_files:

        raise ValueError(
            "Missing or unexpected package artifacts."
        )

    for filename in artifacts:

        validate_filename(filename)

    for role, filename in ARTIFACT_NAMES.items():

        metadata = manifest["models"][role]

        if metadata.get("artifact") != filename:

            raise ValueError(
                f"Artifact mapping mismatch: {role}"
            )

        if metadata.get("is_fitted") is not True:

            raise ValueError(
                f"Unfitted model declared: {role}"
            )

    expected_versions = {
        "primary": "xgboost-t31-tuned-v1",
        "backup": "sarimax-t31-tuned-v1",
        "bog_scenario": "bog-scenario-median-v1",
    }

    for role, expected in expected_versions.items():

        actual = manifest["models"][role][
            "model_version"
        ]

        if actual != expected:

            raise ValueError(
                f"Unexpected model version: {role}"
            )


def validate_loaded_model(
    role: str,
    model,
    metadata: dict,
) -> None:
    """Check model type and fitted state."""

    expected_type = MODEL_TYPES[role]

    if type(model) is not expected_type:

        raise TypeError(
            f"Unexpected model type: {role}"
        )

    if not getattr(model, "is_fitted_", False):

        raise RuntimeError(
            f"Loaded model is not fitted: {role}"
        )

    if role != "bog_scenario":

        if model.model_version != metadata[
            "model_version"
        ]:

            raise ValueError(
                f"Loaded model version mismatch: {role}"
            )

    if role in {"primary", "backup"}:

        if not model.histories_:

            raise ValueError(
                f"Missing model history: {role}"
            )

    if role == "primary":

        if model.model_ is None:

            raise ValueError(
                "Missing XGBoost estimator."
            )

        if not model.input_feature_names_:

            raise ValueError(
                "Missing XGBoost feature names."
            )

    if role == "backup":

        if not model.models_:

            raise ValueError(
                "No fitted SARIMAX products."
            )

    if role == "bog_probability":

        if model.labeled_n_ != metadata["labeled_n"]:

            raise ValueError(
                "BOG labeled count mismatch."
            )

        if model.unlabeled_n_ != metadata["unlabeled_n"]:

            raise ValueError(
                "BOG unlabeled count mismatch."
            )

        if (
            not model.used_fallback_
            and model.pipeline_ is None
        ):

            raise ValueError(
                "Missing BOG probability pipeline."
            )

    if role == "bog_scenario":

        if len(model.amounts_) != metadata[
            "supported_product_unit_pairs"
        ]:

            raise ValueError(
                "BOG scenario amount count mismatch."
            )


def load_model_package(
    package_dir: str | Path,
    *,
    trusted: bool = False,
    allow_unverified: bool = False,
) -> LoadedModelPackage:

    """Load a trusted package after integrity checks.

    Joblib is unsafe for untrusted serialized artifacts.
    Hash verification does not authenticate the publisher.
    """

    if trusted is not True:

        raise PermissionError(
            "Explicit trust is required to load "
            "Joblib artifacts."
        )

    root = Path(package_dir)

    if root.is_symlink() or not root.is_dir():

        raise FileNotFoundError(
            f"Invalid package directory: {root}"
        )

    manifest_path = root / "manifest.json"

    if manifest_path.is_symlink():

        raise ValueError(
            "Manifest symlinks are not supported."
        )

    manifest = read_json(manifest_path)

    validate_manifest(manifest)
    verification = manifest.get("verification", {})

    if not isinstance(verification, dict):
        raise ValueError(
            "Invalid package verification metadata."
        )

    if allow_unverified is not True:

        if (
            verification.get("status") != "PASS"
            or verification.get("roundtrip_verified") is not True
        ):
            raise ValueError(
                "Package roundtrip verification is incomplete."
            )

    verify_artifact_hashes(
        root,
        manifest["artifacts"],
    )

    dependencies = read_json(
        root / "requirements.json"
    )

    if dependencies != manifest["dependencies"]:

        raise ValueError(
            "Dependency metadata mismatch."
        )

    verify_dependencies(dependencies)

    feature_schema = read_json(
        root / "feature_schema.json"
    )

    if feature_schema.get("schema_version") != (
        "petrotwin-feature-schema-v1"
    ):

        raise ValueError(
            "Unsupported feature schema."
        )

    if feature_schema.get("package_id") != (
        manifest["package_id"]
    ):

        raise ValueError(
            "Feature schema package mismatch."
        )

    models = {}

    for role, filename in ARTIFACT_NAMES.items():

        model = joblib.load(
            root / filename
        )

        validate_loaded_model(
            role,
            model,
            manifest["models"][role],
        )

        models[role] = model

    if list(
        models["primary"].input_feature_names_
    ) != feature_schema["models"]["primary"][
        "transformed_feature_names"
    ]:

        raise ValueError(
            "XGBoost feature schema mismatch."
        )

    if list(
        models["bog_probability"].feature_columns
    ) != feature_schema["models"]["bog_probability"][
        "required_feature_columns"
    ]:

        raise ValueError(
            "BOG feature schema mismatch."
        )

    return LoadedModelPackage(
        package_dir=root,
        manifest=manifest,
        feature_schema=feature_schema,
        dependencies=dependencies,
        models=models,
    )
