"""TiDB Cloud / MySQL-compatible database layer with strict TLS and connection pooling.

Uses the repository's unified ``PETROTWIN_DB_*`` environment variables (with optional
``DATABASE_URL`` parsing into the same :class:`DatabaseConfig`). SQLite remains
available for offline local development and unit tests via :func:`create_forecast_log_store`.
"""

from __future__ import annotations

import json
import os
import ssl
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL, Engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.pool import QueuePool

from petrotwin.monitoring.forecast_log import ForecastLogRecord, ForecastLogStore

DEFAULT_TIDB_PORT = 4000
DEFAULT_CA_BUNDLE = "/etc/ssl/certs/ca-certificates.crt"
DEFAULT_CONNECT_TIMEOUT = 15
DEFAULT_READ_TIMEOUT = 60
DEFAULT_WRITE_TIMEOUT = 60
DEFAULT_POOL_SIZE = 5
DEFAULT_MAX_OVERFLOW = 10
DEFAULT_POOL_RECYCLE = 1800


@dataclass(frozen=True)
class DatabaseConfig:
    """Unified MySQL / TiDB Cloud connection configuration."""

    host: str
    port: int = DEFAULT_TIDB_PORT
    database: str = "petrotwin"
    user: str = "root"
    password: str = ""
    ssl_required: bool = True
    ssl_ca: str | None = DEFAULT_CA_BUNDLE
    connect_timeout: int = DEFAULT_CONNECT_TIMEOUT
    read_timeout: int = DEFAULT_READ_TIMEOUT
    write_timeout: int = DEFAULT_WRITE_TIMEOUT
    pool_size: int = DEFAULT_POOL_SIZE
    max_overflow: int = DEFAULT_MAX_OVERFLOW
    pool_recycle: int = DEFAULT_POOL_RECYCLE

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None) -> DatabaseConfig | None:
        """Build configuration from unified ``PETROTWIN_DB_*`` or ``DATABASE_URL`` env vars."""
        source = env if env is not None else os.environ
        if source.get("PETROTWIN_USE_SQLITE", "").strip().lower() in {"1", "true", "yes"}:
            return None

        raw_url = source.get("DATABASE_URL", "").strip()
        host = source.get("PETROTWIN_DB_HOST", "").strip()
        if not host and raw_url:
            parsed = urlparse(raw_url)
            if parsed.scheme.startswith("mysql"):
                query = parse_qs(parsed.query)
                ssl_q = (query.get("ssl_verify_cert", ["true"])[0]).strip().lower()
                ssl_req = ssl_q not in {"0", "false", "no"}
                ssl_ca = query.get("ssl_ca", [source.get("PETROTWIN_DB_SSL_CA", DEFAULT_CA_BUNDLE)])[0]
                return cls(
                    host=parsed.hostname or "",
                    port=parsed.port or DEFAULT_TIDB_PORT,
                    database=(parsed.path or "/petrotwin").lstrip("/") or "petrotwin",
                    user=parsed.username or "root",
                    password=parsed.password or "",
                    ssl_required=ssl_req,
                    ssl_ca=ssl_ca or None,
                )
            return None

        if not host:
            return None

        ssl_raw = source.get("PETROTWIN_DB_SSL", "true").strip().lower()
        ssl_required = ssl_raw not in {"0", "false", "no"}
        ssl_ca = source.get("PETROTWIN_DB_SSL_CA", DEFAULT_CA_BUNDLE).strip() or None

        return cls(
            host=host,
            port=int(source.get("PETROTWIN_DB_PORT", str(DEFAULT_TIDB_PORT))),
            database=source.get("PETROTWIN_DB_NAME", "petrotwin").strip() or "petrotwin",
            user=source.get("PETROTWIN_DB_USER", "root").strip() or "root",
            password=source.get("PETROTWIN_DB_PASSWORD", ""),
            ssl_required=ssl_required,
            ssl_ca=ssl_ca,
            connect_timeout=max(1, int(source.get("PETROTWIN_DB_CONNECT_TIMEOUT", str(DEFAULT_CONNECT_TIMEOUT)))),
            read_timeout=max(1, int(source.get("PETROTWIN_DB_READ_TIMEOUT", str(DEFAULT_READ_TIMEOUT)))),
            write_timeout=max(1, int(source.get("PETROTWIN_DB_WRITE_TIMEOUT", str(DEFAULT_WRITE_TIMEOUT)))),
            pool_size=max(1, int(source.get("PETROTWIN_DB_POOL_SIZE", str(DEFAULT_POOL_SIZE)))),
            max_overflow=max(0, int(source.get("PETROTWIN_DB_MAX_OVERFLOW", str(DEFAULT_MAX_OVERFLOW)))),
            pool_recycle=max(60, int(source.get("PETROTWIN_DB_POOL_RECYCLE", str(DEFAULT_POOL_RECYCLE)))),
        )

    def to_sqlalchemy_url(self) -> URL:
        return URL.create(
            drivername="mysql+pymysql",
            username=self.user,
            password=self.password,
            host=self.host,
            port=self.port,
            database=self.database,
            query={"charset": "utf8mb4"},
        )


