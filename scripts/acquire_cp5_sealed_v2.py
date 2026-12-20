"""Acquire and structurally lock the CAS-aware CP5 sealed holdout."""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import math
import os
import stat
import subprocess
import sys
from collections import defaultdict
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pyarrow as pa
import pyarrow.parquet as pq

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from nse_v2.cp5_sealed import SEALED_ROOT_V2
from nse_v2.cp5_session_v2 import (
    CAS_AUCTION_END,
    CAS_AUCTION_START,
    CAS_EFFECTIVE_DATE,
    COMMON_CANONICAL_END,
    COMMON_CANONICAL_START,
    COMMON_EXPECTED_BARS,
    NON_CAS_CTS_END,
    PRE_CAS_RAW_END,
    RAW_START,
    expected_bars_for,
    is_cas_auction_timestamp,
    is_regular_trading_date,
    raw_grid,
    regime_for,
)
from scripts.acquire_cp5_corpus import worker_source


REPO = Path(__file__).resolve().parents[1]
CONFIG = REPO / "config" / "cp5_sealed_holdout_v2.json"
RAW_ROOT = SEALED_ROOT_V2 / "raw"
NORMALIZED_ROOT = SEALED_ROOT_V2 / "normalized"
MANIFEST_ROOT = SEALED_ROOT_V2 / "manifests"
LOCK_ROOT = SEALED_ROOT_V2 / "locks"
STATE_PATH = LOCK_ROOT / "acquisition_state.json"
SEAL_STATE_PATH = LOCK_ROOT / "seal_state.json"
MANIFEST_PATH = MANIFEST_ROOT / "cp5_sealed_structural_manifest_v2.json"
WORKER_PATH = "/tmp/cp5_dhan_stream_worker_v2.py"
ZONE = ZoneInfo("Asia/Kolkata")
SEALED_START = date(2026, 7, 10)
SEALED_END = date(2026, 10, 8)
RAW_KEYS = ("open", "high", "low", "close", "volume", "timestamp")
NORMALIZED_COLUMNS = [
    "symbol", "security_id", "timestamp", "source_timestamp", "open", "high",
    "low", "close", "volume", "session_class", "source_chunk",
]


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


def set_read_only(path: Path) -> None:
    path.chmod(stat.S_IREAD)


def load_config() -> dict:
    config = json.loads(CONFIG.read_text(encoding="utf-8"))
    expected_hash = sha256_bytes(canonical({key: value for key, value in config.items() if key != "protocol_hash"}))
    if config.get("protocol_hash") != expected_hash:
        raise RuntimeError("CAS-aware protocol hash mismatch")
    expected = {
        "universe_hash": "af271a5efef0f41ea157629553319635538871a884528f67e789d26c2640079b",
        "predecessor_protocol_hash": "32be43c8f6cda7be64bf12b0ab336414454ebb295f00f8d6535d74a084b99f64",
        "development_max_date": "2026-07-09",
        "sealed_start": SEALED_START.isoformat(),
        "sealed_end": SEALED_END.isoformat(),
    }
    for key, value in expected.items():
        if config.get(key) != value:
            raise RuntimeError(f"CAS-aware frozen configuration mismatch: {key}")
    if len(config["universe"]) != 20 or not all(item["cas_eligible_2026_08_03"] for item in config["universe"]):
        raise RuntimeError("CAS eligibility freeze does not cover the exact 20-stock universe")
    return config


def planned_dates(config: dict) -> list[date]:
    holidays = {date.fromisoformat(value) for value in ("2026-08-26", "2026-09-14", "2026-10-02")}
    result = []
    cursor = SEALED_START
    while cursor <= SEALED_END:
        if is_regular_trading_date(cursor) and cursor not in holidays:
            result.append(cursor)
        cursor += timedelta(days=1)
    return result


