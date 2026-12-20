from __future__ import annotations

import hashlib
from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone
from typing import Any
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")

CP9_VERSION = "cp9-v1"

STALE_HEARTBEAT_SECONDS = 5
DEFAULT_LOOP_INTERVAL = 2.0

LIFECYCLE_NO_POSITION = "NO_POSITION"
LIFECYCLE_ENTRY_CONFIRMED = "ENTRY_CONFIRMED"
LIFECYCLE_POSITION_OPEN_MONITORED = "POSITION_OPEN_MONITORED"
LIFECYCLE_MONITOR_STALE = "MONITOR_STALE"
LIFECYCLE_EXIT_REQUIRED = "EXIT_REQUIRED"
LIFECYCLE_EXITED_CLEAN = "EXITED_CLEAN"
LIFECYCLE_BLOCKED = "BLOCKED"
LIFECYCLE_INVALID = "INVALID"

POSITION_NO_POSITION = "NO_POSITION"
POSITION_OPEN = "OPEN"
POSITION_EXIT_PENDING = "EXIT_PENDING"
POSITION_EXITED = "EXITED"
POSITION_STALE = "STALE"
POSITION_INVALID = "INVALID"

MONITOR_NO_OPEN_POSITIONS = "NO_OPEN_POSITIONS"
MONITOR_FAST_MONITOR_READY = "FAST_MONITOR_READY"
MONITOR_FAST_MONITOR_STALE = "FAST_MONITOR_STALE"
MONITOR_PROVIDER_FAILED = "PROVIDER_FAILED"
MONITOR_HEARTBEAT_MISSING = "HEARTBEAT_MISSING"
MONITOR_INVALID = "INVALID"

EXIT_NO_EXIT_NEEDED = "NO_EXIT_NEEDED"
EXIT_SL_HIT = "SL_HIT"
EXIT_TARGET_HIT = "TARGET_HIT"
EXIT_MANUAL_EXIT = "MANUAL_EXIT"
EXIT_EOD_EXIT_REQUIRED = "EOD_EXIT_REQUIRED"
EXIT_EXIT_EXECUTED = "EXIT_EXECUTED"
EXIT_EXIT_ALREADY_DONE = "EXIT_ALREADY_DONE"
EXIT_EXIT_BLOCKED = "EXIT_BLOCKED"
EXIT_INVALID = "INVALID"


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _safe_str(value: Any, fallback: str = "") -> str:
    if value is None:
        return fallback
    text = str(value).strip()
    return text if text else fallback


def _safe_float(value: Any) -> float | None:
    if value is None:
        return None
    try:
        v = float(value)
        return v
    except (TypeError, ValueError, OverflowError):
        return None


def _safe_int(value: Any, fallback: int = 0) -> int:
    try:
        v = int(value)
        return v
    except (TypeError, ValueError, OverflowError):
        return fallback


def _parse_ts(raw: Any) -> datetime | None:
    if raw is None:
        return None
    if isinstance(raw, (int, float)):
        try:
            val = float(raw)
            if val > 10_000_000_000:
                val /= 1000.0
            return datetime.fromtimestamp(val, tz=timezone.utc)
        except Exception:
            return None
    text = _safe_str(raw)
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


def _age_seconds(ts: datetime | None, now: datetime | None = None) -> int | None:
    if ts is None:
        return None
    ref = now or _now_utc()
    return max(0, int((ref - ts.astimezone(timezone.utc)).total_seconds()))


def _today_ist() -> str:
    return _now_utc().astimezone(IST).date().isoformat()


def _trading_date_ist(now: datetime | None = None) -> str:
    return (now or _now_utc()).astimezone(IST).date().isoformat()


def _serialize(obj: Any) -> Any:
    if isinstance(obj, datetime):
        return obj.isoformat()
    if isinstance(obj, list):
        return [_serialize(v) for v in obj]
    if isinstance(obj, dict):
        return {k: _serialize(v) for k, v in obj.items()}
    return obj


# ---------------------------------------------------------------------------
# Data types
# ---------------------------------------------------------------------------
@dataclass
class PaperOrderLifecycle:
    order_id: str = ""
    symbol: str = ""
    side: str = ""
    quantity: int = 0
    entry_price: float | None = None
    order_status: str = "unknown"
    valid: bool = True
    created_at: str = ""
    source: str = ""
    broker_mode: str = "PAPER"
    live_path_touched: bool = False
    blockers: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    evidence: dict[str, Any] = field(default_factory=dict)


