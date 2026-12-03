-- T41 Hardening Migration: Additive extensions to database/mysql/004_forecast_monitoring.sql
-- Preserves all existing columns and data; adds reproducibility, execution timing,
-- DB-level trigger deduplication, and pipeline execution audit logging.

ALTER TABLE forecast_log
    ADD COLUMN trigger_fingerprint                VARCHAR(64) NULL AFTER trigger_source,
    ADD COLUMN execution_duration_ms              INT         NULL AFTER trigger_fingerprint,
    ADD COLUMN input_snapshot_json                JSON        NULL AFTER fx_observation_date,
    ADD COLUMN latest_domestic_effective_at_local VARCHAR(32) NULL AFTER latest_domestic_price,
    ADD COLUMN error_metadata_json                JSON        NULL AFTER status,
    ADD KEY idx_forecast_log_horizon_model (horizon, model_version),
    ADD KEY idx_forecast_log_trigger_fp (trigger_fingerprint, product_id);

CREATE TABLE IF NOT EXISTS pipeline_execution_log (
    run_id              VARCHAR(64)  NOT NULL,
    job_type            VARCHAR(32)  NOT NULL, -- 'forecast_trigger' | 'reconciliation' | 'api_forecast'
    started_at_utc      DATETIME(6)  NOT NULL,
    finished_at_utc     DATETIME(6)  NULL,
    duration_ms         INT          NULL,
    status              VARCHAR(32)  NOT NULL, -- 'running' | 'success' | 'skipped' | 'failed'
    trigger_reason      VARCHAR(128) NULL,
    trigger_fingerprint VARCHAR(64)  NULL,
    batch_id            VARCHAR(64)  NULL,
    error_message       TEXT         NULL,
    retry_count         INT          NOT NULL DEFAULT 0,
    PRIMARY KEY (run_id),
    KEY idx_pipeline_exec_job_time (job_type, started_at_utc),
    KEY idx_pipeline_exec_status_time (status, started_at_utc)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
