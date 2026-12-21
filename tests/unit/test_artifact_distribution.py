"""Integration tests for S3/R2 Model Artifact Distribution, SHA-256 verification, and rollback.

Uses a real in-process HTTP S3/R2 stub (ThreadingHTTPServer) to verify:
1. End-to-end upload -> DB model_registry metadata (credential-free URI + SHA-256) -> Render download & load.
2. Transient HTTP 503 retry recovery on both upload and download.
3. Tampered archive bytes / wrong SHA-256 -> fail-closed rejection + automatic rollback to previous Champion.
4. Missing remote artifact (404) -> fail-closed rejection + automatic rollback to previous Champion.
5. Package version/id mismatch inside manifest.json -> fail-closed rejection + automatic rollback.
6. Credential-bearing artifact URIs are rejected before upload, download, or DB persistence.
7. Local SQLite development mode continues working with zero PETROTWIN_ARTIFACT_* env vars.
"""

from __future__ import annotations

import json
import shutil
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest
import yaml

from backend.app.service import PetroTwinForecastService
from petrotwin.monitoring.artifact_store import (
    ArtifactChecksumError,
    ArtifactRegistryConfig,
    ArtifactStoreError,
    ArtifactVersionMismatchError,
    S3ArtifactStore,
    compute_file_sha256,
    validate_credential_free_uri,
)
from petrotwin.monitoring.forecast_log import ForecastLogStore

REPO_ROOT = Path(__file__).resolve().parents[2]
REAL_T35_PKG = REPO_ROOT / "artifacts" / "models" / "petrotwin-m4-v1"


class _FakeS3State:
    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}
        self.put_failures_remaining: int = 0
        self.get_failures_remaining: int = 0
        self.requests_seen: list[tuple[str, str, str]] = []


def _start_fake_s3_server() -> tuple[ThreadingHTTPServer, _FakeS3State, str]:
    state = _FakeS3State()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return

        def do_PUT(self) -> None:
            auth = self.headers.get("Authorization", "")
            state.requests_seen.append(("PUT", self.path, auth))
            length = int(self.headers.get("Content-Length", "0"))
            body = self.rfile.read(length)
            if not auth.startswith("AWS4-HMAC-SHA256 "):
                self.send_response(403)
                self.end_headers()
                return
            if state.put_failures_remaining > 0:
                state.put_failures_remaining -= 1
                self.send_response(503)
                self.end_headers()
                self.wfile.write(b"Transient 503")
                return
            state.objects[self.path] = body
            self.send_response(200)
            self.end_headers()

        def do_GET(self) -> None:
            auth = self.headers.get("Authorization", "")
            state.requests_seen.append(("GET", self.path, auth))
            if not auth.startswith("AWS4-HMAC-SHA256 "):
                self.send_response(403)
                self.end_headers()
                return
            if state.get_failures_remaining > 0:
                state.get_failures_remaining -= 1
                self.send_response(503)
                self.end_headers()
                self.wfile.write(b"Transient 503")
                return
            payload = state.objects.get(self.path)
            if payload is None:
                self.send_response(404)
                self.end_headers()
                self.wfile.write(b"Not Found")
                return
            self.send_response(200)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def do_DELETE(self) -> None:
            auth = self.headers.get("Authorization", "")
            state.requests_seen.append(("DELETE", self.path, auth))
            if not auth.startswith("AWS4-HMAC-SHA256 "):
                self.send_response(403)
                self.end_headers()
                return
            state.objects.pop(self.path, None)
            self.send_response(204)
            self.end_headers()

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, state, f"http://127.0.0.1:{port}"


def _make_store(endpoint_url: str, cache_dir: Path) -> S3ArtifactStore:
    cfg = ArtifactRegistryConfig(
        bucket="petrotwin-models",
        endpoint_url=endpoint_url,
        access_key_id="AKIA_TEST_KEY",
        secret_access_key="SECRET_TEST_VALUE",
        region="auto",
        prefix="models",
        timeout_seconds=5.0,
        retry_attempts=3,
        retry_backoff_seconds=0.01,
        cache_dir=cache_dir,
    )
    return S3ArtifactStore(cfg, sleep_fn=lambda _: None)


def _clone_package(dest_dir: Path, *, package_id: str | None = None, package_version: str | None = None) -> Path:
    shutil.copytree(REAL_T35_PKG, dest_dir)
    if package_id is not None or package_version is not None:
        manifest_path = dest_dir / "manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        if package_id is not None:
            manifest["package_id"] = package_id
        if package_version is not None:
            manifest["package_version"] = package_version
        manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return dest_dir


