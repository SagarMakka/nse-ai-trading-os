from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any
from zoneinfo import ZoneInfo

from app import storage
from app.candidate_normalizer import candidate_symbol, normalize_candidates
from app.stale_state_contract import CURRENT, evaluate_state_payload

IST = ZoneInfo("Asia/Kolkata")

CANONICAL_FINAL30_TRUTH_FILE = "final30_truth_today.json"
LEGACY_FINAL30_FILE = "final_30_today.json"
FINAL30_TARGET_COUNT = 30
DEFAULT_MIN_TRADE_READY = 20

LOCKED = "LOCKED"
BLOCK_NEW_ORDERS = "BLOCK_NEW_ORDERS"
MISSING = "MISSING"

FINAL30_NOT_LOCKED = "FINAL30_NOT_LOCKED"
FINAL30_LOCKED_TRADE_DATA_PARTIAL = "FINAL30_LOCKED_TRADE_DATA_PARTIAL"
FINAL30_TRADE_READY = "FINAL30_TRADE_READY"
FINAL30_TRUTH_DIVERGENCE = "FINAL30_TRUTH_DIVERGENCE"
FINAL30_DIAGNOSTIC_ONLY_STALE = "FINAL30_DIAGNOSTIC_ONLY_STALE"


@dataclass
class Final30Truth:
    trading_date: str
    lock_status: str = MISSING
    trade_readiness_status: str = FINAL30_NOT_LOCKED
    symbols: list[str] = field(default_factory=list)
    count: int = 0
    source: str = "UNKNOWN"
    updated_at: str = ""
    source_mode: str = "UNKNOWN"
    freshness_class: str = "UNKNOWN_DATE"
    current_vs_historical: str = "HISTORICAL_DIAGNOSTIC"
    router_ready_for_entry_count: int = 0
    router_ready_for_exit_monitor_count: int = 0
    trade_data_ready_count: int = 0
    min_trade_ready_final30: int = DEFAULT_MIN_TRADE_READY
    missing_candle_count: int = 0
    stale_candle_count: int = 0
    missing_ltp_count: int = 0
    stale_ltp_count: int = 0
    symbols_needing_hydration: list[str] = field(default_factory=list)
    symbols_needing_replacement: list[str] = field(default_factory=list)
    bad_symbols: list[dict[str, Any]] = field(default_factory=list)
    can_block_entries: bool = False
    can_greenlight_entries: bool = False
    next_data_action: str = "RUN_FINAL30_DISCOVERY"
    stale_reason: str | None = None
    invariant_warnings: list[str] = field(default_factory=list)
    source_lock_status: str | None = None
    source_mode_detail: str | None = None
    exact_blocker: str | None = FINAL30_NOT_LOCKED
    final30_trade_data_status: str | None = None
    router_status: str | None = None
    router_next_action: str | None = None
    freshness_checked_at: str | None = None
    final_30_health: str = "BLOCK_NEW_ORDERS"
    runtime_scan_symbols_count: int = 0
    canonical_version: int = 1
    generation: int = 0
    state_hash: str | None = None
    projection_generation: int = 0


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _now() -> str:
    return _now_utc().isoformat()


def today_ist() -> str:
    return _now_utc().astimezone(IST).date().isoformat()


def _as_int(value: Any, default: int = 0) -> int:
    try:
        if value in {None, ""}:
            return default
        return int(value)
    except Exception:
        return default


def _upper(value: Any, default: str = "") -> str:
    text = str(value or default or "").upper().strip()
    return text or default


def _symbol(value: Any) -> str:
    if isinstance(value, dict):
        value = candidate_symbol(value) or value.get("symbol")
    return str(value or "").upper().strip()


def _symbols_from_payload(payload: dict[str, Any], *, limit: int = FINAL30_TARGET_COUNT) -> list[str]:
    raw = payload.get("final_30_symbols") or payload.get("symbols") or payload.get("candidates") or []
    symbols: list[str] = []
    for row in normalize_candidates(raw):
        symbol = _symbol(row)
        if symbol and symbol not in symbols:
            symbols.append(symbol)
        if len(symbols) >= limit:
            break
    return symbols


def _exact_final30_membership_matches(
    canonical_symbols: list[Any], evidence_payload: dict[str, Any],
) -> bool:
    """Compare exact normalized membership without treating order as identity."""
    raw_evidence = (
        evidence_payload.get("final_30_symbols")
        or evidence_payload.get("symbols")
        or evidence_payload.get("candidates")
        or []
    )
    if not isinstance(raw_evidence, (list, tuple)):
        return False
    canonical = [_symbol(row) for row in normalize_candidates(canonical_symbols)]
    evidence = [_symbol(row) for row in normalize_candidates(raw_evidence)]
    return bool(
        len(canonical) == FINAL30_TARGET_COUNT
        and len(set(canonical)) == FINAL30_TARGET_COUNT
        and len(raw_evidence) == FINAL30_TARGET_COUNT
        and len(evidence) == FINAL30_TARGET_COUNT
        and len(set(evidence)) == FINAL30_TARGET_COUNT
        and set(canonical) == set(evidence)
    )


