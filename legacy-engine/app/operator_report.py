import copy
from typing import Any

from app.execution_quality import summarize_execution_quality as _summarize_execution_quality
from app.trade_quality import summarize_trade_quality as _summarize_trade_quality
from app.phase5.phase4_payload_validator import validate_phase4_advisory_payload

MODEL_VERSION = "OPERATOR_REPORT_V1"

_OPEN_STATUSES = {"OPEN", "EXIT_PENDING", "PENDING_ENTRY"}
_CLOSED_STATUSES = {"CLOSED", "FORCE_CLOSED", "REJECTED", "CANCELLED", "STALE_CLEARED"}


def safe_float(value: Any, default: float | None = None) -> float | None:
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


def _pick(container: dict, *keys: str) -> Any:
    for k in keys:
        v = container.get(k)
        if v is not None:
            return v
    return None


def summarize_gate_reasons(blockers: Any = None, decision: Any = None) -> dict:
    reasons = list(safe_list(blockers))
    if decision is not None and isinstance(decision, dict):
        extra = safe_list(_pick(decision, "reasons", "blocked_reasons", "blockers"))
        reasons.extend(r for r in extra if r not in reasons)
    return {
        "blocked": len(reasons) > 0,
        "reasons": reasons,
    }


def summarize_trade_quality(tq_dict: Any = None) -> str | None:
    if tq_dict is None:
        return None
    if not isinstance(tq_dict, dict):
        return None
    try:
        return _summarize_trade_quality(tq_dict)
    except Exception:
        return None


def summarize_execution_quality(eq_dict: Any = None) -> str | None:
    if eq_dict is None:
        return None
    if not isinstance(eq_dict, dict):
        return None
    try:
        return _summarize_execution_quality(eq_dict)
    except Exception:
        return None


def summarize_position(position: dict) -> dict:
    if not isinstance(position, dict):
        return {"symbol": "", "direction": "", "status": "", "entry_price": None, "exit_price": None, "gross_pnl": None, "net_pnl": None, "paper_charges": None, "exit_reason": "", "quality": None}
    eq = position.get("execution_quality_audit")
    eq_summary = None
    if isinstance(eq, dict):
        try:
            eq_summary = _summarize_execution_quality(eq)
        except Exception:
            eq_summary = None

    return {
        "symbol": safe_str(position.get("symbol")),
        "direction": safe_str(_pick(position, "direction", "side")),
        "status": safe_str(position.get("status")),
        "entry_price": safe_float(_pick(position, "entry_price", "purchase_price", "price")),
        "exit_price": safe_float(_pick(position, "exit_price", "sell_price")),
        "gross_pnl": safe_float(_pick(position, "gross_pnl", "pnl")),
        "net_pnl": safe_float(_pick(position, "net_pnl", "pnl")),
        "paper_charges": safe_float(position.get("paper_charges")),
        "exit_reason": safe_str(_pick(position, "exit_reason", "reason")),
        "quality": eq_summary,
    }


