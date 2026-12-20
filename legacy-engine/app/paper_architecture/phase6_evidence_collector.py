from __future__ import annotations

import json
import os
import stat
from pathlib import Path
from typing import Any

from .common import ArchitectureError, CAMPAIGN_ROOT, REPOSITORY_ROOT, parse_timestamp, read_json
from .phase6_post_session import build_post_session_report
from .phase6_supervision import validate_supervision_record
from .phase6_calendar import validate_market_date
from .common import IST


MAX_SESSION_STATE_BYTES = 2 * 1024 * 1024
MAX_CYCLE_HISTORY_BYTES = 16 * 1024 * 1024
ALLOWED_PRODUCTION_EVIDENCE = {
    (REPOSITORY_ROOT / "data/paper_session_state.json").absolute(),
    (REPOSITORY_ROOT / "data/paper_session_cycles.jsonl").absolute(),
}


def _approved_evidence_path(path: Path) -> Path:
    candidate = Path(os.path.abspath(path))
    if candidate not in ALLOWED_PRODUCTION_EVIDENCE:
        raise ArchitectureError("SESSION_EVIDENCE_PATH_NOT_APPROVED")
    current = Path(candidate.anchor)
    for component in candidate.parts[1:]:
        current /= component
        if current.is_symlink():
            raise ArchitectureError("SESSION_EVIDENCE_PATH_SYMLINK_REFUSED")
    return candidate


def _read_regular_json(path: Path, *, maximum_bytes: int) -> dict[str, Any]:
    resolved = _approved_evidence_path(path)
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        descriptor = os.open(resolved, flags)
    except FileNotFoundError:
        return {}
    try:
        info = os.fstat(descriptor)
        if not stat.S_ISREG(info.st_mode) or info.st_size > maximum_bytes:
            raise ArchitectureError("SESSION_EVIDENCE_FILE_UNSAFE")
        raw = os.read(descriptor, maximum_bytes + 1)
        if len(raw) > maximum_bytes:
            raise ArchitectureError("SESSION_EVIDENCE_FILE_OVERSIZED")
        value = json.loads(raw.decode("utf-8"))
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise ArchitectureError("SESSION_EVIDENCE_JSON_INVALID") from exc
    finally:
        os.close(descriptor)
    return value if isinstance(value, dict) else {}


def _read_cycle_rows(path: Path, *, started_at_utc: str) -> list[dict[str, Any]]:
    try:
        resolved = _approved_evidence_path(path)
    except ArchitectureError as exc:
        if str(exc) == "SESSION_EVIDENCE_PATH_NOT_APPROVED":
            raise ArchitectureError("SESSION_CYCLE_PATH_NOT_APPROVED") from exc
        raise
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        descriptor = os.open(resolved, flags)
    except FileNotFoundError:
        return []
    try:
        info = os.fstat(descriptor)
        if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_CYCLE_HISTORY_BYTES:
            raise ArchitectureError("SESSION_CYCLE_FILE_UNSAFE")
        raw = b""
        while len(raw) <= MAX_CYCLE_HISTORY_BYTES:
            chunk = os.read(descriptor, min(65_536, MAX_CYCLE_HISTORY_BYTES + 1 - len(raw)))
            if not chunk:
                break
            raw += chunk
        if len(raw) > MAX_CYCLE_HISTORY_BYTES:
            raise ArchitectureError("SESSION_CYCLE_FILE_OVERSIZED")
    finally:
        os.close(descriptor)
    started = parse_timestamp(started_at_utc)
    if started is None:
        raise ArchitectureError("SESSION_START_TIMESTAMP_INVALID")
    rows: list[dict[str, Any]] = []
    for line in raw.decode("utf-8").splitlines():
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ArchitectureError("SESSION_CYCLE_JSON_INVALID") from exc
        if not isinstance(row, dict):
            raise ArchitectureError("SESSION_CYCLE_ROW_INVALID")
        timestamp = parse_timestamp(row.get("timestamp"))
        if timestamp is None:
            raise ArchitectureError("SESSION_CYCLE_TIMESTAMP_INVALID")
        if timestamp >= started:
            rows.append(row)
    return rows


def _healthy_cycle(row: dict[str, Any]) -> bool:
    provider_state = str(row.get("provider_readiness_state") or "").upper()
    final30_state = str(row.get("final30_trade_data_status") or "").upper()
    try:
        ready_count = int(row.get("trade_data_ready_count"))
        minimum = int(row.get("min_trade_ready_final30"))
    except (TypeError, ValueError):
        return False
    return bool(
        provider_state in {"CORE_DATA_READY", "PROVIDER_READY", "PROVIDER_FRESH_ENOUGH"}
        and row.get("provider_entry_blocked") is not True
        and final30_state == "FINAL30_TRADE_DATA_READY"
        and minimum > 0
        and ready_count >= minimum
    )


def _cycle_in_market_session(row: dict[str, Any], target_date: str) -> bool:
    timestamp = parse_timestamp(row.get("timestamp"))
    if timestamp is None:
        return False
    local = timestamp.astimezone(IST)
    return (
        local.date().isoformat() == target_date
        and (9, 15) <= (local.hour, local.minute) <= (15, 30)
    )


