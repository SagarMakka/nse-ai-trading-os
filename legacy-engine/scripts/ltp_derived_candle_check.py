#!/usr/bin/env python3
"""CP8: LTP-derived candle fallback — read-only CLI.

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

from app.ltp_derived_candles import (
    SOURCE_LTP_DERIVED,
    QUALITY_GOOD,
    QUALITY_THIN,
    ltp_samples_from_cache_snapshot,
    build_ltp_derived_candle,
    build_ltp_derived_candles,
    merge_native_and_ltp_candles,
    evaluate_ltp_derived_coverage,
    candle_to_dict,
    coverage_report_to_dict,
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


def _load_ltp_cache() -> dict[str, Any]:
    return _read_json("dhan_ltp_cache.json", {}) or {}


def _load_candle_cache() -> dict[str, Any]:
    return _read_json("dhan_candle_cache.json", {}) or {}


def main() -> None:
    args = [a for a in sys.argv[1:] if not a.startswith("-")]

    flags = set(sys.argv[1:])
    use_json = "--json" in flags
    use_human = "--human" in flags or not use_json
    dry_run = "--dry-run" in flags

    now = datetime.now(timezone.utc)

    sys.stderr.write(f"[CP8 ltp-derived-candle-check] reading local cache ...\n")

    final30_symbols = _load_final30_symbols()
    if not final30_symbols:
        sys.stderr.write("[CP8] No Final30 symbols found in local cache.\n")
        if use_json:
            print(json.dumps({"error": "no_final30_symbols", "source": "local_cache"}, indent=2))
        else:
            print("BLOCKED  No Final30 symbols in local cache")
        sys.exit(1)

    if dry_run:
        final30_symbols = final30_symbols[:3]

    ltp_cache = _load_ltp_cache()

    samples_by_symbol = ltp_samples_from_cache_snapshot(
        ltp_cache,
        allowed_symbols=final30_symbols,
        now=now,
    )

    derived_candles = build_ltp_derived_candles(
        samples_by_symbol,
        allowed_symbols=final30_symbols,
        now=now,
    )

    native_candles_all = _load_candle_cache()
    allowed_set = {str(s).upper() for s in final30_symbols if str(s or "").strip()}
    native_candles = {
        str(symbol).upper(): payload
        for symbol, payload in native_candles_all.items()
        if str(symbol).upper() in allowed_set
    } if isinstance(native_candles_all, dict) else {}

    merged = merge_native_and_ltp_candles(
        native_candles_by_symbol=native_candles,
        ltp_derived_by_symbol={c.symbol: c for c in derived_candles},
        now=now,
    )

    derived_for_coverage = [c for c in merged.values() if c.source != "DHAN_NATIVE"]
    coverage = evaluate_ltp_derived_coverage(
        derived_for_coverage,
        total_allowed_symbols=len(final30_symbols),
        now=now,
    )

    if use_json:
        output = {
            "cp8_version": "cp8-v1",
            "source": "ltp_derived_candle_check",
            "timestamp": now.isoformat(),
            "final30_symbols_count": len(final30_symbols),
            "final30_symbols": final30_symbols if dry_run else [],
            "ltp_samples_count": sum(len(v) for v in samples_by_symbol.values()),
            "derived_candles_count": len(derived_candles),
            "merged_count": len(merged),
            "coverage": coverage_report_to_dict(coverage),
            "dry_run": dry_run,
        }
        print(json.dumps(output, indent=2, default=str))
        return

    if use_human:
        print(f"CP8 LTP-Derived Candle Fallback")
        print(f"  Final30 symbols:     {len(final30_symbols)}")
        print(f"  LTP samples loaded:  {sum(len(v) for v in samples_by_symbol.values())}")
        print(f"  Derived candles:     {len(derived_candles)}")
        print(f"  Merged (native+derived): {len(merged)}")
        print(f"  Coverage:")
        print(f"    Good:              {coverage.good_count}")
        print(f"    Thin:              {coverage.thin_count}")
        print(f"    Stale:             {coverage.stale_count}")
        print(f"    Invalid:           {coverage.invalid_count}")
        print(f"    Usable for paper:  {coverage.usable_for_paper_count}")
        print(f"    Can use fallback:  {coverage.can_use_fallback}")
        print(f"    Blocked symbols:   {', '.join(coverage.blocked_symbols[:5]) or '-'}")
        print(f"    Warnings:          {'; '.join(coverage.warnings) or '-'}")
        print(f"    Next action:       {coverage.next_safe_action}")
        print(f"  Dry-run:             {dry_run}")

        for c in derived_candles[:10]:
            icon = "GOOD" if c.quality_status == QUALITY_GOOD else c.quality_status
            price_range = f"{c.open:.2f}-{c.high:.2f}-{c.low:.2f}-{c.close:.2f}" if c.open is not None else "no_data"
            print(f"  {c.symbol:<12s} {icon:<14s} samples={c.sample_count} {price_range}")


if __name__ == "__main__":
    main()
