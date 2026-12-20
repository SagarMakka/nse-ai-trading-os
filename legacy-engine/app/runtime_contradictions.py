from __future__ import annotations

from dataclasses import dataclass
from typing import Any

OK = "OK"
INFO = "INFO"
WARNING = "WARNING"
ENTRY_BLOCKING = "ENTRY_BLOCKING"
CRITICAL = "CRITICAL"


@dataclass
class RuntimeContradiction:
    code: str
    severity: str
    message: str
    source_a: str
    source_b: str
    detail: str | None = None

    def __str__(self) -> str:
        return f"{self.code}:{self.severity}:{self.message}"

    def __eq__(self, other: object) -> bool:
        if isinstance(other, str):
            return self.code == other
        if isinstance(other, RuntimeContradiction):
            return self.code == other.code
        return NotImplemented

    def __hash__(self) -> int:
        return hash(self.code)


@dataclass
class RuntimeFactSet:
    provider_readiness_state: str | None = None
    provider_trading_ready: bool | None = None
    provider_validation_usable: bool | None = None
    final30_lock_status: str | None = None
    final30_count: int | None = None
    final30_symbols: list[str] | None = None
    canonical_session_active: bool | None = None
    legacy_sessions_detected: list[str] | None = None
    duplicate_session_blocked: bool | None = None
    paper_session_status: str | None = None
    live_not_allowed: bool | None = None
    live_order_enabled: bool | None = None
    allow_live_trading: bool | None = None
    real_broker_order_path_called: bool | None = None
    credentials_printed: bool | None = None
    auto_approval_policy: str | None = None
    can_place_paper_order: bool | None = None
    open_positions_count: int | None = None
    day_state: str | None = None
    schema_blockers: list[str] | None = None
    fast_monitor_alive: bool | None = None
    fast_monitor_blocking_entries: bool | None = None
    market_open: bool | None = None
    eod_squareoff_enabled: bool | None = None
    stale_open_positions_count: int | None = None
    sl_breach_active: bool | None = None
    war_room_health_status: str | None = None
    validation_status: str | None = None
    new_entries_blocked: bool | None = None
    new_entries_block_reasons: list[str] | None = None
    exact_blocker: str | None = None
    transaction_blocker: str | None = None
    fresh_ltp_count: int | None = None
    fresh_candle_count: int | None = None
    fast_monitor_status: str | None = None
    market_status: str | None = None
    actual_open_positions_count: int | None = None
    final30_health: str | None = None
    final30_trade_data_status: str | None = None
    trade_data_ready_count: int | None = None
    missing_candle_count: int | None = None
    stale_candle_count: int | None = None


CLOSED_OR_NO_NEW_ENTRY_DAY_STATES = {
    "SESSION_CLOSED_CLEAN",
    "EOD_NO_NEW_ENTRIES",
    "EOD_FORCE_SQUAREOFF",
}
CLOSED_SESSION_STATUSES = {
    "PAPER_SESSION_STOPPED_OPERATOR",
    "PAPER_SESSION_STOPPED_MARKET_CLOSED",
    "PAPER_SESSION_EOD_RECONCILED",
    "EOD_RECONCILED_OK",
}
CLOSED_MARKET_STATUSES = {
    "OUTSIDE_SESSION",
    "SESSION_CLOSED",
    "CLOSED",
    "MARKET_CLOSED",
    "POST_MARKET",
}


def _auto_approval_entry_risk_possible(facts: RuntimeFactSet) -> bool:
    """Return false for closed/no-new-entry states where approval cannot create entry risk."""
    if str(facts.auto_approval_policy or "").upper() == "SUSPENDED_CLOSED_SESSION":
        return False
    if str(facts.day_state or "").upper() in CLOSED_OR_NO_NEW_ENTRY_DAY_STATES:
        return False
    if str(facts.paper_session_status or "").upper() in CLOSED_SESSION_STATUSES:
        return False
    if facts.market_open is False:
        return False
    if str(facts.market_status or "").upper() in CLOSED_MARKET_STATUSES:
        return False
    return True


def _get(report: dict[str, Any] | None, *keys: str, default: Any = None) -> Any:
    if report is None:
        return default
    current: Any = report
    for key in keys:
        if isinstance(current, dict):
            current = current.get(key)
        else:
            return default
    return current if current is not None else default


