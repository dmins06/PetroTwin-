"""Security tests for Staging Preflight Guards (TiDB, Cloudflare R2, Render, cleanup, secrets)."""

from __future__ import annotations

import json

import pytest

from petrotwin.db.migrations import main as migrations_main
from petrotwin.monitoring.staging_guard import (
    StagingGuardError,
    assert_staging_bucket_safe,
    assert_staging_confirmed,
    assert_staging_database_safe,
    assert_staging_render_url_safe,
    assert_staging_smoke_object_safe,
    evaluate_staging_preflight,
)
from scripts.smoke_test_artifact_store import main as smoke_main


def _valid_staging_env() -> dict[str, str]:
    return {
        "APP_ENV": "staging",
        "PETROTWIN_STAGING_CONFIRMED": "true",
        "PETROTWIN_DB_HOST": "gateway01.ap-southeast-1.prod.aws.tidbcloud.com",
        "PETROTWIN_DB_PORT": "4000",
        "PETROTWIN_DB_NAME": "petrotwin_staging",
        "PETROTWIN_DB_USER": "staging_user",
        "PETROTWIN_DB_PASSWORD": "SUPER_SECRET_DB_PASSWORD_123",
        "PETROTWIN_DB_SSL": "true",
        "PETROTWIN_STAGING_ALLOWED_DB_HOSTS": "gateway01.ap-southeast-1.prod.aws.tidbcloud.com",
        "PETROTWIN_STAGING_ALLOWED_DB_NAMES": "petrotwin_staging",
        "PETROTWIN_ARTIFACT_BUCKET": "petrotwin-models-staging",
        "PETROTWIN_ARTIFACT_ENDPOINT_URL": "https://acct1234567890.r2.cloudflarestorage.com",
        "PETROTWIN_ARTIFACT_REGION": "auto",
        "PETROTWIN_ARTIFACT_ACCESS_KEY_ID": "SUPER_SECRET_ACCESS_KEY_456",
        "PETROTWIN_ARTIFACT_SECRET_ACCESS_KEY": "SUPER_SECRET_KEY_VALUE_789",
        "PETROTWIN_STAGING_ALLOWED_ARTIFACT_BUCKETS": "petrotwin-models-staging",
        "PETROTWIN_STAGING_ALLOWED_R2_ACCOUNT_IDS": "acct1234567890",
        "PETROTWIN_STAGING_API_URL": "https://petrotwin-api-staging.onrender.com",
        "PETROTWIN_STAGING_ALLOWED_RENDER_HOSTS": "petrotwin-api-staging.onrender.com",
    }


def test_staging_confirmation_guard_blocks_unconfirmed_or_prod_app_env() -> None:
    with pytest.raises(StagingGuardError):
        assert_staging_confirmed({})
    with pytest.raises(StagingGuardError):
        assert_staging_confirmed({"APP_ENV": "production", "PETROTWIN_STAGING_CONFIRMED": "true"})
    with pytest.raises(StagingGuardError):
        assert_staging_confirmed({"APP_ENV": "staging", "PETROTWIN_STAGING_CONFIRMED": "false"})
    assert_staging_confirmed({"APP_ENV": "staging", "PETROTWIN_STAGING_CONFIRMED": "true"})


def test_tidb_rejects_prod_db_even_when_name_contains_staging() -> None:
    # 1. Production DB whose name contains "staging" but is NOT in exact allowlist -> REJECTED
    env = _valid_staging_env()
    env["PETROTWIN_DB_NAME"] = "petrotwin_staging_backup"
    with pytest.raises(StagingGuardError, match="PETROTWIN_STAGING_ALLOWED_DB_NAMES"):
        assert_staging_database_safe(env)

    # 2. Production DB host with a "staging" DB name -> REJECTED
    env2 = _valid_staging_env()
    env2["PETROTWIN_DB_HOST"] = "prod-tidb.petrotwin.internal"
    with pytest.raises(StagingGuardError, match="production/live host label"):
        assert_staging_database_safe(env2)

    # 3. DB matching explicit PETROTWIN_PROD_DB_NAME (even if named with staging) -> REJECTED
    env3 = _valid_staging_env()
    env3["PETROTWIN_PROD_DB_NAME"] = "petrotwin_staging"
    with pytest.raises(StagingGuardError, match="PETROTWIN_PROD_DB_NAME"):
        assert_staging_database_safe(env3)

    # 4. SSL disabled -> REJECTED
    env4 = _valid_staging_env()
    env4["PETROTWIN_DB_SSL"] = "false"
    with pytest.raises(StagingGuardError, match="PETROTWIN_DB_SSL"):
        assert_staging_database_safe(env4)

    # 5. Missing allowlist -> REJECTED
    env5 = _valid_staging_env()
    env5.pop("PETROTWIN_STAGING_ALLOWED_DB_HOSTS")
    with pytest.raises(StagingGuardError, match="PETROTWIN_STAGING_ALLOWED_DB_HOSTS"):
        assert_staging_database_safe(env5)

    # 6. Valid exact-allowlisted TiDB staging -> PASS
    assert_staging_database_safe(_valid_staging_env())


