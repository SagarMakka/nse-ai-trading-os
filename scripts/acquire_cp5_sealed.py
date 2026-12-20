"""Acquire and structurally lock the CP5 sealed holdout.

The remote worker is reused only as an authenticated Dhan gateway. This script
never prints or reports economic field values; structural summaries are the
only human-visible output.
"""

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

from nse_v2.cp5_freeze import KNOWN_CLOSURES, OFFICIAL_HOLIDAYS, SPECIAL_SESSIONS, calendar_hash
from nse_v2.cp5_sealed import SEALED_ROOT
from scripts.acquire_cp5_corpus import worker_source


REPO = Path(__file__).resolve().parents[1]
CONFIG = REPO / "config" / "cp5_sealed_holdout_v1.json"
RAW_ROOT = SEALED_ROOT / "raw"
NORMALIZED_ROOT = SEALED_ROOT / "normalized"
MANIFEST_ROOT = SEALED_ROOT / "manifests"
LOCK_ROOT = SEALED_ROOT / "locks"
STATE_PATH = LOCK_ROOT / "acquisition_state.json"
SEAL_STATE_PATH = LOCK_ROOT / "seal_state.json"
MANIFEST_PATH = MANIFEST_ROOT / "cp5_sealed_structural_manifest.json"
WORKER_PATH = "/tmp/cp5_dhan_stream_worker.py"
ZONE = ZoneInfo("Asia/Kolkata")
SOURCE_START = time(9, 15)
SOURCE_END = time(15, 29)
CANONICAL_START = time(9, 16)
CANONICAL_END = time(15, 30)
SEALED_START = date(2026, 7, 10)
SEALED_END = date(2026, 10, 8)
WINDOW_DAYS = 1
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


def planned_windows() -> list[dict]:
    result = []
    cursor = SEALED_START
    index = 0
    while cursor <= SEALED_END:
        end = min(cursor + timedelta(days=WINDOW_DAYS - 1), SEALED_END)
        result.append({"index": index, "from_date": cursor.isoformat(), "to_date": end.isoformat()})
        cursor = end + timedelta(days=1)
        index += 1
    return result


def load_config() -> dict:
    config = json.loads(CONFIG.read_text(encoding="utf-8"))
    expected = {
        "universe_hash": "af271a5efef0f41ea157629553319635538871a884528f67e789d26c2640079b",
        "pre_cutoff_corpus_hash": "24922f42d5da940e5bed3e227cbafa9f35b64f035a9dc49c13044c9aa13fa61f",
        "protocol_hash": "32be43c8f6cda7be64bf12b0ab336414454ebb295f00f8d6535d74a084b99f64",
        "sealed_start": SEALED_START.isoformat(),
        "sealed_end": SEALED_END.isoformat(),
    }
    for key, value in expected.items():
        if config.get(key) != value:
            raise RuntimeError(f"frozen sealed configuration mismatch: {key}")
    if config.get("calendar_hash") != calendar_hash():
        raise RuntimeError("frozen calendar hash mismatch")
    return config


