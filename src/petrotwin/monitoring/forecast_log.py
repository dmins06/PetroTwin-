"""T41 Forecast Log Store: SQLite persistence mirroring database/mysql/004 & 005 migrations."""

from __future__ import annotations

import json
import sqlite3
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


def _utc_now_iso() -> str:
    return datetime.now(UTC).isoformat()


@dataclass
class ForecastLogRecord:
    forecast_id: str
    batch_id: str
    forecasted_at_utc: str
    target_effective_at_local: str
    product_id: str
    unit_code: str
    horizon: int
    package_id: str
    package_version: str
    model_version: str
    model_role: str
    dataset_run_id: str
    trigger_source: str
    brent_usd_per_barrel: float
    brent_observation_date: str
    usd_vnd_rate: float
    fx_observation_date: str
    latest_domestic_price: float | None
    scenario_no_bog: float
    scenario_with_bog: float | None
    assumed_bog_amount: float | None
    scenario_delta: float | None
    bog_probability: float | None
    bog_predicted_label: str | None
    explanation: dict[str, Any] | None = None
    actual_price: float | None = None
    actual_effective_at_local: str | None = None
    abs_error: float | None = None
    squared_error: float | None = None
    pct_error: float | None = None
    reconciled_at_utc: str | None = None
    status: str = "pending_actual"
    latest_domestic_effective_at_local: str | None = None
    input_snapshot: dict[str, Any] | None = None
    execution_duration_ms: int | None = None
    trigger_fingerprint: str | None = None
    error_metadata: dict[str, Any] | None = None

    @classmethod
    def create(
        cls,
        *,
        batch_id: str,
        target_effective_at_local: str,
        product_id: str,
        unit_code: str = "VND/liter",
        horizon: int = 1,
        package_id: str,
        package_version: str,
        model_version: str,
        model_role: str,
        dataset_run_id: str,
        trigger_source: str,
        brent_usd_per_barrel: float,
        brent_observation_date: str,
        usd_vnd_rate: float,
        fx_observation_date: str,
        latest_domestic_price: float | None,
        scenario_no_bog: float,
        scenario_with_bog: float | None,
        assumed_bog_amount: float | None,
        scenario_delta: float | None,
        bog_probability: float | None,
        bog_predicted_label: str | None,
        explanation: dict[str, Any] | None = None,
        forecasted_at_utc: str | None = None,
        latest_domestic_effective_at_local: str | None = None,
        input_snapshot: dict[str, Any] | None = None,
        execution_duration_ms: int | None = None,
        trigger_fingerprint: str | None = None,
        error_metadata: dict[str, Any] | None = None,
    ) -> ForecastLogRecord:
        return cls(
            forecast_id=f"fc-{uuid.uuid4().hex[:12]}",
            batch_id=batch_id,
            forecasted_at_utc=forecasted_at_utc or _utc_now_iso(),
            target_effective_at_local=target_effective_at_local,
            product_id=product_id,
            unit_code=unit_code,
            horizon=horizon,
            package_id=package_id,
            package_version=package_version,
            model_version=model_version,
            model_role=model_role,
            dataset_run_id=dataset_run_id,
            trigger_source=trigger_source,
            brent_usd_per_barrel=float(brent_usd_per_barrel),
            brent_observation_date=str(brent_observation_date),
            usd_vnd_rate=float(usd_vnd_rate),
            fx_observation_date=str(fx_observation_date),
            latest_domestic_price=(
                float(latest_domestic_price) if latest_domestic_price is not None else None
            ),
            scenario_no_bog=float(scenario_no_bog),
            scenario_with_bog=(
                float(scenario_with_bog) if scenario_with_bog is not None else None
            ),
            assumed_bog_amount=(
                float(assumed_bog_amount) if assumed_bog_amount is not None else None
            ),
            scenario_delta=float(scenario_delta) if scenario_delta is not None else None,
            bog_probability=float(bog_probability) if bog_probability is not None else None,
            bog_predicted_label=bog_predicted_label,
            explanation=explanation,
            latest_domestic_effective_at_local=(
                str(latest_domestic_effective_at_local)
                if latest_domestic_effective_at_local is not None
                else None
            ),
            input_snapshot=input_snapshot,
            execution_duration_ms=(
                int(execution_duration_ms) if execution_duration_ms is not None else None
            ),
            trigger_fingerprint=(
                str(trigger_fingerprint) if trigger_fingerprint is not None else None
            ),
            error_metadata=error_metadata,
        )