def test_r2_rejects_prod_bucket_with_staging_substring_and_wrong_account() -> None:
    # 1. Production bucket whose name contains "staging" but not in exact allowlist -> REJECTED
    env = _valid_staging_env()
    env["PETROTWIN_ARTIFACT_BUCKET"] = "company-staging-archive"
    with pytest.raises(StagingGuardError, match="PETROTWIN_STAGING_ALLOWED_ARTIFACT_BUCKETS"):
        assert_staging_bucket_safe(env=env)

    # 2. Bucket matching explicit PETROTWIN_PROD_ARTIFACT_BUCKET -> REJECTED
    env2 = _valid_staging_env()
    env2["PETROTWIN_PROD_ARTIFACT_BUCKET"] = "petrotwin-models-staging"
    with pytest.raises(StagingGuardError, match="PETROTWIN_PROD_ARTIFACT_BUCKET"):
        assert_staging_bucket_safe(env=env2)

    # 3. Wrong R2 account ID in endpoint -> REJECTED
    env3 = _valid_staging_env()
    env3["PETROTWIN_ARTIFACT_ENDPOINT_URL"] = "https://otheracct999.r2.cloudflarestorage.com"
    with pytest.raises(StagingGuardError, match="PETROTWIN_STAGING_ALLOWED_R2_ACCOUNT_IDS"):
        assert_staging_bucket_safe(env=env3)

    # 4. Non-HTTPS endpoint -> REJECTED
    env4 = _valid_staging_env()
    env4["PETROTWIN_ARTIFACT_ENDPOINT_URL"] = "http://acct1234567890.r2.cloudflarestorage.com"
    with pytest.raises(StagingGuardError, match="https://"):
        assert_staging_bucket_safe(env=env4)

    # 5. Missing R2 allowlists -> REJECTED
    env5 = _valid_staging_env()
    env5.pop("PETROTWIN_STAGING_ALLOWED_R2_ACCOUNT_IDS")
    with pytest.raises(StagingGuardError, match="PETROTWIN_STAGING_ALLOWED_R2_ACCOUNT_IDS"):
        assert_staging_bucket_safe(env=env5)

    # 6. Valid exact-allowlisted R2 staging -> PASS
    assert_staging_bucket_safe(env=_valid_staging_env())