def _session_facts(report: dict[str, Any]) -> RuntimeFactSet:
    session = report.get("session") if isinstance(report.get("session"), dict) else {}
    return RuntimeFactSet(
        canonical_session_active=session.get("canonical_paper_session_active"),
        legacy_sessions_detected=session.get("legacy_sessions_detected") or [],
        duplicate_session_blocked=bool(session.get("duplicate_sessions_detected") or session.get("duplicate_session_blocked")),
        paper_session_status=session.get("paper_session_status"),
        open_positions_count=report.get("open_positions_count"),
        day_state=str(report.get("day_state") or ""),
    )


def _report_facts(report: dict[str, Any]) -> RuntimeFactSet:
    final30 = _get(report, "final30") or {}
    tmux = _get(report, "tmux") or {}
    live = _get(report, "live_flags") or {}
    monitor = _get(report, "fast_monitor") or {}
    adaptive = _get(report, "adaptive_universe") or {}
    exact_blocker = (
        _get(report, "exact_blocker")
        or adaptive.get("exact_blocker")
        or final30.get("exact_blocker")
    )
    transaction_blocker = (
        _get(report, "paper_transaction_blocker")
        or _get(report, "state", "paper_transaction_blocker")
        or _get(report, "transaction_blocker")
    )
    return RuntimeFactSet(
        provider_readiness_state=_get(report, "provider_readiness_state"),
        provider_trading_ready=_get(report, "provider_trading_ready"),
        provider_validation_usable=_get(report, "provider_validation_usable"),
        final30_lock_status=final30.get("final_30_lock_status"),
        final30_count=final30.get("final_30_count"),
        final30_symbols=final30.get("final_30_symbols"),
        final30_health=final30.get("final_30_health") or final30.get("health"),
        final30_trade_data_status=final30.get("final30_trade_data_status"),
        trade_data_ready_count=final30.get("trade_data_ready_count"),
        missing_candle_count=final30.get("missing_candle_count"),
        stale_candle_count=final30.get("stale_candle_count"),
        canonical_session_active=tmux.get("tmux_session_state") == "RUNNING",
        legacy_sessions_detected=tmux.get("legacy_tmux_sessions") or [],
        duplicate_session_blocked=bool(tmux.get("duplicate_session_blocked")),
        paper_session_status=_get(report, "paper_session_state"),
        live_not_allowed=live.get("LIVE_NOT_ALLOWED"),
        live_order_enabled=live.get("live_order_enabled"),
        allow_live_trading=live.get("allow_live_trading"),
        real_broker_order_path_called=live.get("real_broker_order_path_called"),
        credentials_printed=live.get("credentials_printed"),
        auto_approval_policy=_get(report, "paper_auto_approval_policy"),
        can_place_paper_order=_get(report, "can_place_paper_order"),
        open_positions_count=_get(report, "open_positions_count"),
        day_state=str(_get(report, "day_state") or _get(report, "adaptive_universe", "day_state") or ""),
        schema_blockers=(
            _get(report, "runtime_schema_blockers")
            or _get(report, "state", "runtime_schema_blockers")
            or _get(report, "preflight_trading_blockers")
            or []
        ),
        fast_monitor_alive=monitor.get("fast_monitor_alive"),
        fast_monitor_blocking_entries=monitor.get("monitor_blocking_new_entries"),
        fast_monitor_status=monitor.get("fast_monitor_status"),
        market_open=_get(report, "market_open"),
        market_status=_get(report, "market_status"),
        eod_squareoff_enabled=_get(report, "eod_squareoff_enabled"),
        stale_open_positions_count=_get(report, "stale_open_positions_count"),
        sl_breach_active=_get(report, "sl_breach_active"),
        war_room_health_status=_get(report, "war_room_health", "status"),
        validation_status=_get(report, "validation_status"),
        new_entries_blocked=_get(report, "new_entries_blocked"),
        new_entries_block_reasons=_get(report, "new_entries_block_reasons") or [],
        exact_blocker=exact_blocker,
        transaction_blocker=transaction_blocker,
        fresh_ltp_count=_get(report, "provider_fresh_ltp_count"),
        fresh_candle_count=_get(report, "provider_fresh_candle_count"),
        actual_open_positions_count=None,
    )


