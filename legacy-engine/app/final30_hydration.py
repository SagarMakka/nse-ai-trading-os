from __future__ import annotations

import time
from datetime import datetime, timezone
from typing import Any
from zoneinfo import ZoneInfo

from app.candidate_normalizer import candidate_symbol, normalize_candidates
from app.storage import read_json, write_json
from app.trade_data_readiness import (
    API_BUDGET_BLOCKED,
    DHAN_CANDLE_ENDPOINT_ERROR,
    FINAL30_TRADE_DATA_READY,
    HYDRATION_RETRY_PENDING,
    NO_LTP,
    REPLACEMENT_REQUIRED,
    SECURITY_ID_MAPPING_ERROR,
    STALE_CANDLE_CACHE,
    STALE_LTP,
    SYMBOL_ILLIQUID_NO_CANDLES,
    SYMBOL_HYDRATION_RETRY_PENDING,
    _ltp_lookup,
    _security_id_map,
    final30_trade_data_status,
    symbol_trade_data_readiness,
)
from app.universe_buckets import valid_nse_eq_symbol
from app.universe_discovery import FINAL_30_TODAY_FILE, FINAL_COUNT, final_30_lock_status

IST = ZoneInfo("Asia/Kolkata")
STATE_FILE = "final30_hydration_state.json"

CANDLE_RETRY_REASONS = {
    STALE_CANDLE_CACHE,
    SYMBOL_ILLIQUID_NO_CANDLES,
    SYMBOL_HYDRATION_RETRY_PENDING,
    DHAN_CANDLE_ENDPOINT_ERROR,
}
LTP_RETRY_REASONS = {STALE_LTP, NO_LTP}
FINAL30_LTP_REFRESH_INSUFFICIENT = "FINAL30_LTP_REFRESH_INSUFFICIENT"
SECURITY_ID_MAPPING_MISSING_FINAL30 = "SECURITY_ID_MAPPING_MISSING_FINAL30"
REFRESH_RETRY_STATUSES = {HYDRATION_RETRY_PENDING, "LTP_REFRESH_REQUIRED"}
GLOBAL_PROVIDER_FAILURE_STATUSES = {
    "PROVIDER_COOLDOWN_ACTIVE",
    "RATE_LIMITED",
    "STALE_CACHE",
    "UNAUTHORIZED",
    "DHAN_TOKEN_UNAUTHORIZED",
    "PROVIDER_AUTH_FAILED",
    "MARKET_CLOSED",
}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _today() -> str:
    return datetime.now(IST).date().isoformat()


def _as_int(value: Any, default: int = 0) -> int:
    try:
        if value in {None, ""}:
            return default
        return int(value)
    except Exception:
        return default


def _symbol(value: Any) -> str:
    return str(candidate_symbol(value) or value or "").upper().strip()


def _dedupe_symbols(values: list[Any]) -> list[str]:
    out: list[str] = []
    for value in values:
        symbol = _symbol(value)
        if symbol and symbol not in out and valid_nse_eq_symbol(symbol):
            out.append(symbol)
    return out


def _load_state() -> dict[str, Any]:
    state = read_json(STATE_FILE, {}) or {}
    if not isinstance(state, dict) or state.get("date") != _today():
        return {"date": _today(), "symbols": {}, "replacements": []}
    state.setdefault("symbols", {})
    state.setdefault("replacements", [])
    return state


def _save_state(state: dict[str, Any]) -> None:
    write_json(STATE_FILE, state)


def _max_retries(cfg: Any | None) -> int:
    return max(1, _as_int(getattr(cfg, "final30_hydration_max_retries", None), 2))


def _max_hydration_symbols(cfg: Any | None) -> int:
    return max(1, min(30, _as_int(getattr(cfg, "final30_hydration_max_symbols_per_run", None), 30)))


def _max_replacements(cfg: Any | None) -> int:
    return max(0, min(30, _as_int(getattr(cfg, "final30_replacement_cap_per_day", None), 5)))


def _paper_safety_ok(cfg: Any | None) -> bool:
    return bool(
        str(getattr(cfg, "trading_mode", "PAPER")).upper() == "PAPER"
        and not bool(getattr(cfg, "allow_live_trading", False))
        and not bool(getattr(cfg, "dhan_live_order_enabled", False))
    )


