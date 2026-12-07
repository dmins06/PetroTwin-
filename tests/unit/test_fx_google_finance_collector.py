"""Unit tests for Google Finance USD/VND daily collector."""

from __future__ import annotations

import csv
from datetime import date
from pathlib import Path

import pytest

from petrotwin.collectors import fx_google_finance as gf


SAMPLE_HTML = """
<html><body>
  <div data-source="USD" data-target="VND"
       data-last-price="25420.5"
       data-last-normal-market-timestamp="1765112400">
    <div class="YMlKec fxKbKc">25,420.50</div>
  </div>
</body></html>
"""


def test_parse_google_finance_af_init_data_payload() -> None:
    af_html = (
        "<script>AF_initDataCallback({key: 'ds:2', hash: '1', "
        'data:[[[["/g/11bvvzjkmq",null,"USD / VND",3,null,[26060.5,-28.521,-0.109,4,4,2],'
        'null,26089.021,null,null,null,[1796656680],null,0,"/g/11bvvzjkmq",'
        '["USD","VND","United States Dollar","Vietnamese dong","/m/09nqf","/m/03ksl6",1],'
        'null,[1796656200],null,null,null,"USD-VND",null,null,2]]]], '
        "sideChannel: {}});</script>"
    )
    quote = gf.parse_google_finance_html(
        af_html, extracted_at_utc="2026-12-07T15:18:00Z"
    )
    assert quote.rate_vnd_per_usd == 26060.5
    assert quote.observation_date == date(2026, 12, 7)
    assert quote.source_value == "26,060.50"


def test_parse_google_finance_html_extracts_price_and_date() -> None:
    quote = gf.parse_google_finance_html(
        SAMPLE_HTML, extracted_at_utc="2026-12-07T15:00:00Z"
    )
    assert quote.rate_vnd_per_usd == 25420.5
    assert quote.source_value == "25,420.50"
    assert quote.observation_date == date(2025, 12, 7)
    row = quote.to_csv_row()
    assert list(row.keys()) == gf.COLUMNS
    assert row["base_currency"] == "USD"
    assert row["quote_currency"] == "VND"
    assert row["rate_vnd_per_usd"] == "25420.5"
    assert row["rate_type"] == gf.RATE_TYPE


def test_parse_google_finance_html_fallback_to_visible_div() -> None:
    html = '<html><body><div class="YMlKec fxKbKc">25,700</div></body></html>'
    quote = gf.parse_google_finance_html(
        html,
        extracted_at_utc="2026-12-07T15:00:00Z",
        fallback_date=date(2026, 12, 7),
    )
    assert quote.rate_vnd_per_usd == 25700.0
    assert quote.observation_date == date(2026, 12, 7)
    assert quote.to_csv_row()["rate_vnd_per_usd"] == "25700"


def test_parse_google_finance_html_rejects_broken_or_implausible() -> None:
    with pytest.raises(gf.GoogleFinanceFXSchemaError):
        gf.parse_google_finance_html("<html><body>No price here</body></html>")

    with pytest.raises(gf.GoogleFinanceFXSchemaError):
        gf.parse_google_finance_html('<div data-last-price="12.34"></div>')


def test_upsert_quote_to_csv_is_idempotent_and_supports_update(tmp_path: Path) -> None:
    csv_path = tmp_path / "usd_vnd_google_finance.csv"
    q1 = gf.GoogleFinanceQuote(
        observation_date=date(2026, 12, 7),
        rate_vnd_per_usd=25420.0,
        source_value="25,420.00",
        extracted_at_utc="2026-12-07T10:00:00Z",
    )
    assert gf.upsert_quote_to_csv(csv_path, q1) == "appended"
    assert gf.upsert_quote_to_csv(csv_path, q1) == "skipped_unchanged"

    q1_updated = gf.GoogleFinanceQuote(
        observation_date=date(2026, 12, 7),
        rate_vnd_per_usd=25480.0,
        source_value="25,480.00",
        extracted_at_utc="2026-12-07T14:00:00Z",
    )
    assert gf.upsert_quote_to_csv(csv_path, q1_updated, update_existing=False) == "skipped_unchanged"
    assert gf.upsert_quote_to_csv(csv_path, q1_updated, update_existing=True) == "updated"

    with csv_path.open("r", encoding="utf-8", newline="") as fh:
        rows = list(csv.DictReader(fh))
    assert len(rows) == 1
    assert rows[0]["rate_vnd_per_usd"] == "25480"
