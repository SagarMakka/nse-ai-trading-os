from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from datetime import datetime, time as dt_time, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from app.config import load_config
from app.stale_state_contract import (
    CURRENT,
    HISTORICAL_DIAGNOSTIC,
    SNAPSHOT_ONLY,
    STALE,
    STALE_CACHE_DIAGNOSTIC_ONLY,
    evaluate_state_payload,
)
from app.candle_evidence import current_session_completed_candles
from app.symbol_ltp_freshness import resolve_symbol_ltp_event_evidence

IST = ZoneInfo("Asia/Kolkata")
ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
FINAL_COUNT = 30
RUNTIME_TRUTH_MAX_JSON_BYTES = 2_000_000

# ---------------------------------------------------------------------------
# Canonical verdict constants
# ---------------------------------------------------------------------------
GREEN_READY_PAPER_ENTRY_ALLOWED = "GREEN_READY_PAPER_ENTRY_ALLOWED"
YELLOW_NO_VALID_SETUP = "YELLOW_NO_VALID_SETUP"
BLOCKED_PROVIDER_FAILED = "BLOCKED_PROVIDER_FAILED"
BLOCKED_FINAL30_TRADE_DATA_INSUFFICIENT = "BLOCKED_FINAL30_TRADE_DATA_INSUFFICIENT"
BLOCKED_FAST_MONITOR_STALE = "BLOCKED_FAST_MONITOR_STALE"
BLOCKED_RUNTIME_CONTRADICTION = "BLOCKED_RUNTIME_CONTRADICTION"
SESSION_CLOSED_CLEAN = "SESSION_CLOSED_CLEAN"
# Backward-compatible name used by command renderers and older callers. The
# canonical verdict value is the authoritative lifecycle state itself.
CLOSED_SESSION_NO_NEW_ENTRIES = SESSION_CLOSED_CLEAN
UNKNOWN_NEEDS_OPERATOR_REVIEW = "UNKNOWN_NEEDS_OPERATOR_REVIEW"

ACTIVE_PAPER_SESSION_STATUSES = {
    "PAPER_SESSION_READY",
    "PAPER_SESSION_RUNNING",
    "PAPER_SESSION_NO_VALID_SETUP",
    "PAPER_ORDER_READY",
    "PAPER_SESSION_ORDER_PLACED",
    "PAPER_SESSION_MONITORING_POSITION",
    "PAPER_SESSION_EOD_SQUAREOFF",
}


# ---------------------------------------------------------------------------
# Domain-specific fact dataclasses
# ---------------------------------------------------------------------------
@dataclass
class PaperSafetyFacts:
    trading_mode: str = "unknown"
    LIVE_NOT_ALLOWED: bool | None = None
    live_order_enabled: bool | None = None
    allow_live_trading: bool | None = None
    real_broker_order_path_called: bool | None = None
    credentials_printed: bool | None = None
    source: str = "state_guard.live_safety_flags"


@dataclass
class ProviderFacts:
    provider_status: str = "unknown"
    provider_readiness_state: str = "unknown"
    ltp_count: int = 0
    ltp_missing_count: int = 0
    candle_count: int = 0
    candle_missing_count: int = 0
    candle_stale_count: int = 0
    cache_age_seconds: int | None = None
    cooldown_active: bool | None = None
    cooldown_until: str | None = None
    provider_blocker_class: str | None = None
    market_data_router: dict[str, Any] = field(default_factory=dict)
    provider_intelligence_summary: dict[str, Any] = field(default_factory=dict)
    degraded_warnings: list[str] = field(default_factory=list)
    partial_entry_authority: dict[str, Any] = field(default_factory=dict)
    source: str = "provider_readiness.provider_snapshot"


@dataclass
class Final30Facts:
    lock_status: str = "unknown"
    count: int = 0
    source: str = "unknown"
    health: str = "unknown"
    symbols: list[str] = field(default_factory=list)
    trade_data_status: str | None = None
    trade_data_ready_count: int = 0
    min_trade_ready_final30: int = 20
    missing_ltp_count: int = 0
    stale_ltp_count: int = 0
    missing_candle_count: int = 0
    stale_candle_count: int = 0
    next_data_action: str | None = None
    blocker: str | None = None
    trading_date: str | None = None
    data_updated_at: str | None = None
    data_age_seconds: int | None = None
    source_mode: str = "UNKNOWN"
    freshness_class: str = "UNKNOWN_DATE"
    can_block_today: bool = False
    can_greenlight_today: bool = False
    stale_reason: str | None = None
    current_vs_historical: str = HISTORICAL_DIAGNOSTIC
    bad_symbols: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class PaperSessionFacts:
    tmux_session_state: str = "unknown"
    pid: int | None = None
    duplicate_session_detected: bool | None = None
    latest_cycle: str | None = None
    current_status: str | None = None
    source: str = "paper_session_state.json / tmux"
    state_trading_date: str | None = None
    state_updated_at: str | None = None
    state_age_seconds: int | None = None
    source_mode: str = "UNKNOWN"
    freshness_class: str = "UNKNOWN_DATE"
    stale_state_policy: str = "UNKNOWN"
    stale_reason: str | None = None
    can_block_today: bool = False
    can_greenlight_today: bool = False
    current_vs_historical: str = HISTORICAL_DIAGNOSTIC
    process_active_now: bool = False
    runtime_session_id: str | None = None
    runtime_generation: int | None = None
    authority_status: str = "UNKNOWN"
    state_identity_matches_runtime: bool = False
    process_heartbeat_age_seconds: int | None = None
    cycle_heartbeat_age_seconds: int | None = None
    cycle_phase: str | None = None
    stalled_process_alive: bool = False
    stop_fence_active: bool = False
    session_replaced: bool = False


@dataclass
class StrategyAgentFacts:
    strategy_status: str = "unknown"
    agent_status: str = "unknown"
    final_decision: str | None = None
    no_trade_reason: str | None = None
    candidate_id: str | None = None
    candidate_symbol: str | None = None
    source: str = "strategy_engine / paper_session_cycle"
    source_mode: str = "UNKNOWN"
    freshness_class: str = "UNKNOWN_DATE"
    current_vs_historical: str = HISTORICAL_DIAGNOSTIC
    stale_reason: str | None = None


@dataclass
class RiskPaperEntryFacts:
    paper_entry_allowed: bool | None = None
    safety_blockers: list[str] = field(default_factory=list)
    runtime_contradictions: list[str] = field(default_factory=list)
    source: str = "state_guard.paper_entry_allowed"


@dataclass
class PositionMonitorFacts:
    open_positions_count: int = 0
    fast_monitor_status: str = "unknown"
    fast_monitor_heartbeat_age_seconds: int | None = None
    loop_interval_seconds: float = 2.0
    monitor_blocking_new_entries: bool | None = None
    monitor_block_reason: str | None = None
    open_position_protection_status: str | None = None
    stale_monitor_fail_safe_action: str | None = None
    stale_monitor_squareoff_selected: bool = False
    duplicate_exit_attempts: int = 0
    source: str = "position_monitor.fast_monitor_health"


@dataclass
class EodFacts:
    no_new_entries_after: str = "unknown"
    force_exit_after: str = "unknown"
    eod_force_close_status: str | None = None
    closed_positions_count: int = 0
    session_closed_clean: bool | None = None
    close_authority: str | None = None
    zero_position_evidence: bool = False
    source: str = "paper_session_state.json / config"


@dataclass
class RuntimeContradictionFacts:
    blocking_contradictions: list[str] = field(default_factory=list)
    warning_contradictions: list[str] = field(default_factory=list)
    source: str = "runtime_contradictions.detect_runtime_contradictions"


# ---------------------------------------------------------------------------
# Composite truth graph
# ---------------------------------------------------------------------------
@dataclass
class RuntimeTruthGraph:
    safety: PaperSafetyFacts = field(default_factory=PaperSafetyFacts)
    provider: ProviderFacts = field(default_factory=ProviderFacts)
    final30: Final30Facts = field(default_factory=Final30Facts)
    session: PaperSessionFacts = field(default_factory=PaperSessionFacts)
    strategy: StrategyAgentFacts = field(default_factory=StrategyAgentFacts)
    risk: RiskPaperEntryFacts = field(default_factory=RiskPaperEntryFacts)
    monitor: PositionMonitorFacts = field(default_factory=PositionMonitorFacts)
    eod: EodFacts = field(default_factory=EodFacts)
    contradictions: RuntimeContradictionFacts = field(default_factory=RuntimeContradictionFacts)
    verdict: str = UNKNOWN_NEEDS_OPERATOR_REVIEW
    verdict_reason: str = ""