def _reconciliation_result(payload: dict[str, Any], compact_key: str, nested_key: str) -> Any:
    if compact_key in payload:
        return payload.get(compact_key)
    nested = payload.get(nested_key)
    return nested.get("result") if isinstance(nested, dict) else None


def build_runtime_session_evidence(
    *,
    start_result: dict[str, Any],
    reconciliation: dict[str, Any],
    state: dict[str, Any],
    cycles: list[dict[str, Any]],
    target_date: str,
    expected_digest: str,
    session_id: str,
) -> dict[str, Any]:
    """Build strict common evidence for supervised and pilot classifiers."""
    final_report = state.get("final_report") if isinstance(state.get("final_report"), dict) else {}
    lease = start_result.get("lease") if isinstance(start_result.get("lease"), dict) else {}
    orders = final_report.get("current_session_orders_placed")
    exits = final_report.get("paper_exits")
    cycles_run = final_report.get("cycles_run")
    healthy_cycles = sum(_healthy_cycle(row) for row in cycles)
    calendar = validate_market_date(target_date, require_current_date=False)
    valid_market_cycles = sum(_healthy_cycle(row) and _cycle_in_market_session(row, target_date) for row in cycles)
    reconciliation_matches = all(
        _reconciliation_result(reconciliation, compact, nested) == "MATCH"
        for compact, nested in (
            ("order_position_result", "order_position"),
            ("pnl_result", "pnl"),
            ("transition_idempotency_result", "transition_idempotency"),
            ("audit_journal_result", "audit_journal"),
        )
    )
    counts_valid = all(
        isinstance(value, int) and not isinstance(value, bool) and value >= 0
        for value in (orders, exits, cycles_run)
    )
    exit_quote_sources = sorted(
        {
            str(source).strip().lower()
            for row in cycles
            for source in (row.get("exit_quote_sources") if isinstance(row.get("exit_quote_sources"), list) else [])
            if str(source).strip()
        }
    )
    natural_exit_reasons = sorted(
        {
            str(reason).strip().upper()
            for row in cycles
            for reason in (
                row.get("natural_exit_reasons")
                if isinstance(row.get("natural_exit_reasons"), list)
                else []
            )
            if str(reason).strip().upper()
            in {"STOP_LOSS", "STOP_LOSS_GAP", "STOP_LOSS_BREACH_PROTECTION", "TARGET"}
        }
    )
    final_verdict = str(final_report.get("final_verdict") or "")
    runtime_generation = lease.get("generation")
    runtime_session_id = lease.get("session_id")
    process_identity = lease.get("process_identity")
    runtime_identity_bound = bool(
        runtime_generation is not None
        and runtime_session_id
        and process_identity
        and state.get("runtime_generation") == runtime_generation
        and state.get("runtime_session_id") == runtime_session_id
        and state.get("process_identity") == process_identity
    )
    cycle_identity_bound = bool(
        cycles
        and runtime_generation is not None
        and runtime_session_id
        and process_identity
        and all(
            row.get("runtime_generation") == runtime_generation
            and row.get("runtime_session_id") == runtime_session_id
            and row.get("process_identity") == process_identity
            for row in cycles
        )
    )
    dhan_primary_observed = any(
        _healthy_cycle(row)
        and str(row.get("provider_readiness_state") or "").upper() == "CORE_DATA_READY"
        for row in cycles
    )
    return {
        "session_id": session_id,
        "session_date_ist": target_date,
        # Preserve the digest attested by the start critical section.  The
        # classifier compares this value with ``expected_digest``; copying the
        # expectation here would conceal a source-change mismatch.
        "runtime_source_digest": start_result.get("runtime_source_digest"),
        "startup_status": "STARTED" if start_result.get("launched") is True else "NOT_STARTED",
        "shutdown_status": "CLEAN" if final_verdict in {
            "PAPER_SESSION_STOPPED_OPERATOR",
            "PAPER_SESSION_STOPPED_MARKET_CLOSED",
            "PAPER_SESSION_EOD_RECONCILED",
        } and not final_report.get("errors") else "NOT_CLEAN",
        "paper_only": start_result.get("paper_only") is True,
        "live_order_path_called": start_result.get("real_broker_order_path_called"),
        "monitor_owner_verified": bool(start_result.get("lease_bound") and lease.get("generation") and lease.get("process_identity")),
        "market_calendar_valid": calendar["ok"],
        "runtime_during_valid_market_session": valid_market_cycles > 0,
        "runtime_identity_bound": runtime_identity_bound,
        "cycle_identity_bound": cycle_identity_bound,
        "cycle_evidence_complete": bool(
            counts_valid
            and runtime_identity_bound
            and cycle_identity_bound
            and len(cycles) == cycles_run
        ),
        "dhan_primary_data_observed": dhan_primary_observed,
        "zerodha_fallback_observed": any(row.get("zerodha_fallback_exit_quote_used") is True for row in cycles),
        "natural_paper_exit_observed": bool(natural_exit_reasons),
        "natural_exit_reasons": natural_exit_reasons,
        "exit_quote_sources": exit_quote_sources,
        "eod_completed": final_verdict == "PAPER_SESSION_EOD_RECONCILED",
        "daily_accounting_reconciled": _reconciliation_result(reconciliation, "pnl_result", "pnl") == "MATCH",
        "cycles_run": cycles_run if counts_valid else None,
        "healthy_data_cycles": healthy_cycles,
        "orders_count": orders if counts_valid else None,
        "entries_count": orders if counts_valid else None,
        "exits_count": exits if counts_valid else None,
        "natural_no_trade": bool(counts_valid and orders == 0 and healthy_cycles > 0),
        "order_position_exit_pnl_audit_complete": bool(counts_valid and orders > 0 and exits >= orders and reconciliation_matches),
        "pnl_idempotent": _reconciliation_result(reconciliation, "pnl_result", "pnl") == "MATCH" and _reconciliation_result(reconciliation, "transition_idempotency_result", "transition_idempotency") == "MATCH",
        "no_duplicate_economic_events": _reconciliation_result(reconciliation, "transition_idempotency_result", "transition_idempotency") == "MATCH",
        "entry_exit_event_provenance_valid": _reconciliation_result(reconciliation, "timestamp_date_result", "timestamp_date") == "MATCH" and _reconciliation_result(reconciliation, "audit_journal_result", "audit_journal") == "MATCH",
        "cycle_evidence_rows": len(cycles),
    }


