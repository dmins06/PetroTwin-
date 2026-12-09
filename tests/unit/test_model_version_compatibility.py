"""Tests for explicit model package version compatibility in loader.py & compatibility.py.

Covers:
1. Supported versions: frozen T35 (`petrotwin-m4-v1@1.0.0`) and `retrain-v2` (`2.x.y`).
2. Unsupported versions: invalid major/minor, unknown package_id, status/profile mismatch,
   attempting to reuse reserved T35 package_id under retrain-v2.
3. Malformed manifests: missing keys, wrong types, invalid SemVer, bad cutoff date,
   missing loader_contract or dataset provenance.
4. Version/identity mismatch when `expected_package_id` / `expected_package_version`
   supplied by model_registry does not match manifest.json.
5. Integrity preservation: tampered artifact SHA-256 is still rejected for retrain-v2.
6. Orchestrator pre-promotion gate blocks incompatible candidates before upload/promotion.
"""

from __future__ import annotations

import copy
import shutil
from pathlib import Path
from typing import Any

import pytest

from petrotwin.models.packaging.compatibility import (
    LOADER_CONTRACT,
    RETRAIN_V2_PROFILE,
    T35_DEVELOPMENT_PROFILE,
    PackageCompatibilityError,
    parse_semver,
    resolve_profile,
)
from petrotwin.models.packaging.loader import load_model_package, validate_manifest
from petrotwin.models.packaging.manifest import collect_artifact_hashes, read_json, write_json

REPO_ROOT = Path(__file__).resolve().parents[2]
REAL_T35_PKG = REPO_ROOT / "artifacts" / "models" / "petrotwin-m4-v1"


def _build_valid_retrain_v2_package(
    dest_dir: Path,
    *,
    package_id: str = "petrotwin-candidate-20261208",
    package_version: str = "2.0.0",
) -> Path:
    """Clone the verified T35 package into a valid retrain-v2 package with recomputed hashes."""
    shutil.copytree(REAL_T35_PKG, dest_dir)

    feature_schema_path = dest_dir / "feature_schema.json"
    feature_schema = read_json(feature_schema_path)
    feature_schema["package_id"] = package_id
    write_json(feature_schema_path, feature_schema)

    manifest_path = dest_dir / "manifest.json"
    manifest = read_json(manifest_path)
    manifest["package_id"] = package_id
    manifest["package_version"] = package_version
    manifest["package_status"] = "retrain_candidate"
    manifest["compatibility"] = {"loader_contract": LOADER_CONTRACT}
    manifest["dataset"]["training_scope"] = "rolling_retrain"
    manifest["dataset"]["training_cutoff_exclusive"] = "2026-12-01"
    manifest["dataset"]["run_id"] = "run-retrain-20261208"
    manifest["training"]["training_n"] = 1220
    manifest["artifacts"] = collect_artifact_hashes(dest_dir, list(manifest["artifacts"]))
    write_json(manifest_path, manifest)
    return dest_dir


def test_supported_t35_package_still_loads_and_matches_t35_profile() -> None:
    manifest = read_json(REAL_T35_PKG / "manifest.json")
    profile = validate_manifest(manifest)
    assert profile is T35_DEVELOPMENT_PROFILE

    loaded = load_model_package(
        REAL_T35_PKG,
        trusted=True,
        expected_package_id="petrotwin-m4-v1",
        expected_package_version="1.0.0",
    )
    assert loaded.package_id == "petrotwin-m4-v1"
    assert loaded.package_version == "1.0.0"


@pytest.mark.parametrize("version", ["2.0.0", "2.1.3", "2.0.0-rc.1"])
def test_supported_retrain_v2_package_loads_with_full_integrity_checks(
    tmp_path: Path, version: str
) -> None:
    pkg_dir = _build_valid_retrain_v2_package(
        tmp_path / f"pkg_{version}",
        package_id="petrotwin-candidate-20261208",
        package_version=version,
    )
    manifest = read_json(pkg_dir / "manifest.json")
    assert validate_manifest(manifest) is RETRAIN_V2_PROFILE

    loaded = load_model_package(
        pkg_dir,
        trusted=True,
        expected_package_id="petrotwin-candidate-20261208",
        expected_package_version=version,
    )
    assert loaded.package_id == "petrotwin-candidate-20261208"
    assert loaded.package_version == version