# ---------------------------------------------------------------------------
# Read-only helpers
# ---------------------------------------------------------------------------
def _read_json_read_only(name: str, default: Any) -> Any:
    try:
        path = DATA / name
        if not path.exists() or not path.is_file():
            return default
        if path.stat().st_size > RUNTIME_TRUTH_MAX_JSON_BYTES:
            return default
        value = json.loads(path.read_text())
        return value
    except Exception:
        return default


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _today_ist() -> str:
    return _now_utc().astimezone(IST).date().isoformat()


def _now_ist() -> datetime:
    return _now_utc().astimezone(IST)


def _as_int(value: Any, default: int = 0) -> int:
    try:
        if value in {None, ""}:
            return default
        return int(value)
    except Exception:
        return default


def _as_float(value: Any) -> float | None:
    try:
        if value in {None, ""}:
            return None
        return float(value)
    except Exception:
        return None


def _parse_hhmm_ist(raw: Any, default: dt_time) -> dt_time:
    try:
        hh, mm = str(raw or "").split(":", 1)
        return dt_time(int(hh), int(mm), tzinfo=IST)
    except Exception:
        return default


def _market_open_for_eod(cfg: Any | None = None) -> bool:
    try:
        from app.exchange_calendar import calendar_status

        segment = getattr(cfg, "dhan_exchange_segment", "NSE_EQ") if cfg is not None else "NSE_EQ"
        return bool(calendar_status(segment).get("market_open"))
    except Exception:
        return False


def _paper_open_positions_count_read_only() -> int:
    positions = _read_json_read_only("positions.json", []) or []
    if not isinstance(positions, list):
        return 0
    return sum(
        1
        for pos in positions
        if isinstance(pos, dict)
        and str(pos.get("mode", "PAPER")).upper() == "PAPER"
        and str(pos.get("status", "")).upper() == "OPEN"
    )


def _parse_ts(raw: Any) -> datetime | None:
    if raw in {None, ""}:
        return None
    if isinstance(raw, (int, float)):
        try:
            value = float(raw)
            if value > 10_000_000_000:
                value /= 1000.0
            return datetime.fromtimestamp(value, tz=timezone.utc)
        except Exception:
            return None
    text = str(raw).strip()
    if not text:
        return None
    if text.isdigit():
        return _parse_ts(float(text))
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=IST)
        return parsed.astimezone(timezone.utc)
    except Exception:
        return None


def _age_seconds(ts: datetime | None) -> int | None:
    if ts is None:
        return None
    return max(0, int((_now_utc() - ts.astimezone(timezone.utc)).total_seconds()))


def _is_today(ts: datetime | None) -> bool:
    return bool(ts and ts.astimezone(IST).date().isoformat() == _today_ist())


def _symbol(value: Any) -> str:
    return str(value or "").upper().strip()


def _symbol_list(payload: dict[str, Any]) -> list[str]:
    raw = payload.get("final_30_symbols") or payload.get("symbols") or payload.get("candidates") or []
    symbols: list[str] = []
    if not isinstance(raw, list):
        return symbols
    for item in raw:
        value = item.get("symbol") if isinstance(item, dict) else item
        symbol = _symbol(value)
        if symbol and symbol not in symbols:
            symbols.append(symbol)
    return symbols


def _current_final30_symbols_read_only() -> list[str]:
    if getattr(_read_json_read_only, "__module__", __name__) == __name__:
        try:
            from app.final30_truth import reconcile_final30_truth

            truth = reconcile_final30_truth(repair=False)
            symbols = truth.get("symbols") if isinstance(truth, dict) else []
            if isinstance(symbols, list) and symbols:
                return [str(s).upper() for s in symbols if str(s or "").strip()][:FINAL_COUNT]
        except Exception:
            pass
    today = _today_ist()
    snap = _read_json_read_only("final_30_today.json", {}) or {}
    if not isinstance(snap, dict) or snap.get("date") != today:
        snap = _read_json_read_only(f"final_30_locked_{today}.json", {}) or {}
    if not isinstance(snap, dict):
        return []
    return _symbol_list(snap)


def _required_candle_count(cfg: Any | None = None) -> int:
    return max(5, _as_int(getattr(cfg, "min_trade_ready_candle_count", None), 5))


def _min_trade_ready_final30(cfg: Any | None = None) -> int:
    return max(1, min(FINAL_COUNT, _as_int(getattr(cfg, "min_trade_ready_final30", None), 20)))


def _ltp_lookup_read_only(symbols: list[str]) -> dict[str, dict[str, Any]]:
    wanted = {_symbol(s) for s in symbols if _symbol(s)}
    out: dict[str, dict[str, Any]] = {}
    cache = _read_json_read_only("dhan_ltp_cache.json", {}) or {}
    if isinstance(cache, dict):
        prices = cache.get("prices") if isinstance(cache.get("prices"), dict) else {}
        for symbol in wanted:
            price = _as_float(prices.get(symbol))
            if price is not None:
                evidence = resolve_symbol_ltp_event_evidence(symbol, cache)
                ts = _parse_ts(evidence.get("event_timestamp"))
                received = _parse_ts(evidence.get("received_timestamp"))
                out[symbol] = {
                    "ltp": price,
                    "event_timestamp": ts,
                    "received_timestamp": received,
                    "fetched_timestamp": _parse_ts(evidence.get("global_timestamp")),
                    "timestamp": ts,
                    "global_timestamp": _parse_ts(evidence.get("global_timestamp")),
                    "event_timestamp_source": evidence.get("event_timestamp_source"),
                    "event_timestamp_ambiguous": bool(evidence.get("event_timestamp_ambiguous") or ts is None),
                    "source": "dhan_ltp_cache",
                    "stale_reason": None if ts and not evidence.get("event_timestamp_ambiguous") else "SYMBOL_LTP_EVENT_TIMESTAMP_AMBIGUOUS",
                }
    snapshots = _read_json_read_only("market_snapshots.json", []) or []
    if isinstance(snapshots, list):
        for snap in snapshots[-200:]:
            if not isinstance(snap, dict):
                continue
            prices = snap.get("prices") if isinstance(snap.get("prices"), dict) else {}
            for symbol in wanted:
                price = _as_float(prices.get(symbol))
                if price is None:
                    continue
                evidence = resolve_symbol_ltp_event_evidence(symbol, snap)
                ts = _parse_ts(evidence.get("event_timestamp"))
                received = _parse_ts(evidence.get("received_timestamp"))
                current_ts = out.get(symbol, {}).get("timestamp")
                if current_ts is None or (ts is not None and ts > current_ts):
                    out[symbol] = {
                        "ltp": price,
                        "event_timestamp": ts,
                        "received_timestamp": received,
                        "fetched_timestamp": _parse_ts(evidence.get("global_timestamp")),
                        "timestamp": ts,
                        "global_timestamp": _parse_ts(evidence.get("global_timestamp")),
                        "event_timestamp_source": evidence.get("event_timestamp_source"),
                        "event_timestamp_ambiguous": bool(evidence.get("event_timestamp_ambiguous") or ts is None),
                        "source": "market_snapshots",
                        "stale_reason": None if ts and not evidence.get("event_timestamp_ambiguous") else "SYMBOL_LTP_EVENT_TIMESTAMP_AMBIGUOUS",
                    }
    return out


def _pid_alive(pid: Any) -> bool:
    try:
        pid_int = int(pid)
        if pid_int <= 0:
            return False
        os.kill(pid_int, 0)
        return True
    except Exception:
        return False


def _candle_timestamp(row: dict[str, Any], candle: dict[str, Any]) -> datetime | None:
    for key in ("timestamp", "time", "datetime", "start_time", "date"):
        ts = _parse_ts(candle.get(key))
        if ts:
            return ts
    return None


def _current_day_candle_count(row: dict[str, Any]) -> tuple[int, datetime | None]:
    evidence = current_session_completed_candles(row, now=_now_utc())
    return evidence["count"], evidence["latest_event_time"]


