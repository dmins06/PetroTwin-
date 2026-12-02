
"""Manifest and provenance utilities for T35 model packaging."""

from __future__ import annotations

import hashlib
import json
import platform
import subprocess

from datetime import datetime, timezone
from importlib.metadata import version
from pathlib import Path

import yaml


SCHEMA_VERSION = "petrotwin-model-package-v1"

DEFAULT_CONFIG = Path("configs/model_package.yaml")


TEXT_HASH_EXTENSIONS = frozenset({
    ".yaml",
    ".yml",
    ".csv",
    ".json",
    ".md",
    ".txt",
    ".py",
})


def file_sha256(path: str | Path) -> str:
    """Calculate OS-independent SHA-256 for text files and raw SHA-256 for binaries."""

    resolved = Path(path)

    if resolved.suffix.lower() in TEXT_HASH_EXTENSIONS:
        raw = resolved.read_bytes().replace(b"\r\n", b"\n").replace(b"\r", b"\n")
        return hashlib.sha256(raw).hexdigest()

    digest = hashlib.sha256()

    with resolved.open("rb") as stream:

        for chunk in iter(
            lambda: stream.read(1024 * 1024),
            b"",
        ):
            digest.update(chunk)

    return digest.hexdigest()


def write_json(path: str | Path, data: dict) -> None:
    """Write a reproducible UTF-8 JSON document."""

    path = Path(path)

    path.parent.mkdir(
        parents=True,
        exist_ok=True,
    )

    path.write_text(
        json.dumps(
            data,
            indent=2,
            ensure_ascii=False,
            sort_keys=True,
            allow_nan=False,
        ) + "\n",
        encoding="utf-8",
    )


def read_json(path: str | Path) -> dict:

    result = json.loads(
        Path(path).read_text(encoding="utf-8")
    )

    if not isinstance(result, dict):
        raise ValueError("Expected a JSON object.")

    return result


def load_config(
    path: str | Path = DEFAULT_CONFIG,
) -> dict:
    """Load and validate the development package policy."""

    config = yaml.safe_load(
        Path(path).read_text(encoding="utf-8")
    )

    if not isinstance(config, dict):
        raise ValueError("Invalid package configuration.")

    if config.get("schema_version") != SCHEMA_VERSION:
        raise ValueError("Unsupported package schema.")

    required_flags = {
        "package": {
            "overwrite_existing": False,
            "trusted_artifacts_only": True,
            "verify_artifact_hashes": True,
            "require_dependency_compatibility": True,
        },
        "dataset": {
            "final_test_locked": True,
            "independent_test_evaluated": False,
            "point_in_time_verified": False,
        },
        "training": {
            "reuse_selected_hyperparameters": True,
            "allow_hyperparameter_tuning": False,
            "allow_model_reselection": False,
            "fit_on_development_only": True,
            "allow_final_test_access": False,
        },
        "forecast": {
            "automatic_history_update": False,
            "update_with_predictions": False,
            "preserve_actual_history": True,
        },
        "explainability": {
            "serialize_explainer": False,
            "causal_interpretation": False,
        },
        "scenarios": {
            "allow_refit": False,
            "update_with_scenario_predictions": False,
            "serialize_scenario_engine": False,
            "causal_interpretation": False,
        },
        "verification": {
            "verify_roundtrip": True,
            "independent_test_evaluated": False,
        },
        "safety": {
            "production_ready": False,
            "team_review_completed": False,
            "point_in_time_verified": False,
            "independent_test_evaluated": False,
            "causal_interpretation": False,
            "bog_calibration_verified": False,
            "pre_bog_formula_verified": False,
        },
    }

    for section, flags in required_flags.items():

        for key, expected in flags.items():

            if config.get(section, {}).get(key) is not expected:

                raise ValueError(
                    f"Invalid policy: {section}.{key}; "
                    f"expected {expected}."
                )

    package = config["package"]

    if package["serialization"] != "joblib":
        raise ValueError("Unsupported serialization method.")

    if package["status"] != "development_candidate":
        raise ValueError("Package must remain a development candidate.")

    compression = package["compression"]

    if (
        type(compression) is not int
        or not 0 <= compression <= 9
    ):
        raise ValueError("Invalid Joblib compression level.")

    if config["dataset"]["training_scope"] != "full_development":
        raise ValueError("Invalid training scope.")

    if str(
        config["dataset"]["training_cutoff_exclusive"]
    ) != "2026-01-01":
        raise ValueError("Independent final test must remain locked.")

    if config["dataset"]["expected_development_rows"] != 1148:
        raise ValueError("Unexpected development row count.")

    if config["forecast"]["horizon"] != 1:
        raise ValueError("Only horizon 1 is supported.")

    if config["forecast"]["timezone"] != "Asia/Ho_Chi_Minh":
        raise ValueError("Unexpected forecast timezone.")

    if config["forecast"]["forecast_origin_policy"] != (
        "effective_at_minus_1_second"
    ):
        raise ValueError("Unexpected forecast origin policy.")

    if config["verification"]["absolute_prediction_tolerance"] != 0.01:
        raise ValueError("Unexpected prediction tolerance.")

    if config["verification"]["relative_prediction_tolerance"] != 0.0:
        raise ValueError("Relative tolerance must be zero.")

    package_id = package["package_id"]

    validate_filename(package_id)

    artifact_names = []

    for key in (
        "primary",
        "backup",
        "bog_probability",
        "bog_scenario",
    ):

        filename = config["models"][key]["artifact"]

        validate_filename(filename)

        if not filename.endswith(".joblib"):
            raise ValueError("Expected a Joblib artifact.")

        artifact_names.append(filename)

    for section in (
        "manifest",
        "feature_schema",
        "dependencies",
        "model_card",
    ):

        filename = config[section]["filename"]

        validate_filename(filename)

        artifact_names.append(filename)

    if len(artifact_names) != len(set(artifact_names)):
        raise ValueError("Duplicate package filenames.")

    return config


