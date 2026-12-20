from __future__ import annotations

import hashlib
import json
import os
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any
from zoneinfo import ZoneInfo

from app.stale_state_contract import CURRENT, evaluate_state_payload
from app.storage import read_json
from app.paper_auto_approval_state import STALE_AUTO_APPROVAL_NEUTRALIZER_COMMAND

IST = ZoneInfo("Asia/Kolkata")
SOURCE_OF_TRUTH = "app.startup_coordinator"
ZERODHA_DESKTOP_AUTH_BLOCKER = "RUN_ZERODHA_DAILY_AUTH_DESKTOP_APP"
ZERODHA_AUTH_REQUIRED_ACTION = f'{ZERODHA_DESKTOP_AUTH_BLOCKER}: Double-click "Zerodha Daily Auth"'


class StartupState(str, Enum):
    PRE_MARKET_SAFE = "PRE_MARKET_SAFE"
    PREMARKET_ARMED = "PREMARKET_ARMED"
    MARKET_OPEN_DETECTED = "MARKET_OPEN_DETECTED"
    PROVIDER_WARMING_UP = "PROVIDER_WARMING_UP"
    PROVIDER_READY = "PROVIDER_READY"
    FINAL30_DISCOVERY_REQUIRED = "FINAL30_DISCOVERY_REQUIRED"
    FINAL30_DISCOVERY_RUNNING = "FINAL30_DISCOVERY_RUNNING"
    FINAL30_LOCKED = "FINAL30_LOCKED"
    FINAL30_TRADE_DATA_REPAIR_REQUIRED = "FINAL30_TRADE_DATA_REPAIR_REQUIRED"
    FINAL30_TRADE_DATA_READY = "FINAL30_TRADE_DATA_READY"
    PAPER_SESSION_START_ALLOWED = "PAPER_SESSION_START_ALLOWED"
    READY_FOR_PAPER_RUNTIME = "READY_FOR_PAPER_RUNTIME"
    PAPER_SESSION_RUNNING = "PAPER_SESSION_RUNNING"
    SYSTEM_READY_NO_VALID_SETUP = "SYSTEM_READY_NO_VALID_SETUP"
    PAPER_ORDER_PLACED = "PAPER_ORDER_PLACED"
    POSITION_OPEN_MONITORED = "POSITION_OPEN_MONITORED"
    GENUINE_PAPER_TRADE_ACTIVE = "GENUINE_PAPER_TRADE_ACTIVE"
    NEW_ENTRIES_BLOCKED_POSITION_OPEN = "NEW_ENTRIES_BLOCKED_POSITION_OPEN"
    EOD_NO_NEW_ENTRIES = "EOD_NO_NEW_ENTRIES"
    EOD_FORCE_SQUAREOFF_REQUIRED = "EOD_FORCE_SQUAREOFF_REQUIRED"
    SESSION_CLOSED_CLEAN = "SESSION_CLOSED_CLEAN"
    TRUE_EXTERNAL_PROVIDER_BLOCKER = "TRUE_EXTERNAL_PROVIDER_BLOCKER"
    TRUE_BLOCKED_SAFETY = "TRUE_BLOCKED_SAFETY"


class RepairAction(str, Enum):
    NONE = "NONE"
    WAIT_FOR_MARKET_OPEN = "WAIT_FOR_MARKET_OPEN"
    RUN_PROVIDER_WARMUP = "RUN_PROVIDER_WARMUP"
    RUN_FINAL30_DISCOVERY = "RUN_FINAL30_DISCOVERY"
    RUN_FINAL30_LTP_REFRESH = "RUN_FINAL30_LTP_REFRESH"
    RUN_FINAL30_CANDLE_HYDRATION = "RUN_FINAL30_CANDLE_HYDRATION"
    RUN_FINAL30_TRADE_DATA_REBUILD = "RUN_FINAL30_TRADE_DATA_REBUILD"
    RUN_FINAL30_REPLACEMENT = "RUN_FINAL30_REPLACEMENT"
    REBUILD_VERIFIED_SNAPSHOT = "REBUILD_VERIFIED_SNAPSHOT"
    REFRESH_RUNTIME_TRUTH = "REFRESH_RUNTIME_TRUTH"
    START_PAPER_SESSION = "START_PAPER_SESSION"
    RESUME_PAPER_SESSION = "RESUME_PAPER_SESSION"
    BLOCK_NEW_ENTRIES_POSITION_OPEN = "BLOCK_NEW_ENTRIES_POSITION_OPEN"
    MONITOR_OPEN_POSITION = "MONITOR_OPEN_POSITION"
    RUN_EOD_SQUAREOFF = "RUN_EOD_SQUAREOFF"
    DO_NOT_START_SESSION_CLOSED = "DO_NOT_START_SESSION_CLOSED"
    REPORT_EXTERNAL_PROVIDER_BLOCKER = "REPORT_EXTERNAL_PROVIDER_BLOCKER"
    OPERATOR_REVIEW_REQUIRED = "OPERATOR_REVIEW_REQUIRED"


READY_PROVIDER_STATES = {"CORE_DATA_READY", "PROVIDER_READY", "PROVIDER_FRESH_ENOUGH"}
USABLE_PROVIDER_STATES = READY_PROVIDER_STATES | {"PROVIDER_PARTIAL_READY", "PROVIDER_PARTIAL_FRESH"}
AUTH_BLOCKERS = {"PROVIDER_AUTH_FAILED", "DHAN_TOKEN_UNAUTHORIZED", "AUTH_FAILED", "AUTH_FAILED_OR_IP_BLOCKED"}
RATE_BLOCKERS = {"PROVIDER_RATE_LIMITED", "RATE_LIMITED", "PROVIDER_COOLDOWN_ACTIVE"}
SESSION_RUNNING_STATES = {
    "PAPER_SESSION_READY",
    "PAPER_SESSION_RUNNING",
    "PAPER_SESSION_NO_VALID_SETUP",
    "PAPER_ORDER_READY",
    "PAPER_SESSION_ORDER_PLACED",
    "PAPER_SESSION_MONITORING_POSITION",
}
NO_SETUP_REASONS = {
    "NO_VALID_SETUP",
    "NO_ELIGIBLE_SYMBOLS",
    "CHANGE_PCT_BELOW_THRESHOLD",
    "LOW_CANDLE_VOLUME",
    "STALE_SIGNAL_TIMESTAMP",
}


@dataclass
class StartupEvidence:
    trading_date: str = ""
    market_phase: str = "UNKNOWN"
    market_open: bool = False
    trading_mode: str = "PAPER"
    live_not_allowed: bool = True
    live_order_enabled: bool = False
    allow_live_trading: bool = False
    real_broker_order_path_called: bool = False
    credentials_printed: bool = False
    provider_status: str = "UNKNOWN"
    provider_readiness_state: str = "UNKNOWN"
    provider_error_summary: str | None = None
    provider_cooldown_active: bool = False
    provider_next_retry_time: str | None = None
    fresh_ltp_count: int = 0
    missing_ltp_count: int = 0
    stale_ltp_count: int = 0
    fresh_candle_count: int = 0
    missing_candle_count: int = 0
    stale_candle_count: int = 0
    market_data_router: dict[str, Any] = field(default_factory=dict)
    provider_intelligence_summary: dict[str, Any] = field(default_factory=dict)
    data_provider: str = ""
    zerodha_market_data_enabled: bool = False
    zerodha_provider_role: str = "backup"
    zerodha_require_backup_ready: bool = False
    zerodha_auth_required: bool = False
    zerodha_auth_action: str = ""
    final30_lock_status: str = "UNKNOWN"
    final30_source_mode: str = "UNKNOWN"
    final30_freshness_class: str = "UNKNOWN_DATE"
    final30_current_vs_historical: str = "HISTORICAL_DIAGNOSTIC"
    final30_can_greenlight_today: bool = False
    final30_stale_reason: str | None = None
    final30_count: int = 0
    final30_symbols: list[str] = field(default_factory=list)
    verified_snapshot_status: str = "UNKNOWN"
    verified_snapshot_blocker: str | None = None
    trade_data_ready_count: int = 0
    threshold: int = 20
    trade_data_status: str | None = None
    trade_data_blocker: str | None = None
    paper_session_state: str = "UNKNOWN"
    paper_session_source_mode: str = "UNKNOWN"
    paper_session_freshness_class: str = "UNKNOWN_DATE"
    paper_session_current_vs_historical: str = "HISTORICAL_DIAGNOSTIC"
    paper_session_stale_reason: str | None = None
    paper_session_process_active_now: bool = False
    paper_auto_approval_state: str = "UNKNOWN"
    auto_approval_can_run_now: bool = False
    paper_lifecycle_status: str = "UNKNOWN"
    paper_lifecycle_blockers: list[str] = field(default_factory=list)
    paper_lifecycle_next_safe_action: str = "CHECK_PAPER_SESSION"
    monitor_state: str = "UNKNOWN"
    monitor_blocking_new_entries: bool = False
    open_positions: int = 0
    runtime_contradictions: list[str] = field(default_factory=list)
    external_blocker_evidence: dict[str, Any] = field(default_factory=dict)
    stale_state_evidence: list[str] = field(default_factory=list)
    command_source_timestamps: dict[str, str] = field(default_factory=dict)
    last_cycle_final_decision: str | None = None
    last_cycle_no_trade_reason: str | None = None
    strategy_signal_available: bool | None = None
    auto_healer_previous_result: str | None = None
    playbooks_attempted_today: int = 0
    market_open_supervisor_active: bool = False