def is_tidb_configured(env: dict[str, str] | None = None) -> bool:
    """Return True if unified TiDB/MySQL environment variables are configured."""
    return DatabaseConfig.from_env(env) is not None


def build_ssl_context(ca_path: str | None = DEFAULT_CA_BUNDLE) -> ssl.SSLContext:
    """Construct a strict TLS context with certificate and hostname verification enabled."""
    if ca_path:
        ca_file = Path(ca_path)
        if not ca_file.is_file():
            raise FileNotFoundError(
                f"Configured TLS CA certificate bundle not found: {ca_file}"
            )
        ctx = ssl.create_default_context(cafile=str(ca_file))
    else:
        ctx = ssl.create_default_context()
    ctx.check_hostname = True
    ctx.verify_mode = ssl.CERT_REQUIRED
    return ctx


def create_tidb_engine(config: DatabaseConfig) -> Engine:
    """Create a pooled SQLAlchemy engine for TiDB Cloud / MySQL via PyMySQL."""
    connect_args: dict[str, Any] = {
        "connect_timeout": config.connect_timeout,
        "read_timeout": config.read_timeout,
        "write_timeout": config.write_timeout,
        "charset": "utf8mb4",
    }
    if config.ssl_required:
        connect_args["ssl"] = build_ssl_context(config.ssl_ca)

    return create_engine(
        config.to_sqlalchemy_url(),
        poolclass=QueuePool,
        pool_size=config.pool_size,
        max_overflow=config.max_overflow,
        pool_pre_ping=True,
        pool_recycle=config.pool_recycle,
        future=True,
        connect_args=connect_args,
    )


def _normalize_scalar(value: Any) -> Any:
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, datetime):
        return value.isoformat()
    return value


def _to_json_str(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def _to_mysql_datetime(iso_str: str | None) -> str | None:
    if not iso_str:
        return None
    cleaned = iso_str.strip().replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(cleaned)
        if dt.tzinfo is not None:
            dt = dt.replace(tzinfo=None)
        return dt.strftime("%Y-%m-%d %H:%M:%S.%f")
    except ValueError:
        return iso_str


def _resolve_local_tz(tz_name: str | None) -> timezone | ZoneInfo:
    name = (tz_name or "Asia/Ho_Chi_Minh").strip() or "Asia/Ho_Chi_Minh"
    try:
        return ZoneInfo(name)
    except ZoneInfoNotFoundError:
        if name == "Asia/Ho_Chi_Minh":
            return timezone(timedelta(hours=7))
        return UTC


def _normalize_local_effective_at(
    value: Any,
    local_timezone: str | None = "Asia/Ho_Chi_Minh",
) -> datetime:
    """Convert a naive DB DATETIME (or ISO string) into a timezone-aware local datetime."""
    if isinstance(value, datetime):
        dt = value
    elif isinstance(value, str):
        cleaned = value.strip().replace("Z", "+00:00")
        dt = datetime.fromisoformat(cleaned)
    else:
        raise TypeError(f"Unsupported effective_at_local value type: {type(value).__name__}")

    tz = _resolve_local_tz(local_timezone)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=tz)
    return dt.astimezone(tz)


