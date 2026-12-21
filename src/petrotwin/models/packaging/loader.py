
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

from petrotwin.models.packaging.compatibility import (
    CompatibilityProfile,
    check_manifest_structure,
    check_model_version,
    check_profile_invariants,
    resolve_profile,
)
from petrotwin.models.packaging.manifest import (
    SCHEMA_VERSION,
    read_json,
    validate_filename,
    verify_dependencies,
    verify_artifact_hashes,
)


FAMILY_TYPES = {
    "xgboost": XGBoostModel,
    "sarimax": SARIMAXModel,
}

FAMILY_ARTIFACTS = {
    "xgboost": "xgboost.joblib",
    "sarimax": "sarimax.joblib",
}

FAMILY_VERSIONS = {
    "xgboost": "xgboost-t31-tuned-v1",
    "sarimax": "sarimax-t31-tuned-v1",
}

FIXED_MODEL_TYPES = {
    "bog_probability": BOGProbabilityModel,
    "bog_scenario": BOGScenarioEstimator,
}

FIXED_ARTIFACTS = {
    "bog_probability": "bog_probability.joblib",
    "bog_scenario": "bog_scenario.joblib",
}

REQUIRED_ROLES = (
    "primary",
    "backup",
    "bog_probability",
    "bog_scenario",
)


def _expected_role_spec(role: str, metadata: dict) -> tuple[type, str, str | None]:
    if role in ("primary", "backup"):
        family = metadata.get("model_family")
        if family not in FAMILY_TYPES:
            raise ValueError(f"Unsupported model family for {role}: {family}")
        return FAMILY_TYPES[family], FAMILY_ARTIFACTS[family], None
    if role == "bog_probability":
        return FIXED_MODEL_TYPES[role], FIXED_ARTIFACTS[role], None
    if role == "bog_scenario":
        return FIXED_MODEL_TYPES[role], FIXED_ARTIFACTS[role], "bog-scenario-median-v1"
    raise ValueError(f"Unsupported model role: {role}")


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


def validate_manifest(manifest: dict) -> CompatibilityProfile:
    """Validate a manifest against exactly one explicit compatibility profile.

    Returns the resolved profile. Raises ``ValueError`` (``PackageCompatibilityError``)
    for malformed manifests, unsupported identities/versions, or policy violations.
    """

    check_manifest_structure(manifest)

    if manifest.get("schema_version") != SCHEMA_VERSION:

        raise ValueError(
            "Unsupported manifest schema."
        )

    if manifest.get("serialization") != "joblib":

        raise ValueError(
            "Unsupported serialization method."
        )

    # Identity + semantic version + package_status are resolved by an explicit profile
    profile = resolve_profile(manifest)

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

    check_profile_invariants(manifest, profile)

    if manifest["forecast"].get("horizon") != 1:

        raise ValueError(
            "Unsupported forecast horizon."
        )

    artifacts = manifest["artifacts"]

    expected_files = {
        *FAMILY_ARTIFACTS.values(),
        *FIXED_ARTIFACTS.values(),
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

    for role in REQUIRED_ROLES:

        metadata = manifest["models"][role]

        _, filename, _ = _expected_role_spec(role, metadata)

        if metadata.get("artifact") != filename:

            raise ValueError(
                f"Artifact mapping mismatch: {role}"
            )

        if metadata.get("is_fitted") is not True:

            raise ValueError(
                f"Unfitted model declared: {role}"
            )

        check_model_version(profile, role, metadata)

    return profile


def validate_loaded_model(
    role: str,
    model,
    metadata: dict,
) -> None:
    """Check model type and fitted state."""

    expected_type, _, _ = _expected_role_spec(role, metadata)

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

    if metadata.get("model_family") == "xgboost":

        if model.model_ is None:

            raise ValueError(
                "Missing XGBoost estimator."
            )

        if not model.input_feature_names_:

            raise ValueError(
                "Missing XGBoost feature names."
            )

    if metadata.get("model_family") == "sarimax":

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
    expected_package_id: str | None = None,
    expected_package_version: str | None = None,
) -> LoadedModelPackage:

    """Load a trusted package after integrity checks.

    Joblib is unsafe for untrusted serialized artifacts.
    Hash verification does not authenticate the publisher.

    When ``expected_package_id`` / ``expected_package_version`` are provided (e.g. from the
    persistent ``model_registry``), the manifest identity must match exactly.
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

    if expected_package_id is not None and manifest["package_id"] != expected_package_id:
        raise ValueError(
            "Package identity mismatch: "
            f"expected {expected_package_id!r}, found {manifest['package_id']!r}."
        )
    if (
        expected_package_version is not None
        and manifest["package_version"] != expected_package_version
    ):
        raise ValueError(
            "Package version mismatch: "
            f"expected {expected_package_version!r}, found {manifest['package_version']!r}."
        )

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

    for role in REQUIRED_ROLES:

        metadata = manifest["models"][role]
        _, filename, _ = _expected_role_spec(role, metadata)

        model = joblib.load(
            root / filename
        )

        validate_loaded_model(
            role,
            model,
            metadata,
        )

        models[role] = model

    for role in ("primary", "backup"):
        if manifest["models"][role].get("model_family") == "xgboost":
            if list(
                models[role].input_feature_names_
            ) != feature_schema["models"][role][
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
