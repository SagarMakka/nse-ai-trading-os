from __future__ import annotations

import json
import os
import time
from pathlib import Path

from .runtime import run_one_session
from .session import snapshot
from .storage import AppendOnlyJSONL


def main() -> int:
    root = Path(os.environ.get("NSE_V5_ROOT", "/var/lib/nse-v5"))
    log = AppendOnlyJSONL(root / "runtime" / "supervisor.jsonl")
    previous_date = None
    attempts_by_date = {}
    while True:
        current = snapshot()
        log.append({"kind": "HEARTBEAT", "utc_ns": time.time_ns(), "session": current,
                    "alpha_unlock": False, "real_order_path_disabled": True,
                    "sealed_data_accessed": False})
        if current["is_trading_day"] and current["session_state"] == "CONTINUOUS" and previous_date != current["trading_date"]:
            result = run_one_session(root)
            log.append({"kind": "SESSION_RESULT", "utc_ns": time.time_ns(), **result})
            attempts_by_date[current["trading_date"]] = attempts_by_date.get(current["trading_date"], 0) + 1
            if result.get("status") in {"CAPTURED", "ACTIVE_CAPTURE_EXISTS"} and (
                    result.get("stop_reason") in {"TIME_LIMIT", "SESSION_BOUNDARY"} or
                    result.get("status") == "ACTIVE_CAPTURE_EXISTS"):
                previous_date = current["trading_date"]
            elif result.get("status") == "AUTH_UNAVAILABLE" or attempts_by_date[current["trading_date"]] >= 5:
                previous_date = current["trading_date"]
        # A one-minute heartbeat is cheap; market-closed state is not a busy loop.
        time.sleep(60)


if __name__ == "__main__":
    raise SystemExit(main())