def state_template(config: dict) -> dict:
    chunks = {}
    for window in planned_windows():
        for symbol in config["universe"]:
            key = f"{symbol['symbol']}|{window['from_date']}|{window['to_date']}"
            chunks[key] = {
                **window,
                "symbol": symbol["symbol"],
                "security_id": symbol["security_id"],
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
    if STATE_PATH.exists():
        state = json.loads(STATE_PATH.read_text(encoding="utf-8"))
        if state.get("protocol_hash") != config["protocol_hash"] or state.get("universe_hash") != config["universe_hash"]:
            raise RuntimeError("existing sealed state belongs to a different frozen protocol")
        if set(state.get("chunks", {})) != set(state_template(config)["chunks"]):
            raise RuntimeError("existing sealed state belongs to a different bounded window plan")
        return state
    state = state_template(config)
    atomic_write(STATE_PATH, canonical(state) + b"\n")
    return state


def update_seal_state(state: str, config: dict, **extra) -> None:
    payload = {
        "state": state,
        "economic_access": "BLOCKED",
        "unseal_count": 0,
        "protocol_hash": config["protocol_hash"],
        **extra,
    }
    atomic_write(SEAL_STATE_PATH, canonical(payload) + b"\n")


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
        raise RuntimeError("sealed response schema failure")
    lengths = {key: len(payload[key]) for key in RAW_KEYS}
    if len(set(lengths.values())) != 1:
        raise RuntimeError("sealed response array length mismatch")
    first = None
    last = None
    previous_epoch = None
    invalid = 0
    negative_volume = 0
    duplicates = 0
    out_of_range = 0
    timestamps: list[datetime] = []
    for index, raw_timestamp in enumerate(payload["timestamp"]):
        try:
            stamp = parse_epoch(raw_timestamp)
            values = [float(payload[key][index]) for key in ("open", "high", "low", "close", "volume")]
            is_invalid = not valid_ohlcv(values)
            if values[4] < 0:
                negative_volume += 1
            if is_invalid:
                invalid += 1
            if previous_epoch is not None:
                if int(raw_timestamp) < previous_epoch:
                    raise RuntimeError("sealed source timestamps are out of order")
                if int(raw_timestamp) == previous_epoch:
                    duplicates += 1
            previous_epoch = int(raw_timestamp)
            timestamps.append(stamp)
            first = first or stamp
            last = stamp
            if not SEALED_START <= stamp.date() <= SEALED_END:
                out_of_range += 1
        except (TypeError, ValueError, OverflowError, OSError):
            invalid += 1
    if out_of_range:
        raise RuntimeError("sealed response contains a timestamp outside frozen bounds")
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
        "out_of_range_rows": out_of_range,
    }


def upload_worker() -> None:
    result = subprocess.run(
        ["ssh", "nse-vps", f"cat > {WORKER_PATH}"],
        input=worker_source().encode(),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )
    if result.returncode:
        raise RuntimeError("remote Dhan worker upload failed")


