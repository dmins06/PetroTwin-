"""Daily collector for USD/VND market exchange rate from Google Finance.

Fetches the USD-VND quote from https://www.google.com/finance/quote/USD-VND
and writes rows in the exact 10-column PetroTwin FX raw CSV schema.

By default, writes to ``data/raw/usd_vnd_google_finance.csv`` so Google Finance
market mid-rates are never silently mixed with SBV central reference rates in
``data/raw/usd_vnd_rates.csv``.

Usage::

    python -m petrotwin.collectors.fx_google_finance
    python -m petrotwin.collectors.fx_google_finance --dry-run
    python -m petrotwin.collectors.fx_google_finance --output data/raw/usd_vnd_google_finance.csv
"""

from __future__ import annotations

import argparse
import csv
import json
import logging
import os
import re
import sys
import tempfile
import time
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import requests

BASE_CURRENCY = "USD"
QUOTE_CURRENCY = "VND"
UNIT = "VND per 1 USD"
RATE_TYPE = "Google Finance market mid-rate"
SOURCE_URL = "https://www.google.com/finance/quote/USD-VND"
SOURCE_ATTRIBUTION = "Google Finance (USD-VND market quote)"
DEFAULT_FILENAME = "usd_vnd_google_finance.csv"
DEFAULT_TIMEOUT = 15.0
DEFAULT_RETRIES = 3
DEFAULT_RETRY_DELAY = 3.0
MIN_PLAUSIBLE_RATE = 10_000.0
MAX_PLAUSIBLE_RATE = 100_000.0
VN_TZ = timezone(timedelta(hours=7))

COLUMNS: list[str] = [
    "date",
    "base_currency",
    "quote_currency",
    "rate_vnd_per_usd",
    "unit",
    "rate_type",
    "source_url",
    "source_attribution",
    "source_value",
    "extracted_at_utc",
]

DEFAULT_HEADERS: dict[str, str] = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "en-US,en;q=0.9",
}

logging.basicConfig(stream=sys.stdout, level=logging.INFO, format="%(message)s")
log = logging.getLogger(__name__)


class GoogleFinanceFXSchemaError(ValueError):
    """Raised when Google Finance HTML does not contain a valid USD/VND rate."""


@dataclass(frozen=True)
class GoogleFinanceQuote:
    observation_date: date
    rate_vnd_per_usd: float
    source_value: str
    extracted_at_utc: str

    def to_csv_row(self) -> dict[str, str]:
        rate_str = (
            str(int(round(self.rate_vnd_per_usd)))
            if float(self.rate_vnd_per_usd).is_integer()
            else f"{self.rate_vnd_per_usd:.4f}".rstrip("0").rstrip(".")
        )
        return {
            "date": self.observation_date.isoformat(),
            "base_currency": BASE_CURRENCY,
            "quote_currency": QUOTE_CURRENCY,
            "rate_vnd_per_usd": rate_str,
            "unit": UNIT,
            "rate_type": RATE_TYPE,
            "source_url": SOURCE_URL,
            "source_attribution": SOURCE_ATTRIBUTION,
            "source_value": self.source_value,
            "extracted_at_utc": self.extracted_at_utc,
        }


def _utcnow_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _today_vn() -> date:
    return datetime.now(VN_TZ).date()


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[3]


def _default_output_path() -> Path:
    override = os.environ.get("PETROTWIN_DATA_DIR")
    if override:
        base = Path(override).expanduser()
        base = base if base.is_absolute() else (_repo_root() / base).resolve()
        return base / DEFAULT_FILENAME
    return _repo_root() / "data" / "raw" / DEFAULT_FILENAME


