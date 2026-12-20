#!/usr/bin/env python3
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.provider_data_contract import (
    build_symbol_provider_contract_from_cache,
    build_provider_summary_contract,
    resolve_security_id_map,
    symbol_contract_to_dict,
    summary_contract_to_dict,
)


def _read_json_read_only(name: str, default: Any) -> Any:
    try:
        path = DATA / name
        if not path.exists() or not path.is_file():
            return default
        return json.loads(path.read_text())
    except Exception:
        return default


def main(argv: list[str] | None = None) -> int:
    import argparse
    parser = argparse.ArgumentParser(
        description="Check Dhan provider data contract from current cache."
    )
    parser.add_argument("--symbols", nargs="*", default=None,
                        help="Symbols to check (default: from Final30)")
    parser.add_argument("--compact", action="store_true",
                        help="Compact single-line JSON")
    parser.add_argument("--pretty", action="store_true", default=True)
    parser.add_argument("--json", action="store_true",
                        help="Print JSON (default)")
    args = parser.parse_args(argv or sys.argv[1:])

    symbols = args.symbols
    if not symbols:
        final30 = _read_json_read_only("final_30_today.json", {}) or {}
        symbols = final30.get("final_30_symbols") or final30.get("symbols") or []
        if not isinstance(symbols, list):
            symbols = []

    ltp_cache = _read_json_read_only("dhan_ltp_cache.json", {}) or {}
    candle_cache = _read_json_read_only("dhan_candle_cache.json", {}) or {}
    provider_snap = _read_json_read_only("dhan_market_snapshot.json", {}) or {}
    security_map = resolve_security_id_map([str(sym).upper().strip() for sym in symbols])

    contracts = [
        build_symbol_provider_contract_from_cache(
            sym,
            ltp_cache=ltp_cache,
            candle_cache=candle_cache,
            security_map=security_map,
        )
        for sym in symbols
    ]
    summary = build_provider_summary_contract(contracts, provider_snap)

    output = {
        "symbol_count": len(symbols),
        "summary": summary_contract_to_dict(summary),
        "symbols": [symbol_contract_to_dict(c) for c in contracts],
    }
    indent = None if args.compact else 2
    print(json.dumps(output, indent=indent, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