@dataclass
class StartupDecision:
    state: StartupState
    allowed: bool = False
    paper_entry_allowed: bool = False
    paper_runtime_allowed: bool = False
    can_start_session: bool = False
    can_resume_session: bool = False
    can_run_auto_healer: bool = False
    must_not_start_reason: str | None = None
    primary_blocker: str | None = None
    blockers: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    next_action: str = RepairAction.NONE.value
    repair_action: RepairAction = RepairAction.NONE
    evidence_hash: str = ""
    stale_evidence_detected: bool = False
    source_of_truth: str = SOURCE_OF_TRUTH


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _today_ist(now: datetime | None = None) -> str:
    return (now or _now_utc()).astimezone(IST).date().isoformat()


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


def _dedupe_symbols(values: Any, limit: int = 30) -> list[str]:
    symbols: list[str] = []
    if not isinstance(values, list):
        return symbols
    for item in values:
        symbol = str(item.get("symbol") if isinstance(item, dict) else item or "").upper().strip()
        if symbol and symbol not in symbols:
            symbols.append(symbol)
        if len(symbols) >= limit:
            break
    return symbols


def startup_evidence_to_dict(evidence: StartupEvidence) -> dict[str, Any]:
    return asdict(evidence)


def _evidence_hash(evidence: StartupEvidence) -> str:
    data = startup_evidence_to_dict(evidence)
    data.pop("command_source_timestamps", None)
    payload = json.dumps(data, sort_keys=True, default=str, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def _state_file_timestamp(name: str) -> str | None:
    try:
        from app.storage import DATA

        path = DATA / name
        if path.exists():
            return datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc).isoformat()
    except Exception:
        return None
    return None


def _paper_safety_from_config(cfg: Any | None) -> dict[str, Any]:
    trading_mode = _upper(getattr(cfg, "trading_mode", "PAPER"), "PAPER")
    live_order_enabled = bool(getattr(cfg, "dhan_live_order_enabled", False))
    allow_live_trading = bool(getattr(cfg, "allow_live_trading", False))
    return {
        "trading_mode": trading_mode,
        "live_not_allowed": trading_mode == "PAPER" and not live_order_enabled and not allow_live_trading,
        "live_order_enabled": live_order_enabled,
        "allow_live_trading": allow_live_trading,
        "real_broker_order_path_called": False,
        "credentials_printed": False,
    }


def _open_paper_positions_count() -> int:
    positions = read_json("positions.json", []) or []
    if not isinstance(positions, list):
        return 0
    return sum(
        1
        for pos in positions
        if isinstance(pos, dict)
        and _upper(pos.get("mode", "PAPER"), "PAPER") == "PAPER"
        and _upper(pos.get("status")) == "OPEN"
    )


