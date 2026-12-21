"""Explicit model-package version compatibility policy for the PetroTwin loader.

The loader never accepts an arbitrary ``package_id`` / ``package_version``. Every manifest
must resolve to exactly one *compatibility profile* that declares:

- which package identifiers are allowed (exact match or anchored regex),
- which semantic versions are allowed (exact allow-list or supported major versions),
- which ``package_status`` values are allowed,
- which fitted model versions are allowed per model family,
- frozen dataset/training invariants (T35) or minimum provenance requirements (retrain).

Profiles:

``t35-development``  The frozen T33/T35 development package (``petrotwin-m4-v1`` @ ``1.0.0``).
                     All historical invariants (cutoff 2026-01-01, full_development scope,
                     training_n == 1148, tuned model versions) are enforced unchanged.

``retrain-v2``       Packages produced by the event-driven retrain orchestrator. Requires
                     semantic version major ``2``, ``package_status == "retrain_candidate"``,
                     the declared ``compatibility.loader_contract`` and dataset provenance.
                     It can never reuse the reserved T35 identifier.

Integrity checks (artifact SHA-256, dependency pinning, feature schema, fitted-model type
checks) remain mandatory for every profile and are enforced by ``loader.py``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date

LOADER_CONTRACT = "petrotwin-loader-v1"
T35_PACKAGE_ID = "petrotwin-m4-v1"

_SEMVER_RE = re.compile(
    r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)(?:-([0-9A-Za-z]+(?:\.[0-9A-Za-z-]+)*))?$"
)
_PRERELEASE_TOKEN_RE = re.compile(r"^[0-9A-Za-z-]+$")


class PackageCompatibilityError(ValueError):
    """Raised when a manifest does not match any supported compatibility profile."""


@dataclass(frozen=True)
class SemVer:
    major: int
    minor: int
    patch: int
    prerelease: str | None = None


def parse_semver(value: object) -> SemVer:
    """Parse a strict semantic version (``MAJOR.MINOR.PATCH[-prerelease]``)."""
    if not isinstance(value, str):
        raise PackageCompatibilityError("Malformed package version (expected string).")
    match = _SEMVER_RE.fullmatch(value.strip())
    if match is None or value != value.strip():
        raise PackageCompatibilityError(f"Malformed package version: {value!r}")
    major, minor, patch, pre = match.groups()
    if pre is not None and not all(_PRERELEASE_TOKEN_RE.fullmatch(t) for t in pre.split(".")):
        raise PackageCompatibilityError(f"Malformed package version prerelease: {value!r}")
    return SemVer(int(major), int(minor), int(patch), pre)


@dataclass(frozen=True)
class CompatibilityProfile:
    name: str
    package_id_pattern: re.Pattern[str]
    allowed_statuses: frozenset[str]
    family_versions: dict[str, frozenset[str]]
    bog_scenario_versions: frozenset[str]
    exact_versions: frozenset[str] | None = None
    supported_major_versions: frozenset[int] = frozenset()
    forbidden_package_ids: frozenset[str] = frozenset()
    frozen_dataset: dict[str, object] | None = None
    frozen_training_n: int | None = None
    allowed_training_scopes: frozenset[str] = frozenset()
    min_training_n: int = 1
    require_loader_contract: bool = False
    extra: dict[str, object] = field(default_factory=dict)

    def matches_identity(self, package_id: str) -> bool:
        return (
            package_id not in self.forbidden_package_ids
            and self.package_id_pattern.fullmatch(package_id) is not None
        )

    def check_version(self, package_version: str) -> None:
        semver = parse_semver(package_version)
        if self.exact_versions is not None:
            if package_version not in self.exact_versions:
                raise PackageCompatibilityError("Unsupported package version.")
            return
        if semver.major not in self.supported_major_versions:
            raise PackageCompatibilityError(
                f"Unsupported package version major {semver.major} for profile {self.name}."
            )


T35_DEVELOPMENT_PROFILE = CompatibilityProfile(
    name="t35-development",
    package_id_pattern=re.compile(re.escape(T35_PACKAGE_ID)),
    allowed_statuses=frozenset({"development_candidate"}),
    family_versions={
        "xgboost": frozenset({"xgboost-t31-tuned-v1"}),
        "sarimax": frozenset({"sarimax-t31-tuned-v1"}),
    },
    bog_scenario_versions=frozenset({"bog-scenario-median-v1"}),
    exact_versions=frozenset({"1.0.0"}),
    frozen_dataset={
        "training_cutoff_exclusive": "2026-01-01",
        "training_scope": "full_development",
    },
    frozen_training_n=1148,
)

RETRAIN_V2_PROFILE = CompatibilityProfile(
    name="retrain-v2",
    package_id_pattern=re.compile(r"petrotwin-(?:m4|candidate)-[a-z0-9][a-z0-9-]{1,62}"),
    allowed_statuses=frozenset({"retrain_candidate"}),
    family_versions={
        "xgboost": frozenset({"xgboost-t31-tuned-v1", "xgboost-v1"}),
        "sarimax": frozenset({"sarimax-t31-tuned-v1", "sarimax-v1"}),
    },
    bog_scenario_versions=frozenset({"bog-scenario-median-v1"}),
    supported_major_versions=frozenset({2}),
    forbidden_package_ids=frozenset({T35_PACKAGE_ID}),
    allowed_training_scopes=frozenset({"rolling_retrain", "full_development"}),
    min_training_n=500,
    require_loader_contract=True,
)

SUPPORTED_PROFILES: tuple[CompatibilityProfile, ...] = (
    T35_DEVELOPMENT_PROFILE,
    RETRAIN_V2_PROFILE,
)


def _require_mapping(manifest: dict, key: str) -> dict:
    value = manifest.get(key)
    if not isinstance(value, dict):
        raise PackageCompatibilityError(f"Malformed manifest: '{key}' must be an object.")
    return value


def check_manifest_structure(manifest: object) -> None:
    """Reject malformed manifests before any policy evaluation."""
    if not isinstance(manifest, dict):
        raise PackageCompatibilityError("Malformed manifest: expected JSON object.")
    for key in ("package_id", "package_version", "package_status", "schema_version"):
        if not isinstance(manifest.get(key), str) or not manifest.get(key):
            raise PackageCompatibilityError(f"Malformed manifest: missing string '{key}'.")
    for key in ("dataset", "training", "forecast", "artifacts", "models", "verification"):
        _require_mapping(manifest, key)
    models = manifest["models"]
    for role in ("primary", "backup", "bog_probability", "bog_scenario"):
        if not isinstance(models.get(role), dict):
            raise PackageCompatibilityError(f"Malformed manifest: models.{role} must be an object.")


def resolve_profile(manifest: dict) -> CompatibilityProfile:
    """Return the unique compatibility profile for a structurally valid manifest."""
    check_manifest_structure(manifest)
    package_id = manifest["package_id"]
    candidates = [p for p in SUPPORTED_PROFILES if p.matches_identity(package_id)]
    if len(candidates) != 1:
        raise PackageCompatibilityError("Unexpected package identifier.")
    profile = candidates[0]
    profile.check_version(manifest["package_version"])
    if manifest["package_status"] not in profile.allowed_statuses:
        raise PackageCompatibilityError("Unsupported package status.")
    return profile


def check_profile_invariants(manifest: dict, profile: CompatibilityProfile) -> None:
    """Enforce dataset/training/model-version invariants declared by the profile."""
    dataset = manifest["dataset"]
    training = manifest["training"]

    if profile.frozen_dataset is not None:
        if dataset.get("training_cutoff_exclusive") != profile.frozen_dataset["training_cutoff_exclusive"]:
            raise PackageCompatibilityError("Unexpected training cutoff.")
        if dataset.get("training_scope") != profile.frozen_dataset["training_scope"]:
            raise PackageCompatibilityError("Unexpected training scope.")
    else:
        cutoff = dataset.get("training_cutoff_exclusive")
        try:
            date.fromisoformat(str(cutoff))
        except ValueError as exc:
            raise PackageCompatibilityError("Malformed training cutoff.") from exc
        if dataset.get("training_scope") not in profile.allowed_training_scopes:
            raise PackageCompatibilityError("Unexpected training scope.")
        run_id = dataset.get("run_id") or dataset.get("provenance", {}).get("dataset_run_id")
        if not isinstance(run_id, str) or not run_id:
            raise PackageCompatibilityError("Missing dataset provenance run_id.")

    training_n = training.get("training_n")
    if not isinstance(training_n, int) or isinstance(training_n, bool):
        raise PackageCompatibilityError("Malformed training row count.")
    if profile.frozen_training_n is not None:
        if training_n != profile.frozen_training_n:
            raise PackageCompatibilityError("Unexpected training row count.")
    elif training_n < profile.min_training_n:
        raise PackageCompatibilityError("Training row count below profile minimum.")

    if profile.require_loader_contract:
        compat = manifest.get("compatibility")
        if not isinstance(compat, dict) or compat.get("loader_contract") != LOADER_CONTRACT:
            raise PackageCompatibilityError("Missing or unsupported loader contract.")


def check_model_version(profile: CompatibilityProfile, role: str, metadata: dict) -> None:
    actual = metadata.get("model_version")
    if role in ("primary", "backup"):
        family = metadata.get("model_family")
        allowed = profile.family_versions.get(str(family), frozenset())
        if actual not in allowed:
            raise PackageCompatibilityError(f"Unexpected model version: {role}")
    elif role == "bog_scenario" and actual not in profile.bog_scenario_versions:
        raise PackageCompatibilityError(f"Unexpected model version: {role}")


__all__ = [
    "LOADER_CONTRACT",
    "RETRAIN_V2_PROFILE",
    "SUPPORTED_PROFILES",
    "T35_DEVELOPMENT_PROFILE",
    "T35_PACKAGE_ID",
    "CompatibilityProfile",
    "PackageCompatibilityError",
    "SemVer",
    "check_manifest_structure",
    "check_model_version",
    "check_profile_invariants",
    "parse_semver",
    "resolve_profile",
]