def _runtime_read_only_router_report(symbols: list[str], cfg: Any | None = None) -> Any | None:
    if not symbols:
        return None
    try:
        from app.market_data_router import CACHE, MarketDataProvider, MarketDataRouter, MarketDataSource

        class RuntimeReadOnlyConfig:
            provider_intelligence_enabled = False

            def __init__(self, base: Any | None) -> None:
                self._base = base

            def __getattr__(self, name: str) -> Any:
                if self._base is None:
                    raise AttributeError(name)
                return getattr(self._base, name)

        class RuntimeReadOnlyProvider(MarketDataProvider):
            name = "runtime_read_only_cache"

            def __init__(self) -> None:
                self.source = MarketDataSource(
                    name=self.name,
                    kind=CACHE,
                    priority=80,
                    supports_ltp=True,
                    supports_candles=True,
                    health_status="RUNTIME_READ_ONLY",
                )

            def get_ltp(self, requested: list[str]) -> dict[str, Any]:
                rows = _ltp_lookup_read_only(requested)
                return {
                    symbol: {
                        **row,
                        "symbol": symbol,
                        "source": self.name,
                        "raw_provider_status": "RUNTIME_READ_ONLY",
                    }
                    for symbol, row in rows.items()
                }

            def get_candles(self, requested: list[str], interval: str | None = None, lookback: int | None = None) -> dict[str, Any]:
                _ = interval, lookback
                cache = _read_json_read_only("dhan_candle_cache.json", {}) or {}
                nested = cache.get("candles") if isinstance(cache, dict) and isinstance(cache.get("candles"), dict) else None
                source_map = nested if nested is not None else cache
                out: dict[str, Any] = {}
                if not isinstance(source_map, dict):
                    return out
                for symbol in requested:
                    normalized = _symbol(symbol)
                    row = source_map.get(normalized)
                    if isinstance(row, dict):
                        out[normalized] = {**row, "symbol": normalized, "source": self.name}
                return out

        return MarketDataRouter([RuntimeReadOnlyProvider()], cfg=RuntimeReadOnlyConfig(cfg), now_fn=_now_utc).build_report(symbols)
    except Exception:
        return None


def _provider_state(raw: dict[str, Any]) -> str:
    state = str(raw.get("provider_readiness_state") or raw.get("provider_status") or "unknown").upper()
    aliases = {
        "OK": "CORE_DATA_READY",
        "READY": "PROVIDER_READY",
        "CACHE_FALLBACK": "PROVIDER_CACHE_ONLY",
        "CACHE_ONLY": "PROVIDER_CACHE_ONLY",
        "STALE_CACHE": "PROVIDER_STALE_CACHE_ONLY",
        "DHAN_TOKEN_UNAUTHORIZED": "PROVIDER_AUTH_FAILED",
        "UNAUTHORIZED": "PROVIDER_AUTH_FAILED",
        "AUTH_FAILED": "PROVIDER_AUTH_FAILED",
        "PROVIDER_ERROR": "PROVIDER_FAILED",
        "NO_DATA": "PROVIDER_NOT_READY",
    }
    return aliases.get(state, state or "unknown")


# ---------------------------------------------------------------------------
# Individual fact collectors (isolated, read-only)
# ---------------------------------------------------------------------------
def _collect_paper_safety(cfg: Any | None = None) -> PaperSafetyFacts:
    try:
        cfg = cfg or load_config()
        trading_mode = str(getattr(cfg, "trading_mode", "unknown")).upper()
        live_order_enabled = bool(getattr(cfg, "dhan_live_order_enabled", False))
        allow_live_trading = bool(getattr(cfg, "allow_live_trading", False))
        runtime_unsafe = {"real_broker_order_path_called": False, "credentials_printed": False}
        for filename in ("positions.json", "orders.json"):
            records = _read_json_read_only(filename, []) or []
            if not isinstance(records, list):
                continue
            for rec in records:
                if not isinstance(rec, dict):
                    continue
                runtime_unsafe["real_broker_order_path_called"] = (
                    runtime_unsafe["real_broker_order_path_called"]
                    or bool(rec.get("real_broker_order_path_called"))
                )
                runtime_unsafe["credentials_printed"] = (
                    runtime_unsafe["credentials_printed"]
                    or bool(rec.get("credentials_printed"))
                )
        return PaperSafetyFacts(
            trading_mode=trading_mode,
            LIVE_NOT_ALLOWED=trading_mode == "PAPER" and not live_order_enabled and not allow_live_trading,
            live_order_enabled=live_order_enabled,
            allow_live_trading=allow_live_trading,
            real_broker_order_path_called=runtime_unsafe["real_broker_order_path_called"],
            credentials_printed=runtime_unsafe["credentials_printed"],
        )
    except Exception:
        return PaperSafetyFacts()


def _enrich_provider_facts_from_contract(
    facts: ProviderFacts,
    summary: Any | None = None,
) -> ProviderFacts:
    """Optionally enrich ProviderFacts from a provider_data_contract summary.

    This is a CP1→CP2 adapter: it does not replace the existing collector
    but overlays richer fields when the contract module is available.
    """
    if summary is None:
        return facts
    try:
        facts.provider_status = str(getattr(summary, "provider_status", facts.provider_status))
        facts.provider_readiness_state = str(getattr(summary, "provider_readiness_state", facts.provider_readiness_state))
        facts.ltp_count = int(getattr(summary, "fresh_ltp_count", facts.ltp_count))
        facts.ltp_missing_count = int(getattr(summary, "missing_ltp_count", facts.ltp_missing_count))
        facts.candle_count = int(getattr(summary, "fresh_candle_count", facts.candle_count))
        facts.candle_missing_count = int(getattr(summary, "missing_candle_count", facts.candle_missing_count))
        facts.candle_stale_count = int(getattr(summary, "stale_candle_count", facts.candle_stale_count))
        blockers = getattr(summary, "exact_blockers", None)
        facts.provider_blocker_class = str(blockers[0]) if isinstance(blockers, list) and blockers else None
        facts.source = "provider_data_contract"
    except Exception:
        pass
    return facts


def _collect_provider_facts(cfg: Any | None = None) -> ProviderFacts:
    try:
        try:
            from app.provider_readiness import provider_snapshot

            try:
                snap = provider_snapshot(cfg, symbols=_current_final30_symbols_read_only())
            except TypeError:
                snap = provider_snapshot(cfg)
        except Exception:
            snap = _read_json_read_only("dhan_market_snapshot.json", {}) or {}
        if not isinstance(snap, dict):
            snap = {}
        state = _provider_state(snap)
        return ProviderFacts(
            provider_status=str(snap.get("provider_status", "unknown")),
            provider_readiness_state=state,
            ltp_count=int(snap.get("fresh_ltp_count") or snap.get("ltp_count") or 0),
            ltp_missing_count=int(snap.get("missing_ltp_count") or snap.get("ltp_missing_count") or 0),
            candle_count=int(snap.get("fresh_candle_count") or snap.get("candle_ready_count") or snap.get("candle_count") or 0),
            candle_missing_count=int(snap.get("missing_candle_count") or snap.get("candle_missing_count") or 0),
            candle_stale_count=int(snap.get("stale_candle_count") or 0),
            cache_age_seconds=snap.get("cache_age_seconds"),
            cooldown_active=bool(snap.get("cooldown_active")),
            cooldown_until=str(snap.get("next_retry_time") or ""),
            provider_blocker_class=snap.get("blocker") or snap.get("provider_error_summary"),
            market_data_router=snap.get("market_data_router") if isinstance(snap.get("market_data_router"), dict) else {},
            provider_intelligence_summary=(
                (snap.get("market_data_router") or {}).get("provider_intelligence_summary")
                if isinstance(snap.get("market_data_router"), dict)
                and isinstance((snap.get("market_data_router") or {}).get("provider_intelligence_summary"), dict)
                else {}
            ),
        )
    except Exception:
        return ProviderFacts()


