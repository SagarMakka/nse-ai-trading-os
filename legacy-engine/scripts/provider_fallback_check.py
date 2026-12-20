#!/usr/bin/env python3
"""IP4: Provider + Final30 + LTP-derived Fallback Integration CLI.

Reads local cache only.
Never calls Dhan live API.
Never writes files.
Never prints secrets.
"""

from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.provider_fallback_integration import (
    IP4_VERSION,
    build_provider_fallback_integration_report,
    provider_fallback_report_to_dict,
    render_provider_fallback_human,
    build_fallback_component_from_integration_report,
    decision_from_provider_fallback_report,
    merge_effective_paper_readiness,
)


DATA = ROOT / "data"


def _read_json(name: str, default: Any = None) -> Any:
    try:
        path = DATA / name
        if not path.exists():
            return default
        return json.loads(path.read_text())
    except Exception:
        return default


def _load_final30_symbols() -> list[str]:
    lock = _read_json("final_30_today.json", {}) or {}
    if not isinstance(lock, dict):
        return []
    return lock.get("final_30_symbols") or lock.get("symbols") or []


def _load_native_candles() -> dict[str, Any]:
    return _read_json("dhan_candle_cache.json", {}) or {}


def _load_ltp_derived_candles() -> dict[str, Any]:
    cache = _read_json("dhan_ltp_cache.json", {}) or {}
    return _read_json("ltp_derived_cache.json", cache) or {}


def main() -> None:
    flags = set(sys.argv[1:])
    use_json = "--json" in flags
    use_human = "--human" in flags or not use_json
    dry_run = "--dry-run" in flags

    now = datetime.now(timezone.utc)

    sys.stderr.write(f"[IP4 provider-fallback-check] reading local cache ...\n")

    final30_symbols = _load_final30_symbols()
    if not final30_symbols:
        sys.stderr.write("[IP4] No Final30 symbols found in local cache.\n")
        if use_json:
            print(json.dumps({"error": "no_final30_symbols", "source": "local_cache", "ip4_version": IP4_VERSION}, indent=2))
        else:
            print("BLOCKED  No Final30 symbols in local cache")
        sys.exit(1)

    if dry_run:
        final30_symbols = final30_symbols[:3]

    native_candles = _load_native_candles()
    ltp_derived = _load_ltp_derived_candles()

    report = build_provider_fallback_integration_report(
        final30_symbols,
        native_candles_by_symbol=native_candles,
        ltp_derived_by_symbol=ltp_derived,
        now=now,
    )

    if use_json:
        output = {
            "ip4_version": IP4_VERSION,
            "source": "provider_fallback_check",
            "timestamp": now.isoformat(),
            "final30_symbols_count": len(final30_symbols),
            "report": provider_fallback_report_to_dict(report),
            "component": build_fallback_component_from_integration_report(report),
            "decision": decision_from_provider_fallback_report(report),
            "dry_run": dry_run,
        }
        print(json.dumps(output, indent=2, default=str))
        return

    if use_human:
        print("=== IP4 PROVIDER FALLBACK INTEGRATION CHECK ===")
        print(render_provider_fallback_human(report))
        comp = build_fallback_component_from_integration_report(report)
        print(f"  COMPONENT STATUS:    {comp['status']}")
        print(f"  COMPONENT BLOCKER:   {comp.get('blocker_code') or '-'}")
        dec = decision_from_provider_fallback_report(report)
        print(f"  DECISION STATUS:     {dec['status']}")
        print(f"  DRY-RUN:             {dry_run}")


if __name__ == "__main__":
    main()
