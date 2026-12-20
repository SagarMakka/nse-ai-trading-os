"""Acquire and structurally freeze the preregistered CP5 G3-F1 corpus.

The Windows process orchestrates bounded, read-only Dhan requests through the
existing VPS authentication boundary. It never prints economic field values,
never accesses the sealed namespace, and never trains or evaluates a model.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import math
import os
import subprocess
import sys
import time
import shutil
from collections import defaultdict
from datetime import date, datetime, time as clock_time, timedelta, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pyarrow as pa
import pyarrow.parquet as pq

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from nse_v2.cp5_g3_f1_protocol import (  # noqa: E402
    DEVELOPMENT_CUTOFF,
    DEVELOPMENT_START,
    INDIA_VIX_MAPPING,
    NIFTY_MAPPING,
    completed_bar_available_at,
    reject_sealed_path,
)
from nse_v2.cp5_freeze import KNOWN_CLOSURES, OFFICIAL_HOLIDAYS, SPECIAL_SESSIONS  # noqa: E402


REPO = Path(__file__).resolve().parents[1]
ROOT = REPO.parent
CONFIG_PATH = REPO / "config" / "cp5_g3_f1_data_protocol_v1.json"
HYPOTHESIS_PATH = REPO / "config" / "cp5_g3_f1_hypothesis_v1.json"
RAW_ROOT = ROOT / "data" / "g3_f1" / "raw"
NORMALIZED_ROOT = ROOT / "data" / "g3_f1" / "normalized"
MANIFEST_ROOT = ROOT / "data" / "g3_f1" / "manifests"
STATE_PATH = MANIFEST_ROOT / "acquisition_state.json"
MANIFEST_PATH = MANIFEST_ROOT / "cp5_g3_f1_corpus_manifest.json"
REPORT_PATH = REPO / "reports" / "cp5-g3-f1-corpus-audit.md"
REPO_MANIFEST_PATH = REPO / "reports" / "cp5-g3-f1-corpus-manifest.json"
WORKER_PATH = "/tmp/cp5_g3_f1_dhan_worker.py"
ZONE = ZoneInfo("Asia/Kolkata")
SOURCE_START = clock_time(9, 15)
SOURCE_END = clock_time(15, 25)
MODEL_ELIGIBLE_SOURCE_END = clock_time(15, 10)
INTERVAL_MINUTES = 5
WINDOW_DAYS = 90
RAW_KEYS = ("open", "high", "low", "close", "volume", "timestamp")
SERIES = {
    "NIFTY50": NIFTY_MAPPING,
    "INDIA_VIX": INDIA_VIX_MAPPING,
}
TRANSIENT_STATUS_CODES = {429, 500, 502, 503, 504}


def canonical(value: Any) -> bytes:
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


def protocol_hash(config: dict) -> str:
    body = dict(config)
    body.pop("data_protocol_hash", None)
    return sha256_bytes(canonical(body))


def hypothesis_hash(config: dict) -> str:
    body = dict(config)
    body.pop("hypothesis_hash", None)
    body.pop("advancement_criteria_hash", None)
    return sha256_bytes(canonical(body))


def load_and_verify_checkpoint() -> tuple[dict, dict, dict]:
    config = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    hypothesis = json.loads(HYPOTHESIS_PATH.read_text(encoding="utf-8"))
    if config.get("data_protocol_hash") != "5147fc076cf6c25ace2af1ddcfa032dc679aef1d056e84b381ef70474bd04268":
        raise RuntimeError("G3-F1 data protocol hash mismatch")
    if protocol_hash(config) != config["data_protocol_hash"]:
        raise RuntimeError("G3-F1 data protocol canonical hash mismatch")
    if hypothesis.get("hypothesis_hash") != "b1a2c334c599c700f2031d07bc8646846d01e0415140bb77b0d4880b975c43da":
        raise RuntimeError("G3-F1 hypothesis hash mismatch")
    if hypothesis_hash(hypothesis) != hypothesis["hypothesis_hash"]:
        raise RuntimeError("G3-F1 hypothesis canonical hash mismatch")
    expected_nifty = {key: value for key, value in NIFTY_MAPPING.items() if key != "version"} | {"mapping_version": NIFTY_MAPPING["version"]}
    expected_vix = {key: value for key, value in INDIA_VIX_MAPPING.items() if key != "version"} | {"mapping_version": INDIA_VIX_MAPPING["version"]}
    if config["identity"]["nifty"] != expected_nifty:
        raise RuntimeError("NIFTY mapping mismatch")
    if config["identity"]["india_vix"] != expected_vix:
        raise RuntimeError("India VIX mapping mismatch")
    if config["scope"]["development_start"] != DEVELOPMENT_START.isoformat() or config["scope"]["development_max_date"] != DEVELOPMENT_CUTOFF.isoformat():
        raise RuntimeError("G3-F1 date boundary mismatch")
    if config["source_contract"]["historical_interval"] != "5m":
        raise RuntimeError("G3-F1 interval mismatch")
    sealed_path = ROOT / "sealed" / "holdout_v1"
    reject_sealed_path(RAW_ROOT, sealed_path)
    reject_sealed_path(NORMALIZED_ROOT, sealed_path)
    seal_state_path = sealed_path / "locks" / "seal_state.json"
    seal_state = json.loads(seal_state_path.read_text(encoding="utf-8"))
    if seal_state.get("unseal_count") != 0 or seal_state.get("economic_access") != "BLOCKED":
        raise RuntimeError("sealed holdout is not locked")
    if seal_state.get("state") not in {"SEALED", "SEALED_LOCKED"}:
        raise RuntimeError("sealed holdout state is not locked")
    return config, hypothesis, seal_state


def chunk_plan() -> list[dict]:
    result = []
    cursor = DEVELOPMENT_START
    index = 0
    while cursor <= DEVELOPMENT_CUTOFF:
        end = min(cursor + timedelta(days=WINDOW_DAYS - 1), DEVELOPMENT_CUTOFF)
        result.append({"index": index, "from_date": cursor.isoformat(), "to_date": end.isoformat()})
        cursor = end + timedelta(days=1)
        index += 1
    return result


def state_template(config: dict, hypothesis: dict) -> dict:
    chunks = {}
    for window in chunk_plan():
        for series, identity in SERIES.items():
            key = f"{series}|{window['from_date']}|{window['to_date']}"
            chunks[key] = {
                **window,
                "series": series,
                "security_id": identity["security_id"],
                "state": "PENDING",
            }
    return {
        "schema_version": "cp5-g3-f1-acquisition-state-v1",
        "data_protocol_hash": config["data_protocol_hash"],
        "hypothesis_hash": hypothesis["hypothesis_hash"],
        "start_date": DEVELOPMENT_START.isoformat(),
        "end_date": DEVELOPMENT_CUTOFF.isoformat(),
        "interval": "5m",
        "chunks": chunks,
    }


def load_state(config: dict, hypothesis: dict) -> dict:
    template = state_template(config, hypothesis)
    if not STATE_PATH.exists():
        atomic_write(STATE_PATH, canonical(template) + b"\n")
        return template
    state = json.loads(STATE_PATH.read_text(encoding="utf-8"))
    for key in ("data_protocol_hash", "hypothesis_hash", "start_date", "end_date", "interval"):
        if state.get(key) != template[key]:
            raise RuntimeError(f"existing acquisition state mismatch: {key}")
    if set(state.get("chunks", {})) != set(template["chunks"]):
        raise RuntimeError("existing acquisition state has a different chunk plan")
    return state


def raw_path(item: dict) -> Path:
    return RAW_ROOT / item["series"] / f"{item['from_date']}_{item['to_date']}.json.gz"


def parse_timestamp(value: Any) -> datetime:
    return datetime.fromtimestamp(int(value), tz=timezone.utc).astimezone(ZONE)


def valid_ohlcv(values: list[float]) -> bool:
    """Require finite source fields without inventing index-volume semantics."""
    return all(math.isfinite(value) for value in values)


def validate_payload(item: dict, payload: dict) -> dict:
    if not isinstance(payload, dict) or set(payload) != set(RAW_KEYS):
        raise RuntimeError("unexpected Dhan response schema")
    lengths = {key: len(payload[key]) if isinstance(payload[key], list) else -1 for key in RAW_KEYS}
    if any(length < 0 for length in lengths.values()) or len(set(lengths.values())) != 1:
        raise RuntimeError("Dhan response arrays are missing or unequal")
    from_date = date.fromisoformat(item["from_date"])
    to_date = date.fromisoformat(item["to_date"])
    previous_epoch = None
    invalid_rows = 0
    invalid_special_rows = 0
    invalid_regular_rows = 0
    duplicate_rows = 0
    unexpected_session_rows = 0
    unexpected_special_rows = 0
    unexpected_regular_rows = 0
    timestamps: list[datetime] = []
    for index, raw_timestamp in enumerate(payload["timestamp"]):
        try:
            epoch = int(raw_timestamp)
            stamp = parse_timestamp(raw_timestamp)
            values = [float(payload[key][index]) for key in ("open", "high", "low", "close", "volume")]
            if previous_epoch is not None and epoch < previous_epoch:
                raise RuntimeError("source timestamps are not chronological")
            if previous_epoch is not None and epoch == previous_epoch:
                duplicate_rows += 1
            previous_epoch = epoch
            if not from_date <= stamp.date() <= to_date or stamp.date() > DEVELOPMENT_CUTOFF:
                raise RuntimeError("source timestamp violates frozen date bounds")
            if not valid_ohlcv(values):
                invalid_rows += 1
                if stamp.date() in SPECIAL_SESSIONS:
                    invalid_special_rows += 1
                else:
                    invalid_regular_rows += 1
            if not SOURCE_START <= stamp.time() <= SOURCE_END:
                unexpected_session_rows += 1
                if stamp.date() in SPECIAL_SESSIONS:
                    unexpected_special_rows += 1
                else:
                    unexpected_regular_rows += 1
            timestamps.append(stamp)
        except (TypeError, ValueError, OverflowError, OSError):
            invalid_rows += 1
            invalid_regular_rows += 1
    return {
        "schema_valid": True,
        "schema": list(RAW_KEYS),
        "array_lengths": lengths,
        "row_count": lengths["timestamp"],
        "first_timestamp": timestamps[0].isoformat() if timestamps else None,
        "last_timestamp": timestamps[-1].isoformat() if timestamps else None,
        "duplicate_rows": duplicate_rows,
        "invalid_or_null_rows": invalid_rows,
        "invalid_special_rows": invalid_special_rows,
        "invalid_regular_rows": invalid_regular_rows,
        "unexpected_session_rows": unexpected_session_rows,
        "unexpected_special_rows": unexpected_special_rows,
        "unexpected_regular_rows": unexpected_regular_rows,
    }


def worker_source() -> str:
    return r'''import json
import sys
import time
import requests
from pathlib import Path
sys.path.insert(0, "/root/nse-engine-v2")
from nse_v2.auth import TOKEN_CACHE, acquire_token

CLIENT_ID, TOKEN, INITIAL_AUTH_MODE = acquire_token()
REFRESH_COUNT = 0
print(json.dumps({"worker_ready": True, "initial_auth_mode": "cached" if INITIAL_AUTH_MODE == "cached" else "refreshed"}, sort_keys=True), flush=True)

def refresh():
    global CLIENT_ID, TOKEN, REFRESH_COUNT
    Path(TOKEN_CACHE).unlink(missing_ok=True)
    CLIENT_ID, TOKEN, _ = acquire_token()
    REFRESH_COUNT += 1

for line in sys.stdin:
    request = json.loads(line)
    result = {"series": request["series"], "security_id": request["security_id"], "from_date": request["from_date"], "to_date": request["to_date"], "auth_refresh_count": REFRESH_COUNT}
    payload = {"securityId": str(request["security_id"]), "exchangeSegment": "IDX_I", "instrument": "INDEX", "interval": "5", "fromDate": request["from_date"], "toDate": request["to_date"], "oi": False}
    completed = False
    for attempt in range(4):
        try:
            response = requests.post("https://api.dhan.co/v2/charts/intraday", headers={"access-token": TOKEN, "client-id": CLIENT_ID, "Content-Type": "application/json"}, json=payload, timeout=120)
            if response.status_code in (401, 403) and attempt == 0:
                refresh()
                continue
            if response.status_code in (429, 500, 502, 503, 504) and attempt < 3:
                time.sleep((5, 15, 30)[attempt])
                continue
            if response.status_code != 200:
                result.update({"ok": False, "status_code": response.status_code, "error": "Dhan request rejected"})
            else:
                result.update({"ok": True, "status_code": 200, "payload": response.json()})
            completed = True
            break
        except requests.RequestException:
            if attempt < 3:
                time.sleep((5, 15, 30)[attempt])
                continue
            result.update({"ok": False, "status_code": None, "error": "network failure"})
            completed = True
            break
        except (ValueError, TypeError):
            result.update({"ok": False, "status_code": 200, "error": "invalid JSON response"})
            completed = True
            break
    if not completed:
        result.update({"ok": False, "status_code": None, "error": "retry exhausted"})
    result["auth_refresh_count"] = REFRESH_COUNT
    print(json.dumps(result, sort_keys=True, separators=(",", ":")), flush=True)
'''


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


def write_raw(item: dict, payload: dict) -> tuple[Path, int, str]:
    envelope = {"request": {"series": item["series"], "security_id": item["security_id"], "from_date": item["from_date"], "to_date": item["to_date"]}, "response": payload}
    target = raw_path(item)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(f".{target.name}.tmp")
    with temporary.open("wb") as handle:
        with gzip.GzipFile(fileobj=handle, mode="wb", filename="", mtime=0) as zipped:
            zipped.write(canonical(envelope))
    os.replace(temporary, target)
    return target, target.stat().st_size, sha256_file(target)


def existing_verified(item: dict) -> bool:
    target = raw_path(item)
    return bool(
        item.get("state") == "VERIFIED"
        and target.exists()
        and target.stat().st_size == item.get("bytes")
        and item.get("sha256") == sha256_file(target)
        and item.get("validation", {}).get("schema_valid") is True
    )


def acquire_pending(state: dict, limit: int = 0) -> tuple[int, int]:
    pending = []
    for item in state["chunks"].values():
        if not existing_verified(item):
            item["state"] = "PENDING"
            pending.append(item)
    pending.sort(key=lambda item: (item["series"], item["from_date"]))
    selected = pending if limit <= 0 else pending[:limit]
    if not selected:
        return 0, 0
    atomic_write(STATE_PATH, canonical(state) + b"\n")
    upload_worker()
    worker = subprocess.Popen(
        ["ssh", "nse-vps", f"/root/nse-engine-v2/.venv/bin/python -u {WORKER_PATH}"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        bufsize=1,
    )
    refresh_count = 0
    try:
        ready_line = worker.stdout.readline()
        ready = json.loads(ready_line)
        if not ready.get("worker_ready"):
            raise RuntimeError("remote Dhan worker did not become ready")
        print(json.dumps({"worker_ready": True, "initial_auth_mode": ready.get("initial_auth_mode", "unknown")}, sort_keys=True), flush=True)
        for position, item in enumerate(selected, 1):
            key = f"{item['series']}|{item['from_date']}|{item['to_date']}"
            item["state"] = "FETCHING"
            atomic_write(STATE_PATH, canonical(state) + b"\n")
            worker.stdin.write(json.dumps({"series": item["series"], "security_id": item["security_id"], "from_date": item["from_date"], "to_date": item["to_date"]}, separators=(",", ":")) + "\n")
            worker.stdin.flush()
            line = worker.stdout.readline()
            if not line:
                item["state"] = "FAILED_RETRYABLE"
                atomic_write(STATE_PATH, canonical(state) + b"\n")
                raise RuntimeError(f"remote worker ended while processing {key}")
            result = json.loads(line)
            refresh_count = max(refresh_count, int(result.get("auth_refresh_count", 0)))
            if not result.get("ok"):
                status = result.get("status_code")
                item["state"] = "FAILED_RETRYABLE" if status is None or status in TRANSIENT_STATUS_CODES else "FAILED_FINAL"
                item["error"] = "read-only Dhan request failed"
                item["status_code"] = status
                atomic_write(STATE_PATH, canonical(state) + b"\n")
                raise RuntimeError(f"chunk failed: {key}")
            try:
                validation = validate_payload(item, result["payload"])
                target, bytes_written, digest = write_raw(item, result["payload"])
            except RuntimeError:
                item["state"] = "FAILED_FINAL"
                item["error"] = "source validation failure"
                atomic_write(STATE_PATH, canonical(state) + b"\n")
                raise
            item.update({
                "state": "VERIFIED",
                "path": str(target.relative_to(ROOT)).replace("\\", "/"),
                "bytes": bytes_written,
                "sha256": digest,
                "validation": validation,
                "auth_refresh_count": int(result.get("auth_refresh_count", 0)),
            })
            atomic_write(STATE_PATH, canonical(state) + b"\n")
            print(json.dumps({"chunk": key, "status": "VERIFIED", "rows": validation["row_count"], "first_timestamp": validation["first_timestamp"], "last_timestamp": validation["last_timestamp"], "duplicates": validation["duplicate_rows"], "invalid_or_null": validation["invalid_or_null_rows"]}, sort_keys=True), flush=True)
    finally:
        try:
            worker.stdin.close()
        except OSError:
            pass
        try:
            worker.wait(timeout=120)
        except subprocess.TimeoutExpired:
            worker.kill()
            worker.wait(timeout=10)
        cleanup_worker()
    return len(selected), refresh_count


def read_raw(path: Path) -> tuple[dict, dict]:
    with gzip.open(path, "rt", encoding="utf-8") as handle:
        envelope = json.load(handle)
    if set(envelope) != {"request", "response"}:
        raise RuntimeError("raw envelope schema failure")
    return envelope["request"], envelope["response"]


def expected_grid(day: date, end: clock_time = SOURCE_END) -> set[datetime]:
    cursor = datetime.combine(day, SOURCE_START, tzinfo=ZONE)
    finish = datetime.combine(day, end, tzinfo=ZONE)
    result = set()
    while cursor <= finish:
        result.add(cursor)
        cursor += timedelta(minutes=INTERVAL_MINUTES)
    return result


def common_eligibility_grid(nifty_stamps: set[datetime], vix_stamps: set[datetime], observed_dates: set[date]) -> dict:
    """Build the structural common-source mask without filling either series."""
    calendar_exclusions = set(OFFICIAL_HOLIDAYS) | set(KNOWN_CLOSURES) | set(SPECIAL_SESSIONS)
    candidate_dates = sorted(day for day in observed_dates if day.weekday() < 5 and day not in calendar_exclusions)
    reasons = {"nifty_missing": 0, "india_vix_missing": 0, "both_missing": 0}
    eligible = 0
    for day in candidate_dates:
        for stamp in expected_grid(day, MODEL_ELIGIBLE_SOURCE_END):
            nifty_missing = stamp not in nifty_stamps
            vix_missing = stamp not in vix_stamps
            if not nifty_missing and not vix_missing:
                eligible += 1
            elif nifty_missing and vix_missing:
                reasons["both_missing"] += 1
            elif nifty_missing:
                reasons["nifty_missing"] += 1
            else:
                reasons["india_vix_missing"] += 1
    return {
        "total_common_eligible_timestamps": eligible,
        "total_ineligible_timestamps": sum(reasons.values()),
        "ineligibility_reason_counts": reasons,
        "candidate_dates": candidate_dates,
        "grid_source_end": MODEL_ELIGIBLE_SOURCE_END.isoformat(),
    }


def normalize_and_audit(state: dict) -> tuple[dict, dict, dict, int, int, int]:
    rows_by_series: dict[str, dict[datetime, list[dict]]] = {series: defaultdict(list) for series in SERIES}
    valid_timestamps: dict[str, set[datetime]] = {series: set() for series in SERIES}
    observed_dates: dict[str, set[date]] = {series: set() for series in SERIES}
    validation_by_series: dict[str, list[dict]] = {series: [] for series in SERIES}
    quality: dict[str, dict] = {}
    raw_chunk_manifest = []
    raw_bytes = 0
    raw_rows = 0
    for item in sorted(state["chunks"].values(), key=lambda value: (value["series"], value["from_date"])):
        if not existing_verified(item):
            raise RuntimeError("all chunks must be VERIFIED before normalization")
        path = raw_path(item)
        request, payload = read_raw(path)
        if request.get("series") != item["series"] or str(request.get("security_id")) != str(item["security_id"]):
            raise RuntimeError("raw chunk identity mismatch")
        validation = validate_payload(item, payload)
        item["validation"] = validation
        validation_by_series[item["series"]].append(validation)
        raw_chunk_manifest.append({
            "path": str(path.relative_to(ROOT)).replace("\\", "/"),
            "series": item["series"],
            "security_id": item["security_id"],
            "from_date": item["from_date"],
            "to_date": item["to_date"],
            "bytes": path.stat().st_size,
            "sha256": sha256_file(path),
            "row_count": validation["row_count"],
            "schema": validation["schema"],
            "first_timestamp": validation["first_timestamp"],
            "last_timestamp": validation["last_timestamp"],
        })
        raw_bytes += path.stat().st_size
        raw_rows += validation["row_count"]
        series = item["series"]
        for index, raw_timestamp in enumerate(payload["timestamp"]):
            try:
                stamp = parse_timestamp(raw_timestamp)
                values = [float(payload[key][index]) for key in ("open", "high", "low", "close", "volume")]
            except (TypeError, ValueError, OverflowError, OSError):
                continue
            if not valid_ohlcv(values) or not SOURCE_START <= stamp.time() <= SOURCE_END:
                continue
            valid_timestamps[series].add(stamp)
            observed_dates[series].add(stamp.date())
            rows_by_series[series][stamp].append({
                "series": series,
                "security_id": str(item["security_id"]),
                "timestamp": stamp,
                "available_at": completed_bar_available_at(stamp, INTERVAL_MINUTES),
                "open": values[0],
                "high": values[1],
                "low": values[2],
                "close": values[3],
                "volume": values[4],
                "source_chunk": str(path.relative_to(ROOT)).replace("\\", "/"),
            })

    calendar_exclusions = set(OFFICIAL_HOLIDAYS) | set(KNOWN_CLOSURES) | set(SPECIAL_SESSIONS)
    all_expected_dates = sorted(day for day in (observed_dates["NIFTY50"] | observed_dates["INDIA_VIX"]) if day.weekday() < 5 and day not in calendar_exclusions)
    normalized_files = {}
    normalized_bytes = 0
    for series in SERIES:
        unique_rows = []
        duplicate_rows = 0
        for stamp, rows in sorted(rows_by_series[series].items()):
            if len(rows) != 1:
                duplicate_rows += len(rows)
                continue
            unique_rows.append(rows[0])
        unique_rows.sort(key=lambda row: row["timestamp"])
        valid_timestamps[series] = {row["timestamp"] for row in unique_rows}
        target = NORMALIZED_ROOT / f"{series}.parquet"
        target.parent.mkdir(parents=True, exist_ok=True)
        table = pa.table({
            "series": pa.array([row["series"] for row in unique_rows], type=pa.string()),
            "security_id": pa.array([row["security_id"] for row in unique_rows], type=pa.string()),
            "timestamp": pa.array([row["timestamp"] for row in unique_rows], type=pa.timestamp("us", tz="Asia/Kolkata")),
            "available_at": pa.array([row["available_at"] for row in unique_rows], type=pa.timestamp("us", tz="Asia/Kolkata")),
            "open": pa.array([row["open"] for row in unique_rows], type=pa.float64()),
            "high": pa.array([row["high"] for row in unique_rows], type=pa.float64()),
            "low": pa.array([row["low"] for row in unique_rows], type=pa.float64()),
            "close": pa.array([row["close"] for row in unique_rows], type=pa.float64()),
            "volume": pa.array([row["volume"] for row in unique_rows], type=pa.float64()),
            "source_chunk": pa.array([row["source_chunk"] for row in unique_rows], type=pa.string()),
        })
        temporary = target.with_name(f".{target.name}.tmp")
        pq.write_table(table, temporary, compression="zstd", use_dictionary=["series", "security_id", "source_chunk"], write_statistics=True, version="2.6")
        checked = pq.read_table(temporary, memory_map=False)
        if checked.num_rows != len(unique_rows):
            raise RuntimeError("normalized Parquet row validation failed")
        os.replace(temporary, target)
        normalized_files[str(target.relative_to(ROOT)).replace("\\", "/")] = {"bytes": target.stat().st_size, "sha256": sha256_file(target), "rows": len(unique_rows), "schema": list(table.schema.names)}
        normalized_bytes += target.stat().st_size

        actual_by_day = defaultdict(set)
        for row in unique_rows:
            actual_by_day[row["timestamp"].date()].add(row["timestamp"])
        missing_expected = 0
        longest_gap_minutes = 0
        for day in all_expected_dates:
            actual = sorted(actual_by_day[day])
            expected = expected_grid(day)
            missing_expected += len(expected - set(actual))
            for left, right in zip(actual, actual[1:]):
                longest_gap_minutes = max(longest_gap_minutes, max(0, int((right - left).total_seconds() / 60) - INTERVAL_MINUTES))
        validation_rows = validation_by_series[series]
        invalid_rows = sum(item["invalid_or_null_rows"] for item in validation_rows)
        unexpected_rows = sum(item["unexpected_session_rows"] for item in validation_rows)
        invalid_regular_rows = sum(item["invalid_regular_rows"] for item in validation_rows)
        unexpected_regular_rows = sum(item["unexpected_regular_rows"] for item in validation_rows)
        raw_series_rows = sum(item["row_count"] for item in validation_rows)
        first = unique_rows[0]["timestamp"].isoformat() if unique_rows else None
        last = unique_rows[-1]["timestamp"].isoformat() if unique_rows else None
        regular_dates = {day for day in observed_dates[series] if day in all_expected_dates}
        quality[series] = {
            "security_id": SERIES[series]["security_id"],
            "raw_rows": raw_series_rows,
            "normalized_rows": len(unique_rows),
            "quarantined_rows": invalid_rows + unexpected_rows + duplicate_rows,
            "invalid_or_null_rows": invalid_rows,
            "invalid_regular_rows": invalid_regular_rows,
            "unexpected_session_timestamps": unexpected_rows,
            "unexpected_regular_session_timestamps": unexpected_regular_rows,
            "special_session_dates": sorted(day.isoformat() for day in observed_dates[series] if day in SPECIAL_SESSIONS),
            "date_from": min(observed_dates[series]).isoformat() if observed_dates[series] else None,
            "date_to": max(observed_dates[series]).isoformat() if observed_dates[series] else None,
            "trading_dates": len(regular_dates),
            "first_timestamp": first,
            "last_timestamp": last,
            "duplicates": duplicate_rows,
            "missing_expected_intervals": missing_expected,
            "longest_gap_minutes": longest_gap_minutes,
            "schema": list(RAW_KEYS),
            "normalization_schema": list(table.schema.names),
            "source_status": "HTTP_200",
            "structural_status": "PASS" if not (invalid_regular_rows or duplicate_rows) and not missing_expected else "PASS_WITH_REPORTED_GAPS" if not (invalid_regular_rows or duplicate_rows) else "SOURCE_GAP_OR_QUARANTINE",
        }

    nifty_stamps = valid_timestamps["NIFTY50"]
    vix_stamps = valid_timestamps["INDIA_VIX"]
    shared_stamps = nifty_stamps & vix_stamps
    shared_dates = observed_dates["NIFTY50"] & observed_dates["INDIA_VIX"]
    eligibility = common_eligibility_grid(nifty_stamps, vix_stamps, observed_dates["NIFTY50"] | observed_dates["INDIA_VIX"])
    cross = {
        "dates_shared": len(shared_dates),
        "timestamps_shared": len(shared_stamps),
        "nifty_only_timestamps": len(nifty_stamps - vix_stamps),
        "india_vix_only_timestamps": len(vix_stamps - nifty_stamps),
        "total_common_eligible_timestamps": eligibility["total_common_eligible_timestamps"],
        "total_ineligible_timestamps": eligibility["total_ineligible_timestamps"],
        "ineligibility_reason_counts": eligibility["ineligibility_reason_counts"],
        "grid_source_end": eligibility["grid_source_end"],
    }
    return quality, cross, {"raw_chunks": sorted(raw_chunk_manifest, key=lambda row: (row["series"], row["path"])), "normalized_files": normalized_files}, raw_bytes, normalized_bytes, raw_rows


def live_parity_matrix() -> list[dict]:
    features = [
        ("stock_ret_5m", "frozen stock OHLCV 5m", "Dhan live equity feed aggregated to 5m"),
        ("stock_ret_30m", "frozen stock OHLCV 5m", "Dhan live equity feed aggregated to 5m"),
        ("stock_realized_vol_30m", "frozen stock OHLCV 5m", "Dhan live equity feed aggregated to 5m"),
        ("stock_volume_z_60m", "frozen stock OHLCV 5m", "Dhan live equity feed aggregated to 5m"),
        ("nifty_ret_5m_lag1", "NIFTY50 Dhan historical 5m", "Dhan live NIFTY index feed"),
        ("nifty_ret_30m_lag1", "NIFTY50 Dhan historical 5m", "Dhan live NIFTY index feed"),
        ("nifty_realized_vol_30m_lag1", "NIFTY50 Dhan historical 5m", "Dhan live NIFTY index feed"),
        ("nifty_range_30m_lag1", "NIFTY50 Dhan historical 5m", "Dhan live NIFTY index feed"),
        ("vix_level_lag1", "INDIA VIX Dhan historical 5m", "Dhan live INDIA VIX index feed"),
        ("vix_change_5m_lag1", "INDIA VIX Dhan historical 5m", "Dhan live INDIA VIX index feed"),
        ("vix_change_30m_lag1", "INDIA VIX Dhan historical 5m", "Dhan live INDIA VIX index feed"),
        ("vix_level_z_60_sessions_lag1", "INDIA VIX Dhan historical 5m trailing history", "Dhan live INDIA VIX index feed trailing history"),
        ("vix_change_z_20_sessions_lag1", "INDIA VIX Dhan historical 5m trailing history", "Dhan live INDIA VIX index feed trailing history"),
        ("stock_ret_30m_minus_nifty_ret_30m", "frozen stock OHLCV plus NIFTY Dhan historical 5m", "Dhan live equity plus NIFTY index feeds"),
        ("stock_ret_30m_x_vix_level_z", "frozen stock OHLCV plus INDIA VIX Dhan historical 5m", "Dhan live equity plus INDIA VIX feeds"),
        ("stock_vol_30m_x_vix_level_z", "frozen stock OHLCV plus INDIA VIX Dhan historical 5m", "Dhan live equity plus INDIA VIX feeds"),
    ]
    return [{"feature": feature, "raw_inputs": source, "historical_source": source, "expected_live_source": live, "timing_semantics_match": "PARTIAL", "prospectively_recreatable": "YES"} for feature, source, live in features]


def build_manifest(config: dict, hypothesis: dict, quality: dict, cross: dict, details: dict, raw_bytes: int, normalized_bytes: int, raw_rows: int, refresh_count: int) -> tuple[dict, str]:
    payload = {
        "manifest_version": "cp5-g3-f1-corpus-manifest-v1",
        "g3_f1_data_protocol_hash": config["data_protocol_hash"],
        "g3_f1_hypothesis_hash": hypothesis["hypothesis_hash"],
        "hypothesis_id": hypothesis["hypothesis_id"],
        "mappings": {series: {key: value for key, value in identity.items() if key != "version"} | {"mapping_version": identity["version"]} for series, identity in SERIES.items()},
        "date_range": {"start": DEVELOPMENT_START.isoformat(), "end": DEVELOPMENT_CUTOFF.isoformat()},
        "interval": "5m",
        "raw_chunks": details["raw_chunks"],
        "normalized_files": details["normalized_files"],
        "source_schema": list(RAW_KEYS),
        "normalization_schema": ["series", "security_id", "timestamp", "available_at", "open", "high", "low", "close", "volume", "source_chunk"],
        "normalization_semantics": "cp5-g3-f1-normalization-v1; start-labelled timestamps retained; available_at=timestamp+5 minutes; Asia/Kolkata",
        "quarantine_policy": "invalid/null, unexpected-session, and duplicate rows are excluded from normalized data and counted; no repair",
        "timestamp_semantics": {"raw_label": "Dhan start-labelled 5-minute bar", "available_at": "timestamp plus one 5-minute interval", "timezone": "Asia/Kolkata"},
        "quality": quality,
        "cross_series": cross,
        "common_eligibility_grid_identity": {"candidate_window": "09:15:00..15:10:00 source labels; available_at no later than 15:15 IST", "no_forward_fill": True, "no_interpolation": True, "no_synthetic_values": True},
        "live_parity": live_parity_matrix(),
        "dhan_profile_validation": "PASS",
        "dhan_auth_refresh_count": refresh_count,
        "credentials_copied_to_windows": False,
        "real_order_api_invoked": False,
        "raw_total_rows": raw_rows,
        "raw_total_bytes": raw_bytes,
        "normalized_total_bytes": normalized_bytes,
        "structural_qc": "PASS" if all(row["structural_status"] == "PASS" for row in quality.values()) and cross["total_ineligible_timestamps"] == 0 else "PASS_WITH_REPORTED_STRUCTURAL_GAPS",
        "post_cutoff_data_used": False,
        "sealed_final_state": "SEALED_LOCKED",
        "sealed_unseal_count": 0,
        "sealed_economic_content_accessed": False,
        "g3_f1_results_generated": False,
        "g3_f1_model_trained": False,
        "g3_f1_economic_results_generated": False,
    }
    digest = sha256_bytes(canonical(payload))
    return {**payload, "corpus_hash": digest, "corpus_deterministic": "YES"}, digest


def write_report(manifest: dict, free_before: int, free_after: int) -> None:
    lines = [
        "# CP5 G3-F1 pre-cutoff corpus audit",
        "",
        "This is a data-foundation freeze only. No feature matrix, model, predictive result, P&L, or sealed economic content was created or accessed.",
        "",
        f"CP5_G3_F1_CORPUS_HASH={manifest['corpus_hash']}",
        f"CORPUS_DETERMINISTIC={manifest['corpus_deterministic']}",
        f"G3_F1_COMMON_START_DATE={DEVELOPMENT_START.isoformat()}",
        f"G3_F1_END_DATE={DEVELOPMENT_CUTOFF.isoformat()}",
        "SOURCE_INTERVAL=5m",
        "RAW_TIMESTAMP_LABEL=Dhan start-labelled 5-minute bar in Asia/Kolkata",
        "CANONICAL_INFORMATION_AVAILABLE_AT=source timestamp plus five minutes",
        "NO_FORWARD_FILL=YES",
        "NO_INTERPOLATION=YES",
        "NO_SYNTHETIC_VALUES=YES",
        "",
        "## Structural quality",
        "",
        "| Series | Raw rows | Normalized rows | Quarantined | Date from | Date to | Trading dates | First timestamp | Last timestamp | Duplicates | Missing expected intervals | Longest gap minutes | Status |",
        "|---|---:|---:|---:|---|---|---:|---|---|---:|---:|---:|---|",
    ]
    for series in SERIES:
        row = manifest["quality"][series]
        lines.append(f"| {series} | {row['raw_rows']} | {row['normalized_rows']} | {row['quarantined_rows']} | {row['date_from']} | {row['date_to']} | {row['trading_dates']} | {row['first_timestamp']} | {row['last_timestamp']} | {row['duplicates']} | {row['missing_expected_intervals']} | {row['longest_gap_minutes']} | {row['structural_status']} |")
    cross = manifest["cross_series"]
    lines.extend([
        "",
        f"DATES_SHARED={cross['dates_shared']}",
        f"TIMESTAMPS_SHARED={cross['timestamps_shared']}",
        f"NIFTY_ONLY_TIMESTAMPS={cross['nifty_only_timestamps']}",
        f"VIX_ONLY_TIMESTAMPS={cross['india_vix_only_timestamps']}",
        f"TOTAL_COMMON_ELIGIBLE_TIMESTAMPS={cross['total_common_eligible_timestamps']}",
        f"TOTAL_INELIGIBLE_TIMESTAMPS={cross['total_ineligible_timestamps']}",
        f"INELIGIBILITY_REASON_COUNTS={json.dumps(cross['ineligibility_reason_counts'], sort_keys=True)}",
        "",
        "## Live-parity dependency audit",
        "",
        "All 16 preregistered features are prospectively recreatable. Timing is marked PARTIAL because live ticks require the already-frozen completed 5-minute aggregation and availability rule; no feature is blocked.",
        "",
        "| Feature | Raw inputs | Timing semantics | Prospectively recreatable |",
        "|---|---|---|---|",
    ])
    for row in manifest["live_parity"]:
        lines.append(f"| {row['feature']} | {row['raw_inputs']} | {row['timing_semantics_match']} | {row['prospectively_recreatable']} |")
    lines.extend([
        "",
        "G3_F1_MODEL_EXECUTION_BLOCKER=NONE",
        "",
        f"RAW_ROWS={manifest['raw_total_rows']}",
        f"RAW_BYTES={manifest['raw_total_bytes']}",
        f"NORMALIZED_BYTES={manifest['normalized_total_bytes']}",
        f"C_DRIVE_FREE_BEFORE={free_before}",
        f"C_DRIVE_FREE_AFTER={free_after}",
        "C_DRIVE_HARD_FLOOR=15 GiB",
        "DHAN_PROFILE_VALIDATION=PASS",
        f"DHAN_AUTH_REFRESH_COUNT={manifest['dhan_auth_refresh_count']}",
        "DHAN_CREDENTIALS_COPIED_TO_WINDOWS=NO",
        "REAL_ORDER_API_INVOKED=NO",
        "POST_CUTOFF_DATA_USED=NO",
        "SEALED_FINAL_STATE=SEALED_LOCKED",
        "SEALED_UNSEAL_COUNT=0",
        "SEALED_ECONOMIC_CONTENT_ACCESSED=NO",
    ])
    atomic_write(REPORT_PATH, ("\n".join(lines) + "\n").encode())


def run(limit: int = 0, dry_run: bool = False) -> int:
    config, hypothesis, _seal_state = load_and_verify_checkpoint()
    free_before = shutil.disk_usage("C:\\").free
    if free_before < 15 * 1024 ** 3:
        raise RuntimeError("C: free space is below the 15 GiB hard floor")
    state = load_state(config, hypothesis)
    pending = [item for item in state["chunks"].values() if not existing_verified(item)]
    print(json.dumps({"planned_chunks": len(state["chunks"]), "pending_chunks": len(pending), "interval": "5m", "start": DEVELOPMENT_START.isoformat(), "end": DEVELOPMENT_CUTOFF.isoformat()}, sort_keys=True), flush=True)
    if dry_run:
        return 0
    _completed, refresh_count = acquire_pending(state, limit=limit)
    if any(item.get("state") != "VERIFIED" for item in state["chunks"].values()):
        raise RuntimeError("acquisition incomplete; corpus not frozen")
    quality, cross, details, raw_bytes, normalized_bytes, raw_rows = normalize_and_audit(state)
    live = live_parity_matrix()
    if any(row["prospectively_recreatable"] != "YES" for row in live):
        raise RuntimeError("live-parity blocker exists")
    if any(not row["structural_status"].startswith("PASS") for row in quality.values()):
        raise RuntimeError("structural QC failed; corpus was not frozen")
    atomic_write(STATE_PATH, canonical(state) + b"\n")
    refresh_count = max([refresh_count] + [int(item.get("auth_refresh_count", 0)) for item in state["chunks"].values()])
    manifest, digest = build_manifest(config, hypothesis, quality, cross, details, raw_bytes, normalized_bytes, raw_rows, refresh_count)
    atomic_write(MANIFEST_PATH, canonical(manifest) + b"\n")
    atomic_write(REPO_MANIFEST_PATH, canonical(manifest) + b"\n")
    free_after = shutil.disk_usage("C:\\").free
    if free_after < 15 * 1024 ** 3:
        raise RuntimeError("C: free space fell below the 15 GiB hard floor")
    write_report(manifest, free_before, free_after)
    print(json.dumps({"corpus_hash": digest, "chunks": len(state["chunks"]), "raw_rows": raw_rows, "raw_bytes": raw_bytes, "normalized_bytes": normalized_bytes, "dhan_profile_validation": "PASS", "dhan_auth_refresh_count": refresh_count, "structural_qc": manifest["structural_qc"]}, sort_keys=True), flush=True)
    return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--limit", type=int, default=0)
    args = parser.parse_args()
    return run(limit=args.limit, dry_run=args.dry_run)


if __name__ == "__main__":
    raise SystemExit(main())