def _collect_final30_facts(cfg: Any | None = None) -> Final30Facts:
    try:
        if getattr(_read_json_read_only, "__module__", __name__) == __name__:
            try:
                from app.final30_truth import (
                    FINAL30_LOCKED_TRADE_DATA_PARTIAL,
                    FINAL30_NOT_LOCKED,
                    FINAL30_TRADE_READY,
                    reconcile_final30_truth,
                )

                truth = reconcile_final30_truth(cfg=cfg, repair=False)
                if isinstance(truth, dict) and truth:
                    readiness = str(truth.get("trade_readiness_status") or "").upper()
                    trade_status = truth.get("final30_trade_data_status")
                    if not trade_status:
                        if readiness == FINAL30_TRADE_READY:
                            trade_status = "FINAL30_TRADE_DATA_READY"
                        elif readiness == FINAL30_LOCKED_TRADE_DATA_PARTIAL:
                            trade_status = "FINAL30_DATA_PARTIAL"
                        elif readiness == FINAL30_NOT_LOCKED:
                            trade_status = "FINAL30_NOT_TRADE_READY"
                        else:
                            trade_status = readiness or None
                    return Final30Facts(
                        lock_status=str(truth.get("lock_status") or "unknown"),
                        count=_as_int(truth.get("count")),
                        source=str(truth.get("source") or "canonical_final30_truth"),
                        health=str(truth.get("final_30_health") or "unknown"),
                        symbols=[str(s).upper() for s in (truth.get("symbols") or []) if str(s or "").strip()],
                        trade_data_status=trade_status,
                        trade_data_ready_count=_as_int(truth.get("trade_data_ready_count")),
                        min_trade_ready_final30=_as_int(truth.get("min_trade_ready_final30"), _min_trade_ready_final30(cfg)),
                        missing_ltp_count=_as_int(truth.get("missing_ltp_count")),
                        stale_ltp_count=_as_int(truth.get("stale_ltp_count")),
                        missing_candle_count=_as_int(truth.get("missing_candle_count")),
                        stale_candle_count=_as_int(truth.get("stale_candle_count")),
                        next_data_action=truth.get("next_data_action"),
                        blocker=truth.get("exact_blocker"),
                        trading_date=truth.get("trading_date"),
                        data_updated_at=truth.get("updated_at"),
                        data_age_seconds=truth.get("data_age_seconds"),
                        source_mode=str(truth.get("source_mode") or "UNKNOWN"),
                        freshness_class=str(truth.get("freshness_class") or "UNKNOWN_DATE"),
                        can_block_today=bool(truth.get("can_block_entries")),
                        can_greenlight_today=bool(truth.get("can_greenlight_entries")),
                        stale_reason=truth.get("stale_reason"),
                        current_vs_historical=str(truth.get("current_vs_historical") or CURRENT),
                        bad_symbols=[
                            row for row in (truth.get("bad_symbols") or []) if isinstance(row, dict)
                        ],
                    )
            except Exception:
                pass
        today = _today_ist()
        today_snap = _read_json_read_only("final_30_today.json", {}) or {}
        today_contract = evaluate_state_payload(
            today_snap if isinstance(today_snap, dict) else {},
            file_name="final_30_today.json",
            now=_now_utc(),
            max_current_age_seconds=6 * 60 * 60,
            can_block_if_current=True,
            can_greenlight_if_current=True,
            next_safe_action_current="EVALUATE_FINAL30_TRADE_READINESS",
            next_safe_action_stale="RUN_FINAL30_DISCOVERY",
        )
        snap = today_snap
        selected_contract = today_contract
        selected_file = "final_30_today.json"
        if not isinstance(snap, dict) or snap.get("date") != today:
            locked = _read_json_read_only(f"final_30_locked_{today}.json", {}) or {}
            if isinstance(locked, dict) and locked:
                snap = locked
                selected_file = f"final_30_locked_{today}.json"
                selected_contract = evaluate_state_payload(
                    snap,
                    file_name=selected_file,
                    now=_now_utc(),
                    max_current_age_seconds=6 * 60 * 60,
                    can_block_if_current=True,
                    can_greenlight_if_current=True,
                    next_safe_action_current="EVALUATE_FINAL30_TRADE_READINESS",
                    next_safe_action_stale="RUN_FINAL30_DISCOVERY",
                )
        if not isinstance(snap, dict):
            snap = {}
        symbols = _symbol_list(snap)
        raw_status = str(snap.get("final_30_lock_status") or snap.get("status") or "MISSING").upper()
        lock_status = "LOCKED" if raw_status in {"LOCKED", "FINAL30_LOCKED"} else raw_status
        if selected_contract.freshness_class != CURRENT:
            if lock_status == "LOCKED":
                lock_status = "FINAL30_LOCKED_STALE_DATE"
            elif selected_contract.freshness_class == "UNKNOWN_DATE":
                lock_status = "FINAL30_UNKNOWN_DATE"
            else:
                lock_status = "FINAL30_DIAGNOSTIC_ONLY_STALE"
        facts = Final30Facts(
            lock_status=lock_status or "unknown",
            count=int(snap.get("final_30_count") or len(symbols) or 0),
            source=str(snap.get("current_tradable_universe_source", "unknown")),
            health=str(snap.get("final_30_health") or snap.get("health") or "unknown"),
            symbols=symbols,
            trading_date=selected_contract.file_trading_date,
            data_updated_at=selected_contract.file_updated_at,
            data_age_seconds=selected_contract.file_age_seconds,
            source_mode=selected_contract.source_mode,
            freshness_class=selected_contract.freshness_class,
            can_block_today=selected_contract.can_block_today,
            can_greenlight_today=selected_contract.can_greenlight_today,
            stale_reason=selected_contract.stale_reason,
            current_vs_historical=selected_contract.current_vs_historical,
        )
        if facts.lock_status != "LOCKED" and selected_contract.freshness_class != CURRENT:
            facts.trade_data_status = "FINAL30_DIAGNOSTIC_ONLY_STALE"
            facts.blocker = None
            facts.next_data_action = "RUN_FINAL30_DISCOVERY"
            facts.source = f"{facts.source}:{selected_file}"
            return facts
        if facts.lock_status == "LOCKED":
            try:
                from app.trade_data_readiness import final30_trade_data_status

                router_report = _runtime_read_only_router_report(symbols, cfg)
                status = final30_trade_data_status(
                    symbols,
                    cfg,
                    allow_security_lookup=False,
                    ignore_missing_security_id=True,
                    router_report=router_report,
                )
                facts.trade_data_ready_count = _as_int(status.get("trade_data_ready_count"))
                facts.min_trade_ready_final30 = _as_int(status.get("min_trade_ready_final30"), _min_trade_ready_final30(cfg))
                facts.missing_ltp_count = _as_int(status.get("failure_summary", {}).get("NO_LTP") if isinstance(status.get("failure_summary"), dict) else 0)
                facts.stale_ltp_count = _as_int(status.get("stale_ltp_count"))
                facts.missing_candle_count = _as_int(status.get("missing_candle_count"))
                facts.stale_candle_count = _as_int(status.get("stale_candle_count"))
                facts.trade_data_status = status.get("final30_trade_data_status")
                facts.blocker = status.get("exact_blocker")
                facts.next_data_action = status.get("next_data_action")
                facts.bad_symbols = [
                    row for row in (status.get("bad_symbols") or []) if isinstance(row, dict)
                ]
            except Exception:
                facts.trade_data_status = "FINAL30_NOT_TRADE_READY"
                facts.blocker = "FINAL30_TRADE_DATA_CHECK_FAILED"
                facts.next_data_action = "RUN_FINAL30_HYDRATION_OR_REPLACEMENT"
        return facts
    except Exception:
        return Final30Facts()


def _collect_session_facts() -> PaperSessionFacts:
    try:
        state = _read_json_read_only("paper_session_state.json", {}) or {}
        if not isinstance(state, dict):
            state = {}
        contract = evaluate_state_payload(
            state,
            file_name="paper_session_state.json",
            now=_now_utc(),
            max_current_age_seconds=150,
            can_block_if_current=True,
            can_greenlight_if_current=False,
            next_safe_action_current="CHECK_RUNTIME_PROCESS_EVIDENCE",
            next_safe_action_stale="IGNORE_HISTORICAL_SESSION_STATE",
        )
        status = str(state.get("status") or "").upper()
        lease: dict[str, Any] = {}
        lease_status = "NO_ACTIVE_LEASE"
        process_active = False
        try:
            from app.runtime_lifecycle_coordinator import active_runtime_lease, stop_fence_status

            authority = active_runtime_lease()
            lease = authority.get("lease") if isinstance(authority.get("lease"), dict) else {}
            lease_status = str(authority.get("status") or "UNKNOWN")
            process_active = bool(authority.get("active"))
            fence = stop_fence_status()
        except Exception:
            fence = {"active": False}
            process_active = _pid_alive(state.get("pid"))

        state_session_id = str(state.get("runtime_session_id") or "")
        lease_session_id = str(lease.get("session_id") or "")
        state_generation = _as_int(state.get("runtime_generation"), -1)
        lease_generation = _as_int(lease.get("generation"), -2)
        identity_match = bool(
            state_session_id
            and lease_session_id
            and state_session_id == lease_session_id
            and state_generation == lease_generation
        )
        session_replaced = bool(state_session_id and lease_session_id and not identity_match)
        heartbeat_age = _age_seconds(_parse_ts(lease.get("heartbeat_at")))
        cycle_reference = _parse_ts(lease.get("cycle_completed_at")) or _parse_ts(lease.get("cycle_started_at"))
        cycle_age = _age_seconds(cycle_reference)
        cycle_phase = str(lease.get("cycle_phase") or "") or None
        stalled_process = bool(
            process_active
            and identity_match
            and (
                (cycle_phase == "STARTED" and cycle_age is not None and cycle_age > 180)
                or (contract.freshness_class != CURRENT and cycle_age is not None and cycle_age > 180)
            )
        )
        session_active = bool(
            status in ACTIVE_PAPER_SESSION_STATUSES
            and process_active
            and identity_match
            and contract.freshness_class == CURRENT
            and not stalled_process
            and not fence.get("active")
        )
        if session_replaced:
            authority_status = "SESSION_REPLACED_STALE_STATE"
        elif stalled_process:
            authority_status = "STALLED_PROCESS_ALIVE"
        elif not process_active and status in ACTIVE_PAPER_SESSION_STATUSES:
            authority_status = "PROCESS_ABSENT_STALE_STATE"
        elif session_active:
            authority_status = "SESSION_RUNNING_AUTHORITY_VALID"
        else:
            authority_status = lease_status
        stale_policy = authority_status
        return PaperSessionFacts(
            tmux_session_state="active" if session_active else "stalled" if stalled_process else "inactive",
            pid=lease.get("pid") or state.get("pid"),
            duplicate_session_detected=False,
            latest_cycle=str(state.get("cycle") or ""),
            current_status=str(state.get("status") or "not_reported"),
            state_trading_date=contract.file_trading_date,
            state_updated_at=contract.file_updated_at,
            state_age_seconds=contract.file_age_seconds,
            source_mode=contract.source_mode,
            freshness_class=contract.freshness_class,
            stale_state_policy=stale_policy,
            stale_reason=contract.stale_reason,
            can_block_today=bool(contract.can_block_today and process_active),
            can_greenlight_today=False,
            current_vs_historical=contract.current_vs_historical,
            process_active_now=process_active,
            runtime_session_id=lease_session_id or state_session_id or None,
            runtime_generation=lease_generation if lease_generation >= 0 else None,
            authority_status=authority_status,
            state_identity_matches_runtime=identity_match,
            process_heartbeat_age_seconds=heartbeat_age,
            cycle_heartbeat_age_seconds=cycle_age,
            cycle_phase=cycle_phase,
            stalled_process_alive=stalled_process,
            stop_fence_active=bool(fence.get("active")),
            session_replaced=session_replaced,
        )
    except Exception:
        return PaperSessionFacts()


