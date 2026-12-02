"""CLI hook for T14 -> T40 event-driven forecast trigger and T41 reconciliation."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence

from petrotwin.monitoring.forecast_log import ForecastLogStore
from petrotwin.monitoring.mlops import MarketChangeTrigger, load_mlops_config
from petrotwin.monitoring.reconciler import load_official_prices, reconcile_forecasts_with_actuals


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


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    cfg = load_mlops_config(args.config)

    trigger = MarketChangeTrigger(
        state_path=cfg["trigger"]["state_path"],
        brent_csv=cfg["data"]["raw_brent_path"],
        fx_csv=cfg["data"]["raw_fx_path"],
    )
    decision = trigger.evaluate(
        explicit_changed_sources=args.changed_sources,
        force=args.force,
    )

    output: dict = {
        "should_trigger": decision.should_trigger,
        "changed_sources": decision.changed_sources,
        "reason": decision.reason,
        "snapshot": {
            "brent_date": decision.snapshot.brent_date,
            "brent_value": decision.snapshot.brent_value,
            "fx_date": decision.snapshot.fx_date,
            "fx_value": decision.snapshot.fx_value,
        },
        "executed_forecasts": 0,
    }

    if decision.should_trigger and not args.dry_run:
        # Lazy import so trigger_cli stays lightweight in dry-run/CI checks
        from backend.app.service import PetroTwinForecastService

        service = PetroTwinForecastService(config_path=args.config)
        batch = service.run_triggered_batch(
            trigger_source=decision.reason,
            brent_usd_per_barrel=decision.snapshot.brent_value,
            brent_observation_date=decision.snapshot.brent_date,
            usd_vnd_rate=decision.snapshot.fx_value,
            fx_observation_date=decision.snapshot.fx_date,
        )
        trigger.record_triggered(decision.snapshot, forecast_batch_id=batch["batch_id"])
        output["batch_id"] = batch["batch_id"]
        output["executed_forecasts"] = len(batch["forecasts"])

    if args.reconcile and not args.dry_run:
        store = ForecastLogStore(cfg["monitoring"]["db_path"])
        actuals = load_official_prices(cfg["data"]["processed_dir"])
        rec_result = reconcile_forecasts_with_actuals(store, actuals, config_path=args.config)
        output["reconciliation"] = rec_result

    print(json.dumps(output, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