def test_r2_shared_account_with_production_allows_only_allowlisted_staging_bucket() -> None:
    # 1. Same Cloudflare account ID as Production + dedicated allowlisted staging bucket -> PASS
    env_ok = _valid_staging_env()
    env_ok["PETROTWIN_PROD_R2_ACCOUNT_ID"] = "acct1234567890"
    env_ok["PETROTWIN_PROD_ARTIFACT_BUCKET"] = "petrotwin-models"
    assert_staging_bucket_safe(env=env_ok)

    # 2. Same account ID + Production bucket -> FAIL
    env_prod_bucket = _valid_staging_env()
    env_prod_bucket["PETROTWIN_PROD_R2_ACCOUNT_ID"] = "acct1234567890"
    env_prod_bucket["PETROTWIN_PROD_ARTIFACT_BUCKET"] = "petrotwin-models-staging"
    with pytest.raises(StagingGuardError, match="PETROTWIN_PROD_ARTIFACT_BUCKET"):
        assert_staging_bucket_safe(env=env_prod_bucket)

    env_prod_name = _valid_staging_env()
    env_prod_name["PETROTWIN_PROD_R2_ACCOUNT_ID"] = "acct1234567890"
    env_prod_name["PETROTWIN_ARTIFACT_BUCKET"] = "petrotwin-models"
    env_prod_name["PETROTWIN_STAGING_ALLOWED_ARTIFACT_BUCKETS"] = "petrotwin-models"
    with pytest.raises(StagingGuardError, match="valid staging identifier"):
        assert_staging_bucket_safe(env=env_prod_name)

    # 3. Same account ID + staging bucket NOT in allowlist -> FAIL
    env_unlisted_bucket = _valid_staging_env()
    env_unlisted_bucket["PETROTWIN_PROD_R2_ACCOUNT_ID"] = "acct1234567890"
    env_unlisted_bucket["PETROTWIN_ARTIFACT_BUCKET"] = "petrotwin-other-staging"
    with pytest.raises(StagingGuardError, match="PETROTWIN_STAGING_ALLOWED_ARTIFACT_BUCKETS"):
        assert_staging_bucket_safe(env=env_unlisted_bucket)

    # 4. Account ID NOT in PETROTWIN_STAGING_ALLOWED_R2_ACCOUNT_IDS -> FAIL
    env_unlisted_acct = _valid_staging_env()
    env_unlisted_acct["PETROTWIN_PROD_R2_ACCOUNT_ID"] = "acct1234567890"
    env_unlisted_acct["PETROTWIN_STAGING_ALLOWED_R2_ACCOUNT_IDS"] = "differentacct999"
    with pytest.raises(StagingGuardError, match="PETROTWIN_STAGING_ALLOWED_R2_ACCOUNT_IDS"):
        assert_staging_bucket_safe(env=env_unlisted_acct)


def test_render_rejects_http_and_production_urls() -> None:
    # 1. HTTP URL -> REJECTED
    env = _valid_staging_env()
    env["PETROTWIN_STAGING_API_URL"] = "http://petrotwin-api-staging.onrender.com"
    with pytest.raises(StagingGuardError, match="https://"):
        assert_staging_render_url_safe(env)

    # 2. Production Render URL (even if mistakenly placed in allowlist) -> REJECTED
    env2 = _valid_staging_env()
    env2["PETROTWIN_STAGING_API_URL"] = "https://petrotwin-api.onrender.com"
    env2["PETROTWIN_STAGING_ALLOWED_RENDER_HOSTS"] = "petrotwin-api.onrender.com"
    with pytest.raises(StagingGuardError, match="forbidden Production host"):
        assert_staging_render_url_safe(env2)

    # 3. Unallowlisted host -> REJECTED
    env3 = _valid_staging_env()
    env3["PETROTWIN_STAGING_API_URL"] = "https://evil-staging.onrender.com"
    with pytest.raises(StagingGuardError, match="PETROTWIN_STAGING_ALLOWED_RENDER_HOSTS"):
        assert_staging_render_url_safe(env3)

    # 4. Matching explicit PETROTWIN_PROD_API_URL -> REJECTED
    env4 = _valid_staging_env()
    env4["PETROTWIN_PROD_API_URL"] = "https://petrotwin-api-staging.onrender.com"
    with pytest.raises(StagingGuardError, match="PETROTWIN_PROD_API_URL"):
        assert_staging_render_url_safe(env4)

    # 5. Missing Render allowlist -> REJECTED
    env5 = _valid_staging_env()
    env5.pop("PETROTWIN_STAGING_ALLOWED_RENDER_HOSTS")
    with pytest.raises(StagingGuardError, match="PETROTWIN_STAGING_ALLOWED_RENDER_HOSTS"):
        assert_staging_render_url_safe(env5)

    # 6. Valid HTTPS allowlisted Render staging URL -> PASS
    assert_staging_render_url_safe(_valid_staging_env())


