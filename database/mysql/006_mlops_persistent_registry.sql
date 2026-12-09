-- M3/M4/M5 Persistent MLOps Schema: training_job, training_run, and model_registry (TiDB / MySQL 8.0)
-- Strictly additive migration extending 001-005 without modifying any existing tables or views.
--
-- Non-destructive rollback & operational recovery policy:
--   NEVER execute `DROP TABLE` on `model_registry`, `training_run`, or `training_job` once
--   metadata or training history has been recorded — doing so destroys audit provenance.
--   To revert an active model promotion safely, restore the previous Champion row:
--     UPDATE model_registry SET role_state = 'rolled_back' WHERE role_state = 'active';
--     UPDATE model_registry SET role_state = 'active'
--       WHERE registry_entry_id = '<previous_champion_entry_id>';
--   For environments that already applied an earlier 006 before artifact_uri/artifact_sha256
--   were added, run additive migration 007_model_registry_artifact_metadata.sql via
--   `python -m petrotwin.db.migrations` (uses INFORMATION_SCHEMA idempotent column checks).

CREATE TABLE IF NOT EXISTS training_job (
    job_id                VARCHAR(64)  NOT NULL,
    event_fingerprint     VARCHAR(64)  NOT NULL,
    changed_sources_json  JSON         NOT NULL,
    dataset_run_id        VARCHAR(64)  NULL,
    status                VARCHAR(32)  NOT NULL DEFAULT 'queued',
    attempt_count         INT          NOT NULL DEFAULT 0,
    max_attempts          INT          NOT NULL DEFAULT 3,
    lock_owner            VARCHAR(128) NULL,
    created_at_utc        DATETIME(6)  NOT NULL,
    started_at_utc        DATETIME(6)  NULL,
    finished_at_utc       DATETIME(6)  NULL,
    error_message         TEXT         NULL,
    PRIMARY KEY (job_id),
    UNIQUE KEY uq_training_job_event_fp (event_fingerprint),
    KEY idx_training_job_status_created (status, created_at_utc)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS training_run (
    training_run_id       VARCHAR(64)    NOT NULL,
    job_id                VARCHAR(64)    NULL,
    started_at_utc        DATETIME(6)    NOT NULL,
    finished_at_utc       DATETIME(6)    NULL,
    dataset_run_id        VARCHAR(64)    NOT NULL,
    candidate_package_id  VARCHAR(64)    NOT NULL,
    candidate_package_dir VARCHAR(512)   NOT NULL,
    sarimax_mae           DECIMAL(12, 4) NULL,
    sarimax_rmse          DECIMAL(12, 4) NULL,
    xgboost_mae           DECIMAL(12, 4) NULL,
    xgboost_rmse          DECIMAL(12, 4) NULL,
    challenger_mae        DECIMAL(12, 4) NULL,
    challenger_rmse       DECIMAL(12, 4) NULL,
    champion_mae          DECIMAL(12, 4) NULL,
    champion_rmse         DECIMAL(12, 4) NULL,
    eval_valid_n          INT            NOT NULL DEFAULT 0,
    covered_products_json JSON           NOT NULL,
    promotion_approved    TINYINT(1)     NOT NULL DEFAULT 0,
    promotion_reason      VARCHAR(255)   NULL,
    status                VARCHAR(32)    NOT NULL,
    metrics_json          JSON           NULL,
    error_message         TEXT           NULL,
    PRIMARY KEY (training_run_id),
    KEY idx_training_run_job (job_id),
    KEY idx_training_run_started (started_at_utc),
    KEY idx_training_run_status (status)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS model_registry (
    registry_entry_id     VARCHAR(64)  NOT NULL,
    package_id            VARCHAR(64)  NOT NULL,
    package_version       VARCHAR(32)  NOT NULL,
    package_dir           VARCHAR(512) NOT NULL,
    artifact_uri          VARCHAR(512) NULL,
    artifact_sha256       CHAR(64)     NULL,
    dataset_run_id        VARCHAR(64)  NOT NULL,
    manifest_sha256       CHAR(64)     NOT NULL,
    role_state            VARCHAR(32)  NOT NULL,
    promoted_at_utc       DATETIME(6)  NOT NULL,
    notes                 TEXT         NULL,
    PRIMARY KEY (registry_entry_id),
    KEY idx_model_registry_state_time (role_state, promoted_at_utc),
    KEY idx_model_registry_package (package_id, package_version)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