def _parse_numeric_rate(raw: str) -> float:
    cleaned = raw.replace(",", "").replace("₫", "").replace("VND", "").strip()
    try:
        val = float(cleaned)
    except ValueError as exc:
        raise GoogleFinanceFXSchemaError(f"Invalid numeric USD/VND value: {raw!r}") from exc
    if not (MIN_PLAUSIBLE_RATE <= val <= MAX_PLAUSIBLE_RATE):
        raise GoogleFinanceFXSchemaError(
            f"Parsed USD/VND rate {val} outside plausible bounds "
            f"[{MIN_PLAUSIBLE_RATE}, {MAX_PLAUSIBLE_RATE}]"
        )
    return round(val, 4)


def _extract_from_af_init_data(html: str) -> tuple[float, str, date | None] | None:
    """Extract USD/VND rate and timestamp from Google Finance AF_initDataCallback JSON."""
    pattern = re.compile(
        r"AF_initDataCallback\(\{key:\s*'[^']+'.*?data:(.*?),\s*sideChannel:",
        re.S,
    )
    for match in pattern.finditer(html):
        raw_json = match.group(1).strip()
        if '"USD"' not in raw_json or '"VND"' not in raw_json or '"USD / VND"' not in raw_json:
            continue
        try:
            payload = json.loads(raw_json)
        except json.JSONDecodeError:
            continue

        # Walk nested lists looking for the quote record whose label is "USD / VND"
        stack: list[object] = [payload]
        while stack:
            node = stack.pop()
            if not isinstance(node, list):
                continue
            if (
                len(node) >= 16
                and node[2] == "USD / VND"
                and isinstance(node[5], list)
                and len(node[5]) >= 1
                and isinstance(node[5][0], (int, float))
            ):
                rate = _parse_numeric_rate(str(node[5][0]))
                source_value = f"{rate:,.2f}" if not float(rate).is_integer() else f"{int(rate):,}"
                obs_date: date | None = None
                if (
                    isinstance(node[11], list)
                    and len(node[11]) >= 1
                    and isinstance(node[11][0], (int, float))
                    and node[11][0] > 0
                ):
                    try:
                        obs_date = datetime.fromtimestamp(int(node[11][0]), tz=VN_TZ).date()
                    except (OSError, OverflowError, ValueError):
                        obs_date = None
                return rate, source_value, obs_date
            for child in node:
                if isinstance(child, list):
                    stack.append(child)
    return None


def parse_google_finance_html(
    html: str,
    *,
    extracted_at_utc: str | None = None,
    fallback_date: date | None = None,
) -> GoogleFinanceQuote:
    """Extract USD/VND rate and observation date from Google Finance quote HTML."""
    if not isinstance(html, str) or not html.strip():
        raise GoogleFinanceFXSchemaError("Google Finance HTML response is empty")

    # 1. Primary: Google Finance structured AF_initDataCallback JSON payload
    af_result = _extract_from_af_init_data(html)
    if af_result is not None:
        rate, source_value, obs_date = af_result
        return GoogleFinanceQuote(
            observation_date=obs_date or fallback_date or _today_vn(),
            rate_vnd_per_usd=rate,
            source_value=source_value,
            extracted_at_utc=extracted_at_utc or _utcnow_iso(),
        )

    # 2. Fallback: structured data-last-price or visible YMlKec fxKbKc element
    last_price_match = re.search(r'data-last-price="([0-9.,]+)"', html)
    visible_price_match = re.search(
        r'class="[^"]*YMlKec[^"]*fxKbKc[^"]*"[^>]*>\s*([0-9.,]+)\s*<',
        html,
    )

    if last_price_match:
        raw_num = last_price_match.group(1)
        source_value = visible_price_match.group(1).strip() if visible_price_match else raw_num
    elif visible_price_match:
        raw_num = visible_price_match.group(1).strip()
        source_value = raw_num
    else:
        raise GoogleFinanceFXSchemaError(
            "Google Finance HTML structure changed: no USD/VND quote payload found"
        )

    rate = _parse_numeric_rate(raw_num)

    obs_date = None
    ts_match = re.search(r'data-last-normal-market-timestamp="(\d+)"', html)
    if ts_match:
        try:
            epoch = int(ts_match.group(1))
            if epoch > 0:
                obs_date = datetime.fromtimestamp(epoch, tz=VN_TZ).date()
        except (OSError, OverflowError, ValueError):
            obs_date = None

    if obs_date is None:
        obs_date = fallback_date or _today_vn()

    return GoogleFinanceQuote(
        observation_date=obs_date,
        rate_vnd_per_usd=rate,
        source_value=source_value,
        extracted_at_utc=extracted_at_utc or _utcnow_iso(),
    )