def collect_runtime_facts(
    report: dict[str, Any] | None = None,
    cfg: Any | None = None,
) -> RuntimeFactSet:
    if report is not None:
        if "session" in report:
            return _session_facts(report)
        if "provider_readiness_state" in report or "tmux" in report or "live_flags" in report:
            return _report_facts(report)
        return _session_facts({"session": report})

    from app import storage as _storage
    from app.state_guard import live_safety_flags
    from app.provider_readiness import provider_snapshot
    from app.final30_guard import final30_snapshot
    from app.paper_auto_approval_state import canonical_paper_auto_approval
    from app.paper_session_control import canonical_paper_session_active
    from app.runtime_guard import legacy_tmux_session_names
    from app.adaptive_universe import adaptive_status
    from app.position_monitor import fast_monitor_health
    from app.runtime_schema import runtime_schema_blockers
    from app.paper_broker import paper_transaction_status
    from app.exchange_calendar import calendar_status

    if cfg is None:
        from app.config import load_config
        try:
            cfg = load_config(reload_env=False)
        except TypeError:
            cfg = load_config()
    try:
        market = calendar_status(getattr(cfg, "dhan_exchange_segment", "NSE_EQ"))
    except Exception:
        market = {}
    final30 = final30_snapshot()
    provider_symbols = final30.get("final_30_symbols") if final30.get("final_30_lock_status") == "LOCKED" else None
    try:
        provider = provider_snapshot(cfg, symbols=provider_symbols)
    except TypeError:
        provider = provider_snapshot(cfg)
    if final30.get("final_30_lock_status") == "LOCKED" and final30.get("final_30_symbols"):
        try:
            from app.final30_hydration import final30_trade_data_preflight

            trade_data = final30_trade_data_preflight(final30.get("final_30_symbols"), cfg)
            final30 = {
                **final30,
                "final30_trade_data_status": trade_data.get("final30_trade_data_status"),
                "trade_data_ready_count": trade_data.get("trade_data_ready_count"),
                "missing_candle_count": trade_data.get("missing_candle_count"),
                "stale_candle_count": trade_data.get("stale_candle_count"),
                "exact_blocker": trade_data.get("exact_blocker"),
            }
        except Exception:
            pass
    adaptive = adaptive_status(cfg)
    monitor = fast_monitor_health()
    flags = live_safety_flags(cfg)
    legacy = legacy_tmux_session_names()
    txn = paper_transaction_status()
    paper_state = _storage.read_json("paper_session_state.json", {}) or {}
    day_state = str(adaptive.get("day_state") or paper_state.get("status") or "")
    open_positions = [p for p in (_storage.read_json("positions.json", []) or []) if isinstance(p, dict) and str(p.get("status", "")).upper() == "OPEN"]
    open_positions_count = len(open_positions)
    session_active = canonical_paper_session_active()
    auto_policy = canonical_paper_auto_approval(
        cfg,
        market_open=bool(market.get("market_open")) if market.get("market_open") is not None else None,
        session_active=session_active,
        session_status=paper_state.get("status"),
        open_positions_count=open_positions_count,
    )
    return RuntimeFactSet(
        provider_readiness_state=provider.get("provider_readiness_state"),
        provider_trading_ready=provider.get("tradable"),
        provider_validation_usable=provider.get("blocker") is None,
        final30_lock_status=final30.get("final_30_lock_status"),
        final30_count=final30.get("final_30_count"),
        final30_symbols=final30.get("final_30_symbols"),
        final30_health=final30.get("final_30_health") or final30.get("health"),
        canonical_session_active=session_active,
        legacy_sessions_detected=legacy,
        duplicate_session_blocked=bool(legacy and session_active),
        paper_session_status=paper_state.get("status"),
        live_not_allowed=flags.get("LIVE_NOT_ALLOWED"),
        live_order_enabled=flags.get("live_order_enabled"),
        allow_live_trading=flags.get("allow_live_trading"),
        real_broker_order_path_called=flags.get("real_broker_order_path_called"),
        credentials_printed=flags.get("credentials_printed"),
        auto_approval_policy=auto_policy.get("paper_auto_approval_policy"),
        can_place_paper_order=auto_policy.get("can_place_paper_order"),
        open_positions_count=open_positions_count,
        day_state=day_state,
        schema_blockers=runtime_schema_blockers(),
        fast_monitor_alive=monitor.get("fast_monitor_status") in {"FAST_MONITOR_READY", "NO_OPEN_POSITIONS"},
        fast_monitor_blocking_entries=bool(monitor.get("monitor_blocking_new_entries")),
        fast_monitor_status=monitor.get("fast_monitor_status"),
        market_open=bool(market.get("market_open")) if market.get("market_open") is not None else None,
        market_status=market.get("market_session_status") or market.get("calendar_status"),
        eod_squareoff_enabled=None,
        stale_open_positions_count=None,
        sl_breach_active=None,
        war_room_health_status=None,
        exact_blocker=final30.get("exact_blocker") or adaptive.get("exact_blocker"),
        transaction_blocker=txn.get("blocker"),
        fresh_ltp_count=provider.get("fresh_ltp_count"),
        fresh_candle_count=provider.get("fresh_candle_count"),
        actual_open_positions_count=open_positions_count,
        final30_trade_data_status=final30.get("final30_trade_data_status"),
        trade_data_ready_count=final30.get("trade_data_ready_count"),
        missing_candle_count=final30.get("missing_candle_count"),
        stale_candle_count=final30.get("stale_candle_count"),
    )


