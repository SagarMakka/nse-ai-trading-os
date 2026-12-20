from __future__ import annotations

from typing import Any

MODEL_VERSION = "PLAYBOOK_GOVERNANCE_V1"

_MATURITY_VALUES = frozenset({
    "EXPERIMENTAL", "WATCH", "ACTIVE", "DEGRADED", "RETIRED",
})

_DEFAULT_THRESHOLDS: dict[str, float] = {
    "watch_min_trades": 5.0,
    "active_min_trades": 15.0,
    "active_min_days": 3.0,
    "active_min_win_rate": 0.45,
    "active_min_avg_r": 1.0,
    "max_drawdown_floor_pct": -30.0,
    "min_avg_execution_quality": 60.0,
    "min_avg_trade_quality": 60.0,
    "degraded_recent_loss_count": 5.0,
    "retired_consecutive_losses": 10.0,
}


def safe_float(value: Any, default: float = 0.0) -> float:
    if value is None:
        return default
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def safe_str(value: Any, default: str = "") -> str:
    if value is None:
        return default
    try:
        return str(value)
    except Exception:
        return default


def safe_list(value: Any, default: list | None = None) -> list:
    if value is None:
        return default if default is not None else []
    if isinstance(value, list):
        return value
    return default if default is not None else []


def clamp_score(value: float, minimum: float = 0.0, maximum: float = 100.0) -> float:
    return max(minimum, min(maximum, float(value)))


def _pick(container: dict, *keys: str) -> Any:
    for k in keys:
        v = container.get(k)
        if v is not None:
            return v
    return None


def build_playbook_scorecard(
    playbook_id: str = "",
    trades: list[dict] | None = None,
    existing: dict | None = None,
) -> dict:
    trades_list = list(trades) if trades is not None else []

    if not trades_list:
        return {
            "model_version": MODEL_VERSION,
            "playbook_id": safe_str(playbook_id),
            "playbook_family": "",
            "total_trades": 0,
            "trading_days": 0,
            "win_rate": 0.0,
            "avg_r_multiple": 0.0,
            "gross_pnl": 0.0,
            "net_pnl": 0.0,
            "max_drawdown_pct": 0.0,
            "avg_execution_quality_score": 0.0,
            "avg_trade_quality_score": 0.0,
            "consecutive_losses": 0,
            "last_trade_date": "",
            "warnings": ["No trades provided"],
            "advisory_only": True,
        }

    has_dates = any(safe_str(t.get("trade_date")) for t in trades_list)
    if has_dates:
        trades_list.sort(key=lambda t: safe_str(t.get("trade_date")))

    pb_id_val = safe_str(playbook_id)
    family: str = ""
    dates: set[str] = set()
    wins = 0
    total_gross_pnl = 0.0
    total_net_pnl = 0.0
    r_sum = 0.0
    r_count = 0
    exec_scores: list[float] = []
    trade_scores: list[float] = []
    pnls: list[float] = []
    last_date = ""

    for trade in trades_list:
        tf = safe_str(trade.get("playbook_family"))
        if tf and not family:
            family = tf

        td = safe_str(trade.get("trade_date"))
        if td:
            dates.add(td)
            if td > last_date:
                last_date = td

        pnl = safe_float(_pick(trade, "net_pnl", "pnl"))
        gross = safe_float(trade.get("gross_pnl"))
        net = safe_float(trade.get("net_pnl"), pnl)
        r_mul = safe_float(trade.get("r_multiple"), None)

        total_gross_pnl += gross
        total_net_pnl += net
        pnls.append(pnl)

        if pnl > 0:
            wins += 1

        if r_mul is not None:
            r_sum += r_mul
            r_count += 1

        eqs = safe_float(trade.get("execution_quality_score"), None)
        if eqs is not None:
            exec_scores.append(eqs)

        tqs = safe_float(trade.get("trade_quality_score"), None)
        if tqs is not None:
            trade_scores.append(tqs)

    total = len(trades_list)
    win_rate = wins / total if total > 0 else 0.0
    avg_r = r_sum / r_count if r_count > 0 else 0.0
    avg_exec = sum(exec_scores) / len(exec_scores) if exec_scores else 0.0
    avg_trade = sum(trade_scores) / len(trade_scores) if trade_scores else 0.0
    trading_days = len(dates)

    cumulative = 0.0
    running_peak = 0.0
    max_dd = 0.0
    for p in pnls:
        cumulative += p
        if cumulative > running_peak:
            running_peak = cumulative
        dd = cumulative - running_peak
        if dd < max_dd:
            max_dd = dd

    max_drawdown_pct = 0.0
    if running_peak != 0:
        max_drawdown_pct = (max_dd / abs(running_peak)) * 100.0

    trailing_losses = 0
    for trade in reversed(trades_list):
        pnl_val = safe_float(_pick(trade, "net_pnl", "pnl"))
        r_mul_val = safe_float(trade.get("r_multiple"), 0)
        result_val = safe_str(trade.get("result")).upper()
        is_loss = (result_val == "LOSS") or (pnl_val < 0) or (r_mul_val < 0)
        if is_loss:
            trailing_losses += 1
        else:
            break

    return {
        "model_version": MODEL_VERSION,
        "playbook_id": pb_id_val,
        "playbook_family": family,
        "total_trades": total,
        "trading_days": trading_days,
        "win_rate": round(win_rate, 4),
        "avg_r_multiple": round(avg_r, 4),
        "gross_pnl": round(total_gross_pnl, 2),
        "net_pnl": round(total_net_pnl, 2),
        "max_drawdown_pct": round(max_drawdown_pct, 2),
        "avg_execution_quality_score": round(avg_exec, 2),
        "avg_trade_quality_score": round(avg_trade, 2),
        "consecutive_losses": trailing_losses,
        "last_trade_date": last_date,
        "warnings": [],
        "advisory_only": True,
    }