def cleanup_worker() -> None:
    subprocess.run(["ssh", "nse-vps", f"rm -f {WORKER_PATH}"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)


def write_raw(item: dict, result: dict) -> tuple[Path, int, str]:
    payload = {
        "request": {
            "symbol": item["symbol"],
            "security_id": item["security_id"],
            "from_date": item["from_date"],
            "to_date": item["to_date"],
        },
        "response": result["payload"],
    }
    encoded = canonical(payload)
    target = raw_path(item)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(f".{target.name}.tmp")
    with temporary.open("wb") as handle:
        with gzip.GzipFile(fileobj=handle, mode="wb", filename="", mtime=0) as zipped:
            zipped.write(encoded)
    os.replace(temporary, target)
    return target, target.stat().st_size, sha256_file(target)


def read_raw(path: Path) -> tuple[dict, dict]:
    with gzip.open(path, "rt", encoding="utf-8") as handle:
        content = json.load(handle)
    if set(content) != {"request", "response"}:
        raise RuntimeError("sealed raw envelope schema failure")
    return content["request"], content["response"]


def expected_dates() -> list[date]:
    result = []
    cursor = SEALED_START
    while cursor <= SEALED_END:
        if cursor.weekday() < 5 and cursor not in OFFICIAL_HOLIDAYS and cursor not in KNOWN_CLOSURES and cursor not in SPECIAL_SESSIONS:
            result.append(cursor)
        cursor += timedelta(days=1)
    return result


def classify_source(stamp: datetime) -> str:
    if stamp.date() in SPECIAL_SESSIONS:
        return "OTHER_SESSION"
    if stamp.time() < SOURCE_START:
        return "PREOPEN"
    if stamp.time() > SOURCE_END:
        return "POSTCLOSE"
    return "REGULAR"


def expected_grid(day: date) -> list[datetime]:
    cursor = datetime.combine(day, CANONICAL_START, tzinfo=ZONE)
    end = datetime.combine(day, CANONICAL_END, tzinfo=ZONE)
    result = []
    while cursor <= end:
        result.append(cursor)
        cursor += timedelta(minutes=1)
    return result


def build_normalized(config: dict, state: dict) -> tuple[dict, dict, int, int]:
    per_symbol = {}
    rows_by_symbol: dict[str, dict[datetime, list[dict]]] = defaultdict(lambda: defaultdict(list))
    raw_rows_by_symbol = defaultdict(int)
    quarantine_by_symbol = defaultdict(int)
    quarantine_expected_by_symbol: dict[str, set[str]] = defaultdict(set)
    excluded_by_symbol = defaultdict(lambda: {"PREOPEN": 0, "POSTCLOSE": 0, "OTHER_SESSION": 0})
    duplicate_by_symbol = defaultdict(int)

    for item in sorted(state["chunks"].values(), key=lambda value: value["path"] if "path" in value else value["symbol"]):
        path = raw_path(item)
        request, response = read_raw(path)
        if request["symbol"] != item["symbol"] or str(request["security_id"]) != str(item["security_id"]):
            raise RuntimeError("sealed raw identity mismatch")
        summary = structural_payload_summary(item, response)
        raw_rows_by_symbol[item["symbol"]] += summary["row_count"]
        for index, raw_timestamp in enumerate(response["timestamp"]):
            try:
                stamp = parse_epoch(raw_timestamp)
                values = [float(response[key][index]) for key in ("open", "high", "low", "close", "volume")]
            except (TypeError, ValueError, OverflowError, OSError):
                quarantine_by_symbol[item["symbol"]] += 1
                continue
            if not valid_ohlcv(values):
                quarantine_by_symbol[item["symbol"]] += 1
                if classify_source(stamp) == "REGULAR":
                    quarantine_expected_by_symbol[item["symbol"]].add((stamp + timedelta(minutes=1)).isoformat())
                continue
            category = classify_source(stamp)
            if category != "REGULAR":
                excluded_by_symbol[item["symbol"]][category] += 1
                continue
            normalized = stamp + timedelta(minutes=1)
            rows_by_symbol[item["symbol"]][normalized].append({
                "symbol": item["symbol"],
                "security_id": str(item["security_id"]),
                "timestamp": normalized,
                "source_timestamp": stamp,
                "open": values[0],
                "high": values[1],
                "low": values[2],
                "close": values[3],
                "volume": values[4],
                "session_class": "REGULAR_SESSION_CANDIDATE",
                "source_chunk": str(path.relative_to(SEALED_ROOT)).replace("\\", "/"),
            })

    total_normalized_bytes = 0
    normalized_manifest = {}
    expected = expected_dates()
    for symbol in [item["symbol"] for item in config["universe"]]:
        unique_rows = []
        for timestamp, rows in sorted(rows_by_symbol[symbol].items()):
            if len(rows) > 1:
                duplicate_by_symbol[symbol] += len(rows)
                continue
            unique_rows.append(rows[0])
        target = NORMALIZED_ROOT / f"{symbol}.parquet"
        target.parent.mkdir(parents=True, exist_ok=True)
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
        temporary = target.with_name(f".{target.name}.tmp")
        pq.write_table(table, temporary, compression="zstd", use_dictionary=["symbol", "security_id", "session_class", "source_chunk"], write_statistics=True, version="2.6")
        checked = pq.read_table(temporary, columns=["timestamp"], memory_map=False)
        if checked.num_rows != len(unique_rows):
            raise RuntimeError("sealed normalized row validation failed")
        os.replace(temporary, target)
        set_read_only(target)
        bytes_written = target.stat().st_size
        total_normalized_bytes += bytes_written
        actual_by_day = defaultdict(set)
        for row in unique_rows:
            actual_by_day[row["timestamp"].date()].add(row["timestamp"])
        missing_expected = 0
        quarantined_expected = 0
        for day in expected:
            grid = set(expected_grid(day))
            actual = actual_by_day[day]
            quarantined = {datetime.fromisoformat(value) for value in quarantine_expected_by_symbol[symbol] if value.startswith(day.isoformat())}
            quarantined_expected += len(grid & quarantined)
            missing_expected += len(grid - actual - quarantined)
        normalized_manifest[f"normalized/{symbol}.parquet"] = {
            "bytes": bytes_written,
            "sha256": sha256_file(target),
            "rows": len(unique_rows),
            "schema": NORMALIZED_COLUMNS,
        }
        per_symbol[symbol] = {
            "security_id": next(item["security_id"] for item in config["universe"] if item["symbol"] == symbol),
            "raw_rows": raw_rows_by_symbol[symbol],
            "valid_regular_rows": len(unique_rows),
            "quarantined_rows": quarantine_by_symbol[symbol],
            "excluded_preopen_rows": excluded_by_symbol[symbol]["PREOPEN"],
            "excluded_postclose_rows": excluded_by_symbol[symbol]["POSTCLOSE"],
            "excluded_other_session_rows": excluded_by_symbol[symbol]["OTHER_SESSION"],
            "duplicate_rows": duplicate_by_symbol[symbol],
            "first_timestamp": unique_rows[0]["timestamp"].isoformat() if unique_rows else None,
            "last_timestamp": unique_rows[-1]["timestamp"].isoformat() if unique_rows else None,
            "missing_expected_minutes": missing_expected,
            "quarantined_expected_minutes": quarantined_expected,
            "expected_regular_minutes": len(expected) * 375,
            "structural_status": "PASS" if missing_expected == 0 and duplicate_by_symbol[symbol] == 0 else "SOURCE_GAP",
        }
    return per_symbol, normalized_manifest, total_normalized_bytes, sum(item["raw_rows"] for item in per_symbol.values())


def write_manifest(config: dict, state: dict, per_symbol: dict, normalized_manifest: dict, normalized_bytes: int) -> tuple[str, int, int]:
    raw_chunks = []
    raw_bytes = 0
    raw_rows = 0
    for item in sorted(state["chunks"].values(), key=lambda value: value["path"]):
        raw_chunks.append({
            "path": item["path"],
            "symbol": item["symbol"],
            "security_id": item["security_id"],
            "from_date": item["from_date"],
            "to_date": item["to_date"],
            "bytes": item["bytes"],
            "sha256": item["sha256"],
            "row_count": item["validation"]["row_count"],
            "schema": item["validation"]["column_names"],
            "first_timestamp": item["validation"]["first_timestamp"],
            "last_timestamp": item["validation"]["last_timestamp"],
            "duplicate_timestamps": item["validation"]["duplicate_timestamps"],
            "invalid_or_null_rows": item["validation"]["invalid_or_null_rows"],
            "structural_status": "PASS",
        })
        raw_bytes += item["bytes"]
        raw_rows += item["validation"]["row_count"]
    payload = {
        "manifest_version": "cp5-sealed-structural-manifest-v1",
        "protocol_hash": config["protocol_hash"],
        "universe_hash": config["universe_hash"],
        "pre_cutoff_corpus_hash": config["pre_cutoff_corpus_hash"],
        "sealed_start": config["sealed_start"],
        "sealed_end": config["sealed_end"],
        "calendar_hash": config["calendar_hash"],
        "normalization_version": config["normalization_policy"]["version"],
        "raw_storage": "deterministic gzip JSON exact response envelope, gzip mtime=0",
        "raw_chunks": raw_chunks,
        "normalized_files": normalized_manifest,
        "per_symbol": per_symbol,
        "raw_total_rows": raw_rows,
        "raw_total_bytes": raw_bytes,
        "normalized_total_rows": sum(item["valid_regular_rows"] for item in per_symbol.values()),
        "normalized_total_bytes": normalized_bytes,
        "structural_qc": "PASS",
        "all_chunks_hash_verified": True,
        "economic_values_displayed": False,
        "economic_statistics_computed": False,
        "post_sealed_end_data_accessed": False,
        "seal_state": "SEALED_LOCKED",
    }
    digest = sha256_bytes(canonical(payload))
    manifest = {**payload, "sealed_corpus_hash": digest, "sealed_corpus_deterministic": "YES"}
    atomic_write(MANIFEST_PATH, canonical(manifest) + b"\n")
    return digest, raw_bytes, raw_rows


def run(config: dict, limit: int = 0, dry_run: bool = False) -> int:
    for directory in (RAW_ROOT, NORMALIZED_ROOT, MANIFEST_ROOT, LOCK_ROOT):
        directory.mkdir(parents=True, exist_ok=True)
    state = load_state(config)
    current_state = json.loads(SEAL_STATE_PATH.read_text(encoding="utf-8")) if SEAL_STATE_PATH.exists() else {"state": "SEALED"}
    if current_state.get("state") == "SEALED_LOCKED":
        print(json.dumps({"state": "SEALED_LOCKED", "manifest": str(MANIFEST_PATH), "sealed_data_acquired": True}, sort_keys=True))
        return 0
    if dry_run:
        pending = sum(1 for item in state["chunks"].values() if item.get("state") != "VERIFIED")
        print(json.dumps({"planned_windows": len(planned_windows()), "total_chunks": len(state["chunks"]), "pending_chunks": pending, "state": current_state.get("state", "SEALED")}, sort_keys=True))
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
    if not pending:
        update_seal_state("STRUCTURAL_QC", config)
    else:
        upload_worker()
        worker = subprocess.Popen(
            ["ssh", "nse-vps", f"/root/nse-engine-v2/.venv/bin/python -u {WORKER_PATH}"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, bufsize=1,
        )
        try:
            ready_line = worker.stdout.readline()
            ready = json.loads(ready_line)
            if not ready.get("worker_ready"):
                raise RuntimeError("remote Dhan worker was not ready")
            for position, item in enumerate(pending, 1):
                key = f"{item['symbol']}|{item['from_date']}|{item['to_date']}"
                item["state"] = "FETCHING"
                atomic_write(STATE_PATH, canonical(state) + b"\n")
                worker.stdin.write(json.dumps({"symbol": item["symbol"], "security_id": item["security_id"], "from_date": item["from_date"], "to_date": item["to_date"]}, separators=(",", ":")) + "\n")
                worker.stdin.flush()
                result = json.loads(worker.stdout.readline())
                if not result.get("ok"):
                    item["state"] = "FAILED_FINAL"
                    atomic_write(STATE_PATH, canonical(state) + b"\n")
                    raise RuntimeError(f"sealed chunk failed: {key}")
                validation = structural_payload_summary(item, result["payload"])
                target, bytes_written, digest = write_raw(item, result)
                item.update({
                    "state": "VERIFIED",
                    "path": str(target.relative_to(SEALED_ROOT)).replace("\\", "/"),
                    "bytes": bytes_written,
                    "sha256": digest,
                    "validation": validation,
                    "auth_refresh_count": result.get("auth_refresh_count", 0),
                })
                atomic_write(STATE_PATH, canonical(state) + b"\n")
                print(json.dumps({"chunk": key, "status": "VERIFIED", "bytes": bytes_written, "rows": validation["row_count"], "first_timestamp": validation["first_timestamp"], "last_timestamp": validation["last_timestamp"], "duplicates": validation["duplicate_timestamps"], "invalid_or_null": validation["invalid_or_null_rows"]}, sort_keys=True), flush=True)
        finally:
            try:
                worker.stdin.close()
            except OSError:
                pass
            worker.wait(timeout=120)
            cleanup_worker()
    if any(item.get("state") != "VERIFIED" for item in state["chunks"].values()):
        raise RuntimeError("sealed acquisition incomplete; not locking")
    update_seal_state("STRUCTURAL_QC", config)
    per_symbol, normalized_manifest, normalized_bytes, _ = build_normalized(config, state)
    if any(item["structural_status"] != "PASS" for item in per_symbol.values()):
        raise RuntimeError("sealed structural QC found missing, duplicate, or quarantined expected bars; not locking")
    sealed_hash, raw_bytes, raw_rows = write_manifest(config, state, per_symbol, normalized_manifest, normalized_bytes)
    for path in RAW_ROOT.rglob("*.json.gz"):
        set_read_only(path)
    update_seal_state("SEALED_LOCKED", config, sealed_corpus_hash=sealed_hash, raw_total_rows=raw_rows, raw_total_bytes=raw_bytes, normalized_total_bytes=normalized_bytes)
    print(json.dumps({"state": "SEALED_LOCKED", "sealed_corpus_hash": sealed_hash, "raw_rows": raw_rows, "raw_bytes": raw_bytes, "normalized_bytes": normalized_bytes, "chunks": len(state["chunks"])}, sort_keys=True))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--limit", type=int, default=0)
    args = parser.parse_args()
    return run(load_config(), limit=args.limit, dry_run=args.dry_run)


if __name__ == "__main__":
    raise SystemExit(main())