def collect_startup_evidence(
    *,
    now: datetime | None = None,
    cfg: Any | None = None,
) -> StartupEvidence:
    now = now or _now_utc()
    trading_date = _today_ist(now)
    if cfg is None:
        try:
            from app.config import load_config

            cfg = load_config()
        except Exception:
            cfg = None

    safety = _paper_safety_from_config(cfg)

    try:
        from app.exchange_calendar import calendar_status

        market = calendar_status(getattr(cfg, "dhan_exchange_segment", "NSE_EQ") if cfg is not None else "NSE_EQ", now=now)
    except TypeError:
        from app.exchange_calendar import calendar_status

        market = calendar_status(getattr(cfg, "dhan_exchange_segment", "NSE_EQ") if cfg is not None else "NSE_EQ")
    except Exception:
        market = {}
    market_open = bool(market.get("market_open"))
    market_phase = _upper(
        market.get("market_phase")
        or market.get("market_session_status")
        or market.get("calendar_status")
        or ("MARKET_OPEN" if market_open else "PRE_MARKET")
    )

    snapshot_dict: dict[str, Any] = {}
    try:
        from app.verified_final30_snapshot import build_verified_final30_snapshot, verified_snapshot_to_dict

        snapshot_dict = verified_snapshot_to_dict(build_verified_final30_snapshot(date=trading_date))
    except Exception as exc:
        snapshot_dict = {
            "snapshot_status": "SNAPSHOT_COLLECT_FAILED",
            "blocker": type(exc).__name__,
            "warnings": [str(exc)[:160]],
        }
    try:
        from app.final30_truth import (
            LOCKED as CANONICAL_FINAL30_LOCKED,
            reconcile_final30_truth,
            trade_data_view_from_truth,
        )

        truth = reconcile_final30_truth(cfg=cfg, repair=False, trading_date=trading_date)
        if isinstance(truth, dict) and truth.get("lock_status") == CANONICAL_FINAL30_LOCKED:
            trade_view = trade_data_view_from_truth(truth)
            provider_summary = snapshot_dict.get("provider_summary") if isinstance(snapshot_dict.get("provider_summary"), dict) else {}
            provider_summary = {
                **provider_summary,
                "market_data_router": trade_view.get("market_data_router") or {},
            }
            snapshot_dict.update(
                {
                    "trading_date": truth.get("trading_date"),
                    "final30_lock_status": truth.get("lock_status"),
                    "final30_count": truth.get("count"),
                    "final_30_symbols": truth.get("symbols") or [],
                    "symbols": truth.get("symbols") or [],
                    "snapshot_status": trade_view.get("final30_trade_data_status"),
                    "blocker": trade_view.get("exact_blocker"),
                    "trade_data_ready_count": truth.get("trade_data_ready_count"),
                    "min_trade_ready_final30": truth.get("min_trade_ready_final30"),
                    "ltp_ready_count": truth.get("trade_data_ready_count"),
                    "ltp_missing_count": truth.get("missing_ltp_count"),
                    "ltp_stale_count": truth.get("stale_ltp_count"),
                    "candle_ready_count": truth.get("router_ready_for_entry_count"),
                    "candle_missing_count": truth.get("missing_candle_count"),
                    "candle_stale_count": truth.get("stale_candle_count"),
                    "source_mode": truth.get("source_mode"),
                    "freshness_class": truth.get("freshness_class"),
                    "current_vs_historical": truth.get("current_vs_historical"),
                    "can_greenlight_today": truth.get("can_greenlight_entries"),
                    "stale_reason": truth.get("stale_reason"),
                    "provider_summary": provider_summary,
                }
            )
    except Exception:
        pass

    symbols = _dedupe_symbols(snapshot_dict.get("symbols") or snapshot_dict.get("final_30_symbols") or [])
    if not symbols:
        try:
            from app.verified_final30_snapshot import final_30_lock_status

            lock = final_30_lock_status(trading_date)
            symbols = _dedupe_symbols(lock.get("final_30_symbols") or lock.get("symbols") or [])
            if not snapshot_dict.get("final30_lock_status"):
                snapshot_dict["final30_lock_status"] = lock.get("final_30_lock_status")
            if not snapshot_dict.get("final30_count"):
                snapshot_dict["final30_count"] = lock.get("final_30_count")
        except Exception:
            pass

    try:
        from app.provider_readiness import provider_snapshot

        provider = provider_snapshot(cfg, symbols=symbols) if symbols else provider_snapshot(cfg)
    except Exception as exc:
        provider = {
            "provider_status": "PROVIDER_ERROR",
            "provider_readiness_state": "PROVIDER_FAILED",
            "provider_error_summary": str(exc)[:160],
        }

    paper_state = read_json("paper_session_state.json", {}) or {}
    if not isinstance(paper_state, dict):
        paper_state = {}
    paper_state_contract = evaluate_state_payload(
        paper_state,
        file_name="paper_session_state.json",
        max_current_age_seconds=150,
        can_block_if_current=True,
        can_greenlight_if_current=False,
        next_safe_action_current="CHECK_RUNTIME_PROCESS_EVIDENCE",
        next_safe_action_stale="IGNORE_HISTORICAL_SESSION_STATE",
    )
    auto = read_json("war_room_paper_auto_approval.json", {}) or {}
    if not isinstance(auto, dict):
        auto = {}
    healer = read_json("auto_healer_status.json", {}) or {}
    if not isinstance(healer, dict):
        healer = {}
    monitor = read_json("position_monitor_heartbeat.json", {}) or {}
    if not isinstance(monitor, dict):
        monitor = {}

    try:
        from app.paper_session_control import canonical_paper_session_active, market_open_supervisor_active

        session_active = canonical_paper_session_active()
        supervisor_active = market_open_supervisor_active()
    except Exception:
        session_active = bool(
            paper_state_contract.freshness_class == CURRENT
            and _upper(paper_state.get("status")) in SESSION_RUNNING_STATES
        )
        supervisor_active = False

    # A current-looking state file from an older lifecycle generation must not
    # prove that the current process is running.
    try:
        from app.runtime_lifecycle_coordinator import active_runtime_lease

        active_lease = active_runtime_lease()
        lease = active_lease.get("lease") if isinstance(active_lease.get("lease"), dict) else {}
        state_identity_matches = bool(
            session_active
            and str(paper_state.get("runtime_session_id") or "")
            and str(paper_state.get("runtime_session_id") or "") == str(lease.get("session_id") or "")
            and _as_int(paper_state.get("runtime_generation"), -1) == _as_int(lease.get("generation"), -2)
        )
        if session_active and not state_identity_matches:
            session_active = False
            paper_state_contract = evaluate_state_payload(
                {},
                file_name="paper_session_state.json",
                max_current_age_seconds=150,
                can_block_if_current=True,
                can_greenlight_if_current=False,
                next_safe_action_current="CHECK_RUNTIME_PROCESS_EVIDENCE",
                next_safe_action_stale="IGNORE_REPLACED_SESSION_STATE",
            )
    except Exception:
        pass

    from app.paper_session_control import canonical_paper_session_evidence

    paper_session_evidence = canonical_paper_session_evidence(
        paper_state,
        session_process_active=session_active,
        state_contract=paper_state_contract,
    )
    try:
        from app.paper_runtime_lifecycle import canonical_paper_runtime_lifecycle

        lifecycle = canonical_paper_runtime_lifecycle(
            cfg=cfg,
            paper_session_state=paper_state,
            auto_approval_state=auto,
            session_process_active=session_active,
            session_tmux_active=session_active,
            market_open=market_open,
            now=now,
        )
    except Exception:
        lifecycle = {}
    # R21.5: Final30 entry readiness has one last-read canonical authority.
    # Earlier collectors remain diagnostic inputs only.  The canonical
    # current-day truth overwrites lock/readiness/freshness fields before
    # StartupEvidence is created, so mixed snapshot generations cannot
    # manufacture READINESS_NOT_PROVEN.
    try:
        from app.final30_truth import reconcile_final30_truth as _r21_5_reconcile_final30_truth

        canonical_truth_for_startup = _r21_5_reconcile_final30_truth(
            cfg=cfg,
            repair=False,
            trading_date=trading_date,
        )
    except Exception:
        canonical_truth_for_startup = {}

    snapshot_dict = _canonical_startup_final30_view(
        snapshot_dict,
        canonical_truth_for_startup,
        expected_trading_date=trading_date,
    )

    final30_count = _as_int(snapshot_dict.get("final30_count") or snapshot_dict.get("final_30_count") or len(symbols))
    trade_ready = _as_int(snapshot_dict.get("trade_data_ready_count"))
    threshold = _as_int(snapshot_dict.get("min_trade_ready_final30") or snapshot_dict.get("min_trade_ready_threshold"), 20)
    provider_summary = snapshot_dict.get("provider_summary") if isinstance(snapshot_dict.get("provider_summary"), dict) else {}
    market_data_router = provider_summary.get("market_data_router") if isinstance(provider_summary.get("market_data_router"), dict) else {}
    provider_intelligence_summary = market_data_router.get("provider_intelligence_summary") if isinstance(market_data_router.get("provider_intelligence_summary"), dict) else {}
    fresh_ltp_count = _as_int(snapshot_dict.get("ltp_ready_count") if snapshot_dict.get("ltp_ready_count") is not None else provider.get("fresh_ltp_count"))
    missing_ltp_count = _as_int(snapshot_dict.get("ltp_missing_count") if snapshot_dict.get("ltp_missing_count") is not None else provider.get("missing_ltp_count"))
    stale_ltp_count = _as_int(snapshot_dict.get("ltp_stale_count") if snapshot_dict.get("ltp_stale_count") is not None else provider.get("stale_ltp_count"))
    fresh_candle_count = _as_int(snapshot_dict.get("candle_ready_count") if snapshot_dict.get("candle_ready_count") is not None else provider.get("fresh_candle_count"))
    missing_candle_count = _as_int(snapshot_dict.get("candle_missing_count") if snapshot_dict.get("candle_missing_count") is not None else provider.get("missing_candle_count") or provider.get("candle_missing_count"))
    stale_candle_count = _as_int(snapshot_dict.get("candle_stale_count") if snapshot_dict.get("candle_stale_count") is not None else provider.get("stale_candle_count"))
    router_disagreement = False
    if market_data_router:
        router_tuple = (
            _as_int(market_data_router.get("fresh_ltp_count"), fresh_ltp_count),
            _as_int(market_data_router.get("missing_ltp_count"), missing_ltp_count),
            _as_int(market_data_router.get("stale_ltp_count"), stale_ltp_count),
            _as_int(market_data_router.get("fresh_candle_count"), fresh_candle_count),
            _as_int(market_data_router.get("missing_candle_count"), missing_candle_count),
            _as_int(market_data_router.get("stale_candle_count"), stale_candle_count),
        )
        canonical_tuple = (
            fresh_ltp_count,
            missing_ltp_count,
            stale_ltp_count,
            fresh_candle_count,
            missing_candle_count,
            stale_candle_count,
        )
        provider_evidence_hash = str(
            provider.get("evidence_hash")
            or provider.get("snapshot_hash")
            or snapshot_dict.get("provider_evidence_hash")
            or ""
        )
        router_evidence_hash = str(
            market_data_router.get("evidence_hash")
            or market_data_router.get("snapshot_hash")
            or ""
        )
        # Different scopes/timestamps are diagnostic, not a contradiction.
        # Only equal immutable evidence may be compared as the same snapshot.
        router_disagreement = bool(
            provider_evidence_hash
            and router_evidence_hash
            and provider_evidence_hash == router_evidence_hash
            and router_tuple != canonical_tuple
        )

    final30_freshness = _upper(snapshot_dict.get("freshness_class"), "UNKNOWN_DATE")
    if final30_freshness != "CURRENT":
        snapshot_dict.setdefault("warnings", [])
        if isinstance(snapshot_dict["warnings"], list):
            snapshot_dict["warnings"].append(str(snapshot_dict.get("stale_reason") or "FINAL30_STALE_DIAGNOSTIC_ONLY"))
    if _upper(snapshot_dict.get("final30_lock_status")) != "LOCKED":
        trade_ready = 0

    paper_cycle_is_current = paper_state_contract.freshness_class == CURRENT
    last_cycle = paper_state.get("last_cycle") if isinstance(paper_state.get("last_cycle"), dict) and paper_cycle_is_current else {}

    zerodha_auth_required = _zerodha_auth_required_from_summary(provider_intelligence_summary)
    evidence = StartupEvidence(
        trading_date=trading_date,
        market_phase=market_phase,
        market_open=market_open,
        **safety,
        data_provider=_upper(getattr(cfg, "data_provider", "") if cfg is not None else ""),
        provider_status=_upper(provider.get("provider_status"), "UNKNOWN"),
        provider_readiness_state=_upper(provider.get("provider_readiness_state"), "UNKNOWN"),
        provider_error_summary=provider.get("provider_error_summary") or provider.get("provider_failure_reason"),
        provider_cooldown_active=bool(provider.get("cooldown_active")),
        provider_next_retry_time=provider.get("next_retry_time") or provider.get("cooldown_until"),
        fresh_ltp_count=fresh_ltp_count,
        missing_ltp_count=missing_ltp_count,
        stale_ltp_count=stale_ltp_count,
        fresh_candle_count=fresh_candle_count,
        missing_candle_count=missing_candle_count,
        stale_candle_count=stale_candle_count,
        market_data_router=market_data_router,
        provider_intelligence_summary=provider_intelligence_summary,
        zerodha_market_data_enabled=bool(getattr(cfg, "zerodha_market_data_enabled", False)) if cfg is not None else False,
        zerodha_provider_role=str(getattr(cfg, "zerodha_provider_role", "backup") if cfg is not None else "backup").lower(),
        zerodha_require_backup_ready=bool(
            getattr(cfg, "zerodha_require_backup_ready", False)
            if cfg is not None
            else str(os.getenv("ZERODHA_REQUIRE_BACKUP_READY", "false")).lower() in {"1", "true", "yes", "y", "on"}
        ),
        zerodha_auth_required=zerodha_auth_required,
        zerodha_auth_action=ZERODHA_DESKTOP_AUTH_BLOCKER if zerodha_auth_required else "",
        final30_lock_status=_upper(snapshot_dict.get("final30_lock_status"), "UNKNOWN"),
        final30_source_mode=str(snapshot_dict.get("source_mode") or "UNKNOWN"),
        final30_freshness_class=str(snapshot_dict.get("freshness_class") or "UNKNOWN_DATE"),
        final30_current_vs_historical=str(snapshot_dict.get("current_vs_historical") or "HISTORICAL_DIAGNOSTIC"),
        final30_can_greenlight_today=bool(snapshot_dict.get("can_greenlight_today")),
        final30_stale_reason=snapshot_dict.get("stale_reason"),
        final30_count=final30_count,
        final30_symbols=symbols,
        verified_snapshot_status=_upper(snapshot_dict.get("snapshot_status"), "UNKNOWN"),
        verified_snapshot_blocker=snapshot_dict.get("blocker"),
        trade_data_ready_count=trade_ready,
        threshold=threshold,
        trade_data_status=_upper(snapshot_dict.get("snapshot_status"), None) if snapshot_dict.get("snapshot_status") else None,
        trade_data_blocker=snapshot_dict.get("blocker"),
        **paper_session_evidence,
        paper_auto_approval_state=_upper(lifecycle.get("paper_auto_approval_state") or auto.get("paper_auto_approval") or auto.get("status"), "STOPPED"),
        auto_approval_can_run_now=bool(lifecycle.get("auto_approval_can_run_now")),
        paper_lifecycle_status=str(lifecycle.get("lifecycle_status") or "UNKNOWN"),
        paper_lifecycle_blockers=list(lifecycle.get("blockers") or []),
        paper_lifecycle_next_safe_action=str(lifecycle.get("next_safe_action") or "CHECK_PAPER_SESSION"),
        monitor_state=_upper(monitor.get("status") or monitor.get("fast_monitor_status"), "UNKNOWN"),
        monitor_blocking_new_entries=bool(monitor.get("monitor_blocking_new_entries")),
        open_positions=_open_paper_positions_count(),
        runtime_contradictions=[
            str(item)
            for item in (paper_state.get("runtime_contradictions") or healer.get("runtime_contradictions") or [])
            if item
        ] + (["PROVIDER_ROUTER_EVIDENCE_DISAGREEMENT"] if router_disagreement else []),
        external_blocker_evidence={
            "provider_status": provider.get("provider_status"),
            "provider_readiness_state": provider.get("provider_readiness_state"),
            "provider_error_summary": provider.get("provider_error_summary") or provider.get("provider_failure_reason"),
            "next_retry_time": provider.get("next_retry_time") or provider.get("cooldown_until"),
        },
        stale_state_evidence=list(snapshot_dict.get("warnings") or []),
        command_source_timestamps={
            name: ts
            for name, ts in {
                "final30": _state_file_timestamp("final_30_today.json"),
                "ltp_cache": _state_file_timestamp("dhan_ltp_cache.json"),
                "candle_cache": _state_file_timestamp("dhan_candle_cache.json"),
                "paper_session": _state_file_timestamp("paper_session_state.json"),
                "auto_healer": _state_file_timestamp("auto_healer_status.json"),
            }.items()
            if ts
        },
        last_cycle_final_decision=last_cycle.get("final_decision") if isinstance(last_cycle, dict) else None,
        last_cycle_no_trade_reason=last_cycle.get("no_trade_reason") if isinstance(last_cycle, dict) else None,
        strategy_signal_available=last_cycle.get("signal_available") if isinstance(last_cycle, dict) else None,
        auto_healer_previous_result=healer.get("last_heal_result"),
        playbooks_attempted_today=_as_int(healer.get("playbooks_attempted_today")),
        market_open_supervisor_active=supervisor_active,
    )
    return align_startup_evidence_with_canonical_final30(
        evidence,
        truth=canonical_truth_for_startup,
    )