def _collect_strategy_agent_facts() -> StrategyAgentFacts:
    try:
        state = _read_json_read_only("paper_session_state.json", {}) or {}
        contract = evaluate_state_payload(
            state if isinstance(state, dict) else {},
            file_name="paper_session_state.json",
            now=_now_utc(),
            max_current_age_seconds=15 * 60,
            can_block_if_current=False,
            can_greenlight_if_current=False,
            next_safe_action_current="EVALUATE_CURRENT_CYCLE_DECISION",
            next_safe_action_stale="IGNORE_HISTORICAL_DECISION",
        )
        cycle = {}
        if isinstance(state, dict):
            cycle = state.get("last_cycle") if isinstance(state.get("last_cycle"), dict) else {}
        if contract.freshness_class != CURRENT:
            return StrategyAgentFacts(
                strategy_status="HISTORICAL",
                agent_status="HISTORICAL",
                final_decision=None,
                no_trade_reason=None,
                candidate_id=None,
                candidate_symbol=None,
                source_mode=contract.source_mode,
                freshness_class=contract.freshness_class,
                current_vs_historical=contract.current_vs_historical,
                stale_reason=contract.stale_reason or "OLD_DECISION_TRACE_DIAGNOSTIC_ONLY",
            )
        return StrategyAgentFacts(
            strategy_status=str(cycle.get("strategy_status", "unknown")),
            agent_status=str(cycle.get("agent_status", "unknown")),
            final_decision=str(cycle.get("final_decision") or ""),
            no_trade_reason=str(cycle.get("no_trade_reason") or cycle.get("risk_gate_reason") or ""),
            candidate_id=str(cycle.get("selected_symbol") or ""),
            candidate_symbol=str(cycle.get("selected_symbol") or ""),
            source_mode=contract.source_mode,
            freshness_class=contract.freshness_class,
            current_vs_historical=contract.current_vs_historical,
            stale_reason=contract.stale_reason,
        )
    except Exception:
        return StrategyAgentFacts()


def _collect_risk_paper_entry_facts(cfg: Any | None = None) -> RiskPaperEntryFacts:
    try:
        safety = _collect_paper_safety(cfg)
        provider = _collect_provider_facts(cfg)
        final30 = _collect_final30_facts(cfg)
        session = _collect_session_facts()
        monitor = _collect_position_monitor_facts()
        eod = _collect_eod_facts(cfg)
        blockers: list[str] = []
        if safety.LIVE_NOT_ALLOWED is False:
            blockers.append("LIVE_NOT_ALLOWED_FALSE")
        if safety.live_order_enabled:
            blockers.append("LIVE_ORDER_ENABLED_TRUE")
        if safety.allow_live_trading:
            blockers.append("ALLOW_LIVE_TRADING_TRUE")
        if safety.real_broker_order_path_called:
            blockers.append("REAL_BROKER_ORDER_PATH_CALLED_TRUE")
        if safety.credentials_printed:
            blockers.append("CREDENTIALS_PRINTED_TRUE")
        if provider.provider_readiness_state in {"PROVIDER_FAILED", "PROVIDER_AUTH_FAILED"}:
            blockers.append(provider.provider_readiness_state)
        if final30.lock_status == "LOCKED" and final30.blocker:
            blockers.append(final30.blocker)
        elif final30.lock_status != "LOCKED":
            blockers.append(f"FINAL30_{final30.lock_status}")
        if monitor.open_positions_count > 0 and monitor.monitor_blocking_new_entries:
            blockers.append(str(monitor.monitor_block_reason or "FAST_MONITOR_STALE"))
        if eod.session_closed_clean:
            blockers.append("SESSION_CLOSED")
        if (
            not session.process_active_now
            and monitor.open_positions_count == 0
            and not eod.session_closed_clean
            and "SESSION_NOT_RUNNING" not in blockers
        ):
            blockers.append("SESSION_NOT_RUNNING")
        try:
            from app.paper_runtime_lifecycle import canonical_paper_runtime_lifecycle

            lifecycle = canonical_paper_runtime_lifecycle(cfg=cfg, market_open=True)
            for blocker in lifecycle.get("blockers") or []:
                text = str(blocker)
                if text and text not in blockers:
                    blockers.append(text)
        except Exception:
            pass
        return RiskPaperEntryFacts(
            paper_entry_allowed=not blockers,
            safety_blockers=blockers,
            runtime_contradictions=[],
        )
    except Exception:
        return RiskPaperEntryFacts()


def _risk_from_collected_facts(
    safety: PaperSafetyFacts,
    provider: ProviderFacts,
    final30: Final30Facts,
    session: PaperSessionFacts,
    monitor: PositionMonitorFacts,
    eod: EodFacts,
) -> RiskPaperEntryFacts:
    blockers: list[str] = []
    if safety.LIVE_NOT_ALLOWED is False:
        blockers.append("LIVE_NOT_ALLOWED_FALSE")
    if safety.live_order_enabled:
        blockers.append("LIVE_ORDER_ENABLED_TRUE")
    if safety.allow_live_trading:
        blockers.append("ALLOW_LIVE_TRADING_TRUE")
    if safety.real_broker_order_path_called:
        blockers.append("REAL_BROKER_ORDER_PATH_CALLED_TRUE")
    if safety.credentials_printed:
        blockers.append("CREDENTIALS_PRINTED_TRUE")
    if provider.provider_readiness_state in {"PROVIDER_FAILED", "PROVIDER_AUTH_FAILED"}:
        blockers.append(provider.provider_readiness_state)
    if final30.lock_status == "LOCKED" and final30.blocker:
        blockers.append(final30.blocker)
    elif final30.lock_status != "LOCKED":
        blockers.append(f"FINAL30_{final30.lock_status}")
    if monitor.open_positions_count > 0 and monitor.monitor_blocking_new_entries:
        blockers.append(str(monitor.monitor_block_reason or "FAST_MONITOR_STALE"))
    if eod.session_closed_clean:
        blockers.append("SESSION_CLOSED")
    if (
        not session.process_active_now
        and monitor.open_positions_count == 0
        and not eod.session_closed_clean
        and "SESSION_NOT_RUNNING" not in blockers
    ):
        blockers.append("SESSION_NOT_RUNNING")
    return RiskPaperEntryFacts(
        paper_entry_allowed=not blockers,
        safety_blockers=blockers,
        runtime_contradictions=[],
    )