def test_smoke_cleanup_blocks_path_traversal_and_foreign_objects() -> None:
    env = _valid_staging_env()
    token = "a1b2c3d4e5"
    own_uri = f"s3://petrotwin-models-staging/models/_smoke_test/smoke-test-{token}/0.0.1-smoke/package.tar.gz"

    # Allowed: exact object created by current run
    assert_staging_smoke_object_safe(
        artifact_uri=own_uri,
        expected_bucket="petrotwin-models-staging",
        expected_smoke_prefix="models/_smoke_test",
        expected_run_token=token,
        expected_artifact_uri=own_uri,
        env=env,
    )

    # Refused: object created by a DIFFERENT smoke-test run
    other_run_uri = "s3://petrotwin-models-staging/models/_smoke_test/smoke-test-ffff999900/0.0.1-smoke/package.tar.gz"
    with pytest.raises(StagingGuardError, match="does not belong to the current smoke-test run"):
        assert_staging_smoke_object_safe(
            artifact_uri=other_run_uri,
            expected_bucket="petrotwin-models-staging",
            expected_smoke_prefix="models/_smoke_test",
            expected_run_token=token,
            env=env,
        )

    # Refused: expected_artifact_uri mismatch
    with pytest.raises(StagingGuardError, match="does not match the object created"):
        assert_staging_smoke_object_safe(
            artifact_uri=other_run_uri,
            expected_bucket="petrotwin-models-staging",
            expected_smoke_prefix="models/_smoke_test",
            expected_run_token=token,
            expected_artifact_uri=own_uri,
            env=env,
        )

    # Refused: raw and percent-encoded path traversal
    for bad_uri in (
        f"s3://petrotwin-models-staging/models/_smoke_test/smoke-test-{token}/../../petrotwin-m4-v1/package.tar.gz",
        f"s3://petrotwin-models-staging/models/_smoke_test/smoke-test-{token}/%2e%2e/package.tar.gz",
        f"s3://petrotwin-models-staging/models/_smoke_test/smoke-test-{token}\\..\\package.tar.gz",
    ):
        with pytest.raises(StagingGuardError, match="unsafe path"):
            assert_staging_smoke_object_safe(
                artifact_uri=bad_uri,
                expected_bucket="petrotwin-models-staging",
                expected_smoke_prefix="models/_smoke_test",
                expected_run_token=token,
                env=env,
            )


def test_preflight_report_lists_missing_var_names_and_never_leaks_secrets() -> None:
    empty_report = evaluate_staging_preflight({})
    assert empty_report["overall_status"] == "BLOCKED"
    assert empty_report["env_file_read"] is False
    assert empty_report["secrets_printed"] is False
    assert empty_report["network_calls_made"] == 0
    assert "PETROTWIN_STAGING_ALLOWED_DB_HOSTS" in empty_report["components"]["tidb_staging"]["missing_vars"]
    assert "PETROTWIN_STAGING_ALLOWED_R2_ACCOUNT_IDS" in empty_report["components"]["r2_staging"]["missing_vars"]
    assert "PETROTWIN_STAGING_ALLOWED_RENDER_HOSTS" in empty_report["components"]["render_staging"]["missing_vars"]

    full_env = _valid_staging_env()
    ready_report = evaluate_staging_preflight(full_env)
    assert ready_report["overall_status"] == "READY_FOR_STAGING_VERIFICATION"
    serialized = json.dumps(ready_report)
    assert "SUPER_SECRET_DB_PASSWORD_123" not in serialized
    assert "SUPER_SECRET_ACCESS_KEY_456" not in serialized
    assert "SUPER_SECRET_KEY_VALUE_789" not in serialized


def test_migrations_and_smoke_test_block_missing_allowlists_without_network(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    for key in _valid_staging_env():
        monkeypatch.delenv(key, raising=False)

    rc_mig = migrations_main(["--require-staging", "--dry-run"])
    out_mig = json.loads(capsys.readouterr().out)
    assert rc_mig == 2
    assert out_mig["status"] == "BLOCKED"

    # Even with staging confirmation + staging-named bucket, missing allowlist blocks smoke test
    monkeypatch.setenv("APP_ENV", "staging")
    monkeypatch.setenv("PETROTWIN_STAGING_CONFIRMED", "true")
    monkeypatch.setenv("PETROTWIN_ARTIFACT_BUCKET", "petrotwin-models-staging")
    monkeypatch.setenv("PETROTWIN_ARTIFACT_ENDPOINT_URL", "https://acct1234567890.r2.cloudflarestorage.com")
    rc_smoke = smoke_main([])
    out_smoke = json.loads(capsys.readouterr().out)
    assert rc_smoke == 2
    assert out_smoke["status"] == "BLOCKED"
    assert "PETROTWIN_STAGING_ALLOWED_ARTIFACT_BUCKETS" in out_smoke["reason"]