def state_template(config: dict) -> dict:
    chunks = {}
    for day in planned_dates(config):
        for symbol in config["universe"]:
            key = f"{symbol['symbol']}|{day.isoformat()}|{day.isoformat()}"
            chunks[key] = {
                "index": len(chunks),
                "from_date": day.isoformat(),
                "to_date": day.isoformat(),
                "symbol": symbol["symbol"],
                "security_id": symbol["security_id"],
                "cas_eligible": symbol["cas_eligible_2026_08_03"],
                "state": "PENDING",
            }
    return {
        "protocol_hash": config["protocol_hash"],
        "universe_hash": config["universe_hash"],
        "sealed_start": config["sealed_start"],
        "sealed_end": config["sealed_end"],
        "chunks": chunks,
    }


def load_state(config: dict) -> dict:
    template = state_template(config)
    if STATE_PATH.exists():
        state = json.loads(STATE_PATH.read_text(encoding="utf-8"))
        if state.get("protocol_hash") != config["protocol_hash"] or state.get("universe_hash") != config["universe_hash"]:
            raise RuntimeError("existing v2 state belongs to a different frozen protocol")
        if set(state.get("chunks", {})) != set(template["chunks"]):
            raise RuntimeError("existing v2 state belongs to a different bounded session plan")
        return state
    atomic_write(STATE_PATH, canonical(template) + b"\n")
    return template


def update_seal_state(state: str, config: dict, **extra) -> None:
    atomic_write(SEAL_STATE_PATH, canonical({
        "state": state,
        "economic_access": "BLOCKED",
        "unseal_count": 0,
        "protocol_hash": config["protocol_hash"],
        **extra,
    }) + b"\n")


def raw_path(item: dict) -> Path:
    return RAW_ROOT / item["symbol"] / f"{item['from_date']}_{item['to_date']}.json.gz"


def parse_epoch(value) -> datetime:
    return datetime.fromtimestamp(int(value), tz=timezone.utc).astimezone(ZONE)


def valid_ohlcv(values: list[float]) -> bool:
    return (
        all(math.isfinite(value) for value in values)
        and values[4] >= 0
        and min(values[:4]) > 0
        and values[1] >= values[2]
        and values[2] <= values[0] <= values[1]
        and values[2] <= values[3] <= values[1]
    )


def structural_payload_summary(item: dict, payload: dict) -> dict:
    if not isinstance(payload, dict) or any(not isinstance(payload.get(key), list) for key in RAW_KEYS):
        raise RuntimeError("v2 sealed response schema failure")
    lengths = {key: len(payload[key]) for key in RAW_KEYS}
    if len(set(lengths.values())) != 1:
        raise RuntimeError("v2 sealed response arrays have unequal lengths")
    first = last = None
    previous = None
    duplicates = 0
    invalid = 0
    negative_volume = 0
    outside_request = 0
    for index, raw_timestamp in enumerate(payload["timestamp"]):
        try:
            stamp = parse_epoch(raw_timestamp)
            values = [float(payload[key][index]) for key in ("open", "high", "low", "close", "volume")]
            if not valid_ohlcv(values):
                invalid += 1
            if values[4] < 0:
                negative_volume += 1
            epoch = int(raw_timestamp)
            if previous is not None:
                if epoch < previous:
                    raise RuntimeError("v2 sealed timestamps are out of order")
                if epoch == previous:
                    duplicates += 1
            previous = epoch
            first = first or stamp
            last = stamp
            if stamp.date() != date.fromisoformat(item["from_date"]):
                outside_request += 1
            if not SEALED_START <= stamp.date() <= SEALED_END:
                raise RuntimeError("v2 response contains a timestamp outside frozen holdout bounds")
        except (TypeError, ValueError, OverflowError, OSError):
            invalid += 1
    if outside_request:
        raise RuntimeError("v2 response contains a timestamp outside requested date")
    return {
        "schema_valid": True,
        "column_names": list(RAW_KEYS),
        "row_count": lengths["timestamp"],
        "array_lengths": lengths,
        "first_timestamp": first.isoformat() if first else None,
        "last_timestamp": last.isoformat() if last else None,
        "duplicate_timestamps": duplicates,
        "invalid_or_null_rows": invalid,
        "negative_volume_rows": negative_volume,
        "out_of_request_rows": outside_request,
    }


