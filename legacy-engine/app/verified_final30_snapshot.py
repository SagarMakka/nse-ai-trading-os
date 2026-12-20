from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from app.provider_data_contract import (
    CANDLES_READY,
    DHAN_LTP_STALE_OR_MISSING,
    LTP_READY,
    NONE,
    PROVIDER_GLOBAL_DOWN,
    SECURITY_ID_MAPPING_ERROR,
    SYMBOL_ILLIQUID_NO_CANDLES,
    UNKNOWN,
    UNAVAILABLE,
    SymbolProviderContract,
    build_symbol_provider_contract_from_cache,
    build_symbol_provider_contract_from_router_readiness,
    build_provider_summary_contract,
    is_hard_provider_error_summary,
    resolve_security_id_map,
    summary_contract_to_dict,
)
from app.stale_state_contract import CURRENT, evaluate_state_payload

IST = ZoneInfo("Asia/Kolkata")
ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
FINAL_COUNT = 30
MIN_TRADE_READY_THRESHOLD = 20

SNAPSHOT_LOCK_MISSING = "FINAL30_LOCK_MISSING"
SNAPSHOT_PROVIDER_UNAVAILABLE = "FINAL30_PROVIDER_UNAVAILABLE"
SNAPSHOT_TRADE_DATA_READY = "FINAL30_TRADE_DATA_READY"
SNAPSHOT_DATA_PARTIAL = "FINAL30_DATA_PARTIAL"
SNAPSHOT_NOT_TRADE_READY = "FINAL30_NOT_TRADE_READY"
SNAPSHOT_UNKNOWN = "UNKNOWN"

FINAL30_LOCKED_CURRENT_DAY = "FINAL30_LOCKED_CURRENT_DAY"
FINAL30_LOCKED_STALE_DATE = "FINAL30_LOCKED_STALE_DATE"
FINAL30_NOT_LOCKED = "FINAL30_NOT_LOCKED"
FINAL30_TRADE_READY = "FINAL30_TRADE_READY"
FINAL30_NOT_TRADE_READY = "FINAL30_NOT_TRADE_READY"
FINAL30_HYDRATION_PENDING = "FINAL30_HYDRATION_PENDING"
FINAL30_REPLACEMENT_REQUIRED = "FINAL30_REPLACEMENT_REQUIRED"
FINAL30_DIAGNOSTIC_ONLY_STALE = "FINAL30_DIAGNOSTIC_ONLY_STALE"
FINAL30_BLOCK_NEW_ENTRIES = "FINAL30_BLOCK_NEW_ENTRIES"

REPAIRABLE_PROVIDER_LTP_OVERLAYS = {
    "NO_USABLE_DATA",
    "NO_DATA",
    "EMPTY_CACHE",
    "ENTITLEMENT_EMPTY",
}


@dataclass
class VerifiedSymbolSnapshot:
    symbol: str = ""
    rank: int = 0
    security_id: str | None = None
    security_id_present: bool = False
    source: str = UNKNOWN
    ltp: float | None = None
    ltp_timestamp: str | None = None
    ltp_status: str = "unknown"
    ltp_age_seconds: int | None = None
    candle_timestamp: str | None = None
    candle_age_seconds: int | None = None
    candle_status: str = "unknown"
    candle_count: int = 0
    current_trading_date_match: bool = False
    volume_available: bool = False
    turnover_available: bool = False
    trade_data_ready: bool = False
    price_only_compatible: bool = False
    volume_strategy_compatible: bool = False
    blocker_class: str = "unknown"
    failure_class: str = "unknown"
    can_be_ranked_by_strategy: bool = False
    can_be_sent_to_agent: bool = False
    can_be_replacement_candidate: bool = False
    next_safe_action: str = "EVALUATE_SYMBOL"

    @property
    def compatible_for_price_only_strategy(self) -> bool:
        return self.price_only_compatible

    @property
    def compatible_for_volume_strategy(self) -> bool:
        return self.volume_strategy_compatible


