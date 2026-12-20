from __future__ import annotations

from pathlib import Path
from typing import Any

from .common import ArchitectureError, CAMPAIGN_ROOT, read_json, require_external_path, sha256_file
from .phase6_evidence import lifecycle_evidence_complete, session_evidence_contract


def classify_supervised_session(evidence: Any, *, expected_digest: str) -> dict[str, Any]:
    contract = session_evidence_contract(evidence, expected_digest=expected_digest)
    blockers = list(contract["blockers"])
    if not isinstance(evidence, dict):
        return {"status": "SESSION_NOT_COUNTED", "counted": False, "blockers": blockers}
    if evidence.get("session_mode") != "SUPERVISED":
        blockers.append("SESSION_NOT_SUPERVISED")
    if evidence.get("operator_supervision_verified") is not True:
        blockers.append("OPERATOR_SUPERVISION_UNVERIFIED")
    cycles_value = evidence.get("cycles_run")
    healthy_value = evidence.get("healthy_data_cycles")
    cycles = cycles_value if isinstance(cycles_value, int) and not isinstance(cycles_value, bool) and cycles_value >= 0 else -1
    healthy = healthy_value if isinstance(healthy_value, int) and not isinstance(healthy_value, bool) and healthy_value >= 0 else -1
    if cycles <= 0:
        blockers.append("NO_MEANINGFUL_RUNTIME_CYCLES")
    if healthy <= 0:
        blockers.append("NO_HEALTHY_MARKET_DATA_CYCLES")
    if cycles > 0 and healthy * 2 < cycles:
        blockers.append("MAJORITY_CYCLES_NOT_DATA_HEALTHY")
    if not lifecycle_evidence_complete(evidence):
        blockers.append("ECONOMIC_LIFECYCLE_EVIDENCE_INCOMPLETE")
    entries_value = evidence.get("entries_count")
    entries = entries_value if isinstance(entries_value, int) and not isinstance(entries_value, bool) and entries_value >= 0 else None
    natural_reasons = evidence.get("natural_exit_reasons")
    natural_reasons = {
        str(value).strip().upper()
        for value in natural_reasons
        if str(value).strip()
    } if isinstance(natural_reasons, list) else set()
    natural_exit = bool(
        evidence.get("natural_paper_exit_observed") is True
        and natural_reasons
        and natural_reasons <= {"STOP_LOSS", "STOP_LOSS_GAP", "STOP_LOSS_BREACH_PROTECTION", "TARGET"}
    )
    if entries == 0 and evidence.get("natural_no_trade") is not True:
        blockers.append("NO_TRADE_SESSION_NOT_PROVEN_NATURAL")
    blockers = sorted(set(blockers))
    return {
        "status": "SESSION_COUNTED" if not blockers else "SESSION_NOT_COUNTED",
        "counted": not blockers,
        "session_date_ist": evidence.get("session_date_ist"),
        "natural_no_trade": entries == 0 and not blockers,
        "complete_trade_lifecycle": entries is not None and entries > 0 and not blockers,
        "natural_entry_observed": entries is not None and entries > 0 and not blockers,
        "natural_exit_observed": natural_exit and not blockers,
        "natural_exit_reasons": sorted(natural_reasons) if natural_exit and not blockers else [],
        "eod_completed": evidence.get("eod_completed") is True,
        "daily_accounting_reconciled": evidence.get("daily_accounting_reconciled") is True,
        "dhan_primary_data_observed": evidence.get("dhan_primary_data_observed") is True,
        "zerodha_fallback_observed": evidence.get("zerodha_fallback_observed") is True,
        "blockers": blockers,
    }


def classify_automated_observation(evidence: Any, *, expected_digest: str) -> dict[str, Any]:
    contract = session_evidence_contract(evidence, expected_digest=expected_digest)
    blockers = list(contract["blockers"])
    if isinstance(evidence, dict):
        if evidence.get("session_mode") != "AUTOMATED_OBSERVATION":
            blockers.append("NOT_AUTOMATED_OBSERVATION")
        orders = evidence.get("orders_count")
        entries = evidence.get("entries_count")
        if isinstance(orders, int) and not isinstance(orders, bool) and orders != 0:
            blockers.append("OBSERVATION_CREATED_ORDERS")
        if isinstance(entries, int) and not isinstance(entries, bool) and entries != 0:
            blockers.append("OBSERVATION_CREATED_ENTRIES")
    return {
        "status": "AUTOMATED_OBSERVATION_RECORDED" if not blockers else "AUTOMATED_OBSERVATION_REJECTED",
        "counted": False,
        "blockers": sorted(set(blockers)),
    }


