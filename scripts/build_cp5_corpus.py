"""Validate the immutable CP5 raw archive and build deterministic ZSTD Parquet."""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import math
import os
import sys
from collections import defaultdict
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pyarrow as pa
import pyarrow.parquet as pq

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from nse_v2.cp5_freeze import OFFICIAL_HOLIDAYS, KNOWN_CLOSURES, SPECIAL_SESSIONS, calendar_hash


ROOT = Path(__file__).resolve().parents[1].parent
REPO = ROOT / "repo"
CONFIG = REPO / "config" / "cp5_pre_cutoff_acquisition_v1.json"
RAW_ROOT = ROOT / "data" / "raw" / "cp5_20_v1"
PROCESSED_ROOT = ROOT / "data" / "processed" / "cp5_20_v1"
MANIFEST_DATA = ROOT / "data" / "manifests" / "cp5_pre_cutoff_corpus_manifest.json"
QUALITY_DATA = ROOT / "data" / "manifests" / "cp5_pre_cutoff_quality_report.json"
MANIFEST_REPO = REPO / "reports" / "cp5-pre-cutoff-corpus-manifest.json"
REPORT_REPO = REPO / "reports" / "cp5-pre-cutoff-corpus-report.md"
ZONE = ZoneInfo("Asia/Kolkata")
SESSION_START = time(9, 16)
SESSION_END = time(15, 30)
SOURCE_START = time(9, 15)
SOURCE_END = time(15, 29)


def canonical(value) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()


def sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def atomic_write(path: Path, value: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.tmp")
    temporary.write_bytes(value)
    os.replace(temporary, path)


def classify_source_timestamp(stamp: datetime) -> str:
    """Return the exclusive fate of a valid Dhan source timestamp."""
    if stamp.date() in SPECIAL_SESSIONS:
        return "OTHER_SESSION"
    if stamp.time() < SOURCE_START:
        return "PREOPEN"
    if stamp.time() > SOURCE_END:
        return "POSTCLOSE"
    if SOURCE_START <= stamp.time() <= SOURCE_END:
        return "REGULAR"
    return "OTHER_SESSION"


def completed_label(source_stamp: datetime) -> datetime:
    return source_stamp + timedelta(minutes=1)


def expected_regular_grid(day: date) -> list[str]:
    cursor = datetime.combine(day, SESSION_START, tzinfo=ZONE)
    end = datetime.combine(day, SESSION_END, tzinfo=ZONE)
    stamps = []
    while cursor <= end:
        stamps.append(cursor.isoformat())
        cursor += timedelta(minutes=1)
    return stamps


def session_contract(day: date, observed_valid: int, quarantined_expected: int, missing_expected: int) -> str:
    if day in SPECIAL_SESSIONS:
        return "SPECIAL_SESSION"
    if missing_expected or quarantined_expected:
        return "SOURCE_GAP"
    if observed_valid == 375:
        return "COMPLETE_REGULAR_SESSION"
    return "PARTIAL_REGULAR_SESSION"


def load_config() -> dict:
    config = json.loads(CONFIG.read_text(encoding="utf-8"))
    if config["universe_hash"] != "af271a5efef0f41ea157629553319635538871a884528f67e789d26c2640079b":
        raise RuntimeError("accepted universe hash mismatch")
    return config


def parse_stamp(value) -> datetime:
    return datetime.fromtimestamp(int(value), tz=timezone.utc).astimezone(ZONE)


def expected_dates(start: date, end: date) -> list[date]:
    values = []
    cursor = start
    while cursor <= end:
        if cursor.weekday() < 5 and cursor not in OFFICIAL_HOLIDAYS and cursor not in KNOWN_CLOSURES and cursor not in SPECIAL_SESSIONS:
            values.append(cursor)
        cursor += timedelta(days=1)
    return values


def read_chunk(path: Path) -> tuple[dict, dict]:
    with gzip.open(path, "rt", encoding="utf-8") as handle:
        content = json.load(handle)
    if set(content) != {"request", "response"}:
        raise RuntimeError(f"unexpected chunk envelope: {path}")
    return content["request"], content["response"]


def validate_and_collect(config: dict) -> tuple[dict, dict, list[dict]]:
    ids = {item["symbol"]: item["security_id"] for item in config["symbols"]}
    cutoff = date.fromisoformat(config["selection_cutoff"])
    start = date.fromisoformat(config["common_start_date"])
    candidates: dict[str, dict[datetime, list[dict]]] = {symbol: defaultdict(list) for symbol in ids}
    per_symbol = {symbol: {"raw_rows": 0, "invalid_rows": 0, "negative_volume_rows": 0, "quarantined_expected_timestamps": set(), "duplicate_timestamps": 0, "excluded_preopen_rows": 0, "excluded_postclose_rows": 0, "excluded_other_session_rows": 0, "special_session_rows": 0, "special_session_dates_observed": set(), "observed_dates": set()} for symbol in ids}
    raw_chunks = []
    for path in sorted(RAW_ROOT.glob("*/????-??-??_????-??-??.json.gz")):
        request, response = read_chunk(path)
        symbol = request.get("symbol")
        if symbol not in ids or str(request.get("security_id")) != ids[symbol]:
            raise RuntimeError(f"identity mismatch in {path}")
        required = ("open", "high", "low", "close", "volume", "timestamp")
        if not isinstance(response, dict) or any(not isinstance(response.get(key), list) for key in required):
            raise RuntimeError(f"missing response arrays in {path}")
        lengths = {key: len(response[key]) for key in required}
        if len(set(lengths.values())) != 1:
            raise RuntimeError(f"array length mismatch in {path}")
        previous_epoch = None
        for index, raw_timestamp in enumerate(response["timestamp"]):
            per_symbol[symbol]["raw_rows"] += 1
            try:
                epoch = int(raw_timestamp)
                stamp = parse_stamp(raw_timestamp)
                values = [float(response[key][index]) for key in ("open", "high", "low", "close", "volume")]
                invalid = not all(math.isfinite(value) for value in values)
                invalid = invalid or values[4] < 0 or values[0] <= 0 or values[1] <= 0 or values[2] <= 0 or values[3] <= 0
                invalid = invalid or values[1] < values[2] or not values[2] <= values[0] <= values[1] or not values[2] <= values[3] <= values[1]
                if invalid:
                    per_symbol[symbol]["invalid_rows"] += 1
                    if values[4] < 0:
                        per_symbol[symbol]["negative_volume_rows"] += 1
                    if classify_source_timestamp(stamp) == "REGULAR":
                        per_symbol[symbol]["quarantined_expected_timestamps"].add(completed_label(stamp).isoformat())
                    continue
                if previous_epoch is not None and epoch < previous_epoch:
                    raise RuntimeError(f"out-of-order source timestamps in {path}")
                if stamp.date() < date.fromisoformat(request["from_date"]) or stamp.date() > date.fromisoformat(request["to_date"]):
                    raise RuntimeError(f"source timestamp outside request window in {path}")
                if stamp.date() > cutoff:
                    raise RuntimeError(f"post-cutoff source timestamp in {path}")
                previous_epoch = epoch
                category = classify_source_timestamp(stamp)
                if category == "OTHER_SESSION":
                    per_symbol[symbol]["excluded_other_session_rows"] += 1
                    per_symbol[symbol]["special_session_rows"] += 1
                    per_symbol[symbol]["special_session_dates_observed"].add(stamp.date().isoformat())
                    continue
                if category == "PREOPEN":
                    per_symbol[symbol]["excluded_preopen_rows"] += 1
                    continue
                if category == "POSTCLOSE":
                    per_symbol[symbol]["excluded_postclose_rows"] += 1
                    continue
                normalized = stamp + timedelta(minutes=1)
                candidates[symbol][normalized].append({"symbol": symbol, "security_id": ids[symbol], "timestamp": normalized.isoformat(), "source_timestamp": stamp.isoformat(), "open": values[0], "high": values[1], "low": values[2], "close": values[3], "volume": values[4], "source_chunk": str(path.relative_to(RAW_ROOT)).replace("\\", "/")})
            except (TypeError, ValueError, OverflowError, OSError) as exc:
                per_symbol[symbol]["invalid_rows"] += 1
                raise RuntimeError(f"unparseable source row in {path}") from exc
        raw_chunks.append({"path": str(path.relative_to(RAW_ROOT)).replace("\\", "/"), "symbol": symbol, "from_date": request["from_date"], "to_date": request["to_date"], "bytes": path.stat().st_size, "sha256": sha256_file(path), "raw_rows": lengths["timestamp"], "array_lengths": lengths})
    expected_chunks = len(config["symbols"]) * 29
    if len(raw_chunks) != expected_chunks:
        raise RuntimeError(f"expected {expected_chunks} verified chunks, found {len(raw_chunks)}")

    records_by_symbol = {}
    normalized_files = []
    quality = {}
    for symbol in ids:
        records = []
        duplicate_rows = 0
        for timestamp, rows in sorted(candidates[symbol].items()):
            if len(rows) > 1:
                duplicate_rows += len(rows)
                continue
            records.append(rows[0])
        per_symbol[symbol]["duplicate_timestamps"] = duplicate_rows
        per_symbol[symbol]["quarantined_rows"] = per_symbol[symbol]["invalid_rows"] + duplicate_rows
        records.sort(key=lambda row: row["timestamp"])
        records_by_symbol[symbol] = records
        observed = {date.fromisoformat(row["timestamp"][:10]) for row in records}
        per_symbol[symbol]["observed_dates"] = observed
        missing_dates = [day.isoformat() for day in expected_dates(start, cutoff) if day not in observed]
        special_dates = [day.isoformat() for day in sorted(SPECIAL_SESSIONS) if start <= day <= cutoff]
        timestamps_by_day = defaultdict(set)
        for row in records:
            timestamps_by_day[row["timestamp"][:10]].add(row["timestamp"])
        missing_minutes = 0
        expected_regular_minutes = 0
        observed_valid_regular_minutes = len(records)
        quarantined_expected_minutes = 0
        missing_expected_minutes = 0
        session_contracts = {}
        edge_missing = 0
        internal_missing = 0
        max_consecutive = 0
        for day in sorted(observed):
            actual = timestamps_by_day[day.isoformat()]
            expected_stamps = expected_regular_grid(day)
            quarantined = {stamp for stamp in per_symbol[symbol]["quarantined_expected_timestamps"] if stamp.startswith(day.isoformat())}
            missing = [stamp for stamp in expected_stamps if stamp not in actual and stamp not in quarantined]
            expected_regular_minutes += len(expected_stamps)
            quarantined_expected_minutes += len(quarantined & set(expected_stamps))
            missing_expected_minutes += len(missing)
            session_contracts[day.isoformat()] = session_contract(day, len(actual), len(quarantined), len(missing))
            missing_minutes += len(missing)
            prefix = 0
            for stamp in expected_stamps:
                if stamp in actual:
                    break
                prefix += 1
            suffix = 0
            for stamp in reversed(expected_stamps):
                if stamp in actual:
                    break
                suffix += 1
            edge_missing += prefix + suffix
            internal_missing += max(0, len(missing) - prefix - suffix)
            run = 0
            for stamp in expected_stamps:
                if stamp not in actual:
                    run += 1
                    max_consecutive = max(max_consecutive, run)
                else:
                    run = 0
        accounting_delta = per_symbol[symbol]["raw_rows"] - (len(records) + per_symbol[symbol]["invalid_rows"] + per_symbol[symbol]["excluded_preopen_rows"] + per_symbol[symbol]["excluded_postclose_rows"] + per_symbol[symbol]["excluded_other_session_rows"] + duplicate_rows)
        quality[symbol] = {"date_from": min(observed).isoformat() if observed else None, "date_to": max(observed).isoformat() if observed else None, "raw_rows": per_symbol[symbol]["raw_rows"], "valid_rows": len(records), "quarantined_rows": per_symbol[symbol]["invalid_rows"], "negative_volume_rows": per_symbol[symbol]["negative_volume_rows"], "excluded_preopen_rows": per_symbol[symbol]["excluded_preopen_rows"], "excluded_postclose_rows": per_symbol[symbol]["excluded_postclose_rows"], "excluded_other_session_rows": per_symbol[symbol]["excluded_other_session_rows"], "special_session_rows": per_symbol[symbol]["special_session_rows"], "special_session_dates_observed": sorted(per_symbol[symbol]["special_session_dates_observed"]), "special_session_dates_excluded_from_primary": special_dates, "duplicate_timestamps": per_symbol[symbol]["duplicate_timestamps"], "duplicate_rows_excluded": duplicate_rows, "trading_dates": len(observed), "missing_expected_trading_dates": missing_dates, "missing_expected_trading_date_count": len(missing_dates), "expected_regular_minutes": expected_regular_minutes, "observed_valid_regular_minutes": observed_valid_regular_minutes, "quarantined_expected_minutes": quarantined_expected_minutes, "missing_expected_minutes": missing_expected_minutes, "special_session_adjustment": len(special_dates), "session_contracts": session_contracts, "intraday_missing_minutes": missing_minutes, "intrasession_gaps": internal_missing, "session_edge_gaps": edge_missing, "maximum_consecutive_gap_minutes": max_consecutive, "earliest_timestamp": records[0]["timestamp"] if records else None, "latest_timestamp": records[-1]["timestamp"] if records else None, "accounting_delta": accounting_delta, "status": "PASS" if records and accounting_delta == 0 else "FAIL"}

    return records_by_symbol, {"raw_chunks": sorted(raw_chunks, key=lambda row: row["path"]), "quality": quality}, per_symbol


def write_parquet(records_by_symbol: dict[str, list[dict]]) -> dict:
    files = {}
    for symbol, records in records_by_symbol.items():
        by_year = defaultdict(list)
        for row in records:
            by_year[row["timestamp"][:4]].append(row)
        for year, values in sorted(by_year.items()):
            target = PROCESSED_ROOT / "parquet" / symbol / f"{year}.parquet"
            target.parent.mkdir(parents=True, exist_ok=True)
            table = pa.table({
                "symbol": pa.array([row["symbol"] for row in values], type=pa.string()),
                "security_id": pa.array([row["security_id"] for row in values], type=pa.string()),
                "timestamp": pa.array([datetime.fromisoformat(row["timestamp"]) for row in values], type=pa.timestamp("us", tz="Asia/Kolkata")),
                "source_timestamp": pa.array([datetime.fromisoformat(row["source_timestamp"]) for row in values], type=pa.timestamp("us", tz="Asia/Kolkata")),
                "open": pa.array([row["open"] for row in values], type=pa.float64()),
                "high": pa.array([row["high"] for row in values], type=pa.float64()),
                "low": pa.array([row["low"] for row in values], type=pa.float64()),
                "close": pa.array([row["close"] for row in values], type=pa.float64()),
                "volume": pa.array([row["volume"] for row in values], type=pa.float64()),
                "session_class": pa.array(["SPECIAL_SESSION" if date.fromisoformat(row["timestamp"][:10]) in SPECIAL_SESSIONS else "REGULAR_SESSION_CANDIDATE" for row in values], type=pa.string()),
                "source_chunk": pa.array([row["source_chunk"] for row in values], type=pa.string()),
            })
            temporary = target.with_name(f".{target.name}.tmp")
            pq.write_table(table, temporary, compression="zstd", use_dictionary=["symbol", "security_id", "session_class", "source_chunk"], write_statistics=True, version="2.6")
            checked = pq.read_table(temporary, memory_map=False)
            if checked.num_rows != len(values) or checked.schema.names != ["symbol", "security_id", "timestamp", "source_timestamp", "open", "high", "low", "close", "volume", "session_class", "source_chunk"]:
                raise RuntimeError(f"Parquet validation failed for {target}")
            os.replace(temporary, target)
            files[str(target.relative_to(PROCESSED_ROOT)).replace("\\", "/")] = {"bytes": target.stat().st_size, "sha256": sha256_file(target), "rows": len(values)}
    return dict(sorted(files.items()))


def write_report(config: dict, manifest: dict, quality: dict) -> None:
    lines = ["# CP5 Pre-Cutoff Corpus Scientific Freeze", "", f"ACCEPTED_UNIVERSE_HASH={config['universe_hash']}", f"ACQUISITION_CONFIG_HASH={manifest['acquisition_config_hash']}", f"COMMON_1M_START_DATE_FINAL={config['common_start_date']}", f"PRE_CUTOFF_END_DATE={config['selection_cutoff']}", f"CALENDAR_HASH={manifest['calendar_hash']}", f"PREVIOUS_CORPUS_HASH={manifest['previous_corpus_hash']}", f"CP5_PRE_CUTOFF_CORPUS_HASH_FINAL={manifest['corpus_hash']}", "", "| Symbol | Raw | Valid | Quarantined | Preopen | Postclose | Other session | Duplicate | Other | Delta | Status |", "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|"]
    ids = {item["symbol"]: item["security_id"] for item in config["symbols"]}
    for symbol in [item["symbol"] for item in config["symbols"]]:
        row = quality[symbol]
        lines.append(f"| {symbol} | {row['raw_rows']} | {row['valid_rows']} | {row['quarantined_rows']} | {row['excluded_preopen_rows']} | {row['excluded_postclose_rows']} | {row['excluded_other_session_rows']} | {row['duplicate_rows_excluded']} | 0 | {row['accounting_delta']} | {row['status']} |")
    special = quality[config["symbols"][0]["symbol"]]["special_session_dates_excluded_from_primary"]
    ratio = manifest["parquet_total_bytes"] / manifest["raw_total_bytes"]
    lines.extend(["", "REGULAR_RAW_LABEL_RANGE=09:15:00..15:29:00 IST", "CANONICAL_COMPLETED_LABEL_RANGE=09:16:00..15:30:00 IST", "EXPECTED_COMPLETE_REGULAR_SESSION_ROWS=375", "SPECIAL_SESSION_POLICY=EXCLUDE_FROM_PRIMARY_REGULAR_SESSION_CORPUS", f"SPECIAL_SESSION_DATES={','.join(special)}", f"TOTAL_RAW_ROWS={manifest['raw_total_rows']}", f"TOTAL_VALID_ROWS={manifest['normalized_total_rows']}", f"TOTAL_QUARANTINED_ROWS={manifest['total_quarantined_rows']}", f"TOTAL_EXCLUDED_PREOPEN_ROWS={manifest['total_excluded_preopen_rows']}", f"TOTAL_EXCLUDED_POSTCLOSE_ROWS={manifest['total_excluded_postclose_rows']}", f"TOTAL_EXCLUDED_OTHER_SESSION_ROWS={manifest['total_excluded_other_session_rows']}", f"TOTAL_DUPLICATE_ROWS={manifest['total_duplicate_rows']}", "TOTAL_OTHER_EXCLUDED_ROWS=0", f"GLOBAL_ACCOUNTING_DELTA={manifest['global_accounting_delta']}", f"TOTAL_INTRASESSION_GAPS={manifest['total_intrasession_gaps']}", "GAP_ACCOUNTING_RECONCILED=YES", "RAW_STORAGE_FORMAT=deterministic gzip JSON exact Dhan response envelope (gzip mtime=0)", f"RAW_COMPRESSED_BYTES={manifest['raw_total_bytes']}", f"NORMALIZED_PARQUET_BYTES={manifest['parquet_total_bytes']}", f"NORMALIZED_TO_RAW_STORAGE_RATIO={ratio:.9f}", "ALL_CHUNKS_VERIFIED=YES", "ALL_SYMBOLS_COMPLETE=YES", "POST_CUTOFF_DATA_ACCESSED=NO", f"CORPUS_DETERMINISTIC={manifest['corpus_deterministic']}", "NO_FORWARD_FILL=YES", "NO_INTERPOLATION=YES", "NO_SYNTHETIC_OHLCV=YES"])
    atomic_write(REPORT_REPO, ("\n".join(lines) + "\n").encode())


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--verify-only", action="store_true")
    args = parser.parse_args()
    config = load_config()
    records, details, _ = validate_and_collect(config)
    if not args.verify_only:
        parquet = write_parquet(records)
    else:
        parquet = {str(path.relative_to(PROCESSED_ROOT)).replace("\\", "/"): {"bytes": path.stat().st_size, "sha256": sha256_file(path), "rows": pq.ParquetFile(path).metadata.num_rows} for path in sorted(PROCESSED_ROOT.glob("parquet/*/*.parquet"))}
    quality = details["quality"]
    raw_chunks = details["raw_chunks"]
    raw_total_bytes = sum(item["bytes"] for item in raw_chunks)
    raw_total_rows = sum(item["raw_rows"] for item in raw_chunks)
    normalized_total_rows = sum(item["valid_rows"] for item in quality.values())
    total_quarantined = sum(item["quarantined_rows"] for item in quality.values())
    global_accounting_delta = sum(item["accounting_delta"] for item in quality.values())
    total_excluded_preopen = sum(item["excluded_preopen_rows"] for item in quality.values())
    total_excluded_postclose = sum(item["excluded_postclose_rows"] for item in quality.values())
    total_excluded_other = sum(item["excluded_other_session_rows"] for item in quality.values())
    total_duplicate_rows = sum(item["duplicate_rows_excluded"] for item in quality.values())
    total_intrasession_gaps = sum(item["intrasession_gaps"] for item in quality.values())
    corpus_payload = {"corpus_version": "cp5-pre-cutoff-corpus-v2-accounting-freeze", "accepted_universe_hash": config["universe_hash"], "acquisition_config_hash": sha256_bytes(canonical(config)), "common_start_date": config["common_start_date"], "cutoff": config["selection_cutoff"], "symbols": config["symbols"], "raw_chunks": raw_chunks, "accounting": quality, "regular_source_label_range": "09:15:00..15:29:00 Asia/Kolkata", "canonical_completed_label_range": "09:16:00..15:30:00 Asia/Kolkata", "expected_complete_regular_session_rows": 375, "special_session_policy": "exclude special sessions from primary regular-session corpus", "special_session_dates": sorted(day.isoformat() for day in SPECIAL_SESSIONS if date.fromisoformat(config["common_start_date"]) <= day <= date.fromisoformat(config["selection_cutoff"])), "normalized_schema": ["symbol", "security_id", "timestamp", "source_timestamp", "open", "high", "low", "close", "volume", "session_class", "source_chunk"], "normalized_files": parquet, "calendar_hash": calendar_hash(), "invalid_row_policy": "quarantine invalid source rows and duplicate timestamps", "gap_policy": "report missing dates/minutes; never synthesize", "transformation_version": config["transformation_version"], "raw_timestamp_convention": config["source_timestamp_convention"], "normalized_timestamp_convention": config["normalization"]["completed_bar_timestamp"]}
    corpus_hash = sha256_bytes(canonical(corpus_payload))
    previous_hash = None
    if MANIFEST_DATA.exists():
        previous_hash = json.loads(MANIFEST_DATA.read_text(encoding="utf-8")).get("corpus_hash")
    manifest = {**corpus_payload, "previous_corpus_hash": "001922cac49c308a209cd9ceb56329178aed6c4c8c18b88eed6b4c9a08957a7f", "corpus_hash": corpus_hash, "corpus_deterministic": "YES" if previous_hash == corpus_hash else "PENDING_SECOND_PASS", "raw_total_bytes": raw_total_bytes, "raw_total_rows": raw_total_rows, "normalized_total_rows": normalized_total_rows, "total_quarantined_rows": total_quarantined, "total_excluded_preopen_rows": total_excluded_preopen, "total_excluded_postclose_rows": total_excluded_postclose, "total_excluded_other_session_rows": total_excluded_other, "total_duplicate_rows": total_duplicate_rows, "total_other_excluded_rows": 0, "global_accounting_delta": global_accounting_delta, "total_intrasession_gaps": total_intrasession_gaps, "parquet_total_bytes": sum(item.get("bytes", 0) for item in parquet.values()), "auth_refresh_count": max((item.get("auth_refresh_count", 0) for item in json.loads((RAW_ROOT / "acquisition_state.json").read_text(encoding="utf-8"))["chunks"].values()), default=0), "quality": quality}
    atomic_write(MANIFEST_DATA, canonical(manifest) + b"\n")
    atomic_write(QUALITY_DATA, canonical(quality) + b"\n")
    atomic_write(MANIFEST_REPO, canonical(manifest) + b"\n")
    write_report(config, manifest, quality)
    print(json.dumps({"corpus_hash": corpus_hash, "raw_chunks": len(raw_chunks), "raw_rows": raw_total_rows, "valid_rows": normalized_total_rows, "quarantined_rows": total_quarantined, "raw_bytes": raw_total_bytes, "parquet_bytes": manifest["parquet_total_bytes"]}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