@dataclass
class PaperPositionLifecycle:
    position_id: str = ""
    symbol: str = ""
    side: str = ""
    quantity: int = 0
    entry_price: float | None = None
    stop_loss: float | None = None
    target: float | None = None
    opened_at: str = ""
    current_ltp: float | None = None
    unrealized_pnl: float | None = None
    position_status: str = POSITION_NO_POSITION
    valid: bool = True
    sl_target_attached: bool = False
    blockers: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    evidence: dict[str, Any] = field(default_factory=dict)


@dataclass
class FastMonitorLifecycle:
    monitor_status: str = MONITOR_INVALID
    expected_interval_seconds: float = DEFAULT_LOOP_INTERVAL
    observed_interval_seconds: float | None = None
    heartbeat_age_seconds: int | None = None
    monitored_symbols: list[str] = field(default_factory=list)
    open_positions_count: int = 0
    stale_symbols: list[str] = field(default_factory=list)
    protection_status: str | None = None
    stale_monitor_fail_safe_action: str | None = None
    stale_monitor_squareoff_selected: bool = False
    blockers: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    next_safe_action: str = "CHECK_FAST_MONITOR"


@dataclass
class PaperExitLifecycle:
    exit_status: str = EXIT_NO_EXIT_NEEDED
    symbol: str = ""
    exit_price: float | None = None
    exit_reason_code: str = ""
    exit_order_id: str = ""
    idempotency_key: str = ""
    already_executed: bool = False
    can_execute_paper_exit: bool = False
    can_execute_live_exit: bool = False
    blockers: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    evidence: dict[str, Any] = field(default_factory=dict)


@dataclass
class PaperExecutionLifecycleReport:
    schema_version: str = CP9_VERSION
    generated_at: str = ""
    trading_date: str = ""
    lifecycle_status: str = LIFECYCLE_NO_POSITION
    paper_entry_allowed: bool = False
    paper_exit_allowed: bool = False
    open_positions_count: int = 0
    active_symbols: list[str] = field(default_factory=list)
    primary_blocker: str | None = None
    blockers: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    next_safe_action: str = "CHECK_PAPER_SESSION"
    order_lifecycles: list[PaperOrderLifecycle] = field(default_factory=list)
    position_lifecycles: list[PaperPositionLifecycle] = field(default_factory=list)
    monitor_lifecycle: FastMonitorLifecycle = field(default_factory=FastMonitorLifecycle)
    exit_lifecycles: list[PaperExitLifecycle] = field(default_factory=list)
    evidence_summary: str = ""


# ---------------------------------------------------------------------------
# Order lifecycle
# ---------------------------------------------------------------------------
def build_order_lifecycle(order_dict: dict[str, Any] | None = None) -> PaperOrderLifecycle:
    invalid_input = order_dict is not None and not isinstance(order_dict, dict)
    if not isinstance(order_dict, dict):
        order_dict = {}
    raw = order_dict

    order_id = _safe_str(raw.get("order_id") or raw.get("id") or "")
    side = _safe_str(raw.get("side") or raw.get("direction") or "").upper()
    live_path = bool(raw.get("real_broker_order_path_called") or raw.get("is_live_path_touched"))

    blockers: list[str] = []
    warnings: list[str] = []
    if invalid_input:
        blockers.append("CORRUPT_ORDER_INPUT")
    if live_path:
        blockers.append("LIVE_PATH_TOUCHED")
    if not order_id:
        warnings.append("missing_order_id")

    status = _safe_str(raw.get("status") or "PENDING").upper()
    if raw.get("blocked"):
        status = "BLOCKED"

    return PaperOrderLifecycle(
        order_id=order_id,
        symbol=_safe_str(raw.get("symbol") or raw.get("trading_symbol") or "").upper(),
        side=side,
        quantity=_safe_int(raw.get("quantity") or raw.get("qty")),
        entry_price=_safe_float(raw.get("entry_price") or raw.get("price") or raw.get("fill_price")),
        order_status=status,
        valid=not invalid_input,
        created_at=_safe_str(raw.get("created_at") or raw.get("timestamp") or raw.get("ordered_at") or ""),
        source=_safe_str(raw.get("source") or raw.get("order_source") or ""),
        broker_mode="PAPER",
        live_path_touched=live_path,
        blockers=blockers,
        warnings=warnings,
        evidence={
            "raw_status": _safe_str(raw.get("status") or ""),
            "blocked": bool(raw.get("blocked")),
            "filled": bool(raw.get("filled")),
        },
    )