def summary_from_classifications(classified: list[dict[str, Any]]) -> dict[str, Any]:
    normalized = [row for row in classified if isinstance(row, dict)]
    counted = [row for row in normalized if row.get("counted") is True]
    distinct_dates = sorted({str(row.get("session_date_ist")) for row in counted if row.get("session_date_ist")})
    natural_no_trade = any(row.get("natural_no_trade") is True for row in counted)
    lifecycle = any(row.get("complete_trade_lifecycle") is True for row in counted)
    natural_entry = any(row.get("natural_entry_observed") is True for row in counted)
    natural_exit = any(row.get("natural_exit_observed") is True for row in counted)
    eod = any(row.get("eod_completed") is True for row in counted)
    accounting = bool(counted) and all(row.get("daily_accounting_reconciled") is True for row in counted)
    dhan_primary = any(row.get("dhan_primary_data_observed") is True for row in counted)
    zerodha_fallback = any(row.get("zerodha_fallback_observed") is True for row in counted)
    rollover = len(distinct_dates) >= 2 and accounting
    return {
        "counted_sessions": len(counted),
        "distinct_dates": distinct_dates,
        "minimum_five_distinct_dates": len(distinct_dates) >= 5,
        "natural_no_trade_present": natural_no_trade,
        "complete_trade_lifecycle_present": lifecycle,
        "natural_entry_present": natural_entry,
        "natural_exit_present": natural_exit,
        "eod_present": eod,
        "daily_accounting_reconciled": accounting,
        "next_day_rollover_verified": rollover,
        "dhan_primary_evidence_present": dhan_primary,
        "zerodha_fallback_evidence_present": zerodha_fallback,
        "phase6_evidence_complete": (
            len(distinct_dates) >= 5
            and natural_no_trade
            and lifecycle
            and natural_entry
            and natural_exit
            and eod
            and accounting
            and rollover
            and dhan_primary
            and zerodha_fallback
        ),
        "classifications": normalized,
    }


def counted_session_summary(rows: list[dict[str, Any]], *, expected_digest: str) -> dict[str, Any]:
    return summary_from_classifications(
        [classify_supervised_session(row, expected_digest=expected_digest) for row in rows]
    )


def validate_supervised_session_index(
    index: Any,
    *,
    expected_digest: str,
    root: Path = CAMPAIGN_ROOT,
) -> dict[str, Any]:
    blockers: list[str] = []
    if not isinstance(index, dict) or not isinstance(index.get("sessions"), list):
        return {"ok": False, "blockers": ["PHASE6_SESSION_INDEX_INVALID"], "summary": {}}
    if index.get("runtime_source_digest") != expected_digest:
        blockers.append("PHASE6_INDEX_SOURCE_DIGEST_MISMATCH")
    classifications: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    seen_dates: set[str] = set()
    for entry in index["sessions"]:
        if not isinstance(entry, dict) or entry.get("runtime_source_digest") != expected_digest:
            continue
        session_id = str(entry.get("session_id") or "")
        session_date = str(entry.get("session_date_ist") or "")
        if not session_id or session_id in seen_ids or not session_date or session_date in seen_dates:
            blockers.append("PHASE6_INDEX_SESSION_IDENTITY_DUPLICATE_OR_MISSING")
            continue
        seen_ids.add(session_id)
        seen_dates.add(session_date)
        expected_path = (root / "completiond/sessions" / session_date / "post-session-summary.json").resolve()
        try:
            report_path = require_external_path(Path(str(entry.get("report_path") or "")), root=root)
            report = read_json(report_path, {}, root=root)
        except (ArchitectureError, OSError):
            blockers.append(f"PHASE6_REPORT_UNAVAILABLE:{session_id}")
            continue
        expected_hash = str(entry.get("report_sha256") or "")
        classification = report.get("classification") if isinstance(report, dict) else None
        if (
            report_path != expected_path
            or not expected_hash
            or sha256_file(report_path) != expected_hash
            or report.get("session_id") != session_id
            or report.get("session_date_ist") != session_date
            or report.get("runtime_source_digest") != expected_digest
            or report.get("paper_only") is not True
            or not isinstance(classification, dict)
            or classification != entry.get("classification")
        ):
            blockers.append(f"PHASE6_REPORT_BINDING_INVALID:{session_id}")
            continue
        classifications.append(classification)
    summary = summary_from_classifications(classifications)
    if index.get("summary") != summary:
        blockers.append("PHASE6_INDEX_SUMMARY_MISMATCH")
    return {"ok": not blockers, "blockers": sorted(set(blockers)), "summary": summary}
