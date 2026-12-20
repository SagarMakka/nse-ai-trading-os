#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.learning_engine import _safety_confirmation
from app.storage import read_json, read_only_state_context


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="PAPER learning preflight.")
    parser.add_argument("--today", action="store_true", required=True)
    args = parser.parse_args(argv)
    with read_only_state_context():
        safety = _safety_confirmation()
        out = {
            "learning_enabled": True,
            "broadcast_status": (read_json("agent_learning_broadcast.json", {}) or {}).get("broadcast_status"),
            "pending_review_count": len((read_json("learning_recommendations.json", {}) or {}).get("manual_review_required") or []),
            "safe": safety.get("LIVE_NOT_ALLOWED") and not safety.get("live_order_enabled") and not safety.get("allow_live_trading"),
            "safety": safety,
        }
    print(json.dumps(out, indent=2, default=str))
    return 0 if out["safe"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