def evaluate_playbook_maturity(
    scorecard: dict | None = None,
    previous_state: str = "EXPERIMENTAL",
    thresholds: dict | None = None,
) -> dict:
    sc = scorecard or {}

    merged_thresholds = dict(_DEFAULT_THRESHOLDS)
    if thresholds:
        for k in merged_thresholds:
            if k in thresholds:
                merged_thresholds[k] = safe_float(thresholds[k], _DEFAULT_THRESHOLDS[k])

    total_trades_raw = sc.get("total_trades", 0)
    try:
        total_trades = int(total_trades_raw) if total_trades_raw is not None else 0
    except (TypeError, ValueError):
        total_trades = 0

    trading_days_raw = sc.get("trading_days", 0)
    try:
        trading_days = int(trading_days_raw) if trading_days_raw is not None else 0
    except (TypeError, ValueError):
        trading_days = 0

    win_rate = safe_float(sc.get("win_rate"))
    avg_r = safe_float(sc.get("avg_r_multiple"))
    net_pnl = safe_float(sc.get("net_pnl"))
    max_dd = safe_float(sc.get("max_drawdown_pct"))
    avg_exec = safe_float(sc.get("avg_execution_quality_score"))
    avg_trade_q = safe_float(sc.get("avg_trade_quality_score"))
    consecutive_losses_raw = sc.get("consecutive_losses", 0)
    try:
        consecutive_losses = int(consecutive_losses_raw) if consecutive_losses_raw is not None else 0
    except (TypeError, ValueError):
        consecutive_losses = 0

    reasons: list[str] = []
    warnings_list: list[str] = []

    previous = previous_state.upper() if isinstance(previous_state, str) else "EXPERIMENTAL"
    if previous not in _MATURITY_VALUES:
        previous = "EXPERIMENTAL"

    recommended = previous
    eligible_for_promotion = False
    eligible_for_demotion = False

    playbook_id_val = safe_str(sc.get("playbook_id"))

    metrics = {
        "total_trades": total_trades,
        "trading_days": trading_days,
        "win_rate": round(win_rate, 4),
        "avg_r_multiple": round(avg_r, 4),
        "net_pnl": round(net_pnl, 2),
        "max_drawdown_pct": round(max_dd, 2),
        "avg_execution_quality_score": round(avg_exec, 2),
        "avg_trade_quality_score": round(avg_trade_q, 2),
        "consecutive_losses": consecutive_losses,
    }

    if total_trades < 1:
        if previous == "RETIRED":
            reasons.append("RETIRED playbook — manual review required for state change")
            warnings_list.append("RETIRED playbook requires manual review")
        else:
            recommended = "EXPERIMENTAL"
            reasons.append("Insufficient trade data — defaulting to EXPERIMENTAL")
            warnings_list.append("No trade history available")
    elif previous == "RETIRED":
        reasons.append("RETIRED playbook — manual review required for state change")
        warnings_list.append("RETIRED playbook requires manual review")
    elif previous == "DEGRADED":
        should_retire = False

        if consecutive_losses >= int(merged_thresholds["retired_consecutive_losses"]):
            should_retire = True
            reasons.append(
                f"Consecutive losses ({consecutive_losses}) >= "
                f"{int(merged_thresholds['retired_consecutive_losses'])} "
                f"— recommend RETIRED"
            )

        if total_trades >= 15 and net_pnl < 0 and avg_r < 0:
            should_retire = True
            reasons.append(
                f"Severe poor metrics — {total_trades} trades, "
                f"net PnL {net_pnl:.2f}, avg R {avg_r:.4f} — recommend RETIRED"
            )

        if max_dd < merged_thresholds["max_drawdown_floor_pct"] and net_pnl < 0:
            should_retire = True
            reasons.append(
                f"Max drawdown ({max_dd:.2f}%) below floor "
                f"({merged_thresholds['max_drawdown_floor_pct']}%) "
                f"with negative PnL — recommend RETIRED"
            )

        if total_trades >= 15 and win_rate < 0.30 and net_pnl < 0:
            should_retire = True
            reasons.append(
                f"Low win rate ({win_rate:.2f}) over {total_trades} trades "
                f"with negative PnL — recommend RETIRED"
            )

        if should_retire:
            recommended = "RETIRED"
            eligible_for_demotion = True
        elif total_trades >= int(merged_thresholds["watch_min_trades"]) and win_rate >= 0.40 and net_pnl > 0:
            eligible_for_promotion = True
            reasons.append("DEGRADED playbook showing improvement — eligible for review")
        else:
            reasons.append("Playbook remains DEGRADED — monitoring")
    elif previous == "ACTIVE":
        degraded = False
        if consecutive_losses >= int(merged_thresholds["degraded_recent_loss_count"]):
            degraded = True
            reasons.append(
                f"Consecutive losses ({consecutive_losses}) >= "
                f"{int(merged_thresholds['degraded_recent_loss_count'])}"
            )
        if net_pnl < 0:
            degraded = True
            reasons.append(f"Net PnL negative ({net_pnl:.2f})")
        if max_dd < merged_thresholds["max_drawdown_floor_pct"]:
            degraded = True
            reasons.append(
                f"Max drawdown ({max_dd:.2f}%) below floor "
                f"({merged_thresholds['max_drawdown_floor_pct']}%)"
            )

        if degraded:
            recommended = "DEGRADED"
            eligible_for_demotion = True
            reasons.append("ACTIVE -> DEGRADED recommended")
        else:
            reasons.append("Playbook remains ACTIVE — all thresholds met")
    elif previous == "WATCH":
        can_promote = (
            total_trades >= int(merged_thresholds["active_min_trades"])
            and trading_days >= int(merged_thresholds["active_min_days"])
            and win_rate >= merged_thresholds["active_min_win_rate"]
            and avg_r >= merged_thresholds["active_min_avg_r"]
            and max_dd >= merged_thresholds["max_drawdown_floor_pct"]
            and avg_exec >= merged_thresholds["min_avg_execution_quality"]
            and avg_trade_q >= merged_thresholds["min_avg_trade_quality"]
            and net_pnl > 0
        )
        if can_promote:
            recommended = "ACTIVE"
            eligible_for_promotion = True
            reasons.append("WATCH -> ACTIVE — all thresholds met")
        else:
            reasons.append("Playbook remains WATCH — thresholds not fully met")
            if consecutive_losses >= int(merged_thresholds["degraded_recent_loss_count"]) or net_pnl < 0:
                warnings_list.append("WATCH playbook showing concerning signals")
    elif previous == "EXPERIMENTAL":
        can_watch = (
            total_trades >= int(merged_thresholds["watch_min_trades"])
            and net_pnl > 0
            and trading_days >= 2
        )
        if can_watch:
            recommended = "WATCH"
            eligible_for_promotion = True
            reasons.append("EXPERIMENTAL -> WATCH — minimum thresholds met")
        else:
            reasons.append("Playbook remains EXPERIMENTAL — building track record")

    if not sc or total_trades < 1:
        governance_status = "UNKNOWN"
    elif warnings_list:
        governance_status = "WARNING"
    else:
        governance_status = "OK"

    return {
        "model_version": MODEL_VERSION,
        "playbook_id": playbook_id_val,
        "previous_state": previous,
        "recommended_state": recommended,
        "governance_status": governance_status,
        "eligible_for_promotion": eligible_for_promotion,
        "eligible_for_demotion": eligible_for_demotion,
        "metrics": dict(metrics),
        "thresholds": dict(merged_thresholds),
        "reasons": list(reasons),
        "warnings": list(warnings_list),
        "advisory_only": True,
    }


def summarize_playbook_governance(governance: dict) -> str:
    if not isinstance(governance, dict):
        return "PLAYBOOK_GOVERNANCE: no data"
    pb_id = safe_str(governance.get("playbook_id"), "?")
    prev = safe_str(governance.get("previous_state"), "?")
    rec = safe_str(governance.get("recommended_state"), "?")
    status = safe_str(governance.get("governance_status"), "?")
    warns = safe_list(governance.get("warnings"))
    warn_str = f" Warnings: {'; '.join(warns)}" if warns else ""
    promo = governance.get("eligible_for_promotion", False)
    demo = governance.get("eligible_for_demotion", False)
    flags = []
    if promo:
        flags.append("PROMOTABLE")
    if demo:
        flags.append("DEMOTABLE")
    flag_str = f" [{', '.join(flags)}]" if flags else ""
    return (
        f"Playbook: {pb_id}  {prev} -> {rec}  Status: {status}{flag_str}{warn_str}"
    )
