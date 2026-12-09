"""Staging smoke-test script for PetroTwin S3 / Cloudflare R2 Model Artifact Store.

Exercises the full remote artifact lifecycle without requiring any Production DB credentials:
    1. Build an isolated temporary smoke-test package with manifest.json
    2. Upload tar.gz archive via SigV4 PUT (`upload_package`)
    3. Download & verify archive SHA-256, manifest SHA-256, and package_id/version
    4. Clean up remote test object via SigV4 DELETE (`delete_object`)

Required env vars for live staging R2/S3 (never logged or printed):
    PETROTWIN_ARTIFACT_BUCKET
    PETROTWIN_ARTIFACT_ENDPOINT_URL
    PETROTWIN_ARTIFACT_ACCESS_KEY_ID
    PETROTWIN_ARTIFACT_SECRET_ACCESS_KEY
Optional env vars:
    PETROTWIN_ARTIFACT_REGION (default: "auto" for Cloudflare R2)
    PETROTWIN_ARTIFACT_PREFIX (default: "models")
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import tempfile
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from petrotwin.monitoring.artifact_store import (
    ArtifactRegistryConfig,
    S3ArtifactStore,
)
from petrotwin.monitoring.staging_guard import (
    StagingGuardError,
    assert_staging_bucket_safe,
    assert_staging_smoke_object_safe,
)


def run_smoke_test(
    store: S3ArtifactStore,
    *,
    env: dict[str, str] | None = None,
    allow_local_http: bool = False,
) -> dict[str, Any]:
    """Execute upload -> download -> SHA-256 verification -> cleanup against a staging `store`.

    Enforces exact staging bucket/account allowlists before upload AND binds cleanup strictly
    to the exact object URI + run token created by THIS smoke-test execution.
    """
    assert_staging_bucket_safe(
        store.config.bucket,
        endpoint_url=store.config.endpoint_url,
        env=env,
        allow_local_http=allow_local_http,
    )
    smoke_prefix = store.config.prefix.strip("/")
    if "_smoke_test" not in smoke_prefix.split("/"):
        raise StagingGuardError(
            "Refusing smoke test: store.config.prefix must include dedicated '_smoke_test' segment."
        )

    run_token = uuid.uuid4().hex[:10]
    package_id = f"smoke-test-{run_token}"
    package_version = "0.0.1-smoke"
    uploaded_uri: str | None = None
    cleaned_up = False

    with tempfile.TemporaryDirectory(prefix="petrotwin-smoke-") as td:
        root = Path(td)
        pkg_dir = root / "pkg"
        pkg_dir.mkdir(parents=True, exist_ok=True)

        payload_file = pkg_dir / "payload.txt"
        payload_file.write_text(
            f"petrotwin-artifact-smoke-test:{run_token}:{datetime.now(UTC).isoformat()}\n",
            encoding="utf-8",
        )
        manifest = {
            "schema_version": "petrotwin-model-package-v1",
            "package_id": package_id,
            "package_version": package_version,
            "smoke_test": True,
            "run_token": run_token,
        }
        manifest_bytes = (json.dumps(manifest, indent=2, sort_keys=True) + "\n").encode("utf-8")
        (pkg_dir / "manifest.json").write_bytes(manifest_bytes)
        expected_manifest_sha = hashlib.sha256(manifest_bytes).hexdigest()

        try:
            uploaded = store.upload_package(
                package_dir=pkg_dir,
                package_id=package_id,
                package_version=package_version,
            )
            uploaded_uri = uploaded.artifact_uri

            extracted_dir = store.download_and_verify_package(
                artifact_uri=uploaded.artifact_uri,
                expected_sha256=uploaded.artifact_sha256,
                expected_package_id=package_id,
                expected_package_version=package_version,
                expected_manifest_sha256=expected_manifest_sha,
                cache_dir=root / "download_cache",
            )
            downloaded_payload = (extracted_dir / "payload.txt").read_text(encoding="utf-8")
            if run_token not in downloaded_payload:
                raise RuntimeError("Downloaded smoke-test payload content mismatch.")
        finally:
            if uploaded_uri is not None:
                assert_staging_smoke_object_safe(
                    artifact_uri=uploaded_uri,
                    expected_bucket=store.config.bucket,
                    expected_smoke_prefix=smoke_prefix,
                    expected_run_token=run_token,
                    expected_artifact_uri=uploaded_uri,
                    env=env,
                    allow_local_http=allow_local_http,
                )
                store.delete_object(artifact_uri=uploaded_uri)
                cleaned_up = True

    return {
        "status": "PASS",
        "bucket": store.config.bucket,
        "region": store.config.region,
        "artifact_uri": uploaded_uri,
        "artifact_sha256": uploaded.artifact_sha256,
        "size_bytes": uploaded.size_bytes,
        "checksum_verified": True,
        "cleaned_up": cleaned_up,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run staging upload/download/checksum/cleanup smoke test against R2/S3."
    )
    parser.add_argument(
        "--prefix",
        default=None,
        help="Optional override prefix (must include '_smoke_test'; default: <prefix>/_smoke_test).",
    )
    args = parser.parse_args(argv)

    try:
        assert_staging_bucket_safe()
    except StagingGuardError as exc:
        print(
            json.dumps(
                {
                    "status": "BLOCKED",
                    "guard": "staging_bucket",
                    "reason": str(exc),
                },
                indent=2,
            )
        )
        return 2

    cfg = ArtifactRegistryConfig.from_env()
    if cfg is None:
        print(
            json.dumps(
                {
                    "status": "BLOCKED",
                    "reason": (
                        "Missing PETROTWIN_ARTIFACT_BUCKET / PETROTWIN_ARTIFACT_ENDPOINT_URL / "
                        "PETROTWIN_ARTIFACT_ACCESS_KEY_ID / PETROTWIN_ARTIFACT_SECRET_ACCESS_KEY."
                    ),
                },
                indent=2,
            )
        )
        return 2

    smoke_prefix = (args.prefix or f"{cfg.prefix}/_smoke_test").strip("/")
    smoke_cfg = ArtifactRegistryConfig(
        bucket=cfg.bucket,
        endpoint_url=cfg.endpoint_url,
        access_key_id=cfg.access_key_id,
        secret_access_key=cfg.secret_access_key,
        region=cfg.region,
        prefix=smoke_prefix,
        timeout_seconds=cfg.timeout_seconds,
        retry_attempts=cfg.retry_attempts,
        retry_backoff_seconds=cfg.retry_backoff_seconds,
        cache_dir=cfg.cache_dir,
    )
    try:
        result = run_smoke_test(S3ArtifactStore(smoke_cfg))
    except StagingGuardError as exc:
        print(
            json.dumps(
                {
                    "status": "BLOCKED",
                    "guard": "staging_smoke_prefix",
                    "reason": str(exc),
                },
                indent=2,
            )
        )
        return 2
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