def fetch_google_finance_quote(
    *,
    url: str = SOURCE_URL,
    timeout: float = DEFAULT_TIMEOUT,
    retries: int = DEFAULT_RETRIES,
    retry_delay: float = DEFAULT_RETRY_DELAY,
) -> GoogleFinanceQuote:
    """Fetch and parse the latest USD/VND quote from Google Finance with retries."""
    last_exc: Exception | None = None
    for attempt in range(1, max(1, retries) + 1):
        try:
            resp = requests.get(url, headers=DEFAULT_HEADERS, timeout=timeout)
            resp.raise_for_status()
            return parse_google_finance_html(resp.text)
        except (requests.RequestException, GoogleFinanceFXSchemaError) as exc:
            last_exc = exc
            if attempt < retries:
                time.sleep(retry_delay)
    assert last_exc is not None
    raise last_exc


def upsert_quote_to_csv(
    csv_path: Path,
    quote: GoogleFinanceQuote,
    *,
    update_existing: bool = False,
) -> str:
    """Atomically append or update a quote row in the PetroTwin raw CSV.

    Returns one of: ``'appended'``, ``'updated'``, or ``'skipped_unchanged'``.
    """
    csv_path.parent.mkdir(parents=True, exist_ok=True)
    new_row = quote.to_csv_row()
    rows: list[dict[str, str]] = []

    if csv_path.exists():
        with csv_path.open("r", newline="", encoding="utf-8") as fh:
            reader = csv.DictReader(fh)
            for row in reader:
                rows.append({col: row.get(col, "") for col in COLUMNS})

    existing_idx = next(
        (i for i, r in enumerate(rows) if r.get("date", "").strip() == new_row["date"]),
        None,
    )

    if existing_idx is not None:
        if rows[existing_idx].get("rate_vnd_per_usd") == new_row["rate_vnd_per_usd"]:
            return "skipped_unchanged"
        if not update_existing:
            return "skipped_unchanged"
        rows[existing_idx] = new_row
        action = "updated"
    else:
        rows.append(new_row)
        rows.sort(key=lambda r: r.get("date", ""))
        action = "appended"

    fd, tmp_name = tempfile.mkstemp(prefix=".fx_gf_", suffix=".csv", dir=str(csv_path.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", newline="", encoding="utf-8") as fh:
            writer = csv.DictWriter(fh, fieldnames=COLUMNS)
            writer.writeheader()
            writer.writerows(rows)
        tmp_path.replace(csv_path)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise

    return action


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Collect daily USD/VND rate from Google Finance into PetroTwin CSV schema."
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help=f"Target CSV path (default: data/raw/{DEFAULT_FILENAME}).",
    )
    parser.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT)
    parser.add_argument("--retries", type=int, default=DEFAULT_RETRIES)
    parser.add_argument("--retry-delay", type=float, default=DEFAULT_RETRY_DELAY)
    parser.add_argument(
        "--update-existing",
        action="store_true",
        help="Update today's row if rate changed intra-day.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Fetch and parse live quote without writing to CSV.",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    output_path = args.output if args.output is not None else _default_output_path()

    quote = fetch_google_finance_quote(
        timeout=args.timeout,
        retries=args.retries,
        retry_delay=args.retry_delay,
    )

    if args.dry_run:
        action = "dry_run"
    else:
        action = upsert_quote_to_csv(
            output_path, quote, update_existing=args.update_existing
        )

    print(
        json.dumps(
            {
                "status": "ok",
                "action": action,
                "output_path": str(output_path),
                "row": quote.to_csv_row(),
            },
            indent=2,
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
