"""Deterministic, read-only ingestion for the CP5 raw one-minute dataset."""

from __future__ import annotations

import csv
import gzip
import hashlib
import json
import math
import re
from collections import Counter, defaultdict
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from .calendar import NSE_HOLIDAYS

INGEST_VERSION = "cp5-raw-ingest-v1"
SCHEMA_VERSION = "nse-ohlcv-1m-v1"
TIMEZONE = "Asia/Kolkata"
ZONE = ZoneInfo(TIMEZONE)
EXPECTED_COLUMNS = ("symbol", "date", "time", "open", "high", "low", "close", "volume")
SESSION_START = time(9, 16)
SESSION_END = time(15, 30)
SYMBOL_RE = re.compile(r"^[A-Z][A-Z0-9&._-]*$")
SPECIAL_SESSION_DATES = {
    date(2021, 8, 7), date(2022, 4, 9), date(2022, 4, 30), date(2023, 11, 12),
    date(2024, 1, 20), date(2024, 3, 2), date(2024, 5, 18), date(2025, 2, 1), date(2026, 2, 1),
    date(2021, 11, 4), date(2022, 10, 24), date(2024, 11, 1), date(2025, 10, 21),
}


def canonical_json(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _number(value: str, field: str) -> float:
    if value is None or not value.strip():
        raise ValueError(f"{field}:NULL")
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"{field}:NONFINITE")
    return number


def _timestamp(row: dict[str, str]) -> datetime:
    parsed = datetime.strptime(f"{row['date']} {row['time']}", "%Y-%m-%d %H:%M:%S")
    return parsed.replace(tzinfo=ZONE)


def _session_class(stamp: datetime) -> str:
    if stamp.date() in SPECIAL_SESSION_DATES:
        return "SPECIAL_SESSION"
    if stamp.weekday() >= 5:
        return "WEEKEND"
    if stamp.time() < SESSION_START or stamp.time() > SESSION_END:
        return "OUTSIDE_REGULAR_SESSION"
    if stamp.date() in NSE_HOLIDAYS:
        return "KNOWN_2026_HOLIDAY"
    return "REGULAR_SESSION_CANDIDATE"


def _raw_row_key(row: dict[str, str]) -> tuple[str, ...]:
    return tuple(row.get(column, "") for column in EXPECTED_COLUMNS)


def _write_jsonl_gz(path: Path, records: list[dict[str, Any]]) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("wb") as raw:
        with gzip.GzipFile(fileobj=raw, mode="wb", filename="", mtime=0) as zipped:
            for record in records:
                zipped.write(canonical_json(record) + b"\n")
    return path.stat().st_size


