"""Staging security & preflight guard for PetroTwin TiDB, Cloudflare R2, and Render.

Security guarantees (defense-in-depth — NEVER relies on substring matching alone):
1. Explicit staging confirmation: requires `APP_ENV=staging` AND `PETROTWIN_STAGING_CONFIRMED=true`.
2. TiDB Staging:
   - Requires exact match against `PETROTWIN_STAGING_ALLOWED_DB_HOSTS` AND
     `PETROTWIN_STAGING_ALLOWED_DB_NAMES`.
   - Requires `PETROTWIN_DB_SSL=true` (strict TLS).
   - Rejects production/live hostnames, production database names, and any match against
     `PETROTWIN_PROD_DB_HOST` / `PETROTWIN_PROD_DB_NAME` — even if the name contains "staging".
3. Cloudflare R2 Staging:
   - Validates HTTPS endpoint URL, extracts R2 account ID, and requires exact match against
     `PETROTWIN_STAGING_ALLOWED_R2_ACCOUNT_IDS` AND `PETROTWIN_STAGING_ALLOWED_ARTIFACT_BUCKETS`.
   - Allows sharing the same Cloudflare account ID with Production ONLY when the target bucket
     is a dedicated staging bucket (not `PETROTWIN_PROD_ARTIFACT_BUCKET`, passes staging naming
     rules, and matches `PETROTWIN_STAGING_ALLOWED_ARTIFACT_BUCKETS` exactly).
   - Note: code cannot inspect R2 API token scopes; operators must provision a dedicated R2
     API token restricted to Object Read & Write on the staging bucket only.
   - Cleanup guard enforces dedicated `_smoke_test/` prefix, path-traversal rejection, AND
     exact `expected_run_token` + `expected_artifact_uri` binding to the current run.
4. Render Staging:
   - Requires `https://` URL with no embedded credentials.
   - Requires exact hostname match against `PETROTWIN_STAGING_ALLOWED_RENDER_HOSTS`.
   - Rejects Production URLs (`petrotwin-api.onrender.com`, prod/live hosts, or `PETROTWIN_PROD_API_URL`).
5. Secret safety:
   - NEVER reads `.env`, NEVER logs or prints secret/credential values, NEVER makes network calls.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections.abc import Mapping
from typing import Any
from urllib.parse import unquote, urlparse

from petrotwin.monitoring.artifact_store import validate_credential_free_uri

STAGING_TOKENS: tuple[str, ...] = ("staging", "stage", "sandbox")
FORBIDDEN_PROD_TOKENS: tuple[str, ...] = ("prod", "production", "live")
FORBIDDEN_EXACT_DB_NAMES: frozenset[str] = frozenset({"petrotwin", "main", "default", "mysql"})
FORBIDDEN_EXACT_RENDER_HOSTS: frozenset[str] = frozenset(
    {
        "petrotwin-api.onrender.com",
        "petrotwin.onrender.com",
        "petrotwin.vercel.app",
    }
)
REQUIRED_SMOKE_SEGMENT = "_smoke_test"
_R2_HOST_RE = re.compile(r"^([a-z0-9][a-z0-9-]{2,63})\.r2\.cloudflarestorage\.com$")
_RUN_TOKEN_RE = re.compile(r"^[a-z0-9]{8,32}$")

TIDB_STAGING_REQUIRED_VARS: tuple[str, ...] = (
    "APP_ENV",
    "PETROTWIN_STAGING_CONFIRMED",
    "PETROTWIN_DB_HOST",
    "PETROTWIN_DB_PORT",
    "PETROTWIN_DB_NAME",
    "PETROTWIN_DB_USER",
    "PETROTWIN_DB_PASSWORD",
    "PETROTWIN_DB_SSL",
    "PETROTWIN_STAGING_ALLOWED_DB_HOSTS",
    "PETROTWIN_STAGING_ALLOWED_DB_NAMES",
)

R2_STAGING_REQUIRED_VARS: tuple[str, ...] = (
    "APP_ENV",
    "PETROTWIN_STAGING_CONFIRMED",
    "PETROTWIN_ARTIFACT_BUCKET",
    "PETROTWIN_ARTIFACT_ENDPOINT_URL",
    "PETROTWIN_ARTIFACT_REGION",
    "PETROTWIN_ARTIFACT_ACCESS_KEY_ID",
    "PETROTWIN_ARTIFACT_SECRET_ACCESS_KEY",
    "PETROTWIN_STAGING_ALLOWED_ARTIFACT_BUCKETS",
    "PETROTWIN_STAGING_ALLOWED_R2_ACCOUNT_IDS",
)

RENDER_STAGING_REQUIRED_VARS: tuple[str, ...] = (
    "APP_ENV",
    "PETROTWIN_STAGING_CONFIRMED",
    "PETROTWIN_STAGING_API_URL",
    "PETROTWIN_STAGING_ALLOWED_RENDER_HOSTS",
)


class StagingGuardError(RuntimeError):
    """Raised when a staging security preflight check fails."""


def _parse_allowlist(raw: str | None) -> frozenset[str]:
    if not raw:
        return frozenset()
    items = [item.strip().lower() for item in raw.split(",") if item.strip()]
    return frozenset(items)


def _has_forbidden_prod_token(value: str) -> bool:
    low = (value or "").strip().lower()
    if not low:
        return True
    tokens = [t for t in re.split(r"[^a-z0-9]+", low) if t]
    return any(tok in FORBIDDEN_PROD_TOKENS for tok in tokens)


def _has_staging_token(identifier: str) -> bool:
    low = (identifier or "").strip().lower()
    if not low or _has_forbidden_prod_token(low):
        return False
    tokens = [t for t in re.split(r"[^a-z0-9]+", low) if t]
    return any(tok in STAGING_TOKENS for tok in tokens)


def _host_first_label_is_prod(hostname: str) -> bool:
    first_label = (hostname or "").strip().lower().split(".", 1)[0]
    return _has_forbidden_prod_token(first_label)


def assert_staging_confirmed(env: Mapping[str, str] | None = None) -> None:
    """Require explicit `APP_ENV=staging` and `PETROTWIN_STAGING_CONFIRMED=true`."""
    source = env if env is not None else os.environ
    app_env = source.get("APP_ENV", "").strip().lower()
    confirmed = source.get("PETROTWIN_STAGING_CONFIRMED", "").strip().lower()
    if app_env != "staging" or confirmed not in {"1", "true", "yes"}:
        raise StagingGuardError(
            "Staging environment is not confirmed. Set APP_ENV=staging and "
            "PETROTWIN_STAGING_CONFIRMED=true in a dedicated staging shell (never Production)."
        )


def assert_staging_database_safe(env: Mapping[str, str] | None = None) -> None:
    """Enforce exact host/DB allowlist, strict TLS, and production denylist for TiDB Staging."""
    source = env if env is not None else os.environ
    assert_staging_confirmed(source)
    missing = [k for k in TIDB_STAGING_REQUIRED_VARS if not source.get(k, "").strip()]
    if missing:
        raise StagingGuardError(
            f"Missing required TiDB staging variables: {', '.join(missing)}"
        )

    ssl_val = source.get("PETROTWIN_DB_SSL", "").strip().lower()
    if ssl_val not in {"1", "true", "yes"}:
        raise StagingGuardError(
            "Refusing TiDB staging operation: PETROTWIN_DB_SSL must be enabled ('true')."
        )

    db_host = source.get("PETROTWIN_DB_HOST", "").strip().lower()
    db_name = source.get("PETROTWIN_DB_NAME", "").strip().lower()
    allowed_hosts = _parse_allowlist(source.get("PETROTWIN_STAGING_ALLOWED_DB_HOSTS"))
    allowed_names = _parse_allowlist(source.get("PETROTWIN_STAGING_ALLOWED_DB_NAMES"))

    if not allowed_hosts or not allowed_names:
        raise StagingGuardError(
            "Refusing TiDB staging operation: exact allowlists "
            "PETROTWIN_STAGING_ALLOWED_DB_HOSTS and PETROTWIN_STAGING_ALLOWED_DB_NAMES must be non-empty."
        )

    prod_host = source.get("PETROTWIN_PROD_DB_HOST", "").strip().lower()
    prod_name = source.get("PETROTWIN_PROD_DB_NAME", "").strip().lower()
    if prod_host and db_host == prod_host:
        raise StagingGuardError(
            "Refusing TiDB staging operation: PETROTWIN_DB_HOST matches PETROTWIN_PROD_DB_HOST."
        )
    if prod_name and db_name == prod_name:
        raise StagingGuardError(
            "Refusing TiDB staging operation: PETROTWIN_DB_NAME matches PETROTWIN_PROD_DB_NAME."
        )

    if _host_first_label_is_prod(db_host):
        raise StagingGuardError(
            "Refusing TiDB staging operation: PETROTWIN_DB_HOST carries a production/live host label."
        )
    if db_name in FORBIDDEN_EXACT_DB_NAMES or not _has_staging_token(db_name):
        raise StagingGuardError(
            "Refusing TiDB staging operation: PETROTWIN_DB_NAME is not a valid staging database name."
        )

    if db_host not in allowed_hosts:
        raise StagingGuardError(
            "Refusing TiDB staging operation: PETROTWIN_DB_HOST is not in "
            "PETROTWIN_STAGING_ALLOWED_DB_HOSTS."
        )
    if db_name not in allowed_names:
        raise StagingGuardError(
            "Refusing TiDB staging operation: PETROTWIN_DB_NAME is not in "
            "PETROTWIN_STAGING_ALLOWED_DB_NAMES."
        )


def _extract_r2_account_id(endpoint_url: str, *, allow_local_http: bool = False) -> str | None:
    parsed = urlparse((endpoint_url or "").strip())
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise StagingGuardError(
            "Refusing R2 staging operation: endpoint URL must not contain credentials or query."
        )
    hostname = (parsed.hostname or "").strip().lower()
    if not hostname:
        raise StagingGuardError("Refusing R2 staging operation: invalid endpoint URL hostname.")

    if allow_local_http and parsed.scheme == "http" and hostname in {"127.0.0.1", "localhost"}:
        return None

    if parsed.scheme != "https":
        raise StagingGuardError(
            "Refusing R2 staging operation: PETROTWIN_ARTIFACT_ENDPOINT_URL must use https://."
        )
    match = _R2_HOST_RE.fullmatch(hostname)
    if match is None:
        raise StagingGuardError(
            "Refusing R2 staging operation: endpoint URL must be a valid Cloudflare R2 "
            "host (<account_id>.r2.cloudflarestorage.com)."
        )
    return match.group(1)


def assert_staging_bucket_safe(
    bucket: str | None = None,
    *,
    endpoint_url: str | None = None,
    env: Mapping[str, str] | None = None,
    allow_local_http: bool = False,
) -> None:
    """Enforce exact bucket + R2 account ID allowlists and production denylist."""
    source = env if env is not None else os.environ
    assert_staging_confirmed(source)

    resolved_bucket = (
        bucket if bucket is not None else source.get("PETROTWIN_ARTIFACT_BUCKET", "")
    ).strip().lower()
    resolved_endpoint = (
        endpoint_url if endpoint_url is not None else source.get("PETROTWIN_ARTIFACT_ENDPOINT_URL", "")
    ).strip()

    if not resolved_bucket:
        raise StagingGuardError("Missing required PETROTWIN_ARTIFACT_BUCKET for staging.")
    if not resolved_endpoint:
        raise StagingGuardError("Missing required PETROTWIN_ARTIFACT_ENDPOINT_URL for staging.")

    allowed_buckets = _parse_allowlist(source.get("PETROTWIN_STAGING_ALLOWED_ARTIFACT_BUCKETS"))
    if not allowed_buckets:
        raise StagingGuardError(
            "Refusing R2 staging operation: PETROTWIN_STAGING_ALLOWED_ARTIFACT_BUCKETS must be set."
        )

    prod_bucket = source.get("PETROTWIN_PROD_ARTIFACT_BUCKET", "").strip().lower()
    if prod_bucket and resolved_bucket == prod_bucket:
        raise StagingGuardError(
            "Refusing R2 staging operation: bucket matches PETROTWIN_PROD_ARTIFACT_BUCKET."
        )
    if not _has_staging_token(resolved_bucket):
        raise StagingGuardError(
            "Refusing R2 staging operation: bucket does not carry a valid staging identifier."
        )
    if resolved_bucket not in allowed_buckets:
        raise StagingGuardError(
            "Refusing R2 staging operation: PETROTWIN_ARTIFACT_BUCKET is not in "
            "PETROTWIN_STAGING_ALLOWED_ARTIFACT_BUCKETS."
        )

    account_id = _extract_r2_account_id(resolved_endpoint, allow_local_http=allow_local_http)
    if account_id is not None:
        allowed_accounts = _parse_allowlist(source.get("PETROTWIN_STAGING_ALLOWED_R2_ACCOUNT_IDS"))
        if not allowed_accounts:
            raise StagingGuardError(
                "Refusing R2 staging operation: PETROTWIN_STAGING_ALLOWED_R2_ACCOUNT_IDS must be set."
            )
        # Sharing the same Cloudflare account ID as Production is permitted ONLY because the
        # bucket has already been verified above as a dedicated, non-Production staging bucket
        # matching PETROTWIN_STAGING_ALLOWED_ARTIFACT_BUCKETS.
        if account_id not in allowed_accounts:
            raise StagingGuardError(
                "Refusing R2 staging operation: R2 account ID is not in "
                "PETROTWIN_STAGING_ALLOWED_R2_ACCOUNT_IDS."
            )


def assert_staging_smoke_object_safe(
    *,
    artifact_uri: str,
    expected_bucket: str,
    expected_smoke_prefix: str,
    expected_run_token: str,
    expected_artifact_uri: str | None = None,
    env: Mapping[str, str] | None = None,
    allow_local_http: bool = False,
) -> None:
    """Ensure cleanup can ONLY delete the exact object created by the current smoke-test run."""
    if not expected_run_token or _RUN_TOKEN_RE.fullmatch(expected_run_token) is None:
        raise StagingGuardError(
            "Refusing cleanup: invalid or missing current smoke-test run token."
        )
    if expected_artifact_uri is not None and artifact_uri != expected_artifact_uri:
        raise StagingGuardError(
            "Refusing cleanup: target URI does not match the object created by this smoke-test run."
        )

    bucket, object_key = validate_credential_free_uri(artifact_uri)
    if bucket.lower() != expected_bucket.strip().lower():
        raise StagingGuardError(
            "Refusing cleanup: artifact URI bucket does not match configured staging bucket."
        )

    # Re-verify bucket against staging allowlist when env is provided
    if env is not None:
        assert_staging_bucket_safe(
            bucket=bucket,
            env=env,
            allow_local_http=allow_local_http,
        )
    elif not _has_staging_token(bucket):
        raise StagingGuardError(
            "Refusing cleanup: target bucket is not a verified staging bucket."
        )

    # Reject raw or percent-encoded path traversal and backslashes
    decoded_key = unquote(object_key)
    if "\\" in object_key or "\\" in decoded_key or "//" in object_key:
        raise StagingGuardError("Refusing cleanup: object key contains unsafe path characters.")
    for candidate in (object_key, decoded_key):
        segments = [seg for seg in candidate.split("/") if seg]
        if ".." in segments or "." in segments:
            raise StagingGuardError("Refusing cleanup: object key contains unsafe path segment.")

    norm_prefix = expected_smoke_prefix.strip("/")
    if REQUIRED_SMOKE_SEGMENT not in norm_prefix.split("/"):
        raise StagingGuardError(
            f"Refusing cleanup: smoke prefix must include '{REQUIRED_SMOKE_SEGMENT}' segment."
        )
    expected_run_prefix = f"{norm_prefix}/smoke-test-{expected_run_token}/"
    if not object_key.startswith(expected_run_prefix):
        raise StagingGuardError(
            "Refusing cleanup: target object key does not belong to the current smoke-test run."
        )


def assert_staging_render_url_safe(env: Mapping[str, str] | None = None) -> None:
    """Require HTTPS Render staging URL matching exact host allowlist and rejecting Production."""
    source = env if env is not None else os.environ
    assert_staging_confirmed(source)
    missing = [k for k in RENDER_STAGING_REQUIRED_VARS if not source.get(k, "").strip()]
    if missing:
        raise StagingGuardError(
            f"Missing required Render staging variables: {', '.join(missing)}"
        )

    raw_url = source.get("PETROTWIN_STAGING_API_URL", "").strip()
    parsed = urlparse(raw_url)
    if parsed.scheme != "https":
        raise StagingGuardError(
            "Refusing Render staging check: PETROTWIN_STAGING_API_URL must use https://."
        )
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise StagingGuardError(
            "Refusing Render staging check: URL must not contain credentials, query, or fragment."
        )
    hostname = (parsed.hostname or "").strip().lower()
    if not hostname:
        raise StagingGuardError("Refusing Render staging check: invalid URL hostname.")

    allowed_hosts = _parse_allowlist(source.get("PETROTWIN_STAGING_ALLOWED_RENDER_HOSTS"))
    if not allowed_hosts:
        raise StagingGuardError(
            "Refusing Render staging check: PETROTWIN_STAGING_ALLOWED_RENDER_HOSTS must be set."
        )

    prod_url = source.get("PETROTWIN_PROD_API_URL", "").strip()
    prod_host = (urlparse(prod_url).hostname or "").strip().lower() if prod_url else ""
    if prod_host and hostname == prod_host:
        raise StagingGuardError(
            "Refusing Render staging check: URL host matches PETROTWIN_PROD_API_URL."
        )
    if hostname in FORBIDDEN_EXACT_RENDER_HOSTS or _host_first_label_is_prod(hostname):
        raise StagingGuardError(
            "Refusing Render staging check: target host is a forbidden Production host."
        )
    if hostname not in allowed_hosts:
        raise StagingGuardError(
            "Refusing Render staging check: host is not in PETROTWIN_STAGING_ALLOWED_RENDER_HOSTS."
        )


def evaluate_staging_preflight(env: Mapping[str, str] | None = None) -> dict[str, Any]:
    """Build a secret-free staging readiness report listing missing variable names ONLY.

    Never reads `.env`, never prints any credential value, and never opens network connections.
    """
    source = env if env is not None else os.environ

    def _check_group(required_vars: tuple[str, ...]) -> tuple[list[str], list[str]]:
        present = [k for k in required_vars if source.get(k, "").strip()]
        missing = [k for k in required_vars if not source.get(k, "").strip()]
        return present, missing

    tidb_present, tidb_missing = _check_group(TIDB_STAGING_REQUIRED_VARS)
    r2_present, r2_missing = _check_group(R2_STAGING_REQUIRED_VARS)
    render_present, render_missing = _check_group(RENDER_STAGING_REQUIRED_VARS)

    tidb_guard_ok = False
    tidb_reason: str | None = None
    try:
        assert_staging_database_safe(source)
        tidb_guard_ok = True
    except StagingGuardError as exc:
        tidb_reason = str(exc)

    r2_guard_ok = False
    r2_reason: str | None = None
    if r2_missing:
        r2_reason = f"Missing required R2 staging variables: {', '.join(r2_missing)}"
    else:
        try:
            assert_staging_bucket_safe(env=source)
            r2_guard_ok = True
        except StagingGuardError as exc:
            r2_reason = str(exc)

    render_guard_ok = False
    render_reason: str | None = None
    try:
        assert_staging_render_url_safe(source)
        render_guard_ok = True
    except StagingGuardError as exc:
        render_reason = str(exc)

    overall_ready = tidb_guard_ok and r2_guard_ok and render_guard_ok
    return {
        "overall_status": "READY_FOR_STAGING_VERIFICATION" if overall_ready else "BLOCKED",
        "env_file_read": False,
        "secrets_printed": False,
        "network_calls_made": 0,
        "components": {
            "tidb_staging": {
                "status": "READY" if tidb_guard_ok else "BLOCKED",
                "present_vars": tidb_present,
                "missing_vars": tidb_missing,
                "reason": tidb_reason,
            },
            "r2_staging": {
                "status": "READY" if r2_guard_ok else "BLOCKED",
                "present_vars": r2_present,
                "missing_vars": r2_missing,
                "reason": r2_reason,
            },
            "render_staging": {
                "status": "READY" if render_guard_ok else "BLOCKED",
                "present_vars": render_present,
                "missing_vars": render_missing,
                "reason": render_reason,
            },
        },
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Secret-free staging security preflight check for PetroTwin."
    )
    parser.add_argument(
        "--component",
        choices=("all", "tidb", "r2", "render"),
        default="all",
        help="Check all components or a single staging component.",
    )
    args = parser.parse_args(argv)
    report = evaluate_staging_preflight()
    print(json.dumps(report, indent=2, ensure_ascii=False))

    if args.component == "all":
        return 0 if report["overall_status"] == "READY_FOR_STAGING_VERIFICATION" else 2
    key_map = {"tidb": "tidb_staging", "r2": "r2_staging", "render": "render_staging"}
    comp = report["components"][key_map[args.component]]
    return 0 if comp["status"] == "READY" else 2


if __name__ == "__main__":
    sys.exit(main())