_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS forecast_log (
    forecast_id                        TEXT PRIMARY KEY,
    batch_id                           TEXT NOT NULL,
    forecasted_at_utc                  TEXT NOT NULL,
    target_effective_at_local          TEXT NOT NULL,
    product_id                         TEXT NOT NULL,
    unit_code                          TEXT NOT NULL,
    horizon                            INTEGER NOT NULL,
    package_id                         TEXT NOT NULL,
    package_version                    TEXT NOT NULL,
    model_version                      TEXT NOT NULL,
    model_role                         TEXT NOT NULL,
    dataset_run_id                     TEXT NOT NULL,
    trigger_source                     TEXT NOT NULL,
    trigger_fingerprint                TEXT,
    execution_duration_ms              INTEGER,
    brent_usd_per_barrel               REAL NOT NULL,
    brent_observation_date             TEXT NOT NULL,
    usd_vnd_rate                       REAL NOT NULL,
    fx_observation_date                TEXT NOT NULL,
    input_snapshot_json                TEXT,
    latest_domestic_price              REAL,
    latest_domestic_effective_at_local TEXT,
    scenario_no_bog                    REAL NOT NULL,
    scenario_with_bog                  REAL,
    assumed_bog_amount                 REAL,
    scenario_delta                     REAL,
    bog_probability                    REAL,
    bog_predicted_label                TEXT,
    explanation_json                   TEXT,
    actual_price                       REAL,
    actual_effective_at_local          TEXT,
    abs_error                          REAL,
    squared_error                      REAL,
    pct_error                          REAL,
    reconciled_at_utc                  TEXT,
    status                             TEXT NOT NULL DEFAULT 'pending_actual',
    error_metadata_json                TEXT
);

CREATE INDEX IF NOT EXISTS idx_forecast_product_target
    ON forecast_log (product_id, target_effective_at_local);
CREATE INDEX IF NOT EXISTS idx_forecast_time
    ON forecast_log (forecasted_at_utc);
CREATE INDEX IF NOT EXISTS idx_forecast_status
    ON forecast_log (status);

CREATE TABLE IF NOT EXISTS forecast_reconciliation_run (
    reconciliation_id      TEXT PRIMARY KEY,
    reconciled_at_utc      TEXT NOT NULL,
    matched_count          INTEGER NOT NULL,
    total_reconciled_count INTEGER NOT NULL,
    mae                    REAL,
    rmse                   REAL,
    mape                   REAL,
    directional_accuracy   REAL,
    retrain_recommended    INTEGER NOT NULL DEFAULT 0,
    notes                  TEXT
);

CREATE TABLE IF NOT EXISTS pipeline_execution_log (
    run_id              TEXT PRIMARY KEY,
    job_type            TEXT NOT NULL,
    started_at_utc      TEXT NOT NULL,
    finished_at_utc     TEXT,
    duration_ms         INTEGER,
    status              TEXT NOT NULL,
    trigger_reason      TEXT,
    trigger_fingerprint TEXT,
    batch_id            TEXT,
    error_message       TEXT,
    retry_count         INTEGER NOT NULL DEFAULT 0
);
"""

_FORECAST_LOG_HARDENING_COLUMNS: tuple[tuple[str, str], ...] = (
    ("trigger_fingerprint", "TEXT"),
    ("execution_duration_ms", "INTEGER"),
    ("input_snapshot_json", "TEXT"),
    ("latest_domestic_effective_at_local", "TEXT"),
    ("error_metadata_json", "TEXT"),
)

_HARDENING_INDEX_SQL = """
CREATE INDEX IF NOT EXISTS idx_forecast_horizon_model
    ON forecast_log (horizon, model_version);
CREATE INDEX IF NOT EXISTS idx_forecast_trigger_fp
    ON forecast_log (trigger_fingerprint, product_id);
CREATE INDEX IF NOT EXISTS idx_pipeline_exec_job_time
    ON pipeline_execution_log (job_type, started_at_utc);
CREATE INDEX IF NOT EXISTS idx_pipeline_exec_status_time
    ON pipeline_execution_log (status, started_at_utc);
