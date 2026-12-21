"""CLI hook for T14 -> T40 event-driven forecast trigger and T41 reconciliation."""

from __future__ import annotations

import argparse
import inspect
import json
import logging
import sqlite3
import sys
import time
import uuid
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from typing import Any

import pandas as pd
import yaml

from petrotwin.collectors.locks import file_lock
from petrotwin.db.tidb import SQLAlchemyError, TiDBForecastLogStore, create_forecast_log_store
from petrotwin.monitoring.forecast_log import ForecastLogStore
from petrotwin.monitoring.mlops import (
    MarketChangeTrigger,
    TriggerDecision,
    configure_mlops_logging,
    load_mlops_config,
)
from petrotwin.monitoring.reconciler import load_official_prices, reconcile_forecasts_with_actuals

logger = logging.getLogger("petrotwin.monitoring.trigger_cli")

PERMANENT_ERRORS: tuple[type[BaseException], ...] = (
    ValueError,
    FileNotFoundError,
    KeyError,
    TypeError,
)
TRANSIENT_ERRORS: tuple[type[BaseException], ...] = (
    RuntimeError,
    OSError,
    TimeoutError,
    ConnectionError,
)


def _utc_now_iso() -> str:
    return datetime.now(UTC).isoformat()


def _is_permanent_error(exc: BaseException) -> bool:
    return isinstance(exc, PERMANENT_ERRORS)


def _is_transient_error(exc: BaseException) -> bool:
    return not _is_permanent_error(exc) and isinstance(exc, TRANSIENT_ERRORS)


def _safe_log_pipeline_execution(
    store: ForecastLogStore | TiDBForecastLogStore | None,
    *,
    run_id: str,
    job_type: str,
    started_at_utc: str,
    finished_at_utc: str | None,
    duration_ms: int | None,
    status: str,
    trigger_reason: str | None = None,
    error_message: str | None = None,
    retry_count: int = 0,
) -> None:
    """Persist pipeline run telemetry if ForecastLogStore supports pipeline_execution_log."""
    if store is None or not hasattr(store, "log_pipeline_execution"):
        return
    try:
        store.log_pipeline_execution(
            run_id=run_id,
            job_type=job_type,
            started_at_utc=started_at_utc,
            finished_at_utc=finished_at_utc,
            duration_ms=duration_ms,
            status=status,
            trigger_reason=trigger_reason,
            error_message=error_message,
            retry_count=retry_count,
        )
    except (OSError, RuntimeError, ValueError, KeyError, TypeError, sqlite3.Error, SQLAlchemyError) as exc:  # pragma: no cover - defensive telemetry fallback
        logger.warning(
            "Failed to persist pipeline_execution_log entry: %s",
            exc,
            extra={
                "event": "pipeline_log_write_failed",
                "run_id": run_id,
                "details": {"job_type": job_type, "status": status},
            },
        )


def _create_forecast_service(config_path: str) -> Any:
    """Lazy-import PetroTwinForecastService so dry-run/CI stays lightweight."""
    from backend.app.service import PetroTwinForecastService

    return PetroTwinForecastService(config_path=config_path)


def _invoke_triggered_batch(service: Any, decision: TriggerDecision) -> dict[str, Any]:
    """Call service.run_triggered_batch, passing trigger_fingerprint when supported."""
    kwargs: dict[str, Any] = {
        "trigger_source": decision.reason,
        "brent_usd_per_barrel": decision.snapshot.brent_value,
        "brent_observation_date": decision.snapshot.brent_date,
        "usd_vnd_rate": decision.snapshot.fx_value,
        "fx_observation_date": decision.snapshot.fx_date,
    }
    try:
        sig = inspect.signature(service.run_triggered_batch)
        has_var_kw = any(
            p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
        )
        if "trigger_fingerprint" in sig.parameters or has_var_kw:
            kwargs["trigger_fingerprint"] = decision.snapshot.trigger_fingerprint
    except (TypeError, ValueError):
        pass
    return service.run_triggered_batch(**kwargs)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Evaluate Brent/FX change trigger (T40) and run forecast logging / reconciliation (T41)."
    )
    parser.add_argument("--config", default="configs/mlops.yaml", help="Path to mlops.yaml")
    parser.add_argument(
        "--changed-sources",
        nargs="*",
        default=None,
        help="Optional explicit changed_sources from T14 event (e.g. brent fx).",
    )
    parser.add_argument("--force", action="store_true", help="Force trigger even if unchanged.")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Evaluate trigger decision without executing inference or mutating state.",
    )
    parser.add_argument(
        "--reconcile",
        action="store_true",
        help="Also reconcile pending forecast_log entries against official domestic prices.",
    )
    return parser