# ---------------------------------------------------------------------------
# Position lifecycle
# ---------------------------------------------------------------------------
def build_position_lifecycle(
    position_dict: dict[str, Any] | None = None,
    *,
    ltp: float | None = None,
) -> PaperPositionLifecycle:
    invalid_input = position_dict is not None and not isinstance(position_dict, dict)
    if not isinstance(position_dict, dict):
        position_dict = {}
    raw = position_dict

    symbol = _safe_str(raw.get("symbol") or raw.get("trading_symbol") or "").upper()
    side = _safe_str(raw.get("side") or raw.get("direction") or "").upper()

    entry = _safe_float(raw.get("entry_price") or raw.get("buy_price") or raw.get("avg_price"))
    sl = _safe_float(raw.get("stop_loss") or raw.get("sl") or raw.get("exit_trigger"))
    target = _safe_float(raw.get("target") or raw.get("take_profit") or raw.get("tp"))

    sl_target_attached = sl is not None or target is not None
    current_ltp = ltp if ltp is not None else _safe_float(raw.get("current_ltp") or raw.get("latest_ltp") or raw.get("ltp"))

    blockers: list[str] = []
    warnings: list[str] = []
    if invalid_input:
        blockers.append("CORRUPT_POSITION_INPUT")

    raw_status = _safe_str(raw.get("status") or raw.get("position_status") or "").upper()
    if invalid_input:
        position_status = POSITION_INVALID
    elif raw_status == "OPEN":
        position_status = POSITION_OPEN
        if sl is None:
            warnings.append("missing_stop_loss")
            blockers.append("MISSING_STOP_LOSS")
        if target is None:
            warnings.append("missing_target")
            blockers.append("MISSING_TARGET")
    elif raw_status in ("EXITED", "CLOSED", "SQUARED_OFF"):
        position_status = POSITION_EXITED
    else:
        position_status = POSITION_NO_POSITION

    if sl is not None and entry is not None and current_ltp is not None:
        if (side == "BUY" and current_ltp <= sl) or (side == "SELL" and current_ltp >= sl):
            warnings.append("sl_breached_current_ltp")

    pnl: float | None = None
    qty_val = _safe_int(raw.get("quantity") or raw.get("qty"))
    if current_ltp is not None and entry is not None and qty_val > 0:
        if side == "BUY":
            pnl = round((current_ltp - entry) * qty_val, 2)
        elif side == "SELL":
            pnl = round((entry - current_ltp) * qty_val, 2)

    return PaperPositionLifecycle(
        position_id=_safe_str(raw.get("position_id") or raw.get("id") or ""),
        symbol=symbol,
        side=side,
        quantity=_safe_int(raw.get("quantity") or raw.get("qty")),
        entry_price=entry,
        stop_loss=sl,
        target=target,
        opened_at=_safe_str(raw.get("opened_at") or raw.get("created_at") or raw.get("timestamp") or ""),
        current_ltp=current_ltp,
        unrealized_pnl=pnl,
        position_status=position_status,
        valid=not invalid_input,
        sl_target_attached=sl_target_attached,
        blockers=blockers,
        warnings=warnings,
        evidence={
            "raw_status": raw_status,
            "sl_present": sl is not None,
            "target_present": target is not None,
            "ltp_available": current_ltp is not None,
        },
    )


