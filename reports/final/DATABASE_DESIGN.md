# Thiết kế Cơ sở Dữ liệu & Tích hợp TiDB Cloud

## 1. Chiến lược cơ sở dữ liệu
- **Production (TiDB Cloud)**: Sử dụng driver `PyMySQL` qua SQLAlchemy `QueuePool` (`src/petrotwin/db/tidb.py`), bắt buộc TLS (`ssl.CERT_REQUIRED`, `check_hostname = True`), `pool_pre_ping = True`, `pool_recycle = 1800`, 100% truy vấn tham số hóa.
- **Local Development / Unit Tests**: Tự động dùng SQLite (`ForecastLogStore`) khi không cấu hình `PETROTWIN_DB_HOST` (hoặc khi bật `PETROTWIN_USE_SQLITE=true`).
- **Cấu hình hợp nhất**: Sử dụng duy nhất bộ biến môi trường `PETROTWIN_DB_*` (`PETROTWIN_DB_HOST`, `PETROTWIN_DB_PORT`, `PETROTWIN_DB_NAME`, `PETROTWIN_DB_USER`, `PETROTWIN_DB_PASSWORD`, `PETROTWIN_DB_SSL`, `PETROTWIN_DB_SSL_CA`), hỗ trợ fallback đọc `DATABASE_URL` vào cùng `DatabaseConfig`.

## 2. Sơ đồ quan hệ (ERD — Monitoring & MLOps Schema)

```mermaid
erDiagram
    FORECAST_LOG {
        varchar forecast_id PK
        varchar batch_id
        datetime forecasted_at_utc
        varchar target_effective_at_local
        varchar product_id
        int horizon
        varchar model_version
        varchar trigger_fingerprint
        decimal scenario_no_bog
        decimal scenario_with_bog
        decimal bog_probability
        json explanation_json
        decimal actual_price
        varchar status
    }
    FORECAST_RECONCILIATION_RUN {
        varchar reconciliation_id PK
        datetime reconciled_at_utc
        int matched_count
        int total_reconciled_count
        decimal mae
        decimal rmse
        tinyint retrain_recommended
    }
    PIPELINE_EXECUTION_LOG {
        varchar run_id PK
        varchar job_type
        datetime started_at_utc
        datetime finished_at_utc
        int duration_ms
        varchar status
        varchar trigger_fingerprint
        int retry_count
    }
    SCHEMA_MIGRATIONS {
        varchar version PK
        varchar filename
        varchar checksum_sha256
        datetime applied_at_utc
    }
```

## 3. Migration Idempotent (`src/petrotwin/db/migrations.py`)
Thứ tự thực thi bắt buộc:
1. `001_initial_schema.sql`
2. `002_seed_reference_data.sql`
3. `003_reconcile_run.sql`
4. `004_forecast_monitoring.sql`
5. `005_forecast_monitoring_hardening.sql` (runner tự kiểm tra `INFORMATION_SCHEMA.COLUMNS` và `INFORMATION_SCHEMA.STATISTICS` để bảo đảm an toàn kể cả khi migration chạy dở dang trên MySQL 8.0 / TiDB Cloud).

> **Ghi chú xác minh trung thực**: Lớp `TiDBForecastLogStore` và `MigrationRunner` đã được kiểm thử đơn vị (`tests/unit/test_tidb_database_layer.py`), kèm bài test tích hợp thật `test_live_tidb_connection_and_roundtrip` (`@pytest.mark.skipif` khi chưa có credentials TiDB Cloud). Kết nối trực tiếp lên TiDB Cloud thật hiện ở trạng thái **BLOCKED** do môi trường local không có credentials.
