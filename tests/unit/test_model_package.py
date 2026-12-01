
"""Unit tests for T35 model package utilities."""

from pathlib import Path

import pytest
import yaml

from petrotwin.models.packaging.manifest import (
    DEFAULT_CONFIG,
    load_config,
    validate_selection,
    validate_filename,
    file_sha256,
    write_json,
    read_json,
    collect_artifact_hashes,
    verify_artifact_hashes,
    collect_input_hashes,
    collect_dependencies,
    verify_dependencies,
)


@pytest.fixture
def config():
    return load_config()


def test_default_config_exists():
    assert DEFAULT_CONFIG.is_file()


def test_package_identity(config):
    assert config["package"]["package_id"] == "petrotwin-m4-v1"
    assert config["package"]["version"] == "1.0.0"


def test_package_development_status(config):
    assert config["package"]["status"] == "development_candidate"


def test_expected_training_rows(config):
    assert config["dataset"]["expected_development_rows"] == 1148


def test_training_cutoff(config):
    assert str(
        config["dataset"]["training_cutoff_exclusive"]
    ) == "2026-01-01"


def test_final_test_locked(config):
    assert config["dataset"]["final_test_locked"] is True


def test_final_test_access_disabled(config):
    assert config["training"]["allow_final_test_access"] is False


def test_hyperparameter_tuning_disabled(config):
    assert config["training"]["allow_hyperparameter_tuning"] is False


def test_model_reselection_disabled(config):
    assert config["training"]["allow_model_reselection"] is False


def test_production_disabled(config):
    assert config["safety"]["production_ready"] is False


def test_independent_test_not_evaluated(config):
    assert config["safety"]["independent_test_evaluated"] is False


def test_point_in_time_not_verified(config):
    assert config["safety"]["point_in_time_verified"] is False


def test_team_review_pending(config):
    assert config["safety"]["team_review_completed"] is False


def test_no_automatic_history_update(config):
    assert config["forecast"]["automatic_history_update"] is False


def test_no_prediction_history_update(config):
    assert config["forecast"]["update_with_predictions"] is False


def test_forecast_horizon(config):
    assert config["forecast"]["horizon"] == 1


def test_forecast_timezone(config):
    assert config["forecast"]["timezone"] == "Asia/Ho_Chi_Minh"


def test_overwrite_disabled(config):
    assert config["package"]["overwrite_existing"] is False


def test_trusted_artifacts_only(config):
    assert config["package"]["trusted_artifacts_only"] is True


def test_model_selection(config):
    selection = validate_selection(config)
    assert isinstance(selection, dict)


def test_primary_model(config):
    assert config["models"]["primary"]["name"] == "xgboost_tuned"


def test_backup_model(config):
    assert config["models"]["backup"]["name"] == "sarimax_tuned"


def test_bog_probability_method(config):
    assert (
        config["models"]["bog_probability"]["method"]
        == "logistic_regression"
    )


def test_bog_calibration_not_verified(config):
    assert config["safety"]["bog_calibration_verified"] is False


def test_pre_bog_formula_not_verified(config):
    assert config["safety"]["pre_bog_formula_verified"] is False


@pytest.mark.parametrize(
    "filename",
    [
        "xgboost.joblib",
        "sarimax.joblib",
        "manifest.json",
        "feature_schema.json",
        "requirements.json",
        "model_card.md",
    ],
)
def test_valid_artifact_filename(filename):
    validate_filename(filename)


@pytest.mark.parametrize(
    "filename",
    [
        "",
        ".",
        "..",
        "../model.joblib",
        "folder/model.joblib",
        "folder\\model.joblib",
        "/model.joblib",
        "C:\\model.joblib",
    ],
)
def test_invalid_artifact_filename(filename):
    with pytest.raises(ValueError):
        validate_filename(filename)


def test_sha256_known_content(tmp_path):
    path = tmp_path / "sample.txt"

    path.write_bytes(b"abc")

    assert file_sha256(path) == (
        "ba7816bf8f01cfea414140de5dae2223"
        "b00361a396177a9cb410ff61f20015ad"
    )


