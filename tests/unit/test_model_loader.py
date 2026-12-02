
"""Tests for T35 model package loading and integrity."""

from pathlib import Path
import shutil

import pytest

from petrotwin.models.packaging.manifest import (
    read_json,
    write_json,
    collect_artifact_hashes,
)

from petrotwin.models.packaging.loader import (
    LoadedModelPackage,
    load_model_package,
    validate_manifest,
)

from petrotwin.models.xgboost import XGBoostModel
from petrotwin.models.sarimax import SARIMAXModel

from petrotwin.models.bog import (
    BOGProbabilityModel,
    BOGScenarioEstimator,
)


PACKAGE_DIR = Path(
    "artifacts/models/petrotwin-m4-v1"
)


@pytest.fixture(scope="module")
def package_dir():
    if not PACKAGE_DIR.is_dir():
        pytest.skip(
            "Local T35 model package has not been built."
        )

    return PACKAGE_DIR


@pytest.fixture(scope="module")
def loaded(package_dir):
    return load_model_package(
        package_dir,
        trusted=True,
    )


@pytest.fixture
def package_copy(tmp_path, package_dir):
    destination = tmp_path / "package"

    shutil.copytree(
        package_dir,
        destination,
    )

    return destination


def test_load_verified_package(loaded):
    assert isinstance(
        loaded,
        LoadedModelPackage,
    )


def test_package_id(loaded):
    assert loaded.package_id == "petrotwin-m4-v1"


def test_package_version(loaded):
    assert loaded.package_version == "1.0.0"


def test_model_count(loaded):
    assert len(loaded.models) == 4


@pytest.mark.parametrize(
    "role,model_type",
    [
        ("primary", SARIMAXModel),
        ("backup", XGBoostModel),
        ("bog_probability", BOGProbabilityModel),
        ("bog_scenario", BOGScenarioEstimator),
    ],
)
def test_loaded_model_type(
    loaded,
    role,
    model_type,
):
    model = loaded.get_model(role)

    assert isinstance(model, model_type)

    assert model.is_fitted_


def test_primary_property(loaded):
    assert loaded.primary is loaded.get_model("primary")


def test_backup_property(loaded):
    assert loaded.backup is loaded.get_model("backup")


def test_bog_probability_property(loaded):
    assert (
        loaded.bog_probability
        is loaded.get_model("bog_probability")
    )


def test_bog_scenario_property(loaded):
    assert (
        loaded.bog_scenario
        is loaded.get_model("bog_scenario")
    )


def test_unknown_model_role_rejected(loaded):
    with pytest.raises(ValueError):
        loaded.get_model("unknown")


def test_primary_history_preserved(loaded):
    assert loaded.primary.histories_


def test_backup_history_preserved(loaded):
    assert loaded.backup.histories_


def test_feature_schema(loaded):
    assert (
        loaded.feature_schema["schema_version"]
        == "petrotwin-feature-schema-v1"
    )


def test_feature_schema_package_identity(loaded):
    assert (
        loaded.feature_schema["package_id"]
        == loaded.package_id
    )


def test_verified_manifest(loaded):
    verification = loaded.manifest["verification"]

    assert verification["status"] == "PASS"

    assert verification["roundtrip_verified"] is True


def test_final_test_remains_locked(loaded):
    assert loaded.manifest["final_test_locked"] is True


def test_production_not_approved(loaded):
    assert loaded.manifest["production_ready"] is False


def test_independent_test_not_evaluated(loaded):
    assert (
        loaded.manifest["independent_test_evaluated"]
        is False
    )


def test_untrusted_package_rejected(package_dir):
    with pytest.raises(
        PermissionError,
        match="Explicit trust is required",
    ):
        load_model_package(package_dir)

def test_explicit_untrusted_package_rejected(package_dir):
    with pytest.raises(
        PermissionError,
        match="Explicit trust is required",
    ):
        load_model_package(
            package_dir,
            trusted=False,
        )


def test_missing_package_rejected(tmp_path):
    with pytest.raises(
        (ValueError, FileNotFoundError)
    ):
        load_model_package(
            tmp_path / "missing",
            trusted=True,
        )


def test_missing_manifest_rejected(package_copy):
    (package_copy / "manifest.json").unlink()

    with pytest.raises(
        (ValueError, FileNotFoundError)
    ):
        load_model_package(
            package_copy,
            trusted=True,
        )