def _validate_file(path: Path, symbol: str) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    stats: dict[str, Any] = {
        "source_filename": path.name,
        "symbol": symbol,
        "bytes": path.stat().st_size,
        "encoding": "utf-8-sig",
        "header": None,
        "schema_ok": False,
        "raw_rows": 0,
        "parseable_timestamps": 0,
        "invalid_rows": 0,
        "malformed_rows": 0,
        "error_categories": Counter(),
        "duplicate_rows": 0,
        "duplicate_timestamp_rows": 0,
        "duplicate_timestamp_groups": 0,
        "date_set": set(),
        "timestamps": [],
        "first_timestamp": None,
        "latest_timestamp": None,
        "daily_first_open": {},
        "daily_last_close": {},
    }
    parsed_rows: list[tuple[datetime, dict[str, Any], tuple[str, ...]]] = []
    timestamps: Counter[datetime] = Counter()
    row_keys: Counter[tuple[str, ...]] = Counter()
    previous: datetime | None = None
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        stats["header"] = reader.fieldnames
        stats["schema_ok"] = tuple(reader.fieldnames or ()) == EXPECTED_COLUMNS
        if not stats["schema_ok"]:
            stats["invalid_rows"] = 1
            stats["error_categories"]["UNEXPECTED_HEADER"] += 1
            stats["normalized_rows"] = 0
            return _finalize_stats(stats), []
        for row in reader:
            stats["raw_rows"] += 1
            if row is None or None in row or any(row.get(c) is None for c in EXPECTED_COLUMNS):
                stats["invalid_rows"] += 1
                stats["malformed_rows"] += 1
                stats["error_categories"]["MALFORMED_ROW"] += 1
                continue
            row_key = _raw_row_key(row)
            row_keys[row_key] += 1
            try:
                stamp = _timestamp(row)
                stats["parseable_timestamps"] += 1
                timestamps[stamp] += 1
                if previous is not None and stamp < previous:
                    stats["error_categories"]["TIMESTAMP_OUT_OF_ORDER"] += 1
                previous = stamp
                values = {field: _number(row[field], field) for field in ("open", "high", "low", "close", "volume")}
                errors: list[str] = []
                if values["open"] <= 0 or values["high"] <= 0 or values["low"] <= 0 or values["close"] <= 0:
                    errors.append("NONPOSITIVE_PRICE")
                if values["high"] < values["low"]:
                    errors.append("HIGH_BELOW_LOW")
                if not values["low"] <= values["open"] <= values["high"]:
                    errors.append("OPEN_OUTSIDE_RANGE")
                if not values["low"] <= values["close"] <= values["high"]:
                    errors.append("CLOSE_OUTSIDE_RANGE")
                if values["volume"] < 0:
                    errors.append("NEGATIVE_VOLUME")
                if row["symbol"] != symbol or not SYMBOL_RE.fullmatch(row["symbol"]):
                    errors.append("SYMBOL_IDENTITY")
                if errors:
                    stats["invalid_rows"] += 1
                    for error in errors:
                        stats["error_categories"][error] += 1
                    continue
                record = {
                    "symbol": symbol,
                    "timestamp": stamp.isoformat(),
                    "date": stamp.date().isoformat(),
                    "time": stamp.time().isoformat(),
                    "open": values["open"],
                    "high": values["high"],
                    "low": values["low"],
                    "close": values["close"],
                    "volume": values["volume"],
                    "session_class": _session_class(stamp),
                }
                parsed_rows.append((stamp, record, row_key))
                stats["date_set"].add(stamp.date())
                stats["timestamps"].append(stamp)
                stats["daily_first_open"].setdefault(stamp.date(), values["open"])
                stats["daily_last_close"][stamp.date()] = values["close"]
            except (TypeError, ValueError, OverflowError) as exc:
                stats["invalid_rows"] += 1
                category = str(exc).split(":", 1)[-1] if ":" in str(exc) else "INVALID_VALUE"
                stats["error_categories"][category] += 1

    duplicate_timestamps = {stamp for stamp, count in timestamps.items() if count > 1}
    stats["duplicate_timestamp_groups"] = len(duplicate_timestamps)
    stats["duplicate_timestamp_rows"] = sum(timestamps[stamp] - 1 for stamp in duplicate_timestamps)
    stats["duplicate_rows"] = sum(count - 1 for count in row_keys.values() if count > 1)
    if duplicate_timestamps:
        stats["error_categories"]["DUPLICATE_TIMESTAMP"] += stats["duplicate_timestamp_rows"]
    clean = [(stamp, record) for stamp, record, _ in parsed_rows if stamp not in duplicate_timestamps]
    clean.sort(key=lambda item: item[0])
    stats["normalized_rows"] = len(clean)
    if clean:
        stats["first_timestamp"] = clean[0][0].isoformat()
        stats["latest_timestamp"] = clean[-1][0].isoformat()
    stats["timestamps"] = [stamp for stamp, _ in clean]
    stats["date_set"] = {stamp.date() for stamp, _ in clean}
    stats["daily_first_open"] = {}
    stats["daily_last_close"] = {}
    for stamp, record in clean:
        stats["daily_first_open"].setdefault(stamp.date(), record["open"])
        stats["daily_last_close"][stamp.date()] = record["close"]
    return _finalize_stats(stats), [record for _, record in clean]


