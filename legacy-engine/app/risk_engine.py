from datetime import datetime, time
from zoneinfo import ZoneInfo
from app.daily_accounting import daily_state_read_projection
from app.storage import critical_state_blocker, read_json, write_json
from app.kill_switch import is_halted
from app.paper_risk_summary import classify_stop_loss_breach

IST = ZoneInfo("Asia/Kolkata")

def _today_ist() -> str:
    return datetime.now(IST).date().isoformat()


def daily_state():
    today = _today_ist()
    state = read_json("daily_state.json", {}) or {}
    return daily_state_read_projection(state, today)


def _paper_execution_rows_for_control() -> tuple[list[dict], list[dict], str | None]:
    try:
        from app.canonical_execution_store import canonical_operational_execution_snapshot

        snapshot = canonical_operational_execution_snapshot()
        if snapshot is not None:
            return (
                [
                    row for row in snapshot.get("orders", [])
                    if isinstance(row, dict) and str(row.get("mode", "PAPER")).upper() == "PAPER"
                ],
                [
                    row for row in snapshot.get("positions", [])
                    if isinstance(row, dict) and str(row.get("mode", "PAPER")).upper() == "PAPER"
                ],
                None,
            )
    except Exception:
        return (
            [],
            [
                {
                    "mode": "PAPER",
                    "status": "OPEN",
                    "symbol": "CANONICAL_STORE_UNAVAILABLE",
                    "authority": "CANONICAL_SQLITE_FAIL_CLOSED",
                }
            ],
            "CANONICAL_STORE_UNAVAILABLE",
        )
    orders = read_json("orders.json", []) or []
    positions = read_json("positions.json", []) or []
    return (
        orders if isinstance(orders, list) else [],
        positions if isinstance(positions, list) else [],
        None,
    )


def max_open_positions_for_mode(cfg) -> int:
    if str(getattr(cfg, "trading_mode", "")).upper() == "PAPER":
        base = int(getattr(cfg, "paper_max_open_positions", getattr(cfg, "max_open_positions", 1)))
        try:
            from app.adaptive_universe import adaptive_status

            status = adaptive_status(cfg)
            validated = int(status.get("validated_symbol_count") or status.get("partial_symbol_count") or 0)
            if status.get("progressive_lock_status") == "PARTIAL_FINAL_LOCK" and validated and validated < 15:
                return max(1, min(base, 2))
        except Exception:
            pass
        return base
    return int(getattr(cfg, "max_open_positions", 1))

def max_trades_per_day_for_mode(cfg) -> int:
    if str(getattr(cfg, "trading_mode", "")).upper() == "PAPER":
        return int(getattr(cfg, "paper_max_trades_per_day", getattr(cfg, "max_trades_per_day", 10)))
    return int(getattr(cfg, "max_trades_per_day", 1))

def _paper_order_is_today(order: dict, today: str) -> bool:
    raw = order.get("created_at") or order.get("timestamp") or order.get("opened_at")
    if not raw:
        return False
    try:
        parsed = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        if parsed.tzinfo is not None:
            return parsed.astimezone(IST).date().isoformat() == today
        return parsed.date().isoformat() == today
    except Exception:
        return str(raw).startswith(today)

def paper_trades_today(state: dict | None = None) -> int:
    today = _today_ist()
    orders, _positions, canonical_error = _paper_execution_rows_for_control()
    if canonical_error:
        orders = []
    order_count = len(
        [
            o
            for o in orders
            if isinstance(o, dict)
            and str(o.get("mode", "PAPER")).upper() == "PAPER"
            and _paper_order_is_today(o, today)
            and str(
                o.get("side")
                or o.get("transaction_type")
                or o.get("order_type")
                or ""
            ).upper()
            not in {"SELL", "EXIT"}
        ]
    )
    state = state if state is not None else daily_state()
    state_count = int(state.get("paper_trades", state.get("trades", 0)) or 0) if state.get("date") == today else 0
    return max(order_count, state_count)


def _safe_float(value, default=0.0):
    try:
        if value in {None, ""}:
            return default
        return float(value)
    except Exception:
        return default