def validate_filename(filename: str) -> None:
    """Reject absolute paths and path traversal."""

    if (
        not isinstance(filename, str)
        or not filename
        or filename in {".", ".."}
        or "/" in filename
        or "\\" in filename
        or ":" in filename
        or Path(filename).is_absolute()
        or Path(filename).name != filename
    ):
        raise ValueError(
            f"Unsafe package filename: {filename!r}"
        )


def validate_selection(config: dict) -> dict:
    """Verify consistency with the T32 model decision."""

    selection = read_json(
        config["inputs"]["model_selection"]
    )

    if selection.get("dataset_run_id") != (
        config["dataset"]["run_id"]
    ):
        raise ValueError("Selection dataset mismatch.")

    if selection.get("final_test_locked") is not True:
        raise ValueError("T32 final test must remain locked.")

    if selection.get("independent_test_evaluated") is not False:
        raise ValueError("Unexpected independent test status.")

    if selection.get("production_ready") is not False:
        raise ValueError("Unexpected production readiness.")

    for role in ("primary", "backup"):

        expected = config["models"][role]

        selected = selection[f"{role}_model"]

        checks = {
            "model_name": expected["name"],
            "model_family": expected["family"],
            "model_version": expected["version"],
        }

        for key, value in checks.items():

            if selected.get(key) != value:

                raise ValueError(
                    f"Selection mismatch: {role}.{key}"
                )

    return selection


def collect_input_hashes(
    config: dict,
    config_path: str | Path = DEFAULT_CONFIG,
) -> dict:
    """Record provenance for package inputs."""

    files = {
        "package_config": str(config_path),
        **config["inputs"],
    }

    result = {}

    for name, filename in files.items():

        path = Path(filename)

        if not path.is_file():

            raise FileNotFoundError(
                f"Missing package input: {path}"
            )

        result[name] = {
            "path": path.as_posix(),
            "sha256": file_sha256(path),
            "size_bytes": path.stat().st_size,
        }

    return result


def collect_dependencies(config: dict) -> dict:
    """Capture the runtime used to build the artifacts."""

    packages = {
        name: version(name)
        for name in config["dependencies"]["packages"]
    }

    return {
        "python_version": platform.python_version(),
        "python_implementation": (
            platform.python_implementation()
        ),
        "platform": platform.platform(),
        "machine": platform.machine(),
        "packages": packages,
    }


