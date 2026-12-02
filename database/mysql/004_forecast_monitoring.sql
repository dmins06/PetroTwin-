-- T41: Forecast logging and actual-vs-forecast monitoring schema (MySQL / InnoDB)
-- Extends database/mysql/001_initial_schema.sql for Phase 5 continuous intra-period forecasts.

CREATE TABLE IF NOT EXISTS forecast_log (
    forecast_id               VARCHAR(64)    NOT NULL,
    batch_id                  VARCHAR(64)    NOT NULL,
    forecasted_at_utc         DATETIME(6)    NOT NULL,
    target_effective_at_local VARCHAR(32)    NOT NULL,
    product_id                VARCHAR(64)    NOT NULL,
    unit_code                 VARCHAR(32)    NOT NULL DEFAULT 'VND/liter',
    horizon                   INT            NOT NULL DEFAULT 1,
    package_id                VARCHAR(64)    NOT NULL,
    package_version           VARCHAR(32)    NOT NULL,
    model_version             VARCHAR(64)    NOT NULL,
    model_role                VARCHAR(32)    NOT NULL,
    dataset_run_id            VARCHAR(64)    NOT NULL,
    trigger_source            VARCHAR(64)    NOT NULL,
    -- Input snapshot at forecast time
    brent_usd_per_barrel      DECIMAL(12, 4) NOT NULL,
    brent_observation_date    DATE           NOT NULL,
    usd_vnd_rate              DECIMAL(14, 4) NOT NULL,
    fx_observation_date       DATE           NOT NULL,
    latest_domestic_price     DECIMAL(12, 2) NULL,
    -- Scenario 1 (No BOG), Scenario 2 (With BOG), and BOG probability
    scenario_no_bog           DECIMAL(12, 2) NOT NULL,
    scenario_with_bog         DECIMAL(12, 2) NULL,
    assumed_bog_amount        DECIMAL(12, 2) NULL,
    scenario_delta            DECIMAL(12, 2) NULL,
    bog_probability           DECIMAL(10, 6) NULL,
    bog_predicted_label       VARCHAR(32)    NULL,
    -- Serialized XAI explanation JSON (non-causal)
    explanation_json          JSON           NULL,
    -- Actual price reconciliation (populated once official adjustment price is published)
    actual_price              DECIMAL(12, 2) NULL,
    actual_effective_at_local VARCHAR(32)    NULL,
    abs_error                 DECIMAL(12, 4) NULL,
    squared_error             DECIMAL(18, 4) NULL,
    pct_error                 DECIMAL(10, 4) NULL,
    reconciled_at_utc         DATETIME(6)    NULL,
    status                    VARCHAR(32)    NOT NULL DEFAULT 'pending_actual',
    PRIMARY KEY (forecast_id),
    KEY idx_forecast_log_product_target (product_id, target_effective_at_local),
    KEY idx_forecast_log_forecasted_at (forecasted_at_utc),
    KEY idx_forecast_log_status (status),
    KEY idx_forecast_log_model_version (model_version)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS forecast_reconciliation_run (
    reconciliation_id         VARCHAR(64)    NOT NULL,
    reconciled_at_utc         DATETIME(6)    NOT NULL,
    matched_count             INT            NOT NULL,
    total_reconciled_count    INT            NOT NULL,
    mae                       DECIMAL(12, 4) NULL,
    rmse                      DECIMAL(12, 4) NULL,
    mape                      DECIMAL(10, 4) NULL,
    directional_accuracy      DECIMAL(10, 4) NULL,
    retrain_recommended       TINYINT(1)     NOT NULL DEFAULT 0,
    notes                     TEXT           NULL,
    PRIMARY KEY (reconciliation_id),
    KEY idx_reconcile_time (reconciled_at_utc)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
