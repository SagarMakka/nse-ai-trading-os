from __future__ import annotations

import json
import os
import time
from datetime import datetime
from pathlib import Path

from nse_v2.auth import AuthError, acquire_token

from .collector import ReadOnlyCollector
from .identity import load_universe
from .locking import exclusive_lock
from .manifest import session_manifest
from .session import absolute_end_monotonic_ns, capture_phase, capture_should_stop, session_end, snapshot
from .storage import AppendOnlyJSONL, CaptureStore


def _repo() -> Path:
    return Path(__file__).resolve().parents[1]


def run_one_session(root: Path, *, max_seconds: int | None = None) -> dict:
    current = snapshot()
    if not current.get("is_trading_day"):
        return {"status": "MARKET_CLOSED", "session": current, "economic": False}
    session_date = current["trading_date"]
    lock_path = Path(os.environ.get("NSE_V5_CAPTURE_LOCK", str(root / "runtime" / "capture.lock")))
    with exclusive_lock(lock_path) as acquired:
        if not acquired:
            AppendOnlyJSONL(root / "runtime" / "capture_singleton.jsonl").append({
                "kind": "CAPTURE_START_REFUSED_ACTIVE_COLLECTOR",
                "utc_ns": time.time_ns(),
                "session_date": session_date,
                "lock_path": str(lock_path),
                "economic": False,
                "sealed_data_accessed": False,
            })
            return {"status": "ACTIVE_CAPTURE_EXISTS", "session": current, "economic": False}
        return _run_locked_session(root, current, session_date, max_seconds=max_seconds)


def _run_locked_session(root: Path, current: dict, session_date: str,
                        *, max_seconds: int | None = None) -> dict:
    universe = load_universe(_repo() / "config" / "cp5_universe_v1.json")
    program = json.loads((_repo() / "config" / "v5_microstructure_program.json").read_text())
    try:
        client_id, token, _ = acquire_token()
    except AuthError as exc:
        return {"status": "AUTH_UNAVAILABLE", "error_code": exc.code, "economic": False}
    capture_root = root / "prospective" / session_date / f"capture-{datetime.now().strftime('%H%M%S')}-{os.getpid()}"
    store = CaptureStore(capture_root)
    release_id = os.environ.get("NSE_V5_RELEASE_ID") or os.environ.get("NSE_V5_CODE_COMMIT", "UNSET")
    manifest = session_manifest(session_id=f"v5-{session_date}", session_date=session_date,
                                universe_hash=universe["hash"], code_commit=release_id,
                                data_source="Dhan read-only WebSocket", requested_packet_code=21)
    store.append_manifest({"kind": "SESSION_PREOPEN_MANIFEST", **manifest})
    collector = ReadOnlyCollector(
        root=capture_root,
        client_id=client_id,
        token=token,
        security_ids=[str(r["security_id"]) for r in universe["records"]],
        context_subscriptions=program.get("context_subscriptions", []),
        request_code=21,
        phase_provider=lambda: capture_phase(),
    )
    session_day = datetime.fromisoformat(session_date).date()
    end_ns = int(session_end(session_day).timestamp() * 1e9)
    end_monotonic_ns = absolute_end_monotonic_ns(session_day)
    # max_seconds is retained only as an explicit synthetic-test hook. Production
    # calls omit it; the absolute exchange-time deadline is authoritative.
    result = collector.collect(
        stop_after_seconds=max_seconds,
        stop_at_utc_ns=end_ns,
        stop_at_monotonic_ns=end_monotonic_ns,
        should_stop=lambda: capture_should_stop(session_day),
    )
    store.append_manifest({"kind": "SESSION_CAPTURE_CLOSED", "session_id": result["session_id"],
                           "packets": result["packets"], "economic": False,
                           "real_order_path_disabled": True})
    return {"status": "CAPTURED", **result, "economic": False}


if __name__ == "__main__":
    result = run_one_session(Path(os.environ.get("NSE_V5_ROOT", "/var/lib/nse-v5")))
    print(json.dumps(result, sort_keys=True))