_ACTIVE_EXPOSURE_STATUSES = {"OPEN", "EXIT_PENDING"}


def _is_financially_active_position(position: dict) -> bool:
    status = str(position.get("status") or "").upper().strip()
    return status in _ACTIVE_EXPOSURE_STATUSES


# Phase 2D — Capital / Exposure / Strategy Risk Defaults
_PAPER_CAPITAL_DEFAULT = 100000.0
_MAX_TOTAL_EXPOSURE_DEFAULT = 100000.0
_MAX_NOTIONAL_PER_TRADE_DEFAULT = 25000.0
_GLOBAL_MAX_OPEN_POSITIONS_FALLBACK = 10
_GLOBAL_MAX_TRADES_PER_DAY_FALLBACK = 10


def _paper_capital(cfg) -> float:
    val = getattr(cfg, "paper_capital", None)
    if val is not None:
        try:
            v = float(val)
            if v > 0:
                return v
        except Exception:
            pass
    return _PAPER_CAPITAL_DEFAULT


def _max_total_exposure(cfg) -> float:
    val = getattr(cfg, "max_total_exposure", None)
    if val is not None:
        try:
            v = float(val)
            if v > 0:
                return v
        except Exception:
            pass
    return _MAX_TOTAL_EXPOSURE_DEFAULT


def _max_notional_per_trade(cfg) -> float:
    val = getattr(cfg, "max_notional_per_trade", None)
    if val is not None:
        try:
            v = float(val)
            if v > 0:
                return v
        except Exception:
            pass
    return _MAX_NOTIONAL_PER_TRADE_DEFAULT


def _max_strategy_open_positions(cfg) -> int:
    explicit = getattr(cfg, "max_strategy_open_positions", None)
    if explicit is not None:
        try:
            v = int(explicit)
            if v > 0:
                return v
        except Exception:
            pass
    global_cap = getattr(cfg, "max_open_positions", None)
    if global_cap is not None:
        try:
            v = int(global_cap)
            if v > 0:
                return v
        except Exception:
            pass
    return _GLOBAL_MAX_OPEN_POSITIONS_FALLBACK


def _max_strategy_trades_per_day(cfg) -> int:
    explicit = getattr(cfg, "max_strategy_trades_per_day", None)
    if explicit is not None:
        try:
            v = int(explicit)
            if v > 0:
                return v
        except Exception:
            pass
    global_cap = getattr(cfg, "max_trades_per_day", None)
    if global_cap is not None:
        try:
            v = int(global_cap)
            if v > 0:
                return v
        except Exception:
            pass
    return _GLOBAL_MAX_TRADES_PER_DAY_FALLBACK


def _open_exposure(positions: list) -> float:
    total = 0.0
    for pos in positions:
        if not _is_financially_active_position(pos):
            continue
        qty = _safe_float(pos.get("quantity") or pos.get("qty"))
        price = _safe_float(pos.get("entry_price"))
        total += qty * price
    return total


def _strategy_open_count(positions: list, strategy_id: str) -> int:
    if not strategy_id:
        return 0
    sid = strategy_id.upper().strip()
    count = 0
    for pos in positions:
        if not _is_financially_active_position(pos):
            continue
        pos_strat = (
            pos.get("strategy")
            or pos.get("strategy_id")
            or pos.get("strategy_name")
            or pos.get("source_strategy")
        )
        if pos_strat and str(pos_strat).upper().strip() == sid:
            count += 1
    return count


def _planned_loss(position: dict) -> float:
    return abs(_safe_float(position.get("entry_price")) - _safe_float(position.get("stop_loss"))) * max(1, int(_safe_float(position.get("quantity"), 1)))