@dataclass
class VerifiedFinal30Snapshot:
    snapshot_id: str = ""
    generated_at: str = ""
    trading_date: str = ""
    snapshot_status: str = SNAPSHOT_UNKNOWN
    blocker: str | None = None
    warnings: list[str] = field(default_factory=list)
    final30_lock_status: str = "unknown"
    final30_source: str = "unknown"
    final30_count: int = 0
    total_symbols: int = 0
    trade_data_ready_count: int = 0
    min_trade_ready_final30: int = MIN_TRADE_READY_THRESHOLD
    ltp_ready_count: int = 0
    ltp_missing_count: int = 0
    ltp_stale_count: int = 0
    candle_ready_count: int = 0
    candle_missing_count: int = 0
    candle_stale_count: int = 0
    security_id_present_count: int = 0
    unsupported_count: int = 0
    illiquid_count: int = 0
    price_only_ready_count: int = 0
    volume_strategy_ready_count: int = 0
    can_send_to_agent_count: int = 0
    replacement_candidate_count: int = 0
    data_source_summary: str = UNAVAILABLE
    provider_summary: dict[str, Any] = field(default_factory=dict)
    symbols: list[VerifiedSymbolSnapshot] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)
    next_safe_action: str = "EVALUATE_SNAPSHOT"
    lock_readiness_status: str = FINAL30_NOT_LOCKED
    trade_readiness_status: str = FINAL30_NOT_TRADE_READY
    source_mode: str = "UNKNOWN"
    freshness_class: str = "UNKNOWN_DATE"
    current_vs_historical: str = "HISTORICAL_DIAGNOSTIC"
    data_updated_at: str | None = None
    data_age_seconds: int | None = None
    can_block_today: bool = False
    can_greenlight_today: bool = False
    stale_reason: str | None = None

    @property
    def min_trade_ready_threshold(self) -> int:
        return self.min_trade_ready_final30


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _today_ist() -> str:
    return _now_utc().astimezone(IST).date().isoformat()


def _read_json_read_only(name: str, default: Any) -> Any:
    try:
        path = DATA / name
        if not path.exists() or not path.is_file():
            return default
        return json.loads(path.read_text())
    except Exception:
        return default


def _lock_file_for_date(date: str) -> str:
    return f"final_30_locked_{date}.json"


def final_30_lock_status(date: str | None = None) -> dict[str, Any]:
    """Read-only local Final30 lock status for CP3.

    This intentionally avoids app.storage.read_json and universe_discovery helpers,
    because those helpers may create defaults/health files while reading.
    """
    trading_date = date or _today_ist()
    try:
        from app import storage as app_storage
        from app.final30_truth import legacy_lock_from_truth, reconcile_final30_truth

        truth = reconcile_final30_truth(repair=False, trading_date=trading_date) if app_storage.DATA == DATA else {}
        if isinstance(truth, dict) and truth.get("lock_status") == "LOCKED":
            payload = legacy_lock_from_truth(truth)
            symbols = payload.get("final_30_symbols") or payload.get("symbols") or []
            contract = evaluate_state_payload(
                payload,
                file_name="final30_truth_today.json",
                can_greenlight_if_current=True,
                next_safe_action_current="EVALUATE_FINAL30_TRADE_READINESS",
                next_safe_action_stale="RUN_FINAL30_DISCOVERY",
            )
            return {
                **payload,
                "date": trading_date,
                "file_trading_date": contract.file_trading_date,
                "final_30_lock_status": "LOCKED",
                "status": "LOCKED",
                "final_30_count": int(payload.get("final_30_count") or len(symbols) or 0),
                "final_30_symbols": symbols,
                "symbols": symbols,
                "source_mode": contract.source_mode,
                "freshness_class": contract.freshness_class,
                "current_vs_historical": contract.current_vs_historical,
                "data_updated_at": contract.file_updated_at,
                "data_age_seconds": contract.file_age_seconds,
                "can_block_today": contract.can_block_today,
                "can_greenlight_today": bool(contract.can_greenlight_today),
                "diagnostic_only": contract.diagnostic_only,
                "stale_reason": contract.stale_reason,
                "next_safe_action": contract.next_safe_action,
            }
    except Exception:
        pass
    payload = _read_json_read_only("final_30_today.json", {}) or {}
    stale_payload = payload if isinstance(payload, dict) and payload else {}
    if not isinstance(payload, dict) or payload.get("date") != trading_date:
        payload = _read_json_read_only(_lock_file_for_date(trading_date), {}) or {}
    if not isinstance(payload, dict) or not payload:
        if isinstance(stale_payload, dict) and stale_payload:
            symbols = stale_payload.get("final_30_symbols") or stale_payload.get("symbols") or []
            if not isinstance(symbols, list):
                symbols = []
            raw_status = str(stale_payload.get("final_30_lock_status") or stale_payload.get("status") or "MISSING").upper()
            stale_status = FINAL30_LOCKED_STALE_DATE if raw_status in {"LOCKED", "FINAL30_LOCKED"} else FINAL30_DIAGNOSTIC_ONLY_STALE
            contract = evaluate_state_payload(
                stale_payload,
                file_name="final_30_today.json",
                can_greenlight_if_current=True,
                next_safe_action_stale="RUN_FINAL30_DISCOVERY",
            )
            return {
                **stale_payload,
                "date": trading_date,
                "file_trading_date": contract.file_trading_date,
                "final_30_lock_status": stale_status,
                "status": stale_status,
                "final_30_count": int(stale_payload.get("final_30_count") or len(symbols) or 0),
                "final_30_symbols": symbols,
                "symbols": symbols,
                "source_mode": contract.source_mode,
                "freshness_class": contract.freshness_class,
                "current_vs_historical": contract.current_vs_historical,
                "data_updated_at": contract.file_updated_at,
                "data_age_seconds": contract.file_age_seconds,
                "can_block_today": False,
                "can_greenlight_today": False,
                "diagnostic_only": True,
                "stale_reason": contract.stale_reason,
                "next_safe_action": contract.next_safe_action,
            }
        return {
            "date": trading_date,
            "final_30_lock_status": "MISSING",
            "status": "MISSING",
            "final_30_count": 0,
            "final_30_symbols": [],
            "symbols": [],
            "source": "unknown",
        }
    symbols = payload.get("final_30_symbols") or payload.get("symbols") or []
    if not isinstance(symbols, list):
        symbols = []
    status = str(payload.get("final_30_lock_status") or payload.get("status") or "MISSING").upper()
    contract = evaluate_state_payload(
        payload,
        file_name="final_30_today.json" if payload is stale_payload else _lock_file_for_date(trading_date),
        can_greenlight_if_current=True,
        next_safe_action_current="EVALUATE_FINAL30_TRADE_READINESS",
        next_safe_action_stale="RUN_FINAL30_DISCOVERY",
    )
    if payload.get("date") and payload.get("date") != trading_date:
        status = FINAL30_LOCKED_STALE_DATE if status in {"LOCKED", "FINAL30_LOCKED"} else FINAL30_DIAGNOSTIC_ONLY_STALE
    elif status in {"LOCKED", "FINAL30_LOCKED"}:
        status = "LOCKED"
    return {
        **payload,
        "date": trading_date,
        "file_trading_date": contract.file_trading_date,
        "final_30_lock_status": status,
        "status": status,
        "final_30_count": int(payload.get("final_30_count") or len(symbols) or 0),
        "final_30_symbols": symbols,
        "symbols": symbols,
        "source_mode": contract.source_mode,
        "freshness_class": contract.freshness_class,
        "current_vs_historical": contract.current_vs_historical,
        "data_updated_at": contract.file_updated_at,
        "data_age_seconds": contract.file_age_seconds,
        "can_block_today": contract.can_block_today,
        "can_greenlight_today": bool(contract.can_greenlight_today and status == "LOCKED"),
        "diagnostic_only": contract.diagnostic_only,
        "stale_reason": contract.stale_reason,
        "next_safe_action": contract.next_safe_action,
    }