class TiDBForecastLogStore:
    """TiDB Cloud / MySQL-backed forecast, reconciliation, and pipeline execution store.

    Implements the same public interface as SQLite :class:`ForecastLogStore` using
    parameterized SQLAlchemy Core queries and pooled TLS connections.
    """

    def __init__(self, engine: Engine) -> None:
        self.engine = engine

    @classmethod
    def from_config(cls, config: DatabaseConfig) -> TiDBForecastLogStore:
        return cls(create_tidb_engine(config))

    def ping(self) -> bool:
        """Verify live DB connectivity."""
        with self.engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        return True

    def close(self) -> None:
        """Dispose connection pool cleanly during graceful shutdown."""
        self.engine.dispose()

    def insert_record(self, record: ForecastLogRecord) -> str:
        self.insert_many([record])
        return record.forecast_id

    def insert_many(self, records: list[ForecastLogRecord]) -> int:
        if not records:
            return 0
        stmt = text(
            """
            INSERT INTO forecast_log (
                forecast_id, batch_id, forecasted_at_utc, target_effective_at_local,
                product_id, unit_code, horizon,
                package_id, package_version, model_version, model_role,
                dataset_run_id, trigger_source, trigger_fingerprint,
                execution_duration_ms,
                brent_usd_per_barrel, brent_observation_date,
                usd_vnd_rate, fx_observation_date, input_snapshot_json,
                latest_domestic_price, latest_domestic_effective_at_local,
                scenario_no_bog, scenario_with_bog, assumed_bog_amount, scenario_delta,
                bog_probability, bog_predicted_label, explanation_json,
                actual_price, actual_effective_at_local,
                abs_error, squared_error, pct_error, reconciled_at_utc,
                status, error_metadata_json
            ) VALUES (
                :forecast_id, :batch_id, :forecasted_at_utc, :target_effective_at_local,
                :product_id, :unit_code, :horizon,
                :package_id, :package_version, :model_version, :model_role,
                :dataset_run_id, :trigger_source, :trigger_fingerprint,
                :execution_duration_ms,
                :brent_usd_per_barrel, :brent_observation_date,
                :usd_vnd_rate, :fx_observation_date, :input_snapshot_json,
                :latest_domestic_price, :latest_domestic_effective_at_local,
                :scenario_no_bog, :scenario_with_bog, :assumed_bog_amount, :scenario_delta,
                :bog_probability, :bog_predicted_label, :explanation_json,
                :actual_price, :actual_effective_at_local,
                :abs_error, :squared_error, :pct_error, :reconciled_at_utc,
                :status, :error_metadata_json
            )
            """
        )
        payloads = [
            {
                "forecast_id": r.forecast_id,
                "batch_id": r.batch_id,
                "forecasted_at_utc": _to_mysql_datetime(r.forecasted_at_utc),
                "target_effective_at_local": r.target_effective_at_local,
                "product_id": r.product_id,
                "unit_code": r.unit_code,
                "horizon": r.horizon,
                "package_id": r.package_id,
                "package_version": r.package_version,
                "model_version": r.model_version,
                "model_role": r.model_role,
                "dataset_run_id": r.dataset_run_id,
                "trigger_source": r.trigger_source,
                "trigger_fingerprint": r.trigger_fingerprint,
                "execution_duration_ms": r.execution_duration_ms,
                "brent_usd_per_barrel": r.brent_usd_per_barrel,
                "brent_observation_date": r.brent_observation_date,
                "usd_vnd_rate": r.usd_vnd_rate,
                "fx_observation_date": r.fx_observation_date,
                "input_snapshot_json": _to_json_str(r.input_snapshot),
                "latest_domestic_price": r.latest_domestic_price,
                "latest_domestic_effective_at_local": r.latest_domestic_effective_at_local,
                "scenario_no_bog": r.scenario_no_bog,
                "scenario_with_bog": r.scenario_with_bog,
                "assumed_bog_amount": r.assumed_bog_amount,
                "scenario_delta": r.scenario_delta,
                "bog_probability": r.bog_probability,
                "bog_predicted_label": r.bog_predicted_label,
                "explanation_json": _to_json_str(r.explanation),
                "actual_price": r.actual_price,
                "actual_effective_at_local": r.actual_effective_at_local,
                "abs_error": r.abs_error,
                "squared_error": r.squared_error,
                "pct_error": r.pct_error,
                "reconciled_at_utc": _to_mysql_datetime(r.reconciled_at_utc),
                "status": r.status,
                "error_metadata_json": _to_json_str(r.error_metadata),
            }
            for r in records
        ]
        with self.engine.begin() as conn:
            conn.execute(stmt, payloads)
        return len(records)

    @staticmethod
    def _row_to_dict(mapping: Any) -> dict[str, Any]:
        d = {k: _normalize_scalar(v) for k, v in dict(mapping).items()}
        for json_col, out_key in (
            ("explanation_json", "explanation"),
            ("input_snapshot_json", "input_snapshot"),
            ("error_metadata_json", "error_metadata"),
        ):
            raw = d.get(json_col)
            if isinstance(raw, str) and raw:
                try:
                    d[out_key] = json.loads(raw)
                except json.JSONDecodeError:
                    d[out_key] = None
            elif isinstance(raw, (dict, list)):
                d[out_key] = raw
            else:
                d[out_key] = None
        return d

    def list_forecasts(
        self,
        *,
        product_id: str | None = None,
        status: str | None = None,
        limit: int = 200,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: dict[str, Any] = {"limit": int(limit)}
        if product_id:
            clauses.append("product_id = :product_id")
            params["product_id"] = product_id
        if status:
            clauses.append("status = :status")
            params["status"] = status
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        stmt = text(
            f"SELECT * FROM forecast_log {where} "
            "ORDER BY forecasted_at_utc DESC, forecast_id DESC LIMIT :limit"
        )
        with self.engine.connect() as conn:
            rows = conn.execute(stmt, params).mappings().all()
        return [self._row_to_dict(r) for r in rows]

    def get_pending_forecasts(self) -> list[dict[str, Any]]:
        return self.list_forecasts(status="pending_actual", limit=10000)

    def get_reconciled_forecasts(self, *, product_id: str | None = None) -> list[dict[str, Any]]:
        return self.list_forecasts(product_id=product_id, status="reconciled", limit=10000)

    def has_trigger_fingerprint(self, trigger_fingerprint: str) -> bool:
        if not trigger_fingerprint:
            return False
        stmt = text(
            "SELECT 1 FROM forecast_log WHERE trigger_fingerprint = :fp LIMIT 1"
        )
        with self.engine.connect() as conn:
            row = conn.execute(stmt, {"fp": trigger_fingerprint}).first()
        return row is not None

    def update_reconciliation(
        self,
        *,
        forecast_id: str,
        actual_price: float,
        actual_effective_at_local: str,
        abs_error: float,
        squared_error: float,
        pct_error: float | None,
        reconciled_at_utc: str,
    ) -> bool:
        stmt = text(
            """
            UPDATE forecast_log
               SET actual_price = :actual_price,
                   actual_effective_at_local = :actual_effective_at_local,
                   abs_error = :abs_error,
                   squared_error = :squared_error,
                   pct_error = :pct_error,
                   reconciled_at_utc = :reconciled_at_utc,
                   status = 'reconciled'
             WHERE forecast_id = :forecast_id
               AND status = 'pending_actual'
            """
        )
        with self.engine.begin() as conn:
            res = conn.execute(
                stmt,
                {
                    "actual_price": float(actual_price),
                    "actual_effective_at_local": str(actual_effective_at_local),
                    "abs_error": float(abs_error),
                    "squared_error": float(squared_error),
                    "pct_error": float(pct_error) if pct_error is not None else None,
                    "reconciled_at_utc": _to_mysql_datetime(reconciled_at_utc),
                    "forecast_id": str(forecast_id),
                },
            )
            return (res.rowcount or 0) > 0

    def log_reconciliation_run(
        self,
        *,
        reconciliation_id: str,
        reconciled_at_utc: str,
        matched_count: int,
        total_reconciled_count: int,
        mae: float | None,
        rmse: float | None,
        mape: float | None,
        directional_accuracy: float | None,
        retrain_recommended: bool,
        notes: str | None = None,
    ) -> None:
        stmt = text(
            """
            INSERT INTO forecast_reconciliation_run (
                reconciliation_id, reconciled_at_utc, matched_count,
                total_reconciled_count, mae, rmse, mape,
                directional_accuracy, retrain_recommended, notes
            ) VALUES (
                :reconciliation_id, :reconciled_at_utc, :matched_count,
                :total_reconciled_count, :mae, :rmse, :mape,
                :directional_accuracy, :retrain_recommended, :notes
            )
            """
        )
        with self.engine.begin() as conn:
            conn.execute(
                stmt,
                {
                    "reconciliation_id": reconciliation_id,
                    "reconciled_at_utc": _to_mysql_datetime(reconciled_at_utc),
                    "matched_count": int(matched_count),
                    "total_reconciled_count": int(total_reconciled_count),
                    "mae": mae,
                    "rmse": rmse,
                    "mape": mape,
                    "directional_accuracy": directional_accuracy,
                    "retrain_recommended": 1 if retrain_recommended else 0,
                    "notes": notes,
                },
            )

    def list_reconciliation_runs(self, *, limit: int = 50) -> list[dict[str, Any]]:
        stmt = text(
            """
            SELECT * FROM forecast_reconciliation_run
            ORDER BY reconciled_at_utc DESC, reconciliation_id DESC
            LIMIT :limit
            """
        )
        with self.engine.connect() as conn:
            rows = conn.execute(stmt, {"limit": int(limit)}).mappings().all()
        result: list[dict[str, Any]] = []
        for r in rows:
            d = {k: _normalize_scalar(v) for k, v in dict(r).items()}
            d["retrain_recommended"] = bool(d.get("retrain_recommended"))
            result.append(d)
        return result

    def log_pipeline_execution(
        self,
        *,
        run_id: str,
        job_type: str,
        started_at_utc: str,
        status: str,
        finished_at_utc: str | None = None,
        duration_ms: int | None = None,
        trigger_reason: str | None = None,
        trigger_fingerprint: str | None = None,
        batch_id: str | None = None,
        error_message: str | None = None,
        retry_count: int = 0,
    ) -> str:
        stmt = text(
            """
            INSERT INTO pipeline_execution_log (
                run_id, job_type, started_at_utc, finished_at_utc,
                duration_ms, status, trigger_reason, trigger_fingerprint,
                batch_id, error_message, retry_count
            ) VALUES (
                :run_id, :job_type, :started_at_utc, :finished_at_utc,
                :duration_ms, :status, :trigger_reason, :trigger_fingerprint,
                :batch_id, :error_message, :retry_count
            )
            """
        )
        with self.engine.begin() as conn:
            conn.execute(
                stmt,
                {
                    "run_id": run_id,
                    "job_type": job_type,
                    "started_at_utc": _to_mysql_datetime(started_at_utc),
                    "finished_at_utc": _to_mysql_datetime(finished_at_utc),
                    "duration_ms": duration_ms,
                    "status": status,
                    "trigger_reason": trigger_reason,
                    "trigger_fingerprint": trigger_fingerprint,
                    "batch_id": batch_id,
                    "error_message": error_message,
                    "retry_count": int(retry_count),
                },
            )
        return run_id

    def list_pipeline_executions(
        self,
        *,
        job_type: str | None = None,
        status: str | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: dict[str, Any] = {"limit": int(limit)}
        if job_type:
            clauses.append("job_type = :job_type")
            params["job_type"] = job_type
        if status:
            clauses.append("status = :status")
            params["status"] = status
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        stmt = text(
            f"SELECT * FROM pipeline_execution_log {where} "
            "ORDER BY started_at_utc DESC, run_id DESC LIMIT :limit"
        )
        with self.engine.connect() as conn:
            rows = conn.execute(stmt, params).mappings().all()
        return [{k: _normalize_scalar(v) for k, v in dict(r).items()} for r in rows]

    def count_summary(self) -> dict[str, int]:
        stmt = text("SELECT status, COUNT(*) AS cnt FROM forecast_log GROUP BY status")
        counts = {"total": 0, "pending_actual": 0, "reconciled": 0}
        with self.engine.connect() as conn:
            for row in conn.execute(stmt).mappings().all():
                st = str(row["status"])
                cnt = int(row["cnt"])
                counts[st] = cnt
                counts["total"] += cnt
        return counts

    def list_latest_domestic_prices(self) -> list[dict[str, Any]]:
        """Read-only SELECT of the latest domestic fuel price per product from the current view."""
        stmt = text(
            """
            SELECT product_id, unit_code, price_value, effective_at_local, local_timezone
            FROM (
                SELECT
                    product_id,
                    unit_code,
                    price_value,
                    effective_at_local,
                    local_timezone,
                    ROW_NUMBER() OVER (
                        PARTITION BY product_id
                        ORDER BY effective_at_local DESC, snapshot_id DESC
                    ) AS rn
                FROM v_current_fuel_price_observation
                WHERE price_value IS NOT NULL
            ) AS ranked
            WHERE rn = 1
            ORDER BY product_id ASC
            """
        )
        with self.engine.connect() as conn:
            rows = conn.execute(stmt).mappings().all()

        results: list[dict[str, Any]] = []
        for row in rows:
            tz_name = str(row.get("local_timezone") or "Asia/Ho_Chi_Minh")
            dt_local = _normalize_local_effective_at(row["effective_at_local"], tz_name)
            results.append(
                {
                    "product_id": str(row["product_id"]),
                    "unit_code": str(row["unit_code"]),
                    "latest_price": float(_normalize_scalar(row["price_value"])),
                    "latest_effective_at_local": dt_local.isoformat(),
                }
            )
        return results

    def get_latest_domestic_effective_at(self) -> datetime | None:
        """Read-only SELECT of the latest effective_at_local across current domestic fuel prices."""
        stmt = text(
            """
            SELECT effective_at_local, local_timezone
            FROM v_current_fuel_price_observation
            WHERE price_value IS NOT NULL
            ORDER BY effective_at_local DESC, snapshot_id DESC
            LIMIT 1
            """
        )
        with self.engine.connect() as conn:
            row = conn.execute(stmt).mappings().first()
        if row is None:
            return None
        tz_name = str(row.get("local_timezone") or "Asia/Ho_Chi_Minh")
        return _normalize_local_effective_at(row["effective_at_local"], tz_name)

    def list_current_domestic_observations(
        self,
        *,
        product_id: str | None = None,
        limit: int | None = None,
    ) -> list[dict[str, Any]]:
        """Read-only SELECT of current domestic price observations joined with panel Brent/FX."""
        clauses = ["o.price_value IS NOT NULL"]
        params: dict[str, Any] = {}
        if product_id:
            clauses.append("o.product_id = :product_id")
            params["product_id"] = product_id

        limit_clause = ""
        if limit is not None:
            limit_clause = "LIMIT :limit"
            params["limit"] = int(limit)

        stmt = text(
            f"""
            SELECT
                o.run_id,
                o.product_id,
                o.effective_at_local,
                o.local_timezone,
                o.snapshot_id,
                o.price_value,
                o.unit_code,
                p.brent_usd_per_barrel,
                p.usd_vnd_rate
            FROM v_current_fuel_price_observation AS o
            LEFT JOIN v_current_fuel_market_panel AS p
                ON p.run_id = o.run_id
               AND p.product_id = o.product_id
               AND p.effective_at_local = o.effective_at_local
               AND p.target_snapshot_id = o.snapshot_id
            WHERE {' AND '.join(clauses)}
            ORDER BY o.effective_at_local DESC, o.product_id DESC, o.snapshot_id DESC
            {limit_clause}
            """
        )
        with self.engine.connect() as conn:
            rows = conn.execute(stmt, params).mappings().all()

        # Reverse so callers receive chronological ascending order (matching tail semantics)
        results: list[dict[str, Any]] = []
        for row in reversed(rows):
            tz_name = str(row.get("local_timezone") or "Asia/Ho_Chi_Minh")
            dt_local = _normalize_local_effective_at(row["effective_at_local"], tz_name)
            brent_raw = row.get("brent_usd_per_barrel")
            fx_raw = row.get("usd_vnd_rate")
            results.append(
                {
                    "product_id": str(row["product_id"]),
                    "effective_at_local": dt_local.isoformat(),
                    "effective_at_dt": dt_local,
                    "unit_code": str(row["unit_code"]),
                    "price_value": float(_normalize_scalar(row["price_value"])),
                    "brent_usd_per_barrel": (
                        float(_normalize_scalar(brent_raw)) if brent_raw is not None else None
                    ),
                    "usd_vnd_rate": (
                        float(_normalize_scalar(fx_raw)) if fx_raw is not None else None
                    ),
                }
            )
        return results


def create_forecast_log_store(
    sqlite_db_path: str | Path = "artifacts/monitoring/forecast_log.db",
    *,
    env: dict[str, str] | None = None,
) -> ForecastLogStore | TiDBForecastLogStore:
    """Return TiDBForecastLogStore when PETROTWIN_DB_* is configured, else SQLite ForecastLogStore."""
    cfg = DatabaseConfig.from_env(env)
    if cfg is not None:
        return TiDBForecastLogStore.from_config(cfg)
    return ForecastLogStore(db_path=sqlite_db_path)


__all__ = [
    "DatabaseConfig",
    "SQLAlchemyError",
    "TiDBForecastLogStore",
    "build_ssl_context",
    "create_forecast_log_store",
    "create_tidb_engine",
    "is_tidb_configured",
]