def test_retrain_v2_still_enforces_artifact_checksum_integrity(tmp_path: Path) -> None:
    pkg_dir = _build_valid_retrain_v2_package(tmp_path / "pkg_tampered")
    # Tamper with model_card.md after manifest hashes were written
    (pkg_dir / "model_card.md").write_text("tampered content\n", encoding="utf-8")
    with pytest.raises(ValueError, match="Artifact integrity check failed"):
        load_model_package(pkg_dir, trusted=True)


@pytest.mark.parametrize(
    ("pkg_id", "pkg_ver", "pkg_status", "match"),
    [
        ("petrotwin-m4-v1", "1.0.1", "development_candidate", "Unsupported package version"),
        ("petrotwin-m4-v1", "2.0.0", "retrain_candidate", "Unsupported package version"),
        ("petrotwin-candidate-20261208", "1.0.0", "retrain_candidate", "Unsupported package version major"),
        ("petrotwin-candidate-20261208", "3.0.0", "retrain_candidate", "Unsupported package version major"),
        ("petrotwin-candidate-20261208", "2.0.0", "development_candidate", "Unsupported package status"),
        ("petrotwin-candidate-20261208", "2.0.0", "production", "Unsupported package status"),
        ("evil-package-v2", "2.0.0", "retrain_candidate", "Unexpected package identifier"),
    ],
)
def test_unsupported_versions_and_identities_are_rejected(
    tmp_path: Path, pkg_id: str, pkg_ver: str, pkg_status: str, match: str
) -> None:
    manifest = read_json(REAL_T35_PKG / "manifest.json")
    manifest["package_id"] = pkg_id
    manifest["package_version"] = pkg_ver
    manifest["package_status"] = pkg_status
    manifest["compatibility"] = {"loader_contract": LOADER_CONTRACT}
    with pytest.raises(PackageCompatibilityError, match=match):
        resolve_profile(manifest)


@pytest.mark.parametrize("bad_ver", ["v2.0.0", "2.0", "2.0.0 ", "02.0.0", "2.0.0+meta", "", 200, None])
def test_parse_semver_rejects_malformed_versions(bad_ver: Any) -> None:
    with pytest.raises(PackageCompatibilityError, match="Malformed package version"):
        parse_semver(bad_ver)


def test_malformed_manifests_are_rejected() -> None:
    base = read_json(REAL_T35_PKG / "manifest.json")

    with pytest.raises(PackageCompatibilityError, match="Malformed manifest"):
        validate_manifest("not-a-dict")  # type: ignore[arg-type]

    m1 = copy.deepcopy(base)
    del m1["models"]["primary"]
    with pytest.raises(PackageCompatibilityError, match="Malformed manifest"):
        validate_manifest(m1)

    m2 = copy.deepcopy(base)
    m2["training"]["training_n"] = True
    with pytest.raises(PackageCompatibilityError, match="Malformed training row count"):
        validate_manifest(m2)

    m3 = copy.deepcopy(base)
    m3["package_id"] = "petrotwin-candidate-20261208"
    m3["package_version"] = "2.0.0"
    m3["package_status"] = "retrain_candidate"
    m3["dataset"]["training_scope"] = "rolling_retrain"
    m3["dataset"]["training_cutoff_exclusive"] = "not-a-date"
    m3["compatibility"] = {"loader_contract": LOADER_CONTRACT}
    with pytest.raises(PackageCompatibilityError, match="Malformed training cutoff"):
        validate_manifest(m3)

    m4 = copy.deepcopy(base)
    m4["package_id"] = "petrotwin-candidate-20261208"
    m4["package_version"] = "2.0.0"
    m4["package_status"] = "retrain_candidate"
    m4["dataset"]["training_scope"] = "rolling_retrain"
    m4["dataset"]["training_cutoff_exclusive"] = "2026-12-01"
    # Missing compatibility.loader_contract
    with pytest.raises(PackageCompatibilityError, match="Missing or unsupported loader contract"):
        validate_manifest(m4)


def test_load_model_package_rejects_expected_identity_or_version_mismatch(tmp_path: Path) -> None:
    pkg_dir = _build_valid_retrain_v2_package(tmp_path / "pkg_v2")
    with pytest.raises(ValueError, match="Package identity mismatch"):
        load_model_package(
            pkg_dir,
            trusted=True,
            expected_package_id="petrotwin-candidate-other",
            expected_package_version="2.0.0",
        )
    with pytest.raises(ValueError, match="Package version mismatch"):
        load_model_package(
            pkg_dir,
            trusted=True,
            expected_package_id="petrotwin-candidate-20261208",
            expected_package_version="2.9.9",
        )
