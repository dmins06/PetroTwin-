"""Reproducible raw-CSV to canonical dataset pipeline."""

from __future__ import annotations

import argparse
import bisect
import csv
import hashlib
import json
import logging
import os
import shutil
import sys
import tempfile
import time as time_module
from collections import Counter
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import yaml


SCHEMA_VERSION = "petrotwin-data-v3"
PIPELINE_VERSION = "1.3.0"
LOCAL_TZ = ZoneInfo("Asia/Ho_Chi_Minh")
UTC = timezone.utc

BRENT_FILE = "brent_crude_prices.csv"
FX_FILE = "usd_vnd_rates.csv"
FUEL_FILE = "data_price_petro.csv"
COMECO_FUEL_FILE = "comeco_fuel_prices.csv"

PRODUCT_IDS = {
    "Dầu DO 0,005S-IV": "diesel_0005s_iv",
    "Dầu DO 0,05S-II": "diesel_005s_ii",
    "Dầu DO 0,001S-V": "diesel_0001s_v",
    "Dầu FO 3,5%S": "fuel_oil_35s",
    "Dầu FO 3%S": "fuel_oil_3s",
    "Dầu KO": "kerosene_ko",
    "Xăng E5 RON 92-II": "gasoline_e5_ron92_ii",
    "Xăng E10 RON 95-III": "gasoline_e10_ron95_iii",
    "Xăng RON 95-III": "gasoline_ron95_iii",
    "Xăng RON 95-IV": "gasoline_ron95_iv",
}
PRODUCT_ID_SET = frozenset(PRODUCT_IDS.values())

EXPECTED_HEADERS = {
    BRENT_FILE: [
        "date", "product_name", "price_usd_per_barrel", "unit", "source_url",
        "series_id", "publisher", "source_value", "observation_status", "extracted_at_utc",
    ],
    FX_FILE: [
        "date", "base_currency", "quote_currency", "rate_vnd_per_usd", "unit",
        "rate_type", "source_url", "source_attribution", "source_value", "extracted_at_utc",
    ],
    FUEL_FILE: [
        "date", "effective_date", "effective_time", "product_name", "price_vnd_per_liter",
        "price_display", "price_change_vnd", "price_change_display", "unit",
        "includes_vat_and_environmental_tax", "source_url", "extracted_at_utc",
    ],
    COMECO_FUEL_FILE: [
        "date", "effective_date", "effective_time", "product_name", "price_vnd_per_liter",
        "price_display", "price_change_vnd", "price_change_display", "unit",
        "includes_vat_and_environmental_tax", "source_url", "extracted_at_utc",
    ],
}


class PipelineError(Exception):
    """Raised when a batch cannot safely be published."""


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[3]


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _json_write(path: Path, payload: Any) -> None:
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def _atomic_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(payload, stream, ensure_ascii=False, indent=2, sort_keys=True)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def _configure_logger(log_path: Path) -> logging.Logger:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger("petrotwin.data.pipeline")
    logger.setLevel(logging.INFO)
    logger.handlers.clear()
    formatter = logging.Formatter("%(asctime)sZ %(levelname)s %(message)s", "%Y-%m-%dT%H:%M:%S")
    formatter.converter = time_module.gmtime
    file_handler = logging.FileHandler(log_path, encoding="utf-8")
    file_handler.setFormatter(formatter)
    console_handler = logging.StreamHandler(sys.stdout)
    console_handler.setFormatter(formatter)
    logger.addHandler(file_handler)
    logger.addHandler(console_handler)
    return logger


def _load_config(config_path: Path) -> dict[str, Any]:
    with config_path.open(encoding="utf-8") as stream:
        config = yaml.safe_load(stream) or {}
    if config.get("data", {}).get("schema_version", SCHEMA_VERSION) != SCHEMA_VERSION:
        raise PipelineError(f"Unsupported schema version in {config_path}")
    return config


def _parse_date(value: str, field: str, source: str, row_number: int) -> date:
    try:
        parsed = datetime.strptime(value, "%Y-%m-%d").date()
    except (TypeError, ValueError) as exc:
        raise PipelineError(
            f"{source} row {row_number}: invalid key date in {field}: {value!r}"
        ) from exc
    if parsed.isoformat() != value:
        raise PipelineError(f"{source} row {row_number}: non-ISO date in {field}: {value!r}")
    return parsed


def _parse_retrieved_at(value: str, source: str, row_number: int) -> str:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise PipelineError(
            f"{source} row {row_number}: invalid extracted_at_utc: {value!r}"
        ) from exc
    if parsed.tzinfo is None or parsed.utcoffset() != timedelta(0):
        raise PipelineError(
            f"{source} row {row_number}: extracted_at_utc must include UTC offset: {value!r}"
        )
    return parsed.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _decimal(value: str, field: str, source: str, row_number: int) -> Decimal | None:
    if value is None or value.strip() == "":
        return None
    try:
        result = Decimal(value.strip())
    except InvalidOperation as exc:
        raise ValueError(f"{field}_not_numeric") from exc
    if not result.is_finite():
        raise ValueError(f"{field}_not_finite")
    return result


def _decimal_text(value: Decimal | None) -> str:
    if value is None:
        return ""
    return format(value, "f")