def test_sha256_changes_after_modification(tmp_path):
    path = tmp_path / "sample.txt"

    path.write_bytes(b"original")

    original_hash = file_sha256(path)

    path.write_bytes(b"modified")

    assert file_sha256(path) != original_hash


def test_json_roundtrip(tmp_path):
    path = tmp_path / "metadata.json"

    payload = {
        "status": "PASS",
        "training_rows": 1148,
        "production_ready": False,
    }

    write_json(path, payload)

    assert read_json(path) == payload


def test_json_creates_parent_directory(tmp_path):
    path = tmp_path / "nested" / "metadata.json"

    write_json(path, {"status": "PASS"})

    assert path.is_file()


def test_json_rejects_non_dictionary(tmp_path):
    path = tmp_path / "invalid.json"

    path.write_text("[1, 2, 3]", encoding="utf-8")

    with pytest.raises(ValueError):
        read_json(path)


def test_json_rejects_nan(tmp_path):
    path = tmp_path / "invalid.json"

    with pytest.raises(ValueError):
        write_json(path, {"value": float("nan")})


def test_artifact_hash_roundtrip(tmp_path):
    path = tmp_path / "model.joblib"

    path.write_bytes(b"test artifact")

    artifacts = collect_artifact_hashes(
        tmp_path,
        ["model.joblib"],
    )

    verify_artifact_hashes(tmp_path, artifacts)

    assert artifacts["model.joblib"]["size_bytes"] == path.stat().st_size

    assert artifacts["model.joblib"]["sha256"] == file_sha256(path)


def test_artifact_hash_rejects_tampering(tmp_path):
    path = tmp_path / "model.joblib"

    path.write_bytes(b"original")

    artifacts = collect_artifact_hashes(
        tmp_path,
        ["model.joblib"],
    )

    path.write_bytes(b"tampered")

    with pytest.raises(ValueError):
        verify_artifact_hashes(tmp_path, artifacts)


def test_empty_artifact_manifest_rejected(tmp_path):
    with pytest.raises(ValueError):
        verify_artifact_hashes(tmp_path, {})


def test_input_hashes(config):
    hashes = collect_input_hashes(
        config,
        DEFAULT_CONFIG,
    )

    assert len(hashes) == 13

    for item in hashes.values():
        assert len(item["sha256"]) == 64
        assert item["size_bytes"] > 0


def test_dependency_compatibility(config):
    dependencies = collect_dependencies(config)

    verify_dependencies(dependencies)


def test_dependency_package_versions(config):
    dependencies = collect_dependencies(config)

    for package in config["dependencies"]["packages"]:
        assert package in dependencies["packages"]


@pytest.mark.parametrize(
    "section,key,value",
    [
        ("package", "overwrite_existing", True),
        ("dataset", "final_test_locked", False),
        ("training", "allow_final_test_access", True),
        ("training", "allow_hyperparameter_tuning", True),
        ("training", "allow_model_reselection", True),
        ("safety", "production_ready", True),
        ("safety", "independent_test_evaluated", True),
        ("safety", "point_in_time_verified", True),
        ("forecast", "automatic_history_update", True),
        ("forecast", "update_with_predictions", True),
    ],
)
def test_unsafe_config_rejected(
    tmp_path,
    config,
    section,
    key,
    value,
):
    config[section][key] = value

    path = tmp_path / "unsafe_config.yaml"

    path.write_text(
        yaml.safe_dump(config),
        encoding="utf-8",
    )

    with pytest.raises(ValueError):
        load_config(path)


def test_model_card_exists(config):
    path = Path(config["model_card"]["source"])

    assert path.is_file()


def test_model_card_document_references(config):
    path = Path(config["model_card"]["source"])

    content = path.read_text(encoding="utf-8")

    for line in content.splitlines():

        if line.startswith("- docs/"):

            reference = Path(line[2:].strip())

            assert reference.is_file(), reference
