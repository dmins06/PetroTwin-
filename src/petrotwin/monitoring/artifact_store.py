"""S3-compatible / Cloudflare R2 Model Artifact Registry (zero-extra-dependency SigV4 over requests).

Provides deterministic tar.gz packaging, SigV4-authenticated upload/download with retry and
timeout, strict SHA-256 integrity verification, safe archive extraction (TarSlip guard),
and credential-free URI validation (`s3://<bucket>/<key>` or `r2://<bucket>/<key>`).
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import shutil
import tarfile
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlparse

import requests

logger = logging.getLogger("petrotwin.monitoring.artifact_store")

DEFAULT_REGION = "auto"
DEFAULT_PREFIX = "models"
DEFAULT_TIMEOUT_SECONDS = 30.0
DEFAULT_RETRY_ATTEMPTS = 3
DEFAULT_RETRY_BACKOFF_SECONDS = 1.0
DEFAULT_CACHE_DIR = Path("artifacts/models/cache")

_FORBIDDEN_URI_TOKENS = (
    "@",
    "awsaccesskeyid",
    "x-amz-signature",
    "x-amz-credential",
    "secret",
    "password=",
    "token=",
)


class ArtifactStoreError(RuntimeError):
    """Base error for remote model artifact storage failures."""


class ArtifactChecksumError(ArtifactStoreError):
    """Raised when downloaded artifact SHA-256 or manifest digest does not match expected value."""


class ArtifactVersionMismatchError(ArtifactStoreError):
    """Raised when extracted package_id or package_version does not match registry metadata."""


def validate_credential_free_uri(uri: str) -> tuple[str, str]:
    """Validate an artifact URI (`s3://bucket/key` or `r2://bucket/key`) contains no credentials.

    Returns `(bucket, object_key)`.
    """
    cleaned = (uri or "").strip()
    parsed = urlparse(cleaned)
    if parsed.scheme not in {"s3", "r2"}:
        raise ValueError(f"Unsupported artifact URI scheme (expected s3:// or r2://): {cleaned!r}")
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError("Artifact URI must not contain embedded credentials or query parameters.")
    lower = cleaned.lower()
    if any(tok in lower for tok in _FORBIDDEN_URI_TOKENS):
        raise ValueError("Artifact URI contains forbidden credential-like token.")
    bucket = parsed.netloc.strip()
    key = parsed.path.lstrip("/").strip()
    if not bucket or not key:
        raise ValueError(f"Artifact URI must include both bucket and object key: {cleaned!r}")
    return bucket, key


def compute_file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _sign_hmac(key: bytes, msg: str) -> bytes:
    return hmac.new(key, msg.encode("utf-8"), hashlib.sha256).digest()


def _build_sigv4_headers(
    *,
    method: str,
    endpoint_url: str,
    bucket: str,
    object_key: str,
    access_key_id: str,
    secret_access_key: str,
    region: str,
    payload_sha256: str,
    content_type: str | None = None,
    now_utc: datetime | None = None,
) -> tuple[str, dict[str, str]]:
    """Build path-style S3/R2 URL and AWS Signature Version 4 headers."""
    dt = now_utc or datetime.now(UTC)
    amz_date = dt.strftime("%Y%m%dT%H%M%SZ")
    date_stamp = dt.strftime("%Y%m%d")

    parsed_ep = urlparse(endpoint_url.rstrip("/"))
    if parsed_ep.scheme not in {"http", "https"} or not parsed_ep.netloc:
        raise ValueError(f"Invalid S3/R2 endpoint_url: {endpoint_url!r}")

    base_path = parsed_ep.path.rstrip("/")
    encoded_key = quote(object_key.lstrip("/"), safe="/-_.~")
    canonical_uri = f"{base_path}/{quote(bucket, safe='-_.~')}/{encoded_key}"
    # Normalize Host header to match what HTTP clients send over the wire
    # (lowercase hostname, omit default ports 443 for https and 80 for http).
    hostname = (parsed_ep.hostname or "").lower()
    port = parsed_ep.port
    is_default_port = (parsed_ep.scheme == "https" and port == 443) or (
        parsed_ep.scheme == "http" and port == 80
    )
    canonical_host = f"{hostname}:{port}" if (port is not None and not is_default_port) else hostname
    full_url = f"{parsed_ep.scheme}://{canonical_host}{canonical_uri}"

    headers_to_sign: dict[str, str] = {
        "host": canonical_host,
        "x-amz-content-sha256": payload_sha256,
        "x-amz-date": amz_date,
    }
    if content_type:
        headers_to_sign["content-type"] = content_type

    sorted_keys = sorted(headers_to_sign.keys())
    canonical_headers = "".join(f"{k}:{headers_to_sign[k]}\n" for k in sorted_keys)
    signed_headers = ";".join(sorted_keys)

    canonical_request = (
        f"{method.upper()}\n{canonical_uri}\n\n"
        f"{canonical_headers}\n{signed_headers}\n{payload_sha256}"
    )
    credential_scope = f"{date_stamp}/{region}/s3/aws4_request"
    string_to_sign = "\n".join(
        [
            "AWS4-HMAC-SHA256",
            amz_date,
            credential_scope,
            hashlib.sha256(canonical_request.encode("utf-8")).hexdigest(),
        ]
    )

    k_date = _sign_hmac(f"AWS4{secret_access_key}".encode(), date_stamp)
    k_region = _sign_hmac(k_date, region)
    k_service = _sign_hmac(k_region, "s3")
    k_signing = _sign_hmac(k_service, "aws4_request")
    signature = hmac.new(k_signing, string_to_sign.encode("utf-8"), hashlib.sha256).hexdigest()

    auth_header = (
        f"AWS4-HMAC-SHA256 Credential={access_key_id}/{credential_scope}, "
        f"SignedHeaders={signed_headers}, Signature={signature}"
    )

    request_headers = {
        "x-amz-content-sha256": payload_sha256,
        "x-amz-date": amz_date,
        "Authorization": auth_header,
    }
    if content_type:
        request_headers["Content-Type"] = content_type
    return full_url, request_headers


@dataclass(frozen=True)
class ArtifactRegistryConfig:
    """Configuration for Cloudflare R2 / S3-compatible model artifact storage."""

    bucket: str
    endpoint_url: str
    access_key_id: str = field(repr=False)
    secret_access_key: str = field(repr=False)
    region: str = DEFAULT_REGION
    prefix: str = DEFAULT_PREFIX
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS
    retry_attempts: int = DEFAULT_RETRY_ATTEMPTS
    retry_backoff_seconds: float = DEFAULT_RETRY_BACKOFF_SECONDS
    cache_dir: Path = DEFAULT_CACHE_DIR

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None) -> ArtifactRegistryConfig | None:
        source = env if env is not None else os.environ
        bucket = source.get("PETROTWIN_ARTIFACT_BUCKET", "").strip()
        endpoint = source.get("PETROTWIN_ARTIFACT_ENDPOINT_URL", "").strip()
        access_key = source.get("PETROTWIN_ARTIFACT_ACCESS_KEY_ID", "").strip()
        secret_key = source.get("PETROTWIN_ARTIFACT_SECRET_ACCESS_KEY", "").strip()
        if not (bucket and endpoint and access_key and secret_key):
            return None

        return cls(
            bucket=bucket,
            endpoint_url=endpoint,
            access_key_id=access_key,
            secret_access_key=secret_key,
            region=source.get("PETROTWIN_ARTIFACT_REGION", DEFAULT_REGION).strip() or DEFAULT_REGION,
            prefix=source.get("PETROTWIN_ARTIFACT_PREFIX", DEFAULT_PREFIX).strip("/") or DEFAULT_PREFIX,
            timeout_seconds=max(
                1.0, float(source.get("PETROTWIN_ARTIFACT_TIMEOUT_SECONDS", str(DEFAULT_TIMEOUT_SECONDS)))
            ),
            retry_attempts=max(
                1, int(source.get("PETROTWIN_ARTIFACT_RETRY_ATTEMPTS", str(DEFAULT_RETRY_ATTEMPTS)))
            ),
            retry_backoff_seconds=max(
                0.0,
                float(
                    source.get(
                        "PETROTWIN_ARTIFACT_RETRY_BACKOFF_SECONDS",
                        str(DEFAULT_RETRY_BACKOFF_SECONDS),
                    )
                ),
            ),
            cache_dir=Path(source.get("PETROTWIN_ARTIFACT_CACHE_DIR", str(DEFAULT_CACHE_DIR))),
        )


def create_deterministic_archive(package_dir: Path, archive_path: Path) -> str:
    """Pack a model package directory into a deterministic tar.gz and return its SHA-256."""
    if not package_dir.is_dir() or not (package_dir / "manifest.json").is_file():
        raise FileNotFoundError(f"Valid model package directory with manifest.json required: {package_dir}")

    archive_path.parent.mkdir(parents=True, exist_ok=True)
    files = sorted(p for p in package_dir.rglob("*") if p.is_file())
    with tarfile.open(archive_path, "w:gz", compresslevel=6) as tar:
        for file_path in files:
            rel = file_path.relative_to(package_dir).as_posix()
            info = tar.gettarinfo(file_path, arcname=rel)
            info.uid = 0
            info.gid = 0
            info.uname = ""
            info.gname = ""
            info.mtime = 0
            with file_path.open("rb") as fh:
                tar.addfile(info, fh)
    return compute_file_sha256(archive_path)


def safe_extract_archive(archive_path: Path, target_dir: Path) -> None:
    """Safely extract tar.gz into target_dir, rejecting path traversal and symlinks."""
    resolved_target = target_dir.resolve()
    target_dir.mkdir(parents=True, exist_ok=True)

    with tarfile.open(archive_path, "r:gz") as tar:
        members = tar.getmembers()
        for member in members:
            if member.issym() or member.islnk() or member.isdev():
                raise ArtifactStoreError(f"Refusing unsafe archive member type: {member.name}")
            dest = (resolved_target / member.name).resolve()
            if not dest.is_relative_to(resolved_target):
                raise ArtifactStoreError(f"Refusing path traversal in archive member: {member.name}")
        tar.extractall(path=resolved_target, members=members, filter="data")


@dataclass(frozen=True)
class UploadedArtifact:
    artifact_uri: str
    artifact_sha256: str
    size_bytes: int


class S3ArtifactStore:
    """S3 / Cloudflare R2 client for verified model package upload and download."""

    def __init__(
        self,
        config: ArtifactRegistryConfig,
        *,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        self.config = config
        self._sleep = sleep_fn

    def _request_with_retry(
        self,
        *,
        method: str,
        bucket: str,
        object_key: str,
        data: bytes | None = None,
        content_type: str | None = None,
    ) -> requests.Response:
        payload_hash = hashlib.sha256(data if data is not None else b"").hexdigest()
        last_exc: Exception | None = None

        for attempt in range(1, self.config.retry_attempts + 1):
            url, headers = _build_sigv4_headers(
                method=method,
                endpoint_url=self.config.endpoint_url,
                bucket=bucket,
                object_key=object_key,
                access_key_id=self.config.access_key_id,
                secret_access_key=self.config.secret_access_key,
                region=self.config.region,
                payload_sha256=payload_hash,
                content_type=content_type,
            )
            try:
                resp = requests.request(
                    method=method,
                    url=url,
                    headers=headers,
                    data=data,
                    timeout=self.config.timeout_seconds,
                )
                if 200 <= resp.status_code < 300:
                    return resp
                if resp.status_code in {408, 429, 500, 502, 503, 504} and attempt < self.config.retry_attempts:
                    delay = self.config.retry_backoff_seconds * attempt
                    logger.warning(
                        "Artifact store %s transient HTTP %d (attempt %d/%d); retrying in %.2fs",
                        method,
                        resp.status_code,
                        attempt,
                        self.config.retry_attempts,
                        delay,
                    )
                    if delay > 0:
                        self._sleep(delay)
                    continue
                raise ArtifactStoreError(
                    f"Artifact store {method} failed with HTTP {resp.status_code} for {bucket}/{object_key}."
                )
            except (requests.Timeout, requests.ConnectionError) as exc:
                last_exc = exc
                if attempt < self.config.retry_attempts:
                    delay = self.config.retry_backoff_seconds * attempt
                    logger.warning(
                        "Artifact store %s network error (%s, attempt %d/%d); retrying in %.2fs",
                        method,
                        type(exc).__name__,
                        attempt,
                        self.config.retry_attempts,
                        delay,
                    )
                    if delay > 0:
                        self._sleep(delay)
                    continue
                raise ArtifactStoreError(
                    f"Artifact store {method} failed after {attempt} attempt(s) ({type(exc).__name__})."
                ) from exc

        raise ArtifactStoreError(
            f"Artifact store {method} exhausted retries ({type(last_exc).__name__ if last_exc else 'unknown'})."
        )

    def upload_package(
        self,
        *,
        package_dir: str | Path,
        package_id: str,
        package_version: str,
    ) -> UploadedArtifact:
        """Archive, hash, and upload a verified model package directory to R2/S3."""
        pkg_path = Path(package_dir)
        object_key = f"{self.config.prefix}/{package_id}/{package_version}/package.tar.gz"
        artifact_uri = f"s3://{self.config.bucket}/{object_key}"
        validate_credential_free_uri(artifact_uri)

        with tempfile.TemporaryDirectory(prefix="petrotwin-upload-") as td:
            archive_path = Path(td) / "package.tar.gz"
            archive_sha256 = create_deterministic_archive(pkg_path, archive_path)
            archive_bytes = archive_path.read_bytes()

        self._request_with_retry(
            method="PUT",
            bucket=self.config.bucket,
            object_key=object_key,
            data=archive_bytes,
            content_type="application/gzip",
        )
        logger.info(
            "Uploaded model artifact %s (%d bytes, sha256=%s)",
            artifact_uri,
            len(archive_bytes),
            archive_sha256[:12],
        )
        return UploadedArtifact(
            artifact_uri=artifact_uri,
            artifact_sha256=archive_sha256,
            size_bytes=len(archive_bytes),
        )

    def download_and_verify_package(
        self,
        *,
        artifact_uri: str,
        expected_sha256: str,
        expected_package_id: str,
        expected_package_version: str,
        expected_manifest_sha256: str | None = None,
        cache_dir: Path | None = None,
    ) -> Path:
        """Download, SHA-256 verify, safely extract, and version-check a remote model package."""
        if not expected_sha256 or len(expected_sha256.strip()) != 64:
            raise ArtifactChecksumError("Missing or invalid expected SHA-256 checksum.")
        bucket, object_key = validate_credential_free_uri(artifact_uri)

        target_root = (cache_dir or self.config.cache_dir) / expected_package_id / expected_package_version
        manifest_cached = target_root / "manifest.json"
        if manifest_cached.is_file():
            try:
                self._verify_extracted_package(
                    target_root,
                    expected_package_id=expected_package_id,
                    expected_package_version=expected_package_version,
                    expected_manifest_sha256=expected_manifest_sha256,
                )
                return target_root
            except ArtifactStoreError:
                shutil.rmtree(target_root, ignore_errors=True)

        resp = self._request_with_retry(
            method="GET",
            bucket=bucket,
            object_key=object_key,
        )
        raw_bytes = resp.content
        actual_sha256 = hashlib.sha256(raw_bytes).hexdigest()
        if actual_sha256.lower() != expected_sha256.strip().lower():
            raise ArtifactChecksumError(
                f"Downloaded artifact SHA-256 mismatch for {artifact_uri}: "
                f"expected {expected_sha256[:12]}..., got {actual_sha256[:12]}..."
            )

        with tempfile.TemporaryDirectory(prefix="petrotwin-download-") as td:
            tmp_dir = Path(td)
            archive_path = tmp_dir / "package.tar.gz"
            archive_path.write_bytes(raw_bytes)
            staging_dir = tmp_dir / "extracted"
            safe_extract_archive(archive_path, staging_dir)

            self._verify_extracted_package(
                staging_dir,
                expected_package_id=expected_package_id,
                expected_package_version=expected_package_version,
                expected_manifest_sha256=expected_manifest_sha256,
            )

            if target_root.exists():
                shutil.rmtree(target_root)
            target_root.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(staging_dir), str(target_root))

        logger.info(
            "Verified and cached remote model package %s@%s from %s",
            expected_package_id,
            expected_package_version,
            artifact_uri,
        )
        return target_root

    def delete_object(self, *, artifact_uri: str) -> None:
        """Delete a remote object by credential-free URI (used for staging smoke-test cleanup)."""
        bucket, object_key = validate_credential_free_uri(artifact_uri)
        self._request_with_retry(
            method="DELETE",
            bucket=bucket,
            object_key=object_key,
        )
        logger.info("Deleted remote artifact object %s", artifact_uri)

    @staticmethod
    def _verify_extracted_package(
        pkg_dir: Path,
        *,
        expected_package_id: str,
        expected_package_version: str,
        expected_manifest_sha256: str | None = None,
    ) -> dict[str, Any]:
        manifest_path = pkg_dir / "manifest.json"
        if not manifest_path.is_file():
            raise ArtifactStoreError(f"Extracted artifact missing manifest.json: {pkg_dir}")

        raw_text = manifest_path.read_bytes().decode("utf-8").replace("\r\n", "\n")
        actual_manifest_sha = hashlib.sha256(raw_text.encode("utf-8")).hexdigest()
        if (
            expected_manifest_sha256
            and actual_manifest_sha.lower() != expected_manifest_sha256.strip().lower()
        ):
            raise ArtifactChecksumError(
                f"Manifest SHA-256 mismatch: expected {expected_manifest_sha256[:12]}..., "
                f"got {actual_manifest_sha[:12]}..."
            )

        manifest = json.loads(raw_text)
        actual_id = str(manifest.get("package_id") or "")
        actual_ver = str(manifest.get("package_version") or "")
        if actual_id != expected_package_id or actual_ver != expected_package_version:
            raise ArtifactVersionMismatchError(
                f"Package metadata mismatch: expected {expected_package_id}@{expected_package_version}, "
                f"got {actual_id}@{actual_ver}"
            )
        return manifest


def create_artifact_store(
    env: dict[str, str] | None = None,
) -> S3ArtifactStore | None:
    """Create S3ArtifactStore when PETROTWIN_ARTIFACT_* env vars are configured, else None."""
    cfg = ArtifactRegistryConfig.from_env(env)
    return S3ArtifactStore(cfg) if cfg is not None else None