def _decision(
    evidence: StartupEvidence,
    state: StartupState,
    *,
    allowed: bool = False,
    paper_entry_allowed: bool = False,
    paper_runtime_allowed: bool = False,
    can_start_session: bool = False,
    can_resume_session: bool = False,
    can_run_auto_healer: bool = False,
    must_not_start_reason: str | None = None,
    primary_blocker: str | None = None,
    blockers: list[str] | None = None,
    warnings: list[str] | None = None,
    repair_action: RepairAction = RepairAction.NONE,
    next_action: str | None = None,
) -> StartupDecision:
    blocker_list = list(dict.fromkeys([b for b in (blockers or ([primary_blocker] if primary_blocker else [])) if b]))
    stale = bool(evidence.stale_state_evidence)
    warning_list = list(warnings if warnings is not None else evidence.stale_state_evidence or [])
    if (
        _upper(evidence.provider_readiness_state) in {"PROVIDER_PARTIAL_READY", "PROVIDER_PARTIAL_FRESH"}
        and _trade_data_ready(evidence)
        and _hard_provider_blocker(evidence) is None
    ):
        warning_list.append("PROVIDER_PARTIAL_READY_FINAL30_THRESHOLD_SATISFIED")
    optional_zerodha = _optional_zerodha_auth_warning(evidence)
    if optional_zerodha:
        warning_list.append(optional_zerodha)
    return StartupDecision(
        state=state,
        allowed=allowed,
        paper_entry_allowed=paper_entry_allowed,
        paper_runtime_allowed=paper_runtime_allowed,
        can_start_session=can_start_session,
        can_resume_session=can_resume_session,
        can_run_auto_healer=can_run_auto_healer,
        must_not_start_reason=must_not_start_reason,
        primary_blocker=primary_blocker,
        blockers=blocker_list,
        warnings=list(dict.fromkeys(warning_list)),
        next_action=next_action or repair_action.value,
        repair_action=repair_action,
        evidence_hash=_evidence_hash(evidence),
        stale_evidence_detected=stale,
    )


def _safety_blockers(evidence: StartupEvidence) -> list[str]:
    blockers: list[str] = []
    if _upper(evidence.trading_mode, "PAPER") != "PAPER":
        blockers.append("TRADING_MODE_NOT_PAPER")
    if not evidence.live_not_allowed:
        blockers.append("LIVE_NOT_ALLOWED_FALSE")
    if evidence.live_order_enabled:
        blockers.append("LIVE_ORDER_ENABLED")
    if evidence.allow_live_trading:
        blockers.append("ALLOW_LIVE_TRADING")
    if evidence.real_broker_order_path_called:
        blockers.append("REAL_BROKER_ORDER_PATH_CALLED")
    if evidence.credentials_printed:
        blockers.append("CREDENTIALS_PRINTED")
    return blockers


def _hard_provider_blocker(evidence: StartupEvidence) -> str | None:
    state = _upper(evidence.provider_readiness_state)
    status = _upper(evidence.provider_status)
    summary = _upper(evidence.provider_error_summary)
    combined = " ".join([state, status, summary]).upper()
    if state in AUTH_BLOCKERS or status in AUTH_BLOCKERS or summary in AUTH_BLOCKERS or any(
        token in combined for token in ("UNAUTHORIZED", "AUTH_FAILED", "IP_BLOCK")
    ):
        return "TRUE_EXTERNAL_DHAN_AUTH_BLOCKER"
    if evidence.provider_cooldown_active or state in RATE_BLOCKERS or status in RATE_BLOCKERS:
        return "TRUE_EXTERNAL_DHAN_RATE_OR_COOLDOWN_BLOCKER"
    if summary in {"ENTITLEMENT_EMPTY", "DHAN_ENTITLEMENT_BLOCKED"}:
        return "TRUE_EXTERNAL_DHAN_ENTITLEMENT_BLOCKER"
    if any(
        token in combined
        for token in ("TRANSPORT", "CONNECTION", "NETWORK", "PIPELINE_FAILURE", "PROVIDER_UNUSABLE")
    ):
        return "TRUE_EXTERNAL_PROVIDER_BLOCKER"
    if state == "PROVIDER_FAILED" and status in {"PROVIDER_ERROR", "PARSER_ERROR"}:
        return "TRUE_EXTERNAL_PROVIDER_BLOCKER"
    return None


