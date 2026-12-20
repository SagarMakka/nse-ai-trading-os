"""Acquire and archive the frozen CP5 20-symbol pre-cutoff Dhan corpus."""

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
from datetime import date, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo


ROOT = Path(__file__).resolve().parents[1].parent
REPO = ROOT / "repo"
CONFIG = REPO / "config" / "cp5_pre_cutoff_acquisition_v1.json"
RAW_ROOT = ROOT / "data" / "raw" / "cp5_20_v1"
WORKER_PATH = "/tmp/cp5_dhan_stream_worker.py"


def canonical(value) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()


def sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def atomic_write(path: Path, value: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.tmp")
    temporary.write_bytes(value)
    os.replace(temporary, path)


def windows(config: dict) -> list[dict]:
    start = date.fromisoformat(config["common_start_date"])
    cutoff = date.fromisoformat(config["selection_cutoff"])
    span = int(config["request_window"]["calendar_days"])
    result = []
    cursor = start
    index = 0
    while cursor <= cutoff:
        end = min(cursor + timedelta(days=span - 1), cutoff)
        result.append({"index": index, "from_date": cursor.isoformat(), "to_date": end.isoformat()})
        cursor = end + timedelta(days=1)
        index += 1
    return result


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
print(json.dumps({"worker_ready": True, "initial_auth_mode": "cached" if INITIAL_AUTH_MODE == "cached" else "fresh"}, sort_keys=True), flush=True)

def refresh():
    global CLIENT_ID, TOKEN, REFRESH_COUNT
    Path(TOKEN_CACHE).unlink(missing_ok=True)
    CLIENT_ID, TOKEN, _ = acquire_token()
    REFRESH_COUNT += 1

for line in sys.stdin:
    request = json.loads(line)
    result = {"symbol": request["symbol"], "security_id": request["security_id"], "from_date": request["from_date"], "to_date": request["to_date"], "auth_refresh_count": REFRESH_COUNT}
    payload = {"securityId": str(request["security_id"]), "exchangeSegment": "NSE_EQ", "instrument": "EQUITY", "interval": "1", "fromDate": request["from_date"], "toDate": request["to_date"], "oi": False, "expiryCode": 0}
    completed = False
    for attempt in range(4):
        try:
            response = requests.post("https://api.dhan.co/v2/charts/intraday", headers={"access-token": TOKEN, "client-id": CLIENT_ID, "Content-Type": "application/json"}, json=payload, timeout=60)
            if response.status_code in (401, 403) and attempt == 0:
                refresh()
                continue
            if response.status_code in (429, 500, 502, 503, 504):
                if attempt < 3:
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
    completed = subprocess.run(
        ["ssh", "nse-vps", f"cat > {WORKER_PATH}"],
        input=worker_source().encode(),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )
    if completed.returncode:
        raise RuntimeError(f"worker upload failed: {completed.stderr.decode(errors='replace')[-500:]}")


def cleanup_worker() -> None:
    subprocess.run(["ssh", "nse-vps", f"rm -f {WORKER_PATH}"], check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def state_path() -> Path:
    return RAW_ROOT / "acquisition_state.json"


def load_state(config: dict, planned: list[dict]) -> dict:
    path = state_path()
    if path.exists():
        state = json.loads(path.read_text(encoding="utf-8"))
        if state.get("acquisition_config_hash") != sha256_bytes(canonical(config)):
            raise RuntimeError("existing acquisition state belongs to a different config")
        return state
    state = {
        "acquisition_config_hash": sha256_bytes(canonical(config)),
        "selection_cutoff": config["selection_cutoff"],
        "common_start_date": config["common_start_date"],
        "chunks": {},
    }
    for item in planned:
        for symbol in config["symbols"]:
            key = f"{symbol['symbol']}|{item['from_date']}|{item['to_date']}"
            state["chunks"][key] = {**item, "symbol": symbol["symbol"], "security_id": symbol["security_id"], "state": "PENDING"}
    atomic_write(path, canonical(state) + b"\n")
    return state


def verified_path(item: dict) -> Path:
    return RAW_ROOT / item["symbol"] / f"{item['from_date']}_{item['to_date']}.json.gz"


def valid_existing(path: Path, item: dict) -> bool:
    if not path.exists() or not item.get("sha256") or not item.get("validation", {}).get("schema_valid") or path.stat().st_size != item.get("bytes"):
        return False
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    return digest == item["sha256"] and item.get("state") == "VERIFIED"


def validate_payload(item: dict, payload: dict, cutoff: date) -> dict:
    required = ("open", "high", "low", "close", "volume", "timestamp")
    if not isinstance(payload, dict) or any(not isinstance(payload.get(key), list) for key in required):
        raise RuntimeError(f"{item['symbol']} {item['from_date']}..{item['to_date']}: response arrays missing")
    lengths = {key: len(payload[key]) for key in required}
    if len(set(lengths.values())) != 1:
        raise RuntimeError(f"{item['symbol']} {item['from_date']}..{item['to_date']}: response array length mismatch")
    source_timestamps = []
    invalid_rows = 0
    future_rows = 0
    outside_request_rows = 0
    negative_volume_rows = 0
    duplicate_timestamps = 0
    previous = None
    for index, raw_timestamp in enumerate(payload["timestamp"]):
        try:
            epoch = int(raw_timestamp)
            stamp = __import__("datetime").datetime.fromtimestamp(epoch, tz=__import__("datetime").timezone.utc).astimezone(ZoneInfo("Asia/Kolkata"))
            values = [float(payload[key][index]) for key in ("open", "high", "low", "close", "volume")]
            if not all(math.isfinite(value) for value in values):
                invalid_rows += 1
            if values[4] < 0:
                negative_volume_rows += 1
                invalid_rows += 1
            if values[0] <= 0 or values[1] <= 0 or values[2] <= 0 or values[3] <= 0 or values[1] < values[2] or not values[2] <= values[0] <= values[1] or not values[2] <= values[3] <= values[1]:
                invalid_rows += 1
            if previous is not None and epoch < previous:
                raise RuntimeError(f"{item['symbol']} {item['from_date']}..{item['to_date']}: source timestamps out of order")
            if previous is not None and epoch == previous:
                duplicate_timestamps += 1
            previous = epoch
            source_timestamps.append(stamp)
            if stamp.date() < date.fromisoformat(item["from_date"]) or stamp.date() > date.fromisoformat(item["to_date"]):
                outside_request_rows += 1
            if stamp.date() > cutoff or (stamp.date() == cutoff and stamp.time().isoformat() > "23:59:59"):
                future_rows += 1
        except (TypeError, ValueError, OverflowError, OSError):
            invalid_rows += 1
    if outside_request_rows or future_rows:
        raise RuntimeError(f"{item['symbol']} {item['from_date']}..{item['to_date']}: timestamp outside request/cutoff")
    return {"schema_valid": True, "row_count": lengths["timestamp"], "array_lengths": lengths, "invalid_source_rows": invalid_rows, "negative_volume_rows": negative_volume_rows, "duplicate_timestamps": duplicate_timestamps, "source_first_timestamp": source_timestamps[0].isoformat() if source_timestamps else None, "source_last_timestamp": source_timestamps[-1].isoformat() if source_timestamps else None, "outside_request_rows": outside_request_rows, "future_rows": future_rows}


def write_chunk(item: dict, result: dict) -> tuple[Path, int, int, str]:
    payload = {"request": {"symbol": item["symbol"], "security_id": item["security_id"], "from_date": item["from_date"], "to_date": item["to_date"]}, "response": result["payload"]}
    encoded = canonical(payload)
    path = verified_path(item)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.tmp")
    with temporary.open("wb") as raw:
        with gzip.GzipFile(fileobj=raw, mode="wb", filename="", mtime=0) as zipped:
            zipped.write(encoded)
    os.replace(temporary, path)
    return path, path.stat().st_size, len(encoded), sha256_bytes(path.read_bytes())


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--limit", type=int, default=0, help="process at most this many pending chunks")
    args = parser.parse_args()
    config = json.loads(CONFIG.read_text(encoding="utf-8"))
    if config["universe_hash"] != "af271a5efef0f41ea157629553319635538871a884528f67e789d26c2640079b":
        raise RuntimeError("universe hash mismatch")
    planned = windows(config)
    state = load_state(config, planned)
    pending = []
    for item in state["chunks"].values():
        path = verified_path(item)
        if valid_existing(path, item):
            continue
        item["state"] = "PENDING"
        pending.append(item)
    print(json.dumps({"planned_windows": len(planned), "total_chunks": len(state["chunks"]), "pending_chunks": len(pending), "acquisition_config_hash": state["acquisition_config_hash"]}, sort_keys=True), flush=True)
    if args.dry_run or not pending:
        return 0
    if args.limit > 0:
        pending = pending[:args.limit]
    upload_worker()
    worker = subprocess.Popen(["ssh", "nse-vps", f"/root/nse-engine-v2/.venv/bin/python -u {WORKER_PATH}"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, bufsize=1)
    try:
        ready = json.loads(worker.stdout.readline())
        if not ready.get("worker_ready"):
            raise RuntimeError("remote worker did not become ready")
        print(json.dumps(ready, sort_keys=True), flush=True)
        for position, item in enumerate(pending, 1):
            key = f"{item['symbol']}|{item['from_date']}|{item['to_date']}"
            item["state"] = "FETCHING"
            atomic_write(state_path(), canonical(state) + b"\n")
            worker.stdin.write(json.dumps({"symbol": item["symbol"], "security_id": item["security_id"], "from_date": item["from_date"], "to_date": item["to_date"]}, separators=(",", ":")) + "\n")
            worker.stdin.flush()
            result = json.loads(worker.stdout.readline())
            if not result.get("ok"):
                item["state"] = "FAILED_FINAL"
                item["error"] = result.get("error", "request failed")
                atomic_write(state_path(), canonical(state) + b"\n")
                raise RuntimeError(f"chunk failed: {key}: {item['error']}")
            validation = validate_payload(item, result["payload"], date.fromisoformat(config["selection_cutoff"]))
            path, bytes_written, uncompressed_bytes, digest = write_chunk(item, result)
            item.update({"state": "VERIFIED", "path": str(path.relative_to(RAW_ROOT)), "bytes": bytes_written, "uncompressed_bytes": uncompressed_bytes, "sha256": digest, "validation": validation, "auth_refresh_count": result.get("auth_refresh_count", 0)})
            atomic_write(state_path(), canonical(state) + b"\n")
            print(json.dumps({"completed": position, "remaining": len(pending) - position, "chunk": key, "raw_bytes": bytes_written, "auth_refresh_count": item["auth_refresh_count"]}, sort_keys=True), flush=True)
    finally:
        try:
            if worker.stdin:
                worker.stdin.close()
        except OSError:
            pass
        worker.wait(timeout=120)
        cleanup_worker()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