# ---------------------------------------------------------------------------
# Fast monitor lifecycle
# ---------------------------------------------------------------------------
def build_fast_monitor_lifecycle(
    monitor_status: str | dict[str, Any] | None = None,
    positions: list[dict[str, Any]] | None = None,
    *,
    now: datetime | None = None,
    stale_threshold_seconds: int = STALE_HEARTBEAT_SECONDS,
) -> FastMonitorLifecycle:
    now = now or _now_utc()
    positions = positions or []
    open_position_rows = [
        p
        for p in positions
        if isinstance(p, dict) and _safe_str(p.get("status") or "").upper() == POSITION_OPEN
    ]

    if isinstance(monitor_status, dict):
        raw = monitor_status
        status = _safe_str(raw.get("fast_monitor_status") or raw.get("status") or "").upper()
        heartbeat_age = _safe_int(raw.get("fast_monitor_heartbeat_age_seconds"), fallback=None)
        loop_interval = _safe_float(raw.get("fast_monitor_loop_interval_seconds") or raw.get("loop_interval_seconds") or DEFAULT_LOOP_INTERVAL) or DEFAULT_LOOP_INTERVAL
        open_count = _safe_int(raw.get("open_positions_count"))
        if open_count == 0 and open_position_rows:
            open_count = len(open_position_rows)
        monitored = raw.get("open_position_symbols_monitored") or raw.get("monitored_symbols") or []
        stale_list = raw.get("stale_ltp_symbols") or []
        protection_status = _safe_str(raw.get("open_position_protection_status") or raw.get("stale_monitor_fail_safe_state") or "")
        fail_safe_action = _safe_str(raw.get("stale_monitor_fail_safe_action") or "")
        squareoff_selected = bool(raw.get("stale_monitor_squareoff_selected"))
    else:
        status = _safe_str(monitor_status or "").upper()
        heartbeat_age = None
        loop_interval = DEFAULT_LOOP_INTERVAL
        open_count = len(open_position_rows)
        monitored = sorted(
            {
                _safe_str(p.get("symbol")).upper()
                for p in open_position_rows
                if _safe_str(p.get("symbol"))
            }
        )
        stale_list = []
        protection_status = ""
        fail_safe_action = ""
        squareoff_selected = False

    if not isinstance(monitored, list):
        monitored = []
    if not isinstance(stale_list, list):
        stale_list = []

    blockers: list[str] = []
    warnings: list[str] = []

    if open_count <= 0:
        monitor_status_val = MONITOR_NO_OPEN_POSITIONS
    elif status == "FAST_MONITOR_READY":
        monitor_status_val = MONITOR_FAST_MONITOR_READY
    elif status in ("FAST_MONITOR_STALE", "STALE"):
        monitor_status_val = MONITOR_FAST_MONITOR_STALE
        blockers.append(f"heartbeat_stale_age={heartbeat_age}s" if heartbeat_age else "heartbeat_stale")
    elif status in ("FAST_MONITOR_PROVIDER_FAILED", "PROVIDER_FAILED"):
        monitor_status_val = MONITOR_PROVIDER_FAILED
        blockers.append("monitor_provider_failed")
    elif not status:
        monitor_status_val = MONITOR_HEARTBEAT_MISSING
        blockers.append("heartbeat_data_missing")
    else:
        monitor_status_val = MONITOR_INVALID
        blockers.append(f"unknown_monitor_status:{status}")

    if heartbeat_age is not None and heartbeat_age > stale_threshold_seconds and open_count > 0:
        if monitor_status_val not in (MONITOR_FAST_MONITOR_STALE, MONITOR_PROVIDER_FAILED):
            monitor_status_val = MONITOR_FAST_MONITOR_STALE
            blockers.append(f"heartbeat_age={heartbeat_age}s_exceeds_threshold={stale_threshold_seconds}s")
    if open_count > 0 and (squareoff_selected or fail_safe_action in {"PAPER_STALE_MONITOR_SQUAREOFF", "REVIEW_PAPER_STALE_MONITOR_SQUAREOFF"}):
        monitor_status_val = MONITOR_PROVIDER_FAILED
        blockers.append(f"stale_monitor_fail_safe_action={fail_safe_action or 'PAPER_STALE_MONITOR_SQUAREOFF'}")

    next_action = "nse-auto-healer --status"
    if monitor_status_val == MONITOR_FAST_MONITOR_STALE:
        next_action = "HEAL_FAST_MONITOR"
    elif monitor_status_val == MONITOR_PROVIDER_FAILED:
        next_action = "HEAL_PROVIDER"
    elif monitor_status_val == MONITOR_NO_OPEN_POSITIONS:
        next_action = "nse-auto-healer --status"

    return FastMonitorLifecycle(
        monitor_status=monitor_status_val,
        expected_interval_seconds=loop_interval,
        observed_interval_seconds=heartbeat_age,
        heartbeat_age_seconds=heartbeat_age,
        monitored_symbols=monitored,
        open_positions_count=open_count,
        stale_symbols=stale_list,
        protection_status=protection_status or None,
        stale_monitor_fail_safe_action=fail_safe_action or None,
        stale_monitor_squareoff_selected=squareoff_selected,
        blockers=blockers,
        warnings=warnings,
        next_safe_action=next_action,
    )