def _collect_position_monitor_facts() -> PositionMonitorFacts:
    try:
        positions = _read_json_read_only("positions.json", []) or []
        if not isinstance(positions, list):
            positions = []
        open_positions = [
            p for p in positions
            if isinstance(p, dict)
            and str(p.get("mode", "PAPER")).upper() == "PAPER"
            and str(p.get("status", "")).upper() == "OPEN"
        ]
        heartbeat = _read_json_read_only("position_monitor_heartbeat.json", {}) or {}
        if not isinstance(heartbeat, dict):
            heartbeat = {}
        heartbeat_ts = _parse_ts(heartbeat.get("timestamp") or heartbeat.get("last_check_at"))
        age = _age_seconds(heartbeat_ts)
        loop_interval = float(heartbeat.get("loop_interval_seconds") or 2.0)
        status = str(heartbeat.get("status") or "").upper()
        fail_safe_action = str(heartbeat.get("stale_monitor_fail_safe_action") or "").upper()
        squareoff_selected = bool(heartbeat.get("stale_monitor_squareoff_selected"))
        if not open_positions:
            status = "NO_OPEN_POSITIONS"
            blocking = False
            reason = None
        elif not heartbeat or age is None or age > min(5, max(1, loop_interval * 3)):
            status = "FAST_MONITOR_STALE"
            blocking = True
            reason = "FAST_MONITOR_STALE"
        elif squareoff_selected or fail_safe_action in {"PAPER_STALE_MONITOR_SQUAREOFF", "REVIEW_PAPER_STALE_MONITOR_SQUAREOFF"}:
            status = "FAST_MONITOR_PROVIDER_FAILED"
            blocking = True
            reason = fail_safe_action or "PAPER_STALE_MONITOR_SQUAREOFF"
        elif status in {"FAST_MONITOR_DHAN_RATE_LIMITED", "FAST_MONITOR_PROVIDER_FAILED"}:
            blocking = True
            reason = status
        else:
            status = "FAST_MONITOR_READY"
            blocking = False
            reason = None
        return PositionMonitorFacts(
            open_positions_count=len(open_positions),
            fast_monitor_status=status,
            fast_monitor_heartbeat_age_seconds=age,
            loop_interval_seconds=loop_interval,
            monitor_blocking_new_entries=blocking,
            monitor_block_reason=reason,
            open_position_protection_status=heartbeat.get("open_position_protection_status"),
            stale_monitor_fail_safe_action=heartbeat.get("stale_monitor_fail_safe_action"),
            stale_monitor_squareoff_selected=squareoff_selected,
            duplicate_exit_attempts=int(heartbeat.get("duplicate_exit_attempts_blocked") or 0),
        )
    except Exception:
        return PositionMonitorFacts()


def _collect_eod_facts(cfg: Any | None = None) -> EodFacts:
    try:
        cfg = cfg or load_config()
        state = _read_json_read_only("paper_session_state.json", {}) or {}
        if not isinstance(state, dict):
            state = {}
        state_contract = evaluate_state_payload(
            state,
            file_name="paper_session_state.json",
            now=_now_utc(),
            max_current_age_seconds=15 * 60,
            can_block_if_current=True,
            can_greenlight_if_current=False,
            next_safe_action_current="EVALUATE_EOD_STATE",
            next_safe_action_stale="IGNORE_HISTORICAL_EOD_STATE",
        )
        supervisor = _read_json_read_only("market_open_supervisor_state.json", {}) or {}
        if not isinstance(supervisor, dict):
            supervisor = {}
        supervisor_contract = evaluate_state_payload(
            supervisor,
            file_name="market_open_supervisor_state.json",
            now=_now_utc(),
            max_current_age_seconds=18 * 60 * 60,
            can_block_if_current=True,
            can_greenlight_if_current=False,
            next_safe_action_current="HONOR_SUPERVISOR_LIFECYCLE_STATE",
            next_safe_action_stale="IGNORE_HISTORICAL_SUPERVISOR_STATE",
        )
        cycle = state.get("last_cycle") if isinstance(state.get("last_cycle"), dict) else {}
        status = str(state.get("status", "")).upper()
        no_new_entries_after = str(
            cycle.get("no_new_entries_after") or getattr(cfg, "nse_no_new_entries_after_ist", "15:10")
        )
        force_exit_after = str(
            cycle.get("force_exit_after") or getattr(cfg, "nse_force_exit_after_ist", "15:20")
        )
        market_open = _market_open_for_eod(cfg)
        now_ist = _now_ist()
        no_entry = _parse_hhmm_ist(no_new_entries_after, dt_time(15, 10, tzinfo=IST))
        force_exit = _parse_hhmm_ist(force_exit_after, dt_time(15, 20, tzinfo=IST))
        cutoff_reached = now_ist.timetz() >= no_entry or now_ist.timetz() >= force_exit
        closed_status = status in {
            "PAPER_SESSION_EOD_RECONCILED",
            "PAPER_SESSION_STOPPED_MARKET_CLOSED",
            "PAPER_SESSION_STOPPED_OPERATOR",
            "EOD_RECONCILED_OK",
            "SESSION_CLOSED_CLEAN",
        }
        positions_flat = _paper_open_positions_count_read_only() == 0
        paper_state_closed = bool(
            state_contract.freshness_class == CURRENT
            and
            closed_status
            and positions_flat
            and (not market_open or cutoff_reached)
        )
        supervisor_status = str(supervisor.get("status") or supervisor.get("phase") or "").upper()
        supervisor_closed = bool(
            supervisor_contract.freshness_class == CURRENT
            and supervisor_status == "SESSION_CLOSED_CLEAN"
            and not bool(supervisor.get("paper_exit_attention_required"))
            and positions_flat
            and (not market_open or cutoff_reached)
        )
        session_closed_clean = bool(paper_state_closed or supervisor_closed)
        return EodFacts(
            no_new_entries_after=no_new_entries_after,
            force_exit_after=force_exit_after,
            eod_force_close_status=str(cycle.get("eod_force_close_status") or ""),
            closed_positions_count=int(cycle.get("eod_closed_positions_count", 0)),
            session_closed_clean=session_closed_clean,
            close_authority=(
                "market_open_supervisor_state.json"
                if supervisor_closed
                else "paper_session_state.json"
                if paper_state_closed
                else None
            ),
            zero_position_evidence=positions_flat,
        )
    except Exception:
        return EodFacts()


def _collect_contradiction_facts(cfg: Any | None = None) -> RuntimeContradictionFacts:
    try:
        from app.runtime_contradictions import (
            detect_runtime_contradictions,
            RuntimeFactSet,
        )
        from app.runtime_contradictions import ENTRY_BLOCKING, CRITICAL, WARNING
        safety = _collect_paper_safety(cfg)
        provider = _collect_provider_facts(cfg)
        final30 = _collect_final30_facts(cfg)
        session = _collect_session_facts()
        monitor = _collect_position_monitor_facts()
        risk = _collect_risk_paper_entry_facts(cfg)
        state = _read_json_read_only("paper_session_state.json", {}) or {}
        if not isinstance(state, dict):
            state = {}
        approval = _read_json_read_only("war_room_paper_auto_approval.json", {}) or {}
        if not isinstance(approval, dict):
            approval = {}
        auto_policy = str(
            approval.get("paper_auto_approval")
            or approval.get("paper_auto_approval_policy")
            or approval.get("status")
            or "not_reported"
        ).upper()
        facts = RuntimeFactSet(
            provider_readiness_state=provider.provider_readiness_state,
            provider_trading_ready=provider.provider_readiness_state in {"CORE_DATA_READY", "PROVIDER_READY", "PROVIDER_FRESH_ENOUGH"},
            provider_validation_usable=provider.provider_readiness_state in {"CORE_DATA_READY", "PROVIDER_READY", "PROVIDER_FRESH_ENOUGH", "PROVIDER_PARTIAL_READY"},
            final30_lock_status=final30.lock_status,
            final30_count=final30.count,
            final30_symbols=final30.symbols,
            canonical_session_active=session.tmux_session_state == "active",
            legacy_sessions_detected=[],
            duplicate_session_blocked=bool(session.duplicate_session_detected),
            paper_session_status=session.current_status,
            live_not_allowed=safety.LIVE_NOT_ALLOWED,
            live_order_enabled=safety.live_order_enabled,
            allow_live_trading=safety.allow_live_trading,
            real_broker_order_path_called=safety.real_broker_order_path_called,
            credentials_printed=safety.credentials_printed,
            auto_approval_policy=auto_policy,
            can_place_paper_order=bool(risk.paper_entry_allowed and auto_policy in {"RUNNING", "ENABLED", "STARTED"}),
            open_positions_count=monitor.open_positions_count,
            day_state=str(state.get("day_state") or state.get("status") or ""),
            schema_blockers=[],
            fast_monitor_alive=not bool(monitor.monitor_blocking_new_entries),
            fast_monitor_blocking_entries=monitor.monitor_blocking_new_entries,
            market_open=None,
            market_status=None,
            new_entries_blocked=risk.paper_entry_allowed is False,
            new_entries_block_reasons=risk.safety_blockers,
            exact_blocker=final30.blocker,
            transaction_blocker=None,
            fresh_ltp_count=provider.ltp_count,
            fresh_candle_count=provider.candle_count,
            fast_monitor_status=monitor.fast_monitor_status,
            actual_open_positions_count=monitor.open_positions_count,
            final30_health=final30.health,
            final30_trade_data_status=final30.trade_data_status,
            trade_data_ready_count=final30.trade_data_ready_count,
            missing_candle_count=final30.missing_candle_count,
            stale_candle_count=final30.stale_candle_count,
        )
        contradictions = detect_runtime_contradictions(facts)
        blockers = []
        warnings = []
        for c in contradictions:
            if c.severity in (ENTRY_BLOCKING, CRITICAL):
                blockers.append(str(c))
            else:
                warnings.append(str(c))
        return RuntimeContradictionFacts(
            blocking_contradictions=blockers,
            warning_contradictions=warnings,
        )
    except Exception:
        return RuntimeContradictionFacts()