def _snapshot_id(trading_date: str, rows: list[str]) -> str:
    payload = f"{trading_date}|{'|'.join(rows)}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def _build_verified_symbol(
    contract: SymbolProviderContract,
    rank: int = 0,
) -> VerifiedSymbolSnapshot:
    ltp_fresh = contract.ltp_status == LTP_READY
    candles_ready = contract.candle_status == CANDLES_READY
    security_ok = contract.security_id_present
    trade_ready = contract.trade_data_ready
    can_send = bool(trade_ready and ltp_fresh and candles_ready and security_ok)
    return VerifiedSymbolSnapshot(
        symbol=contract.symbol,
        rank=rank,
        security_id=contract.security_id,
        security_id_present=security_ok,
        source=contract.source,
        ltp=contract.ltp,
        ltp_timestamp=contract.ltp_timestamp,
        ltp_status=contract.ltp_status,
        ltp_age_seconds=contract.ltp_age_seconds,
        candle_timestamp=contract.candle_timestamp,
        candle_age_seconds=contract.candle_age_seconds,
        candle_status=contract.candle_status,
        candle_count=contract.candle_count,
        current_trading_date_match=contract.current_trading_date_match,
        volume_available=contract.volume_available,
        turnover_available=contract.turnover_available,
        trade_data_ready=trade_ready,
        price_only_compatible=contract.compatible_for_price_only_strategy,
        volume_strategy_compatible=contract.compatible_for_volume_strategy,
        blocker_class=contract.blocker_class,
        failure_class=contract.blocker_class,
        can_be_ranked_by_strategy=can_send,
        can_be_sent_to_agent=can_send,
        can_be_replacement_candidate=not can_send and not trade_ready,
        next_safe_action=contract.next_safe_action,
    )