def collect_supervised_session_report(
    *,
    session_root: Path,
    target_date: str,
    expected_digest: str,
    controller_id: str,
    session_number: int,
    session_id: str,
    started_at_utc: str,
    reconciliation_path: Path,
    supervision_path: Path,
    state_path: Path = REPOSITORY_ROOT / "data/paper_session_state.json",
    cycles_path: Path = REPOSITORY_ROOT / "data/paper_session_cycles.jsonl",
) -> dict[str, Any]:
    resolved_session_root = session_root.resolve()
    try:
        resolved_session_root.relative_to(CAMPAIGN_ROOT.resolve())
    except ValueError as exc:
        raise ArchitectureError("SESSION_REPORT_ROOT_OUTSIDE_CAMPAIGN") from exc
    start_result = read_json(resolved_session_root / "start-result.json", {}, root=CAMPAIGN_ROOT)
    permit = read_json(resolved_session_root / "permit.json", {}, root=CAMPAIGN_ROOT)
    reconciliation = read_json(reconciliation_path, {}, root=CAMPAIGN_ROOT)
    supervision = read_json(supervision_path, {}, root=CAMPAIGN_ROOT)
    state = _read_regular_json(state_path, maximum_bytes=MAX_SESSION_STATE_BYTES)
    cycles = _read_cycle_rows(cycles_path, started_at_utc=started_at_utc)
    supervision_gate = validate_supervision_record(
        supervision,
        target_date=target_date,
        candidate_digest=expected_digest,
        controller_id=controller_id,
        session_number=session_number,
    )
    burn_result = start_result.get("burn_in_permit")
    burn_result = burn_result if isinstance(burn_result, dict) else {}
    consumed_permit = burn_result.get("permit")
    consumed_permit = consumed_permit if isinstance(consumed_permit, dict) else {}
    expected_root = (CAMPAIGN_ROOT / "completiond/sessions" / target_date).resolve()
    permit_verified = bool(
        resolved_session_root == expected_root
        and permit.get("permit_id") == session_id
        and permit.get("authorization") == f"OPERATOR_AUTHORIZATION: RUN_SUPERVISED_PAPER_SESSION_{session_number}"
        and permit.get("operator_confirmation") == "OPERATOR_CONFIRMATION: PRESENT_AND_MONITORING"
        and permit.get("emergency_stop_ready") == "OPERATOR_EMERGENCY_STOP_READY: YES"
        and permit.get("session_date_ist") == target_date
        and permit.get("controller_id") == controller_id
        and permit.get("expected_runtime_source_digest") == expected_digest
        and start_result.get("permit_id") == session_id
        and start_result.get("session_number") == session_number
        and start_result.get("target_session_date") == target_date
        and burn_result.get("ok") is True
        and burn_result.get("status") == "BURN_IN_PERMIT_ACCEPTED"
        and consumed_permit.get("permit_id") == session_id
        and consumed_permit.get("runtime_source_digest") == expected_digest
    )
    evidence = {
        **build_runtime_session_evidence(
            start_result=start_result,
            reconciliation=reconciliation,
            state=state,
            cycles=cycles,
            target_date=target_date,
            expected_digest=expected_digest,
            session_id=session_id,
        ),
        "session_mode": "SUPERVISED",
        "operator_supervision_verified": supervision_gate["ok"] and permit_verified,
    }
    return build_post_session_report(
        evidence,
        reconciliation,
        expected_digest=expected_digest,
        output_path=resolved_session_root / "post-session-summary.json",
    )