def _contradictions_from_collected_facts(safety: PaperSafetyFacts) -> RuntimeContradictionFacts:
    blocking: list[str] = []
    if safety.trading_mode == "PAPER" and safety.LIVE_NOT_ALLOWED is False:
        blocking.append("LIVE_NOT_ALLOWED_FALSE:CRITICAL:paper mode safety flag is false")
    if safety.live_order_enabled:
        blocking.append("LIVE_ORDER_ENABLED_TRUE:CRITICAL:live order flag is enabled")
    if safety.allow_live_trading:
        blocking.append("ALLOW_LIVE_TRADING_TRUE:CRITICAL:allow live trading is enabled")
    if safety.real_broker_order_path_called:
        blocking.append("REAL_BROKER_ORDER_PATH_CALLED_TRUE:CRITICAL:real broker order path was called")
    if safety.credentials_printed:
        blocking.append("CREDENTIALS_PRINTED_TRUE:CRITICAL:credential print flag is true")
    return RuntimeContradictionFacts(blocking_contradictions=blocking, warning_contradictions=[])


# ---------------------------------------------------------------------------
# Canonical verdict logic
# ---------------------------------------------------------------------------
def _partial_provider_authority(graph: RuntimeTruthGraph) -> dict[str, Any]:
    from app.provider_readiness import provider_partial_entry_authority

    provider = graph.provider
    final30 = graph.final30
    report = {
        "provider_readiness_state": provider.provider_readiness_state,
        "provider_status": provider.provider_status,
        "provider_error_summary": provider.provider_blocker_class,
        "cooldown_active": provider.cooldown_active,
        "market_data_router": provider.market_data_router,
    }
    return provider_partial_entry_authority(
        report,
        final30_authority={
            "lock_status": final30.lock_status,
            "trading_date": final30.trading_date,
            "freshness_class": final30.freshness_class,
            "final30_trade_data_status": final30.trade_data_status,
            "trade_data_ready_count": final30.trade_data_ready_count,
            "min_trade_ready_final30": final30.min_trade_ready_final30,
            "exact_blocker": final30.blocker,
            "bad_symbols": final30.bad_symbols,
            "market_data_router": final30.__dict__.get("market_data_router", {}),
        },
        safety={
            "trading_mode": graph.safety.trading_mode,
            "live_not_allowed": graph.safety.LIVE_NOT_ALLOWED,
            "live_order_enabled": graph.safety.live_order_enabled,
            "allow_live_trading": graph.safety.allow_live_trading,
        },
        runtime_blockers=list(graph.risk.safety_blockers or []),
    )


def _provider_has_hard_failure(provider: ProviderFacts) -> bool:
    text = " ".join(
        [
            str(provider.provider_readiness_state or ""),
            str(provider.provider_blocker_class or ""),
            *[str(item) for item in (provider.market_data_router.get("external_blockers") or [])],
        ]
    ).upper()
    return any(
        token in text
        for token in (
            "AUTH",
            "UNAUTHORIZED",
            "TRANSPORT",
            "CONNECTION",
            "NETWORK",
            "PIPELINE_FAILURE",
            "PROVIDER_UNUSABLE",
            "RATE_LIMIT",
            "COOLDOWN",
        )
    )


def _compute_verdict(graph: RuntimeTruthGraph) -> tuple[str, str]:
    # 1. Safety flags unsafe -> blocked before any operational state can mask them.
    safety = graph.safety
    if safety.LIVE_NOT_ALLOWED is False or safety.live_order_enabled or safety.allow_live_trading:
        reasons = []
        if safety.LIVE_NOT_ALLOWED is False:
            reasons.append("LIVE_NOT_ALLOWED_FALSE")
        if safety.live_order_enabled:
            reasons.append("LIVE_ORDER_ENABLED")
        if safety.allow_live_trading:
            reasons.append("ALLOW_LIVE_TRADING")
        return BLOCKED_RUNTIME_CONTRADICTION, "unsafe_live_flags:" + ",".join(reasons)
    if safety.real_broker_order_path_called or safety.credentials_printed:
        return BLOCKED_RUNTIME_CONTRADICTION, "unsafe_runtime_flags"

    # 2. Runtime contradictions blocking -> blocked.
    if graph.contradictions.blocking_contradictions:
        return BLOCKED_RUNTIME_CONTRADICTION, ";".join(graph.contradictions.blocking_contradictions[:3])

    provider = graph.provider
    final30 = graph.final30
    final30_status = str(final30.trade_data_status or "").upper()
    final30_blocker = str(final30.blocker or "").upper()
    final30_data_insufficient = bool(
        final30.lock_status == "LOCKED"
        and (
            final30_blocker in (
                "FINAL30_TRADE_DATA_INSUFFICIENT",
                "NO_DATA_READY_CANDIDATES",
            )
            or final30_status in {
                "FINAL30_NOT_TRADE_READY",
                "FINAL30_DATA_PARTIAL",
            }
            or (
                bool(final30.trade_data_status)
                and final30.trade_data_ready_count < final30.min_trade_ready_final30
            )
        )
    )

    # 3. Closed session -> no new entries, after safety blockers and runtime
    # contradictions are checked. Post-close stale provider/Final30 evidence is
    # historical context, not an actionable startup repair.
    if graph.eod.session_closed_clean:
        return CLOSED_SESSION_NO_NEW_ENTRIES, "session_closed_clean"

    # 4. Provider auth failed -> blocked before data repair. A non-auth
    # provider failure caused by stale Final30 LTP stays on the Final30 path so
    # the bounded quote refresh can run.
    if provider.provider_readiness_state == "PROVIDER_AUTH_FAILED":
        return BLOCKED_PROVIDER_FAILED, f"provider_state={provider.provider_readiness_state}"
    if provider.provider_readiness_state == "PROVIDER_FAILED" and not final30_data_insufficient:
        return BLOCKED_PROVIDER_FAILED, f"provider_state={provider.provider_readiness_state}"
    if _provider_has_hard_failure(provider):
        return BLOCKED_PROVIDER_FAILED, f"provider_hard_failure={provider.provider_blocker_class or provider.provider_readiness_state}"

    # 5. Final30 trade data insufficient -> blocked.
    if final30.lock_status == "LOCKED":
        if final30_blocker in (
            "FINAL30_TRADE_DATA_INSUFFICIENT",
            "NO_DATA_READY_CANDIDATES",
        ) or final30_status in {
            "FINAL30_NOT_TRADE_READY",
            "FINAL30_DATA_PARTIAL",
        }:
            return BLOCKED_FINAL30_TRADE_DATA_INSUFFICIENT, (
                f"final30_status={final30_status or 'unknown'};final30_blocker={final30_blocker or 'unknown'}"
            )
        if final30.trade_data_status and final30.trade_data_ready_count < final30.min_trade_ready_final30:
            return BLOCKED_FINAL30_TRADE_DATA_INSUFFICIENT, (
                f"trade_data_ready_count={final30.trade_data_ready_count}/{final30.min_trade_ready_final30}"
            )
        if (
            final30.trade_data_ready_count < final30.min_trade_ready_final30
            and (final30.missing_candle_count > 0 or final30.stale_candle_count > 0)
        ):
            return BLOCKED_FINAL30_TRADE_DATA_INSUFFICIENT, (
                f"final30_candle_coverage_partial:missing={final30.missing_candle_count};stale={final30.stale_candle_count}"
            )

    # 6. Fast monitor stale with open positions -> blocked
    monitor = graph.monitor
    if monitor.open_positions_count > 0 and monitor.monitor_blocking_new_entries:
        return BLOCKED_FAST_MONITOR_STALE, str(monitor.monitor_block_reason or "FAST_MONITOR_STALE")

    # 7. Provider not ready with no open positions -> yellow
    partial_authority = _partial_provider_authority(graph)
    if partial_authority.get("non_blocking"):
        warning = str(partial_authority.get("warning") or "")
        if warning and warning not in provider.degraded_warnings:
            provider.degraded_warnings.append(warning)
        provider.partial_entry_authority = partial_authority
    if (
        not partial_authority.get("non_blocking")
        and not provider.provider_readiness_state.startswith("PROVIDER_READY")
        and provider.provider_readiness_state != "CORE_DATA_READY"
    ):
        if monitor.open_positions_count == 0:
            return YELLOW_NO_VALID_SETUP, f"provider={provider.provider_readiness_state}"
        return YELLOW_NO_VALID_SETUP, f"provider_not_ready_positions_open={provider.provider_readiness_state}"
    if (
        provider.candle_missing_count > 0 or provider.candle_stale_count > 0
    ) and (
        final30.lock_status != "LOCKED"
        or final30.trade_data_ready_count < final30.min_trade_ready_final30
    ):
        return YELLOW_NO_VALID_SETUP, (
            f"provider_candle_coverage_partial:missing={provider.candle_missing_count};stale={provider.candle_stale_count}"
        )

    # 8. Final30 not locked -> yellow
    if final30.lock_status != "LOCKED":
        return YELLOW_NO_VALID_SETUP, f"final30_lock_status={final30.lock_status}"

    # 9. Paper entry gate blocks -> yellow
    if graph.risk.paper_entry_allowed is False:
        blockers = graph.risk.safety_blockers or []
        return YELLOW_NO_VALID_SETUP, f"paper_entry_blocked:{';'.join(blockers[:3])}" if blockers else "paper_entry_blocked"

    # 10. All checks pass -> green
    return GREEN_READY_PAPER_ENTRY_ALLOWED, "all_gates_pass"