def _write_temp_mlops_config(tmp_path: Path, db_path: Path, registry_path: Path) -> Path:
    base_cfg = yaml.safe_load((REPO_ROOT / "configs" / "mlops.yaml").read_text(encoding="utf-8"))
    base_cfg["monitoring"]["db_path"] = str(db_path)
    base_cfg["package"]["registry_path"] = str(registry_path)
    base_cfg["package"]["default_package_dir"] = str(REAL_T35_PKG)
    base_cfg["trigger"]["state_path"] = str(tmp_path / "trigger_state.json")
    cfg_path = tmp_path / "mlops.yaml"
    cfg_path.write_text(yaml.safe_dump(base_cfg, sort_keys=False), encoding="utf-8")
    return cfg_path


@pytest.mark.parametrize(
    "bad_uri",
    [
        "https://bucket.r2.cloudflarestorage.com/models/a.tar.gz",
        "s3://AKIA:SECRET@petrotwin-models/models/a.tar.gz",
        "r2://petrotwin-models/models/a.tar.gz?X-Amz-Signature=deadbeef",
        "r2://petrotwin-models/models/secret_key.tar.gz",
        "r2://petrotwin-models/",
    ],
)
def test_credential_free_uri_validation_rejects_unsafe_uris(bad_uri: str, tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        validate_credential_free_uri(bad_uri)

    store = ForecastLogStore(tmp_path / "forecast_log.db")
    with pytest.raises(ValueError):
        store.promote_model_registry_entry(
            package_id="pkg-unsafe",
            package_version="1.0.0",
            package_dir="artifacts/models/pkg-unsafe",
            dataset_run_id="run-1",
            manifest_sha256="a" * 64,
            artifact_uri=bad_uri,
            artifact_sha256="b" * 64,
        )


def test_e2e_artifact_upload_and_render_verified_download_with_retry(tmp_path: Path) -> None:
    server, state, endpoint = _start_fake_s3_server()
    try:
        # Inject one transient 503 on PUT and one transient 503 on GET to verify retry recovery
        state.put_failures_remaining = 1
        state.get_failures_remaining = 1

        upload_store = _make_store(endpoint, tmp_path / "ci_cache")
        render_store = _make_store(endpoint, tmp_path / "render_cache")

        candidate_dir = _clone_package(tmp_path / "candidate_v1")
        db_path = tmp_path / "forecast_log.db"
        cfg_path = _write_temp_mlops_config(tmp_path, db_path, tmp_path / "registry.json")

        uploaded = upload_store.upload_package(
            package_dir=candidate_dir,
            package_id="petrotwin-m4-v1",
            package_version="1.0.0",
        )
        db = ForecastLogStore(db_path)
        db_entry = db.promote_model_registry_entry(
            package_id="petrotwin-m4-v1",
            package_version="1.0.0",
            package_dir=str(candidate_dir),
            dataset_run_id="run-20261208",
            manifest_sha256=compute_file_sha256(candidate_dir / "manifest.json"),
            artifact_uri=uploaded.artifact_uri,
            artifact_sha256=uploaded.artifact_sha256,
        )
        assert db_entry["artifact_uri"].startswith("s3://petrotwin-models/models/petrotwin-m4-v1/1.0.0/")
        assert len(db_entry["artifact_sha256"]) == 64
        # Ensure credentials never leak into DB metadata
        serialized = json.dumps(db_entry)
        assert "AKIA_TEST_KEY" not in serialized
        assert "SECRET_TEST_VALUE" not in serialized

        # Remove local candidate directory to prove Render downloads exclusively from object storage
        shutil.rmtree(candidate_dir)
        assert not candidate_dir.exists()

        svc = PetroTwinForecastService(
            config_path=cfg_path,
            repo_root=REPO_ROOT,
            auto_load=True,
            artifact_store=render_store,
        )
        try:
            assert svc.package is not None
            assert svc.package.package_id == "petrotwin-m4-v1"
            assert svc.package.package_version == "1.0.0"
            assert svc._active_artifact_uri == db_entry["artifact_uri"]
            assert svc._rollback_info is None
        finally:
            svc.close()
    finally:
        server.shutdown()


def test_corrupted_checksum_refuses_load_and_rolls_back_to_previous_champion(tmp_path: Path) -> None:
    server, state, endpoint = _start_fake_s3_server()
    try:
        art_store = _make_store(endpoint, tmp_path / "render_cache")
        db_path = tmp_path / "forecast_log.db"
        cfg_path = _write_temp_mlops_config(tmp_path, db_path, tmp_path / "registry.json")
        db = ForecastLogStore(db_path)

        # 1. Upload & promote verified Champion v1 (real T35 package)
        champ_dir = _clone_package(tmp_path / "champ_v1")
        champ_up = art_store.upload_package(
            package_dir=champ_dir,
            package_id="petrotwin-m4-v1",
            package_version="1.0.0",
        )
        db.promote_model_registry_entry(
            package_id="petrotwin-m4-v1",
            package_version="1.0.0",
            package_dir="/nonexistent/ci/champ_v1",
            dataset_run_id="run-v1",
            manifest_sha256=compute_file_sha256(champ_dir / "manifest.json"),
            artifact_uri=champ_up.artifact_uri,
            artifact_sha256=champ_up.artifact_sha256,
        )

        # 2. Upload & promote Challenger v2, then tamper with remote object bytes
        bad_dir = _clone_package(
            tmp_path / "bad_v2",
            package_id="petrotwin-bad-v2",
            package_version="2.0.0",
        )
        bad_up = art_store.upload_package(
            package_dir=bad_dir,
            package_id="petrotwin-bad-v2",
            package_version="2.0.0",
        )
        db.promote_model_registry_entry(
            package_id="petrotwin-bad-v2",
            package_version="2.0.0",
            package_dir="/nonexistent/ci/bad_v2",
            dataset_run_id="run-v2",
            manifest_sha256=compute_file_sha256(bad_dir / "manifest.json"),
            artifact_uri=bad_up.artifact_uri,
            artifact_sha256=bad_up.artifact_sha256,
        )

        # Corrupt the uploaded v2 archive in remote storage
        _, bad_object_key = validate_credential_free_uri(bad_up.artifact_uri)
        bad_path_key = f"/petrotwin-models/{bad_object_key}"
        state.objects[bad_path_key] = state.objects[bad_path_key] + b"TAMPERED"

        # Direct download_and_verify must raise ArtifactChecksumError
        with pytest.raises(ArtifactChecksumError):
            art_store.download_and_verify_package(
                artifact_uri=bad_up.artifact_uri,
                expected_sha256=bad_up.artifact_sha256,
                expected_package_id="petrotwin-bad-v2",
                expected_package_version="2.0.0",
            )

        # Service startup must refuse bad v2 and automatically roll back to previous Champion v1
        svc = PetroTwinForecastService(
            config_path=cfg_path,
            repo_root=REPO_ROOT,
            auto_load=True,
            artifact_store=art_store,
        )
        try:
            assert svc.package is not None
            assert svc.package.package_id == "petrotwin-m4-v1"
            assert svc.package.package_version == "1.0.0"
            assert svc._rollback_info is not None
            assert svc._rollback_info["rolled_back_from_package_id"] == "petrotwin-bad-v2"
            assert svc._rollback_info["restored_package_id"] == "petrotwin-m4-v1"
            assert svc._rollback_info["source"] == "persistent_registry_previous"
            assert "ArtifactChecksumError" in svc._rollback_info["reason"]
        finally:
            svc.close()
    finally:
        server.shutdown()


def test_missing_artifact_and_version_mismatch_fail_closed_with_rollback(tmp_path: Path) -> None:
    server, _state, endpoint = _start_fake_s3_server()
    try:
        art_store = _make_store(endpoint, tmp_path / "render_cache")
        db_path = tmp_path / "forecast_log.db"
        cfg_path = _write_temp_mlops_config(tmp_path, db_path, tmp_path / "registry.json")
        db = ForecastLogStore(db_path)

        # Champion v1 in remote storage (real T35 package)
        champ_dir = _clone_package(tmp_path / "champ_v1")
        champ_up = art_store.upload_package(
            package_dir=champ_dir,
            package_id="petrotwin-m4-v1",
            package_version="1.0.0",
        )
        db.promote_model_registry_entry(
            package_id="petrotwin-m4-v1",
            package_version="1.0.0",
            package_dir="/nonexistent/ci/champ_v1",
            dataset_run_id="run-v1",
            manifest_sha256=compute_file_sha256(champ_dir / "manifest.json"),
            artifact_uri=champ_up.artifact_uri,
            artifact_sha256=champ_up.artifact_sha256,
        )

        # Case A: Version mismatch (archive contains 1.0.0, registry claims 9.9.9)
        with pytest.raises(ArtifactVersionMismatchError):
            art_store.download_and_verify_package(
                artifact_uri=champ_up.artifact_uri,
                expected_sha256=champ_up.artifact_sha256,
                expected_package_id="petrotwin-m4-v1",
                expected_package_version="9.9.9",
            )

        # Case B: Missing artifact (404) promoted as active -> service rolls back to Champion v1
        db.promote_model_registry_entry(
            package_id="petrotwin-missing-v3",
            package_version="3.0.0",
            package_dir="/nonexistent/ci/missing_v3",
            dataset_run_id="run-v3",
            manifest_sha256="c" * 64,
            artifact_uri="r2://petrotwin-models/models/petrotwin-missing-v3/3.0.0/missing.tar.gz",
            artifact_sha256="d" * 64,
        )
        with pytest.raises(ArtifactStoreError):
            art_store.download_and_verify_package(
                artifact_uri="r2://petrotwin-models/models/petrotwin-missing-v3/3.0.0/missing.tar.gz",
                expected_sha256="d" * 64,
                expected_package_id="petrotwin-missing-v3",
                expected_package_version="3.0.0",
            )

        svc = PetroTwinForecastService(
            config_path=cfg_path,
            repo_root=REPO_ROOT,
            auto_load=True,
            artifact_store=art_store,
        )
        try:
            assert svc.package is not None
            assert svc.package.package_id == "petrotwin-m4-v1"
            assert svc._rollback_info is not None
            assert svc._rollback_info["rolled_back_from_package_id"] == "petrotwin-missing-v3"
            assert svc._rollback_info["restored_package_id"] == "petrotwin-m4-v1"
            assert svc._rollback_info["source"] == "persistent_registry_previous"
        finally:
            svc.close()
    finally:
        server.shutdown()


def test_local_sqlite_dev_works_without_artifact_env_vars(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for var in (
        "PETROTWIN_DB_HOST",
        "PETROTWIN_DB_USER",
        "PETROTWIN_DB_PASSWORD",
        "PETROTWIN_ARTIFACT_BUCKET",
        "PETROTWIN_ARTIFACT_ENDPOINT_URL",
        "PETROTWIN_ARTIFACT_ACCESS_KEY_ID",
        "PETROTWIN_ARTIFACT_SECRET_ACCESS_KEY",
    ):
        monkeypatch.delenv(var, raising=False)

    db_path = tmp_path / "local_dev.db"
    cfg_path = _write_temp_mlops_config(tmp_path, db_path, tmp_path / "local_registry.json")
    svc = PetroTwinForecastService(config_path=cfg_path, repo_root=REPO_ROOT, auto_load=True)
    try:
        assert svc.artifact_store is None
        assert svc.package is not None
        assert svc.package.package_id == "petrotwin-m4-v1"
        assert svc._rollback_info is None
    finally:
        svc.close()


def test_sigv4_r2_auto_region_host_normalization_and_no_credential_leaks(
    caplog: pytest.LogCaptureFixture,
) -> None:
    from datetime import UTC, datetime

    from petrotwin.monitoring.artifact_store import _build_sigv4_headers

    fixed_now = datetime(2026, 12, 8, 10, 0, 0, tzinfo=UTC)
    empty_sha = "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"

    url, headers = _build_sigv4_headers(
        method="GET",
        endpoint_url="https://ACCT123.R2.CLOUDFLARESTORAGE.COM:443",
        bucket="petrotwin-models",
        object_key="models/petrotwin-m4-v1/1.0.0/package.tar.gz",
        access_key_id="AKIA_SUPER_SECRET_ID",
        secret_access_key="VERY_SECRET_KEY_VALUE",
        region="auto",
        payload_sha256=empty_sha,
        now_utc=fixed_now,
    )
    assert url == (
        "https://acct123.r2.cloudflarestorage.com/"
        "petrotwin-models/models/petrotwin-m4-v1/1.0.0/package.tar.gz"
    )
    assert headers["x-amz-date"] == "20261208T100000Z"
    assert headers["x-amz-content-sha256"] == empty_sha
    assert "Credential=AKIA_SUPER_SECRET_ID/20261208/auto/s3/aws4_request" in headers["Authorization"]
    assert "SignedHeaders=host;x-amz-content-sha256;x-amz-date" in headers["Authorization"]

    # ArtifactRegistryConfig repr must never expose credentials
    cfg = ArtifactRegistryConfig(
        bucket="petrotwin-models",
        endpoint_url="https://acct123.r2.cloudflarestorage.com",
        access_key_id="AKIA_SUPER_SECRET_ID",
        secret_access_key="VERY_SECRET_KEY_VALUE",
        region="auto",
    )
    cfg_repr = repr(cfg)
    assert "AKIA_SUPER_SECRET_ID" not in cfg_repr
    assert "VERY_SECRET_KEY_VALUE" not in cfg_repr


def test_staging_smoke_test_script_upload_download_verify_and_cleanup(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    from scripts.smoke_test_artifact_store import run_smoke_test

    server, state, endpoint = _start_fake_s3_server()
    try:
        staging_cfg = ArtifactRegistryConfig(
            bucket="petrotwin-models-staging",
            endpoint_url=endpoint,
            access_key_id="AKIA_TEST_KEY",
            secret_access_key="SECRET_TEST_VALUE",
            region="auto",
            prefix="models/_smoke_test",
            timeout_seconds=5.0,
            retry_attempts=3,
            retry_backoff_seconds=0.01,
            cache_dir=tmp_path / "smoke_cache",
        )
        art_store = S3ArtifactStore(staging_cfg, sleep_fn=lambda _: None)
        staging_env = {
            "APP_ENV": "staging",
            "PETROTWIN_STAGING_CONFIRMED": "true",
            "PETROTWIN_ARTIFACT_BUCKET": "petrotwin-models-staging",
            "PETROTWIN_ARTIFACT_ENDPOINT_URL": endpoint,
            "PETROTWIN_STAGING_ALLOWED_ARTIFACT_BUCKETS": "petrotwin-models-staging",
        }
        with caplog.at_level("INFO"):
            result = run_smoke_test(art_store, env=staging_env, allow_local_http=True)

        assert result["status"] == "PASS"
        assert result["checksum_verified"] is True
        assert result["cleaned_up"] is True
        assert len(state.objects) == 0  # Remote smoke-test object was deleted
        assert any(method == "DELETE" for method, _, _ in state.requests_seen)
        # Verify no credentials leaked into logs or result JSON
        combined_text = caplog.text + json.dumps(result)
        assert "AKIA_TEST_KEY" not in combined_text
        assert "SECRET_TEST_VALUE" not in combined_text
    finally:
        server.shutdown()


def test_rollback_exposes_registry_drift_warning_and_no_previous_champion_fails_closed(
    tmp_path: Path,
) -> None:
    server, _state, endpoint = _start_fake_s3_server()
    try:
        art_store = _make_store(endpoint, tmp_path / "render_cache")
        db_path = tmp_path / "forecast_log.db"
        cfg_path = _write_temp_mlops_config(tmp_path, db_path, tmp_path / "registry.json")
        db = ForecastLogStore(db_path)

        # Case 1: Active fails, previous Champion exists -> serves Champion WITH drift warning
        champ_dir = _clone_package(tmp_path / "champ_v1")
        champ_up = art_store.upload_package(
            package_dir=champ_dir,
            package_id="petrotwin-m4-v1",
            package_version="1.0.0",
        )
        db.promote_model_registry_entry(
            package_id="petrotwin-m4-v1",
            package_version="1.0.0",
            package_dir="/nonexistent/ci/champ_v1",
            dataset_run_id="run-v1",
            manifest_sha256=compute_file_sha256(champ_dir / "manifest.json"),
            artifact_uri=champ_up.artifact_uri,
            artifact_sha256=champ_up.artifact_sha256,
        )
        db.promote_model_registry_entry(
            package_id="petrotwin-broken-v2",
            package_version="2.0.0",
            package_dir="/nonexistent/ci/broken_v2",
            dataset_run_id="run-v2",
            manifest_sha256="e" * 64,
            artifact_uri="r2://petrotwin-models/models/petrotwin-broken-v2/2.0.0/missing.tar.gz",
            artifact_sha256="f" * 64,
        )

        svc = PetroTwinForecastService(
            config_path=cfg_path,
            repo_root=REPO_ROOT,
            auto_load=True,
            artifact_store=art_store,
        )
        try:
            health = svc.get_health()
            ready = svc.get_readiness()
            assert health["package_loaded"] is True
            assert health["package_id"] == "petrotwin-m4-v1"
            assert health["status"] == "degraded"
            assert health["rollback_active"] is True
            assert health["registry_drift_detected"] is True
            assert health["registry_active_package_id"] == "petrotwin-broken-v2"
            assert health["registry_active_package_version"] == "2.0.0"
            assert health["registry_drift_warning"] is not None
            assert ready["ready"] is True
            assert ready["registry_drift_detected"] is True
        finally:
            svc.close()

        # Case 2: No previous Champion in DB AND no local fallback -> fail closed cleanly
        db2_path = tmp_path / "no_prev.db"
        cfg2_path = _write_temp_mlops_config(tmp_path, db2_path, tmp_path / "no_prev_reg.json")
        cfg2 = yaml.safe_load(cfg2_path.read_text(encoding="utf-8"))
        cfg2["package"]["default_package_dir"] = str(tmp_path / "missing_default_pkg")
        cfg2_path.write_text(yaml.safe_dump(cfg2, sort_keys=False), encoding="utf-8")

        db2 = ForecastLogStore(db2_path)
        db2.promote_model_registry_entry(
            package_id="petrotwin-only-broken-v2",
            package_version="2.0.0",
            package_dir="/nonexistent/ci/broken_only",
            dataset_run_id="run-v2",
            manifest_sha256="e" * 64,
            artifact_uri="r2://petrotwin-models/models/petrotwin-only-broken-v2/2.0.0/missing.tar.gz",
            artifact_sha256="f" * 64,
        )

        svc2 = PetroTwinForecastService(
            config_path=cfg2_path,
            repo_root=REPO_ROOT,
            auto_load=True,
            artifact_store=art_store,
        )
        try:
            assert svc2.package is None
            assert svc2.inference is None
            health2 = svc2.get_health()
            ready2 = svc2.get_readiness()
            assert health2["package_loaded"] is False
            assert health2["status"] == "degraded"
            assert ready2["ready"] is False
            assert ready2["status"] == "not_ready"
        finally:
            svc2.close()
    finally:
        server.shutdown()


def test_migration_006_and_007_idempotency_and_non_destructive_rollback() -> None:
    from petrotwin.db.migrations import (
        ARTIFACT_REGISTRY_COLUMNS,
        _apply_006_idempotent,
        _apply_007_idempotent,
        discover_migrations,
        split_sql_statements,
    )

    migs = {m.version: m for m in discover_migrations(REPO_ROOT / "database" / "mysql")}
    assert "006" in migs
    assert "007" in migs

    # Non-destructive guarantee: no executable DROP TABLE statement in 006 or 007
    stmts_006 = " ".join(split_sql_statements(migs["006"].sql)).upper()
    stmts_007 = " ".join(split_sql_statements(migs["007"].sql)).upper()
    assert "DROP TABLE" not in stmts_006
    assert "DROP TABLE" not in stmts_007
    assert "artifact_uri" in migs["006"].sql
    assert "artifact_sha256" in migs["006"].sql
    assert "artifact_uri" in migs["007"].sql
    assert "artifact_sha256" in migs["007"].sql

    # Emulate pre-existing model_registry WITHOUT artifact_uri/artifact_sha256 and verify
    # _apply_006_idempotent / _apply_007_idempotent add ONLY missing columns without data loss.
    from unittest.mock import MagicMock

    executed_sql: list[str] = []
    present_cols: set[str] = {"registry_entry_id", "package_id", "package_version", "package_dir"}

    class _FakeConn:
        def execute(self, stmt: Any, params: dict[str, Any] | None = None) -> Any:
            sql_text = str(stmt)
            if "INFORMATION_SCHEMA.COLUMNS" in sql_text and params is not None:
                res = MagicMock()
                res.first.return_value = (1,) if params["column_name"] in present_cols else None
                return res
            executed_sql.append(sql_text)
            for col_name, _ in ARTIFACT_REGISTRY_COLUMNS:
                if f"ADD COLUMN {col_name}" in sql_text:
                    present_cols.add(col_name)
            return MagicMock()

    fake_conn = _FakeConn()
    _apply_006_idempotent(fake_conn, migs["006"])  # type: ignore[arg-type]
    assert "artifact_uri" in present_cols
    assert "artifact_sha256" in present_cols
    alter_count_first = sum("ALTER TABLE model_registry ADD COLUMN" in s for s in executed_sql)
    assert alter_count_first == 2

    # Re-running 007 on already-upgraded table is a pure idempotent no-op
    executed_sql.clear()
    _apply_007_idempotent(fake_conn, migs["007"])  # type: ignore[arg-type]
    assert executed_sql == []
