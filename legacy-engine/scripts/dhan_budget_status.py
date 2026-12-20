#!/usr/bin/env python3
from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.config import load_config
from app.dhan_market_data import data_status
from app.storage import read_json, read_only_state_context


def _parse_ts(raw):
    try:
        ts = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        return ts if ts.tzinfo else ts.replace(tzinfo=timezone.utc)
    except Exception:
        return None


def build_status() -> dict:
    cfg = load_config()
    provider = read_json("dhan_provider_state.json", {}) or {}
    data = data_status(cfg)
    last_request = _parse_ts(provider.get("last_dhan_request_at"))
    cooldown_until = _parse_ts(provider.get("cooldown_until"))
    min_interval = 45
    next_by_interval = last_request + timedelta(seconds=min_interval) if last_request else None
    next_allowed = max([x for x in [cooldown_until, next_by_interval] if x is not None], default=None)
    now = datetime.now(timezone.utc)
    cooldown_active = bool(cooldown_until and cooldown_until > now)
    interval_active = bool(next_by_interval and next_by_interval > now)
    return {
        "last_dhan_request_at": provider.get("last_dhan_request_at"),
        "request_count_current_minute": provider.get("request_count_current_minute", 0),
        "request_count_current_day": provider.get("request_count_current_day", 0),
        "cooldown_until": provider.get("cooldown_until"),
        "last_429_at": provider.get("last_429_at"),
        "last_805_at": provider.get("last_805_at"),
        "using_cached_data": bool(data.get("using_cached_data", False)),
        "provider_status": data.get("provider_status"),
        "provider_failure_reason": data.get("provider_failure_reason") or data.get("provider_block_reason"),
        "next_allowed_request_time": next_allowed.isoformat() if next_allowed else now.isoformat(),
        "safe_to_call_dhan_now": not cooldown_active and not interval_active,
        "dhan_call_attempted": False,
    }


def main() -> int:
    with read_only_state_context():
        report = build_status()
    print(json.dumps(report, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
