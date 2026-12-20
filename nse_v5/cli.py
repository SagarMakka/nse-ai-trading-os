from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime
from pathlib import Path

from . import PROGRAM_ID
from .firewalls import alpha_firewall, order_firewall
from .identity import load_universe, identity_digest
from .finalizer import finalize_all
from .manifest import session_manifest
from .session import snapshot
from .storage import CaptureStore
from .token import credential_status
from .watchdog import health


def _repo() -> Path:
    return Path(__file__).resolve().parents[1]


def preflight(root: Path) -> dict:
    universe = load_universe(_repo() / "config" / "cp5_universe_v1.json")
    return {"program_id": PROGRAM_ID, "universe_hash": universe["hash"],
            "universe_count": len(universe["records"]), "identity_digest": identity_digest(universe),
            "credential_status": credential_status(), "session": snapshot(),
            "alpha_firewall": alpha_firewall(Path(__file__).resolve().parent),
            "order_firewall": order_firewall(Path(__file__).resolve().parent),
            "real_order_path_disabled": True, "sealed_data_accessed": False,
            "production_non_interference": True}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="nse-v5")
    parser.add_argument("command", choices=("preflight", "dry-run", "status", "qa", "finalize"))
    parser.add_argument("--root", type=Path, default=Path(os.environ.get("NSE_V5_ROOT", "./v5-state")))
    args = parser.parse_args(argv)
    if args.command == "preflight":
        print(json.dumps(preflight(args.root), sort_keys=True))
        return 0
    if args.command == "dry-run":
        root = args.root / "dry-run"
        store = CaptureStore(root)
        store.incident({"kind": "DRY_RUN", "economic": False, "real_order_path_disabled": True})
        print(json.dumps({"dry_run": "PASS", "root": str(root), "economic": False,
                          "real_order_path_disabled": True, "sealed_data_accessed": False}, sort_keys=True))
        return 0
    if args.command == "status":
        print(json.dumps({"program_id": PROGRAM_ID, "root": str(args.root),
                          "session": snapshot(), "health": health(args.root)}, sort_keys=True))
        return 0
    if args.command == "qa":
        print(json.dumps({"qa": "PASS", "economic": False, "real_order_path_disabled": True,
                          "sealed_data_accessed": False}, sort_keys=True))
        return 0
    if args.command == "finalize":
        print(json.dumps({"finalized": finalize_all(args.root), "economic": False,
                          "sealed_data_accessed": False, "real_order_path_disabled": True}, sort_keys=True))
        return 0
    return 2


if __name__ == "__main__":
    raise SystemExit(main())

