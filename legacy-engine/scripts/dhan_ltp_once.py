#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.config import load_config
from app.dhan_market_data import dhan_ltp_forced_refresh_diagnostic, data_status, provider_readiness_state
from app.storage import read_only_state_context


def _diagnostic_status(out: dict, *, dry_run: bool) -> str:
    if dry_run:
        return "DRY_RUN_READ_ONLY"
    error = str(out.get("provider_error_message") or out.get("provider_block_reason") or "").upper()
    provider_status = str(out.get("provider_status") or "").upper()
    readiness = str(out.get("provider_readiness_state") or "").upper()
    http_status = out.get("http_status_code")
    parser_count = int(out.get("parser_result_count") or 0)
    returned_count = int(out.get("returned_symbol_security_count") or 0)
    event_ready_count = int(out.get("event_ready_symbol_count") or 0)
    event_evidence_status = str(out.get("event_evidence_status") or "").upper()

    if (
        not out.get("token_present")
        or not out.get("client_id_present")
        or http_status == 401
        or readiness == "PROVIDER_AUTH_FAILED"
        or any(term in error for term in ("UNAUTHORIZED", "AUTH_", "TOKEN_MISSING", "TOKEN_MALFORMED"))
    ):
        return "BLOCKED_AUTH"
    if (
        isinstance(http_status, int)
        and 200 <= http_status < 300
        and parser_count > 0
        and returned_count > 0
        and event_ready_count > 0
        and event_evidence_status == "DHAN_EVENT_TIME_READY"
        and not out.get("provider_error_message")
    ):
        # The direct response is current evidence. Historical cache/provider
        # blockers captured before the probe must not override a successful,
        # normalized response from this bounded request.
        return "CORE_LTP_READY"
    if (
        out.get("cooldown_active")
        or provider_status in {"RATE_LIMITED", "PROVIDER_RATE_LIMITED", "PROVIDER_COOLDOWN_ACTIVE"}
        or any(term in error for term in ("RATE_LIMIT", "COOLDOWN", "HTTP_429", "TOO MANY"))
    ):
        return "BLOCKED_RATE_LIMIT_OR_COOLDOWN"
    if provider_status in {"STALE_CACHE", "CACHE_FALLBACK", "CACHE_ONLY"} or "STALE" in error:
        return "BLOCKED_STALE_CACHE"
    if any(term in error for term in ("ENTITLEMENT", "EMPTY_DATA", "EMPTY CACHE")) or provider_status in {
        "ENTITLEMENT_EMPTY",
        "EMPTY_CACHE",
    }:
        return "BLOCKED_ENTITLEMENT_OR_EMPTY_DATA"
    if any(term in error for term in ("MARKET_CLOSED", "HOLIDAY", "PREOPEN", "POST_MARKET")):
        return "BLOCKED_MARKET_SESSION"
    if "SECURITY ID" in error or "MAPPING" in error:
        return "BLOCKED_MAPPING"
    if provider_status in {"NO_DATA", "PROVIDER_NOT_READY"} or "NO LTP" in error or "NO_DATA" in error:
        return "BLOCKED_PROVIDER_DATA"
    return "BLOCKED_PROVIDER_ERROR"


def main() -> int:
    parser = argparse.ArgumentParser(description="One-shot sanitized Dhan LTP diagnostic.")
    parser.add_argument("--force", action="store_true", help="Allow one guarded Dhan call if market open and cooldown clear.")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="Build request metadata without calling Dhan (default).")
    mode.add_argument("--execute", action="store_true", help="Actually run the guarded diagnostic.")
    args = parser.parse_args()

    dry_run = not args.execute
    if dry_run:
        with read_only_state_context():
            return _run(args, dry_run=True)
    return _run(args, dry_run=False)


def _run(args: argparse.Namespace, *, dry_run: bool) -> int:
    cfg = load_config()
    out = {
        "token_present": bool(cfg.dhan_access_token),
        "client_id_present": bool(cfg.dhan_client_id),
    }
    status = data_status(cfg, persist_snapshot=not dry_run, mutate_provider_state=not dry_run)
    readiness = provider_readiness_state(cfg, mutate_provider_state=not dry_run)
    out.update(
        {
            "provider_readiness_state": readiness.get("provider_readiness_state")
            or status.get("reason")
            or status.get("provider_block_reason")
            or status.get("provider_status")
            or "UNKNOWN",
            "provider_legacy_readiness_state": readiness.get("provider_legacy_readiness_state"),
            "provider_status": status.get("provider_status") or "UNKNOWN",
            "provider_error_summary": readiness.get("provider_error_summary"),
            "provider_block_reason": status.get("provider_block_reason") or status.get("reason") or readiness.get("provider_error_summary"),
            "cooldown_active": bool(status.get("cooldown_active") or readiness.get("cooldown_active")),
            "cooldown_remaining_seconds": status.get("cooldown_remaining_seconds"),
            "cooldown_until": readiness.get("cooldown_until"),
            "cache_age_seconds": status.get("cache_age_seconds") if status.get("cache_age_seconds") is not None else readiness.get("cache_age_seconds"),
            "cache_stale": readiness.get("cache_stale"),
            "fresh_ltp_count": readiness.get("fresh_ltp_count"),
            "missing_ltp_count": readiness.get("missing_ltp_count"),
            "stale_ltp_count": readiness.get("stale_ltp_count"),
            "fresh_candle_count": readiness.get("fresh_candle_count"),
            "stale_candle_count": readiness.get("stale_candle_count"),
            "ltp_count": status.get("ltp_count"),
            "candle_count": status.get("candle_count"),
            "data_ready_for_paper_cycle": bool(status.get("data_ready_for_paper_cycle")),
            "trading_ready": bool(readiness.get("trading_ready")),
            "safe_next_action": status.get("safe_next_action"),
            "status_source": "READ_ONLY_CACHE_STATUS" if dry_run else "PERSISTED_PROVIDER_STATUS",
        }
    )
    if status.get("cooldown_active") and not dry_run:
        out.update({"provider_error_message": "PROVIDER_COOLDOWN_ACTIVE", "cooldown_remaining_seconds": status.get("cooldown_remaining_seconds")})
    else:
        symbols = (getattr(cfg, "data_warmup_core_symbols", None) or cfg.symbols)[: getattr(cfg, "data_warmup_max_symbols_startup", 6)]
        out.update(
            dhan_ltp_forced_refresh_diagnostic(
                symbols,
                cfg,
                force=args.force,
                dry_run=dry_run,
                persist_cache=not dry_run,
            )
        )
    out["diagnostic_status"] = _diagnostic_status(out, dry_run=dry_run)
    out["diagnostic_scope"] = "CORE_SAMPLE"
    out["final30_ltp_ready"] = False
    out["live_probe_success"] = out["diagnostic_status"] in {"CORE_LTP_READY", "DHAN_LTP_READY"}
    print(json.dumps(out, indent=2, default=str))
    return 0 if dry_run or out["live_probe_success"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