def _zerodha_auth_required_from_summary(summary: dict[str, Any] | None) -> bool:
    if not isinstance(summary, dict):
        return False
    text = " ".join(
        str(item)
        for item in [
            summary.get("provider_degraded_reason"),
            summary.get("recommended_operator_action"),
            summary.get("provider_intelligence_status"),
            *(summary.get("external_blockers") or []),
            *(summary.get("active_external_blockers") or []),
        ]
        if item
    ).upper()
    return bool("ZERODHA" in text and ("AUTH" in text or "TOKEN" in text))


def _zerodha_auth_current(evidence: StartupEvidence) -> bool:
    if evidence.zerodha_auth_required:
        return True
    if _zerodha_auth_required_from_summary(evidence.provider_intelligence_summary):
        return True
    router = evidence.market_data_router if isinstance(evidence.market_data_router, dict) else {}
    return _zerodha_auth_required_from_summary(router.get("provider_intelligence_summary"))


def _zerodha_required_by_policy(evidence: StartupEvidence) -> bool:
    role = str(evidence.zerodha_provider_role or "").lower()
    return bool(
        evidence.zerodha_require_backup_ready
        or role in {"primary", "required"}
        or str(evidence.data_provider or "").upper() == "ZERODHA"
    )


def _optional_zerodha_auth_warning(evidence: StartupEvidence) -> str | None:
    if not _zerodha_auth_current(evidence) or _zerodha_required_by_policy(evidence):
        return None
    return f"ZERODHA_AUTH_REQUIRED: next_action={ZERODHA_AUTH_REQUIRED_ACTION}"



def _canonical_startup_final30_view(
    snapshot_dict: dict[str, Any] | None,
    truth: dict[str, Any] | None,
    *,
    expected_trading_date: str | None = None,
) -> dict[str, Any]:
    """Normalize startup Final30 fields from canonical current-day truth.

    This is deliberately fail-closed.  Verified/legacy snapshots can add
    diagnostics, but they cannot independently greenlight PAPER entry.
    """
    import hashlib
    import json

    base = dict(snapshot_dict or {})
    data = dict(truth or {})

    expected_date = str(expected_trading_date or "")
    truth_date = str(
        data.get("trading_date")
        or data.get("final30_date")
        or data.get("date")
        or ""
    )

    lock_status = _upper(
        data.get("lock_status")
        or data.get("final30_lock_status")
        or data.get("final_30_lock_status")
        or "BLOCK_NEW_ORDERS"
    )

    symbols = [
        str(symbol).strip().upper()
        for symbol in (data.get("symbols") or data.get("final_30_symbols") or [])
        if str(symbol).strip()
    ]
    symbols = list(dict.fromkeys(symbols))

    count = _as_int(
        data.get("count")
        or data.get("final30_count")
        or data.get("final_30_count")
        or len(symbols)
    )

    ready_count = _as_int(data.get("trade_data_ready_count"))

    minimum = _as_int(
        data.get("min_trade_ready_final30")
        or data.get("min_trade_ready_threshold"),
        20,
    )
    minimum = max(1, minimum)

    freshness = _upper(data.get("freshness_class") or "UNKNOWN_DATE")

    raw_blocker = str(data.get("exact_blocker") or "").strip()
    blocker_upper = raw_blocker.upper()

    no_exact_blocker = blocker_upper in {"", "-", "NONE", "NULL"}

    date_current = bool(
        truth_date
        and (
            not expected_date
            or truth_date == expected_date
        )
    )

    exact30 = bool(
        lock_status == "LOCKED"
        and count == 30
        and len(symbols) == 30
    )

    canonical_ready = bool(
        date_current
        and exact30
        and freshness == "CURRENT"
        and ready_count >= minimum
        and bool(data.get("can_greenlight_entries"))
        and no_exact_blocker
    )

    if canonical_ready:
        effective_blocker = None
        trade_status = "FINAL30_TRADE_DATA_READY"
    else:
        if not data:
            effective_blocker = "CANONICAL_FINAL30_EVIDENCE_UNAVAILABLE"
        elif not date_current:
            effective_blocker = "FINAL30_NOT_CURRENT_DAY"
        elif lock_status != "LOCKED":
            effective_blocker = raw_blocker or "FINAL30_NOT_LOCKED"
        elif not exact30:
            effective_blocker = raw_blocker or "FINAL30_EXACT30_REQUIRED"
        elif freshness != "CURRENT":
            effective_blocker = raw_blocker or "FINAL30_NOT_CURRENT_DAY"
        elif not no_exact_blocker:
            effective_blocker = raw_blocker
        else:
            effective_blocker = "FINAL30_LOCKED_TRADE_DATA_PARTIAL"

        trade_status = (
            str(data.get("final30_trade_data_status") or "").upper()
            or "FINAL30_LOCKED_TRADE_DATA_PARTIAL"
        )
        if trade_status == "FINAL30_TRADE_DATA_READY":
            trade_status = "FINAL30_LOCKED_TRADE_DATA_PARTIAL"

    missing_ltp = _as_int(data.get("missing_ltp_count"))
    stale_ltp = _as_int(data.get("stale_ltp_count"))
    missing_candle = _as_int(data.get("missing_candle_count"))
    stale_candle = _as_int(data.get("stale_candle_count"))

    fresh_ltp = max(
        0,
        _as_int(
            data.get("fresh_ltp_count"),
            count - missing_ltp - stale_ltp,
        ),
    )
    fresh_candle = max(
        0,
        _as_int(
            data.get("fresh_candle_count"),
            count - missing_candle - stale_candle,
        ),
    )

    identity = {
        "trading_date": truth_date,
        "lock_status": lock_status,
        "count": count,
        "symbols": symbols,
        "freshness_class": freshness,
        "trade_data_ready_count": ready_count,
        "min_trade_ready_final30": minimum,
        "exact_blocker": effective_blocker,
        "canonical_generation": data.get("generation"),
        "canonical_state_hash": (
            data.get("state_hash")
            or data.get("membership_hash")
            or data.get("final30_membership_hash")
        ),
    }

    evidence_id = hashlib.sha256(
        json.dumps(
            identity,
            sort_keys=True,
            separators=(",", ":"),
            default=str,
        ).encode("utf-8")
    ).hexdigest()[:20]

    router = dict(
        base.get("market_data_router")
        if isinstance(base.get("market_data_router"), dict)
        else {}
    )
    router["canonical_final30_evidence_id"] = evidence_id
    router["canonical_final30_truth"] = {
        "trading_date": truth_date,
        "lock_status": lock_status,
        "count": count,
        "freshness_class": freshness,
        "trade_data_ready_count": ready_count,
        "min_trade_ready_final30": minimum,
        "exact_blocker": effective_blocker,
        "can_greenlight_entries": canonical_ready,
    }

    base.update(
        {
            "date": truth_date,
            "trading_date": truth_date,
            "final30_lock_status": lock_status,
            "final_30_lock_status": lock_status,
            "final30_count": count,
            "final_30_count": count,
            "symbols": symbols,
            "final_30_symbols": symbols,
            "freshness_class": freshness,
            "can_greenlight_today": canonical_ready,
            "can_greenlight_entries": canonical_ready,
            "snapshot_status": trade_status,
            "trade_data_status": trade_status,
            "final30_trade_data_status": trade_status,
            "trade_data_ready_count": ready_count,
            "min_trade_ready_final30": minimum,
            "min_trade_ready_threshold": minimum,
            "blocker": effective_blocker,
            "exact_blocker": effective_blocker,
            "ltp_ready_count": fresh_ltp,
            "fresh_ltp_count": fresh_ltp,
            "ltp_missing_count": missing_ltp,
            "missing_ltp_count": missing_ltp,
            "ltp_stale_count": stale_ltp,
            "stale_ltp_count": stale_ltp,
            "candle_ready_count": fresh_candle,
            "fresh_candle_count": fresh_candle,
            "candle_missing_count": missing_candle,
            "missing_candle_count": missing_candle,
            "candle_stale_count": stale_candle,
            "stale_candle_count": stale_candle,
            "canonical_final30_evidence_id": evidence_id,
            "market_data_router": router,
        }
    )

    return base