def detect_runtime_contradictions(facts: RuntimeFactSet) -> list[RuntimeContradiction]:
    contradictions: list[RuntimeContradiction] = []

    final30_status = str(facts.final30_lock_status or "").upper()
    final30_intentional_block_statuses = {
        "BLOCK_NEW_ORDERS",
        "FINAL30_BLOCK_NEW_ORDERS",
        "INSUFFICIENT_DISCOVERY_BLOCK_NEW_ORDERS",
    }
    if (
        facts.provider_trading_ready
        and final30_status not in ("LOCKED", "PARTIAL_FINAL_LOCK")
        and final30_status not in final30_intentional_block_statuses
    ):
        contradictions.append(RuntimeContradiction(
            code="CONTRADICTION_PROVIDER_READY_WITHOUT_FINAL30_LOCK",
            severity=ENTRY_BLOCKING,
            message="Provider is trading-ready but Final30 is not locked",
            source_a=f"provider_readiness_state={facts.provider_readiness_state}",
            source_b=f"final30_lock_status={facts.final30_lock_status}",
        ))

    final30_data_partial = facts.final30_lock_status == "LOCKED" and (
        facts.exact_blocker in {"NO_DATA_READY_CANDIDATES", "FINAL30_TRADE_DATA_INSUFFICIENT"}
        or facts.final30_trade_data_status in {"FINAL30_NOT_TRADE_READY", "FINAL30_DATA_PARTIAL"}
        or int(facts.missing_candle_count or 0) > 0
        or int(facts.stale_candle_count or 0) > 0
    )
    if final30_data_partial:
        contradictions.append(RuntimeContradiction(
            code="FINAL30_LOCKED_BUT_TRADE_DATA_PARTIAL",
            severity=WARNING,
            message="Final30 is locked but current-day trade data is partial",
            source_a=f"trade_data_ready_count={facts.trade_data_ready_count}",
            source_b=f"missing_candle_count={facts.missing_candle_count}, stale_candle_count={facts.stale_candle_count}",
            detail="next_safe_action=RUN_FINAL30_HYDRATION_OR_REPLACEMENT",
        ))

    if (
        facts.final30_lock_status == "LOCKED"
        and not final30_data_partial
        and facts.provider_readiness_state in ("PROVIDER_NOT_READY", "PROVIDER_FAILED", "PROVIDER_AUTH_FAILED")
    ):
        contradictions.append(RuntimeContradiction(
            code="CONTRADICTION_FINAL30_LOCKED_WITHOUT_PROVIDER",
            severity=WARNING,
            message="Final30 is locked but provider is not usable",
            source_a=f"final30_lock_status={facts.final30_lock_status}",
            source_b=f"provider_readiness_state={facts.provider_readiness_state}",
        ))

    if facts.final30_lock_status == "LOCKED" and facts.final30_count is not None and facts.final30_count < 0:
        contradictions.append(RuntimeContradiction(
            code="CONTRADICTION_FINAL30_LOCKED_WITH_EMPTY_SYMBOLS",
            severity=CRITICAL,
            message="Final30 is locked but has negative symbol count",
            source_a=f"final30_lock_status={facts.final30_lock_status}",
            source_b=f"final30_count={facts.final30_count}",
        ))

    if facts.final30_lock_status in ("LOCKED", "FINAL30_LOCKED") and facts.final30_count is not None and facts.final30_count == 0:
        contradictions.append(RuntimeContradiction(
            code="CONTRADICTION_FINAL30_LOCKED_WITH_ZERO_COUNT",
            severity=CRITICAL,
            message="Final30 is locked but symbol count is zero",
            source_a=f"final30_lock_status={facts.final30_lock_status}",
            source_b=f"final30_count={facts.final30_count}",
        ))

    if facts.paper_session_status in ("PAPER_SESSION_READY", "PAPER_SESSION_RUNNING", "PAPER_ORDER_READY") and not facts.canonical_session_active:
        contradictions.append(RuntimeContradiction(
            code="CONTRADICTION_SESSION_ACTIVE_WITHOUT_TMUX",
            severity=WARNING,
            message="Paper session status indicates active but tmux session is not running",
            source_a=f"paper_session_status={facts.paper_session_status}",
            source_b=f"canonical_session_active={facts.canonical_session_active}",
        ))

    if facts.legacy_sessions_detected and not facts.duplicate_session_blocked and facts.canonical_session_active:
        contradictions.append(RuntimeContradiction(
            code="CONTRADICTION_LEGACY_SESSION_WITH_CANONICAL",
            severity=WARNING,
            message="Legacy tmux sessions detected alongside active canonical session",
            source_a=f"legacy_sessions_detected={facts.legacy_sessions_detected}",
            source_b=f"canonical_session_active={facts.canonical_session_active}",
        ))

    if facts.open_positions_count == 0 and facts.day_state in ("POSITION_OPEN", "PAPER_ORDER_READY"):
        contradictions.append(RuntimeContradiction(
            code="CONTRADICTION_POSITIONS_OPEN_WITH_ZERO_COUNT",
            severity=WARNING,
            message="Day state indicates open positions but count is zero",
            source_a=f"day_state={facts.day_state}",
            source_b=f"open_positions_count={facts.open_positions_count}",
        ))

    if facts.can_place_paper_order and not facts.canonical_session_active and _auto_approval_entry_risk_possible(facts):
        contradictions.append(RuntimeContradiction(
            code="CONTRADICTION_AUTO_APPROVAL_RUNNING_WITHOUT_SESSION",
            severity=ENTRY_BLOCKING,
            message="Auto-approval allows paper orders but paper session is not running",
            source_a=f"can_place_paper_order={facts.can_place_paper_order}",
            source_b=f"canonical_session_active={facts.canonical_session_active}",
        ))

    if facts.auto_approval_policy not in (None, "STOPPED") and facts.live_not_allowed is False:
        contradictions.append(RuntimeContradiction(
            code="CONTRADICTION_AUTO_APPROVAL_SAFE_WITH_LIVE_FLAGS",
            severity=CRITICAL,
            message="Auto-approval policy is active but live safety flags are unsafe",
            source_a=f"auto_approval_policy={facts.auto_approval_policy}",
            source_b=f"live_not_allowed={facts.live_not_allowed}",
        ))

    if facts.schema_blockers and facts.canonical_session_active:
        contradictions.append(RuntimeContradiction(
            code="CONTRADICTION_SCHEMA_BLOCKERS_WITH_TMUX_ACTIVE",
            severity=WARNING,
            message="Schema blockers exist but tmux session is active",
            source_a=f"schema_blockers_count={len(facts.schema_blockers)}",
            source_b=f"canonical_session_active={facts.canonical_session_active}",
        ))

    _live_unsafe = (
        facts.live_not_allowed is False
        or facts.live_order_enabled is True
        or facts.allow_live_trading is True
    )

    if facts.validation_status == "PASS" and (
        (facts.schema_blockers and len(facts.schema_blockers) > 0)
        or facts.transaction_blocker is not None
        or facts.new_entries_block_reasons
        or facts.exact_blocker is not None
        or _live_unsafe
    ):
        contradictions.append(RuntimeContradiction(
            code="CONTRADICTION_VALIDATION_PASS_WITH_ENTRY_BLOCKERS",
            severity=CRITICAL,
            message="Validation status is PASS but entry-blocking signals exist",
            source_a=f"validation_status={facts.validation_status}",
            source_b=f"schema_blockers={len(facts.schema_blockers) if facts.schema_blockers else 0}, "
                     f"transaction_blocker={facts.transaction_blocker}, "
                     f"block_reasons={len(facts.new_entries_block_reasons) if facts.new_entries_block_reasons else 0}",
        ))

    if facts.schema_blockers and len(facts.schema_blockers) > 0 and facts.new_entries_blocked is False:
        contradictions.append(RuntimeContradiction(
            code="CONTRADICTION_SCHEMA_BLOCKER_BUT_ENTRIES_ALLOWED",
            severity=WARNING,
            message="Schema blockers exist but new entries are allowed",
            source_a=f"schema_blockers_count={len(facts.schema_blockers)}",
            source_b=f"new_entries_blocked={facts.new_entries_blocked}",
        ))

    if facts.transaction_blocker is not None and facts.new_entries_blocked is False:
        contradictions.append(RuntimeContradiction(
            code="CONTRADICTION_TRANSACTION_BLOCKER_BUT_ENTRIES_ALLOWED",
            severity=WARNING,
            message="Transaction blocker exists but new entries are allowed",
            source_a=f"transaction_blocker={facts.transaction_blocker}",
            source_b=f"new_entries_blocked={facts.new_entries_blocked}",
        ))

    if facts.final30_health in ("OK", "HEALTHY", "LOCKED", "FINAL30_LOCKED", "GOOD") and facts.exact_blocker == "NO_VALIDATED_LOCK":
        contradictions.append(RuntimeContradiction(
            code="CONTRADICTION_FINAL30_OK_BUT_NO_VALIDATED_LOCK",
            severity=ENTRY_BLOCKING,
            message="Final30 health is OK but exact blocker is NO_VALIDATED_LOCK",
            source_a=f"final30_health={facts.final30_health}",
            source_b=f"exact_blocker={facts.exact_blocker}",
        ))

    if facts.provider_trading_ready and facts.provider_validation_usable is False:
        contradictions.append(RuntimeContradiction(
            code="CONTRADICTION_PROVIDER_READY_BUT_VALIDATION_UNUSABLE",
            severity=WARNING,
            message="Provider is trading-ready but validation-usable is false",
            source_a=f"provider_trading_ready={facts.provider_trading_ready}",
            source_b=f"provider_validation_usable={facts.provider_validation_usable}",
        ))

    if facts.provider_trading_ready and (
        (facts.fresh_ltp_count is not None and facts.fresh_ltp_count == 0)
        or (facts.fresh_candle_count is not None and facts.fresh_candle_count == 0)
    ):
        contradictions.append(RuntimeContradiction(
            code="CONTRADICTION_PROVIDER_READY_WITH_ZERO_FRESH_DATA",
            severity=WARNING,
            message="Provider is trading-ready but fresh LTP or candle count is zero",
            source_a=f"provider_trading_ready={facts.provider_trading_ready}",
            source_b=f"fresh_ltp_count={facts.fresh_ltp_count}, fresh_candle_count={facts.fresh_candle_count}",
        ))

    if (facts.market_open is False or facts.market_status in ("OUTSIDE_SESSION", "SESSION_CLOSED", "CLOSED")) and facts.new_entries_blocked is False:
        contradictions.append(RuntimeContradiction(
            code="CONTRADICTION_OUTSIDE_SESSION_BUT_ENTRIES_ALLOWED",
            severity=WARNING,
            message="Market is outside session hours but new entries are allowed",
            source_a=f"market_open={facts.market_open}, market_status={facts.market_status}",
            source_b=f"new_entries_blocked={facts.new_entries_blocked}",
        ))

    if facts.validation_status == "PASS" and facts.new_entries_blocked is True:
        contradictions.append(RuntimeContradiction(
            code="CONTRADICTION_VALIDATION_PASS_WITH_BLOCKED_ENTRIES",
            severity=WARNING,
            message="Validation status is PASS but new entries are blocked",
            source_a=f"validation_status={facts.validation_status}",
            source_b=f"new_entries_blocked={facts.new_entries_blocked}",
        ))

    if facts.new_entries_blocked is True and facts.exact_blocker in (None, "") and not facts.new_entries_block_reasons:
        contradictions.append(RuntimeContradiction(
            code="CONTRADICTION_EXACT_BLOCKER_NULL_BUT_BLOCKED",
            severity=WARNING,
            message="New entries are blocked but exact_blocker is null and no block reasons exist",
            source_a=f"new_entries_blocked={facts.new_entries_blocked}",
            source_b=f"exact_blocker={facts.exact_blocker}, block_reasons={facts.new_entries_block_reasons}",
        ))

    if facts.exact_blocker not in (None, "") and facts.new_entries_blocked is False:
        contradictions.append(RuntimeContradiction(
            code="CONTRADICTION_EXACT_BLOCKER_PRESENT_BUT_NOT_BLOCKED",
            severity=WARNING,
            message="Exact blocker is present but new entries are not blocked",
            source_a=f"exact_blocker={facts.exact_blocker}",
            source_b=f"new_entries_blocked={facts.new_entries_blocked}",
        ))

    if facts.fast_monitor_status == "NO_OPEN_POSITIONS" and (facts.open_positions_count or 0) > 0:
        contradictions.append(RuntimeContradiction(
            code="CONTRADICTION_FAST_MONITOR_NO_OPEN_BUT_OPEN_POSITIONS",
            severity=WARNING,
            message="Fast monitor says no open positions but open_positions_count is positive",
            source_a=f"fast_monitor_status={facts.fast_monitor_status}",
            source_b=f"open_positions_count={facts.open_positions_count}",
        ))

    if (facts.open_positions_count or 0) == 0 and (facts.actual_open_positions_count or 0) > 0:
        contradictions.append(RuntimeContradiction(
            code="CONTRADICTION_NO_OPEN_POSITIONS_BUT_POSITIONS_JSON_OPEN",
            severity=WARNING,
            message="Reported open position count is zero but positions.json has open records",
            source_a=f"open_positions_count={facts.open_positions_count}",
            source_b=f"actual_open_positions_count={facts.actual_open_positions_count}",
        ))

    if (facts.stale_open_positions_count or 0) > 0 and facts.new_entries_blocked is False:
        contradictions.append(RuntimeContradiction(
            code="CONTRADICTION_STALE_OPEN_POSITIONS_BUT_ENTRIES_ALLOWED",
            severity=ENTRY_BLOCKING,
            message="Stale open positions exist but new entries are allowed",
            source_a=f"stale_open_positions_count={facts.stale_open_positions_count}",
            source_b=f"new_entries_blocked={facts.new_entries_blocked}",
        ))

    if _live_unsafe and facts.new_entries_blocked is False:
        contradictions.append(RuntimeContradiction(
            code="CONTRADICTION_LIVE_FLAGS_UNSAFE_BUT_PAPER_READY",
            severity=CRITICAL,
            message="Live safety flags are unsafe but new entries are allowed",
            source_a=f"live_not_allowed={facts.live_not_allowed}, live_order_enabled={facts.live_order_enabled}, allow_live_trading={facts.allow_live_trading}",
            source_b=f"new_entries_blocked={facts.new_entries_blocked}",
        ))

    return contradictions