def _classify_snapshot_status(
    lock_status: str,
    ready_count: int,
    total: int,
    min_threshold: int,
    provider_summary_ready: bool,
    provider_blockers: list[str] | None = None,
) -> tuple[str, list[str]]:
    reasons: list[str] = []
    if lock_status != "LOCKED":
        status = SNAPSHOT_LOCK_MISSING
        reasons.append(f"final30_lock_status={lock_status}")
        return status, reasons
    blockers = provider_blockers or []
    if PROVIDER_GLOBAL_DOWN in blockers:
        status = SNAPSHOT_PROVIDER_UNAVAILABLE
        reasons.append(f"provider_blocker={PROVIDER_GLOBAL_DOWN}")
        return status, reasons
    if total == 0:
        status = SNAPSHOT_PROVIDER_UNAVAILABLE
        reasons.append("no_final30_symbols")
        return status, reasons
    if ready_count == 0:
        status = SNAPSHOT_NOT_TRADE_READY
        reasons.append("trade_data_ready_count=0")
        return status, reasons
    if ready_count >= min_threshold:
        status = SNAPSHOT_TRADE_DATA_READY
        reasons.append(f"trade_data_ready_count={ready_count}/{min_threshold}")
        return status, reasons
    status = SNAPSHOT_DATA_PARTIAL
    reasons.append(f"trade_data_ready_count={ready_count}/{min_threshold}")
    return status, reasons


def _next_safe_action_from_status(status: str) -> str:
    mapping = {
        SNAPSHOT_LOCK_MISSING: "RUN_FINAL30_DISCOVERY",
        SNAPSHOT_PROVIDER_UNAVAILABLE: "RUN_PROVIDER_HYDRATION",
        SNAPSHOT_NOT_TRADE_READY: "RUN_FINAL30_HYDRATION_OR_REPLACEMENT",
        SNAPSHOT_DATA_PARTIAL: "RUN_FINAL30_HYDRATION_OR_REPLACEMENT",
        SNAPSHOT_TRADE_DATA_READY: "EVALUATE_DATA_READY_SYMBOLS",
        FINAL30_DIAGNOSTIC_ONLY_STALE: "RUN_FINAL30_DISCOVERY",
    }
    return mapping.get(status, "EVALUATE_SNAPSHOT")


def _provider_overlay_can_yield_to_final30_ltp_repair(
    provider_snapshot: dict[str, Any],
    provider_summary: Any,
    *,
    trade_data_ready_count: int,
    min_threshold: int,
) -> bool:
    error_summary = str(
        provider_snapshot.get("provider_error_summary")
        or provider_snapshot.get("provider_failure_reason")
        or provider_snapshot.get("provider_block_reason")
        or ""
    ).upper().strip()
    provider_state = str(provider_snapshot.get("provider_readiness_state") or provider_snapshot.get("provider_status") or "").upper()
    if provider_snapshot.get("cooldown_active") or provider_state in {
        "PROVIDER_AUTH_FAILED",
        "DHAN_TOKEN_UNAUTHORIZED",
        "AUTH_FAILED",
        "PROVIDER_RATE_LIMITED",
        "RATE_LIMITED",
    }:
        return False
    if error_summary not in REPAIRABLE_PROVIDER_LTP_OVERLAYS:
        return False
    ltp_gap_with_fresh_candles = bool(
        getattr(provider_summary, "fresh_candle_count", 0) >= min_threshold
        and (
            getattr(provider_summary, "missing_ltp_count", 0) > 0
            or getattr(provider_summary, "stale_ltp_count", 0) > 0
        )
    )
    enough_verified_symbols_ready = trade_data_ready_count >= min_threshold
    return bool(ltp_gap_with_fresh_candles or enough_verified_symbols_ready)


