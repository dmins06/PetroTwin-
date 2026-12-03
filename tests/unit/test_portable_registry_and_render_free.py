"""Tests for portable M4 registry path resolution, selective .gitignore, and Render Free config."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import yaml
from fastapi.testclient import TestClient

from backend.app.main import create_app
from backend.app.service import PetroTwinForecastService
from petrotwin.monitoring.mlops import ModelPackageRegistry

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_registry_json_uses_portable_relative_path_and_matches_manifest_hash() -> None:
    reg_path = REPO_ROOT / "artifacts" / "models" / "registry.json"
    data = json.loads(reg_path.read_text(encoding="utf-8"))

    active = data["active"]
    assert active["package_id"] == "petrotwin-m4-v1"
    assert active["package_dir"] == "artifacts/models/petrotwin-m4-v1"
    assert not Path(active["package_dir"]).is_absolute()
    assert "/home/" not in reg_path.read_text(encoding="utf-8")

    _, expected_sha = ModelPackageRegistry.compute_manifest_sha256(
        REPO_ROOT / active["package_dir"]
    )
    assert active["manifest_sha256"] == expected_sha


def test_model_package_registry_stores_relative_path_and_rolls_back(tmp_path: Path) -> None:
    fake_repo = tmp_path / "render_clone"
    pkg_a = fake_repo / "artifacts" / "models" / "pkg-a"
    pkg_b = fake_repo / "artifacts" / "models" / "pkg-b"
    pkg_a.mkdir(parents=True)
    pkg_b.mkdir(parents=True)

    for pkg_dir, pid in ((pkg_a, "pkg-a"), (pkg_b, "pkg-b")):
        (pkg_dir / "manifest.json").write_text(
            json.dumps(
                {
                    "package_id": pid,
                    "package_version": "1.0.0",
                    "roundtrip_verified": True,
                    "dataset": {"dataset_run_id": "run-1"},
                }
            ),
            encoding="utf-8",
        )

    reg = ModelPackageRegistry(fake_repo / "artifacts" / "models" / "registry.json")
    entry_a = reg.register_and_promote(pkg_a, notes="promote A")
    assert entry_a.package_dir == "artifacts/models/pkg-a"

    entry_b = reg.register_and_promote(pkg_b, notes="promote B")
    assert entry_b.package_dir == "artifacts/models/pkg-b"

    restored = reg.rollback(reason="test_portable_rollback")
    assert restored["package_id"] == "pkg-a"
    assert restored["package_dir"] == "artifacts/models/pkg-a"


def test_gitignore_allows_only_m4_and_registry_while_ignoring_other_artifacts() -> None:
    def _is_ignored(rel_path: str) -> bool:
        proc = subprocess.run(
            ["git", "check-ignore", "-q", "--no-index", rel_path],
            cwd=REPO_ROOT,
            check=False,
        )
        return proc.returncode == 0

    for allowed in (
        "artifacts/models/registry.json",
        "artifacts/models/petrotwin-m4-v1/manifest.json",
        "artifacts/models/petrotwin-m4-v1/sarimax.joblib",
        "artifacts/models/petrotwin-m4-v1/xgboost.joblib",
        "artifacts/models/petrotwin-m4-v1/bog_probability.joblib",
        "artifacts/models/petrotwin-m4-v1/bog_scenario.joblib",
        "artifacts/models/petrotwin-m4-v1/feature_schema.json",
        "artifacts/models/petrotwin-m4-v1/requirements.json",
        "artifacts/models/petrotwin-m4-v1/model_card.md",
    ):
        assert _is_ignored(allowed) is False, f"Expected {allowed} to NOT be ignored"

    for ignored in (
        "artifacts/monitoring/forecast_log.db",
        "artifacts/monitoring/trigger_state.json",
        "artifacts/monitoring/mlops.log",
        "artifacts/models/other-model-v2/sarimax.joblib",
        "data/processed/current.json",
        "scratch.joblib",
    ):
        assert _is_ignored(ignored) is True, f"Expected {ignored} to remain ignored"


def test_render_yaml_uses_free_plan_and_preserves_governance_flags() -> None:
    render_doc = yaml.safe_load((REPO_ROOT / "render.yaml").read_text(encoding="utf-8"))
    svc = render_doc["services"][0]
    assert svc["plan"] == "free"
    assert svc["healthCheckPath"] == "/health"
    assert "--host 0.0.0.0" in svc["startCommand"]
    assert "$PORT" in svc["startCommand"]

    manifest = json.loads(
        (REPO_ROOT / "artifacts" / "models" / "petrotwin-m4-v1" / "manifest.json").read_text(
            encoding="utf-8"
        )
    )
    assert manifest["production_ready"] is False
    assert manifest["point_in_time_verified"] is False
    assert manifest["independent_test_evaluated"] is False
    assert manifest["bog_calibration_verified"] is False
    assert manifest["pre_bog_formula_verified"] is False


def test_clean_relocated_clone_loads_m4_and_serves_health_and_ready(tmp_path: Path) -> None:
    clone_root = tmp_path / "opt_render_project_src"
    (clone_root / "configs").mkdir(parents=True)
    (clone_root / "artifacts" / "models").mkdir(parents=True)
    (clone_root / "data" / "raw").mkdir(parents=True)

    shutil.copy2(REPO_ROOT / "configs" / "mlops.yaml", clone_root / "configs" / "mlops.yaml")
    shutil.copy2(
        REPO_ROOT / "configs" / "model_package.yaml",
        clone_root / "configs" / "model_package.yaml",
    )
    shutil.copy2(
        REPO_ROOT / "artifacts" / "models" / "registry.json",
        clone_root / "artifacts" / "models" / "registry.json",
    )
    shutil.copytree(
        REPO_ROOT / "artifacts" / "models" / "petrotwin-m4-v1",
        clone_root / "artifacts" / "models" / "petrotwin-m4-v1",
    )
    for csv_name in (
        "brent_crude_prices.csv",
        "usd_vnd_rates.csv",
        "data_price_petro.csv",
        "comeco_fuel_prices.csv",
    ):
        shutil.copy2(REPO_ROOT / "data" / "raw" / csv_name, clone_root / "data" / "raw" / csv_name)

    svc = PetroTwinForecastService(
        config_path=clone_root / "configs" / "mlops.yaml",
        repo_root=clone_root,
        auto_load=True,
    )
    try:
        assert svc.package is not None
        assert svc.package.package_id == "petrotwin-m4-v1"
        assert svc.package.package_dir.resolve() == (
            clone_root / "artifacts" / "models" / "petrotwin-m4-v1"
        ).resolve()

        with TestClient(create_app(service=svc)) as client:
            health = client.get("/health")
            assert health.status_code == 200
            assert health.json()["package_loaded"] is True

            ready = client.get("/ready")
            assert ready.status_code == 200
            assert ready.json()["ready"] is True
            assert ready.json()["package_id"] == "petrotwin-m4-v1"
    finally:
        svc.close()
