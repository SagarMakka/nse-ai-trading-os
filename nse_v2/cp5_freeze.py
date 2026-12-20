"""CP5 scientific-freeze audits and deterministic Parquet conversion."""

from __future__ import annotations

import csv
import gzip
import hashlib
import json
import math
from collections import Counter, defaultdict
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pyarrow as pa
import pyarrow.parquet as pq

from .data_foundation import (
    EXPECTED_COLUMNS,
    INGEST_VERSION,
    SESSION_END,
    SESSION_START,
    TIMEZONE,
    canonical_json,
    ingest,
    sha256_file,
    verify_transfer_manifest,
)

FREEZE_VERSION = "cp5-scientific-freeze-v2"
KNOWN_CLOSURES = {
    date(2024, 1, 22): "Ram Mandir inauguration closure",
    date(2024, 5, 20): "Lok Sabha election closure",
    date(2024, 11, 20): "Maharashtra assembly election closure",
    date(2026, 1, 15): "Maharashtra municipal election closure",
    date(2026, 7, 1): "Maharashtra local election closure",
}
SPECIAL_SESSIONS = {
    date(2021, 8, 7): "NSE capital-market mock trading",
    date(2022, 4, 9): "NSE mock trading / source special session",
    date(2022, 4, 30): "NSE capital-market mock trading",
    date(2023, 11, 12): "Diwali Laxmi Pujan Muhurat",
    date(2024, 1, 20): "NSE equity live DR-site session",
    date(2024, 3, 2): "NSE equity live DR-site session",
    date(2024, 5, 18): "NSE equity live DR-site session",
    date(2025, 2, 1): "Union Budget live trading session",
    date(2026, 2, 1): "Union Budget live trading session",
    date(2021, 11, 4): "Diwali Laxmi Pujan Muhurat",
    date(2022, 10, 24): "Diwali Laxmi Pujan Muhurat",
    date(2024, 11, 1): "Diwali Laxmi Pujan Muhurat",
    date(2025, 10, 21): "Diwali Laxmi Pujan Muhurat",
}


def _dates(*values: str) -> set[date]:
    return {date.fromisoformat(value) for value in values}


OFFICIAL_HOLIDAYS = _dates(
    # 2021 capital-market holidays
    "2021-01-26", "2021-03-11", "2021-03-29", "2021-04-02", "2021-04-14", "2021-04-21",
    "2021-05-13", "2021-07-21", "2021-08-19", "2021-09-10", "2021-10-15", "2021-11-04", "2021-11-05", "2021-11-19",
    # 2022
    "2022-01-26", "2022-03-01", "2022-03-18", "2022-04-14", "2022-04-15", "2022-05-03", "2022-08-09", "2022-08-15",
    "2022-08-31", "2022-10-05", "2022-10-24", "2022-10-26", "2022-11-08",
    # 2023
    "2023-01-26", "2023-03-07", "2023-03-22", "2023-03-30", "2023-04-04", "2023-04-07", "2023-04-14", "2023-05-01",
    "2023-05-05", "2023-06-29", "2023-08-15", "2023-09-19", "2023-09-28", "2023-10-02", "2023-10-24", "2023-11-14",
    "2023-11-27", "2023-12-25",
    # 2024
    "2024-01-26", "2024-03-08", "2024-03-25", "2024-03-29", "2024-04-11", "2024-04-17", "2024-05-01", "2024-06-17",
    "2024-07-17", "2024-08-15", "2024-10-02", "2024-11-01", "2024-11-15", "2024-12-25",
    # 2025
    "2025-02-26", "2025-03-14", "2025-03-31", "2025-04-10", "2025-04-14", "2025-04-18", "2025-05-01", "2025-08-15",
    "2025-08-27", "2025-10-02", "2025-10-22", "2025-11-05", "2025-12-25",
    # 2026
    "2026-01-26", "2026-03-03", "2026-03-19", "2026-03-26", "2026-03-31", "2026-04-01", "2026-04-03", "2026-04-14",
    "2026-05-01", "2026-05-28", "2026-06-26", "2026-08-26", "2026-09-14", "2026-10-02", "2026-10-20", "2026-11-10",
    "2026-11-24", "2026-12-25",
)