def runtime_contradiction_blockers(contradictions: list[RuntimeContradiction]) -> list[str]:
    return sorted({
        f"RUNTIME_CONTRADICTION:{c.code}"
        for c in contradictions
        if c.severity in (ENTRY_BLOCKING, CRITICAL)
    })


def runtime_contradiction_severity(value: RuntimeContradiction | str) -> str | None:
    """Return encoded severity without guessing from a contradiction code."""
    if isinstance(value, RuntimeContradiction):
        return value.severity
    parts = str(value).split(":", 2)
    if len(parts) >= 2 and parts[1] in {OK, INFO, WARNING, ENTRY_BLOCKING, CRITICAL}:
        return parts[1]
    return None


def runtime_contradiction_is_blocking(value: RuntimeContradiction | str) -> bool:
    """Unknown/legacy contradiction formats remain blocking (fail closed)."""
    severity = runtime_contradiction_severity(value)
    return severity not in {OK, INFO, WARNING}


def partition_runtime_contradictions(values: Any) -> tuple[list[str], list[str]]:
    rows = [str(value) for value in (values or []) if value]
    blockers = [value for value in rows if runtime_contradiction_is_blocking(value)]
    warnings = [value for value in rows if not runtime_contradiction_is_blocking(value)]
    return blockers, warnings


def runtime_contradiction_summary(contradictions: list[RuntimeContradiction]) -> dict[str, Any]:
    by_severity: dict[str, list[str]] = {}
    for c in contradictions:
        by_severity.setdefault(c.severity, []).append(c.code)
    return {
        "total": len(contradictions),
        "by_severity": {k: len(v) for k, v in by_severity.items()},
        "contradictions": [
            {"code": c.code, "severity": c.severity, "message": c.message}
            for c in contradictions
        ],
        "blocking": runtime_contradiction_blockers(contradictions),
    }