def _lock_file_for_date(date: str) -> str:
    return f"final_30_locked_{date}.json"


def _read_json(name: str, default: Any) -> Any:
    try:
        value = storage.read_json(name, default)
        return value if value is not None else default
    except Exception:
        return default


def _raw_status(payload: dict[str, Any]) -> str:
    return _upper(
        payload.get("final_30_lock_status")
        or payload.get("progressive_lock_status")
        or payload.get("status"),
        MISSING,
    )


def _is_locked_status(status: str) -> bool:
    return status in {LOCKED, "FINAL30_LOCKED"}


def _has_exact_final30(symbols: list[str]) -> bool:
    return (
        len(symbols) == FINAL30_TARGET_COUNT
        and len(set(symbols)) == FINAL30_TARGET_COUNT
    )


def _payload_current(payload: dict[str, Any], trading_date: str) -> bool:
    return bool(isinstance(payload, dict) and payload.get("date") == trading_date)


def _fresh_validated_rows(rows: list[Any]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for row in normalize_candidates(rows):
        symbol = _symbol(row)
        if not symbol:
            continue
        fresh_ltp = bool(row.get("current_day_validated") or row.get("fresh_ltp"))
        fresh_candle = bool(row.get("current_day_validated") or row.get("fresh_candle"))
        if fresh_ltp and fresh_candle:
            out.append({**row, "symbol": symbol, "fresh_ltp": True, "fresh_candle": True, "current_day_validated": True})
    return out


def _lock_from_active_universe(active: dict[str, Any], trading_date: str) -> dict[str, Any]:
    if not isinstance(active, dict) or active.get("date") != trading_date:
        return {}
    validated = _fresh_validated_rows(active.get("validated_symbols") or [])
    symbols = _symbols_from_payload({"symbols": validated})
    if not symbols:
        return {}
    breakdown = active.get("validation_breakdown") if isinstance(active.get("validation_breakdown"), dict) else {}
    status = _upper(breakdown.get("lock_status"))
    if status not in {"FINAL30_LOCKED", "PARTIAL_FINAL_LOCK", LOCKED} and len(symbols) < FINAL30_TARGET_COUNT:
        return {}
    selected = validated[:FINAL30_TARGET_COUNT]
    selected_symbols = _symbols_from_payload({"symbols": selected})
    if not selected_symbols:
        return {}
    full = _has_exact_final30(selected_symbols)
    return {
        "date": trading_date,
        "created_at": active.get("generated_at") or _now(),
        "generated_at": active.get("generated_at") or _now(),
        "locked_at": active.get("generated_at") or _now(),
        "last_updated_at": _now(),
        "source": "ADAPTIVE_UNIVERSE",
        "final_30_source": "ADAPTIVE_UNIVERSE",
        "status": "FINAL30_LOCKED" if full else "PARTIAL_FINAL_LOCK",
        "progressive_lock_status": "FINAL30_LOCKED" if full else "PARTIAL_FINAL_LOCK",
        "final_30_lock_status": LOCKED if full else BLOCK_NEW_ORDERS,
        "symbol_count": len(selected_symbols),
        "final_30_count": len(selected_symbols),
        "target_count": FINAL30_TARGET_COUNT,
        "target_final_count": FINAL30_TARGET_COUNT,
        "symbols": selected_symbols,
        "final_30_symbols": selected_symbols,
        "candidates": selected,
        "active_universe_count": active.get("active_universe_count"),
        "base_universe_count": active.get("base_universe_count"),
        "live_symbols_checked_count": active.get("live_symbols_checked_count"),
        "freshness_summary": {
            "current_day_fresh_validation": True,
            "fresh_ltp_count": len(selected_symbols),
            "fresh_candle_count": len(selected_symbols),
            "cache_only": False,
        },
        "validation_summary": {
            "validated_symbol_count": len(selected_symbols),
            "current_day_fresh_validation": True,
            "cache_fallback_tradable": False,
        },
        "current_day_fresh_validation_required": True,
        "cache_fallback_tradable": False,
        "current_tradable_universe_source": "FINAL30_LOCKED" if full else "NONE",
        "final_30_health": "HEALTHY" if full else "BLOCK_NEW_ORDERS",
        "health": "HEALTHY" if full else "BLOCK_NEW_ORDERS",
        "runtime_scan_symbols_count": len(selected_symbols) if full else 0,
        "reconciled_from": "active_universe_today.json",
    }


def _evidence_payloads(trading_date: str) -> list[tuple[str, dict[str, Any]]]:
    rows: list[tuple[str, dict[str, Any]]] = []
    today_lock = _read_json(LEGACY_FINAL30_FILE, {}) or {}
    if isinstance(today_lock, dict) and today_lock:
        rows.append((LEGACY_FINAL30_FILE, today_lock))
    dated_lock = _read_json(_lock_file_for_date(trading_date), {}) or {}
    if isinstance(dated_lock, dict) and dated_lock:
        rows.append((_lock_file_for_date(trading_date), dated_lock))
    active = _read_json("active_universe_today.json", {}) or {}
    active_lock = _lock_from_active_universe(active if isinstance(active, dict) else {}, trading_date)
    if active_lock:
        rows.append(("active_universe_today.json", active_lock))
    return rows


def _payload_rank(source_name: str, payload: dict[str, Any], trading_date: str) -> tuple[int, int, str]:
    symbols = _symbols_from_payload(payload)
    current = _payload_current(payload, trading_date)
    status = _raw_status(payload)
    locked = current and _is_locked_status(status) and bool(symbols)
    full = len(symbols) >= FINAL30_TARGET_COUNT
    source_priority = 0 if source_name == "active_universe_today.json" else 1
    if locked and full:
        return (4, -source_priority, str(payload.get("generated_at") or payload.get("locked_at") or ""))
    if locked:
        return (3, -source_priority, str(payload.get("generated_at") or payload.get("locked_at") or ""))
    if current and symbols:
        return (2, -source_priority, str(payload.get("generated_at") or payload.get("locked_at") or ""))
    return (1, -source_priority, str(payload.get("generated_at") or payload.get("locked_at") or ""))


def best_current_final30_evidence(trading_date: str | None = None) -> tuple[str | None, dict[str, Any]]:
    date = trading_date or today_ist()
    candidates = _evidence_payloads(date)
    if not candidates:
        return None, {}
    return max(candidates, key=lambda item: _payload_rank(item[0], item[1], date))


def _router_summary(trade_data: dict[str, Any] | None, router_report: Any | None = None) -> dict[str, Any]:
    if isinstance(trade_data, dict) and isinstance(trade_data.get("market_data_router"), dict):
        return dict(trade_data.get("market_data_router") or {})
    if router_report is None:
        return {}
    return {
        "data_router_status": getattr(router_report, "data_router_status", None),
        "ready_for_entry_count": getattr(router_report, "ready_for_entry_count", None),
        "ready_for_exit_monitor_count": getattr(router_report, "ready_for_exit_monitor_count", None),
        "fresh_ltp_count": getattr(router_report, "fresh_ltp_count", None),
        "fresh_candle_count": getattr(router_report, "fresh_candle_count", None),
        "missing_ltp_count": getattr(router_report, "missing_ltp_count", None),
        "stale_ltp_count": getattr(router_report, "stale_ltp_count", None),
        "missing_candle_count": getattr(router_report, "missing_candle_count", None),
        "stale_candle_count": getattr(router_report, "stale_candle_count", None),
        "next_action": getattr(router_report, "next_action", None),
        "selected_candle_sources": getattr(router_report, "selected_candle_sources", {}),
        "selected_ltp_sources": getattr(router_report, "selected_ltp_sources", {}),
        "external_blockers": getattr(router_report, "external_blockers", []),
        "no_full_scan": getattr(router_report, "no_full_scan", True),
    }


def _build_trade_data(symbols: list[str], cfg: Any | None, router_report: Any | None) -> dict[str, Any]:
    if not symbols:
        return {}
    try:
        from app.trade_data_readiness import final30_trade_data_status

        return final30_trade_data_status(
            symbols,
            cfg,
            allow_security_lookup=False,
            ignore_missing_security_id=True,
            router_report=router_report,
        )
    except Exception as exc:
        return {
            "final30_trade_data_status": "FINAL30_TRADE_DATA_CHECK_FAILED",
            "exact_blocker": f"FINAL30_TRADE_DATA_CHECK_FAILED:{type(exc).__name__}",
            "trade_data_ready_count": 0,
            "min_trade_ready_final30": DEFAULT_MIN_TRADE_READY,
            "bad_symbols": [],
            "next_data_action": "RUN_FINAL30_HYDRATION_OR_REPLACEMENT",
        }


def _selected_none_symbols(router: dict[str, Any], key: str) -> list[str]:
    selected = router.get(key)
    if not isinstance(selected, dict):
        return []
    return [str(symbol).upper() for symbol, source in selected.items() if _upper(source, "NONE") in {"", "NONE", "UNKNOWN"}]


def _symbol_level_actions(trade_data: dict[str, Any], router: dict[str, Any]) -> tuple[list[str], list[str]]:
    bad_rows = trade_data.get("bad_symbols") if isinstance(trade_data.get("bad_symbols"), list) else []
    hydration = [str(s).upper() for s in trade_data.get("hydration_pending_symbols") or [] if str(s or "").strip()]
    replacement = [str(s).upper() for s in trade_data.get("replacement_required_symbols") or [] if str(s or "").strip()]
    candle_gap_reasons = {
        "MARKET_CANDLE_WARMUP",
        "SYMBOL_ILLIQUID_NO_CANDLES",
        "STALE_CANDLE_CACHE",
        "DHAN_CANDLE_ENDPOINT_ERROR",
        "SYMBOL_HYDRATION_RETRY_PENDING",
        "CANDLES_MISSING",
        "CANDLES_STALE",
        "CANDLES_INSUFFICIENT",
    }
    for row in bad_rows:
        if not isinstance(row, dict):
            continue
        symbol = str(row.get("symbol") or "").upper().strip()
        reason = _upper(row.get("reason") or row.get("blocker") or row.get("stale_reason"))
        candle_source = _upper(row.get("candle_source"), "NONE")
        if symbol and (reason in candle_gap_reasons or candle_source in {"", "NONE", "UNKNOWN"}):
            hydration.append(symbol)
    hydration.extend(_selected_none_symbols(router, "selected_candle_sources"))
    return list(dict.fromkeys(hydration)), list(dict.fromkeys(replacement))


def build_final30_truth(
    lock_payload: dict[str, Any] | None = None,
    *,
    cfg: Any | None = None,
    trade_data: dict[str, Any] | None = None,
    router_report: Any | None = None,
    source_name: str | None = None,
    trading_date: str | None = None,
    invariant_warnings: list[str] | None = None,
) -> Final30Truth:
    date = trading_date or today_ist()
    payload = lock_payload if isinstance(lock_payload, dict) else {}
    symbols = _symbols_from_payload(payload)
    source = str(
        payload.get("final_30_source")
        or payload.get("source")
        or payload.get("current_tradable_universe_source")
        or source_name
        or "UNKNOWN"
    )
    status = _raw_status(payload)
    contract = evaluate_state_payload(
        payload,
        file_name=source_name or LEGACY_FINAL30_FILE,
        can_block_if_current=True,
        can_greenlight_if_current=True,
        next_safe_action_current="EVALUATE_FINAL30_TRADE_READINESS",
        next_safe_action_stale="RUN_FINAL30_DISCOVERY",
    )
    current = payload.get("date") == date
    locked = bool(
        current
        and _is_locked_status(status)
        and _has_exact_final30(symbols)
    )
    lock_status = LOCKED if locked else (FINAL30_DIAGNOSTIC_ONLY_STALE if symbols and not current else BLOCK_NEW_ORDERS if symbols else MISSING)
    if lock_status != LOCKED:
        stale_reason = contract.stale_reason or (None if current else "FINAL30_NOT_CURRENT_DAY")
        return Final30Truth(
            trading_date=date,
            lock_status=lock_status,
            trade_readiness_status=FINAL30_DIAGNOSTIC_ONLY_STALE if symbols and not current else FINAL30_NOT_LOCKED,
            symbols=symbols,
            count=len(symbols),
            source=source,
            updated_at=_now(),
            source_mode=contract.source_mode,
            freshness_class=contract.freshness_class,
            current_vs_historical=contract.current_vs_historical,
            can_block_entries=False,
            can_greenlight_entries=False,
            next_data_action="RUN_FINAL30_DISCOVERY",
            stale_reason=stale_reason,
            invariant_warnings=list(invariant_warnings or []),
            source_lock_status=status,
            source_mode_detail=source_name,
            exact_blocker=FINAL30_NOT_LOCKED,
            final30_trade_data_status=None,
            freshness_checked_at=_now(),
            final_30_health="BLOCK_NEW_ORDERS",
            runtime_scan_symbols_count=0,
        )

    trade_data = trade_data if isinstance(trade_data, dict) else _build_trade_data(symbols, cfg, router_report)
    router = _router_summary(trade_data, router_report)
    router_ready_entry = _as_int(router.get("ready_for_entry_count"))
    router_ready_exit = _as_int(router.get("ready_for_exit_monitor_count"))
    ready_count = max(_as_int(trade_data.get("trade_data_ready_count")), router_ready_entry)
    minimum = _as_int(trade_data.get("min_trade_ready_final30"), DEFAULT_MIN_TRADE_READY)
    final30_trade_status = str(trade_data.get("final30_trade_data_status") or "").upper() or None
    hydration_symbols, replacement_symbols = _symbol_level_actions(trade_data, router)
    can_greenlight = bool(
        locked
        and contract.freshness_class in {CURRENT, None}
        and ready_count >= max(1, minimum)
    )
    if can_greenlight:
        readiness = FINAL30_TRADE_READY
        exact_blocker = None
    else:
        readiness = FINAL30_LOCKED_TRADE_DATA_PARTIAL
        exact_blocker = FINAL30_LOCKED_TRADE_DATA_PARTIAL
    router_next = router.get("next_action")
    trade_next = trade_data.get("next_data_action") or trade_data.get("next_safe_action")
    if replacement_symbols and not can_greenlight:
        next_action = "RUN_FINAL30_REPLACEMENT"
    elif hydration_symbols and not can_greenlight:
        next_action = router_next or trade_next or "RUN_FINAL30_CANDLE_HYDRATION"
    elif hydration_symbols and can_greenlight:
        next_action = router_next or "RUN_FINAL30_CANDLE_HYDRATION"
    elif can_greenlight:
        next_action = "EVALUATE_DATA_READY_SYMBOLS"
    else:
        next_action = router_next or trade_next or "RUN_FINAL30_HYDRATION_OR_REPLACEMENT"

    warnings = list(invariant_warnings or [])
    if trade_data.get("exact_blocker") == "NO_DATA_READY_CANDIDATES" and router_ready_entry >= minimum:
        warnings.append("NO_DATA_READY_CANDIDATES_SUPPRESSED_BY_ROUTER_READY_THRESHOLD")
    if router_ready_entry >= minimum and final30_trade_status == "FINAL30_NOT_TRADE_READY":
        final30_trade_status = "FINAL30_TRADE_DATA_READY"

    return Final30Truth(
        trading_date=date,
        lock_status=LOCKED,
        trade_readiness_status=readiness,
        symbols=symbols,
        count=len(symbols),
        source=source,
        updated_at=_now(),
        source_mode=contract.source_mode,
        freshness_class=contract.freshness_class,
        current_vs_historical=contract.current_vs_historical,
        router_ready_for_entry_count=router_ready_entry,
        router_ready_for_exit_monitor_count=router_ready_exit,
        trade_data_ready_count=ready_count,
        min_trade_ready_final30=minimum,
        missing_candle_count=_as_int(trade_data.get("missing_candle_count") or router.get("missing_candle_count")),
        stale_candle_count=_as_int(trade_data.get("stale_candle_count") or router.get("stale_candle_count")),
        missing_ltp_count=_as_int((trade_data.get("failure_summary") or {}).get("NO_LTP") if isinstance(trade_data.get("failure_summary"), dict) else router.get("missing_ltp_count")),
        stale_ltp_count=_as_int(trade_data.get("stale_ltp_count") or router.get("stale_ltp_count")),
        symbols_needing_hydration=hydration_symbols,
        symbols_needing_replacement=replacement_symbols,
        bad_symbols=[row for row in (trade_data.get("bad_symbols") or []) if isinstance(row, dict)][:FINAL30_TARGET_COUNT],
        can_block_entries=not can_greenlight,
        can_greenlight_entries=can_greenlight,
        next_data_action=next_action,
        stale_reason=contract.stale_reason,
        invariant_warnings=list(dict.fromkeys(warnings)),
        source_lock_status=status,
        source_mode_detail=source_name,
        exact_blocker=exact_blocker,
        final30_trade_data_status=final30_trade_status,
        router_status=router.get("data_router_status"),
        router_next_action=router_next,
        freshness_checked_at=_now(),
        final_30_health="OK" if locked else "BLOCK_NEW_ORDERS",
        runtime_scan_symbols_count=len(symbols) if len(symbols) >= FINAL30_TARGET_COUNT else 0,
    )


def truth_to_dict(truth: Final30Truth | dict[str, Any]) -> dict[str, Any]:
    data = asdict(truth) if isinstance(truth, Final30Truth) else dict(truth)
    symbols = list(data.get("symbols") or [])

    # R21.1 authority invariant:
    # canonical LOCKED is impossible unless membership is exactly 30 unique
    # symbols. This also sanitizes malformed canonical truth written by an
    # older runtime before this invariant existed.
    if data.get("lock_status") == LOCKED and not _has_exact_final30(symbols):
        data["lock_status"] = BLOCK_NEW_ORDERS
        data["trade_readiness_status"] = FINAL30_NOT_LOCKED
        data["can_greenlight_entries"] = False
        data["can_block_entries"] = True
        data["next_data_action"] = "RUN_FINAL30_DISCOVERY"
        data["exact_blocker"] = FINAL30_NOT_LOCKED
        data["final_30_health"] = "BLOCK_NEW_ORDERS"
        data["runtime_scan_symbols_count"] = 0
        warnings = list(data.get("invariant_warnings") or [])
        warnings.append("FINAL30_EXACT_CARDINALITY_REQUIRED")
        data["invariant_warnings"] = list(dict.fromkeys(warnings))

    data["final30_date"] = data.get("trading_date")
    data["final30_lock_status"] = data.get("lock_status")
    data["final_30_lock_status"] = data.get("lock_status")
    data["final_30_count"] = data.get("count")
    data["final30_count"] = data.get("count")
    data["final_30_symbols"] = symbols
    data["final30_symbols"] = symbols
    data["final30_trade_data_status"] = data.get("final30_trade_data_status") or data.get("trade_readiness_status")
    data["trade_data_status"] = data.get("final30_trade_data_status")
    data["trade_data_ready_count"] = data.get("trade_data_ready_count")
    data["market_data_router"] = {
        "ready_for_entry_count": data.get("router_ready_for_entry_count"),
        "ready_for_exit_monitor_count": data.get("router_ready_for_exit_monitor_count"),
        "data_router_status": data.get("router_status"),
        "next_action": data.get("router_next_action"),
        "no_full_scan": True,
    }
    data["block_new_orders"] = not bool(data.get("can_greenlight_entries"))
    data["reason"] = data.get("exact_blocker")
    data["final_30_health"] = data.get("final_30_health")
    data["health"] = data.get("final_30_health")
    return data


def legacy_lock_from_truth(truth: Final30Truth | dict[str, Any], base: dict[str, Any] | None = None) -> dict[str, Any]:
    data = truth_to_dict(truth)
    base = dict(base or {})
    symbols = list(data.get("symbols") or [])
    locked = data.get("lock_status") == LOCKED and _has_exact_final30(symbols)
    unique_count = len(set(symbols))
    partial = bool(not locked and 0 < unique_count < FINAL30_TARGET_COUNT)
    status = "FINAL30_LOCKED" if locked else "PARTIAL_FINAL_LOCK" if partial else BLOCK_NEW_ORDERS
    return {
        **base,
        "date": data.get("trading_date"),
        "created_at": base.get("created_at") or data.get("updated_at") or _now(),
        "generated_at": base.get("generated_at") or data.get("updated_at") or _now(),
        "locked_at": base.get("locked_at") or (data.get("updated_at") if locked else None),
        "last_updated_at": data.get("updated_at") or _now(),
        "source": data.get("source") or base.get("source") or "CANONICAL_FINAL30_TRUTH",
        "final_30_source": data.get("source") or base.get("final_30_source") or "CANONICAL_FINAL30_TRUTH",
        "status": status,
        "progressive_lock_status": status,
        "final_30_lock_status": LOCKED if locked else BLOCK_NEW_ORDERS,
        "symbol_count": len(symbols),
        "final_30_count": len(symbols),
        "target_count": FINAL30_TARGET_COUNT,
        "target_final_count": FINAL30_TARGET_COUNT,
        "symbols": symbols,
        "final_30_symbols": symbols,
        "current_tradable_universe_source": (
            data.get("source") or base.get("current_tradable_universe_source") or "FINAL30_LOCKED"
        ) if locked else "NONE",
        "final_30_health": "HEALTHY" if locked else "BLOCK_NEW_ORDERS",
        "health": "HEALTHY" if locked else "BLOCK_NEW_ORDERS",
        "runtime_scan_symbols_count": len(symbols) if locked and len(symbols) >= FINAL30_TARGET_COUNT else 0,
        "full_universe_discovery_ran_this_cycle": False,
        "discovery_complete": base.get("discovery_complete", bool(locked)),
        "total_universe_count": base.get("total_universe_count") or base.get("universe_count"),
        "symbols_scanned": base.get("symbols_scanned") or base.get("discovery_scanned_count"),
        "discovery_progress_percent": base.get("discovery_progress_percent"),
        "candidate_pool_count": base.get("candidate_pool_count"),
        "freshness_summary": base.get("freshness_summary") or {
            "current_day_fresh_validation": locked,
            "fresh_ltp_count": len(symbols) if locked else 0,
            "fresh_candle_count": len(symbols) if locked else 0,
            "cache_only": False,
        },
        "validation_summary": base.get("validation_summary") or {
            "validated_symbol_count": len(symbols) if locked else 0,
            "current_day_fresh_validation": locked,
            "cache_fallback_tradable": False,
        },
        "provider_freshness_summary": base.get("provider_freshness_summary") or {
            "cache_fallback_tradable": False,
            "current_day_fresh_validation_required": True,
        },
        "current_day_fresh_validation_required": True,
        "cache_fallback_tradable": False,
        "canonical_final30_truth": {
            "trade_readiness_status": data.get("trade_readiness_status"),
            "trade_data_ready_count": data.get("trade_data_ready_count"),
            "router_ready_for_entry_count": data.get("router_ready_for_entry_count"),
            "router_ready_for_exit_monitor_count": data.get("router_ready_for_exit_monitor_count"),
            "next_data_action": data.get("next_data_action"),
            "exact_blocker": data.get("exact_blocker"),
            "updated_at": data.get("updated_at"),
        },
        "paper_only_safety": {
            "LIVE_NOT_ALLOWED": True,
            "live_order_enabled": False,
            "allow_live_trading": False,
            "real_broker_order_path_called": False,
            "credentials_printed": False,
        },
    }


def trade_data_view_from_truth(truth: Final30Truth | dict[str, Any]) -> dict[str, Any]:
    data = truth_to_dict(truth)
    readiness = str(data.get("trade_readiness_status") or "").upper()
    display_status = "FINAL30_TRADE_DATA_READY" if readiness == FINAL30_TRADE_READY else readiness
    router = data.get("market_data_router") if isinstance(data.get("market_data_router"), dict) else {}
    router.update(
        {
            "ready_for_entry_count": data.get("router_ready_for_entry_count"),
            "ready_for_exit_monitor_count": data.get("router_ready_for_exit_monitor_count"),
            "data_router_status": data.get("router_status"),
            "next_action": data.get("router_next_action"),
            "missing_ltp_count": data.get("missing_ltp_count"),
            "stale_ltp_count": data.get("stale_ltp_count"),
            "missing_candle_count": data.get("missing_candle_count"),
            "stale_candle_count": data.get("stale_candle_count"),
            "no_full_scan": True,
        }
    )
    return {
        "final30_trade_data_status": display_status,
        "raw_final30_trade_data_status": data.get("final30_trade_data_status"),
        "trade_readiness_status": readiness,
        "exact_blocker": data.get("exact_blocker"),
        "final30_count": data.get("count"),
        "trade_data_ready_count": data.get("trade_data_ready_count"),
        "min_trade_ready_final30": data.get("min_trade_ready_final30"),
        "missing_candle_count": data.get("missing_candle_count"),
        "stale_candle_count": data.get("stale_candle_count"),
        "missing_ltp_count": data.get("missing_ltp_count"),
        "stale_ltp_count": data.get("stale_ltp_count"),
        "hydration_pending_count": len(data.get("symbols_needing_hydration") or []),
        "hydration_pending_symbols": list(data.get("symbols_needing_hydration") or []),
        "replacement_required_count": len(data.get("symbols_needing_replacement") or []),
        "replacement_required_symbols": list(data.get("symbols_needing_replacement") or []),
        "bad_symbols": list(data.get("bad_symbols") or []),
        "next_safe_action": data.get("next_data_action"),
        "next_data_action": data.get("next_data_action"),
        "market_data_router": router,
        "source_mode": data.get("source_mode"),
        "freshness_class": data.get("freshness_class"),
        "canonical_source": data.get("source"),
        "canonical_updated_at": data.get("updated_at"),
        "invariant_warnings": list(data.get("invariant_warnings") or []),
        "warnings": list(data.get("invariant_warnings") or []),
    }


def write_final30_truth(
    truth: Final30Truth | dict[str, Any],
    *,
    source_lock: dict[str, Any] | None = None,
    write_legacy: bool = True,
    expected_generation: int | None = None,
    expected_state_hash: str | None = None,
    mutation_reason: str = "FINAL30_TRUTH_WRITE",
) -> dict[str, Any]:
    from app.final30_mutation_service import commit_final30_truth

    return commit_final30_truth(
        truth,
        source_lock=source_lock,
        write_legacy=write_legacy,
        expected_generation=expected_generation,
        expected_state_hash=expected_state_hash,
        mutation_reason=mutation_reason,
    )


def write_final30_truth_from_lock(
    lock_payload: dict[str, Any],
    *,
    cfg: Any | None = None,
    trade_data: dict[str, Any] | None = None,
    router_report: Any | None = None,
    source_name: str | None = None,
    write_legacy: bool = True,
    expected_generation: int | None = None,
    expected_state_hash: str | None = None,
    mutation_reason: str = "FINAL30_LOCK_WRITE",
) -> dict[str, Any]:
    truth = build_final30_truth(
        lock_payload,
        cfg=cfg,
        trade_data=trade_data,
        router_report=router_report,
        source_name=source_name,
    )
    return write_final30_truth(
        truth,
        source_lock=lock_payload,
        write_legacy=write_legacy,
        expected_generation=expected_generation,
        expected_state_hash=expected_state_hash,
        mutation_reason=mutation_reason,
    )


def _read_canonical_raw() -> dict[str, Any]:
    raw = _read_json(CANONICAL_FINAL30_TRUTH_FILE, {}) or {}
    return raw if isinstance(raw, dict) else {}


def read_final30_truth(*, trading_date: str | None = None) -> dict[str, Any]:
    date = trading_date or today_ist()
    raw = _read_canonical_raw()
    if raw.get("trading_date") != date:
        return {}
    try:
        from app.final30_mutation_service import final30_projection_divergence_active

        if final30_projection_divergence_active(date):
            blocked = truth_to_dict(raw)
            blocked["lock_status"] = BLOCK_NEW_ORDERS
            blocked["final30_lock_status"] = BLOCK_NEW_ORDERS
            blocked["final_30_lock_status"] = BLOCK_NEW_ORDERS
            blocked["trade_readiness_status"] = FINAL30_TRUTH_DIVERGENCE
            blocked["exact_blocker"] = FINAL30_TRUTH_DIVERGENCE
            blocked["can_greenlight_entries"] = False
            blocked["can_block_entries"] = True
            blocked["block_new_orders"] = True
            warnings = list(blocked.get("invariant_warnings") or [])
            warnings.append("FINAL30_PROJECTION_DIVERGENCE")
            blocked["invariant_warnings"] = list(dict.fromkeys(warnings))
            return blocked
    except Exception:
        pass
    return truth_to_dict(raw)


def reconcile_final30_truth(
    *,
    cfg: Any | None = None,
    repair: bool = False,
    trading_date: str | None = None,
    trade_data: dict[str, Any] | None = None,
    router_report: Any | None = None,
) -> dict[str, Any]:
    date = trading_date or today_ist()
    warnings: list[str] = []
    try:
        from app.final30_mutation_service import final30_projection_divergence_active

        if final30_projection_divergence_active(date):
            canonical_blocked = read_final30_truth(trading_date=date)
            if canonical_blocked:
                return canonical_blocked
    except Exception:
        pass
    canonical = read_final30_truth(trading_date=date)
    source_name, evidence = best_current_final30_evidence(date)
    if canonical and canonical.get("lock_status") == LOCKED:
        evidence_symbols = _symbols_from_payload(evidence) if evidence else []
        canonical_symbols = list(canonical.get("symbols") or [])
        if evidence_symbols and not _exact_final30_membership_matches(canonical_symbols, evidence):
            warnings.append("FINAL30_TRUTH_DIVERGENCE:canonical_symbols_differ_from_current_evidence")
        rebuilt = build_final30_truth(
            legacy_lock_from_truth(canonical, base=evidence or {}),
            cfg=cfg,
            trade_data=trade_data,
            router_report=router_report,
            source_name="canonical_final30_truth",
            invariant_warnings=list(dict.fromkeys(list(canonical.get("invariant_warnings") or []) + warnings)),
        )
        data = truth_to_dict(rebuilt)
        if repair:
            data = write_final30_truth(rebuilt, source_lock=evidence or legacy_lock_from_truth(canonical), write_legacy=True)
        return data
    if evidence:
        if canonical and canonical.get("trading_date") == date and canonical.get("lock_status") != LOCKED:
            warnings.append("FINAL30_TRUTH_DIVERGENCE:canonical_missing_but_current_evidence_locked")
        today_payload = _read_json(LEGACY_FINAL30_FILE, {}) or {}
        if isinstance(today_payload, dict) and today_payload and today_payload.get("date") != date:
            warnings.append("FINAL30_TRUTH_DIVERGENCE:legacy_final_30_today_stale")
        truth = build_final30_truth(
            evidence,
            cfg=cfg,
            trade_data=trade_data,
            router_report=router_report,
            source_name=source_name,
            invariant_warnings=warnings,
        )
        data = truth_to_dict(truth)
        if repair and data.get("lock_status") == LOCKED:
            data = write_final30_truth(truth, source_lock=evidence, write_legacy=True)
        return data
    if canonical:
        return truth_to_dict(canonical)
    return truth_to_dict(build_final30_truth({}, cfg=cfg, source_name="NO_FINAL30_EVIDENCE", trading_date=date))


def current_final30_lock_status(*, cfg: Any | None = None, repair: bool = False) -> dict[str, Any]:
    truth = reconcile_final30_truth(cfg=cfg, repair=repair)
    return legacy_lock_from_truth(truth)
