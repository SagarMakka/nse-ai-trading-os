from __future__ import annotations

from typing import Any

from app.auto_healer_intelligence.diagnostics import DiagnosticStatus, DiagnosticSeverity, DiagnosticFact, DoctorResult
from app.auto_healer_intelligence.utils import safe_env_bool, safe_read_json, file_age_hours
from app.storage import DATA


def diagnose_position_safety() -> DoctorResult:
    facts: list[DiagnosticFact] = []
    blockers: list[str] = []
    warnings: list[str] = []

    open_position_count = _safe_open_position_count()
    stale_positions = _safe_stale_position_count()

    if open_position_count >= 0:
        facts.append(DiagnosticFact(
            fact_id="POS_OPEN_COUNT",
            category="POSITION_SAFETY",
            status=DiagnosticStatus.OK.value,
            severity=DiagnosticSeverity.INFO.value,
            message=f"{open_position_count} open paper positions",
            evidence={"open_positions": open_position_count},
            confidence=1.0,
        ))

    if stale_positions > 0:
        facts.append(DiagnosticFact(
            fact_id="POS_STALE_PREVIOUS_DAY",
            category="POSITION_SAFETY",
            status=DiagnosticStatus.WARN.value,
            severity=DiagnosticSeverity.P2.value,
            message=f"{stale_positions} stale previous-day open position(s)",
            evidence={"stale_count": stale_positions},
            confidence=0.9,
            human_required=True,
            recommended_next_action="Close stale previous-day positions with nse-paper-eod-squareoff",
        ))
        warnings.append("STALE_PREVIOUS_DAY_POSITIONS")

    ks_halted = _check_kill_switch()
    facts.append(ks_halted)
    if ks_halted.status == DiagnosticStatus.STOP.value:
        blockers.append("KILL_SWITCH_HALTED")

    live_flags_unsafe = _check_live_flags()
    facts.append(live_flags_unsafe)
    if live_flags_unsafe.status == DiagnosticStatus.STOP.value:
        blockers.append("LIVE_FLAGS_UNSAFE")

    paper_safety = _check_paper_safety_flags()
    if paper_safety:
        facts.append(paper_safety)
        if paper_safety.status in (DiagnosticStatus.BLOCKED.value, DiagnosticStatus.STOP.value):
            blockers.append(paper_safety.fact_id)
        elif paper_safety.status == DiagnosticStatus.WARN.value:
            warnings.append(paper_safety.fact_id)

    monitor_freshness = _check_monitor_heartbeat()
    if monitor_freshness:
        facts.append(monitor_freshness)
        if monitor_freshness.status == DiagnosticStatus.WARN.value:
            warnings.append(monitor_freshness.fact_id)

    sl_tp_degradation = _check_sl_tp_source_degradation(open_position_count)
    if sl_tp_degradation:
        facts.append(sl_tp_degradation)
        if sl_tp_degradation.status == DiagnosticStatus.WARN.value:
            warnings.append(sl_tp_degradation.fact_id)

    orphan_suspicion = _check_orphan_positions(open_position_count)
    if orphan_suspicion:
        facts.append(orphan_suspicion)
        if orphan_suspicion.status == DiagnosticStatus.WARN.value:
            warnings.append(orphan_suspicion.fact_id)

    overall_status = _derive_overall_status(facts)
    return DoctorResult(
        doctor_name="position_safety_doctor",
        status=overall_status,
        blockers=blockers,
        warnings=list(dict.fromkeys(warnings)),
        facts=facts,
        confidence=_compute_confidence(facts),
        evidence_summary=f"Position safety: {open_position_count} open, {stale_positions} stale, ks_halted={ks_halted.status == 'STOP' if isinstance(ks_halted, DiagnosticFact) else 'N/A'}",
        human_required=any(f.human_required for f in facts),
        recommended_next_action=_recommend_next(overall_status, blockers),
    )


def _safe_open_position_count() -> int:
    try:
        positions = safe_read_json(DATA / "positions.json", [])
        if not isinstance(positions, list):
            return 0
        return len([
            p for p in positions
            if isinstance(p, dict) and str(p.get("status", "")).upper() == "OPEN"
        ])
    except Exception:
        return -1