def operator_snapshot(
    market_context: dict | None = None,
    trade_decision: dict | None = None,
    positions: list | None = None,
    pnl_data: dict | None = None,
    quality_data: dict | None = None,
    safety_data: dict | None = None,
    warnings: list | None = None,
    controlled_replacement_section: dict | None = None,
    phase4_advisory_payload: dict | None = None,
) -> dict:
    mc = market_context or {}
    td = trade_decision or {}
    pos_list = safe_list(positions)
    pnl = pnl_data or {}
    qd = quality_data or {}
    sd = safety_data or {}
    warn_list = list(safe_list(warnings))

    session = safe_str(_pick(mc, "session", "market_session", "session_status"))
    provider_status = safe_str(_pick(mc, "provider_status", "provider_readiness", "provider_state"))
    data_freshness = safe_str(_pick(mc, "data_freshness", "freshness", "data_status"))
    final30_status = safe_str(_pick(mc, "final30_status", "final_30_status", "lock_status"))

    stale_cache_warnings = []
    if provider_status and "not_ready" in provider_status.lower():
        stale_cache_warnings.append("PROVIDER_NOT_READY")
    if data_freshness and "stale" in data_freshness.lower():
        stale_cache_warnings.append("STALE_DATA")
    if data_freshness and "cache" in data_freshness.lower():
        stale_cache_warnings.append("CACHE_FALLBACK")
    for w in stale_cache_warnings:
        if w not in warn_list:
            warn_list.append(w)

    controlled_replacement_advisory = None
    if isinstance(controlled_replacement_section, dict) and controlled_replacement_section:
        controlled_replacement_advisory = copy.deepcopy(controlled_replacement_section)

    decision = safe_str(_pick(td, "decision", "action", "status"))
    reason = safe_str(_pick(td, "reason", "primary_reason", "message"))
    blocked_reasons = safe_list(_pick(td, "blocked_reasons", "reasons", "blockers", "rejection_reasons"))
    agent_status = safe_str(_pick(td, "agent_status", "agent_decision", "approval_status"))
    advisory_tq = td.get("advisory_trade_quality") if isinstance(td, dict) else None
    advisory_tq_summary = summarize_trade_quality(advisory_tq) if isinstance(advisory_tq, dict) else None

    open_positions = [p for p in pos_list if isinstance(p, dict) and p.get("status") in _OPEN_STATUSES]
    closed_positions = [p for p in pos_list if isinstance(p, dict) and p.get("status") in _CLOSED_STATUSES]
    open_summary = [summarize_position(p) for p in open_positions]
    closed_summary = [summarize_position(p) for p in closed_positions]

    gross_pnl = safe_float(_pick(pnl, "gross_pnl", "gross_realized_pnl"))
    net_pnl = safe_float(_pick(pnl, "net_pnl", "net_realized_pnl"))
    paper_charges = safe_float(pnl.get("paper_charges"))
    pnl_basis = safe_str(_pick(pnl, "pnl_basis", "basis"), "GROSS_FALLBACK")
    if gross_pnl is None and closed_summary:
        gross_vals = [p["gross_pnl"] for p in closed_summary if p["gross_pnl"] is not None]
        if gross_vals:
            gross_pnl = round(sum(gross_vals), 2)
            pnl_basis = "FROM_CLOSED_POSITIONS"
    if net_pnl is None and closed_summary:
        net_vals = [p["net_pnl"] for p in closed_summary if p["net_pnl"] is not None]
        if net_vals:
            net_pnl = round(sum(net_vals), 2)
    if paper_charges is None and closed_summary:
        charge_vals = [p["paper_charges"] for p in closed_summary if p["paper_charges"] is not None]
        if charge_vals:
            paper_charges = round(sum(charge_vals), 2)

    paper_mode = sd.get("paper_mode", True)
    live_blocked = sd.get("live_blocked", True)
    risk_status = safe_str(sd.get("risk_status"), "UNKNOWN")

    eq_dict = qd.get("execution_quality") if isinstance(qd, dict) else None
    if eq_dict is None and closed_summary:
        for p in closed_summary:
            if p["quality"] is not None:
                eq_dict = p
                break
    eq_summary = summarize_execution_quality(eq_dict) if isinstance(eq_dict, dict) else None

    smart_exit = qd.get("smart_exit") if isinstance(qd, dict) else None
    if smart_exit is None and closed_positions:
        for p in reversed(closed_positions):
            se = p.get("smart_exit_metadata")
            if se is not None:
                smart_exit = se
                break

    lifecycle = qd.get("lifecycle") or (qd.get("lifecycle_diagnostics") if isinstance(qd, dict) else None)
    if lifecycle is None and closed_positions:
        for p in reversed(closed_positions):
            lc = p.get("lifecycle_diagnostics")
            if lc is not None:
                lifecycle = lc
                break

    if risk_status.upper() in ("BLOCKING", "BLOCKED", "FAIL"):
        blocking = True
    elif blocked_reasons:
        blocking = True
    elif not live_blocked:
        blocking = True
    else:
        blocking = False

    if blocking:
        status = "BLOCKING"
    elif warn_list:
        status = "WARNING"
    elif not mc and not td and not pos_list:
        status = "UNKNOWN"
    else:
        status = "OK"

    if status == "BLOCKING":
        next_safe_action = "Review blockers before next cycle"
        headline = "Trading blocked — review reasons"
    elif status == "WARNING":
        next_safe_action = "Monitor next paper cycle"
        headline = "Warnings present — monitor next paper cycle"
    elif status == "UNKNOWN":
        next_safe_action = "Run market open validation before action"
        headline = "Insufficient data to determine state"
    else:
        next_safe_action = "Continue paper monitoring"
        headline = "All systems nominal — no action required"

    result = {
        "model_version": MODEL_VERSION,
        "status": status,
        "headline": headline,
        "next_safe_action": next_safe_action,
        "market_context": {
            "session": session,
            "provider_status": provider_status,
            "data_freshness": data_freshness,
            "final30_status": final30_status,
        },
        "trade_decision": {
            "decision": decision,
            "reason": reason,
            "blocked_reasons": blocked_reasons,
            "agent_status": agent_status,
            "advisory_trade_quality": advisory_tq,
            "advisory_trade_quality_summary": advisory_tq_summary,
        },
        "positions": {
            "open_count": len(open_positions),
            "closed_count": len(closed_positions),
            "open_summary": open_summary,
            "closed_summary": closed_summary,
        },
        "pnl": {
            "gross_pnl": gross_pnl,
            "net_pnl": net_pnl,
            "paper_charges": paper_charges,
            "pnl_basis": pnl_basis,
        },
        "quality": {
            "execution_quality": eq_dict,
            "execution_quality_summary": eq_summary,
            "smart_exit": smart_exit,
            "lifecycle": lifecycle,
        },
        "safety": {
            "paper_mode": paper_mode,
            "live_blocked": live_blocked,
            "risk_status": risk_status,
        },
        "warnings": warn_list,
    }
    if controlled_replacement_advisory is not None:
        result["controlled_replacement_advisory"] = controlled_replacement_advisory

    if isinstance(phase4_advisory_payload, dict) and phase4_advisory_payload:
        validation_result = validate_phase4_advisory_payload(phase4_advisory_payload)
        raw_normalized = validation_result.get("normalized", {})
        if validation_result.get("valid") is True:
            safe_payload = copy.deepcopy(raw_normalized)
            payload_entry: dict[str, Any] = {"valid": True}
            payload_entry.update(safe_payload)
            result["phase4_advisory_payload"] = payload_entry
        else:
            safe_version = safe_str(raw_normalized.get("payload_version"), "unknown")
            safe_source = safe_str(raw_normalized.get("source"), "unknown")
            result["phase4_advisory_payload"] = {
                "valid": False,
                "payload_version": safe_version,
                "source": safe_source,
                "advisory_only": True,
                "execution_action": "NONE",
                "mutation_allowed": False,
                "errors": list(safe_list(validation_result.get("errors", []))),
                "warnings": list(safe_list(validation_result.get("warnings", []))),
                "display_diagnostic": (
                    "Phase 4 advisory payload rejected — display only; "
                    "no execution action."
                ),
            }

    return result