def calendar_hash() -> str:
    payload = {
        "range": ["2021-07-01", "2026-07-09"],
        "official_holidays": sorted(d.isoformat() for d in OFFICIAL_HOLIDAYS),
        "known_closures": {d.isoformat(): reason for d, reason in sorted(KNOWN_CLOSURES.items())},
        "special_sessions": {d.isoformat(): reason for d, reason in sorted(SPECIAL_SESSIONS.items())},
    }
    return hashlib.sha256(canonical_json(payload)).hexdigest()


def classify_calendar_day(day: date, observed: bool) -> str:
    if day in SPECIAL_SESSIONS and observed:
        return "SPECIAL_SESSION"
    if day.weekday() >= 5:
        return "WEEKEND"
    if day in OFFICIAL_HOLIDAYS:
        return "OFFICIAL_NSE_HOLIDAY"
    if day in KNOWN_CLOSURES:
        return "KNOWN_MARKET_CLOSURE"
    if observed:
        return "TRADING_DAY_OBSERVED"
    return "UNEXPLAINED_EXCHANGE_WIDE_ABSENCE"


def _parse_numeric(value: str) -> float:
    number = float(value)
    if not math.isfinite(number):
        raise ValueError
    return number


def _valid_ohlcv(row: dict[str, str], symbol: str) -> tuple[datetime, dict[str, Any]] | None:
    if any(row.get(column) is None for column in EXPECTED_COLUMNS):
        return None
    try:
        stamp = datetime.strptime(f"{row['date']} {row['time']}", "%Y-%m-%d %H:%M:%S").replace(tzinfo=__import__('zoneinfo').ZoneInfo(TIMEZONE))
        values = {field: _parse_numeric(row[field]) for field in ("open", "high", "low", "close", "volume")}
    except (TypeError, ValueError, OverflowError):
        return None
    if row["symbol"] != symbol or values["volume"] < 0 or min(values[field] for field in ("open", "high", "low", "close")) <= 0:
        return None
    if values["high"] < values["low"] or not values["low"] <= values["open"] <= values["high"] or not values["low"] <= values["close"] <= values["high"]:
        return None
    return stamp, values