def _finalize_stats(stats: dict[str, Any]) -> dict[str, Any]:
    stats["error_categories"] = dict(sorted(stats["error_categories"].items()))
    stats["date_set"] = sorted(d.isoformat() for d in stats["date_set"])
    stats["timestamps"] = sorted(stamp.isoformat() for stamp in stats["timestamps"])
    stats["daily_first_open"] = {d.isoformat(): v for d, v in sorted(stats["daily_first_open"].items())}
    stats["daily_last_close"] = {d.isoformat(): v for d, v in sorted(stats["daily_last_close"].items())}
    return stats


def _intrasession_gaps(timestamps: list[str]) -> int:
    parsed = [datetime.fromisoformat(value) for value in timestamps]
    gaps = 0
    for previous, current in zip(parsed, parsed[1:]):
        if previous.date() != current.date():
            continue
        if previous.time() < SESSION_START or current.time() > SESSION_END:
            continue
        delta = int((current - previous).total_seconds() // 60) - 1
        if delta > 0:
            gaps += delta
    return gaps


def _corporate_action_flags(per_symbol: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    flags: list[dict[str, Any]] = []
    for symbol, stats in per_symbol.items():
        dates = sorted(stats["daily_first_open"])
        for previous_date, current_date in zip(dates, dates[1:]):
            previous_close = stats["daily_last_close"][previous_date]
            current_open = stats["daily_first_open"][current_date]
            if previous_close <= 0:
                continue
            change = current_open / previous_close - 1.0
            if abs(change) >= 0.20:
                flags.append({
                    "symbol": symbol,
                    "previous_date": previous_date,
                    "current_date": current_date,
                    "previous_close": previous_close,
                    "current_open": current_open,
                    "overnight_change_pct": round(change * 100, 4),
                    "classification": "CANDIDATE_CORPORATE_ACTION_OR_BAD_DATA",
                })
    return flags


def verify_transfer_manifest(raw_dir: Path, transfer_manifest: Path) -> list[dict[str, Any]]:
    expected = json.loads(transfer_manifest.read_text(encoding="utf-8"))["files"]
    results = []
    for item in expected:
        path = raw_dir / Path(item["local_path"]).name
        actual_hash = sha256_file(path)
        actual_bytes = path.stat().st_size
        results.append({
            "source_path": item["source_path"],
            "local_path": str(path),
            "symbol": path.stem,
            "bytes": actual_bytes,
            "expected_bytes": item["bytes"],
            "sha256": actual_hash,
            "expected_sha256": item["sha256"],
            "verified": actual_hash == item["sha256"] and actual_bytes == item["bytes"],
        })
    if not all(item["verified"] for item in results):
        raise ValueError("raw transfer hash or byte-size verification failed")
    return results


def ingest(raw_dir: Path, output_dir: Path, transfer_manifest: Path | None = None) -> tuple[dict[str, Any], dict[str, Any]]:
    raw_dir = Path(raw_dir)
    output_dir = Path(output_dir)
    files = sorted(raw_dir.glob("*.csv"))
    if not files:
        raise ValueError("no raw CSV files found")
    transfer_results = verify_transfer_manifest(raw_dir, transfer_manifest) if transfer_manifest else []
    per_symbol: dict[str, dict[str, Any]] = {}
    raw_hashes: dict[str, str] = {}
    normalized_sizes: dict[str, int] = {}
    for path in files:
        symbol = path.stem.upper()
        raw_hashes[path.name] = sha256_file(path)
        stats, records = _validate_file(path, symbol)
        per_symbol[symbol] = stats
        normalized_sizes[symbol] = _write_jsonl_gz(output_dir / f"{symbol}.jsonl.gz", records)

    all_dates = {d for stats in per_symbol.values() for d in stats["date_set"]}
    date_values = sorted(date.fromisoformat(d) for d in all_dates)
    union_dates = set(date_values)
    missing_by_symbol = {
        symbol: sorted(union_dates - {date.fromisoformat(d) for d in stats["date_set"]})
        for symbol, stats in per_symbol.items()
    }
    exchange_wide_candidates: list[str] = []
    if date_values:
        cursor = date_values[0]
        while cursor <= date_values[-1]:
            if cursor.weekday() < 5 and cursor not in union_dates:
                exchange_wide_candidates.append(cursor.isoformat())
            cursor += timedelta(days=1)
    total_rows = sum(stats["raw_rows"] for stats in per_symbol.values())
    invalid_rows = sum(stats["invalid_rows"] for stats in per_symbol.values())
    duplicate_rows = sum(stats["duplicate_rows"] for stats in per_symbol.values())
    duplicate_timestamps = sum(stats["duplicate_timestamp_rows"] for stats in per_symbol.values())
    intraday_gaps = sum(_intrasession_gaps(stats["timestamps"]) for stats in per_symbol.values())
    corporate_flags = _corporate_action_flags(per_symbol)
    normalized_total = sum(normalized_sizes.values())
    identity_payload = {
        "ingest_version": INGEST_VERSION,
        "schema_version": SCHEMA_VERSION,
        "timezone": TIMEZONE,
        "session": {"start": SESSION_START.isoformat(), "end": SESSION_END.isoformat(), "bar_semantics": "end-labelled-source-timestamp"},
        "duplicate_policy": "exclude-all-rows-at-duplicated-timestamps",
        "invalid_policy": "exclude-invalid-rows-without-repair",
        "normalization_format": "jsonl.gz",
        "raw_sha256": raw_hashes,
        "symbols": sorted(per_symbol),
    }
    dataset_hash = hashlib.sha256(canonical_json(identity_payload)).hexdigest()
    manifest = {
        **identity_payload,
        "dataset_manifest_hash": dataset_hash,
        "raw_files": transfer_results or [
            {"source_path": str(path), "local_path": str(path), "symbol": path.stem, "bytes": path.stat().st_size, "sha256": raw_hashes[path.name], "verified": True}
            for path in files
        ],
        "raw_total_bytes": sum(path.stat().st_size for path in files),
        "raw_total_rows": total_rows,
        "normalized_total_bytes": normalized_total,
        "normalized_rows": sum(stats["normalized_rows"] for stats in per_symbol.values()),
        "per_symbol": {symbol: {k: v for k, v in stats.items() if k not in {"timestamps", "date_set", "daily_first_open", "daily_last_close"}} for symbol, stats in sorted(per_symbol.items())},
    }
    report = {
        "dataset_manifest_hash": dataset_hash,
        "raw_symbol_count": len(per_symbol),
        "raw_symbols": sorted(per_symbol),
        "raw_date_range": [date_values[0].isoformat(), date_values[-1].isoformat()] if date_values else [],
        "raw_total_bytes": manifest["raw_total_bytes"],
        "raw_total_rows": total_rows,
        "raw_sha256_all_verified": all(item["verified"] for item in transfer_results) if transfer_results else True,
        "timestamp_timezone": TIMEZONE,
        "expected_session": "09:16:00..15:30:00 IST inclusive; source timestamps treated as completed/end-labelled 1-minute bars",
        "duplicate_rows": duplicate_rows,
        "duplicate_timestamps": duplicate_timestamps,
        "intrasession_missing_minutes": intraday_gaps,
        "missing_dates_by_symbol": {symbol: [d.isoformat() for d in dates] for symbol, dates in sorted(missing_by_symbol.items())},
        "exchange_wide_weekday_closure_candidates": exchange_wide_candidates,
        "ohlc_invariant_violations": sum(sum(value for key, value in stats["error_categories"].items() if key in {"NONPOSITIVE_PRICE", "HIGH_BELOW_LOW", "OPEN_OUTSIDE_RANGE", "CLOSE_OUTSIDE_RANGE"}) for stats in per_symbol.values()),
        "null_or_invalid_rows": invalid_rows,
        "error_categories": {symbol: stats["error_categories"] for symbol, stats in sorted(per_symbol.items())},
        "corporate_action_flags": corporate_flags,
        "normalized_format": "JSONL.GZ",
        "normalized_total_bytes": normalized_total,
        "normalized_rows": manifest["normalized_rows"],
        "raw_immutable_policy": "read-only inputs; no repair or forward fill",
    }
    return manifest, report


def write_outputs(manifest: dict[str, Any], report: dict[str, Any], manifest_path: Path, report_path: Path) -> None:
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.write_bytes(canonical_json(manifest) + b"\n")
    report_path.write_bytes(canonical_json(report) + b"\n")