def _read_csv(path: Path, expected_headers: list[str]) -> tuple[list[dict[str, str]], str]:
    with path.open("r", encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        headers = reader.fieldnames or []
        if headers != expected_headers:
            missing = [field for field in expected_headers if field not in headers]
            unexpected = [field for field in headers if field not in expected_headers]
            raise PipelineError(
                f"{path.name}: schema mismatch; missing={missing}, unexpected={unexpected}, "
                f"order_or_rename_changed={headers != expected_headers}"
            )
        rows = list(reader)
    fingerprint = hashlib.sha256("\x1f".join(headers).encode("utf-8")).hexdigest()
    return rows, fingerprint


def _write_csv(
    path: Path,
    rows: list[dict[str, Any]],
    columns: list[str],
    lineterminator: str = "\n",
) -> None:
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(
            stream,
            fieldnames=columns,
            extrasaction="ignore",
            lineterminator=lineterminator,
        )
        writer.writeheader()
        for row in rows:
            writer.writerow({key: row.get(key, "") for key in columns})


def _dedupe_or_fail(
    rows: list[dict[str, Any]], key_fields: tuple[str, ...], source_name: str
) -> tuple[list[dict[str, Any]], int]:
    unique: dict[tuple[Any, ...], dict[str, Any]] = {}
    exact_duplicates = 0
    for row in rows:
        key = tuple(row[field] for field in key_fields)
        if key not in unique:
            unique[key] = row
        elif unique[key] == row:
            exact_duplicates += 1
        else:
            raise PipelineError(
                f"{source_name}: conflicting duplicate key {key!r}; refusing publication"
            )
    return list(unique.values()), exact_duplicates


def _parse_market(
    path: Path,
    source_id: str,
    series_id: str,
    value_field: str,
    unit_field: str,
    expected_unit: str,
    source_unit: str,
    status_field: str | None,
    snapshot_id: str,
    headers: list[str],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    raw_rows, schema_fingerprint = _read_csv(path, headers)
    output: list[dict[str, Any]] = []
    quarantine: list[dict[str, Any]] = []
    missing_values = 0
    seen_source_rows: set[tuple[str, ...]] = set()
    exact_duplicates = 0

    for row_number, raw in enumerate(raw_rows, start=2):
        raw_key = tuple(raw[field] for field in headers)
        if raw_key in seen_source_rows:
            exact_duplicates += 1
            continue
        seen_source_rows.add(raw_key)
        observation_date = _parse_date(raw["date"], "date", path.name, row_number)
        retrieved_at = _parse_retrieved_at(raw["extracted_at_utc"], path.name, row_number)
        if not raw["source_url"].strip():
            raise PipelineError(f"{path.name} row {row_number}: source_url is required")
        if series_id == "brent_dated_usd_bbl":
            if raw["series_id"] != "DCOILBRENTEU":
                raise PipelineError(f"{path.name} row {row_number}: unexpected Brent series_id")
            if raw["product_name"] != "Crude Oil Prices: Brent - Europe":
                raise PipelineError(f"{path.name} row {row_number}: unexpected Brent product_name")
        elif (raw["base_currency"], raw["quote_currency"], raw["rate_type"]) != (
            "USD", "VND", "SBV central reference rate"
        ):
            raise PipelineError(f"{path.name} row {row_number}: unexpected FX series definition")
        if raw[unit_field] != source_unit:
            raise PipelineError(
                f"{path.name} row {row_number}: unsupported unit {raw[unit_field]!r}"
            )
        status = raw[status_field] if status_field else "observed"
        if status not in {"observed", "missing"}:
            raise PipelineError(f"{path.name} row {row_number}: invalid observation status {status!r}")
        try:
            value = _decimal(raw[value_field], value_field, path.name, row_number)
        except ValueError as exc:
            quarantine.append({
                "source_file": path.name,
                "source_row_number": row_number,
                "reason_code": str(exc),
                "raw_row_json": json.dumps(raw, ensure_ascii=False, sort_keys=True),
            })
            continue
        if status == "missing":
            if value is not None:
                raise PipelineError(
                    f"{path.name} row {row_number}: missing observation must have blank value"
                )
            missing_values += 1
        elif value is None:
            raise PipelineError(
                f"{path.name} row {row_number}: observed value is missing without missing status"
            )
        elif value <= 0:
            quarantine.append({
                "source_file": path.name,
                "source_row_number": row_number,
                "reason_code": "market_value_not_positive",
                "raw_row_json": json.dumps(raw, ensure_ascii=False, sort_keys=True),
            })
            continue

        output.append({
            "series_id": series_id,
            "observation_date": observation_date.isoformat(),
            "value": _decimal_text(value),
            "unit_code": expected_unit,
            "observation_status": status,
            "source_id": source_id,
            "snapshot_id": snapshot_id,
            "source_value": raw.get("source_value", ""),
            "source_url": raw["source_url"],
            "retrieved_at_utc": retrieved_at,
            "schema_version": SCHEMA_VERSION,
        })

    key = ("series_id", "observation_date", "source_id", "snapshot_id")
    output, duplicate_keys = _dedupe_or_fail(output, key, path.name)
    exact_duplicates += duplicate_keys
    dates = [date.fromisoformat(row["observation_date"]) for row in output]
    quality = {
        "source_file": path.name,
        "rows_read": len(raw_rows),
        "rows_canonical": len(output),
        "exact_duplicates_collapsed": exact_duplicates,
        "missing_values": missing_values,
        "quarantined_rows": len(quarantine),
        "first_observation_date": min(dates).isoformat() if dates else None,
        "last_observation_date": max(dates).isoformat() if dates else None,
        "distinct_dates": len(set(dates)),
        "interval_days": dict(sorted(Counter(
            (right - left).days for left, right in zip(sorted(set(dates)), sorted(set(dates))[1:])
        ).items())),
        "schema_fingerprint_sha256": schema_fingerprint,
    }
    return output, quarantine, quality


def _parse_effective_at(value_date: str, value_time: str, source: str, row_number: int) -> tuple[str, bool]:
    effective_date = _parse_date(value_date, "effective_date", source, row_number)
    normalized_24 = value_time == "24:00"
    if normalized_24:
        effective_date += timedelta(days=1)
        parsed_time = time(0, 0)
    else:
        try:
            parsed_time = datetime.strptime(value_time, "%H:%M").time()
        except ValueError as exc:
            raise PipelineError(
                f"{source} row {row_number}: invalid effective_time: {value_time!r}"
            ) from exc
        if parsed_time.strftime("%H:%M") != value_time:
            raise PipelineError(
                f"{source} row {row_number}: effective_time must use HH:MM: {value_time!r}"
            )
    instant = datetime.combine(effective_date, parsed_time, tzinfo=LOCAL_TZ)
    return instant.isoformat(timespec="seconds"), normalized_24


def _reconcile_cross_source_fuel(
    rows: list[dict[str, Any]],
    default_source_file: str,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], int, int]:
    """Reconcile domestic fuel observations across sources on (product_id, effective_at_local, unit_code).

    1. Identical prices: retain all valid source-specific observations in fuel_price_observation
       with their original source_id, snapshot_id, and source_url intact; count cross-source
       duplicates that will be collapsed when building fuel_market_panel.
    2. Conflicting prices: record data-quality conflict, do not average or prioritize, quarantine both.
    """
    identity_groups: dict[tuple[str, str, str], list[dict[str, Any]]] = {}
    for row in rows:
        ident = (row["product_id"], row["effective_at_local"], row["unit_code"])
        identity_groups.setdefault(ident, []).append(row)

    cross_source_conflicts = 0
    cross_source_duplicates = 0
    canonical_output: list[dict[str, Any]] = []
    quarantine_output: list[dict[str, Any]] = []

    for ident, group in identity_groups.items():
        if len(group) == 1:
            canonical_output.append(group[0])
            continue

        prices = {r["price_value"] for r in group}
        if len(prices) > 1:
            cross_source_conflicts += len(group)
            peer_refs = [
                {
                    "effective_at_local": r["effective_at_local"],
                    "product_id": r["product_id"],
                    "unit_code": r["unit_code"],
                    "source_id": r["source_id"],
                    "snapshot_id": r["snapshot_id"],
                    "source_file": r.get("_source_file", default_source_file),
                    "source_row_number": r.get("_source_row_number", 0),
                    "price_value": r["price_value"],
                    "source_url": r["source_url"],
                }
                for r in group
            ]
            for r in group:
                raw_payload = {k: v for k, v in r.items() if not k.startswith("_")}
                raw_payload["conflicting_observations"] = peer_refs
                quarantine_output.append({
                    "source_file": r.get("_source_file", default_source_file),
                    "source_row_number": r.get("_source_row_number", 0),
                    "reason_code": "cross_source_price_conflict",
                    "raw_row_json": json.dumps(raw_payload, ensure_ascii=False, sort_keys=True),
                })
        else:
            cross_source_duplicates += len(group) - 1
            for r in group:
                canonical_output.append(dict(r))

    return canonical_output, quarantine_output, cross_source_duplicates, cross_source_conflicts


def _validate_cross_product_e5_e10(
    rows: list[dict[str, Any]],
    default_source_file: str,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], int]:
    """Validate that E5 RON92-II is never priced higher than E10 RON95-III on comparable periods.

    Applies strictly to rows sharing the exact same (effective_at_local, unit_code).
    Violating E5/E10 rows are quarantined with an explicit reason_code and never silently altered.
    """
    period_groups: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for row in rows:
        period_key = (row["effective_at_local"], row["unit_code"])
        period_groups.setdefault(period_key, []).append(row)

    canonical_output: list[dict[str, Any]] = []
    quarantine_output: list[dict[str, Any]] = []
    violation_periods = 0

    for (eff_at, unit_code), group in period_groups.items():
        e5_rows = [r for r in group if r["product_id"] == "gasoline_e5_ron92_ii"]
        e10_rows = [r for r in group if r["product_id"] == "gasoline_e10_ron95_iii"]
        if not e5_rows or not e10_rows:
            canonical_output.extend(group)
            continue

        e5_max = max(Decimal(str(r["price_value"])) for r in e5_rows)
        e10_min = min(Decimal(str(r["price_value"])) for r in e10_rows)
        if e5_max <= e10_min:
            canonical_output.extend(group)
            continue

        violation_periods += 1
        violation_ctx = {
            "rule": "gasoline_e5_ron92_ii <= gasoline_e10_ron95_iii",
            "effective_at_local": eff_at,
            "unit_code": unit_code,
            "e5_price_value": str(e5_max),
            "e10_price_value": str(e10_min),
        }
        for r in group:
            if r["product_id"] in {"gasoline_e5_ron92_ii", "gasoline_e10_ron95_iii"}:
                raw_payload = {k: v for k, v in r.items() if not k.startswith("_")}
                raw_payload["violation_context"] = violation_ctx
                quarantine_output.append({
                    "source_file": r.get("_source_file", default_source_file),
                    "source_row_number": r.get("_source_row_number", 0),
                    "reason_code": "cross_product_price_inversion_e5_gt_e10",
                    "raw_row_json": json.dumps(raw_payload, ensure_ascii=False, sort_keys=True),
                })
            else:
                canonical_output.append(r)

    return canonical_output, quarantine_output, violation_periods