"""


class ForecastLogStore:
    """SQLite store for continuous intra-period forecasts and actual reconciliation."""

    def __init__(self, db_path: str | Path = "artifacts/monitoring/forecast_log.db") -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _migrate_schema(self, conn: sqlite3.Connection) -> None:
        """Apply backward-compatible additive ALTER TABLE migrations for pre-005 SQLite DBs."""
        existing_cols = {
            row["name"] for row in conn.execute("PRAGMA table_info(forecast_log)").fetchall()
        }
        for col_name, col_type in _FORECAST_LOG_HARDENING_COLUMNS:
            if col_name not in existing_cols:
                conn.execute(f"ALTER TABLE forecast_log ADD COLUMN {col_name} {col_type}")

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.executescript(_SCHEMA_SQL)
            self._migrate_schema(conn)
            conn.executescript(_HARDENING_INDEX_SQL)

    def insert_record(self, record: ForecastLogRecord) -> str:
        """Insert a single forecast log record."""
        self.insert_many([record])
        return record.forecast_id

    def insert_many(self, records: list[ForecastLogRecord]) -> int:
        if not records:
            return 0
        sql = """
        INSERT INTO forecast_log (
            forecast_id, batch_id, forecasted_at_utc, target_effective_at_local,
            product_id, unit_code, horizon, package_id, package_version,
            model_version, model_role, dataset_run_id, trigger_source,
            trigger_fingerprint, execution_duration_ms,
            brent_usd_per_barrel, brent_observation_date, usd_vnd_rate,
            fx_observation_date, input_snapshot_json,
            latest_domestic_price, latest_domestic_effective_at_local,
            scenario_no_bog, scenario_with_bog, assumed_bog_amount, scenario_delta,
            bog_probability, bog_predicted_label, explanation_json,
            actual_price, actual_effective_at_local, abs_error, squared_error,
            pct_error, reconciled_at_utc, status, error_metadata_json
        ) VALUES (
            ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?
        )
        """
        rows = []
        for r in records:
            expl_str = (
                json.dumps(r.explanation, ensure_ascii=False)
                if r.explanation is not None
                else None
            )
            snap_str = (
                json.dumps(r.input_snapshot, ensure_ascii=False)
                if r.input_snapshot is not None
                else None
            )
            err_meta_str = (
                json.dumps(r.error_metadata, ensure_ascii=False)
                if r.error_metadata is not None
                else None
            )
            rows.append(
                (
                    r.forecast_id,
                    r.batch_id,
                    r.forecasted_at_utc,
                    r.target_effective_at_local,
                    r.product_id,
                    r.unit_code,
                    r.horizon,
                    r.package_id,
                    r.package_version,
                    r.model_version,
                    r.model_role,
                    r.dataset_run_id,
                    r.trigger_source,
                    r.trigger_fingerprint,
                    r.execution_duration_ms,
                    r.brent_usd_per_barrel,
                    r.brent_observation_date,
                    r.usd_vnd_rate,
                    r.fx_observation_date,
                    snap_str,
                    r.latest_domestic_price,
                    r.latest_domestic_effective_at_local,
                    r.scenario_no_bog,
                    r.scenario_with_bog,
                    r.assumed_bog_amount,
                    r.scenario_delta,
                    r.bog_probability,
                    r.bog_predicted_label,
                    expl_str,
                    r.actual_price,
                    r.actual_effective_at_local,
                    r.abs_error,
                    r.squared_error,
                    r.pct_error,
                    r.reconciled_at_utc,
                    r.status,
                    err_meta_str,
                )
            )
        with self._connect() as conn:
            conn.executemany(sql, rows)
        return len(rows)

    @staticmethod
    def _row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        raw_expl = d.pop("explanation_json", None)
        d["explanation"] = json.loads(raw_expl) if raw_expl else None
        raw_snap = d.pop("input_snapshot_json", None)
        d["input_snapshot"] = json.loads(raw_snap) if raw_snap else None
        raw_err_meta = d.pop("error_metadata_json", None)
        d["error_metadata"] = json.loads(raw_err_meta) if raw_err_meta else None
        return d

    def list_forecasts(
        self,
        *,
        product_id: str | None = None,
        status: str | None = None,
        limit: int = 200,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if product_id:
            clauses.append("product_id = ?")
            params.append(product_id)
        if status:
            clauses.append("status = ?")
            params.append(status)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"""
        SELECT * FROM forecast_log
        {where}
        ORDER BY forecasted_at_utc DESC
        LIMIT ?
        """
        params.append(int(limit))
        with self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [self._row_to_dict(r) for r in rows]

    def get_pending_forecasts(self) -> list[dict[str, Any]]:
        return self.list_forecasts(status="pending_actual", limit=10000)

    def get_reconciled_forecasts(self, *, product_id: str | None = None) -> list[dict[str, Any]]:
        return self.list_forecasts(product_id=product_id, status="reconciled", limit=10000)

    def has_trigger_fingerprint(self, trigger_fingerprint: str) -> bool:
        """Return True if any forecast_log row already exists for this trigger_fingerprint."""
        if not trigger_fingerprint:
            return False
        sql = "SELECT 1 FROM forecast_log WHERE trigger_fingerprint = ? LIMIT 1"
        with self._connect() as conn:
            row = conn.execute(sql, (str(trigger_fingerprint),)).fetchone()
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
        reconciled_at_utc: str | None = None,
    ) -> bool:
        """Idempotently reconcile a pending forecast without modifying original predictions.

        Returns True if the row transitioned from 'pending_actual' to 'reconciled',
        or False if it was already reconciled or not found.
        """
        sql = """
        UPDATE forecast_log
        SET actual_price = ?,
            actual_effective_at_local = ?,
            abs_error = ?,
            squared_error = ?,
            pct_error = ?,
            reconciled_at_utc = ?,
            status = 'reconciled'
        WHERE forecast_id = ?
          AND status = 'pending_actual'
        """
        with self._connect() as conn:
            cur = conn.execute(
                sql,
                (
                    float(actual_price),
                    str(actual_effective_at_local),
                    float(abs_error),
                    float(squared_error),
                    float(pct_error) if pct_error is not None else None,
                    reconciled_at_utc or _utc_now_iso(),
                    forecast_id,
                ),
            )
            return bool(cur.rowcount == 1)

    def log_reconciliation_run(
        self,
        *,
        matched_count: int,
        total_reconciled_count: int,
        mae: float | None,
        rmse: float | None,
        mape: float | None,
        directional_accuracy: float | None,
        retrain_recommended: bool,
        notes: str = "",
    ) -> str:
        rec_id = f"rec-{uuid.uuid4().hex[:12]}"
        sql = """
        INSERT INTO forecast_reconciliation_run (
            reconciliation_id, reconciled_at_utc, matched_count,
            total_reconciled_count, mae, rmse, mape, directional_accuracy,
            retrain_recommended, notes
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """
        with self._connect() as conn:
            conn.execute(
                sql,
                (
                    rec_id,
                    _utc_now_iso(),
                    int(matched_count),
                    int(total_reconciled_count),
                    mae,
                    rmse,
                    mape,
                    directional_accuracy,
                    1 if retrain_recommended else 0,
                    notes,
                ),
            )
        return rec_id

    def list_reconciliation_runs(self, *, limit: int = 50) -> list[dict[str, Any]]:
        """Return historical reconciliation runs ordered newest-first."""
        sql = """
        SELECT * FROM forecast_reconciliation_run
        ORDER BY reconciled_at_utc DESC, rowid DESC
        LIMIT ?
        """
        with self._connect() as conn:
            rows = conn.execute(sql, (int(limit),)).fetchall()
        results: list[dict[str, Any]] = []
        for row in rows:
            d = dict(row)
            d["retrain_recommended"] = bool(d.get("retrain_recommended", 0))
            results.append(d)
        return results

    def log_pipeline_execution(
        self,
        *,
        job_type: str,
        status: str,
        started_at_utc: str,
        finished_at_utc: str | None = None,
        duration_ms: int | None = None,
        trigger_reason: str | None = None,
        trigger_fingerprint: str | None = None,
        batch_id: str | None = None,
        error_message: str | None = None,
        retry_count: int = 0,
        run_id: str | None = None,
    ) -> str:
        """Persist a forecast trigger, reconciliation, or API execution audit record."""
        rid = run_id or f"run-{uuid.uuid4().hex[:12]}"
        sql = """
        INSERT INTO pipeline_execution_log (
            run_id, job_type, started_at_utc, finished_at_utc, duration_ms,
            status, trigger_reason, trigger_fingerprint, batch_id,
            error_message, retry_count
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """
        with self._connect() as conn:
            conn.execute(
                sql,
                (
                    rid,
                    str(job_type),
                    str(started_at_utc),
                    str(finished_at_utc) if finished_at_utc is not None else None,
                    int(duration_ms) if duration_ms is not None else None,
                    str(status),
                    str(trigger_reason) if trigger_reason is not None else None,
                    str(trigger_fingerprint) if trigger_fingerprint is not None else None,
                    str(batch_id) if batch_id is not None else None,
                    str(error_message) if error_message is not None else None,
                    int(retry_count),
                ),
            )
        return rid

    def list_pipeline_executions(
        self,
        *,
        job_type: str | None = None,
        status: str | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        """List pipeline execution audit records ordered newest-first."""
        clauses: list[str] = []
        params: list[Any] = []
        if job_type:
            clauses.append("job_type = ?")
            params.append(job_type)
        if status:
            clauses.append("status = ?")
            params.append(status)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"""
        SELECT * FROM pipeline_execution_log
        {where}
        ORDER BY started_at_utc DESC, rowid DESC
        LIMIT ?
        """
        params.append(int(limit))
        with self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [dict(r) for r in rows]

    def ping(self) -> bool:
        """Verify SQLite database connectivity."""
        with self._connect() as conn:
            conn.execute("SELECT 1")
        return True

    def close(self) -> None:
        """No-op for per-operation SQLite connections; satisfies unified store lifecycle."""
        return

    def count_summary(self) -> dict[str, int]:
        sql = "SELECT status, COUNT(*) AS cnt FROM forecast_log GROUP BY status"
        with self._connect() as conn:
            rows = conn.execute(sql).fetchall()
        counts = {row["status"]: int(row["cnt"]) for row in rows}
        return {
            "total": sum(counts.values()),
            "pending_actual": counts.get("pending_actual", 0),
            "reconciled": counts.get("reconciled", 0),
        }