def write_raw(item: dict, result: dict) -> tuple[Path, int, str]:
    content = {"request": {key: item[key] for key in ("symbol", "security_id", "from_date", "to_date")}, "response": result["payload"]}
    target = raw_path(item)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(f".{target.name}.tmp")
    with temporary.open("wb") as handle:
        with gzip.GzipFile(fileobj=handle, mode="wb", filename="", mtime=0) as zipped:
            zipped.write(canonical(content))
    os.replace(temporary, target)
    return target, target.stat().st_size, sha256_file(target)


def read_raw(path: Path) -> tuple[dict, dict]:
    with gzip.open(path, "rt", encoding="utf-8") as handle:
        content = json.load(handle)
    if set(content) != {"request", "response"}:
        raise RuntimeError("v2 raw envelope schema failure")
    return content["request"], content["response"]


def canonical_stamp(stamp: datetime) -> datetime:
    return stamp.astimezone(ZONE)


def build_normalized(config: dict, state: dict) -> tuple[dict, dict, int, int]:
    rows_by_symbol = defaultdict(lambda: defaultdict(list))
    raw_rows_by_symbol = defaultdict(int)
    quarantine_by_symbol = defaultdict(int)
    quarantine_expected = defaultdict(set)
    excluded_by_symbol = defaultdict(lambda: defaultdict(int))
    duplicate_by_symbol = defaultdict(int)
    expected_dates_by_symbol = defaultdict(list)
    for day in planned_dates(config):
        for item in config["universe"]:
            expected_dates_by_symbol[item["symbol"]].append(
                (day, item["cas_eligible_2026_08_03"])
            )

    for item in sorted(state["chunks"].values(), key=lambda value: value["path"]):
        request, response = read_raw(raw_path(item))
        if request["symbol"] != item["symbol"] or str(request["security_id"]) != str(item["security_id"]):
            raise RuntimeError("v2 raw identity mismatch")
        summary = structural_payload_summary(item, response)
        symbol = item["symbol"]
        raw_rows_by_symbol[symbol] += summary["row_count"]
        grid = {stamp.replace(tzinfo=ZONE) for stamp in raw_grid(date.fromisoformat(item["from_date"]), item["cas_eligible"])}
        for index, raw_timestamp in enumerate(response["timestamp"]):
            try:
                stamp = parse_epoch(raw_timestamp)
                values = [float(response[key][index]) for key in ("open", "high", "low", "close", "volume")]
            except (TypeError, ValueError, OverflowError, OSError):
                quarantine_by_symbol[symbol] += 1
                continue
            local_stamp = stamp.replace(tzinfo=None)
            if not valid_ohlcv(values):
                quarantine_by_symbol[symbol] += 1
                if local_stamp in grid:
                    quarantine_expected[symbol].add(stamp + timedelta(minutes=1))
                continue
            if (
                item["cas_eligible"]
                and date.fromisoformat(item["from_date"]) >= CAS_EFFECTIVE_DATE
                and is_cas_auction_timestamp(stamp)
            ):
                excluded_by_symbol[symbol]["CAS_AUCTION"] += 1
                continue
            source_end = PRE_CAS_RAW_END if date.fromisoformat(item["from_date"]) < CAS_EFFECTIVE_DATE or not item["cas_eligible"] else time(15, 14)
            if stamp.time() < RAW_START:
                excluded_by_symbol[symbol]["PREOPEN"] += 1
                continue
            if stamp.time() > source_end:
                excluded_by_symbol[symbol]["POST_CTS"] += 1
                continue
            normalized = canonical_stamp(stamp + timedelta(minutes=1))
            rows_by_symbol[symbol][normalized].append({
                "symbol": symbol,
                "security_id": str(item["security_id"]),
                "timestamp": normalized,
                "source_timestamp": stamp,
                "open": values[0], "high": values[1], "low": values[2], "close": values[3], "volume": values[4],
                "session_class": regime_for(date.fromisoformat(item["from_date"]), item["cas_eligible"]),
                "source_chunk": str(raw_path(item).relative_to(SEALED_ROOT_V2)).replace("\\", "/"),
            })

    per_symbol = {}
    normalized_manifest = {}
    normalized_bytes = 0
    raw_rows = 0
    for item in config["universe"]:
        symbol = item["symbol"]
        unique_rows = []
        for timestamp, rows in sorted(rows_by_symbol[symbol].items()):
            if len(rows) > 1:
                duplicate_by_symbol[symbol] += len(rows)
            else:
                unique_rows.append(rows[0])
        target = NORMALIZED_ROOT / f"{symbol}.parquet"
        table = pa.table({
            "symbol": pa.array([row["symbol"] for row in unique_rows], type=pa.string()),
            "security_id": pa.array([row["security_id"] for row in unique_rows], type=pa.string()),
            "timestamp": pa.array([row["timestamp"] for row in unique_rows], type=pa.timestamp("us", tz="Asia/Kolkata")),
            "source_timestamp": pa.array([row["source_timestamp"] for row in unique_rows], type=pa.timestamp("us", tz="Asia/Kolkata")),
            "open": pa.array([row["open"] for row in unique_rows], type=pa.float64()),
            "high": pa.array([row["high"] for row in unique_rows], type=pa.float64()),
            "low": pa.array([row["low"] for row in unique_rows], type=pa.float64()),
            "close": pa.array([row["close"] for row in unique_rows], type=pa.float64()),
            "volume": pa.array([row["volume"] for row in unique_rows], type=pa.float64()),
            "session_class": pa.array([row["session_class"] for row in unique_rows], type=pa.string()),
            "source_chunk": pa.array([row["source_chunk"] for row in unique_rows], type=pa.string()),
        })
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.with_name(f".{target.name}.tmp")
        pq.write_table(table, temporary, compression="zstd", use_dictionary=["symbol", "security_id", "session_class", "source_chunk"], version="2.6")
        checked = pq.read_table(temporary, columns=["timestamp"], memory_map=False)
        if checked.num_rows != len(unique_rows):
            raise RuntimeError("v2 normalized row validation failed")
        if target.exists():
            target.chmod(stat.S_IREAD | stat.S_IWRITE)
        os.replace(temporary, target)
        set_read_only(target)
        normalized_bytes += target.stat().st_size
        actual = {row["timestamp"] for row in unique_rows}
        expected = set()
        pre_cas_expected = 0
        post_cas_expected = 0
        for day, cas_eligible in expected_dates_by_symbol[symbol]:
            expected_day = {stamp.replace(tzinfo=ZONE) + timedelta(minutes=1) for stamp in raw_grid(day, cas_eligible)}
            expected |= expected_day
            if day < CAS_EFFECTIVE_DATE:
                pre_cas_expected += len(expected_day)
            else:
                post_cas_expected += len(expected_day)
        missing = len(expected - actual - quarantine_expected[symbol])
        quarantined_expected = len(expected & quarantine_expected[symbol])
        per_symbol[symbol] = {
            "security_id": item["security_id"],
            "cas_eligible_2026_08_03": item["cas_eligible_2026_08_03"],
            "raw_rows": raw_rows_by_symbol[symbol],
            "normalized_rows": len(unique_rows),
            "first_timestamp": unique_rows[0]["timestamp"].isoformat() if unique_rows else None,
            "last_timestamp": unique_rows[-1]["timestamp"].isoformat() if unique_rows else None,
            "pre_cas_expected_minutes": pre_cas_expected,
            "post_cas_expected_minutes": post_cas_expected,
            "missing_expected_minutes": missing,
            "quarantined_rows": quarantine_by_symbol[symbol],
            "quarantined_expected_minutes": quarantined_expected,
            "duplicate_rows": duplicate_by_symbol[symbol],
            "excluded_cas_auction_rows": excluded_by_symbol[symbol]["CAS_AUCTION"],
            "excluded_preopen_rows": excluded_by_symbol[symbol]["PREOPEN"],
            "excluded_post_cts_rows": excluded_by_symbol[symbol]["POST_CTS"],
            "structural_status": "PASS" if missing == 0 and quarantined_expected == 0 and duplicate_by_symbol[symbol] == 0 else "SOURCE_GAP",
        }
        normalized_manifest[f"normalized/{symbol}.parquet"] = {"bytes": target.stat().st_size, "sha256": sha256_file(target), "rows": len(unique_rows), "schema": NORMALIZED_COLUMNS}
        raw_rows += raw_rows_by_symbol[symbol]
    return per_symbol, normalized_manifest, normalized_bytes, raw_rows