def _gap_events(stamps: list[datetime], symbol: str) -> list[dict[str, Any]]:
    events = []
    for previous, current in zip(stamps, stamps[1:]):
        if previous.date() != current.date() or previous.time() < SESSION_START or current.time() > SESSION_END:
            continue
        missing = int((current - previous).total_seconds() // 60) - 1
        if missing > 0:
            events.append({
                "symbol": symbol,
                "date": previous.date().isoformat(),
                "after": previous.isoformat(),
                "before": current.isoformat(),
                "missing_minutes": missing,
            })
    return events


def _session_edge_stats(stamps_by_symbol: dict[str, list[datetime]]) -> dict[str, int]:
    edges = 0
    missing_minutes = 0
    for stamps in stamps_by_symbol.values():
        by_day: defaultdict[date, list[datetime]] = defaultdict(list)
        for stamp in stamps:
            by_day[stamp.date()].append(stamp)
        for day, values in by_day.items():
            if day.weekday() >= 5 or day in OFFICIAL_HOLIDAYS or day in KNOWN_CLOSURES or day in SPECIAL_SESSIONS:
                continue
            first, last = min(values), max(values)
            start = datetime.combine(day, SESSION_START, tzinfo=ZoneInfo(TIMEZONE))
            end = datetime.combine(day, SESSION_END, tzinfo=ZoneInfo(TIMEZONE))
            if first > start:
                edges += 1
                missing_minutes += int((first - start).total_seconds() // 60)
            if last < end:
                edges += 1
                missing_minutes += int((end - last).total_seconds() // 60)
    return {"session_edge_events": edges, "session_edge_missing_minutes": missing_minutes}


def _negative_rows(path: Path, symbol: str) -> list[dict[str, Any]]:
    result = []
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        for row in reader:
            if row and row.get("volume") not in (None, ""):
                try:
                    if float(row["volume"]) < 0:
                        result.append({"symbol": symbol, **{column: row.get(column) for column in EXPECTED_COLUMNS}, "classification": "INVALID_SOURCE_ROW"})
                except ValueError:
                    pass
    return result


def audit_raw(raw_dir: Path, files: list[Path]) -> dict[str, Any]:
    stamps_by_symbol: dict[str, list[datetime]] = {}
    dates_by_symbol: dict[str, set[date]] = {}
    daily_open: dict[str, dict[date, float]] = {}
    daily_close: dict[str, dict[date, float]] = {}
    negative_rows: list[dict[str, Any]] = []
    for path in files:
        symbol = path.stem.upper()
        stamps: list[datetime] = []
        dates: set[date] = set()
        daily_open[symbol] = {}
        daily_close[symbol] = {}
        negative_rows.extend(_negative_rows(path, symbol))
        with path.open("r", encoding="utf-8-sig", newline="") as handle:
            reader = csv.DictReader(handle)
            for row in reader:
                parsed = _valid_ohlcv(row, symbol)
                if parsed is None:
                    continue
                stamp, values = parsed
                stamps.append(stamp)
                dates.add(stamp.date())
                daily_open[symbol].setdefault(stamp.date(), values["open"])
                daily_close[symbol][stamp.date()] = values["close"]
        stamps_by_symbol[symbol] = sorted(set(stamps))
        dates_by_symbol[symbol] = dates

    events = [event for symbol, stamps in stamps_by_symbol.items() for event in _gap_events(stamps, symbol)]
    edge_stats = _session_edge_stats(stamps_by_symbol)
    stamp_sets = {symbol: set(stamps) for symbol, stamps in stamps_by_symbol.items()}
    for item in negative_rows:
        stamp = datetime.strptime(f"{item['date']} {item['time']}", "%Y-%m-%d %H:%M:%S").replace(tzinfo=ZoneInfo(TIMEZONE))
        item["other_symbols_have_same_timestamp"] = sorted(symbol for symbol, stamps in stamp_sets.items() if symbol != item["symbol"] and stamp in stamps)
    gap_distribution = Counter(event["missing_minutes"] for event in events)
    minute_symbols: defaultdict[tuple[str, str], set[str]] = defaultdict(set)
    for event in events:
        start = datetime.fromisoformat(event["after"]) + timedelta(minutes=1)
        for offset in range(event["missing_minutes"]):
            minute_symbols[(event["date"], (start + timedelta(minutes=offset)).isoformat())].add(event["symbol"])
    synchronized_minutes = sum(1 for symbols in minute_symbols.values() if len(symbols) > 1)
    symbol_specific_minutes = sum(1 for symbols in minute_symbols.values() if len(symbols) == 1)
    all_dates = set().union(*dates_by_symbol.values())
    start_day, end_day = date(2021, 7, 1), date(2026, 7, 9)
    calendar_days = []
    day = start_day
    while day <= end_day:
        calendar_days.append(day)
        day += timedelta(days=1)
    observed_union = all_dates
    absence_counts = Counter()
    for day in calendar_days:
        if day.weekday() < 5 and day not in observed_union:
            absence_counts[classify_calendar_day(day, False)] += 1
    observed_special_sessions = sorted(day.isoformat() for day in all_dates if day in SPECIAL_SESSIONS)
    missing_by_symbol = {symbol: sorted((all_dates - dates), key=lambda x: x.isoformat()) for symbol, dates in dates_by_symbol.items()}
    corporate: list[dict[str, Any]] = []
    for symbol in sorted(daily_open):
        dates = sorted(daily_open[symbol])
        for previous, current in zip(dates, dates[1:]):
            change = daily_open[symbol][current] / daily_close[symbol][previous] - 1.0
            if abs(change) >= 0.05:
                if abs(change) >= 0.20:
                    classification = "CORPORATE_ACTION_OR_DATA_ERROR_CANDIDATE"
                elif abs(change) >= 0.10:
                    classification = "LARGE_MOVE_REVIEW"
                else:
                    classification = "NORMAL_LARGE_MOVE"
                corporate.append({"symbol": symbol, "previous_date": previous.isoformat(), "current_date": current.isoformat(), "change_pct": round(change * 100, 4), "classification": classification})

    return {
        "calendar_range": [start_day.isoformat(), end_day.isoformat()],
        "calendar_date_count": len(calendar_days),
        "official_closure_count": absence_counts["OFFICIAL_NSE_HOLIDAY"],
        "special_session_count": len(observed_special_sessions),
        "special_session_dates": observed_special_sessions,
        "known_market_closure_count": absence_counts["KNOWN_MARKET_CLOSURE"],
        "unexplained_exchange_wide_absence_count": absence_counts["UNEXPLAINED_EXCHANGE_WIDE_ABSENCE"],
        "calendar_hash": calendar_hash(),
        "gap_events": events,
        "gap_distribution": {str(key): value for key, value in sorted(gap_distribution.items())},
        "isolated_gap_events": sum(1 for event in events if event["missing_minutes"] == 1),
        "consecutive_gap_events": sum(1 for event in events if event["missing_minutes"] > 1),
        "max_consecutive_gap_minutes": max((event["missing_minutes"] for event in events), default=0),
        "intrasession_gaps": sum(event["missing_minutes"] for event in events),
        **edge_stats,
        "midday_internal_gap_events": sum(1 for event in events if event["after"][11:16] >= "10:00" and event["before"][11:16] <= "14:30"),
        "gaps_by_symbol": dict(Counter(event["symbol"] for event in events)),
        "symbol_specific_gaps": symbol_specific_minutes,
        "exchange_wide_gaps": synchronized_minutes,
        "missing_dates_by_symbol": {symbol: [value.isoformat() for value in values] for symbol, values in sorted(missing_by_symbol.items())},
        "tcs_2021_08_04_classification": "SYMBOL_SOURCE_UNAVAILABLE; other symbols observed; no synthetic session created",
        "negative_volume_rows": negative_rows,
        "negative_volume_raw_rows": len(negative_rows),
        "negative_volume_normalized_rows": 0,
        "quarantined_invalid_rows": len(negative_rows),
        "corporate_action_candidates": corporate,
        "continuity_policy": {
            "rule": "a window is eligible only when every expected minute exists as a valid unique raw bar in the same valid session and no calendar/invalid/gap boundary is crossed",
            "future_horizons_minutes": [5, 15, 30, 60],
            "no_forward_fill": True,
            "no_synthetic_bars": True,
        },
    }


def _parquet_from_jsonl(jsonl_path: Path, parquet_path: Path) -> int:
    columns = {key: [] for key in ("symbol", "timestamp", "open", "high", "low", "close", "volume", "session_class")}
    with gzip.open(jsonl_path, "rt", encoding="utf-8") as handle:
        for line in handle:
            row = json.loads(line)
            for key in columns:
                columns[key].append(row[key])
    table = pa.table({
        "symbol": pa.array(columns["symbol"], type=pa.string()),
        "timestamp": pa.array([datetime.fromisoformat(value) for value in columns["timestamp"]], type=pa.timestamp("us", tz=TIMEZONE)),
        "open": pa.array(columns["open"], type=pa.float64()),
        "high": pa.array(columns["high"], type=pa.float64()),
        "low": pa.array(columns["low"], type=pa.float64()),
        "close": pa.array(columns["close"], type=pa.float64()),
        "volume": pa.array(columns["volume"], type=pa.float64()),
        "session_class": pa.array(columns["session_class"], type=pa.string()),
    })
    parquet_path.parent.mkdir(parents=True, exist_ok=True)
    pq.write_table(table, parquet_path, compression="zstd", use_dictionary=["symbol", "session_class"], write_statistics=True, version="2.6")
    return table.num_rows


def freeze(raw_dir: Path, processed_dir: Path, transfer_manifest: Path, manifest_path: Path, report_path: Path) -> tuple[dict[str, Any], dict[str, Any]]:
    files = sorted(Path(raw_dir).glob("*.csv"))
    transfer_results = verify_transfer_manifest(Path(raw_dir), Path(transfer_manifest))
    base_manifest, base_report = ingest(Path(raw_dir), Path(processed_dir) / "jsonl_intermediate", Path(transfer_manifest))
    audit = audit_raw(Path(raw_dir), files)
    parquet_dir = Path(processed_dir) / "parquet"
    parquet_rows = {}
    parquet_sizes = {}
    for symbol in base_manifest["symbols"]:
        jsonl_path = Path(processed_dir) / "jsonl_intermediate" / f"{symbol}.jsonl.gz"
        target = parquet_dir / f"{symbol}.parquet"
        parquet_rows[symbol] = _parquet_from_jsonl(jsonl_path, target)
        read_back = pq.read_table(target)
        if read_back.num_rows != parquet_rows[symbol] or read_back.schema.names != ["symbol", "timestamp", "open", "high", "low", "close", "volume", "session_class"]:
            raise ValueError(f"Parquet read validation failed for {symbol}")
        parquet_sizes[symbol] = target.stat().st_size
    normalized_dir = Path(processed_dir) / "parquet"
    for path in (Path(processed_dir) / "jsonl_intermediate").glob("*.jsonl.gz"):
        path.unlink()
    (Path(processed_dir) / "jsonl_intermediate").rmdir()
    parquet_total = sum(parquet_sizes.values())
    format_config = {"format": "parquet", "compression": "zstd", "timestamp": "timestamp[us, tz=Asia/Kolkata]", "prices": "float64", "volume": "float64", "partitioning": "symbol", "row_order": "symbol,timestamp"}
    identity = {
        "freeze_version": FREEZE_VERSION,
        "ingest_version": INGEST_VERSION,
        "schema_version": "nse-ohlcv-1m-parquet-v2",
        "raw_sha256": base_manifest["raw_sha256"],
        "calendar_hash": audit["calendar_hash"],
        "invalid_row_policy": "quarantine_negative_volume_and_all_invalid_rows",
        "continuity_policy": audit["continuity_policy"],
        "timestamp_convention": "Asia/Kolkata completed/end-labelled one-minute bars",
        "format_config": format_config,
    }
    dataset_hash = hashlib.sha256(canonical_json(identity)).hexdigest()
    manifest = {**identity, "dataset_manifest_hash_v2": dataset_hash, "raw_files": transfer_results, "raw_total_bytes": base_manifest["raw_total_bytes"], "raw_total_rows": base_manifest["raw_total_rows"], "parquet_total_bytes": parquet_total, "parquet_rows": parquet_rows, "parquet_sizes": parquet_sizes, "parquet_sha256": {symbol: sha256_file(normalized_dir / f"{symbol}.parquet") for symbol in sorted(parquet_rows)}}
    report = {**base_report, **audit, "normalized_format": "PARQUET", "parquet_compression": "zstd", "parquet_total_bytes": parquet_total, "parquet_rows": parquet_rows, "parquet_sizes": parquet_sizes, "dataset_manifest_hash_v2": dataset_hash, "read_validation": "row counts and schema validated after write", "base_jsonl_removed_after_parquet_verification": True}
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.write_bytes(canonical_json(manifest) + b"\n")
    report_path.write_bytes(canonical_json(report) + b"\n")
    return manifest, report
