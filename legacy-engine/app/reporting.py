from datetime import datetime
from zoneinfo import ZoneInfo

from app.config import load_config
from app.storage import read_json
from app.kill_switch import status as kill_status
from app.risk_engine import max_open_positions_for_mode, max_trades_per_day_for_mode, paper_trades_today
from app.instruments import find_security_ids
from app.operator_report import operator_snapshot

IST = ZoneInfo("Asia/Kolkata")

def _latest(items, n=20):
    if not isinstance(items, list):
        return []
    return items[-n:]

def war_room_status():
    from app.dhan_broker import health as dhan_health

    cfg = load_config()

    positions = read_json("positions.json", [])
    orders = read_json("orders.json", [])
    journal = read_json("trade_journal.json", [])
    audit = read_json("audit_log.json", [])
    daily_state = read_json("daily_state.json", {})

    open_positions = [p for p in positions if p.get("status") == "OPEN"]
    max_open_positions = max_open_positions_for_mode(cfg)
    max_trades_per_day = max_trades_per_day_for_mode(cfg)
    trades_today = paper_trades_today(daily_state) if str(cfg.trading_mode).upper() == "PAPER" else int(daily_state.get("trades", 0) or 0)
    closed_positions = [p for p in positions if p.get("status") == "CLOSED"]

    try:
        symbol_map = find_security_ids(cfg.symbols)
    except Exception as e:
        symbol_map = {"mapping": {}, "missing": cfg.symbols, "error": str(e)}

    live_gates = {
        "trading_mode_live": cfg.trading_mode == "LIVE",
        "allow_live_trading": cfg.allow_live_trading,
        "dhan_live_order_enabled": cfg.dhan_live_order_enabled,
        "dhan_client_id_present": bool(cfg.dhan_client_id),
        "dhan_access_token_present": bool(cfg.dhan_access_token),
        "live_approval_code_present": bool(cfg.live_approval_code),
    }

    return {
        "generated_at_ist": str(datetime.now(IST)),
        "system_status": "RUNNING",
        "trading_mode": cfg.trading_mode,
        "data_provider": cfg.data_provider,
        "symbols": cfg.symbols,
        "kill_switch": kill_status(),
        "broker_health": dhan_health(cfg),
        "symbol_map": symbol_map,
        "live_gates": live_gates,
        "counts": {
            "orders": len(orders),
            "positions_total": len(positions),
            "open_positions": len(open_positions),
            "closed_positions": len(closed_positions),
            "journal_events": len(journal),
            "audit_events": len(audit),
        },
        "daily_state": daily_state,
        "latest_open_positions": open_positions,
        "latest_orders": _latest(orders, 10),
        "latest_journal": _latest(journal, 10),
        "latest_audit": _latest(audit, 10),
    }

def daily_report():
    cfg = load_config()
    positions = read_json("positions.json", [])
    orders = read_json("orders.json", [])
    journal = read_json("trade_journal.json", [])
    audit = read_json("audit_log.json", [])
    daily_state = read_json("daily_state.json", {})

    closed = [p for p in positions if p.get("status") == "CLOSED"]
    open_positions = [p for p in positions if p.get("status") == "OPEN"]
    total_realized = sum(float(p.get("pnl", 0) or 0) for p in closed)
    total_gross = sum(float(p.get("gross_pnl", p.get("pnl", 0)) or 0) for p in closed)
    total_charges = sum(float(p.get("paper_charges", 0) or 0) for p in closed)
    total_net = sum(float(p.get("net_pnl", p.get("pnl", 0)) or 0) for p in closed)

    return {
        "generated_at_ist": str(datetime.now(IST)),
        "mode": cfg.trading_mode,
        "data_provider": cfg.data_provider,
        "summary": {
            "total_orders": len(orders),
            "open_positions": len(open_positions),
            "closed_positions": len(closed),
            "realized_pnl_from_positions": round(total_realized, 2),
            "gross_realized_pnl_from_positions": round(total_gross, 2),
            "net_realized_pnl_from_positions": round(total_net, 2),
            "paper_charges_total": round(total_charges, 2),
            "daily_state": daily_state,
        },
        "open_positions": open_positions,
        "closed_positions": _latest(closed, 20),
        "latest_journal": _latest(journal, 30),
        "latest_audit": _latest(audit, 30),
    }

