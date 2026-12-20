from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import websocket

from nse_v2.auth import AuthError, acquire_token
from nse_v5.dhan_packets import decode_subscription_request
from nse_v5.identity import load_universe
from nse_v5.storage import AppendOnlyJSONL, atomic_write


IST = ZoneInfo("Asia/Kolkata")
FEED = "wss://api-feed.dhan.co?version=2&authType=2"


def _now() -> datetime:
    return datetime.now(timezone.utc).astimezone(IST)


def _clock_status() -> dict:
    try:
        values = {}
        for line in subprocess.check_output(["timedatectl", "show", "-p", "NTPSynchronized", "-p", "TimeUSec", "-p", "Timezone"], text=True, timeout=3).splitlines():
            if "=" in line:
                key, value = line.split("=", 1)
                values[key] = value
        return {"clock_synchronized": values.get("NTPSynchronized") == "yes", "clock_timezone": values.get("Timezone"), "clock_time": values.get("TimeUSec")}
    except (OSError, subprocess.SubprocessError):
        return {"clock_synchronized": False, "clock_status_error": True}


def run(root: Path, repo: Path, *, probe_feed: bool = True) -> dict:
    now = _now()
    day = now.date().isoformat()
    runtime = root / "runtime"
    runtime.mkdir(parents=True, exist_ok=True)
    log = AppendOnlyJSONL(runtime / "premarket_readiness.jsonl")
    universe = load_universe(repo / "config" / "cp5_universe_v1.json")
    program = json.loads((repo / "config" / "v5_microstructure_program.json").read_text(encoding="utf-8"))
    expected = [str(item["security_id"]) for item in universe["records"]]
    context = program.get("context_subscriptions", [])
    disk = shutil.disk_usage(root)
    result = {
        "kind": "PREMARKET_READINESS",
        "date": day,
        "utc_ns": time.time_ns(),
        "phase": "PREOPEN",
        "economic": False,
        "alpha_unlock": False,
        "real_order_path_disabled": True,
        "sealed_data_accessed": False,
        "clock_synchronized_assumed_from_systemd": False,
        "raw_path_writable": False,
        "free_bytes": disk.free,
        "expected_stock_count": len(expected),
        "context_count": len(context),
        "token_valid": False,
        "connection_test": "NOT_RUN",
        "subscriptions_sent": False,
        "nifty_context_configuration": (
            "PASS" if context == [{"name": "NIFTY 50", "exchange_segment": "IDX_I", "security_id": "13"}]
            else "FAIL_UNEXPECTED_CONTEXT_CONFIGURATION"
        ),
        "nifty_live_packet_path": "PENDING_NEXT_LIVE_MARKET_VERIFICATION",
    }
    result.update(_clock_status())
    try:
        probe = runtime / ".premarket-write-probe"
        probe.write_bytes(b"v5-premarket-readiness\n")
        probe.unlink()
        result["raw_path_writable"] = True
    except OSError as exc:
        result["raw_path_error"] = type(exc).__name__
    try:
        client_id, token, _ = acquire_token()
        result["token_valid"] = True
    except AuthError as exc:
        result["token_error_code"] = exc.code
        log.append(result)
        atomic_write(runtime / f"premarket-readiness-{day}.json", (json.dumps(result, sort_keys=True) + "\n").encode())
        return result
    if probe_feed:
        sock = None
        try:
            connection_id = uuid.uuid4().hex
            result["connection_id"] = connection_id
            sock = websocket.create_connection(
                FEED + "&token=" + token + "&clientId=" + client_id,
                timeout=5,
                origin="https://api.dhan.co",
            )
            result["connection_test"] = "PASS"
            subscriptions = [{"segment": "NSE_EQ", "security_ids": expected}]
            subscriptions.extend({"segment": item["exchange_segment"], "security_ids": [str(item["security_id"])]} for item in context)
            for subscription in subscriptions:
                sock.send(json.dumps(decode_subscription_request(request_code=21, segment=subscription["segment"], security_ids=subscription["security_ids"])))
            result["subscriptions_sent"] = True
            result["requested_instruments"] = len(expected) + sum(len(item["security_ids"]) for item in subscriptions[1:])
            result["subscription_segments"] = [item["segment"] for item in subscriptions]
            result["nifty_subscription_payload"] = decode_subscription_request(
                request_code=21, segment="IDX_I", security_ids=["13"]
            )
        except (OSError, websocket.WebSocketException) as exc:
            result["connection_test"] = "FAIL"
            result["connection_error"] = type(exc).__name__
        finally:
            if sock is not None:
                try:
                    sock.close()
                except OSError:
                    pass
    log.append(result)
    atomic_write(runtime / f"premarket-readiness-{day}.json", (json.dumps(result, sort_keys=True) + "\n").encode())
    return result


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", default=os.environ.get("NSE_V5_ROOT", "/var/lib/nse-v5"))
    parser.add_argument("--repo", default=os.getcwd())
    parser.add_argument("--no-feed-probe", action="store_true")
    args = parser.parse_args()
    result = run(Path(args.root), Path(args.repo), probe_feed=not args.no_feed_probe)
    print(json.dumps({k: v for k, v in result.items() if k not in {"connection_id"}}, sort_keys=True))
    return 0 if result.get("token_valid") and result.get("raw_path_writable") and result.get("clock_synchronized") and (result.get("connection_test") in {"PASS", "NOT_RUN"}) and result.get("subscriptions_sent", False) else 1


if __name__ == "__main__":
    raise SystemExit(main())