def _bad_rows_by_symbol(status: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {
        str(row.get("symbol") or "").upper(): row
        for row in (status.get("bad_symbols") or [])
        if isinstance(row, dict) and row.get("symbol")
    }


def _enrich_attempt_status(status: dict[str, Any], state: dict[str, Any], cfg: Any | None) -> dict[str, Any]:
    max_retries = _max_retries(cfg)
    bad_rows = []
    hydration_pending: list[str] = []
    replacement_required: list[str] = []
    for row in status.get("bad_symbols") or []:
        if not isinstance(row, dict):
            continue
        symbol = str(row.get("symbol") or "").upper()
        attempts = _as_int(((state.get("symbols") or {}).get(symbol) or {}).get("hydration_attempts"))
        reason = str(row.get("reason") or "")
        needs_candles = (
            reason in CANDLE_RETRY_REASONS
            or _as_int(row.get("candle_count")) < _as_int(row.get("required_candle_count"), 5)
        )
        enriched = {**row, "hydration_attempts": attempts}
        if needs_candles and attempts >= max_retries:
            enriched["hydration_status"] = REPLACEMENT_REQUIRED
            enriched["next_safe_action"] = "REPLACE_FINAL30_SYMBOL"
            replacement_required.append(symbol)
        elif needs_candles:
            enriched["hydration_status"] = HYDRATION_RETRY_PENDING
            enriched["next_safe_action"] = "HYDRATE_FINAL30_SYMBOL"
            hydration_pending.append(symbol)
        bad_rows.append(enriched)
    summary = dict(status.get("failure_summary") or {})
    summary[HYDRATION_RETRY_PENDING] = len(hydration_pending)
    summary[REPLACEMENT_REQUIRED] = len(replacement_required)
    has_bad_rows = bool(bad_rows)
    return {
        **status,
        "bad_symbols": bad_rows,
        "hydration_pending_count": len(hydration_pending),
        "hydration_pending_symbols": hydration_pending,
        "replacement_required_count": len(replacement_required),
        "replacement_required_symbols": replacement_required,
        "failure_summary": summary,
        "next_safe_action": "RUN_FINAL30_HYDRATION_OR_REPLACEMENT" if has_bad_rows else "EVALUATE_DATA_READY_SYMBOLS",
        "next_data_action": "RUN_FINAL30_HYDRATION_OR_REPLACEMENT" if has_bad_rows else "EVALUATE_DATA_READY_SYMBOLS",
    }


def final30_trade_data_preflight(
    symbols: list[Any] | None = None,
    cfg: Any | None = None,
    *,
    security_map: dict[str, Any] | None = None,
    allow_security_lookup: bool = True,
    ignore_missing_security_id: bool = False,
) -> dict[str, Any]:
    """Read-only Final30TradeDataPreflight diagnostics."""
    lock = final_30_lock_status()
    final_symbols = _dedupe_symbols(symbols or lock.get("final_30_symbols") or lock.get("symbols") or [])
    state = _load_state()
    status = (
        final30_trade_data_status(
            final_symbols,
            cfg,
            security_map=security_map,
            allow_security_lookup=allow_security_lookup,
            ignore_missing_security_id=ignore_missing_security_id,
        )
        if final_symbols
        else final30_trade_data_status(
            [],
            cfg,
            security_map=security_map,
            allow_security_lookup=allow_security_lookup,
            ignore_missing_security_id=ignore_missing_security_id,
        )
    )
    status = _enrich_attempt_status(status, state, cfg)
    return {
        "preflight": "Final30TradeDataPreflight",
        "status": "PASS" if status.get("final30_trade_data_status") == FINAL30_TRADE_DATA_READY else "BLOCKED",
        "trading_date": lock.get("date") or lock.get("trading_date"),
        "freshness_class": lock.get("freshness_class") or "CURRENT",
        "final_30_lock_status": lock.get("final_30_lock_status"),
        "final_30_count": len(final_symbols),
        "symbols": final_symbols,
        "bounded_scope": "FINAL30_ACTIVE_PULSE_ONLY",
        "full_scan_used": False,
        "full_scan_allowed": False,
        "hydration_attempt_status": state,
        **status,
    }


def _record_attempts(state: dict[str, Any], symbols: list[str], result: dict[str, Any] | None) -> None:
    status = str((result or {}).get("status") or (result or {}).get("provider_status") or "").upper()
    reason = str((result or {}).get("reason") or (result or {}).get("provider_failure_reason") or status or "UNKNOWN")
    if status in GLOBAL_PROVIDER_FAILURE_STATUSES or reason.upper() in GLOBAL_PROVIDER_FAILURE_STATUSES:
        runs = state.setdefault("provider_failures", [])
        if isinstance(runs, list):
            runs.append(
                {
                    "timestamp": _now(),
                    "status": status,
                    "reason": reason,
                    "affected_symbols_count": len(symbols),
                    "per_symbol_attempt_incremented": False,
                }
            )
            del runs[:-100]
        return
    per_symbol = state.setdefault("symbols", {})
    for symbol in symbols:
        row = per_symbol.setdefault(symbol, {})
        row["hydration_attempts"] = _as_int(row.get("hydration_attempts")) + 1
        row["last_attempt_at"] = _now()
        row["last_attempt_status"] = status
        row["last_attempt_reason"] = reason


def _record_run_result(state: dict[str, Any], result: dict[str, Any]) -> None:
    state["last_refresh_at"] = _now()
    state["last_result"] = {
        "status": result.get("status"),
        "action": result.get("action"),
        "refresh_attempted_count": result.get("refresh_attempted_count"),
        "refresh_success_count": result.get("refresh_success_count"),
        "refresh_failed_count": result.get("refresh_failed_count"),
        "trade_data_ready_count": ((result.get("after") or {}) if isinstance(result.get("after"), dict) else {}).get("trade_data_ready_count"),
        "exact_blocker": ((result.get("after") or {}) if isinstance(result.get("after"), dict) else {}).get("exact_blocker"),
        "next_data_action": result.get("next_data_action"),
        "budget_status": result.get("budget_status"),
    }
    _save_state(state)


def latest_hydration_result_summary() -> dict[str, Any]:
    state = _load_state()
    result = state.get("last_result") if isinstance(state.get("last_result"), dict) else {}
    if not result:
        return {}
    return {
        **result,
        "last_refresh_at": state.get("last_refresh_at"),
        "date": state.get("date"),
    }


def _refresh_stats(before: dict[str, Any], after: dict[str, Any], symbols: list[str]) -> dict[str, Any]:
    after_ready = set(after.get("ready_symbols") or [])
    attempted = list(dict.fromkeys(symbols))
    success = [symbol for symbol in attempted if symbol in after_ready]
    return {
        "refresh_attempted_count": len(attempted),
        "refresh_success_count": len(success),
        "refresh_failed_count": max(0, len(attempted) - len(success)),
        "refresh_attempted_symbols": attempted,
        "refresh_success_symbols": success,
        "last_refresh_at": _now() if attempted else None,
        "next_refresh_at": None,
        "refresh_blocker": after.get("exact_blocker"),
    }


def _ltp_refresh_symbols(status: dict[str, Any], final_symbols: list[str], cfg: Any | None) -> list[str]:
    bad_rows = _bad_rows_by_symbol(status)
    stale_or_missing = [
        symbol
        for symbol, row in bad_rows.items()
        if str(row.get("reason") or "") in LTP_RETRY_REASONS
        or str(row.get("hydration_status") or "") == "LTP_REFRESH_REQUIRED"
    ]
    if not stale_or_missing:
        return []
    # If every symbol aged out while candle hydration was running, refresh the
    # bounded locked universe once so the final scan sees a coherent snapshot.
    if len(stale_or_missing) >= len(final_symbols):
        return final_symbols[:_max_hydration_symbols(cfg)]
    return stale_or_missing[:_max_hydration_symbols(cfg)]


def _only_ltp_gap(status: dict[str, Any]) -> bool:
    bad_rows = status.get("bad_symbols") or []
    if not bad_rows:
        return False
    for row in bad_rows:
        if not isinstance(row, dict):
            return False
        reason = str(row.get("reason") or "")
        hydration_status = str(row.get("hydration_status") or "")
        if reason not in LTP_RETRY_REASONS and hydration_status != "LTP_REFRESH_REQUIRED":
            return False
    return True


def _refresh_ltp_if_needed(
    status: dict[str, Any],
    final_symbols: list[str],
    cfg: Any | None,
    *,
    no_heal: bool,
    force_refresh: bool = True,
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    refresh_symbols = _ltp_refresh_symbols(status, final_symbols, cfg)
    if not refresh_symbols or no_heal:
        return status, None
    try:
        from app.market_data_router import router_bounded_ltp_refresh

        result = router_bounded_ltp_refresh(refresh_symbols, cfg)
    except Exception as exc:
        result = {"provider_status": "LTP_REFRESH_FAILED", "provider_failure_reason": str(exc)[:160]}
    return final30_trade_data_status(final_symbols, cfg), {
        "status": result.get("provider_status") or result.get("status"),
        "provider_status": result.get("provider_status"),
        "provider_failure_reason": result.get("provider_failure_reason"),
        "requested_symbols_count": len(refresh_symbols),
        "returned_symbols_count": result.get("returned_symbols_count"),
        "cache_age_seconds": result.get("cache_age_seconds"),
        "refresh_symbols": refresh_symbols,
        "force_refresh": force_refresh,
        "full_scan_used": False,
        "bounded_scope": "FINAL30_LOCKED",
    }


def targeted_final30_ltp_refresh(
    cfg: Any | None = None,
    *,
    max_attempts: int = 3,
    backoff_seconds: float = 1.0,
) -> dict[str, Any]:
    """Refresh Dhan LTP for the locked Final30 only and re-evaluate readiness."""
    lock = final_30_lock_status()
    final_symbols = _dedupe_symbols(lock.get("final_30_symbols") or lock.get("symbols") or [])
    minimum = _as_int(getattr(cfg, "min_trade_ready_final30", None), 20)
    if lock.get("final_30_lock_status") != "LOCKED" or not final_symbols:
        return {
            "status": "FINAL30_NOT_LOCKED",
            "final30_ltp_refresh_attempted": False,
            "requested_symbol_count": len(final_symbols),
            "mapped_security_id_count": 0,
            "refreshed_ltp_count": 0,
            "stale_ltp_count_after": None,
            "trade_ready_count_after": 0,
            "minimum_trade_ready": minimum,
            "failed_symbols_sample": final_symbols[:10],
            "exact_blocker": "FINAL30_NOT_LOCKED",
            "next_safe_action": "LOCK_FINAL30_FIRST",
            "permit_consumed": False,
            "runtime_started": False,
            "full_scan_used": False,
        }
    if not _paper_safety_ok(cfg):
        return {
            "status": "PAPER_SAFETY_BLOCKED",
            "final30_ltp_refresh_attempted": False,
            "requested_symbol_count": len(final_symbols),
            "mapped_security_id_count": 0,
            "refreshed_ltp_count": 0,
            "stale_ltp_count_after": None,
            "trade_ready_count_after": 0,
            "minimum_trade_ready": minimum,
            "failed_symbols_sample": [],
            "exact_blocker": "PAPER_SAFETY_BLOCKED",
            "next_safe_action": "RESTORE_PAPER_SAFETY_FLAGS",
            "permit_consumed": False,
            "runtime_started": False,
            "full_scan_used": False,
        }

    try:
        from app.instruments import find_security_ids

        mapping_result = find_security_ids(final_symbols)
    except Exception:
        mapping_result = {"mapping": {}, "missing": final_symbols}
    security_map = mapping_result.get("mapping") if isinstance(mapping_result, dict) else {}
    security_map = {str(symbol).upper(): str(sec_id) for symbol, sec_id in (security_map or {}).items() if sec_id}
    missing = [symbol for symbol in final_symbols if symbol not in security_map]
    if missing:
        before = final30_trade_data_status(final_symbols, cfg, security_map=security_map, allow_security_lookup=False)
        return {
            "status": "BLOCKED",
            "final30_ltp_refresh_attempted": False,
            "requested_symbol_count": len(final_symbols),
            "mapped_security_id_count": len(security_map),
            "refreshed_ltp_count": 0,
            "stale_ltp_count_after": before.get("stale_ltp_count"),
            "trade_ready_count_after": before.get("trade_data_ready_count"),
            "minimum_trade_ready": before.get("min_trade_ready_final30") or minimum,
            "failed_symbols_sample": missing[:10],
            "missing_security_id_symbols_sample": missing[:10],
            "exact_blocker": SECURITY_ID_MAPPING_MISSING_FINAL30,
            "next_safe_action": "HYDRATE_OR_REPLACE_SYMBOL",
            "permit_consumed": False,
            "runtime_started": False,
            "full_scan_used": False,
            "exchange_segment": str(getattr(cfg, "dhan_exchange_segment", "NSE_EQ")).upper(),
            "after": before,
        }

    attempts: list[dict[str, Any]] = []
    max_attempts = max(1, min(3, int(max_attempts or 3)))
    backoff_seconds = max(0.0, float(backoff_seconds or 0.0))
    after: dict[str, Any] = final30_trade_data_status(final_symbols, cfg, security_map=security_map, allow_security_lookup=False)
    for attempt in range(max_attempts):
        try:
            from app.dhan_market_data import get_dhan_ltp_snapshot

            snapshot = get_dhan_ltp_snapshot(final_symbols, cfg, force_refresh=True)
        except Exception as exc:
            snapshot = {"provider_status": "LTP_REFRESH_FAILED", "provider_failure_reason": str(exc)[:160], "prices": {}}
        prices = snapshot.get("prices") if isinstance(snapshot.get("prices"), dict) else {}
        attempts.append(
            {
                "attempt": attempt + 1,
                "provider_status": snapshot.get("provider_status") or snapshot.get("status"),
                "provider_failure_reason": snapshot.get("provider_failure_reason"),
                "refreshed_ltp_count": len(prices),
            }
        )
        after = final30_trade_data_status(final_symbols, cfg, security_map=security_map, allow_security_lookup=False)
        if _as_int(after.get("trade_data_ready_count")) >= _as_int(after.get("min_trade_ready_final30"), minimum):
            break
        if attempt < max_attempts - 1 and backoff_seconds:
            time.sleep(backoff_seconds)

    trade_ready_after = _as_int(after.get("trade_data_ready_count"))
    minimum_after = _as_int(after.get("min_trade_ready_final30"), minimum)
    stale_after = _as_int(after.get("stale_ltp_count"))
    missing_after = _as_int((after.get("failure_summary") or {}).get(NO_LTP) if isinstance(after.get("failure_summary"), dict) else 0)
    sufficient = trade_ready_after >= minimum_after
    failed_symbols = [
        str(row.get("symbol"))
        for row in after.get("bad_symbols") or []
        if isinstance(row, dict) and str(row.get("reason") or "") in LTP_RETRY_REASONS
    ]
    exact_blocker = None if sufficient else FINAL30_LTP_REFRESH_INSUFFICIENT
    if exact_blocker:
        after = {**after, "exact_blocker": exact_blocker, "next_data_action": "RUN_FINAL30_LTP_REFRESH"}
    return {
        "status": "FINAL30_LTP_REFRESH_READY" if sufficient else "BLOCKED",
        "final30_ltp_refresh_attempted": True,
        "requested_symbol_count": len(final_symbols),
        "mapped_security_id_count": len(security_map),
        "refreshed_ltp_count": max((attempt.get("refreshed_ltp_count") or 0) for attempt in attempts) if attempts else 0,
        "stale_ltp_count_after": stale_after,
        "missing_ltp_count_after": missing_after,
        "trade_ready_count_after": trade_ready_after,
        "minimum_trade_ready": minimum_after,
        "failed_symbols_sample": failed_symbols[:10],
        "exact_blocker": exact_blocker,
        "next_safe_action": "EVALUATE_DATA_READY_SYMBOLS" if sufficient else "RUN_FINAL30_LTP_REFRESH",
        "permit_consumed": False,
        "runtime_started": False,
        "full_scan_used": False,
        "exchange_segment": str(getattr(cfg, "dhan_exchange_segment", "NSE_EQ")).upper(),
        "attempt_count": len(attempts),
        "attempts": attempts,
        "after": after,
    }


def _candidate_rows() -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    active = read_json("active_universe_today.json", {}) or {}
    if isinstance(active, dict):
        for row in normalize_candidates(active.get("validated_symbols") or []):
            rows.append({**row, "replacement_source": "ACTIVE_UNIVERSE"})
    for filename, source in (
        ("watchlist_injection_pool.json", "PULSE_POOL"),
        ("intraday_injection_pool.json", "PULSE_POOL"),
    ):
        payload = read_json(filename, {}) or {}
        raw_rows = payload.get("symbols") if isinstance(payload, dict) else payload if isinstance(payload, list) else []
        for row in normalize_candidates(raw_rows or []):
            rows.append({**row, "replacement_source": source})
    deduped: dict[str, dict[str, Any]] = {}
    for row in rows:
        symbol = _symbol(row)
        if symbol and symbol not in deduped and valid_nse_eq_symbol(symbol):
            deduped[symbol] = {**row, "symbol": symbol}
    return list(deduped.values())


def _validated_replacement(
    bad_symbol: str,
    final_symbols: list[str],
    failed_symbols: set[str],
    cfg: Any | None,
    *,
    candidate_rows: list[dict[str, Any]] | None = None,
    ltp_lookup: dict[str, dict[str, Any]] | None = None,
    security_map: dict[str, str] | None = None,
) -> dict[str, Any] | None:
    existing = {s.upper() for s in final_symbols}
    for row in candidate_rows if candidate_rows is not None else _candidate_rows():
        symbol = _symbol(row)
        if not symbol or symbol in existing or symbol in failed_symbols:
            continue
        readiness = symbol_trade_data_readiness(
            symbol,
            cfg,
            ltp_lookup=ltp_lookup,
            security_map=security_map,
        )
        if not readiness.get("trade_data_ready"):
            continue
        if not readiness.get("fresh_ltp") or not readiness.get("fresh_candle") or not readiness.get("security_id_present"):
            continue
        return {
            **row,
            "symbol": symbol,
            "replaces": bad_symbol,
            "replacement_reason": "VALIDATED_CURRENT_DAY_TRADE_DATA_READY",
            "replacement_validation": readiness,
        }
    return None


def _replace_in_lock(
    lock: dict[str, Any],
    replacements: list[dict[str, Any]],
    *,
    state: dict[str, Any],
    cfg: Any | None = None,
) -> dict[str, Any]:
    # R21.6: a valid same-day exact-30 lock owns membership for the rest of
    # the trading day. Provider degradation may change readiness, never
    # canonical membership. Automated hydration/recovery is readiness-only.
    _r21_6_locked_symbols = _dedupe_symbols(
        (lock.get("final_30_symbols") or lock.get("symbols") or [])
        if isinstance(lock, dict) else []
    )
    _r21_6_lock_status = str(
        (lock.get("final_30_lock_status") or lock.get("status") or "")
        if isinstance(lock, dict) else ""
    ).upper()
    if _r21_6_lock_status in {"LOCKED", "FINAL30_LOCKED"} and len(_r21_6_locked_symbols) == FINAL_COUNT:
        return {
            **lock,
            "replacement_blocked": True,
            "replacement_block_reason": "FINAL30_EXACT30_MEMBERSHIP_IMMUTABLE",
            "replacement_attempted": False,
        }

    from app.final30_mutation_service import mutate_final30_replacements, protected_final30_symbols

    committed = mutate_final30_replacements(
        lock,
        replacements,
        cfg=cfg,
        protected_symbols=protected_final30_symbols(),
        max_replacements=_max_replacements(cfg),
        source_name="final30_hydration._replace_in_lock",
        mutation_reason="FINAL30_HYDRATION_REPLACEMENT",
    )
    audit = list((lock.get("final30_replacement_audit") or [])) + list(replacements)
    state["replacements"] = audit
    return committed


def hydrate_or_replace_final30(cfg: Any | None = None, *, no_heal: bool = False) -> dict[str, Any]:
    """Hydrate Final30 candles without changing locked membership.

    This function never scans the full NSE universe. It only touches the locked
    Final30 symbols and already-built active/pulse pools.
    """
    lock = final_30_lock_status()
    final_symbols = _dedupe_symbols(lock.get("final_30_symbols") or lock.get("symbols") or [])
    if lock.get("final_30_lock_status") != "LOCKED" or not final_symbols:
        return {
            "status": "FINAL30_NOT_LOCKED",
            "action": "NOOP",
            "final_30_lock_status": lock.get("final_30_lock_status"),
            "next_data_action": "LOCK_FINAL30_FIRST",
            "full_scan_used": False,
        }
    if not _paper_safety_ok(cfg):
        return {
            "status": "PAPER_SAFETY_BLOCKED",
            "action": "NOOP",
            "next_data_action": "RESTORE_PAPER_SAFETY_FLAGS",
            "full_scan_used": False,
        }

    state = _load_state()
    before = _enrich_attempt_status(final30_trade_data_status(final_symbols, cfg), state, cfg)
    if before.get("final30_trade_data_status") == FINAL30_TRADE_DATA_READY and not before.get("bad_symbols"):
        result = {
            "status": FINAL30_TRADE_DATA_READY,
            "action": "NOOP_READY",
            "before": before,
            "after": before,
            "full_scan_used": False,
            "refresh_attempted_count": 0,
            "refresh_success_count": 0,
            "refresh_failed_count": 0,
            "refresh_blocker": None,
            "budget_status": "NOT_NEEDED",
        }
        _record_run_result(state, result)
        return result

    pre_ltp_refresh_status = before
    direct_ltp_status, direct_ltp_refresh = _refresh_ltp_if_needed(
        before,
        final_symbols,
        cfg,
        no_heal=no_heal,
        force_refresh=True,
    )
    if direct_ltp_refresh is not None:
        refresh_symbols = list(direct_ltp_refresh.get("refresh_symbols") or [])
        _record_attempts(state, refresh_symbols, direct_ltp_refresh)
        _save_state(state)
        after_ltp_refresh = _enrich_attempt_status(direct_ltp_status, state, cfg)
        if after_ltp_refresh.get("final30_trade_data_status") == FINAL30_TRADE_DATA_READY and not after_ltp_refresh.get("bad_symbols"):
            stats = _refresh_stats(pre_ltp_refresh_status, after_ltp_refresh, refresh_symbols)
            result = {
                "status": FINAL30_TRADE_DATA_READY,
                "action": "FINAL30_BOUNDED_LTP_REFRESH",
                "before": pre_ltp_refresh_status,
                "after": after_ltp_refresh,
                "direct_ltp_refresh": direct_ltp_refresh,
                "hydration_result": None,
                "post_hydration_ltp_refresh": None,
                "full_scan_used": False,
                "full_scan_allowed": False,
                "next_data_action": after_ltp_refresh.get("next_data_action"),
                "budget_status": str(direct_ltp_refresh.get("status") or "UNKNOWN"),
                **stats,
            }
            _record_run_result(state, result)
            return result
        before = after_ltp_refresh
        if _only_ltp_gap(after_ltp_refresh):
            stats = _refresh_stats(pre_ltp_refresh_status, after_ltp_refresh, refresh_symbols)
            result = {
                "status": "DHAN_LTP_REFRESH_BLOCKED",
                "action": "FINAL30_BOUNDED_LTP_REFRESH",
                "before": pre_ltp_refresh_status,
                "after": after_ltp_refresh,
                "direct_ltp_refresh": direct_ltp_refresh,
                "hydration_result": None,
                "post_hydration_ltp_refresh": None,
                "full_scan_used": False,
                "full_scan_allowed": False,
                "next_data_action": "TRUE_EXTERNAL_DHAN_LTP_BLOCKER",
                "budget_status": str(direct_ltp_refresh.get("status") or "UNKNOWN"),
                **stats,
            }
            _record_run_result(state, result)
            return result

    bad_rows = _bad_rows_by_symbol(before)
    hydrate_symbols = [
        symbol
        for symbol, row in bad_rows.items()
        if row.get("hydration_status") in REFRESH_RETRY_STATUSES
        or str(row.get("reason") or "") in LTP_RETRY_REASONS
    ][:_max_hydration_symbols(cfg)]
    hydration_result: dict[str, Any] | None = None
    if hydrate_symbols and not no_heal:
        try:
            from app.dhan_market_data import warmup_market_data

            hydration_result = warmup_market_data(
                hydrate_symbols,
                cfg,
                max_symbols=len(hydrate_symbols),
                dry_run=False,
                force=True,
                mode="active_universe",
            )
        except Exception as exc:
            hydration_result = {"status": "HYDRATION_FAILED", "provider_failure_reason": str(exc)[:160]}
        _record_attempts(state, hydrate_symbols, hydration_result)
        _save_state(state)
    elif hydrate_symbols:
        hydration_result = {"status": "NOT_RUN", "reason": "NO_HEAL_STATUS_ONLY"}

    after_hydration = _enrich_attempt_status(final30_trade_data_status(final_symbols, cfg), state, cfg)
    post_hydration_ltp_refresh: dict[str, Any] | None = None
    refreshed_status, post_hydration_ltp_refresh = _refresh_ltp_if_needed(
        after_hydration,
        final_symbols,
        cfg,
        no_heal=no_heal,
        force_refresh=True,
    )
    if post_hydration_ltp_refresh is not None:
        after_hydration = _enrich_attempt_status(refreshed_status, state, cfg)
    budget_blocked = str((hydration_result or {}).get("status") or (hydration_result or {}).get("provider_status") or "").upper() in {
        "PROVIDER_COOLDOWN_ACTIVE",
        "RATE_LIMITED",
        "STALE_CACHE",
    }
    stats = _refresh_stats(before, after_hydration, hydrate_symbols)
    if budget_blocked:
        result = {
            "status": "DHAN_CANDLE_BUDGET_INSUFFICIENT",
            "action": API_BUDGET_BLOCKED,
            "before": before,
            "after": after_hydration,
            "hydration_result": hydration_result,
            "post_hydration_ltp_refresh": post_hydration_ltp_refresh,
            "full_scan_used": False,
            "next_data_action": "RUN_FINAL30_HYDRATION_OR_REPLACEMENT",
            "budget_status": "BUDGET_BLOCKED",
            **stats,
        }
        _record_run_result(state, result)
        return result
    if (after_hydration.get("final30_trade_data_status") == FINAL30_TRADE_DATA_READY and not after_hydration.get("bad_symbols")) or no_heal:
        result = {
            "status": after_hydration.get("final30_trade_data_status"),
            "action": "HYDRATION_ONLY" if hydrate_symbols else "NOOP_STATUS_ONLY",
            "before": before,
            "after": after_hydration,
            "hydration_result": hydration_result,
            "post_hydration_ltp_refresh": post_hydration_ltp_refresh,
            "full_scan_used": False,
            "next_data_action": after_hydration.get("next_data_action"),
            "budget_status": str((hydration_result or {}).get("api_budget_status") or (hydration_result or {}).get("status") or "UNKNOWN"),
            **stats,
        }
        _record_run_result(state, result)
        return result

    replacement_required = list(after_hydration.get("replacement_required_symbols") or [])
    final_status = _enrich_attempt_status(final30_trade_data_status(final_symbols, cfg), state, cfg)
    stats = _refresh_stats(before, final_status, hydrate_symbols)
    result = {
        "status": final_status.get("final30_trade_data_status"),
        "action": "HYDRATION_READINESS_ONLY_LOCKED_MEMBERSHIP",
        "before": before,
        "after": final_status,
        "hydration_result": hydration_result,
        "post_hydration_ltp_refresh": post_hydration_ltp_refresh,
        "replacements": [],
        "replacement_candidates_recommended": replacement_required,
        "replacements_used_today": 0,
        "replacement_cap_per_day": 0,
        "full_scan_used": False,
        "full_scan_allowed": False,
        "next_data_action": final_status.get("next_data_action"),
        "budget_status": str((hydration_result or {}).get("api_budget_status") or (hydration_result or {}).get("status") or "UNKNOWN"),
        **stats,
    }
    _record_run_result(state, result)
    return result
