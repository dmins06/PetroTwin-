-- Additive idempotent upgrade for environments where 006_mlops_persistent_registry.sql
-- was applied before artifact_uri and artifact_sha256 were introduced on model_registry.
-- Executed idempotently by `petrotwin.db.migrations` via INFORMATION_SCHEMA column checks
-- so it is a safe no-op on fresh databases and preserves all existing model metadata.
--
-- Non-destructive rollback policy:
--   Do NOT drop columns or tables containing artifact provenance. If rolling back application
--   code to a version that ignores artifact_uri/artifact_sha256, leave these nullable columns
--   in place so no model metadata or training history is lost.

ALTER TABLE model_registry
    ADD COLUMN artifact_uri    VARCHAR(512) NULL AFTER package_dir,
    ADD COLUMN artifact_sha256 CHAR(64)     NULL AFTER artifact_uri;