def align_startup_evidence_with_canonical_final30(
    evidence: StartupEvidence,
    *,
    truth: dict[str, Any] | None = None,
) -> StartupEvidence:
    """Return StartupEvidence aligned to the canonical Final30 authority."""
    from dataclasses import replace

    expected_date = str(getattr(evidence, "trading_date", "") or "")

    if truth is None:
        try:
            from app.final30_truth import reconcile_final30_truth

            truth = reconcile_final30_truth(
                repair=False,
                trading_date=expected_date or None,
            )
        except Exception:
            truth = {}

    current_router = (
        dict(evidence.market_data_router)
        if isinstance(getattr(evidence, "market_data_router", None), dict)
        else {}
    )

    seed = {
        "market_data_router": current_router,
    }

    view = _canonical_startup_final30_view(
        seed,
        truth,
        expected_trading_date=expected_date or None,
    )

    updates = {
        "final30_lock_status": view.get("final30_lock_status"),
        "final30_freshness_class": view.get("freshness_class"),
        "final30_can_greenlight_today": bool(
            view.get("can_greenlight_today")
        ),
        "final30_symbols": list(view.get("symbols") or []),
        "final30_count": _as_int(view.get("final30_count")),
        "trade_data_status": str(
            view.get("trade_data_status")
            or "FINAL30_LOCKED_TRADE_DATA_PARTIAL"
        ),
        "trade_data_ready_count": _as_int(
            view.get("trade_data_ready_count")
        ),
        "threshold": max(
            1,
            _as_int(view.get("min_trade_ready_final30"), 20),
        ),
        "trade_data_blocker": view.get("exact_blocker"),
        "fresh_ltp_count": _as_int(view.get("fresh_ltp_count")),
        "stale_ltp_count": _as_int(view.get("stale_ltp_count")),
        "missing_ltp_count": _as_int(view.get("missing_ltp_count")),
        "fresh_candle_count": _as_int(
            view.get("fresh_candle_count")
        ),
        "stale_candle_count": _as_int(
            view.get("stale_candle_count")
        ),
        "missing_candle_count": _as_int(
            view.get("missing_candle_count")
        ),
        "market_data_router": dict(
            view.get("market_data_router") or {}
        ),
    }

    fields = getattr(evidence, "__dataclass_fields__", {})
    safe_updates = {
        key: value
        for key, value in updates.items()
        if key in fields
    }

    return replace(evidence, **safe_updates)


def _final30_locked(evidence: StartupEvidence) -> bool:
    """Return true only for the canonical exact current Final30 membership."""
    return bool(
        evidence.final30_lock_status == "LOCKED"
        and evidence.final30_freshness_class == "CURRENT"
        and evidence.final30_count == 30
    )


def _trade_data_ready(evidence: StartupEvidence) -> bool:
    """Use direct Final30 trade-data authority, never a shadow greenlight flag."""
    blocker = _upper(evidence.trade_data_blocker)
    return bool(
        _final30_locked(evidence)
        and _upper(evidence.trade_data_status) == "FINAL30_TRADE_DATA_READY"
        and evidence.trade_data_ready_count >= max(1, evidence.threshold)
        and blocker in {"", "-", "NONE", "NULL"}
    )


def _router_next_action(evidence: StartupEvidence) -> str:
    router = evidence.market_data_router if isinstance(evidence.market_data_router, dict) else {}
    return _upper(router.get("next_action"))


def _ltp_repairable_gap(evidence: StartupEvidence) -> bool:
    if not _final30_locked(evidence) or _trade_data_ready(evidence):
        return False
    if _router_next_action(evidence) == "RUN_FINAL30_LTP_REFRESH":
        return True
    enough_candles = evidence.fresh_candle_count >= min(evidence.final30_count, max(1, evidence.threshold))
    ltp_gap = (
        evidence.fresh_ltp_count < max(1, evidence.threshold)
        or evidence.missing_ltp_count > 0
        or evidence.stale_ltp_count > 0
        or _upper(evidence.verified_snapshot_blocker) == "DHAN_LTP_STALE_OR_MISSING"
    )
    return bool(enough_candles and ltp_gap)


def _candle_repairable_gap(evidence: StartupEvidence) -> bool:
    if not _final30_locked(evidence) or _trade_data_ready(evidence):
        return False
    if _router_next_action(evidence) == "RUN_FINAL30_CANDLE_HYDRATION":
        return True
    enough_ltp = evidence.fresh_ltp_count >= min(evidence.final30_count, max(1, evidence.threshold))
    candle_gap = (
        evidence.fresh_candle_count < max(1, evidence.threshold)
        or evidence.missing_candle_count > 0
        or evidence.stale_candle_count > 0
        or _upper(evidence.verified_snapshot_blocker) in {
            "DHAN_LTP_OK_CANDLE_MISSING",
            "DHAN_CANDLE_STALE",
            "DHAN_CANDLE_ENDPOINT_ERROR",
            "SYMBOL_ILLIQUID_NO_CANDLES",
            "MARKET_CANDLE_WARMUP",
        }
    )
    return bool(enough_ltp and candle_gap)


def _generic_trade_data_gap(evidence: StartupEvidence) -> bool:
    return bool(_final30_locked(evidence) and not _trade_data_ready(evidence))


def _provider_ready_or_final30_authoritative(evidence: StartupEvidence) -> bool:
    if _upper(evidence.provider_readiness_state) in READY_PROVIDER_STATES:
        return True
    return _trade_data_ready(evidence)


def _session_running(evidence: StartupEvidence) -> bool:
    return bool(
        evidence.paper_session_freshness_class == "CURRENT"
        and evidence.paper_session_process_active_now
        and _upper(evidence.paper_session_state) in SESSION_RUNNING_STATES | {"RUNNING", "ACTIVE"}
    )


def _no_valid_setup(evidence: StartupEvidence) -> bool:
    decision = _upper(evidence.last_cycle_final_decision)
    reason = _upper(evidence.last_cycle_no_trade_reason)
    return decision in {"NO_TRADE", "NO_VALID_SETUP"} or reason in NO_SETUP_REASONS