# ---------------------------------------------------------------------------
# Exit lifecycle
# ---------------------------------------------------------------------------
def _compute_exit_idempotency_key(
    symbol: str,
    position_id: str = "",
    entry_order_id: str = "",
    exit_reason: str = "",
    trading_date: str = "",
    side: str = "",
    quantity: int = 0,
) -> str:
    raw = f"{symbol}|{position_id}|{entry_order_id}|{exit_reason}|{trading_date}|{side}|{quantity}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]


def evaluate_exit_lifecycle(
    position: PaperPositionLifecycle | dict[str, Any] | None = None,
    *,
    ltp: float | None = None,
    now: datetime | None = None,
    existing_exit_keys: set[str] | None = None,
    eod_required: bool = False,
) -> PaperExitLifecycle:
    now = now or _now_utc()
    existing_exit_keys = existing_exit_keys or set()

    if isinstance(position, dict):
        pos = build_position_lifecycle(position, ltp=ltp)
    elif isinstance(position, PaperPositionLifecycle):
        pos = position
    else:
        return PaperExitLifecycle(
            exit_status=EXIT_NO_EXIT_NEEDED,
            blockers=["no_position_data"],
        )

    symbol = pos.symbol
    current_ltp = ltp if ltp is not None else pos.current_ltp
    entry = pos.entry_price
    sl = pos.stop_loss
    target = pos.target
    side = pos.side
    qty = pos.quantity

    if pos.position_status in (POSITION_EXITED, POSITION_NO_POSITION):
        return PaperExitLifecycle(
            exit_status=EXIT_EXIT_ALREADY_DONE if pos.position_status == POSITION_EXITED else EXIT_NO_EXIT_NEEDED,
            symbol=symbol,
            already_executed=pos.position_status == POSITION_EXITED,
            can_execute_paper_exit=False,
            can_execute_live_exit=False,
            evidence={"position_status": pos.position_status},
        )

    def _exit_key(reason_code: str) -> str:
        return _compute_exit_idempotency_key(
            symbol=symbol,
            position_id=pos.position_id,
            exit_reason=reason_code,
            trading_date=_trading_date_ist(now),
            side=side,
            quantity=qty,
        )

    legacy_idempotency_key = _compute_exit_idempotency_key(
        symbol=symbol,
        position_id=pos.position_id,
        exit_reason="evaluate_exit_lifecycle",
        trading_date=_trading_date_ist(now),
        side=side,
        quantity=qty,
    )

    if legacy_idempotency_key in existing_exit_keys:
        return PaperExitLifecycle(
            exit_status=EXIT_EXIT_ALREADY_DONE,
            symbol=symbol,
            idempotency_key=legacy_idempotency_key,
            already_executed=True,
            can_execute_paper_exit=False,
            can_execute_live_exit=False,
            evidence={"matched_existing_exit_key": True},
        )

    blockers: list[str] = []
    warnings: list[str] = []

    if current_ltp is None:
        return PaperExitLifecycle(
            exit_status=EXIT_EXIT_BLOCKED,
            symbol=symbol,
            idempotency_key=legacy_idempotency_key,
            blockers=["no_ltp_for_exit_evaluation"],
            can_execute_paper_exit=False,
            can_execute_live_exit=False,
            evidence={"ltp_missing": True},
        )

    if entry is None:
        warnings.append("no_entry_price_for_pnl")

    sl_hit = False
    target_hit = False
    exit_reason_code = ""
    exit_price = current_ltp

    if sl is not None and side == "BUY" and current_ltp <= sl:
        sl_hit = True
        exit_reason_code = "SL_HIT"
    elif sl is not None and side == "SELL" and current_ltp >= sl:
        sl_hit = True
        exit_reason_code = "SL_HIT"
    elif target is not None and side == "BUY" and current_ltp >= target:
        target_hit = True
        exit_reason_code = "TARGET_HIT"
    elif target is not None and side == "SELL" and current_ltp <= target:
        target_hit = True
        exit_reason_code = "TARGET_HIT"
    elif eod_required:
        exit_reason_code = "EOD_EXIT_REQUIRED"
    else:
        sl_missing = sl is None
        target_missing = target is None
        if sl_missing:
            warnings.append("no_stop_loss_defined")
        if target_missing:
            warnings.append("no_target_defined")
        return PaperExitLifecycle(
            exit_status=EXIT_NO_EXIT_NEEDED,
            symbol=symbol,
            exit_price=exit_price,
            idempotency_key=legacy_idempotency_key,
            already_executed=False,
            can_execute_paper_exit=False,
            can_execute_live_exit=False,
            blockers=blockers,
            warnings=warnings,
            evidence={
                "sl_hit": False,
                "target_hit": False,
                "eod_required": eod_required,
                "current_ltp": current_ltp,
                "sl": sl,
                "target": target,
            },
        )

    exit_status = exit_reason_code
    idempotency_key = _exit_key(exit_reason_code)
    if idempotency_key in existing_exit_keys:
        return PaperExitLifecycle(
            exit_status=EXIT_EXIT_ALREADY_DONE,
            symbol=symbol,
            idempotency_key=idempotency_key,
            already_executed=True,
            can_execute_paper_exit=False,
            can_execute_live_exit=False,
            evidence={"matched_existing_exit_key": True, "exit_reason_code": exit_reason_code},
        )
    can_exit = True

    return PaperExitLifecycle(
        exit_status=exit_status,
        symbol=symbol,
        exit_price=exit_price,
        exit_reason_code=exit_reason_code,
        idempotency_key=idempotency_key,
        already_executed=False,
        can_execute_paper_exit=can_exit,
        can_execute_live_exit=False,
        blockers=blockers,
        warnings=warnings,
        evidence={
            "sl_hit": sl_hit,
            "target_hit": target_hit,
            "eod_required": eod_required,
            "current_ltp": current_ltp if current_ltp else None,
            "sl": sl,
            "target": target,
            "entry": entry,
        },
    )