def _safe_stale_position_count() -> int:
    try:
        positions = safe_read_json(DATA / "positions.json", [])
        if not isinstance(positions, list):
            return 0
        from datetime import datetime, timezone, timedelta
        ist = timezone(timedelta(hours=5, minutes=30))
        today = datetime.now(ist).date().isoformat()
        stale = 0
        for p in positions:
            if isinstance(p, dict) and str(p.get("status", "")).upper() == "OPEN":
                date = str(p.get("date") or p.get("entry_date") or p.get("created_at", ""))[:10]
                if date and date != today and date[:4].isdigit():
                    stale += 1
        return stale
    except Exception:
        return 0


def _check_kill_switch() -> DiagnosticFact:
    data = safe_read_json(DATA / "kill_switch.json", {})
    if not isinstance(data, dict) or not data:
        return DiagnosticFact(
            fact_id="KILL_SWITCH_UNKNOWN",
            category="POSITION_SAFETY",
            status=DiagnosticStatus.UNKNOWN.value,
            severity=DiagnosticSeverity.P2.value,
            message="read-only safe source unavailable",
            confidence=0.7,
        )
    halted = bool(data.get("halted"))
    if halted:
        return DiagnosticFact(
            fact_id="KILL_SWITCH_HALTED",
            category="POSITION_SAFETY",
            status=DiagnosticStatus.STOP.value,
            severity=DiagnosticSeverity.P0.value,
            message="Kill switch is HALTED - no trading actions permitted",
            confidence=1.0,
            human_required=True,
            recommended_next_action="Investigate why kill switch was triggered and resolve root cause before resuming",
        )
    return DiagnosticFact(
        fact_id="KILL_SWITCH_OK",
        category="POSITION_SAFETY",
        status=DiagnosticStatus.OK.value,
        severity=DiagnosticSeverity.INFO.value,
        message="Kill switch is not halted",
        confidence=1.0,
    )


def _check_live_flags() -> DiagnosticFact:
    mode_state = safe_read_json(DATA / "mode_state.json", {})
    if not isinstance(mode_state, dict) or not mode_state:
        return DiagnosticFact(
            fact_id="LIVE_FLAGS_UNKNOWN",
            category="POSITION_SAFETY",
            status=DiagnosticStatus.UNKNOWN.value,
            severity=DiagnosticSeverity.P2.value,
            message="read-only safe source unavailable",
            confidence=0.7,
        )
    trading_mode = str(mode_state.get("TRADING_MODE") or "PAPER").upper()
    live_not_allowed = mode_state.get("LIVE_NOT_ALLOWED", True)
    live_order_enabled = mode_state.get("live_order_enabled", False)
    allow_live_trading = mode_state.get("allow_live_trading", False)
    unsafe = trading_mode != "PAPER" or live_not_allowed is False or live_order_enabled is True or allow_live_trading is True
    if unsafe:
        return DiagnosticFact(
            fact_id="LIVE_FLAGS_UNSAFE",
            category="POSITION_SAFETY",
            status=DiagnosticStatus.STOP.value,
            severity=DiagnosticSeverity.P0.value,
            message="Live safety flags are UNSAFE",
            evidence={
                "TRADING_MODE": trading_mode,
                "LIVE_NOT_ALLOWED": live_not_allowed,
                "live_order_enabled": live_order_enabled,
                "allow_live_trading": allow_live_trading,
            },
            confidence=1.0,
            human_required=True,
            recommended_next_action="Set TRADING_MODE=PAPER, disable live trading flags",
        )
    return DiagnosticFact(
        fact_id="LIVE_FLAGS_OK",
        category="POSITION_SAFETY",
        status=DiagnosticStatus.OK.value,
        severity=DiagnosticSeverity.INFO.value,
        message="Live safety flags are safe",
        confidence=1.0,
    )


def _check_paper_safety_flags() -> DiagnosticFact | None:
    blockers_data = safe_read_json(DATA / "safety_blockers.json", [])
    blockers = blockers_data if isinstance(blockers_data, list) else []
    if blockers:
        return DiagnosticFact(
            fact_id="PAPER_SAFETY_BLOCKERS",
            category="POSITION_SAFETY",
            status=DiagnosticStatus.BLOCKED.value,
            severity=DiagnosticSeverity.P1.value,
            message=f"Paper safety blockers: {len(blockers)}",
            evidence={"blockers": blockers[:5]},
            confidence=0.95,
            human_required=True,
            recommended_next_action="Resolve safety blockers before proceeding",
        )
    return None


