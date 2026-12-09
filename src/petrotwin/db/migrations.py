"""Idempotent, checksum-verified TiDB Cloud / MySQL migration runner for PetroTwin."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import text
from sqlalchemy.engine import Connection, Engine

from petrotwin.db.tidb import DatabaseConfig, create_tidb_engine

DEFAULT_MIGRATIONS_DIR = Path("database/mysql")
MIGRATION_FILENAME_RE = re.compile(r"^(\d{3})_[a-z0-9_]+\.sql$")

SCHEMA_MIGRATIONS_DDL = """
CREATE TABLE IF NOT EXISTS schema_migrations (
    version         VARCHAR(64)  NOT NULL,
    filename        VARCHAR(255) NOT NULL,
    checksum_sha256 VARCHAR(64)  NOT NULL,
    applied_at_utc  DATETIME(6)  NOT NULL,
    PRIMARY KEY (version)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
"""

# Safe idempotent specification for 005_forecast_monitoring_hardening.sql so re-runs
# and partial migrations on MySQL 8.0 / TiDB Cloud never fail with ER_DUP_FIELDNAME.
HARDENING_005_COLUMNS: list[tuple[str, str]] = [
    ("trigger_fingerprint", "VARCHAR(64) NULL AFTER trigger_source"),
    ("execution_duration_ms", "INT NULL AFTER trigger_fingerprint"),
    ("input_snapshot_json", "JSON NULL AFTER fx_observation_date"),
    ("latest_domestic_effective_at_local", "VARCHAR(32) NULL AFTER latest_domestic_price"),
    ("error_metadata_json", "JSON NULL AFTER status"),
]
HARDENING_005_INDEXES: list[tuple[str, str]] = [
    ("idx_forecast_log_horizon_model", "(horizon, model_version)"),
    ("idx_forecast_log_trigger_fp", "(trigger_fingerprint, product_id)"),
]
# Safe idempotent columns for model_registry (ensures artifact_uri and artifact_sha256
# exist whether 006 ran on a fresh DB, a pre-existing model_registry table, or via 007).
ARTIFACT_REGISTRY_COLUMNS: list[tuple[str, str]] = [
    ("artifact_uri", "VARCHAR(512) NULL AFTER package_dir"),
    ("artifact_sha256", "CHAR(64) NULL AFTER artifact_uri"),
]


class MigrationChecksumError(RuntimeError):
    """Raised when an already-applied migration file has drifted from its recorded SHA-256."""


@dataclass(frozen=True)
class MigrationFile:
    version: str
    filename: str
    path: Path
    checksum_sha256: str
    sql: str


def _normalized_sha256(content: str) -> str:
    normalized = content.replace("\r\n", "\n").replace("\r", "\n").encode("utf-8")
    return hashlib.sha256(normalized).hexdigest()


def discover_migrations(migrations_dir: str | Path = DEFAULT_MIGRATIONS_DIR) -> list[MigrationFile]:
    """Discover numbered SQL migrations in deterministic ascending order."""
    root = Path(migrations_dir)
    if not root.is_dir():
        raise FileNotFoundError(f"Migrations directory not found: {root}")

    discovered: list[MigrationFile] = []
    for path in sorted(root.iterdir()):
        if not path.is_file():
            continue
        match = MIGRATION_FILENAME_RE.match(path.name)
        if not match:
            continue
        sql = path.read_text(encoding="utf-8")
        discovered.append(
            MigrationFile(
                version=match.group(1),
                filename=path.name,
                path=path,
                checksum_sha256=_normalized_sha256(sql),
                sql=sql,
            )
        )
    return discovered


def split_sql_statements(sql: str) -> list[str]:
    """Split a SQL script into executable statements, stripping line comments."""
    lines = [line for line in sql.splitlines() if not line.lstrip().startswith("--")]
    cleaned = "\n".join(lines)
    return [stmt.strip() for stmt in cleaned.split(";") if stmt.strip()]


def _column_exists(conn: Connection, table_name: str, column_name: str) -> bool:
    row = conn.execute(
        text(
            """
            SELECT 1 FROM INFORMATION_SCHEMA.COLUMNS
            WHERE TABLE_SCHEMA = DATABASE()
              AND TABLE_NAME = :table_name
              AND COLUMN_NAME = :column_name
            LIMIT 1
            """
        ),
        {"table_name": table_name, "column_name": column_name},
    ).first()
    return row is not None


def _index_exists(conn: Connection, table_name: str, index_name: str) -> bool:
    row = conn.execute(
        text(
            """
            SELECT 1 FROM INFORMATION_SCHEMA.STATISTICS
            WHERE TABLE_SCHEMA = DATABASE()
              AND TABLE_NAME = :table_name
              AND INDEX_NAME = :index_name
            LIMIT 1
            """
        ),
        {"table_name": table_name, "index_name": index_name},
    ).first()
    return row is not None


def _apply_005_idempotent(conn: Connection, mig: MigrationFile) -> None:
    """Apply migration 005 safely even if partially applied on MySQL 8.0 / TiDB Cloud."""
    for col_name, col_def in HARDENING_005_COLUMNS:
        if not _column_exists(conn, "forecast_log", col_name):
            conn.execute(text(f"ALTER TABLE forecast_log ADD COLUMN {col_name} {col_def}"))
    for idx_name, idx_cols in HARDENING_005_INDEXES:
        if not _index_exists(conn, "forecast_log", idx_name):
            conn.execute(text(f"ALTER TABLE forecast_log ADD KEY {idx_name} {idx_cols}"))
    for stmt in split_sql_statements(mig.sql):
        if stmt.upper().startswith("CREATE TABLE"):
            conn.execute(text(stmt))


def _ensure_model_registry_artifact_columns(conn: Connection) -> None:
    """Idempotently ensure artifact_uri and artifact_sha256 exist on model_registry."""
    for col_name, col_def in ARTIFACT_REGISTRY_COLUMNS:
        if not _column_exists(conn, "model_registry", col_name):
            conn.execute(text(f"ALTER TABLE model_registry ADD COLUMN {col_name} {col_def}"))


def _apply_006_idempotent(conn: Connection, mig: MigrationFile) -> None:
    """Apply migration 006 safely on fresh DBs and DBs with a pre-existing model_registry."""
    for stmt in split_sql_statements(mig.sql):
        conn.execute(text(stmt))
    _ensure_model_registry_artifact_columns(conn)


def _apply_007_idempotent(conn: Connection, _mig: MigrationFile) -> None:
    """Apply additive migration 007 idempotently (safe no-op if columns already exist)."""
    _ensure_model_registry_artifact_columns(conn)


def run_migrations(
    engine: Engine,
    *,
    migrations_dir: str | Path = DEFAULT_MIGRATIONS_DIR,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Apply pending SQL migrations idempotently and return a structured summary."""
    migrations = discover_migrations(migrations_dir)
    applied_now: list[str] = []
    skipped: list[str] = []

    with engine.begin() as conn:
        if not dry_run:
            conn.execute(text(SCHEMA_MIGRATIONS_DDL))

        existing: dict[str, str] = {}
        try:
            rows = conn.execute(
                text("SELECT version, checksum_sha256 FROM schema_migrations")
            ).mappings().all()
            existing = {str(r["version"]): str(r["checksum_sha256"]) for r in rows}
        except Exception:
            if not dry_run:
                raise

        for mig in migrations:
            if mig.version in existing:
                if existing[mig.version] != mig.checksum_sha256:
                    raise MigrationChecksumError(
                        f"Checksum mismatch for applied migration {mig.filename}: "
                        f"recorded={existing[mig.version]}, current={mig.checksum_sha256}"
                    )
                skipped.append(mig.filename)
                continue

            if dry_run:
                applied_now.append(mig.filename)
                continue

            if mig.version == "005":
                _apply_005_idempotent(conn, mig)
            elif mig.version == "006":
                _apply_006_idempotent(conn, mig)
            elif mig.version == "007":
                _apply_007_idempotent(conn, mig)
            else:
                for stmt in split_sql_statements(mig.sql):
                    conn.execute(text(stmt))

            conn.execute(
                text(
                    """
                    INSERT INTO schema_migrations (
                        version, filename, checksum_sha256, applied_at_utc
                    ) VALUES (:version, :filename, :checksum, :applied_at_utc)
                    """
                ),
                {
                    "version": mig.version,
                    "filename": mig.filename,
                    "checksum": mig.checksum_sha256,
                    "applied_at_utc": datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%S.%f"),
                },
            )
            applied_now.append(mig.filename)

    return {
        "dry_run": dry_run,
        "discovered": [m.filename for m in migrations],
        "applied": applied_now,
        "skipped": skipped,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run PetroTwin TiDB/MySQL migrations.")
    parser.add_argument(
        "--migrations-dir",
        default=str(DEFAULT_MIGRATIONS_DIR),
        help="Path to numbered MySQL/TiDB migration files.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print migration plan without executing DDL statements.",
    )
    parser.add_argument(
        "--require-staging",
        action="store_true",
        help=(
            "Enforce staging preflight guard (APP_ENV=staging, PETROTWIN_STAGING_CONFIRMED=true, "
            "and verified staging PETROTWIN_DB_NAME) before opening any DB connection."
        ),
    )
    args = parser.parse_args(argv)

    if args.require_staging:
        from petrotwin.monitoring.staging_guard import (
            StagingGuardError,
            assert_staging_database_safe,
        )

        try:
            assert_staging_database_safe()
        except StagingGuardError as exc:
            print(
                json.dumps(
                    {
                        "status": "BLOCKED",
                        "guard": "staging_database",
                        "reason": str(exc),
                    },
                    indent=2,
                )
            )
            return 2

    cfg = DatabaseConfig.from_env()
    if cfg is None:
        if args.dry_run:
            migs = discover_migrations(args.migrations_dir)
            print(
                json.dumps(
                    {
                        "dry_run": True,
                        "database_configured": False,
                        "discovered": [
                            {"version": m.version, "filename": m.filename, "sha256": m.checksum_sha256}
                            for m in migs
                        ],
                    },
                    indent=2,
                )
            )
            return 0
        print(
            "PETROTWIN_DB_HOST (or MySQL DATABASE_URL) is not configured. "
            "Set TiDB Cloud credentials before applying migrations.",
            file=sys.stderr,
        )
        return 1

    engine = create_tidb_engine(cfg)
    try:
        result = run_migrations(engine, migrations_dir=args.migrations_dir, dry_run=args.dry_run)
        print(json.dumps(result, indent=2))
        return 0
    finally:
        engine.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