def decide_startup_state(evidence: StartupEvidence) -> StartupDecision:
    safety = _safety_blockers(evidence)
    if safety:
        return _decision(
            evidence,
            StartupState.TRUE_BLOCKED_SAFETY,
            primary_blocker=safety[0],
            blockers=safety,
            repair_action=RepairAction.OPERATOR_REVIEW_REQUIRED,
            must_not_start_reason="PAPER_SAFETY_NOT_PROVEN",
        )

    if evidence.runtime_contradictions:
        return _decision(
            evidence,
            StartupState.TRUE_BLOCKED_SAFETY,
            primary_blocker="RUNTIME_CONTRADICTION",
            blockers=evidence.runtime_contradictions,
            repair_action=RepairAction.OPERATOR_REVIEW_REQUIRED,
            must_not_start_reason="RUNTIME_CONTRADICTION",
        )

    if evidence.open_positions > 0:
        if evidence.monitor_blocking_new_entries:
            return _decision(
                evidence,
                StartupState.NEW_ENTRIES_BLOCKED_POSITION_OPEN,
                allowed=True,
                paper_runtime_allowed=True,
                primary_blocker=evidence.monitor_state or "FAST_MONITOR_BLOCKING_NEW_ENTRIES",
                repair_action=RepairAction.MONITOR_OPEN_POSITION,
                must_not_start_reason="POSITION_OPEN",
            )
        return _decision(
            evidence,
            StartupState.POSITION_OPEN_MONITORED,
            allowed=True,
            paper_runtime_allowed=True,
            primary_blocker="POSITION_OPEN",
            repair_action=RepairAction.BLOCK_NEW_ENTRIES_POSITION_OPEN,
            next_action=RepairAction.MONITOR_OPEN_POSITION.value,
            must_not_start_reason="POSITION_OPEN",
        )

    lifecycle_blockers = [str(item) for item in (evidence.paper_lifecycle_blockers or []) if item]
    if "AUTO_APPROVAL_WITHOUT_SESSION" in lifecycle_blockers or evidence.paper_auto_approval_state == "AUTO_APPROVAL_WITHOUT_SESSION_BLOCKER":
        return _decision(
            evidence,
            StartupState.TRUE_BLOCKED_SAFETY,
            primary_blocker="AUTO_APPROVAL_WITHOUT_SESSION",
            blockers=["AUTO_APPROVAL_WITHOUT_SESSION", *lifecycle_blockers],
            repair_action=RepairAction.OPERATOR_REVIEW_REQUIRED,
            next_action=evidence.paper_lifecycle_next_safe_action or STALE_AUTO_APPROVAL_NEUTRALIZER_COMMAND,
            must_not_start_reason="AUTO_APPROVAL_WITHOUT_SESSION",
        )

    if _zerodha_auth_current(evidence) and _zerodha_required_by_policy(evidence):
        return _decision(
            evidence,
            StartupState.TRUE_EXTERNAL_PROVIDER_BLOCKER,
            primary_blocker=ZERODHA_DESKTOP_AUTH_BLOCKER,
            blockers=["ZERODHA_AUTH_REQUIRED", "ZERODHA_BACKUP_AUTH_REQUIRED", ZERODHA_DESKTOP_AUTH_BLOCKER],
            repair_action=RepairAction.REPORT_EXTERNAL_PROVIDER_BLOCKER,
            next_action=ZERODHA_AUTH_REQUIRED_ACTION,
            must_not_start_reason="ZERODHA_BACKUP_AUTH_REQUIRED",
        )

    if not evidence.market_open:
        closed_markers = {"POST_MARKET", "MARKET_CLOSED", "WEEKEND_CLOSED", "EXCHANGE_HOLIDAY", "HOLIDAY", "OUTSIDE_SESSION"}
        if evidence.market_phase in closed_markers or "CLOSED" in evidence.market_phase or "HOLIDAY" in evidence.market_phase:
            return _decision(
                evidence,
                StartupState.SESSION_CLOSED_CLEAN,
                allowed=True,
                primary_blocker="SESSION_CLOSED",
                repair_action=RepairAction.DO_NOT_START_SESSION_CLOSED,
                must_not_start_reason="SESSION_CLOSED",
            )
        return _decision(
            evidence,
            StartupState.PREMARKET_ARMED if evidence.market_open_supervisor_active else StartupState.PRE_MARKET_SAFE,
            allowed=True,
            primary_blocker=None if evidence.market_open_supervisor_active else "MARKET_NOT_OPEN",
            repair_action=RepairAction.WAIT_FOR_MARKET_OPEN,
            next_action=RepairAction.WAIT_FOR_MARKET_OPEN.value,
            must_not_start_reason="MARKET_NOT_OPEN",
        )

    hard_provider = _hard_provider_blocker(evidence)
    if hard_provider:
        return _decision(
            evidence,
            StartupState.TRUE_EXTERNAL_PROVIDER_BLOCKER,
            primary_blocker=hard_provider,
            blockers=[hard_provider],
            repair_action=RepairAction.REPORT_EXTERNAL_PROVIDER_BLOCKER,
            must_not_start_reason=hard_provider,
        )

    if _generic_trade_data_gap(evidence):
        if _ltp_repairable_gap(evidence):
            blocker = "DHAN_LTP_STALE_OR_MISSING"
            repair = RepairAction.RUN_FINAL30_LTP_REFRESH
        elif _candle_repairable_gap(evidence):
            blocker = "DHAN_LTP_OK_CANDLE_MISSING"
            repair = RepairAction.RUN_FINAL30_CANDLE_HYDRATION
        elif _upper(evidence.verified_snapshot_blocker) in {"SYMBOL_ILLIQUID_NO_CANDLES", "REPLACEMENT_REQUIRED"}:
            blocker = _upper(evidence.verified_snapshot_blocker)
            repair = RepairAction.RUN_FINAL30_REPLACEMENT
        else:
            blocker = evidence.trade_data_blocker or evidence.verified_snapshot_blocker or "NO_DATA_READY_CANDIDATES"
            repair = RepairAction.RUN_FINAL30_TRADE_DATA_REBUILD
        return _decision(
            evidence,
            StartupState.FINAL30_TRADE_DATA_REPAIR_REQUIRED,
            primary_blocker=str(blocker),
            blockers=[str(blocker), "FINAL30_TRADE_DATA_INSUFFICIENT"],
            repair_action=repair,
            can_run_auto_healer=True,
            must_not_start_reason="FINAL30_TRADE_DATA_NOT_READY",
        )

    if _upper(evidence.provider_readiness_state) not in USABLE_PROVIDER_STATES and not _trade_data_ready(evidence):
        return _decision(
            evidence,
            StartupState.PROVIDER_WARMING_UP,
            primary_blocker=evidence.provider_readiness_state or "PROVIDER_NOT_READY",
            repair_action=RepairAction.RUN_PROVIDER_WARMUP,
            can_run_auto_healer=True,
            must_not_start_reason="PROVIDER_NOT_READY",
        )

    if evidence.final30_lock_status != "LOCKED" or evidence.final30_count < 30:
        return _decision(
            evidence,
            StartupState.FINAL30_DISCOVERY_REQUIRED,
            primary_blocker="FINAL30_NOT_LOCKED",
            repair_action=RepairAction.RUN_FINAL30_DISCOVERY,
            can_run_auto_healer=True,
            must_not_start_reason="FINAL30_NOT_LOCKED",
        )

    if not _provider_ready_or_final30_authoritative(evidence):
        return _decision(
            evidence,
            StartupState.PROVIDER_WARMING_UP,
            primary_blocker=evidence.provider_readiness_state or "PROVIDER_NOT_READY",
            repair_action=RepairAction.RUN_PROVIDER_WARMUP,
            can_run_auto_healer=True,
            must_not_start_reason="PROVIDER_NOT_READY",
        )

    if _trade_data_ready(evidence) and not _session_running(evidence):
        return _decision(
            evidence,
            StartupState.PAPER_SESSION_START_ALLOWED,
            allowed=True,
            paper_entry_allowed=False,
            paper_runtime_allowed=False,
            can_start_session=True,
            primary_blocker="SESSION_NOT_RUNNING",
            blockers=["SESSION_NOT_RUNNING", *lifecycle_blockers],
            repair_action=RepairAction.START_PAPER_SESSION,
            next_action=RepairAction.START_PAPER_SESSION.value,
            must_not_start_reason="SESSION_NOT_RUNNING",
        )

    if _session_running(evidence) and _trade_data_ready(evidence):
        if _no_valid_setup(evidence):
            return _decision(
                evidence,
                StartupState.SYSTEM_READY_NO_VALID_SETUP,
                allowed=True,
                paper_entry_allowed=True,
                paper_runtime_allowed=True,
                repair_action=RepairAction.NONE,
                next_action="AWAIT_GENUINE_SETUP",
            )
        return _decision(
            evidence,
            StartupState.PAPER_SESSION_RUNNING,
            allowed=True,
            paper_entry_allowed=True,
            paper_runtime_allowed=True,
            repair_action=RepairAction.NONE,
            next_action="RUN_PAPER_RUNTIME",
        )

    return _decision(
        evidence,
        StartupState.TRUE_EXTERNAL_PROVIDER_BLOCKER if hard_provider else StartupState.PROVIDER_WARMING_UP,
        primary_blocker=hard_provider or "READINESS_NOT_PROVEN",
        repair_action=RepairAction.REPORT_EXTERNAL_PROVIDER_BLOCKER if hard_provider else RepairAction.OPERATOR_REVIEW_REQUIRED,
        must_not_start_reason=hard_provider or "READINESS_NOT_PROVEN",
    )


def select_repair_action(decision: StartupDecision) -> RepairAction:
    return decision.repair_action


def _load_config_for_repair() -> Any:
    from app.config import load_config

    return load_config()


def _repair_symbols(evidence: StartupEvidence) -> list[str]:
    return evidence.final30_symbols[:30]