def risk_report():
    cfg = load_config()
    positions = read_json("positions.json", [])
    daily_state = read_json("daily_state.json", {})
    kill = kill_status()

    open_positions = [p for p in positions if p.get("status") == "OPEN"]
    max_open_positions = max_open_positions_for_mode(cfg)
    max_trades_per_day = max_trades_per_day_for_mode(cfg)
    trades_today = paper_trades_today(daily_state) if str(cfg.trading_mode).upper() == "PAPER" else int(daily_state.get("trades", 0) or 0)

    violations = []

    if kill.get("halted"):
        violations.append("KILL_SWITCH_ACTIVE")

    if len(open_positions) > max_open_positions:
        violations.append("MAX_OPEN_POSITIONS_BREACHED")

    if trades_today > max_trades_per_day:
        violations.append("MAX_TRADES_PER_DAY_BREACHED")

    gross = float(daily_state.get("realized_pnl", daily_state.get("gross_realized_pnl", 0)) or 0)
    net = float(daily_state.get("net_realized_pnl", gross) or 0)
    if gross <= -abs(cfg.max_daily_loss) or net <= -abs(cfg.max_daily_loss):
        violations.append("MAX_DAILY_LOSS_BREACHED")

    duplicate_symbols = []
    seen = set()
    for p in open_positions:
        symbol = p.get("symbol")
        if symbol in seen:
            duplicate_symbols.append(symbol)
        seen.add(symbol)

    if duplicate_symbols:
        violations.append(f"DUPLICATE_OPEN_SYMBOLS:{duplicate_symbols}")

    return {
        "generated_at_ist": str(datetime.now(IST)),
        "risk_status": "PASS" if not violations else "FAIL",
        "violations": violations,
        "limits": {
            "max_trades_per_day": max_trades_per_day,
            "max_open_positions": max_open_positions,
            "paper_trades_today": trades_today,
            "paper_max_trades_per_day": max_trades_per_day if str(cfg.trading_mode).upper() == "PAPER" else None,
            "max_risk_per_trade": cfg.max_risk_per_trade,
            "max_daily_loss": cfg.max_daily_loss,
            "min_confidence": cfg.min_confidence,
            "min_rr": cfg.min_rr,
        },
        "daily_state": daily_state,
        "open_positions": open_positions,
    }

def paperclip_brief():
    status = war_room_status()
    risk = risk_report()

    return {
        "brief_type": "PAPERCLIP_AGENT_BRIEF",
        "generated_at_ist": str(datetime.now(IST)),
        "instruction": "Agents must review only. Do not place trades. Do not enable live mode.",
        "backend_state": {
            "trading_mode": status["trading_mode"],
            "data_provider": status["data_provider"],
            "kill_switch": status["kill_switch"],
            "broker_health": status["broker_health"],
            "counts": status["counts"],
            "daily_state": status["daily_state"],
        },
        "risk_report": risk,
        "recommended_agent_tasks": [
            "Chief Trading Officer: review overall readiness and decide next implementation task.",
            "Risk Sovereign Agent: review violations, drawdown, max trade limits, duplicate symbol risk.",
            "Trade Journal Agent: summarize latest journal events.",
            "Broker Gateway Agent: verify Dhan credentials and data-provider readiness only.",
            "Strategy Evolution Agent: review no-trade/rejected-by-risk patterns after market data accumulates."
        ],
    }