_ACTIONABLE_PATTERNS = frozenset({
    "replace now", "apply replacement", "execute swap",
    "swap now", "trade now", "order", "buy", "sell",
})

_SAFE_SUMMARY_FALLBACK = (
    "Controlled replacement advisory section received. "
    "Display only; no replacement applied."
)


def _contains_actionable_language(text: str) -> bool:
    if not isinstance(text, str):
        return False
    lower = text.lower()
    for pattern in _ACTIONABLE_PATTERNS:
        if pattern in lower:
            return True
    return False


def _sanitize_summary(summary: Any) -> str:
    if not isinstance(summary, str):
        return _SAFE_SUMMARY_FALLBACK
    if _contains_actionable_language(summary):
        return _SAFE_SUMMARY_FALLBACK
    return summary


def render_operator_snapshot(snapshot: dict) -> str:
    if not isinstance(snapshot, dict):
        return "OPERATOR_SNAPSHOT: empty"

    lines = []
    lines.append(snapshot.get("headline", "No headline"))
    lines.append(f"Status: {snapshot.get('status', 'UNKNOWN')}")
    lines.append(f"Next: {snapshot.get('next_safe_action', 'N/A')}")

    mc = snapshot.get("market_context", {})
    if isinstance(mc, dict):
        lines.append(f"Session: {mc.get('session', '?')}  Provider: {mc.get('provider_status', '?')}  Data: {mc.get('data_freshness', '?')}  Final30: {mc.get('final30_status', '?')}")

    pnl = snapshot.get("pnl", {})
    if isinstance(pnl, dict):
        gp = pnl.get("gross_pnl")
        np = pnl.get("net_pnl")
        pc = pnl.get("paper_charges")
        basis = pnl.get("pnl_basis", "?")
        gp_str = f"{gp:.2f}" if gp is not None else "?"
        np_str = f"{np:.2f}" if np is not None else "?"
        pc_str = f"{pc:.2f}" if pc is not None else "?"
        lines.append(f"Gross P&L: {gp_str}  Net P&L: {np_str}  Charges: {pc_str}  Basis: {basis}")

    pos = snapshot.get("positions", {})
    if isinstance(pos, dict):
        lines.append(f"Open: {pos.get('open_count', 0)}  Closed: {pos.get('closed_count', 0)}")

    td = snapshot.get("trade_decision", {})
    if isinstance(td, dict):
        br = td.get("blocked_reasons", [])
        if br:
            lines.append(f"Blocker: {br[0]}")
        tq_summary = td.get("advisory_trade_quality_summary")
        if tq_summary:
            lines.append(f"Trade Quality: {tq_summary}")

    quality = snapshot.get("quality", {})
    if isinstance(quality, dict):
        eq_summary = quality.get("execution_quality_summary")
        if eq_summary:
            lines.append(f"Exec Quality: {eq_summary}")
        smart_exit = quality.get("smart_exit")
        if smart_exit is not None and isinstance(smart_exit, dict):
            se_reason = smart_exit.get("reason", "?")
            lines.append(f"Smart Exit: {se_reason}")
        lifecycle = quality.get("lifecycle")
        if lifecycle is not None and isinstance(lifecycle, dict):
            lc_status = lifecycle.get("status", "?")
            lines.append(f"Lifecycle: {lc_status}")

    safety = snapshot.get("safety", {})
    if isinstance(safety, dict):
        pm = safety.get("paper_mode", True)
        lb = safety.get("live_blocked", True)
        rs = safety.get("risk_status", "UNKNOWN")
        lines.append(f"Paper: {pm}  Live Blocked: {lb}  Risk: {rs}")

    cra = snapshot.get("controlled_replacement_advisory")
    if isinstance(cra, dict):
        lines.append("---")
        lines.append("CONTROLLED_REPLACEMENT_ADVISORY")
        cra_status = cra.get("status", "NOT_AVAILABLE")
        lines.append(f"  Status: {cra_status}")
        cra_summary = cra.get("summary", "")
        if cra_summary:
            safe_summary = _sanitize_summary(cra_summary)
            lines.append(f"  Summary: {safe_summary}")
        recs = cra.get("replacement_recommendations")
        if isinstance(recs, list):
            lines.append(f"  Recommendations: {len(recs)}")
        else:
            lines.append("  Recommendations: 0")
        blocked = cra.get("blocked_symbols")
        if isinstance(blocked, list):
            lines.append(f"  Blocked: {len(blocked)}")
        else:
            lines.append("  Blocked: 0")
        overrides = cra.get("override_slots")
        if isinstance(overrides, list):
            lines.append(f"  Override Slots: {len(overrides)}")
        else:
            lines.append("  Override Slots: 0")
        retained = cra.get("retained_symbols")
        if isinstance(retained, list):
            lines.append(f"  Retained: {len(retained)}")
        else:
            lines.append("  Retained: 0")
        lines.append("  Advisory only — no replacement applied")

    pap = snapshot.get("phase4_advisory_payload")
    if isinstance(pap, dict):
        lines.append("---")
        lines.append("PHASE 4 ADVISORY PAYLOAD")
        lines.append("ADVISORY ONLY — NO EXECUTION ACTION")
        if pap.get("valid") is True:
            lines.append(f"  Version: {pap.get('payload_version', '?')}")
            lines.append(f"  Source: {pap.get('source', '?')}")
            lines.append(f"  Sections: {pap.get('section_count', 0)}  Accepted: {pap.get('accepted_count', 0)}  Rejected: {pap.get('rejected_count', 0)}")
            pw = pap.get("warnings", [])
            pe = pap.get("errors", [])
            if isinstance(pw, list) and pw:
                lines.append(f"  Payload Warnings: {len(pw)}")
            if isinstance(pe, list) and pe:
                lines.append(f"  Payload Errors: {len(pe)}")
            sections = pap.get("sections", [])
            if isinstance(sections, list):
                for i, section in enumerate(sections):
                    if not isinstance(section, dict):
                        continue
                    lines.append(f"  Section {i + 1}: {section.get('section_name', '?')}")
                    lines.append(f"    Status: {section.get('status', '?')}")
                    if section.get("accepted") is not True:
                        lines.append("    REJECTED — NOT ACTIONABLE")
                    section_summary = section.get("summary", "")
                    if section_summary:
                        safe_summary = _sanitize_summary(section_summary)
                        lines.append(f"    Summary: {safe_summary}")
                    lines.append(f"    Advisory Only: {section.get('advisory_only', True)}")
                    lines.append(f"    Execution Action: {section.get('execution_action', 'NONE')}")
                    sw = section.get("warnings", [])
                    se = section.get("errors", [])
                    if isinstance(sw, list):
                        lines.append(f"    Warnings: {len(sw)}")
                    if isinstance(se, list):
                        lines.append(f"    Errors: {len(se)}")
        else:
            diagnostic = pap.get("display_diagnostic", "Phase 4 advisory payload rejected.")
            lines.append(f"  {diagnostic}")
            lines.append(f"  Errors: {len(safe_list(pap.get('errors', [])))}")
            lines.append(f"  Warnings: {len(safe_list(pap.get('warnings', [])))}")
            lines.append(f"  Advisory Only: {pap.get('advisory_only', True)}")
            lines.append(f"  Execution Action: {pap.get('execution_action', 'NONE')}")

    warns = snapshot.get("warnings", [])
    if warns:
        lines.append(f"Warnings: {'; '.join(warns)}")

    return "\n".join(lines)