def build_verified_final30_snapshot(
    date: str | None = None,
    *,
    ltp_cache: dict[str, Any] | None = None,
    candle_cache: dict[str, Any] | None = None,
    provider_snapshot: dict[str, Any] | None = None,
    security_map: dict[str, str] | None = None,
    min_trade_ready_threshold: int = MIN_TRADE_READY_THRESHOLD,
) -> VerifiedFinal30Snapshot:
    trading_date = date or _today_ist()
    generated_at = _now_utc().isoformat()

    lock = final_30_lock_status(trading_date)
    lock_status = str(lock.get("final_30_lock_status") or lock.get("status") or "MISSING").upper()
    symbols_raw = lock.get("final_30_symbols") or lock.get("symbols") or []
    symbols = sorted({str(s).upper().strip() for s in symbols_raw if str(s).upper().strip()})
    final30_count = len(symbols)
    final30_source = str(
        lock.get("current_tradable_universe_source")
        or lock.get("final_30_source")
        or lock.get("source")
        or "unknown"
    )
    lock_readiness_status = FINAL30_LOCKED_CURRENT_DAY if lock_status == "LOCKED" and lock.get("freshness_class") == CURRENT else (
        FINAL30_LOCKED_STALE_DATE if lock_status == FINAL30_LOCKED_STALE_DATE else FINAL30_NOT_LOCKED
    )
    if lock_status in {FINAL30_LOCKED_STALE_DATE, FINAL30_DIAGNOSTIC_ONLY_STALE} or lock.get("freshness_class") not in {CURRENT, None}:
        reasons = [
            f"final30_lock_status={lock_status}",
            str(lock.get("stale_reason") or "FINAL30_STALE_DATE"),
        ]
        return VerifiedFinal30Snapshot(
            snapshot_id=_snapshot_id(trading_date, symbols),
            generated_at=generated_at,
            trading_date=trading_date,
            snapshot_status=FINAL30_DIAGNOSTIC_ONLY_STALE,
            blocker=FINAL30_BLOCK_NEW_ENTRIES,
            warnings=list(dict.fromkeys([str(item) for item in reasons if item])),
            final30_lock_status=lock_status,
            final30_source=final30_source,
            final30_count=final30_count,
            total_symbols=final30_count,
            trade_data_ready_count=0,
            min_trade_ready_final30=min_trade_ready_threshold,
            data_source_summary="STALE_CACHE_DIAGNOSTIC_ONLY",
            provider_summary={
                "exact_blockers": [],
                "source_mode": lock.get("source_mode"),
                "freshness_class": lock.get("freshness_class"),
                "stale_reason": lock.get("stale_reason"),
                "diagnostic_only": True,
            },
            symbols=[],
            reasons=reasons,
            next_safe_action="RUN_FINAL30_DISCOVERY",
            lock_readiness_status=lock_readiness_status,
            trade_readiness_status=FINAL30_NOT_TRADE_READY,
            source_mode=str(lock.get("source_mode") or "STALE"),
            freshness_class=str(lock.get("freshness_class") or "PREVIOUS_SESSION"),
            current_vs_historical=str(lock.get("current_vs_historical") or "HISTORICAL_DIAGNOSTIC"),
            data_updated_at=lock.get("data_updated_at"),
            data_age_seconds=lock.get("data_age_seconds"),
            can_block_today=False,
            can_greenlight_today=False,
            stale_reason=lock.get("stale_reason") or FINAL30_DIAGNOSTIC_ONLY_STALE,
        )

    use_router_evidence = ltp_cache is None and candle_cache is None
    read_runtime_provider_snapshot = use_router_evidence and provider_snapshot is None
    if ltp_cache is None:
        ltp_cache = _read_json_read_only("dhan_ltp_cache.json", {}) or {}
    if candle_cache is None:
        from app.strategy_candle_data import load_strategy_candle_cache

        candle_cache = load_strategy_candle_cache(
            symbols,
            interval="1minute",
        )
    if provider_snapshot is None and read_runtime_provider_snapshot:
        provider_snapshot = _read_json_read_only("dhan_market_snapshot.json", {}) or {}
    elif provider_snapshot is None:
        provider_snapshot = {}
    if not isinstance(provider_snapshot, dict):
        provider_snapshot = {}
    explicit_security_map = security_map is not None
    security_map = security_map or {}

    if not security_map and symbols:
        raw_map = lock.get("security_id_mapping") or lock.get("provider_mapping") or {}
        if isinstance(raw_map, dict):
            security_map = {str(k).upper(): v for k, v in raw_map.items() if k}
        if not security_map and not explicit_security_map:
            security_map = resolve_security_id_map(symbols)

    router_report = None
    router_by_symbol: dict[str, Any] = {}
    if use_router_evidence and symbols:
        try:
            from app.market_data_router import create_default_market_data_router

            router_report = create_default_market_data_router().build_report(symbols)
            router_by_symbol = {row.symbol: row for row in router_report.symbols}
        except Exception as exc:
            router_report = None
            router_by_symbol = {}
            provider_snapshot = {
                **provider_snapshot,
                "provider_error_summary": provider_snapshot.get("provider_error_summary") or f"MARKET_DATA_ROUTER_ERROR:{type(exc).__name__}",
            }

    symbol_contracts: list[SymbolProviderContract] = []
    for symbol in symbols:
        if router_by_symbol.get(symbol) is not None:
            contract = build_symbol_provider_contract_from_router_readiness(
                router_by_symbol[symbol],
                security_map=security_map,
            )
        else:
            contract = build_symbol_provider_contract_from_cache(
                symbol,
                ltp_cache=ltp_cache,
                candle_cache=candle_cache,
                security_map=security_map,
            )
        symbol_contracts.append(contract)

    provider_summary = build_provider_summary_contract(symbol_contracts, provider_snapshot)

    verified_symbols = [_build_verified_symbol(c, rank=i + 1) for i, c in enumerate(symbol_contracts)]

    trade_data_ready_count = sum(1 for v in verified_symbols if v.trade_data_ready)
    ltp_ready_count = sum(1 for v in verified_symbols if v.ltp_status == LTP_READY)
    ltp_missing_count = provider_summary.missing_ltp_count
    ltp_stale_count = provider_summary.stale_ltp_count
    candle_ready_count = sum(1 for v in verified_symbols if v.candle_status == CANDLES_READY)
    candle_missing_count = provider_summary.missing_candle_count
    candle_stale_count = provider_summary.stale_candle_count
    security_id_present_count = sum(1 for v in verified_symbols if v.security_id_present)
    unsupported_count = sum(1 for v in verified_symbols if v.blocker_class == SECURITY_ID_MAPPING_ERROR)
    illiquid_count = sum(1 for v in verified_symbols if v.blocker_class == SYMBOL_ILLIQUID_NO_CANDLES)
    price_only_ready_count = sum(1 for v in verified_symbols if v.price_only_compatible)
    volume_strategy_ready_count = sum(1 for v in verified_symbols if v.volume_strategy_compatible)
    can_send_count = sum(1 for v in verified_symbols if v.can_be_sent_to_agent)
    replacement_count = sum(1 for v in verified_symbols if v.can_be_replacement_candidate)

    provider_blockers = list(provider_summary.exact_blockers)
    provider_state = str(provider_snapshot.get("provider_readiness_state") or provider_snapshot.get("provider_status") or "").upper()
    repairable_ltp_overlay = _provider_overlay_can_yield_to_final30_ltp_repair(
        provider_snapshot,
        provider_summary,
        trade_data_ready_count=trade_data_ready_count,
        min_threshold=min_trade_ready_threshold,
    )
    if (
        is_hard_provider_error_summary(provider_snapshot.get("provider_error_summary"))
        or provider_state in {"PROVIDER_FAILED", "PROVIDER_ERROR", "PROVIDER_AUTH_FAILED"}
    ) and not repairable_ltp_overlay and PROVIDER_GLOBAL_DOWN not in provider_blockers:
        provider_blockers.insert(0, PROVIDER_GLOBAL_DOWN)
    if repairable_ltp_overlay and DHAN_LTP_STALE_OR_MISSING not in provider_blockers and trade_data_ready_count < min_trade_ready_threshold:
        provider_blockers.insert(0, DHAN_LTP_STALE_OR_MISSING)

    snapshot_status, reasons = _classify_snapshot_status(
        lock_status=lock_status,
        ready_count=trade_data_ready_count,
        total=final30_count,
        min_threshold=min_trade_ready_threshold,
        provider_summary_ready=provider_summary.trading_ready,
        provider_blockers=provider_blockers,
    )
    warnings: list[str] = []
    if provider_summary.source_summary not in {UNKNOWN, UNAVAILABLE, "LIVE_DHAN"}:
        warnings.append(f"data_source_summary={provider_summary.source_summary}")
    if ltp_stale_count:
        warnings.append(f"stale_ltp_count={ltp_stale_count}")
    if candle_stale_count:
        warnings.append(f"stale_candle_count={candle_stale_count}")
    blocker = None if snapshot_status == SNAPSHOT_TRADE_DATA_READY else (
        provider_blockers[0] if provider_blockers else snapshot_status
    )
    provider_summary_dict = summary_contract_to_dict(provider_summary)
    provider_summary_dict["exact_blockers"] = provider_blockers
    if router_report is not None:
        provider_summary_dict["market_data_router"] = {
            "data_router_status": router_report.data_router_status,
            "ready_for_entry_count": router_report.ready_for_entry_count,
            "ready_for_exit_monitor_count": router_report.ready_for_exit_monitor_count,
            "fresh_ltp_count": router_report.fresh_ltp_count,
            "stale_ltp_count": router_report.stale_ltp_count,
            "missing_ltp_count": router_report.missing_ltp_count,
            "fresh_candle_count": router_report.fresh_candle_count,
            "stale_candle_count": router_report.stale_candle_count,
            "missing_candle_count": router_report.missing_candle_count,
            "provider_disagreement_count": router_report.provider_disagreement_count,
            "selected_ltp_sources": router_report.selected_ltp_sources,
            "selected_candle_sources": router_report.selected_candle_sources,
            "external_blockers": router_report.external_blockers,
            "next_action": router_report.next_action,
            "no_full_scan": router_report.no_full_scan,
        }
    fingerprint_rows = [
        f"{v.rank}:{v.symbol}:{v.ltp_status}:{v.candle_status}:{v.security_id_present}:{v.blocker_class}"
        for v in verified_symbols
    ]

    return VerifiedFinal30Snapshot(
        snapshot_id=_snapshot_id(trading_date, fingerprint_rows),
        generated_at=generated_at,
        trading_date=trading_date,
        snapshot_status=snapshot_status,
        blocker=blocker,
        warnings=warnings,
        final30_lock_status=lock_status,
        final30_source=final30_source,
        final30_count=final30_count,
        total_symbols=len(verified_symbols),
        trade_data_ready_count=trade_data_ready_count,
        min_trade_ready_final30=min_trade_ready_threshold,
        ltp_ready_count=ltp_ready_count,
        ltp_missing_count=ltp_missing_count,
        ltp_stale_count=ltp_stale_count,
        candle_ready_count=candle_ready_count,
        candle_missing_count=candle_missing_count,
        candle_stale_count=candle_stale_count,
        security_id_present_count=security_id_present_count,
        unsupported_count=unsupported_count,
        illiquid_count=illiquid_count,
        price_only_ready_count=price_only_ready_count,
        volume_strategy_ready_count=volume_strategy_ready_count,
        can_send_to_agent_count=can_send_count,
        replacement_candidate_count=replacement_count,
        data_source_summary=provider_summary.source_summary,
        provider_summary=provider_summary_dict,
        symbols=verified_symbols,
        reasons=reasons,
        next_safe_action=_next_safe_action_from_status(snapshot_status),
        lock_readiness_status=lock_readiness_status,
        trade_readiness_status=FINAL30_TRADE_READY if snapshot_status == SNAPSHOT_TRADE_DATA_READY else FINAL30_NOT_TRADE_READY,
        source_mode=str(lock.get("source_mode") or "CURRENT_SNAPSHOT"),
        freshness_class=str(lock.get("freshness_class") or "CURRENT"),
        current_vs_historical=str(lock.get("current_vs_historical") or "CURRENT_TRADING_DAY_TRUTH"),
        data_updated_at=lock.get("data_updated_at"),
        data_age_seconds=lock.get("data_age_seconds"),
        can_block_today=bool(lock.get("can_block_today", True)),
        can_greenlight_today=bool(snapshot_status == SNAPSHOT_TRADE_DATA_READY and lock.get("can_greenlight_today", True)),
        stale_reason=lock.get("stale_reason"),
    )