# ---------------------------------------------------------------------------
# Composite lifecycle report
# ---------------------------------------------------------------------------
def build_paper_execution_lifecycle_report(
    orders: list[dict[str, Any]] | None = None,
    positions: list[dict[str, Any]] | None = None,
    monitor_status: str | dict[str, Any] | None = None,
    *,
    now: datetime | None = None,
    existing_exit_keys: set[str] | None = None,
    eod_required: bool = False,
    ltp_map: dict[str, float] | None = None,
) -> PaperExecutionLifecycleReport:
    now = now or _now_utc()
    orders = orders or []
    positions = positions or []
    ltp_map = ltp_map or {}

    order_lifecycles = [build_order_lifecycle(o) for o in orders]
    position_lifecycles = []
    for p in positions:
        symbol_for_ltp = _safe_str(p.get("symbol") if isinstance(p, dict) else "").upper()
        position_lifecycles.append(build_position_lifecycle(p, ltp=ltp_map.get(symbol_for_ltp)))
    monitor = build_fast_monitor_lifecycle(monitor_status, positions, now=now)

    exit_lifecycles: list[PaperExitLifecycle] = []
    for pl in position_lifecycles:
        sym_ltp = ltp_map.get(pl.symbol) if pl.symbol else None
        exit_lc = evaluate_exit_lifecycle(
            pl,
            ltp=sym_ltp,
            now=now,
            existing_exit_keys=existing_exit_keys,
            eod_required=eod_required,
        )
        exit_lifecycles.append(exit_lc)

    open_positions = [pl for pl in position_lifecycles if pl.position_status == POSITION_OPEN]
    exited_positions = [pl for pl in position_lifecycles if pl.position_status == POSITION_EXITED]
    active_symbols = sorted({pl.symbol for pl in open_positions if pl.symbol})

    all_blockers: list[str] = []
    all_warnings: list[str] = []

    for ol in order_lifecycles:
        all_blockers.extend(ol.blockers)
        all_warnings.extend(ol.warnings)
    for pl in position_lifecycles:
        all_blockers.extend(pl.blockers)
        all_warnings.extend(pl.warnings)
    all_blockers.extend(monitor.blockers)
    all_warnings.extend(monitor.warnings)
    for el in exit_lifecycles:
        all_blockers.extend(el.blockers)
        all_warnings.extend(el.warnings)

    exit_required = any(el.can_execute_paper_exit for el in exit_lifecycles)
    exit_already_done = any(el.already_executed for el in exit_lifecycles)

    any_live_path = any(ol.live_path_touched for ol in order_lifecycles)
    any_invalid = any(not ol.valid for ol in order_lifecycles) or any(not pl.valid for pl in position_lifecycles)
    missing_protection = any(
        pl.position_status == POSITION_OPEN and ("MISSING_STOP_LOSS" in pl.blockers or "MISSING_TARGET" in pl.blockers)
        for pl in position_lifecycles
    )
    if any_live_path:
        all_blockers.append("LIVE_PATH_TOUCHED")

    if any_live_path:
        lifecycle_status = LIFECYCLE_BLOCKED
        paper_entry_allowed = False
        paper_exit_allowed = False
        primary_blocker = "LIVE_PATH_TOUCHED"
        next_action = "HALT_AND_REVIEW_LIVE_PATH"
    elif any_invalid:
        lifecycle_status = LIFECYCLE_INVALID
        paper_entry_allowed = False
        paper_exit_allowed = False
        primary_blocker = next((b for b in all_blockers if b.startswith("CORRUPT_")), "INVALID_LIFECYCLE_INPUT")
        next_action = "REVIEW_PAPER_EXECUTION_STATE"
    elif not open_positions and not exited_positions:
        lifecycle_status = LIFECYCLE_NO_POSITION
        paper_entry_allowed = False
        paper_exit_allowed = False
        primary_blocker = "UPSTREAM_RUNTIME_GATES_REQUIRED"
        next_action = "nse-auto-healer --status"
    elif exit_already_done and not open_positions:
        lifecycle_status = LIFECYCLE_EXITED_CLEAN
        paper_entry_allowed = False
        paper_exit_allowed = False
        primary_blocker = "UPSTREAM_RUNTIME_GATES_REQUIRED"
        next_action = "nse-paper-tail --human"
    elif monitor.monitor_status in (MONITOR_FAST_MONITOR_STALE, MONITOR_PROVIDER_FAILED, MONITOR_HEARTBEAT_MISSING):
        lifecycle_status = LIFECYCLE_MONITOR_STALE
        paper_entry_allowed = False
        paper_exit_allowed = False
        primary_blocker = monitor.blockers[0] if monitor.blockers else "MONITOR_STALE"
        next_action = monitor.next_safe_action
    elif missing_protection:
        lifecycle_status = LIFECYCLE_BLOCKED
        paper_entry_allowed = False
        paper_exit_allowed = False
        primary_blocker = next((b for pl in position_lifecycles for b in pl.blockers if b in {"MISSING_STOP_LOSS", "MISSING_TARGET"}), "POSITION_PROTECTION_MISSING")
        next_action = "REVIEW_POSITION_PROTECTION"
    elif exit_required:
        lifecycle_status = LIFECYCLE_EXIT_REQUIRED
        paper_entry_allowed = False
        paper_exit_allowed = True
        primary_blocker = exit_lifecycles[0].exit_reason_code if exit_lifecycles else "EXIT_REQUIRED"
        next_action = "EXECUTE_PAPER_EXIT"
    elif open_positions and monitor.monitor_status == MONITOR_FAST_MONITOR_READY:
        lifecycle_status = LIFECYCLE_POSITION_OPEN_MONITORED
        paper_entry_allowed = False
        paper_exit_allowed = False
        primary_blocker = None
        next_action = "nse-paper-tail --human"
        sl_missing = any("missing_stop_loss" in (pl.warnings or []) for pl in open_positions)
        target_missing = any("missing_target" in (pl.warnings or []) for pl in open_positions)
        if sl_missing:
            all_warnings.append("sl_missing_on_open_position")
        if target_missing:
            all_warnings.append("target_missing_on_open_position")
    elif open_positions:
        lifecycle_status = LIFECYCLE_POSITION_OPEN_MONITORED
        paper_entry_allowed = False
        paper_exit_allowed = False
        primary_blocker = None
        next_action = "nse-paper-tail --human"
    else:
        lifecycle_status = LIFECYCLE_NO_POSITION
        paper_entry_allowed = False
        paper_exit_allowed = False
        primary_blocker = "UPSTREAM_RUNTIME_GATES_REQUIRED"
        next_action = "nse-auto-healer --status"

    evidence_parts = [
        f"orders={len(order_lifecycles)}",
        f"positions={len(position_lifecycles)}",
        f"open={len(open_positions)}",
        f"exited={len(exited_positions)}",
        f"monitor={monitor.monitor_status}",
        f"exit_required={exit_required}",
    ]
    exit_reasons = [el.exit_reason_code for el in exit_lifecycles if el.exit_reason_code]
    if exit_reasons:
        evidence_parts.append(f"exit_reasons={','.join(exit_reasons)}")

    return PaperExecutionLifecycleReport(
        schema_version=CP9_VERSION,
        generated_at=now.isoformat(),
        trading_date=_trading_date_ist(now),
        lifecycle_status=lifecycle_status,
        paper_entry_allowed=paper_entry_allowed,
        paper_exit_allowed=paper_exit_allowed,
        open_positions_count=len(open_positions),
        active_symbols=active_symbols,
        primary_blocker=primary_blocker,
        blockers=all_blockers,
        warnings=all_warnings,
        next_safe_action=next_action,
        order_lifecycles=order_lifecycles,
        position_lifecycles=position_lifecycles,
        monitor_lifecycle=monitor,
        exit_lifecycles=exit_lifecycles,
        evidence_summary="; ".join(evidence_parts),
    )