def paperclip_compact_brief():
    cfg = load_config()
    positions = read_json("positions.json", [])
    orders = read_json("orders.json", [])
    daily_state = read_json("daily_state.json", {})
    audit = read_json("audit_log.json", [])

    open_positions = [p for p in positions if p.get("status") == "OPEN"]

    latest_events = []
    for item in audit[-5:]:
        latest_events.append({
            "time": item.get("time"),
            "event": item.get("event"),
        })

    return {
        "brief_type": "PAPERCLIP_COMPACT_BRIEF",
        "generated_at_ist": str(datetime.now(IST)),
        "engine": {
            "mode": cfg.trading_mode,
            "data_provider": cfg.data_provider,
            "symbols": cfg.symbols,
            "kill_switch": kill_status(),
        },
        "broker": {
            "name": "DHAN",
            "credentials_present": bool(cfg.dhan_client_id and cfg.dhan_access_token),
            "live_order_enabled": cfg.dhan_live_order_enabled,
            "allow_live_trading": cfg.allow_live_trading,
        },
        "risk": {
            "status": risk_report()["risk_status"],
            "max_trades_per_day": cfg.max_trades_per_day,
            "max_open_positions": cfg.max_open_positions,
            "max_daily_loss": cfg.max_daily_loss,
            "min_confidence": cfg.min_confidence,
            "min_rr": cfg.min_rr,
        },
        "today": {
            "orders_count": len(orders),
            "open_positions_count": len(open_positions),
            "daily_state": daily_state,
            "latest_events": latest_events,
        },
        "paperclip_instruction": "Review only. Do not place orders. Do not enable live mode. Do not change .env without explicit user approval.",
    }


def burn_in_operator_daily_summary(
    *,
    positions: list | None,
    daily_state: dict | None,
    market_context: dict | None,
    safety_data: dict | None,
    warnings: list | None = None,
) -> dict:
    if positions is None or daily_state is None or market_context is None or safety_data is None:
        raise ValueError("BURN_IN_SUMMARY_REQUIRES_INJECTED_INPUTS")
    if not isinstance(positions, list) or not isinstance(daily_state, dict) or not isinstance(market_context, dict) or not isinstance(safety_data, dict):
        raise ValueError("BURN_IN_SUMMARY_REQUIRES_INJECTED_INPUTS")

    status_counts = {"open": 0, "closed": 0, "exit_pending": 0}
    for row in positions:
        if not isinstance(row, dict):
            continue
        status = str(row.get("status") or "").upper()
        if status == "OPEN":
            status_counts["open"] += 1
        elif status == "CLOSED":
            status_counts["closed"] += 1
        elif status == "EXIT_PENDING":
            status_counts["exit_pending"] += 1

    return {
        "summary_type": "SANITIZED_BURN_IN_DAILY_SUMMARY",
        "date": daily_state.get("date"),
        "session": market_context.get("session"),
        "paper_mode": bool(safety_data.get("paper_mode")),
        "live_blocked": bool(safety_data.get("live_blocked")),
        "risk_status": safety_data.get("risk_status"),
        "position_counts": {
            "total": len([row for row in positions if isinstance(row, dict)]),
            **status_counts,
        },
        "trade_count": int(daily_state.get("paper_trades", daily_state.get("trades", 0)) or 0),
        "pnl": {
            "gross_realized_pnl": daily_state.get("gross_realized_pnl"),
            "net_realized_pnl": daily_state.get("net_realized_pnl"),
            "paper_charges": daily_state.get("paper_charges"),
        },
        "warnings": [str(item) for item in (warnings or [])],
    }


def operator_daily_summary(
    positions: list | None = None,
    daily_state: dict | None = None,
    market_context: dict | None = None,
    trade_decision: dict | None = None,
    safety_data: dict | None = None,
    warnings: list | None = None,
    controlled_replacement_section: dict | None = None,
    phase4_advisory_payload: dict | None = None,
) -> dict:
    from app.storage import read_json

    if positions is None:
        positions = read_json("positions.json", [])
    if daily_state is None:
        daily_state = read_json("daily_state.json", {})

    pnl_data = {
        "gross_pnl": daily_state.get("gross_realized_pnl"),
        "net_pnl": daily_state.get("net_realized_pnl"),
        "paper_charges": daily_state.get("paper_charges"),
        "pnl_basis": daily_state.get("pnl_basis", "FROM_DAILY_STATE"),
    }

    if safety_data is None:
        safety_data = {
            "paper_mode": daily_state.get("trading_mode", "PAPER") != "LIVE",
            "live_blocked": True,
            "risk_status": "UNKNOWN",
        }

    return operator_snapshot(
        market_context=market_context,
        trade_decision=trade_decision,
        positions=positions,
        pnl_data=pnl_data,
        quality_data=None,
        safety_data=safety_data,
        warnings=warnings,
        controlled_replacement_section=controlled_replacement_section,
        phase4_advisory_payload=phase4_advisory_payload,
    )