def verified_snapshot_to_dict(snapshot: VerifiedFinal30Snapshot) -> dict[str, Any]:
    return {
        "snapshot_id": snapshot.snapshot_id,
        "generated_at": snapshot.generated_at,
        "trading_date": snapshot.trading_date,
        "snapshot_status": snapshot.snapshot_status,
        "blocker": snapshot.blocker,
        "warnings": snapshot.warnings,
        "final30_lock_status": snapshot.final30_lock_status,
        "lock_readiness_status": snapshot.lock_readiness_status,
        "trade_readiness_status": snapshot.trade_readiness_status,
        "source_mode": snapshot.source_mode,
        "freshness_class": snapshot.freshness_class,
        "current_vs_historical": snapshot.current_vs_historical,
        "data_updated_at": snapshot.data_updated_at,
        "data_age_seconds": snapshot.data_age_seconds,
        "can_block_today": snapshot.can_block_today,
        "can_greenlight_today": snapshot.can_greenlight_today,
        "stale_reason": snapshot.stale_reason,
        "final30_source": snapshot.final30_source,
        "final30_count": snapshot.final30_count,
        "total_symbols": snapshot.total_symbols,
        "trade_data_ready_count": snapshot.trade_data_ready_count,
        "min_trade_ready_final30": snapshot.min_trade_ready_final30,
        "min_trade_ready_threshold": snapshot.min_trade_ready_threshold,
        "ltp_ready_count": snapshot.ltp_ready_count,
        "ltp_missing_count": snapshot.ltp_missing_count,
        "ltp_stale_count": snapshot.ltp_stale_count,
        "candle_ready_count": snapshot.candle_ready_count,
        "candle_missing_count": snapshot.candle_missing_count,
        "candle_stale_count": snapshot.candle_stale_count,
        "security_id_present_count": snapshot.security_id_present_count,
        "unsupported_count": snapshot.unsupported_count,
        "illiquid_count": snapshot.illiquid_count,
        "price_only_ready_count": snapshot.price_only_ready_count,
        "volume_strategy_ready_count": snapshot.volume_strategy_ready_count,
        "can_send_to_agent_count": snapshot.can_send_to_agent_count,
        "replacement_candidate_count": snapshot.replacement_candidate_count,
        "data_source_summary": snapshot.data_source_summary,
        "provider_summary": snapshot.provider_summary,
        "reasons": snapshot.reasons,
        "next_safe_action": snapshot.next_safe_action,
        "symbols": [
            {
                "symbol": v.symbol,
                "rank": v.rank,
                "security_id": v.security_id,
                "security_id_present": v.security_id_present,
                "source": v.source,
                "ltp": v.ltp,
                "ltp_timestamp": v.ltp_timestamp,
                "ltp_status": v.ltp_status,
                "ltp_age_seconds": v.ltp_age_seconds,
                "candle_timestamp": v.candle_timestamp,
                "candle_age_seconds": v.candle_age_seconds,
                "candle_status": v.candle_status,
                "candle_count": v.candle_count,
                "current_trading_date_match": v.current_trading_date_match,
                "volume_available": v.volume_available,
                "turnover_available": v.turnover_available,
                "trade_data_ready": v.trade_data_ready,
                "price_only_compatible": v.price_only_compatible,
                "volume_strategy_compatible": v.volume_strategy_compatible,
                "compatible_for_price_only_strategy": v.price_only_compatible,
                "compatible_for_volume_strategy": v.volume_strategy_compatible,
                "blocker_class": v.blocker_class,
                "failure_class": v.failure_class,
                "can_be_ranked_by_strategy": v.can_be_ranked_by_strategy,
                "can_be_sent_to_agent": v.can_be_sent_to_agent,
                "can_be_replacement_candidate": v.can_be_replacement_candidate,
                "next_safe_action": v.next_safe_action,
            }
            for v in snapshot.symbols
        ],
    }