# ---------------------------------------------------------------------------
# Main entry point -- collect everything into a single truth graph
# ---------------------------------------------------------------------------
def collect_truth_graph(cfg: Any | None = None) -> RuntimeTruthGraph:
    if cfg is None:
        try:
            cfg = load_config()
        except Exception:
            cfg = None

    safety = _collect_paper_safety(cfg)
    provider = _collect_provider_facts(cfg)
    final30 = _collect_final30_facts(cfg)
    session = _collect_session_facts()
    strategy = _collect_strategy_agent_facts()
    monitor = _collect_position_monitor_facts()
    eod = _collect_eod_facts(cfg)
    risk = _risk_from_collected_facts(safety, provider, final30, session, monitor, eod)
    contradictions = _contradictions_from_collected_facts(safety)

    graph = RuntimeTruthGraph(
        safety=safety,
        provider=provider,
        final30=final30,
        session=session,
        strategy=strategy,
        risk=risk,
        monitor=monitor,
        eod=eod,
        contradictions=contradictions,
    )

    verdict, reason = _compute_verdict(graph)
    graph.verdict = verdict
    graph.verdict_reason = reason
    return graph


# ---------------------------------------------------------------------------
# Serialize to dict (deterministic, JSON-safe)
# ---------------------------------------------------------------------------
def truth_graph_to_dict(graph: RuntimeTruthGraph) -> dict[str, Any]:
    return {
        "verdict": graph.verdict,
        "verdict_reason": graph.verdict_reason,
        "safety": {
            "trading_mode": graph.safety.trading_mode,
            "LIVE_NOT_ALLOWED": graph.safety.LIVE_NOT_ALLOWED,
            "live_order_enabled": graph.safety.live_order_enabled,
            "allow_live_trading": graph.safety.allow_live_trading,
            "real_broker_order_path_called": graph.safety.real_broker_order_path_called,
            "credentials_printed": graph.safety.credentials_printed,
        },
        "provider": {
            "provider_status": graph.provider.provider_status,
            "provider_readiness_state": graph.provider.provider_readiness_state,
            "ltp_count": graph.provider.ltp_count,
            "ltp_missing_count": graph.provider.ltp_missing_count,
            "candle_count": graph.provider.candle_count,
            "candle_missing_count": graph.provider.candle_missing_count,
            "candle_stale_count": graph.provider.candle_stale_count,
            "cooldown_active": graph.provider.cooldown_active,
            "cooldown_until": graph.provider.cooldown_until,
            "provider_blocker_class": graph.provider.provider_blocker_class,
            "market_data_router": graph.provider.market_data_router,
            "provider_intelligence_summary": graph.provider.provider_intelligence_summary,
            "degraded_warnings": graph.provider.degraded_warnings,
            "partial_entry_authority": graph.provider.partial_entry_authority,
        },
        "final30": {
            "lock_status": graph.final30.lock_status,
            "count": graph.final30.count,
            "source": graph.final30.source,
            "health": graph.final30.health,
            "symbols": graph.final30.symbols,
            "trading_date": graph.final30.trading_date,
            "data_updated_at": graph.final30.data_updated_at,
            "data_age_seconds": graph.final30.data_age_seconds,
            "source_mode": graph.final30.source_mode,
            "freshness_class": graph.final30.freshness_class,
            "current_vs_historical": graph.final30.current_vs_historical,
            "can_block_today": graph.final30.can_block_today,
            "can_greenlight_today": graph.final30.can_greenlight_today,
            "stale_reason": graph.final30.stale_reason,
            "trade_data_status": graph.final30.trade_data_status,
            "trade_data_ready_count": graph.final30.trade_data_ready_count,
            "min_trade_ready_final30": graph.final30.min_trade_ready_final30,
            "missing_ltp_count": graph.final30.missing_ltp_count,
            "stale_ltp_count": graph.final30.stale_ltp_count,
            "missing_candle_count": graph.final30.missing_candle_count,
            "stale_candle_count": graph.final30.stale_candle_count,
            "next_data_action": graph.final30.next_data_action,
            "blocker": graph.final30.blocker,
            "bad_symbols": graph.final30.bad_symbols,
        },
        "session": {
            "tmux_session_state": graph.session.tmux_session_state,
            "pid": graph.session.pid,
            "duplicate_session_detected": graph.session.duplicate_session_detected,
            "latest_cycle": graph.session.latest_cycle,
            "current_status": graph.session.current_status,
            "state_trading_date": graph.session.state_trading_date,
            "state_updated_at": graph.session.state_updated_at,
            "state_age_seconds": graph.session.state_age_seconds,
            "source_mode": graph.session.source_mode,
            "freshness_class": graph.session.freshness_class,
            "stale_state_policy": graph.session.stale_state_policy,
            "stale_reason": graph.session.stale_reason,
            "can_block_today": graph.session.can_block_today,
            "can_greenlight_today": graph.session.can_greenlight_today,
            "current_vs_historical": graph.session.current_vs_historical,
            "process_active_now": graph.session.process_active_now,
        },
        "strategy": {
            "strategy_status": graph.strategy.strategy_status,
            "agent_status": graph.strategy.agent_status,
            "final_decision": graph.strategy.final_decision,
            "no_trade_reason": graph.strategy.no_trade_reason,
            "candidate_id": graph.strategy.candidate_id,
            "candidate_symbol": graph.strategy.candidate_symbol,
            "source_mode": graph.strategy.source_mode,
            "freshness_class": graph.strategy.freshness_class,
            "current_vs_historical": graph.strategy.current_vs_historical,
            "stale_reason": graph.strategy.stale_reason,
        },
        "risk_paper_entry": {
            "paper_entry_allowed": graph.risk.paper_entry_allowed,
            "safety_blockers": graph.risk.safety_blockers,
            "runtime_contradictions": graph.risk.runtime_contradictions,
        },
        "position_monitor": {
            "open_positions_count": graph.monitor.open_positions_count,
            "fast_monitor_status": graph.monitor.fast_monitor_status,
            "fast_monitor_heartbeat_age_seconds": graph.monitor.fast_monitor_heartbeat_age_seconds,
            "loop_interval_seconds": graph.monitor.loop_interval_seconds,
            "monitor_blocking_new_entries": graph.monitor.monitor_blocking_new_entries,
            "monitor_block_reason": graph.monitor.monitor_block_reason,
            "open_position_protection_status": graph.monitor.open_position_protection_status,
            "stale_monitor_fail_safe_action": graph.monitor.stale_monitor_fail_safe_action,
            "stale_monitor_squareoff_selected": graph.monitor.stale_monitor_squareoff_selected,
            "duplicate_exit_attempts": graph.monitor.duplicate_exit_attempts,
        },
        "eod": {
            "no_new_entries_after": graph.eod.no_new_entries_after,
            "force_exit_after": graph.eod.force_exit_after,
            "eod_force_close_status": graph.eod.eod_force_close_status,
            "closed_positions_count": graph.eod.closed_positions_count,
            "session_closed_clean": graph.eod.session_closed_clean,
            "close_authority": graph.eod.close_authority,
            "zero_position_evidence": graph.eod.zero_position_evidence,
        },
        "contradictions": {
            "blocking": graph.contradictions.blocking_contradictions,
            "warnings": graph.contradictions.warning_contradictions,
        },
    }