@pytest.mark.parametrize(
    "filename",
    [
        "xgboost.joblib",
        "sarimax.joblib",
        "bog_probability.joblib",
        "bog_scenario.joblib",
        "feature_schema.json",
        "requirements.json",
        "model_card.md",
    ],
)
def test_tampered_artifact_rejected(
    package_copy,
    filename,
):
    path = package_copy / filename

    with path.open("ab") as stream:
        stream.write(b"\nTAMPERED")

    with pytest.raises(ValueError):
        load_model_package(
            package_copy,
            trusted=True,
        )


@pytest.mark.parametrize(
    "filename",
    [
        "xgboost.joblib",
        "sarimax.joblib",
        "bog_probability.joblib",
        "bog_scenario.joblib",
    ],
)
def test_missing_artifact_rejected(
    package_copy,
    filename,
):
    (package_copy / filename).unlink()

    with pytest.raises(
        (ValueError, FileNotFoundError)
    ):
        load_model_package(
            package_copy,
            trusted=True,
        )


@pytest.mark.parametrize(
    "key,value",
    [
        ("schema_version", "invalid-schema"),
        ("package_id", "invalid-package"),
        ("package_version", "999.0.0"),
        ("package_status", "production"),
        ("serialization", "unknown"),
        ("final_test_locked", False),
        ("independent_test_evaluated", True),
        ("production_ready", True),
        ("point_in_time_verified", True),
        ("team_review_completed", True),
    ],
)
def test_invalid_manifest_rejected(
    package_dir,
    key,
    value,
):
    manifest = read_json(
        package_dir / "manifest.json"
    )

    manifest[key] = value

    with pytest.raises(ValueError):
        validate_manifest(manifest)


def test_pending_verification_rejected(package_copy):
    path = package_copy / "manifest.json"

    manifest = read_json(path)

    manifest["verification"] = {
        "status": "pending",
        "roundtrip_verified": False,
    }

    write_json(path, manifest)

    with pytest.raises(
        ValueError,
        match="verification",
    ):
        load_model_package(
            package_copy,
            trusted=True,
        )


def test_failed_verification_rejected(package_copy):
    path = package_copy / "manifest.json"

    manifest = read_json(path)

    manifest["verification"] = {
        "status": "FAIL",
        "roundtrip_verified": False,
    }

    write_json(path, manifest)

    with pytest.raises(
        ValueError,
        match="verification",
    ):
        load_model_package(
            package_copy,
            trusted=True,
        )


def test_pending_verification_allowed_for_builder(
    package_copy,
):
    path = package_copy / "manifest.json"

    manifest = read_json(path)

    manifest["verification"] = {
        "status": "pending",
        "roundtrip_verified": False,
    }

    write_json(path, manifest)

    loaded = load_model_package(
        package_copy,
        trusted=True,
        allow_unverified=True,
    )

    assert isinstance(
        loaded,
        LoadedModelPackage,
    )


def test_dependency_mismatch_rejected(package_copy):
    manifest_path = package_copy / "manifest.json"

    dependencies_path = package_copy / "requirements.json"

    manifest = read_json(manifest_path)

    dependencies = read_json(dependencies_path)

    dependencies["packages"]["numpy"] = "0.0.0"

    write_json(
        dependencies_path,
        dependencies,
    )

    manifest["dependencies"] = dependencies

    manifest["artifacts"] = collect_artifact_hashes(
        package_copy,
        list(manifest["artifacts"]),
    )

    write_json(
        manifest_path,
        manifest,
    )

    with pytest.raises(
        RuntimeError,
        match="Dependency mismatch for numpy",
    ):
        load_model_package(
            package_copy,
            trusted=True,
        )


def test_feature_schema_mismatch_rejected(package_copy):
    manifest_path = package_copy / "manifest.json"

    schema_path = package_copy / "feature_schema.json"

    manifest = read_json(manifest_path)

    schema = read_json(schema_path)

    schema["package_id"] = "incorrect-package"

    write_json(schema_path, schema)

    manifest["artifacts"] = collect_artifact_hashes(
        package_copy,
        list(manifest["artifacts"]),
    )

    write_json(
        manifest_path,
        manifest,
    )

    with pytest.raises(ValueError):
        load_model_package(
            package_copy,
            trusted=True,
        )