def main(
    argv: Sequence[str] | None = None,
    *,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> int:
    args = build_parser().parse_args(argv)
    run_id = f"run-{uuid.uuid4().hex[:12]}"

    try:
        cfg = load_mlops_config(args.config)
    except (OSError, ValueError, KeyError, TypeError, yaml.YAMLError) as exc:
        err_payload = {
            "run_id": run_id,
            "status": "failed",
            "should_trigger": False,
            "executed_forecasts": 0,
            "error": str(exc),
        }
        print(json.dumps(err_payload, indent=2, ensure_ascii=False))
        return 1

    configure_mlops_logging(cfg)
    trigger_cfg = cfg.get("trigger", {})
    lock_name = str(trigger_cfg.get("lock_name", "forecast_trigger"))
    retry_max_attempts = max(1, int(trigger_cfg.get("retry_max_attempts", 3)))
    retry_backoff_seconds = max(0.0, float(trigger_cfg.get("retry_backoff_seconds", 1.0)))

    trigger = MarketChangeTrigger(
        state_path=trigger_cfg["state_path"],
        brent_csv=cfg["data"]["raw_brent_path"],
        fx_csv=cfg["data"]["raw_fx_path"],
        domestic_csv=cfg["data"].get("raw_comeco_path"),
    )

    if args.dry_run:
        decision = trigger.evaluate(
            explicit_changed_sources=args.changed_sources,
            force=args.force,
        )
        output: dict[str, Any] = {
            "run_id": run_id,
            "status": "dry_run",
            "should_trigger": decision.should_trigger,
            "changed_sources": decision.changed_sources,
            "reason": decision.reason,
            "trigger_fingerprint": decision.snapshot.trigger_fingerprint,
            "snapshot": {
                "brent_date": decision.snapshot.brent_date,
                "brent_value": decision.snapshot.brent_value,
                "fx_date": decision.snapshot.fx_date,
                "fx_value": decision.snapshot.fx_value,
            },
            "executed_forecasts": 0,
        }
        logger.info(
            "Dry-run trigger evaluation complete",
            extra={"event": "trigger_dry_run", "run_id": run_id, "details": output},
        )
        print(json.dumps(output, indent=2, ensure_ascii=False))
        return 0

    with file_lock(lock_name, non_blocking=True) as acquired:
        if not acquired:
            now_iso = _utc_now_iso()
            logger.warning(
                "Lock busy; skipping concurrent trigger invocation",
                extra={
                    "event": "lock_busy",
                    "run_id": run_id,
                    "details": {"lock_name": lock_name},
                },
            )
            store_for_lock: ForecastLogStore | TiDBForecastLogStore | None = None
            try:
                store_for_lock = create_forecast_log_store(cfg["monitoring"]["db_path"])
            except (OSError, RuntimeError, ValueError, KeyError, TypeError, sqlite3.Error, SQLAlchemyError):
                store_for_lock = None
            _safe_log_pipeline_execution(
                store_for_lock,
                run_id=run_id,
                job_type="forecast_trigger",
                started_at_utc=now_iso,
                finished_at_utc=now_iso,
                duration_ms=0,
                status="skipped",
                trigger_reason="skipped_lock_busy",
                retry_count=0,
            )
            if store_for_lock is not None:
                store_for_lock.close()
            busy_output = {
                "run_id": run_id,
                "status": "skipped_lock_busy",
                "should_trigger": False,
                "changed_sources": [],
                "reason": "skipped_lock_busy",
                "executed_forecasts": 0,
            }
            print(json.dumps(busy_output, indent=2, ensure_ascii=False))
            return 0

        started_at_utc = _utc_now_iso()
        start_mono = time.monotonic()
        exit_code = 0

        store: ForecastLogStore | TiDBForecastLogStore | None = None
        try:
            store = create_forecast_log_store(cfg["monitoring"]["db_path"])
        except (OSError, RuntimeError, ValueError, KeyError, TypeError, sqlite3.Error, SQLAlchemyError) as exc:
            logger.warning(
                "Could not initialize ForecastLogStore prior to trigger: %s",
                exc,
                extra={"event": "store_init_warning", "run_id": run_id},
            )

        decision = trigger.evaluate(
            explicit_changed_sources=args.changed_sources,
            force=args.force,
        )

        # Optional DB-level idempotency check (guards against deleted trigger_state.json)
        if (
            decision.should_trigger
            and not args.force
            and store is not None
            and hasattr(store, "has_trigger_fingerprint")
            and store.has_trigger_fingerprint(decision.snapshot.trigger_fingerprint)
        ):
            decision = TriggerDecision(
                should_trigger=False,
                changed_sources=[],
                reason="db_duplicate_fingerprint_skipped",
                snapshot=decision.snapshot,
            )

        output = {
            "run_id": run_id,
            "status": "skipped",
            "should_trigger": decision.should_trigger,
            "changed_sources": decision.changed_sources,
            "reason": decision.reason,
            "trigger_fingerprint": decision.snapshot.trigger_fingerprint,
            "snapshot": {
                "brent_date": decision.snapshot.brent_date,
                "brent_value": decision.snapshot.brent_value,
                "fx_date": decision.snapshot.fx_date,
                "fx_value": decision.snapshot.fx_value,
            },
            "executed_forecasts": 0,
            "retry_count": 0,
        }

        if decision.should_trigger:
            retry_count = 0
            last_error: str | None = None
            batch: dict[str, Any] | None = None

            for attempt in range(1, retry_max_attempts + 1):
                service = None
                try:
                    service = _create_forecast_service(args.config)
                    batch = _invoke_triggered_batch(service, decision)
                    retry_count = attempt - 1
                    break
                except (*PERMANENT_ERRORS, *TRANSIENT_ERRORS) as exc:
                    retry_count = attempt - 1
                    last_error = str(exc)
                    if _is_permanent_error(exc):
                        logger.error(
                            "Permanent error during triggered forecast; aborting without retry: %s",
                            exc,
                            extra={
                                "event": "forecast_permanent_error",
                                "run_id": run_id,
                                "details": {
                                    "attempt": attempt,
                                    "error_type": type(exc).__name__,
                                    "reason": decision.reason,
                                },
                            },
                        )
                        break
                    if _is_transient_error(exc) and attempt < retry_max_attempts:
                        delay = retry_backoff_seconds * attempt
                        logger.warning(
                            "Transient error during triggered forecast (attempt %d/%d); retrying in %.2fs: %s",
                            attempt,
                            retry_max_attempts,
                            delay,
                            exc,
                            extra={
                                "event": "forecast_transient_retry",
                                "run_id": run_id,
                                "details": {
                                    "attempt": attempt,
                                    "max_attempts": retry_max_attempts,
                                    "backoff_seconds": delay,
                                    "error_type": type(exc).__name__,
                                },
                            },
                        )
                        if delay > 0:
                            sleep_fn(delay)
                        continue
                    logger.error(
                        "Forecast execution failed after %d attempt(s): %s",
                        attempt,
                        exc,
                        extra={
                            "event": "forecast_failed",
                            "run_id": run_id,
                            "details": {
                                "attempt": attempt,
                                "max_attempts": retry_max_attempts,
                                "error_type": type(exc).__name__,
                            },
                        },
                    )
                    break
                finally:
                    if service is not None and hasattr(service, "close"):
                        service.close()

            finished_at_utc = _utc_now_iso()
            duration_ms = int((time.monotonic() - start_mono) * 1000)

            if batch is not None:
                trigger.record_triggered(decision.snapshot, forecast_batch_id=batch["batch_id"])
                output["status"] = "success"
                output["batch_id"] = batch["batch_id"]
                output["executed_forecasts"] = len(batch["forecasts"])
                output["retry_count"] = retry_count
                _safe_log_pipeline_execution(
                    store,
                    run_id=run_id,
                    job_type="forecast_trigger",
                    started_at_utc=started_at_utc,
                    finished_at_utc=finished_at_utc,
                    duration_ms=duration_ms,
                    status="success",
                    trigger_reason=decision.reason,
                    retry_count=retry_count,
                )
                logger.info(
                    "Triggered forecast batch succeeded",
                    extra={
                        "event": "forecast_trigger_success",
                        "run_id": run_id,
                        "details": {
                            "batch_id": batch["batch_id"],
                            "executed_forecasts": len(batch["forecasts"]),
                            "retry_count": retry_count,
                            "duration_ms": duration_ms,
                        },
                    },
                )
            else:
                exit_code = 1
                output["status"] = "failed"
                output["retry_count"] = retry_count
                output["error"] = last_error or "Unknown forecast execution failure"
                _safe_log_pipeline_execution(
                    store,
                    run_id=run_id,
                    job_type="forecast_trigger",
                    started_at_utc=started_at_utc,
                    finished_at_utc=finished_at_utc,
                    duration_ms=duration_ms,
                    status="failed",
                    trigger_reason=decision.reason,
                    error_message=output["error"],
                    retry_count=retry_count,
                )
        else:
            finished_at_utc = _utc_now_iso()
            duration_ms = int((time.monotonic() - start_mono) * 1000)
            _safe_log_pipeline_execution(
                store,
                run_id=run_id,
                job_type="forecast_trigger",
                started_at_utc=started_at_utc,
                finished_at_utc=finished_at_utc,
                duration_ms=duration_ms,
                status="skipped",
                trigger_reason=decision.reason,
                retry_count=0,
            )
            logger.info(
                "Forecast trigger skipped: %s",
                decision.reason,
                extra={
                    "event": "forecast_trigger_skipped",
                    "run_id": run_id,
                    "details": {
                        "reason": decision.reason,
                        "trigger_fingerprint": decision.snapshot.trigger_fingerprint,
                    },
                },
            )

        # Separate T41 reconciliation phase — runs only when --reconcile is explicitly requested
        if args.reconcile:
            rec_run_id = f"rec-{uuid.uuid4().hex[:12]}"
            rec_started_utc = _utc_now_iso()
            rec_start_mono = time.monotonic()
            try:
                rec_store = store or create_forecast_log_store(cfg["monitoring"]["db_path"])
                if isinstance(rec_store, TiDBForecastLogStore):
                    actuals = pd.DataFrame(rec_store.list_current_domestic_observations())
                else:
                    actuals = load_official_prices(cfg["data"]["processed_dir"])
                rec_result = reconcile_forecasts_with_actuals(
                    rec_store, actuals, config_path=args.config
                )
                rec_finished_utc = _utc_now_iso()
                rec_duration_ms = int((time.monotonic() - rec_start_mono) * 1000)
                output["reconciliation"] = rec_result
                _safe_log_pipeline_execution(
                    rec_store,
                    run_id=rec_run_id,
                    job_type="reconciliation",
                    started_at_utc=rec_started_utc,
                    finished_at_utc=rec_finished_utc,
                    duration_ms=rec_duration_ms,
                    status="success",
                    trigger_reason="cli_reconcile",
                    retry_count=0,
                )
                logger.info(
                    "Reconciliation completed",
                    extra={
                        "event": "reconciliation_success",
                        "run_id": rec_run_id,
                        "details": {
                            "newly_matched_count": rec_result.get("newly_matched_count", 0),
                            "duration_ms": rec_duration_ms,
                        },
                    },
                )
            except (
                OSError,
                RuntimeError,
                ValueError,
                KeyError,
                TypeError,
                sqlite3.Error,
                SQLAlchemyError,
            ) as exc:
                rec_finished_utc = _utc_now_iso()
                rec_duration_ms = int((time.monotonic() - rec_start_mono) * 1000)
                exit_code = 1
                output["reconciliation_error"] = str(exc)
                _safe_log_pipeline_execution(
                    store,
                    run_id=rec_run_id,
                    job_type="reconciliation",
                    started_at_utc=rec_started_utc,
                    finished_at_utc=rec_finished_utc,
                    duration_ms=rec_duration_ms,
                    status="failed",
                    trigger_reason="cli_reconcile",
                    error_message=str(exc),
                    retry_count=0,
                )
                logger.error(
                    "Reconciliation failed: %s",
                    exc,
                    extra={"event": "reconciliation_failed", "run_id": rec_run_id},
                )

        if store is not None:
            store.close()
        print(json.dumps(output, indent=2, ensure_ascii=False))
        return exit_code


if __name__ == "__main__":
    sys.exit(main())