def _parse_fuel(
    path: Path, snapshot_id: str, headers: list[str]
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    raw_rows, schema_fingerprint = _read_csv(path, headers)
    output: list[dict[str, Any]] = []
    quarantine: list[dict[str, Any]] = []
    seen_source_rows: set[tuple[str, ...]] = set()
    exact_duplicates = 0
    missing_changes = 0
    missing_values = 0
    zero_prices = 0
    normalized_24_source_rows = 0
    normalized_24_canonical_rows = 0
    price_change_missing_by_product: Counter[str] = Counter()
    product_input_counts: Counter[str] = Counter()
    product_quarantine_counts: Counter[str] = Counter()
    product_effective_dates: dict[str, set[date]] = {}

    for row_number, raw in enumerate(raw_rows, start=2):
        raw_key = tuple(raw[field] for field in headers)
        if raw_key in seen_source_rows:
            exact_duplicates += 1
            continue
        seen_source_rows.add(raw_key)

        source_record_date = _parse_date(raw["date"], "date", path.name, row_number)
        effective_at, normalized = _parse_effective_at(
            raw["effective_date"], raw["effective_time"], path.name, row_number
        )
        normalized_24_source_rows += int(normalized)
        product_name = raw["product_name"]
        product_id = PRODUCT_IDS.get(product_name)
        if not product_id:
            raise PipelineError(
                f"{path.name} row {row_number}: unmapped product label {product_name!r}"
            )
        if raw["unit"] != "Đồng/lít thực tế":
            raise PipelineError(f"{path.name} row {row_number}: unsupported fuel unit {raw['unit']!r}")
        if not raw["source_url"].strip() and path.name != FUEL_FILE:
            raise PipelineError(f"{path.name} row {row_number}: source_url is required")
        retrieved_at = _parse_retrieved_at(raw["extracted_at_utc"], path.name, row_number)
        product_input_counts[product_id] += 1
        product_effective_dates.setdefault(product_id, set()).add(
            datetime.fromisoformat(effective_at).date()
        )
        if raw["price_vnd_per_liter"].strip() == "":
            raise PipelineError(
                f"{path.name} row {row_number}: missing domestic target price"
            )

        try:
            price = _decimal(raw["price_vnd_per_liter"], "price_vnd_per_liter", path.name, row_number)
            change = _decimal(raw["price_change_vnd"], "price_change_vnd", path.name, row_number)
        except ValueError as exc:
            product_quarantine_counts[product_id] += 1
            quarantine.append({
                "source_file": path.name,
                "source_row_number": row_number,
                "reason_code": str(exc),
                "raw_row_json": json.dumps(raw, ensure_ascii=False, sort_keys=True),
            })
            continue
        if change is None:
            missing_values += 1
            missing_changes += 1
            price_change_missing_by_product[product_id] += 1

        tax_raw = raw["includes_vat_and_environmental_tax"].strip().lower()
        if tax_raw not in {"true", "false"}:
            raise PipelineError(
                f"{path.name} row {row_number}: invalid tax boolean {tax_raw!r}"
            )
        if price == 0:
            zero_prices += 1
            product_quarantine_counts[product_id] += 1
            quarantine.append({
                "source_file": path.name,
                "source_row_number": row_number,
                "reason_code": "domestic_zero_price_pending_source_confirmation",
                "raw_row_json": json.dumps(raw, ensure_ascii=False, sort_keys=True),
            })
            continue
        if price < 0:
            product_quarantine_counts[product_id] += 1
            quarantine.append({
                "source_file": path.name,
                "source_row_number": row_number,
                "reason_code": "domestic_price_not_positive",
                "raw_row_json": json.dumps(raw, ensure_ascii=False, sort_keys=True),
            })
            continue

        src_url = raw["source_url"].strip().lower()
        if not src_url and path.name == FUEL_FILE:
            row_source_id = "pvoil"
        elif "comeco.vn" in src_url:
            row_source_id = "comeco"
        elif "pvoil" in src_url:
            row_source_id = "pvoil"
        else:
            raise PipelineError(
                f"{path.name} row {row_number}: unrecognized domestic fuel source_url {raw['source_url']!r}"
            )

        output.append({
            "_source_file": path.name,
            "_source_row_number": row_number,
            "product_id": product_id,
            "source_product_name": product_name,
            "source_record_date": source_record_date.isoformat(),
            "effective_at_local": effective_at,
            "effective_time_24_00_normalized": str(normalized).lower(),
            "price_value": _decimal_text(price),
            "unit_code": "VND/liter",
            "price_change_value": _decimal_text(change),
            # Domestic fuel sources do not report stabilization-fund data; the annotation overlay fills it.
            "stabilization_fund_subsidy": "",
            "stabilization_fund_subsidy_amount": "",
            "stabilization_fund_subsidy_unit": "VND/liter" if product_id != "fuel_oil_35s" else "VND/kg",
            "stabilization_fund_source_url": "",
            "tax_included": tax_raw,
            "source_id": row_source_id,
            "snapshot_id": snapshot_id,
            "source_url": raw["source_url"],
            "retrieved_at_utc": retrieved_at,
            "schema_version": SCHEMA_VERSION,
        })
        normalized_24_canonical_rows += int(normalized)

    key = ("product_id", "effective_at_local", "source_id", "snapshot_id")
    output, duplicate_keys = _dedupe_or_fail(output, key, path.name)
    exact_duplicates += duplicate_keys

    output, conflict_quarantine, cross_source_duplicates, cross_source_conflicts = (
        _reconcile_cross_source_fuel(output, path.name)
    )
    quarantine.extend(conflict_quarantine)
    for q_row in conflict_quarantine:
        q_raw = json.loads(q_row["raw_row_json"])
        if "product_id" in q_raw:
            product_quarantine_counts[q_raw["product_id"]] += 1

    output, e5_e10_quarantine, e5_e10_violations = _validate_cross_product_e5_e10(
        output, path.name
    )
    quarantine.extend(e5_e10_quarantine)
    for q_row in e5_e10_quarantine:
        q_raw = json.loads(q_row["raw_row_json"])
        if "product_id" in q_raw:
            product_quarantine_counts[q_raw["product_id"]] += 1

    per_product: dict[str, dict[str, Any]] = {}
    for product_id in sorted(product_input_counts):
        product_dates = sorted(product_effective_dates[product_id])
        observed_dates = sorted({
            datetime.fromisoformat(row["effective_at_local"]).date()
            for row in output if row["product_id"] == product_id
        })
        interval_counts = Counter(
            (right - left).days for left, right in zip(product_dates, product_dates[1:])
        )
        per_product[product_id] = {
            "source_rows": product_input_counts[product_id],
            "canonical_rows": sum(row["product_id"] == product_id for row in output),
            "quarantined_rows": product_quarantine_counts[product_id],
            "first_effective_date": product_dates[0].isoformat(),
            "last_effective_date": product_dates[-1].isoformat(),
            "missing_price_change_values": price_change_missing_by_product[product_id],
            "interval_days": dict(sorted(interval_counts.items())),
            "canonical_first_effective_date": observed_dates[0].isoformat() if observed_dates else None,
            "canonical_last_effective_date": observed_dates[-1].isoformat() if observed_dates else None,
        }
    quality = {
        "source_file": path.name,
        "rows_read": len(raw_rows),
        "rows_canonical": len(output),
        "exact_duplicates_collapsed": exact_duplicates,
        "cross_source_duplicates_collapsed": cross_source_duplicates,
        "cross_source_price_conflicts": cross_source_conflicts,
        "cross_product_e5_e10_violations": e5_e10_violations,
        "missing_values": missing_values,
        "quarantined_rows": len(quarantine),
        "zero_prices_quarantined": zero_prices,
        "missing_price_change_values": missing_changes,
        "effective_24_00_source_rows": normalized_24_source_rows,
        "effective_24_00_normalized": normalized_24_canonical_rows,
        "products": per_product,
        "schema_fingerprint_sha256": schema_fingerprint,
    }
    return output, quarantine, quality


def _apply_fund_annotations(
    fuel_rows: list[dict[str, Any]],
    annotation_path: Path,
    *,
    quarantined_keys: set[tuple[str, str]] | None = None,
) -> int:
    """Apply reviewed, date-and-product keyed MOIT fund-use annotations."""
    if not annotation_path.is_file():
        return 0
    annotations: dict[tuple[str, str], dict[str, str]] = {}
    with annotation_path.open("r", encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        expected = ["product_id", "source_record_date", "amount", "unit", "source_url"]
        if reader.fieldnames != expected:
            raise PipelineError(f"invalid fund annotation headers in {annotation_path}")
        for row_number, row in enumerate(reader, start=2):
            product_id = row["product_id"].strip()
            source_record_date = row["source_record_date"].strip()
            if product_id not in PRODUCT_ID_SET:
                raise PipelineError(f"unknown product_id in fund annotation: {product_id!r}")
            _parse_date(source_record_date, "source_record_date", annotation_path.name, row_number)
            key = (product_id, source_record_date)
            if key in annotations:
                raise PipelineError(f"duplicate fund annotation key: {key}")
            amount = row["amount"].strip()
            unit = row["unit"].strip()
            source_url = row["source_url"].strip()
            expected_unit = "VND/kg" if product_id == "fuel_oil_35s" else "VND/liter"
            if not amount.isdigit() or unit != expected_unit:
                raise PipelineError(f"invalid fund annotation amount or unit for {key}")
            if not source_url.startswith("https://"):
                raise PipelineError(f"fund annotation requires an HTTPS source URL for {key}")
            annotations[key] = {
                "product_id": product_id,
                "source_record_date": source_record_date,
                "amount": amount,
                "unit": unit,
                "source_url": source_url,
            }

    distinct_events_by_key: dict[tuple[str, str], set[str]] = {}
    for row in fuel_rows:
        distinct_events_by_key.setdefault(
            (row["product_id"], row["source_record_date"]), set()
        ).add(row["effective_at_local"])
    for key in annotations:
        events = distinct_events_by_key.get(key, set())
        if len(events) == 0:
            if quarantined_keys and key in quarantined_keys:
                continue
            raise PipelineError(f"orphan fund annotation has no valid fuel event: {key}")
        if len(events) > 1:
            raise PipelineError(f"fund annotation matches multiple fuel events: {key}")

    count = 0
    for row in fuel_rows:
        annotation = annotations.get((row["product_id"], row["source_record_date"]))
        if annotation is None:
            continue
        row["stabilization_fund_subsidy_amount"] = annotation["amount"]
        row["stabilization_fund_subsidy_unit"] = annotation["unit"]
        row["stabilization_fund_source_url"] = annotation["source_url"]
        row["stabilization_fund_subsidy"] = "1" if int(annotation["amount"]) > 0 else "0"
        count += 1
    return count


def _determine_publication_status(
    fx_optional: bool,
    fx_condition: str,
    has_quarantine: bool,
) -> str:
    """Determine publication status by explicit precedence:
    1. validated_with_optional_source_stale: if optional FX is stale.
    2. validated_with_optional_source_missing: if optional FX is missing, empty, or unusable.
    3. validated_with_quarantine: if any rows were quarantined (and optional sources are intact).
    4. validated: all sources valid, canonical, and zero quarantine.

    Quarantine details (counts, reason codes, raw rows) are always preserved in the quality
    report and quarantine.csv regardless of publication status precedence.
    """
    if fx_optional and fx_condition == "stale":
        return "validated_with_optional_source_stale"
    if fx_optional and fx_condition in {"missing", "empty", "unusable"}:
        return "validated_with_optional_source_missing"
    if has_quarantine:
        return "validated_with_quarantine"
    return "validated"


def _validate_integrated_outputs(
    fuel_rows: list[dict[str, Any]],
    market_rows: list[dict[str, Any]],
    panel_rows: list[dict[str, Any]],
    fx_required: bool = False,
) -> None:
    """Fail publication if joins lose events, duplicate keys, or introduce look-ahead."""
    expected_series = {"brent_dated_usd_bbl"}
    if fx_required:
        expected_series.add("usd_vnd_sbv_reference")
    observed_series = {row["series_id"] for row in market_rows}
    if not expected_series.issubset(observed_series):
        raise PipelineError(
            f"market outputs are missing required series: {sorted(expected_series - observed_series)}"
        )

    fuel_keys = {
        (row["product_id"], row["effective_at_local"], row["snapshot_id"])
        for row in fuel_rows
    }
    fuel_provenance_keys = {
        (row["product_id"], row["effective_at_local"], row["source_id"], row["snapshot_id"])
        for row in fuel_rows
    }
    unique_fuel_events = {
        (row["product_id"], row["effective_at_local"])
        for row in fuel_rows
    }
    panel_keys = [
        (row["product_id"], row["effective_at_local"], row["target_snapshot_id"])
        for row in panel_rows
    ]
    panel_events = [
        (row["product_id"], row["effective_at_local"])
        for row in panel_rows
    ]

    if len(fuel_keys) != len(fuel_rows) or len(set(panel_keys)) != len(panel_keys) or len(set(panel_events)) != len(panel_events):
        raise PipelineError("duplicate event key in fuel or integrated panel outputs")
    if len(panel_rows) != len(unique_fuel_events):
        raise PipelineError(
            f"panel cardinality mismatch: unique_fuel_events={len(unique_fuel_events)}, panel={len(panel_rows)}"
        )
    if not set(panel_keys).issubset(fuel_keys) or set(panel_events) != unique_fuel_events:
        raise PipelineError("panel keys do not match canonical fuel-price event keys")

    for row in panel_rows:
        if (
            row["product_id"],
            row["effective_at_local"],
            row["target_source_id"],
            row["target_snapshot_id"],
        ) not in fuel_provenance_keys:
            raise PipelineError("panel row target provenance does not match any fuel observation")

        event_date = date.fromisoformat(row["effective_at_local"][:10])
        for prefix, date_field, value_field, age_field in (
            ("brent", "brent_observation_date", "brent_usd_per_barrel", "brent_age_days"),
            ("fx", "fx_observation_date", "usd_vnd_rate", "fx_age_days"),
        ):
            observation_date = row[date_field]
            if not observation_date:
                if row[value_field] or row[age_field] or row[f"{prefix}_snapshot_id"]:
                    raise PipelineError(f"incomplete {prefix} feature provenance in panel")
                continue
            parsed_observation_date = date.fromisoformat(observation_date)
            age_days = int(row[age_field])
            if parsed_observation_date >= event_date:
                raise PipelineError(f"{prefix} feature is not strictly prior to fuel event")
            if age_days != (event_date - parsed_observation_date).days or age_days < 1:
                raise PipelineError(f"invalid {prefix} feature age in panel")
            if not row[value_field] or not row[f"{prefix}_snapshot_id"]:
                raise PipelineError(f"incomplete {prefix} feature value or provenance in panel")


def _manifest_entry(path: Path, source_id: str, publisher: str, fingerprint: str) -> dict[str, Any]:
    with path.open("r", encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        rows = list(reader)
    extracted = sorted({row.get("extracted_at_utc", "") for row in rows if row.get("extracted_at_utc")})
    # If file contains mixed sources, pick matching source_url or canonical fallback
    matching_urls = [r.get("source_url", "").strip() for r in rows if source_id in r.get("source_url", "").lower()]
    if matching_urls:
        source_url = matching_urls[-1]
    elif rows and rows[0].get("source_url"):
        source_url = rows[0].get("source_url", "").strip()
    elif source_id == "comeco":
        source_url = "https://comeco.vn/"
    elif source_id == "pvoil":
        source_url = "https://www.pvoil.com.vn/"
    else:
        source_url = ""

    return {
        "snapshot_id": _sha256(path),
        "source_id": source_id,
        "source_url": source_url,
        "publisher_or_attribution": publisher,
        "license_reuse_terms": "unknown; verify with publisher",
        "retrieved_at_utc": extracted[0] if len(extracted) == 1 else extracted,
        "raw_filename": path.name,
        "sha256": _sha256(path),
        "row_count": len(rows),
        "schema_fingerprint_sha256": fingerprint,
    }


def _save_quarantine(path: Path, rows: list[dict[str, Any]]) -> None:
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(
            stream,
            fieldnames=["source_file", "source_row_number", "reason_code", "raw_row_json"],
            lineterminator="\n",
        )
        writer.writeheader()
        writer.writerows(rows)


def _integrate_fuel_market(
    fuel_rows: list[dict[str, Any]], market_rows: list[dict[str, Any]]
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """Deduplicate identical cross-source observations to one row per unique (product_id, effective_at_local)
    event and attach the latest observed market values strictly before each fuel event date."""
    market_by_series: dict[str, list[dict[str, Any]]] = {}
    for row in market_rows:
        if row["observation_status"] == "observed" and row["value"] != "":
            market_by_series.setdefault(row["series_id"], []).append(row)
    for series_id, series_rows in market_by_series.items():
        series_rows.sort(key=lambda row: row["observation_date"])
        market_by_series[series_id] = {
            "rows": series_rows,
            "dates": [row["observation_date"] for row in series_rows],
        }

    # Group eligible fuel observations by unique (product_id, effective_at_local) event
    event_groups: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for row in fuel_rows:
        event_key = (row["product_id"], row["effective_at_local"])
        event_groups.setdefault(event_key, []).append(row)

    selected_fuel_events: list[dict[str, Any]] = []
    for event_key, group in event_groups.items():
        prices = {r["price_value"] for r in group}
        if len(prices) > 1:
            raise PipelineError(
                f"conflicting cross-source prices in panel integration for event {event_key!r}: {sorted(prices)}"
            )
        # Prefer COMECO when identical valid observations exist from both providers
        comeco_candidates = [r for r in group if r["source_id"] == "comeco"]
        selected_fuel_events.append(comeco_candidates[0] if comeco_candidates else group[0])

    series_specs = {
        "brent_dated_usd_bbl": (
            "brent_observation_date", "brent_usd_per_barrel", "brent_age_days", "USD/bbl", "eia_fred"
        ),
        "usd_vnd_sbv_reference": (
            "fx_observation_date", "usd_vnd_rate", "fx_age_days", "VND/USD", "algolab_sbv_central_rate"
        ),
    }
    integrated: list[dict[str, Any]] = []
    missing_features = Counter()
    for fuel in selected_fuel_events:
        event_date = datetime.fromisoformat(fuel["effective_at_local"]).date()
        row: dict[str, Any] = {
            "product_id": fuel["product_id"],
            "source_product_name": fuel["source_product_name"],
            "source_record_date": fuel["source_record_date"],
            "effective_at_local": fuel["effective_at_local"],
            "price_value": fuel["price_value"],
            "price_change_value": fuel["price_change_value"],
            "stabilization_fund_subsidy": fuel["stabilization_fund_subsidy"],
            "stabilization_fund_subsidy_amount": fuel["stabilization_fund_subsidy_amount"],
            "stabilization_fund_subsidy_unit": fuel["stabilization_fund_subsidy_unit"],
            "stabilization_fund_source_url": fuel["stabilization_fund_source_url"],
            "unit_code": fuel["unit_code"],
            "target_source_id": fuel["source_id"],
            "target_snapshot_id": fuel["snapshot_id"],
            "schema_version": SCHEMA_VERSION,
        }
        for series_id, (date_field, value_field, age_field, unit, source_id) in series_specs.items():
            source_series = market_by_series.get(series_id, {"rows": [], "dates": []})
            available = source_series["rows"]
            available_dates = source_series["dates"]
            index = bisect.bisect_left(available_dates, event_date.isoformat()) - 1
            prefix = "brent" if series_id == "brent_dated_usd_bbl" else "fx"
            row[f"{prefix}_source_id"] = source_id
            if index < 0:
                row[date_field] = ""
                row[value_field] = ""
                row[age_field] = ""
                row[f"{prefix}_snapshot_id"] = ""
                missing_features[series_id] += 1
            else:
                selected = available[index]
                observed_date = date.fromisoformat(selected["observation_date"])
                row[date_field] = selected["observation_date"]
                row[value_field] = selected["value"]
                row[age_field] = (event_date - observed_date).days
                row[f"{prefix}_snapshot_id"] = selected["snapshot_id"]
            row[f"{value_field}_unit"] = unit
        integrated.append(row)
    return integrated, dict(sorted(missing_features.items()))


def _assess_event_fx_freshness(
    panel_rows: list[dict[str, Any]],
    fx_max_age_days: int,
) -> dict[str, Any]:
    """Evaluate FX freshness for every fuel event in the integrated panel.

    Verifies that every attached FX observation is strictly prior to the fuel
    event date (preventing look-ahead leakage), preserves ``fx_observation_date``,
    ``fx_age_days``, ``fx_source_id``, and ``fx_snapshot_id``, and identifies
    stale event-level FX observations where ``fx_age_days > fx_max_age_days``.
    """
    events_evaluated = 0
    events_without_prior_fx = 0
    fresh_events_count = 0
    stale_events: list[dict[str, Any]] = []
    max_event_fx_age_days: int | None = None

    for row in panel_rows:
        event_date = datetime.fromisoformat(row["effective_at_local"]).date()
        obs_date_str = str(row.get("fx_observation_date") or "").strip()
        if not obs_date_str:
            events_without_prior_fx += 1
            continue
        obs_date = date.fromisoformat(obs_date_str)
        age_days = int(row["fx_age_days"])
        if obs_date >= event_date or age_days < 1:
            raise PipelineError(
                f"look-ahead FX observation detected for fuel event "
                f"({row['product_id']!r}, {row['effective_at_local']!r}): "
                f"fx_observation_date={obs_date_str!r}, fx_age_days={age_days}"
            )
        events_evaluated += 1
        if max_event_fx_age_days is None or age_days > max_event_fx_age_days:
            max_event_fx_age_days = age_days
        if age_days > fx_max_age_days:
            stale_events.append({
                "product_id": row["product_id"],
                "effective_at_local": row["effective_at_local"],
                "fx_observation_date": obs_date_str,
                "fx_age_days": age_days,
                "fx_source_id": row["fx_source_id"],
                "fx_snapshot_id": row["fx_snapshot_id"],
            })
        else:
            fresh_events_count += 1

    stale_events.sort(key=lambda item: (item["effective_at_local"], item["product_id"]))
    return {
        "max_age_days": fx_max_age_days,
        "events_evaluated": events_evaluated,
        "events_without_prior_fx": events_without_prior_fx,
        "fresh_events_count": fresh_events_count,
        "stale_events_count": len(stale_events),
        "max_event_fx_age_days": max_event_fx_age_days,
        "has_stale_events": bool(stale_events),
        "stale_events": stale_events,
    }


def _validate_fx_config(collectors_config: Any) -> tuple[bool, int]:
    """Validate collectors_config.fx and return (fx_optional, fx_max_age_days) with defaults."""
    if not isinstance(collectors_config, dict):
        raise PipelineError(
            f"collectors config must be a mapping, got {type(collectors_config).__name__}"
        )
    if "fx" not in collectors_config or collectors_config.get("fx") is None:
        return False, 7

    fx_config = collectors_config["fx"]
    if not isinstance(fx_config, dict):
        raise PipelineError(
            f"collectors_config.fx must be a mapping, got {type(fx_config).__name__}"
        )

    # Validate 'optional': must be an actual boolean
    if "optional" not in fx_config or fx_config.get("optional") is None:
        fx_optional = False
    else:
        raw_optional = fx_config["optional"]
        if not isinstance(raw_optional, bool):
            raise PipelineError(
                f"collectors_config.fx.optional must be a boolean, got {type(raw_optional).__name__} ({raw_optional!r})"
            )
        fx_optional = raw_optional

    # Validate 'max_age_days': must be a non-negative integer (not bool, float, string or negative)
    if "max_age_days" not in fx_config or fx_config.get("max_age_days") is None:
        fx_max_age_days = 7
    else:
        raw_max_age = fx_config["max_age_days"]
        if isinstance(raw_max_age, bool) or not isinstance(raw_max_age, int) or raw_max_age < 0:
            raise PipelineError(
                f"collectors_config.fx.max_age_days must be a non-negative integer, got {type(raw_max_age).__name__} ({raw_max_age!r})"
            )
        fx_max_age_days = raw_max_age

    return fx_optional, fx_max_age_days


def run_pipeline(
    raw_dir: Path,
    processed_dir: Path,
    log_dir: Path,
    config_path: Path,
    collectors_config_path: Path | None = None,
    current_date: date | None = None,
) -> dict[str, Any]:
    logger = _configure_logger(log_dir / "pipeline.log")
    started_at = datetime.now(UTC).isoformat().replace("+00:00", "Z")
    if current_date is None:
        current_date = datetime.now(LOCAL_TZ).date()
    try:
        config = _load_config(config_path)
        brent_file = raw_dir / BRENT_FILE
        fx_file = raw_dir / FX_FILE
        pvoil_fuel_file = raw_dir / FUEL_FILE
        comeco_fuel_file = raw_dir / COMECO_FUEL_FILE
        files = [brent_file, fx_file, pvoil_fuel_file, comeco_fuel_file]
        if collectors_config_path is None:
            collectors_config_path = _repo_root() / "configs" / "collectors.yaml"
        elif not collectors_config_path.is_file():
            raise PipelineError(f"collectors config file not found: {collectors_config_path}")
        collectors_config: dict[str, Any] = {}
        if collectors_config_path.is_file():
            with collectors_config_path.open(encoding="utf-8") as stream:
                collectors_config = yaml.safe_load(stream) or {}
        fx_optional, fx_max_age_days = _validate_fx_config(collectors_config)
        required_files = [brent_file]
        if not fx_optional:
            required_files.append(fx_file)
        missing_files = [path.name for path in required_files if not path.is_file()]
        if not pvoil_fuel_file.is_file() and not comeco_fuel_file.is_file():
            missing_files.append(FUEL_FILE)
        if missing_files:
            raise PipelineError(f"missing required raw source files: {missing_files}")

        annotation_path = raw_dir.parent / "manual" / "stabilization_fund_annotations.csv"
        file_hashes = {path.name: _sha256(path) for path in files if path.is_file()}
        if annotation_path.is_file():
            file_hashes["manual/stabilization_fund_annotations.csv"] = _sha256(annotation_path)
        pipeline_hash = _sha256(Path(__file__))
        run_seed = json.dumps({
            "schema_version": SCHEMA_VERSION,
            "pipeline_version": PIPELINE_VERSION,
            "pipeline_sha256": pipeline_hash,
            "config": config,
            "collectors_config": collectors_config,
            "current_date": current_date.isoformat(),
            "files": file_hashes,
        }, sort_keys=True, separators=(",", ":"))
        run_id = hashlib.sha256(run_seed.encode("utf-8")).hexdigest()[:20]
        logger.info("run_id=%s start schema=%s", run_id, SCHEMA_VERSION)

        brent, brent_q, brent_quality = _parse_market(
            brent_file, "eia_fred", "brent_dated_usd_bbl", "price_usd_per_barrel",
            "unit", "USD/bbl", "Dollars per Barrel", "observation_status",
            file_hashes[brent_file.name], EXPECTED_HEADERS[BRENT_FILE],
        )
        fx: list[dict[str, Any]] = []
        fx_q: list[dict[str, Any]] = []
        fx_is_stale = False
        fx_age_days: int | None = None
        fx_latest_date: date | None = None
        fx_condition: str = "missing"
        if fx_file.is_file():
            fx, fx_q, fx_quality = _parse_market(
                fx_file, "algolab_sbv_central_rate", "usd_vnd_sbv_reference",
                "rate_vnd_per_usd", "unit", "VND/USD", "VND per 1 USD", None,
                file_hashes[fx_file.name], EXPECTED_HEADERS[FX_FILE],
            )
            if not fx:
                if fx_quality["rows_read"] == 0:
                    fx_condition = "empty"
                    fx_quality["status"] = "optional_source_empty"
                    if not fx_optional:
                        raise PipelineError("required FX source is empty; no data rows found")
                else:
                    fx_condition = "unusable"
                    fx_quality.pop("status", None)
                    if not fx_optional:
                        raise PipelineError(
                            "required FX source is unusable: source contains rows but produces zero valid canonical observations"
                        )
                fx_quality["condition"] = fx_condition
                fx_quality["latest_observation_date"] = None
                fx_quality["age_days"] = None
                fx_quality["max_age_days"] = fx_max_age_days
            else:
                fx_dates = [date.fromisoformat(row["observation_date"]) for row in fx]
                fx_latest_date = max(fx_dates)
                fx_age_days = (current_date - fx_latest_date).days
                if fx_latest_date > current_date:
                    raise PipelineError(
                        f"FX observation date is in the future: latest observation {fx_latest_date.isoformat()} "
                        f"is after current date {current_date.isoformat()}"
                    )
                fx_quality["latest_observation_date"] = fx_latest_date.isoformat()
                fx_quality["age_days"] = fx_age_days
                fx_quality["max_age_days"] = fx_max_age_days
                if fx_age_days > fx_max_age_days:
                    fx_is_stale = True
                    fx_condition = "stale"
                    fx_quality["status"] = "optional_source_stale"
                    fx_quality["condition"] = "stale"
                    if not fx_optional:
                        raise PipelineError(
                            f"required FX source is stale: latest observation {fx_latest_date.isoformat()} "
                            f"is {fx_age_days} days old (max_age_days={fx_max_age_days})"
                        )
                else:
                    fx_condition = "validated"
                    fx_quality["status"] = "validated"
                    fx_quality["condition"] = "validated"
        else:
            fx_condition = "missing"
            fx_quality = {
                "source_file": FX_FILE,
                "rows_read": 0,
                "rows_canonical": 0,
                "status": "optional_source_missing",
                "condition": "missing",
                "first_observation_date": None,
                "last_observation_date": None,
                "latest_observation_date": None,
                "age_days": None,
                "max_age_days": fx_max_age_days,
                "exact_duplicates_collapsed": 0,
                "missing_values": 0,
                "quarantined_rows": 0,
            }

        fuel_files_present = [f for f in (pvoil_fuel_file, comeco_fuel_file) if f.is_file()]
        fuel_all: list[dict[str, Any]] = []
        fuel_q_all: list[dict[str, Any]] = []
        fuel_qualities: list[dict[str, Any]] = []
        fuel_manifest_specs: list[tuple[Path, str, str, str]] = []

        for f_path in fuel_files_present:
            f_rows, f_quarantine, f_qual = _parse_fuel(
                f_path, file_hashes[f_path.name], EXPECTED_HEADERS[f_path.name]
            )
            row_sources = {r["source_id"] for r in f_rows}
            for q_item in f_quarantine:
                q_raw = json.loads(q_item["raw_row_json"])
                q_url = str(q_raw.get("source_url", "")).lower()
                if "comeco.vn" in q_url:
                    row_sources.add("comeco")
                elif "pvoil" in q_url:
                    row_sources.add("pvoil")
            if len(row_sources) > 1:
                raise PipelineError(
                    f"{f_path.name}: mixed domestic fuel sources {sorted(row_sources)} in a single raw file; "
                    f"segregate PVOIL into {FUEL_FILE!r} and COMECO into {COMECO_FUEL_FILE!r} to preserve snapshot provenance"
                )
            if f_path.name == COMECO_FUEL_FILE:
                if row_sources and row_sources != {"comeco"}:
                    raise PipelineError(
                        f"{f_path.name}: expected 'comeco' observations, got {sorted(row_sources)}"
                    )
                file_source_id, file_publisher = "comeco", "COMECO"
            else:
                if row_sources == {"comeco"}:
                    file_source_id, file_publisher = "comeco", "COMECO"
                else:
                    file_source_id, file_publisher = "pvoil", "PVOIL"

            fuel_all.extend(f_rows)
            fuel_q_all.extend(f_quarantine)
            fuel_qualities.append(f_qual)
            fuel_manifest_specs.append(
                (f_path, file_source_id, file_publisher, f_qual["schema_fingerprint_sha256"])
            )

        if len(fuel_files_present) == 1:
            fuel = fuel_all
            fuel_q = fuel_q_all
            fuel_quality = fuel_qualities[0]
        else:
            fuel, cross_q, cross_dups, cross_conflicts = _reconcile_cross_source_fuel(
                fuel_all, COMECO_FUEL_FILE
            )
            fuel_q = fuel_q_all + cross_q
            fuel_quality = {
                "source_file": ", ".join(f.name for f in fuel_files_present),
                "source_files": [f.name for f in fuel_files_present],
                "rows_read": sum(q["rows_read"] for q in fuel_qualities),
                "rows_canonical": len(fuel),
                "exact_duplicates_collapsed": sum(
                    q["exact_duplicates_collapsed"] for q in fuel_qualities
                ),
                "cross_source_duplicates_collapsed": (
                    sum(q["cross_source_duplicates_collapsed"] for q in fuel_qualities) + cross_dups
                ),
                "cross_source_price_conflicts": (
                    sum(q["cross_source_price_conflicts"] for q in fuel_qualities) + cross_conflicts
                ),
                "missing_values": sum(q["missing_values"] for q in fuel_qualities),
                "quarantined_rows": len(fuel_q),
                "zero_prices_quarantined": sum(q["zero_prices_quarantined"] for q in fuel_qualities),
                "missing_price_change_values": sum(q["missing_price_change_values"] for q in fuel_qualities),
                "effective_24_00_source_rows": sum(q["effective_24_00_source_rows"] for q in fuel_qualities),
                "effective_24_00_normalized": sum(q["effective_24_00_normalized"] for q in fuel_qualities),
                "products": {
                    pid: {
                        "source_rows": sum(
                            q["products"].get(pid, {}).get("source_rows", 0) for q in fuel_qualities
                        ),
                        "canonical_rows": sum(row["product_id"] == pid for row in fuel),
                        "quarantined_rows": (
                            sum(q["products"].get(pid, {}).get("quarantined_rows", 0) for q in fuel_qualities)
                            + sum(json.loads(qr["raw_row_json"]).get("product_id") == pid for qr in cross_q)
                        ),
                    }
                    for pid in sorted({p for q in fuel_qualities for p in q["products"]})
                },
                "schema_fingerprint_sha256": fuel_qualities[0]["schema_fingerprint_sha256"],
            }

        quarantined_fuel_keys: set[tuple[str, str]] = set()
        for q_row in fuel_q:
            try:
                q_raw = json.loads(q_row["raw_row_json"])
            except (KeyError, TypeError, json.JSONDecodeError):
                continue
            if q_raw.get("product_id") and q_raw.get("source_record_date"):
                quarantined_fuel_keys.add(
                    (str(q_raw["product_id"]), str(q_raw["source_record_date"]))
                )
        fund_annotations_applied = _apply_fund_annotations(
            fuel, annotation_path, quarantined_keys=quarantined_fuel_keys
        )

        # Preserve valid historical FX observations (Last Known Good) even when stale,
        # retaining their original observation_date/snapshot_id and explicit stale warnings.
        # Never silently drop the entire USD/VND series from published datasets.
        market_input = brent + fx
        market_rows, market_duplicates = _dedupe_or_fail(
            market_input,
            ("series_id", "observation_date", "source_id", "snapshot_id"),
            "market_observation",
        )
        fuel, fuel_duplicates = _dedupe_or_fail(
            fuel,
            ("product_id", "effective_at_local", "source_id", "snapshot_id"),
            "fuel_price_observation",
        )
        panel_rows, missing_prior_market = _integrate_fuel_market(fuel, market_rows)
        _validate_integrated_outputs(fuel, market_rows, panel_rows, not fx_optional)
        event_fx_freshness = _assess_event_fx_freshness(panel_rows, fx_max_age_days)
        fx_quality["event_freshness"] = event_fx_freshness
        fx_quality["stale_fx_events_count"] = event_fx_freshness["stale_events_count"]
        fx_quality["max_event_fx_age_days"] = event_fx_freshness["max_event_fx_age_days"]
        all_quarantine = brent_q + fx_q + fuel_q

        # Load source row counts and schema fingerprints for a complete provenance manifest.
        manifests = []
        manifest_specs = [(brent_file, "eia_fred", "EIA, distributed by FRED", brent_quality["schema_fingerprint_sha256"])]
        if fx_file.is_file():
            manifest_specs.append((fx_file, "algolab_sbv_central_rate", "Algolab provider declaration; upstream SBV", fx_quality["schema_fingerprint_sha256"]))
        manifest_specs.extend(fuel_manifest_specs)
        for path, source_id, publisher, fingerprint in manifest_specs:
            manifests.append(_manifest_entry(path, source_id, publisher, fingerprint))
        if annotation_path.is_file():
            with annotation_path.open("r", encoding="utf-8-sig", newline="") as stream:
                annotation_count = sum(1 for _ in csv.DictReader(stream))
            manifests.append({
                "snapshot_id": file_hashes["manual/stabilization_fund_annotations.csv"],
                "source_id": "moit_manual_annotations",
                "source_url": "https://moit.gov.vn/",
                "publisher_or_attribution": "Ministry of Industry and Trade; manually transcribed adjustment notices",
                "license_reuse_terms": "official-source attribution required",
                "retrieved_at_utc": started_at,
                "raw_filename": "manual/stabilization_fund_annotations.csv",
                "sha256": file_hashes["manual/stabilization_fund_annotations.csv"],
                "row_count": annotation_count,
                "schema_fingerprint_sha256": hashlib.sha256(
                    b"product_id,source_record_date,amount,unit,source_url"
                ).hexdigest(),
            })

        quality = {
            "run_id": run_id,
            "schema_version": SCHEMA_VERSION,
            "pipeline_version": PIPELINE_VERSION,
            "pipeline_sha256": pipeline_hash,
            "started_at_utc": started_at,
            "completed_at_utc": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
            "source_checks": {
                "brent": brent_quality,
                "usd_vnd": fx_quality,
                "fuel_prices": fuel_quality,
            },
            "integrated": {
                "market_observation_rows": len(market_rows),
                "fuel_price_observation_rows": len(fuel),
                "fuel_market_panel_rows": len(panel_rows),
                "stabilization_fund_annotations_applied": fund_annotations_applied,
                "fuel_events_without_prior_market_observation": missing_prior_market,
                "fx_event_freshness": event_fx_freshness,
                "exact_duplicate_keys_collapsed": (
                    brent_quality["exact_duplicates_collapsed"]
                    + fx_quality["exact_duplicates_collapsed"]
                    + fuel_quality["exact_duplicates_collapsed"]
                    + market_duplicates
                    + fuel_duplicates
                ),
                "quarantined_rows": len(all_quarantine),
                "quarantine_reason_counts": dict(sorted(Counter(
                    row["reason_code"] for row in all_quarantine
                ).items())),
                "market_coverage_by_series": {
                    series: {
                        "first": min(row["observation_date"] for row in market_rows if row["series_id"] == series),
                        "last": max(row["observation_date"] for row in market_rows if row["series_id"] == series),
                        "rows": sum(row["series_id"] == series for row in market_rows),
                    }
                    for series in sorted({row["series_id"] for row in market_rows})
                },
            },
            "publication_status": _determine_publication_status(
                fx_optional=fx_optional,
                fx_condition=fx_condition,
                has_quarantine=bool(all_quarantine),
            ),
            "optional_sources_missing": (
                [FX_FILE] if fx_optional and fx_condition == "missing" else []
            ),
            "optional_sources_empty": (
                [FX_FILE] if fx_optional and fx_condition == "empty" else []
            ),
            "optional_sources_unusable": (
                [FX_FILE] if fx_optional and fx_condition == "unusable" else []
            ),
            "optional_sources_stale": (
                [FX_FILE] if fx_optional and fx_condition == "stale" else []
            ),
            "sources": manifests,
        }

        processed_dir.mkdir(parents=True, exist_ok=True)
        runs_dir = processed_dir / "runs"
        runs_dir.mkdir(parents=True, exist_ok=True)
        run_dir = runs_dir / run_id
        staging_dir = Path(tempfile.mkdtemp(prefix=f".{run_id}.", dir=runs_dir))
        try:
            _write_csv(staging_dir / "market_observation.csv", market_rows, [
                "series_id", "observation_date", "value", "unit_code", "observation_status",
                "source_id", "snapshot_id", "source_value", "source_url", "retrieved_at_utc",
                "schema_version",
            ])
            _write_csv(staging_dir / "fuel_price_observation.csv", fuel, [
                "product_id", "source_product_name", "source_record_date", "effective_at_local",
                "effective_time_24_00_normalized", "price_value", "unit_code",
                "price_change_value", "stabilization_fund_subsidy", "tax_included",
                "stabilization_fund_subsidy_amount", "stabilization_fund_subsidy_unit",
                "stabilization_fund_source_url",
                "source_id", "snapshot_id", "source_url",
                "retrieved_at_utc", "schema_version",
            ])
            _write_csv(staging_dir / "fuel_market_panel.csv", panel_rows, [
                "product_id", "source_product_name", "source_record_date", "effective_at_local",
                "price_value", "price_change_value", "stabilization_fund_subsidy",
                "stabilization_fund_subsidy_amount", "stabilization_fund_subsidy_unit",
                "stabilization_fund_source_url",
                "unit_code", "target_source_id",
                "target_snapshot_id", "brent_source_id", "brent_snapshot_id",
                "brent_observation_date", "brent_usd_per_barrel", "brent_age_days",
                "brent_usd_per_barrel_unit", "fx_source_id", "fx_snapshot_id",
                "fx_observation_date", "usd_vnd_rate", "fx_age_days", "usd_vnd_rate_unit",
                "schema_version",
            ], lineterminator="\n")
            _save_quarantine(staging_dir / "quarantine.csv", all_quarantine)

            csv_outputs = [
                ("market_observation.csv", len(market_rows)),
                ("fuel_price_observation.csv", len(fuel)),
                ("fuel_market_panel.csv", len(panel_rows)),
                ("quarantine.csv", len(all_quarantine)),
            ]
            output_manifest = {
                filename: {"rows": row_count, "sha256": _sha256(staging_dir / filename)}
                for filename, row_count in csv_outputs
            }
            quality["outputs"] = output_manifest
            _json_write(staging_dir / "quality_report.json", quality)
            _json_write(staging_dir / "manifest.json", {
                "run_id": run_id,
                "schema_version": SCHEMA_VERSION,
                "pipeline_version": PIPELINE_VERSION,
                "pipeline_sha256": pipeline_hash,
                "sources": manifests,
                "outputs": output_manifest,
            })

            if run_dir.exists():
                for filename, expected in output_manifest.items():
                    existing = run_dir / filename
                    if not existing.is_file() or _sha256(existing) != expected["sha256"]:
                        raise PipelineError(
                            f"existing run {run_id} is not reproducible: output mismatch in {filename}"
                        )
                shutil.rmtree(staging_dir)
            else:
                os.replace(staging_dir, run_dir)
        except Exception:
            shutil.rmtree(staging_dir, ignore_errors=True)
            raise

        _atomic_json(processed_dir / "current.json", {
            "run_id": run_id,
            "path": f"runs/{run_id}",
            "schema_version": SCHEMA_VERSION,
            "published_at_utc": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        })
        logger.info(
            "run_id=%s published market_rows=%d fuel_rows=%d quarantined=%d",
            run_id, len(market_rows), len(fuel), len(all_quarantine),
        )
        return quality
    except Exception as exc:
        logger.exception("pipeline failed: %s", exc)
        raise


def main() -> int:
    parser = argparse.ArgumentParser(description="Build canonical PetroTwin datasets from raw CSV snapshots")
    parser.add_argument("--raw-dir", type=Path, default=Path("data/raw"))
    parser.add_argument("--processed-dir", type=Path, default=Path("data/processed"))
    parser.add_argument("--log-dir", type=Path, default=Path("data/interim/logs"))
    parser.add_argument("--config", type=Path, default=Path("configs/default.yaml"))
    parser.add_argument("--collectors-config", type=Path, default=None)
    parser.add_argument("--current-date", type=date.fromisoformat, default=None,
                        help="Optional reference date for freshness check (YYYY-MM-DD)")
    args = parser.parse_args()
    try:
        result = run_pipeline(
            args.raw_dir, args.processed_dir, args.log_dir, args.config,
            args.collectors_config, current_date=args.current_date,
        )
    except PipelineError:
        return 2
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