def human_summary(snapshot: VerifiedFinal30Snapshot) -> str:
    lines: list[str] = []
    lines.append(f"CP3 VerifiedFinal30Snapshot — {snapshot.trading_date}")
    lines.append(f"  Snapshot ID:       {snapshot.snapshot_id}")
    lines.append(f"  Status:            {snapshot.snapshot_status}")
    lines.append(f"  Blocker:           {snapshot.blocker or '-'}")
    lines.append(f"  Final30 Lock:      {snapshot.final30_lock_status} ({snapshot.final30_count} symbols)")
    lines.append(f"  Final30 Source:    {snapshot.final30_source}")
    lines.append(f"  Trade Ready:       {snapshot.trade_data_ready_count}/{snapshot.min_trade_ready_final30}")
    lines.append(f"  LTP Ready:         {snapshot.ltp_ready_count}")
    lines.append(f"  Candle Ready:      {snapshot.candle_ready_count}")
    lines.append(f"  Missing/Stale LTP: {snapshot.ltp_missing_count}/{snapshot.ltp_stale_count}")
    lines.append(f"  Missing/Stale Can: {snapshot.candle_missing_count}/{snapshot.candle_stale_count}")
    lines.append(f"  Security IDs:      {snapshot.security_id_present_count}")
    lines.append(f"  Price/Volume OK:   {snapshot.price_only_ready_count}/{snapshot.volume_strategy_ready_count}")
    lines.append(f"  Can Send to Agent: {snapshot.can_send_to_agent_count}")
    lines.append(f"  Replacements:      {snapshot.replacement_candidate_count}")
    lines.append(f"  Data Source:       {snapshot.data_source_summary}")
    lines.append(f"  Next Action:       {snapshot.next_safe_action}")
    if snapshot.warnings:
        lines.append(f"  Warnings:          {'; '.join(snapshot.warnings)}")
    if snapshot.reasons:
        lines.append(f"  Reasons:           {'; '.join(snapshot.reasons)}")
    if snapshot.symbols:
        lines.append("  Symbols:")
        for v in snapshot.symbols:
            flags = []
            if v.trade_data_ready:
                flags.append("READY")
            if v.can_be_sent_to_agent:
                flags.append("SEND")
            if v.can_be_replacement_candidate:
                flags.append("REPLACE")
            flag_str = ",".join(flags) if flags else "-"
            lines.append(
                f"    {v.symbol:<12s} ltp={v.ltp_status:<12s} "
                f"candle={v.candle_status:<20s} "
                f"blocker={v.blocker_class:<25s} "
                f"flags={flag_str}"
            )
    return "\n".join(lines)


def filter_strategy_ready_symbols(snapshot: VerifiedFinal30Snapshot) -> list[VerifiedSymbolSnapshot]:
    return [s for s in snapshot.symbols if s.can_be_ranked_by_strategy and s.trade_data_ready]


def filter_agent_ready_symbols(snapshot: VerifiedFinal30Snapshot) -> list[VerifiedSymbolSnapshot]:
    return [s for s in snapshot.symbols if s.can_be_sent_to_agent and s.trade_data_ready]


def filter_replacement_candidate_symbols(snapshot: VerifiedFinal30Snapshot) -> list[VerifiedSymbolSnapshot]:
    return [s for s in snapshot.symbols if s.can_be_replacement_candidate and not s.trade_data_ready]