# ---------------------------------------------------------------------------
# CP7 integration helper
# ---------------------------------------------------------------------------
def decision_from_paper_execution_lifecycle(
    report: PaperExecutionLifecycleReport | None = None,
) -> dict[str, Any]:
    report = report or PaperExecutionLifecycleReport()

    status_map = {
        LIFECYCLE_NO_POSITION: "UNKNOWN",
        LIFECYCLE_ENTRY_CONFIRMED: "ALLOWED" if report.paper_entry_allowed else "BLOCKED",
        LIFECYCLE_POSITION_OPEN_MONITORED: "UNKNOWN",
        LIFECYCLE_EXITED_CLEAN: "UNKNOWN",
        LIFECYCLE_MONITOR_STALE: "BLOCKED",
        LIFECYCLE_EXIT_REQUIRED: "BLOCKED",
        LIFECYCLE_BLOCKED: "BLOCKED",
        LIFECYCLE_INVALID: "BLOCKED",
    }
    allowed_map = {
        LIFECYCLE_NO_POSITION: False,
        LIFECYCLE_ENTRY_CONFIRMED: report.paper_entry_allowed,
        LIFECYCLE_POSITION_OPEN_MONITORED: False,
        LIFECYCLE_EXITED_CLEAN: False,
        LIFECYCLE_MONITOR_STALE: False,
        LIFECYCLE_EXIT_REQUIRED: False,
        LIFECYCLE_BLOCKED: False,
        LIFECYCLE_INVALID: False,
    }

    status = status_map.get(report.lifecycle_status, "BLOCKED")
    allowed = allowed_map.get(report.lifecycle_status, False)
    blocker_code = (
        None
        if report.lifecycle_status == LIFECYCLE_POSITION_OPEN_MONITORED and not report.primary_blocker
        else report.primary_blocker or report.lifecycle_status
    )

    return {
        "schema_version": CP9_VERSION,
        "source": "paper_execution_lifecycle.decision_from_paper_execution_lifecycle",
        "lifecycle_status": report.lifecycle_status,
        "status": status,
        "allowed": allowed,
        "blocker_code": blocker_code,
        "paper_entry_allowed": report.paper_entry_allowed,
        "paper_exit_allowed": report.paper_exit_allowed,
        "open_positions_count": report.open_positions_count,
    }


# ---------------------------------------------------------------------------
# JSON serialization
# ---------------------------------------------------------------------------
def lifecycle_report_to_dict(report: PaperExecutionLifecycleReport) -> dict[str, Any]:
    d = asdict(report)
    return _serialize(d)
