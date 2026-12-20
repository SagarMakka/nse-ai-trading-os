#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.config import load_config
from app.dhan_market_data import dhan_ltp_forced_refresh_diagnostic, provider_readiness_state, warmup_market_data
from app.instruments import find_security_ids
from app.storage import read_json
from app.universe_discovery import final_30_lock_status


def _final30_symbols() -> list[str]:
    status = final_30_lock_status()
    symbols = status.get("final_30_symbols") or status.get("symbols") or []
    if not symbols:
        payload = read_json("final_30_candidates.json", {}) or {}
        symbols = payload.get("final_30_symbols") or payload.get("symbols") or []
    return [str(s).upper() for s in symbols if str(s or "").strip()][:30]


def build_report(*, final30: bool = False, no_secrets: bool = True, write_cache: bool = False) -> dict[str, Any]:
    cfg = load_config(reload_env=not no_secrets)
    symbols = _final30_symbols() if final30 else [str(s).upper() for s in getattr(cfg, "symbols", [])]
    mapping = find_security_ids(symbols)
    warmup = warmup_market_data(symbols, cfg, max_symbols=len(symbols), dry_run=False, force=True, mode="active_universe") if write_cache else None
    diag = dhan_ltp_forced_refresh_diagnostic(symbols, cfg, force=True, dry_run=False) if not write_cache else {
        "returned_symbol_security_count": int((warmup or {}).get("ltp_count") or 0),
        "parser_result_count": int((warmup or {}).get("ltp_count") or 0),
        "parser_symbols": (warmup or {}).get("symbols_returned") or [],
    }
    ready = provider_readiness_state(cfg, symbols=symbols)
    normalized = int(diag.get("parser_result_count") or 0)
    returned = int(diag.get("returned_symbol_security_count") or 0)
    mapped_symbols = {str(k).upper() for k in (mapping.get("mapping") or {})}
    normalized_symbols = {str(s).upper() for s in diag.get("parser_symbols") or []}
    missing_normalized = [s for s in symbols if s in mapped_symbols and s not in normalized_symbols]
    provider_error = str(diag.get("provider_error_message") or "").upper()
    direct_probe_state = "PROVIDER_NOT_READY"
    if "401" in provider_error or "403" in provider_error or "UNAUTHORIZED" in provider_error or "AUTH" in provider_error:
        direct_probe_state = "PROVIDER_AUTH_FAILED"
    elif symbols and normalized >= len(symbols) and not missing_normalized:
        direct_probe_state = "CORE_DATA_READY"
    elif normalized:
        direct_probe_state = "PROVIDER_PARTIAL_READY"
    cache_state = ready.get("provider_readiness_state")
    headline_state = direct_probe_state if direct_probe_state in {"CORE_DATA_READY", "PROVIDER_AUTH_FAILED"} else cache_state
    return {
        "final30_count": len(symbols) if final30 else None,
        "final30_mapped_security_ids_count": len(mapping.get("mapping") or {}),
        "dhan_ltp_returned_id_count": returned,
        "normalized_symbol_price_count": normalized,
        "missing_normalized_symbols": missing_normalized,
        "provider_readiness_state": headline_state,
        "direct_probe_readiness_state": direct_probe_state,
        "cache_readiness_state": cache_state,
        "provider_error_message": diag.get("provider_error_message"),
        "no_secrets": bool(no_secrets),
        "cache_write": bool(write_cache),
        "cache_write_status": (warmup or {}).get("status") if write_cache else None,
        "order_calls": 0,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Read-only Dhan provider diagnostics.")
    parser.add_argument("--final30", action="store_true")
    parser.add_argument("--no-secrets", action="store_true")
    parser.add_argument("--write-cache", action="store_true", help="Hydrate provider caches for the bounded requested universe.")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    report = build_report(final30=args.final30, no_secrets=args.no_secrets, write_cache=args.write_cache)
    if args.json:
        print(json.dumps(report, indent=2, sort_keys=True))
    else:
        for key, value in report.items():
            if value is not None:
                print(f"{key}: {value}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