def verify_dependencies(expected: dict) -> None:
    """Require matching Python and package versions."""

    if expected["python_version"] != (
        platform.python_version()
    ):
        raise RuntimeError(
            "Python version mismatch."
        )

    if expected["python_implementation"] != (
        platform.python_implementation()
    ):
        raise RuntimeError(
            "Python implementation mismatch."
        )

    for name, required in expected["packages"].items():

        installed = version(name)

        if installed != required:

            raise RuntimeError(
                f"Dependency mismatch for {name}: "
                f"expected {required}, "
                f"found {installed}."
            )


def collect_git_metadata() -> dict:
    """Record source revision and working-tree status."""

    try:

        revision = subprocess.check_output(
            ["git", "rev-parse", "HEAD"],
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip()

        status = subprocess.check_output(
            [
                "git",
                "status",
                "--porcelain",
                "--untracked-files=all",
            ],
            text=True,
            stderr=subprocess.DEVNULL,
        )

        return {
            "revision": revision,
            "working_tree_dirty": bool(status.strip()),
        }

    except (
        OSError,
        subprocess.CalledProcessError,
    ):

        return {
            "revision": None,
            "working_tree_dirty": None,
        }


def collect_artifact_hashes(
    package_dir: str | Path,
    filenames: list[str],
) -> dict:
    """Record hashes and sizes of package payloads."""

    package_dir = Path(package_dir)

    result = {}

    for filename in filenames:

        validate_filename(filename)

        path = package_dir / filename

        if path.is_symlink() or not path.is_file():

            raise FileNotFoundError(
                f"Invalid package artifact: {path}"
            )

        result[filename] = {
            "sha256": file_sha256(path),
            "size_bytes": path.stat().st_size,
        }

    return result


def verify_artifact_hashes(
    package_dir: str | Path,
    artifacts: dict,
) -> None:
    """Verify artifact integrity before deserialization."""

    if not artifacts:
        raise ValueError("Empty artifact manifest.")

    actual = collect_artifact_hashes(
        package_dir,
        list(artifacts),
    )

    for filename, expected in artifacts.items():

        if actual[filename] != expected:

            raise ValueError(
                f"Artifact integrity check failed: {filename}"
            )


def build_manifest(
    config: dict,
    config_path: str | Path,
    package_dir: str | Path,
    artifact_filenames: list[str],
    training_metadata: dict,
    model_metadata: dict,
    dataset_metadata: dict,
    verification_metadata: dict,
) -> dict:
    """Construct the package manifest."""

    return {
        "schema_version": SCHEMA_VERSION,
        "package_id": config["package"]["package_id"],
        "package_version": config["package"]["version"],
        "package_status": config["package"]["status"],
        "serialization": "joblib",
        "created_at_utc": (
            datetime.now(timezone.utc).isoformat()
        ),
        "git": collect_git_metadata(),
        "dataset": {
            "run_id": config["dataset"]["run_id"],
            "training_scope": (
                config["dataset"]["training_scope"]
            ),
            "training_cutoff_exclusive": str(
                config["dataset"]["training_cutoff_exclusive"]
            ),
            "availability_policy": (
                config["dataset"]["availability_policy"]
            ),
            "provenance": dataset_metadata,
        },
        "training": training_metadata,
        "models": model_metadata,
        "inputs": collect_input_hashes(
            config,
            config_path,
        ),
        "dependencies": collect_dependencies(config),
        "artifacts": collect_artifact_hashes(
            package_dir,
            artifact_filenames,
        ),
        "forecast": config["forecast"],
        "verification": verification_metadata,
        "final_test_locked": True,
        "independent_test_evaluated": False,
        "point_in_time_verified": False,
        "causal_interpretation": False,
        "bog_calibration_verified": False,
        "pre_bog_formula_verified": False,
        "team_review_completed": False,
        "production_ready": False,
        "limitations": config["limitations"],
    }
