"""Unified TiDB Cloud / MySQL database abstraction and migration runner for PetroTwin."""

from petrotwin.db.migrations import (
    MigrationChecksumError,
    MigrationFile,
    discover_migrations,
    run_migrations,
)
from petrotwin.db.tidb import (
    DatabaseConfig,
    TiDBForecastLogStore,
    build_ssl_context,
    create_forecast_log_store,
    create_tidb_engine,
    is_tidb_configured,
)

__all__ = [
    "DatabaseConfig",
    "MigrationChecksumError",
    "MigrationFile",
    "TiDBForecastLogStore",
    "build_ssl_context",
    "create_forecast_log_store",
    "create_tidb_engine",
    "discover_migrations",
    "is_tidb_configured",
    "run_migrations",
]