def write_manifest(config: dict, state: dict, per_symbol: dict, normalized_manifest: dict, normalized_bytes: int) -> tuple[str, int, int]:
    chunks = []
    raw_bytes = 0
    raw_rows = 0
    for item in sorted(state["chunks"].values(), key=lambda value: value["path"]):
        validation = item["validation"]
        chunks.append({
            "path": item["path"], "symbol": item["symbol"], "security_id": item["security_id"],
            "from_date": item["from_date"], "to_date": item["to_date"], "cas_eligible": item["cas_eligible"],
            "regime": regime_for(date.fromisoformat(item["from_date"]), item["cas_eligible"]),
            "bytes": item["bytes"], "sha256": item["sha256"], "row_count": validation["row_count"],
            "schema": validation["column_names"], "first_timestamp": validation["first_timestamp"],
            "last_timestamp": validation["last_timestamp"], "expected_bars": expected_bars_for(date.fromisoformat(item["from_date"]), item["cas_eligible"]),
            "duplicate_timestamps": validation["duplicate_timestamps"], "invalid_or_null_rows": validation["invalid_or_null_rows"],
        })
        raw_bytes += item["bytes"]
        raw_rows += validation["row_count"]
    payload = {
        "manifest_version": "cp5-sealed-structural-manifest-v2-cas-aware",
        "protocol_hash": config["protocol_hash"], "universe_hash": config["universe_hash"],
        "predecessor_protocol_hash": config["predecessor_protocol_hash"],
        "sealed_start": config["sealed_start"], "sealed_end": config["sealed_end"],
        "normalization_version": config["normalization"]["version"], "common_model_window": config["common_model_window"],
        "raw_chunks": chunks, "normalized_files": normalized_manifest, "per_symbol": per_symbol,
        "raw_total_rows": raw_rows, "raw_total_bytes": raw_bytes,
        "normalized_total_rows": sum(item["normalized_rows"] for item in per_symbol.values()),
        "normalized_total_bytes": normalized_bytes, "structural_qc": "PASS", "all_chunks_hash_verified": True,
        "economic_values_displayed": False, "economic_statistics_computed": False, "post_sealed_end_data_accessed": False,
        "seal_state": "SEALED_LOCKED",
    }
    digest = sha256_bytes(canonical(payload))
    atomic_write(MANIFEST_PATH, canonical({**payload, "sealed_corpus_hash_v2": digest, "sealed_corpus_deterministic": "YES"}) + b"\n")
    return digest, raw_bytes, raw_rows