def _cap_quantity(cap_value: float, entry_price: float) -> int:
    if cap_value <= 0 or entry_price <= 0:
        return 0
    return int(cap_value // entry_price)


def _paper_position_is_today(position: dict, today: str) -> bool:
    raw = position.get("closed_at") or position.get("created_at") or position.get("opened_at") or position.get("timestamp")
    if not raw:
        return False
    try:
        parsed = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        if parsed.tzinfo is not None:
            return parsed.astimezone(IST).date().isoformat() == today
        return parsed.date().isoformat() == today
    except Exception:
        return str(raw).startswith(today)


def paper_stop_loss_breach(state: dict | None = None, *, target_date: str | None = None) -> dict:
    state = state if state is not None else daily_state()
    today = target_date or state.get("date") or datetime.now(IST).date().isoformat()
    _orders, positions, canonical_error = _paper_execution_rows_for_control()
    if canonical_error:
        return {
            "blocked": True,
            "reason": canonical_error,
            "status": "SL_STATUS_CANONICAL_STORE_UNAVAILABLE",
        }
    worst: dict | None = None
    for pos in positions:
        if not isinstance(pos, dict) or str(pos.get("status", "")).upper() != "CLOSED":
            continue
        if str(pos.get("mode", "PAPER")).upper() != "PAPER":
            continue
        if not _paper_position_is_today(pos, today):
            continue
        classification = classify_stop_loss_breach(pos)
        if classification["confirmed_breach"]:
            row = {
                "reason": "PAPER_STOP_LOSS_LOSS_EXCEEDED_PLANNED_RISK",
                "symbol": pos.get("symbol"),
                "order_id": pos.get("order_id"),
                "actual_loss": classification["actual_loss"],
                "expected_loss": classification["max_expected_loss"],
                "excess_loss": classification["breach_amount"],
                "status": classification["status"],
            }
            if worst is None or row["excess_loss"] > worst["excess_loss"]:
                worst = row
    if worst is not None:
        return {"blocked": True, **worst}
    return {"blocked": False}


def _parse_hhmm(value: str, default: str = "15:10") -> time:
    raw = str(value or default).strip()
    try:
        hh, mm = raw.split(":", 1)
        return time(int(hh), int(mm))
    except Exception:
        hh, mm = default.split(":", 1)
        return time(int(hh), int(mm))


def _eod_no_new_entries_active(cfg, market: dict | None = None) -> bool:
    if str(getattr(cfg, "trading_mode", "")).upper() != "PAPER":
        return False
    market = market if isinstance(market, dict) else {}
    raw_time = market.get("current_time_ist") or market.get("time_ist") or market.get("now_ist")
    if not raw_time:
        return False
    cutoff = _parse_hhmm(getattr(cfg, "nse_no_new_entries_after_ist", "15:10"), "15:10")
    if hasattr(raw_time, "time"):
        current = raw_time.time()
    else:
        raw = str(raw_time)
        try:
            current = datetime.fromisoformat(raw.replace("Z", "+00:00")).astimezone(IST).time()
        except Exception:
            current = _parse_hhmm(raw[:5], "00:00")
    return current >= cutoff




def _symbol_allowed_by_current_validated_lock(symbol: str | None) -> tuple[bool, str | None]:
    """Final fail-closed guard for new paper entries.

    Event/news/injection symbols may appear in diagnostics, but order approval must
    remain constrained to today's validated Final30/progressive lock. If today's
    lock file exists but is invalid/stale/unsafe, block new entries.
    """
    if not symbol:
        return False, "SYMBOL_MISSING"
    try:
        from app.universe_discovery import final_30_lock_status

        lock = final_30_lock_status()
        lock_status = str(lock.get("final_30_lock_status") or lock.get("status") or "").upper()
        symbols = [
            str(row or "").upper().strip()
            for row in (lock.get("final_30_symbols") or lock.get("symbols") or [])
            if str(row or "").upper().strip()
        ]

        if lock_status != "LOCKED" or len(symbols) != 30 or len(set(symbols)) != 30:
            return False, "FINAL30_EXACT_CARDINALITY_REQUIRED"

        if str(symbol or "").upper().strip() not in set(symbols):
            return False, "SYMBOL_OUTSIDE_CURRENT_VALIDATED_LOCK"
    except Exception:
        return False, "CURRENT_LOCK_VALIDATION_ERROR"
    return True, None


def validate(candidate, market, cfg):
    state_block = critical_state_blocker()
    if state_block.get("blocked"):
        return {"approved": False, "reason": "STATE_FILE_CORRUPT_BLOCK_TRADING", "state_file_health": state_block}

    if is_halted():
        return {"approved": False, "reason": "Kill switch active"}

    if not market.get("market_open"):
        return {"approved": False, "reason": f"Market not open: {market.get('session')}"}

    if not candidate:
        return {"approved": False, "reason": "No candidate"}

    state = daily_state()
    paper_mode = str(getattr(cfg, "trading_mode", "")).upper() == "PAPER"
    if paper_mode:
        candidate_symbol = str((candidate or {}).get("symbol") or "").upper().strip()
        lock_allowed, lock_reason = _symbol_allowed_by_current_validated_lock(candidate_symbol)
        if not lock_allowed:
            return {"approved": False, "reason": lock_reason}
        breach = paper_stop_loss_breach(state)
        if breach.get("blocked"):
            return {"approved": False, "reason": "STOP_LOSS_ENFORCEMENT_FAILURE", "paper_stop_loss_breach": breach}
        if _eod_no_new_entries_active(cfg, market):
            return {"approved": False, "reason": "NO_NEW_ENTRIES_EOD_WINDOW"}
        locks = state.get("paper_symbol_entry_locks")
        symbol_lock = (locks or {}).get(str(candidate.get("symbol") or "").upper()) if isinstance(locks, dict) else None
        if symbol_lock:
            return {"approved": False, "reason": "STOP_LOSS_BREACH_SYMBOL_LOCKOUT", "symbol_lock": symbol_lock}
    trades_today = paper_trades_today(state) if paper_mode else int(state.get("trades", 0) or 0)
    max_trades_per_day = max_trades_per_day_for_mode(cfg)
    if trades_today >= max_trades_per_day:
        reason = "Max paper trades per day reached" if paper_mode else "Max trades per day reached"
        return {"approved": False, "reason": reason}

    gross = float(state.get("realized_pnl", state.get("gross_realized_pnl", 0)))
    net = float(state.get("net_realized_pnl", gross))
    if gross <= -abs(cfg.max_daily_loss) or net <= -abs(cfg.max_daily_loss):
        return {"approved": False, "reason": "Max daily loss breached", "daily_loss_basis": "GROSS_OR_NET", "gross_realized_pnl": gross, "net_realized_pnl": net}

    _orders, positions, canonical_error = _paper_execution_rows_for_control()
    if canonical_error:
        return {
            "approved": False,
            "reason": "CANONICAL_STORE_UNAVAILABLE",
            "canonical_economic_status": canonical_error,
        }
    open_positions = [p for p in positions if p.get("status") == "OPEN"]
    active_symbol_positions = [p for p in positions if str(p.get("status", "")).upper() in {"OPEN", "EXIT_PENDING"}]
    active_exposure_positions = [p for p in positions if _is_financially_active_position(p)]
    max_open_positions = max_open_positions_for_mode(cfg)

    if len(open_positions) >= max_open_positions:
        return {"approved": False, "reason": "Max open positions reached"}

    if any(p.get("symbol") == candidate["symbol"] for p in active_symbol_positions):
        return {"approved": False, "reason": "Duplicate symbol position blocked"}

    if candidate.get("stop_loss") in {None, ""}:
        return {"approved": False, "reason": "MISSING_STOP_LOSS_BLOCK_ORDER"}

    entry_price = _safe_float(candidate.get("entry_price"))
    stop_loss = _safe_float(candidate.get("stop_loss"))
    target = _safe_float(candidate.get("target"))
    direction = str(candidate.get("direction") or "").upper()
    if entry_price <= 0 or stop_loss <= 0:
        return {"approved": False, "reason": "MISSING_STOP_LOSS_BLOCK_ORDER"}
    if direction == "BUY" and stop_loss >= entry_price:
        return {"approved": False, "reason": "INVALID_STOP_LOSS_SIDE_BLOCK_ORDER"}
    if direction == "SELL" and stop_loss <= entry_price:
        return {"approved": False, "reason": "INVALID_STOP_LOSS_SIDE_BLOCK_ORDER"}
    if target <= 0:
        return {"approved": False, "reason": "INVALID_TARGET_BLOCK_ORDER"}
    if direction == "BUY" and target <= entry_price:
        return {"approved": False, "reason": "INVALID_TARGET_SIDE_BLOCK_ORDER"}
    if direction == "SELL" and target >= entry_price:
        return {"approved": False, "reason": "INVALID_TARGET_SIDE_BLOCK_ORDER"}

    if candidate.get("confidence", 0) < cfg.min_confidence:
        return {"approved": False, "reason": "Confidence below threshold"}

    if candidate.get("rr", 0) < cfg.min_rr:
        return {"approved": False, "reason": "Reward:risk below threshold"}

    risk_per_share = abs(entry_price - stop_loss)
    if risk_per_share <= 0:
        return {"approved": False, "reason": "MISSING_STOP_LOSS_BLOCK_ORDER"}
    max_risk = float(getattr(cfg, "max_risk_per_trade", 0) or 0)
    raw_qty = int(max_risk / risk_per_share) if risk_per_share > 0 else 0
    if raw_qty < 1:
        return {
            "approved": False,
            "reason": "POSITION_SIZE_INVALID",
            "condition_detail": f"risk_per_share={risk_per_share} max_risk={max_risk}",
        }
    current_exposure = _open_exposure(active_exposure_positions)
    max_notional = _max_notional_per_trade(cfg)
    paper_capital = _paper_capital(cfg)
    max_total_exposure = _max_total_exposure(cfg)
    remaining_exposure = max(0.0, max_total_exposure - current_exposure)
    notional_cap_qty = _cap_quantity(max_notional, entry_price)
    capital_qty = _cap_quantity(paper_capital, entry_price)
    exposure_qty = _cap_quantity(remaining_exposure, entry_price)
    qty = min(raw_qty, notional_cap_qty, capital_qty, exposure_qty)

    if qty < 1:
        return {
            "approved": False,
            "reason": "SAFE_QUANTITY_ZERO_AFTER_CAPS",
            "condition_detail": (
                f"risk_qty={raw_qty} notional_cap_qty={notional_cap_qty} "
                f"capital_qty={capital_qty} exposure_qty={exposure_qty} "
                f"entry_price={entry_price}"
            ),
        }

    notional = qty * entry_price
    total_exposure = current_exposure + notional
    if total_exposure > max_total_exposure:
        return {
            "approved": False,
            "reason": "TOTAL_EXPOSURE_EXCEEDED",
            "condition_detail": f"current_exposure={current_exposure} new_notional={notional} total_exposure={total_exposure} max_total_exposure={max_total_exposure}",
        }

    strategy_id = (
        candidate.get("strategy_id")
        or candidate.get("strategy")
        or candidate.get("strategy_name")
        or candidate.get("source_strategy")
    )
    if strategy_id:
        strategy_open = _strategy_open_count(active_exposure_positions, str(strategy_id))
        max_strat_open = _max_strategy_open_positions(cfg)
        if strategy_open >= max_strat_open:
            return {
                "approved": False,
                "reason": "STRATEGY_OPEN_POSITION_CAP_REACHED",
                "condition_detail": f"strategy={strategy_id} open={strategy_open} max={max_strat_open}",
            }

    return {
        "approved": True,
        "reason": "Risk approved",
        "quantity": qty,
        "raw_risk_quantity": raw_qty,
        "risk_per_share": round(risk_per_share, 2),
        "max_loss": round(risk_per_share * qty, 2),
        "max_risk_per_trade": max_risk,
        "notional": notional,
        "current_exposure": current_exposure,
        "total_exposure_after": total_exposure,
        "total_exposure_after_trade": total_exposure,
        "max_total_exposure": max_total_exposure,
        "max_notional_per_trade": max_notional,
        "paper_capital": paper_capital,
    }
