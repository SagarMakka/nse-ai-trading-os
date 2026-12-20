from __future__ import annotations

from typing import Any


def session_evidence_contract(evidence: Any, *, expected_digest: str) -> dict[str, Any]:
    blockers: list[str] = []
    if not isinstance(evidence, dict):
        return {"ok": False, "blockers": ["SESSION_EVIDENCE_MISSING"]}
    required_strings = (
        "session_id",
        "session_date_ist",
        "runtime_source_digest",
        "startup_status",
        "shutdown_status",
        "reconciliation_verdict",
    )
    for key in required_strings:
        if not str(evidence.get(key) or "").strip():
            blockers.append(f"{key.upper()}_MISSING")
    if evidence.get("runtime_source_digest") != expected_digest:
        blockers.append("SESSION_SOURCE_DIGEST_MISMATCH")
    if evidence.get("paper_only") is not True:
        blockers.append("SESSION_NOT_PAPER_ONLY")
    if evidence.get("live_order_path_called") is not False:
        blockers.append("LIVE_ORDER_PATH_SAFETY_UNPROVEN")
    if evidence.get("canonical_healthy") is not True:
        blockers.append("CANONICAL_STATE_UNHEALTHY")
    if evidence.get("projection_healthy") is not True:
        blockers.append("PROJECTION_UNHEALTHY")
    if evidence.get("monitor_owner_verified") is not True:
        blockers.append("MONITOR_OWNER_UNVERIFIED")
    if evidence.get("market_calendar_valid") is not True:
        blockers.append("MARKET_CALENDAR_UNVERIFIED")
    if evidence.get("runtime_during_valid_market_session") is not True:
        blockers.append("RUNTIME_NOT_PROVEN_DURING_VALID_MARKET_SESSION")
    if evidence.get("runtime_identity_bound") is not True:
        blockers.append("SESSION_RUNTIME_IDENTITY_UNBOUND")
    if evidence.get("cycle_identity_bound") is not True:
        blockers.append("SESSION_CYCLE_IDENTITY_UNBOUND")
    if evidence.get("cycle_evidence_complete") is not True:
        blockers.append("SESSION_CYCLE_EVIDENCE_INCOMPLETE")
    if evidence.get("startup_status") != "STARTED":
        blockers.append("SESSION_DID_NOT_START")
    if evidence.get("shutdown_status") != "CLEAN":
        blockers.append("SESSION_SHUTDOWN_NOT_CLEAN")
    if evidence.get("reconciliation_verdict") != "READY_CANONICAL_ACTIVE":
        blockers.append("SESSION_RECONCILIATION_NOT_CLEAN")
    if evidence.get("issue_codes") not in ([], ()):  # exact empty evidence only
        blockers.append("SESSION_ISSUE_CODES_PRESENT")
    for key in ("cycles_run", "healthy_data_cycles", "orders_count", "entries_count", "exits_count"):
        value = evidence.get(key)
        if not isinstance(value, int) or isinstance(value, bool) or value < 0:
            blockers.append(f"{key.upper()}_INVALID")
    return {"ok": not blockers, "blockers": sorted(set(blockers))}


def lifecycle_evidence_complete(evidence: dict[str, Any]) -> bool:
    entries = evidence.get("entries_count")
    exits = evidence.get("exits_count")
    if not isinstance(entries, int) or isinstance(entries, bool) or entries < 0:
        return False
    if entries == 0:
        return True
    if not isinstance(exits, int) or isinstance(exits, bool) or exits < 0:
        return False
    return all(
        evidence.get(key) is True
        for key in (
            "order_position_exit_pnl_audit_complete",
            "pnl_idempotent",
            "no_duplicate_economic_events",
            "entry_exit_event_provenance_valid",
        )
    ) and exits >= entries