def execute_repair_action(
    action: RepairAction | str,
    evidence: StartupEvidence,
    *,
    dry_run: bool = False,
) -> dict[str, Any]:
    if not isinstance(action, RepairAction):
        action = RepairAction(str(action))
    base = {
        "action": action.value,
        "dry_run": dry_run,
        "bounded_scope": "FINAL30_LOCKED_OR_ACTIVE_UNIVERSE",
        "full_scan_used": False,
        "symbols_count": len(_repair_symbols(evidence)),
    }
    if action in {
        RepairAction.NONE,
        RepairAction.WAIT_FOR_MARKET_OPEN,
        RepairAction.BLOCK_NEW_ENTRIES_POSITION_OPEN,
        RepairAction.MONITOR_OPEN_POSITION,
        RepairAction.DO_NOT_START_SESSION_CLOSED,
        RepairAction.REPORT_EXTERNAL_PROVIDER_BLOCKER,
        RepairAction.OPERATOR_REVIEW_REQUIRED,
    }:
        return {**base, "status": "NOOP"}
    if dry_run:
        return {**base, "status": "DRY_RUN_WOULD_REPAIR"}

    cfg = _load_config_for_repair()
    symbols = _repair_symbols(evidence)

    if action == RepairAction.RUN_PROVIDER_WARMUP:
        from app.dhan_market_data import warmup_market_data

        warm_symbols = symbols or [str(s).upper() for s in getattr(cfg, "symbols", [])][: int(getattr(cfg, "data_warmup_max_symbols_startup", 6) or 6)]
        result = warmup_market_data(
            warm_symbols,
            cfg,
            max_symbols=len(warm_symbols),
            dry_run=False,
            force=True,
            mode="active_universe" if symbols else "core_only",
        )
        return {**base, "status": result.get("status") or "UNKNOWN", "result": result}

    if action == RepairAction.RUN_FINAL30_DISCOVERY:
        from app.adaptive_universe import build_active_universe

        result = build_active_universe(cfg)
        return {**base, "status": result.get("status") or result.get("progressive_lock_status") or "UNKNOWN", "result": result}

    if action == RepairAction.RUN_FINAL30_LTP_REFRESH:
        if not symbols:
            return {**base, "status": "FINAL30_SYMBOLS_MISSING", "external_blocker": None}
        from app.final30_hydration import final30_trade_data_preflight
        from app.market_data_router import router_bounded_ltp_refresh
        from app.verified_final30_snapshot import build_verified_final30_snapshot, verified_snapshot_to_dict

        ltp_result = router_bounded_ltp_refresh(symbols, cfg)
        postflight = final30_trade_data_preflight(symbols, cfg)
        snapshot = verified_snapshot_to_dict(build_verified_final30_snapshot())
        status_text = _upper(ltp_result.get("provider_status") or ltp_result.get("status"))
        external = None
        if postflight.get("final30_trade_data_status") != "FINAL30_TRADE_DATA_READY" and status_text in {
            "PROVIDER_ERROR",
            "DHAN_TOKEN_UNAUTHORIZED",
            "RATE_LIMITED",
            "STALE_CACHE",
            "NO_DATA",
            "PARSER_ERROR",
            "LTP_REFRESH_FAILED",
        }:
            external = "TRUE_EXTERNAL_DHAN_LTP_BLOCKER"
        return {
            **base,
            "status": "FINAL30_LTP_REFRESH_OK" if not external else "TRUE_EXTERNAL_DHAN_LTP_BLOCKER",
            "external_blocker": external,
            "ltp_refresh": {
                "provider_status": ltp_result.get("provider_status") or ltp_result.get("status"),
                "requested_symbols_count": len(symbols),
                "returned_symbols_count": ltp_result.get("returned_symbols_count"),
                "cache_age_seconds": ltp_result.get("cache_age_seconds"),
                "provider_failure_reason": ltp_result.get("provider_failure_reason"),
            },
            "postflight": postflight,
            "verified_snapshot": {
                "snapshot_status": snapshot.get("snapshot_status"),
                "trade_data_ready_count": snapshot.get("trade_data_ready_count"),
                "blocker": snapshot.get("blocker"),
            },
        }

    if action == RepairAction.RUN_FINAL30_CANDLE_HYDRATION:
        if not symbols:
            return {**base, "status": "FINAL30_SYMBOLS_MISSING"}
        from app.market_data_router import router_bounded_candle_refresh

        result = router_bounded_candle_refresh(symbols, cfg)
        return {**base, "status": result.get("status") or "UNKNOWN", "result": result}

    if action in {
        RepairAction.RUN_FINAL30_TRADE_DATA_REBUILD,
        RepairAction.RUN_FINAL30_REPLACEMENT,
        RepairAction.REBUILD_VERIFIED_SNAPSHOT,
    }:
        if action == RepairAction.REBUILD_VERIFIED_SNAPSHOT:
            from app.verified_final30_snapshot import build_verified_final30_snapshot, verified_snapshot_to_dict

            snapshot = verified_snapshot_to_dict(build_verified_final30_snapshot())
            return {**base, "status": snapshot.get("snapshot_status") or "UNKNOWN", "verified_snapshot": snapshot}
        from app.final30_hydration import hydrate_or_replace_final30

        result = hydrate_or_replace_final30(cfg, no_heal=False)
        external = "TRUE_EXTERNAL_DHAN_LTP_BLOCKER" if result.get("next_data_action") == "TRUE_EXTERNAL_DHAN_LTP_BLOCKER" else None
        return {**base, "status": result.get("status") or "UNKNOWN", "external_blocker": external, "result": result}

    if action in {RepairAction.START_PAPER_SESSION, RepairAction.RESUME_PAPER_SESSION}:
        from app.paper_session_control import start_canonical_paper_session_if_safe

        result = start_canonical_paper_session_if_safe(reason="STARTUP_COORDINATOR_GATES_PASSED")
        return {**base, "status": result.get("status") or "UNKNOWN", "result": result}

    if action == RepairAction.REFRESH_RUNTIME_TRUTH:
        from app.runtime_truth_graph import collect_truth_graph, truth_graph_to_dict

        graph = truth_graph_to_dict(collect_truth_graph())
        return {**base, "status": graph.get("verdict") or "UNKNOWN", "runtime_truth": graph}

    if action == RepairAction.RUN_EOD_SQUAREOFF:
        return {**base, "status": "OPERATOR_REVIEW_REQUIRED", "reason": "EOD_SQUAREOFF_NOT_AUTORUN_BY_STARTUP_COORDINATOR"}

    return {**base, "status": "UNHANDLED_REPAIR_ACTION"}


def _external_blocker_decision(evidence: StartupEvidence, repair_result: dict[str, Any]) -> StartupDecision | None:
    blocker = repair_result.get("external_blocker")
    if not blocker:
        return None
    return _decision(
        evidence,
        StartupState.TRUE_EXTERNAL_PROVIDER_BLOCKER,
        primary_blocker=str(blocker),
        blockers=[str(blocker)],
        repair_action=RepairAction.REPORT_EXTERNAL_PROVIDER_BLOCKER,
        must_not_start_reason=str(blocker),
        warnings=[f"repair_action={repair_result.get('action')}", f"repair_status={repair_result.get('status')}"],
    )


def revalidate_after_repair(
    *,
    repair_result: dict[str, Any] | None = None,
    previous_evidence: StartupEvidence | None = None,
) -> StartupDecision:
    if repair_result and previous_evidence:
        external = _external_blocker_decision(previous_evidence, repair_result)
        if external:
            return external
    evidence = collect_startup_evidence()
    return decide_startup_state(evidence)


def orchestrate_until_stable(
    *,
    max_steps: int = 3,
    dry_run: bool = False,
) -> StartupDecision:
    steps = max(1, int(max_steps or 1))
    last: StartupDecision | None = None
    for _ in range(steps):
        evidence = collect_startup_evidence()
        decision = decide_startup_state(evidence)
        if decision.repair_action in {
            RepairAction.NONE,
            RepairAction.WAIT_FOR_MARKET_OPEN,
            RepairAction.DO_NOT_START_SESSION_CLOSED,
            RepairAction.BLOCK_NEW_ENTRIES_POSITION_OPEN,
            RepairAction.MONITOR_OPEN_POSITION,
            RepairAction.REPORT_EXTERNAL_PROVIDER_BLOCKER,
            RepairAction.OPERATOR_REVIEW_REQUIRED,
        }:
            return decision
        if dry_run:
            return decision
        repair = execute_repair_action(decision.repair_action, evidence, dry_run=False)
        external = _external_blocker_decision(evidence, repair)
        if external:
            return external
        next_decision = revalidate_after_repair(repair_result=repair, previous_evidence=evidence)
        if (
            last
            and next_decision.state == last.state
            and next_decision.repair_action == last.repair_action
            and next_decision.evidence_hash == last.evidence_hash
        ):
            return next_decision
        if next_decision.repair_action == RepairAction.NONE or next_decision.allowed:
            return next_decision
        last = next_decision
    return last or decide_startup_state(collect_startup_evidence())


def startup_decision_to_dict(decision: StartupDecision) -> dict[str, Any]:
    data = asdict(decision)
    data["state"] = decision.state.value
    data["repair_action"] = decision.repair_action.value
    return data


def render_startup_decision_human(decision: StartupDecision) -> str:
    lines = [
        f"STARTUP_COORDINATOR: {decision.state.value}",
        f"PRIMARY_BLOCKER: {decision.primary_blocker or 'NONE'}",
        f"NEXT_ACTION: {decision.next_action}",
        f"REPAIR_ACTION: {decision.repair_action.value}",
        f"PAPER_ENTRY_ALLOWED: {str(decision.paper_entry_allowed).lower()}",
        f"PAPER_RUNTIME_ALLOWED: {str(decision.paper_runtime_allowed).lower()}",
        f"CAN_START_SESSION: {str(decision.can_start_session).lower()}",
        f"CAN_RUN_AUTO_HEALER: {str(decision.can_run_auto_healer).lower()}",
        f"EVIDENCE_HASH: {decision.evidence_hash}",
    ]
    if decision.must_not_start_reason:
        lines.append(f"MUST_NOT_START_REASON: {decision.must_not_start_reason}")
    if decision.blockers:
        lines.append(f"BLOCKERS: {'; '.join(decision.blockers)}")
    if decision.warnings:
        lines.append(f"WARNINGS: {'; '.join(decision.warnings[:6])}")
    return "\n".join(lines)