def _check_monitor_heartbeat() -> DiagnosticFact | None:
    hb_path = DATA / "position_monitor_heartbeat.json"
    age = file_age_hours(hb_path)
    if age is None:
        return None
    if age > 1:
        return DiagnosticFact(
            fact_id="POS_MONITOR_HEARTBEAT_STALE",
            category="POSITION_SAFETY",
            status=DiagnosticStatus.WARN.value,
            severity=DiagnosticSeverity.P2.value,
            message=f"Position monitor heartbeat is {age:.1f}h old",
            evidence={"age_hours": round(age, 1)},
            confidence=0.85,
            recommended_next_action="Check if position monitor is running",
        )
    return DiagnosticFact(
        fact_id="POS_MONITOR_HEARTBEAT_OK",
        category="POSITION_SAFETY",
        status=DiagnosticStatus.OK.value,
        severity=DiagnosticSeverity.INFO.value,
        message=f"Position monitor heartbeat is {age:.1f}h old",
        evidence={"age_hours": round(age, 1)},
        confidence=0.9,
    )


def _check_sl_tp_source_degradation(open_count: int) -> DiagnosticFact | None:
    if open_count <= 0:
        return None
    tick_enabled = safe_env_bool("ACTIVE_POSITION_TICK_FEED_ENABLED", False)
    ws_enabled = safe_env_bool("ACTIVE_POSITION_DHAN_WS_ENABLED", False)
    if not tick_enabled and not ws_enabled:
        return DiagnosticFact(
            fact_id="SL_TP_SOURCE_DEGRADED",
            category="POSITION_SAFETY",
            status=DiagnosticStatus.WARN.value,
            severity=DiagnosticSeverity.P2.value,
            message=f"SL/TP price source may be degraded with {open_count} open positions and no tick feed",
            evidence={"open_positions": open_count, "tick_enabled": tick_enabled, "ws_enabled": ws_enabled},
            confidence=0.85,
            recommended_next_action="Enable tick feed for accurate SL/TP tracking",
        )
    return None


def _check_orphan_positions(open_count: int) -> DiagnosticFact | None:
    try:
        orders = safe_read_json(DATA / "orders.json", [])
        if not isinstance(orders, list) or open_count <= 0:
            return None
        open_orders = [o for o in orders if isinstance(o, dict) and str(o.get("status", "")).upper() in ("OPEN", "PENDING", "PLACED")]
        if not open_orders:
            return DiagnosticFact(
                fact_id="POS_ORPHAN_SUSPICION",
                category="POSITION_SAFETY",
                status=DiagnosticStatus.WARN.value,
                severity=DiagnosticSeverity.P3.value,
                message=f"{open_count} open position(s) but no pending orders found",
                evidence={"open_positions": open_count, "pending_orders": len(open_orders)},
                confidence=0.6,
                recommended_next_action="Verify position state consistency",
            )
    except Exception:
        pass
    return None


def _derive_overall_status(facts: list[DiagnosticFact]) -> str:
    if any(f.status == DiagnosticStatus.STOP.value for f in facts):
        return DiagnosticStatus.STOP.value
    if any(f.status == DiagnosticStatus.BLOCKED.value for f in facts):
        return DiagnosticStatus.BLOCKED.value
    if any(f.status == DiagnosticStatus.HUMAN_REQUIRED.value for f in facts):
        return DiagnosticStatus.HUMAN_REQUIRED.value
    if any(f.status == DiagnosticStatus.WARN.value for f in facts):
        return DiagnosticStatus.WARN.value
    return DiagnosticStatus.OK.value


def _compute_confidence(facts: list[DiagnosticFact]) -> float:
    if not facts:
        return 0.0
    return sum(f.confidence for f in facts) / len(facts)


def _recommend_next(overall_status: str, blockers: list[str]) -> str:
    if "KILL_SWITCH_HALTED" in blockers:
        return "KILL SWITCH HALTED - investigate and resolve before any action"
    if "LIVE_FLAGS_UNSAFE" in blockers:
        return "LIVE FLAGS UNSAFE - set PAPER mode immediately"
    if blockers:
        return "Resolve safety blockers: " + ", ".join(blockers[:3])
    return "Position safety is acceptable"