def run(config: dict, limit: int = 0, dry_run: bool = False) -> int:
    for directory in (RAW_ROOT, NORMALIZED_ROOT, MANIFEST_ROOT, LOCK_ROOT):
        directory.mkdir(parents=True, exist_ok=True)
    state = load_state(config)
    current = json.loads(SEAL_STATE_PATH.read_text(encoding="utf-8")) if SEAL_STATE_PATH.exists() else {"state": "SEALED"}
    if current.get("state") == "SEALED_LOCKED":
        print(json.dumps({"state": "SEALED_LOCKED", "manifest": str(MANIFEST_PATH)}, sort_keys=True))
        return 0
    if dry_run:
        pending = sum(item.get("state") != "VERIFIED" for item in state["chunks"].values())
        print(json.dumps({"planned_trading_dates": len(planned_dates(config)), "total_chunks": len(state["chunks"]), "pending_chunks": pending, "state": current.get("state", "SEALED")}, sort_keys=True))
        return 0
    pending = []
    for item in state["chunks"].values():
        path = raw_path(item)
        if item.get("state") == "VERIFIED" and path.exists() and path.stat().st_size == item.get("bytes") and sha256_file(path) == item.get("sha256"):
            continue
        item["state"] = "PENDING"
        pending.append(item)
    if limit > 0:
        pending = pending[:limit]
    update_seal_state("ACQUIRING", config, pending_chunks=len(pending))
    atomic_write(STATE_PATH, canonical(state) + b"\n")
    if pending:
        upload = subprocess.run(["ssh", "nse-vps", f"cat > {WORKER_PATH}"], input=worker_source().encode(), stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False)
        if upload.returncode:
            raise RuntimeError("v2 remote worker upload failed")
        worker = subprocess.Popen(["ssh", "nse-vps", f"/root/nse-engine-v2/.venv/bin/python -u {WORKER_PATH}"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, bufsize=1)
        try:
            ready = json.loads(worker.stdout.readline())
            if not ready.get("worker_ready"):
                raise RuntimeError("v2 Dhan worker was not ready")
            for item in pending:
                key = f"{item['symbol']}|{item['from_date']}|{item['to_date']}"
                item["state"] = "FETCHING"
                atomic_write(STATE_PATH, canonical(state) + b"\n")
                worker.stdin.write(json.dumps({key: item[key] for key in ("symbol", "security_id", "from_date", "to_date")}, separators=(",", ":")) + "\n")
                worker.stdin.flush()
                result = json.loads(worker.stdout.readline())
                if not result.get("ok"):
                    item["state"] = "FAILED_FINAL"
                    atomic_write(STATE_PATH, canonical(state) + b"\n")
                    raise RuntimeError(f"v2 sealed chunk failed: {key}")
                validation = structural_payload_summary(item, result["payload"])
                target, bytes_written, digest = write_raw(item, result)
                item.update({"state": "VERIFIED", "path": str(target.relative_to(SEALED_ROOT_V2)).replace("\\", "/"), "bytes": bytes_written, "sha256": digest, "validation": validation, "auth_refresh_count": result.get("auth_refresh_count", 0)})
                atomic_write(STATE_PATH, canonical(state) + b"\n")
                print(json.dumps({"chunk": key, "status": "VERIFIED", "rows": validation["row_count"], "first_timestamp": validation["first_timestamp"], "last_timestamp": validation["last_timestamp"], "duplicates": validation["duplicate_timestamps"], "invalid_or_null": validation["invalid_or_null_rows"]}, sort_keys=True), flush=True)
        finally:
            try:
                worker.stdin.close()
            except OSError:
                pass
            worker.wait(timeout=120)
            subprocess.run(["ssh", "-o", "BatchMode=yes", "nse-vps", f"rm -f {WORKER_PATH}"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
    if any(item.get("state") != "VERIFIED" for item in state["chunks"].values()):
        raise RuntimeError("v2 acquisition incomplete; not locking")
    update_seal_state("STRUCTURAL_QC", config)
    per_symbol, normalized_manifest, normalized_bytes, _ = build_normalized(config, state)
    if any(item["structural_status"] != "PASS" for item in per_symbol.values()):
        raise RuntimeError("v2 structural QC found a regime-specific gap; not locking")
    sealed_hash, raw_bytes, raw_rows = write_manifest(config, state, per_symbol, normalized_manifest, normalized_bytes)
    for path in RAW_ROOT.rglob("*.json.gz"):
        set_read_only(path)
    update_seal_state("SEALED_LOCKED", config, sealed_corpus_hash_v2=sealed_hash, raw_total_rows=raw_rows, raw_total_bytes=raw_bytes, normalized_total_bytes=normalized_bytes)
    print(json.dumps({"state": "SEALED_LOCKED", "sealed_corpus_hash_v2": sealed_hash, "raw_rows": raw_rows, "raw_bytes": raw_bytes, "normalized_bytes": normalized_bytes, "chunks": len(state["chunks"])}, sort_keys=True))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--limit", type=int, default=0)
    args = parser.parse_args()
    return run(load_config(), limit=args.limit, dry_run=args.dry_run)


if __name__ == "__main__":
    raise SystemExit(main())
