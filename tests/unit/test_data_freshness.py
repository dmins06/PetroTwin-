"""Tests for trading-day data freshness, collector ordering, provenance logging, and XAI-free UI."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from petrotwin.monitoring.reconciler import compute_data_freshness

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_freshness_collector_success_populates_dates_ingestion_and_origin(tmp_path: Path) -> None:
    brent_csv = tmp_path / "brent.csv"
    fx_csv = tmp_path / "fx.csv"
    dom_csv = tmp_path / "dom.csv"

    brent_csv.write_text(
        "observation_date,price_usd_per_barrel,extracted_at\n"
        "2026-12-09,98.28,2026-12-10T01:00:00Z\n",
        encoding="utf-8",
    )
    fx_csv.write_text(
        "observation_date,rate_vnd_per_usd,extracted_at\n"
        "2026-12-09,25695,2026-12-10T01:00:05Z\n",
        encoding="utf-8",
    )
    dom_csv.write_text(
        "effective_at_local,price_value,extracted_at\n"
        "2026-12-03T15:00:00+07:00,17840,2026-12-04T03:01:46Z\n",
        encoding="utf-8",
    )

    # Checked on Thu 2026-12-10 -> 1 trading day old for Brent & FX -> fresh
    report = compute_data_freshness(
        brent_csv=brent_csv,
        fx_csv=fx_csv,
        domestic_csv=dom_csv,
        brent_max_age_days=5,
        fx_max_age_days=5,
        domestic_max_age_days=14,
        reference_now_utc=datetime(2026, 12, 10, 12, 0, tzinfo=UTC),
    )
    assert report["any_stale"] is False
    assert report["sources"]["brent"]["status"] == "fresh"
    assert report["sources"]["brent"]["latest_date"] == "2026-12-09"
    assert report["sources"]["brent"]["trading_days_age"] == 1
    assert report["sources"]["brent"]["age_basis"] == "trading_days"
    assert report["sources"]["brent"]["ingested_at_utc"] == "2026-12-10T01:00:00Z"
    assert report["sources"]["brent"]["source_origin"] == "csv:brent.csv"
    assert report["sources"]["fx"]["status"] == "fresh"
    assert report["sources"]["fx"]["ingested_at_utc"] == "2026-12-10T01:00:05Z"


def test_freshness_weekend_gap_uses_trading_days_without_false_stale() -> None:
    # Fri 2026-12-04 checked on Thu 2026-12-10:
    # 6 calendar days (includes Sat 12-05 & Sun 12-06), but only 4 trading days (Mon-Thu) <= 5 -> FRESH
    report = compute_data_freshness(
        brent_max_age_days=5,
        fx_max_age_days=5,
        domestic_max_age_days=14,
        reference_now_utc=datetime(2026, 12, 10, 17, 0, tzinfo=UTC),
        brent_latest_override="2026-12-04",
        use_brent_override=True,
        brent_ingested_at_utc="2026-12-07T03:00:00Z",
        brent_source_origin="tidb:v_current_market_observation",
        fx_latest_override="2026-12-04",
        use_fx_override=True,
        fx_ingested_at_utc="2026-12-07T03:00:00Z",
        fx_source_origin="tidb:v_current_market_observation",
        domestic_latest_override="2026-12-03T15:00:00+07:00",
        use_domestic_override=True,
        domestic_source_origin="tidb:v_current_fuel_price_observation",
    )
    assert report["any_stale"] is False
    assert report["sources"]["brent"]["trading_days_age"] == 4
    assert report["sources"]["brent"]["stale"] is False
    assert report["sources"]["fx"]["trading_days_age"] == 4
    assert report["sources"]["fx"]["stale"] is False
    assert report["sources"]["fx"]["source_origin"] == "tidb:v_current_market_observation"


def test_freshness_genuinely_stale_data_and_collector_failure_still_warn(tmp_path: Path) -> None:
    # Case A: Tue 2026-12-01 checked on Thu 2026-12-10 -> 7 trading days > 5 -> STALE (never masked!)
    report_old = compute_data_freshness(
        brent_max_age_days=5,
        fx_max_age_days=5,
        domestic_max_age_days=14,
        reference_now_utc=datetime(2026, 12, 10, 17, 0, tzinfo=UTC),
        brent_latest_override="2026-12-01",
        use_brent_override=True,
        brent_ingested_at_utc="2026-12-04T03:01:43Z",
        brent_source_origin="tidb:v_current_market_observation",
        fx_latest_override="2026-12-07",
        use_fx_override=True,
        fx_ingested_at_utc="2026-12-07T11:52:16Z",
        fx_source_origin="tidb:v_current_market_observation",
        domestic_latest_override="2026-12-03T15:00:00+07:00",
        use_domestic_override=True,
    )
    assert report_old["any_stale"] is True
    assert report_old["sources"]["brent"]["trading_days_age"] == 7
    assert report_old["sources"]["brent"]["stale"] is True
    assert report_old["sources"]["brent"]["status"] == "stale"
    assert report_old["sources"]["fx"]["trading_days_age"] == 3
    assert report_old["sources"]["fx"]["stale"] is False

    # Case B: Collector failed to produce/update file (missing or empty CSV) -> stale warning
    empty_fx = tmp_path / "empty_fx.csv"
    empty_fx.write_text("observation_date,rate_vnd_per_usd\n", encoding="utf-8")
    report_fail = compute_data_freshness(
        brent_csv=tmp_path / "missing_brent.csv",
        fx_csv=empty_fx,
        domestic_csv=tmp_path / "missing_dom.csv",
        reference_now_utc=datetime(2026, 12, 10, 12, 0, tzinfo=UTC),
    )
    assert report_fail["any_stale"] is True
    assert report_fail["sources"]["brent"]["status"] == "missing"
    assert report_fail["sources"]["brent"]["stale"] is True
    assert report_fail["sources"]["fx"]["status"] == "empty"
    assert report_fail["sources"]["fx"]["stale"] is True


def test_workflow_runs_collectors_before_trigger_and_dashboard_has_no_xai_menu(
    caplog: pytest.LogCaptureFixture,
) -> None:
    wf_text = (REPO_ROOT / ".github" / "workflows" / "petrotwin-update.yml").read_text(encoding="utf-8")
    collector_idx = wf_text.index("python -m petrotwin.collectors.runner")
    trigger_idx = wf_text.index("python -m petrotwin.monitoring.trigger_cli")
    assert collector_idx < trigger_idx
    assert "--require-source fx" in wf_text
    assert "--require-source brent" in wf_text

    # Confirm dashboard no longer renders XAI navigation menu
    sidebar_tsx = (REPO_ROOT / "frontend" / "src" / "components" / "TradingSidebar.tsx").read_text(
        encoding="utf-8"
    )
    assert '"xai"' not in sidebar_tsx
    assert not (REPO_ROOT / "frontend" / "src" / "components" / "XaiPanel.tsx").exists()
