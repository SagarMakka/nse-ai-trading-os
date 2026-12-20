from __future__ import annotations

import html
import json
import re
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.history_retention import tail_jsonl_path
from app.paperclip_manifest import CANONICAL_PAPERCLIP_AGENTS
from app.paperclip_agent_truth import RUNTIME_EXECUTED_CORE_NAMES
from app.paperclip_agent_os import (
    CP2_CANONICAL_AGENTS,
    CP2_COUNCIL_SIZE,
    cp2_canonical_agent_ids,
    legacy_agents_ignored_note,
)
from app.paperclip_shadow_store import (
    latest_fact_packet,
    latest_verdict,
    latest_votes,
    latest_signed_verdict,
    latest_validation_result,
)
from app.paperclip_entry_gate_store import (
    read_latest_gate_check,
    read_latest_gate_decision,
)
from app.paperclip_runtime_gate_audit import (
    read_latest_runtime_gate_policy_decision,
    read_latest_runtime_gate_policy_check,
)
from app.paperclip_shadow_runtime_audit import (
    read_latest_shadow_runtime_wiring_decision,
)
from app.paperclip_shadow_evaluation_store import (
    read_latest_shadow_evaluation_report,
)
from app.paperclip_runtime_observation_store import (
    read_latest_runtime_observation_report,
)
from app.paperclip_human_review_store import (
    read_latest_human_review_decision,
)
from app.paperclip_execution_design_store import (
    read_latest_execution_design_decision,
    read_latest_execution_authority_contract,
    read_latest_execution_safety_contract,
)
from app.paperclip_entry_recommendation_store import (
    read_latest_entry_recommendation,
    read_latest_entry_recommendation_contract,
)
from app.paperclip_entry_veto_store import (
    read_latest_veto,
    read_latest_veto_contract,
)
from app.paperclip_order_dry_run_store import (
    read_latest_dry_run_envelope,
    read_latest_dry_run_contract,
)
from app.paperclip_order_dry_run_bridge_audit import (
    read_latest_bridge_context,
    read_latest_bridge_audit,
)
from app.paperclip_paper_execution_adapter_store import (
    read_latest_adapter_contract,
    read_latest_null_adapter,
    read_latest_readiness_preview,
    read_latest_adapter_package,
)
from app.storage import get_state_root
from app.war_room_os import DEFAULT_AGENT_REGISTRY, REPORTING_CHAIN

_AUTHORITATIVE_COUNT = sum(1 for a in CANONICAL_PAPERCLIP_AGENTS if a["runtime_status"] == "AUTHORITATIVE")
_REGISTRY_ONLY_COUNT = sum(1 for a in CANONICAL_PAPERCLIP_AGENTS if a["runtime_status"] == "REGISTRY_ONLY")
_DISABLED_COUNT = sum(1 for a in CANONICAL_PAPERCLIP_AGENTS if a["runtime_status"] == "DISABLED_FOR_TRADING")
_ADVISORY_COUNT = sum(1 for a in CANONICAL_PAPERCLIP_AGENTS if a["runtime_status"] == "ADVISORY_ONLY")
_MANIFEST_TOTAL = len(CANONICAL_PAPERCLIP_AGENTS)
_RUNTIME_CORE_COUNT = len(RUNTIME_EXECUTED_CORE_NAMES)
_CP2_COUNCIL_AGENT_IDS = cp2_canonical_agent_ids()


PROJECT_ROOT = Path(__file__).resolve().parent.parent
# Compatibility override for tests/embedders.  The normal path is resolved per
# read so an explicit simulation state context cannot diverge from the stores.
DATA_DIR: Path | None = None


def _data_dir() -> Path:
    return Path(DATA_DIR) if DATA_DIR is not None else get_state_root()

_SECRET_KEY_PARTS = (
    ".env",
    "access_token",
    "api_key",
    "authorization",
    "client_id",
    "credential",
    "env_content",
    "password",
    "secret",
)
_SECRET_TEXT = re.compile(
    r"(?i)(authorization|bearer|dhan_access_token|dhan_client_id|api[_-]?key|password|secret|\.env)"
)


def _read_json(name: str, default: Any) -> Any:
    """Read runtime state without creating, repairing, locking, or writing files."""
    try:
        return json.loads((_data_dir() / name).read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return default


def _read_last_json_line(name: str, default: Any) -> Any:
    rows = tail_jsonl_path(_data_dir() / name, limit=1)
    if not rows:
        return default
    return rows[-1]


def _collect_secret_values(value: Any) -> set[str]:
    found: set[str] = set()
    if isinstance(value, dict):
        for key, item in value.items():
            normalized = str(key).lower()
            if normalized != "credentials_printed" and any(part in normalized for part in _SECRET_KEY_PARTS):
                if isinstance(item, str) and item:
                    found.add(item)
            else:
                found.update(_collect_secret_values(item))
    elif isinstance(value, (list, tuple)):
        for item in value:
            found.update(_collect_secret_values(item))
    return found


def _sanitize(value: Any, secret_values: set[str]) -> Any:
    if isinstance(value, dict):
        sanitized: dict[str, Any] = {}
        for key, item in value.items():
            normalized = str(key).lower()
            if normalized != "credentials_printed" and any(part in normalized for part in _SECRET_KEY_PARTS):
                continue
            sanitized[str(key)] = _sanitize(item, secret_values)
        return sanitized
    if isinstance(value, list):
        return [_sanitize(item, secret_values) for item in value]
    if isinstance(value, tuple):
        return [_sanitize(item, secret_values) for item in value]
    if isinstance(value, str):
        if _SECRET_TEXT.search(value) or any(secret and secret in value for secret in secret_values):
            return "[REDACTED]"
    return value


def sanitize_dashboard_data(value: Any) -> Any:
    """Remove secret-shaped keys and redact credential-shaped string values."""
    return _sanitize(value, _collect_secret_values(value))


def _bool(value: Any, default: bool = False) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "on", "enabled", "running"}
    if value is None:
        return default
    return bool(value)


def _list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def _dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _first(source: dict[str, Any], *names: str, default: Any = None) -> Any:
    for name in names:
        if source.get(name) is not None:
            return source[name]
    return default


def _git_value(*args: str) -> str:
    try:
        return subprocess.run(
            ["git", *args],
            cwd=PROJECT_ROOT,
            check=True,
            capture_output=True,
            text=True,
            timeout=2,
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return "UNKNOWN"


def _paper_positions(rows: Any) -> list[dict[str, Any]]:
    positions = []
    for row in _list(rows):
        item = _dict(row)
        positions.append(
            {
                "symbol": _first(item, "symbol", "trading_symbol", default="UNKNOWN"),
                "direction": _first(item, "direction", "side", "transaction_type", default="UNKNOWN"),
                "entry": _first(item, "entry", "entry_price", "average_price"),
                "sl": _first(item, "sl", "stop_loss", "stop_loss_price"),
                "target": _first(item, "target", "target_price"),
                "qty": _first(item, "qty", "quantity", "net_qty", default=0),
                "current_pnl": _first(item, "current_pnl", "unrealized_pnl", "pnl"),
                "strategy": _first(item, "strategy", "strategy_name", default="UNKNOWN"),
            }
        )
    return positions


def _agent_hierarchy(cached_rows: list[Any]) -> list[dict[str, Any]]:
    cached_by_name = {
        str(row.get("agent_name")): row
        for row in cached_rows
        if isinstance(row, dict) and row.get("agent_name")
    }
    hierarchy = []
    for base in DEFAULT_AGENT_REGISTRY:
        name = str(base["agent_name"])
        cached = cached_by_name.get(name, {})
        hierarchy.append(
            {
                "agent_name": name,
                "department": base.get("department"),
                "role": base.get("role"),
                "hierarchy_level": base.get("hierarchy_level"),
                "reports_to": cached.get("reports_to", REPORTING_CHAIN.get(name)),
                "activation_type": base.get("activation_type"),
                "status": cached.get("status", "NOT_REPORTED"),
            }
        )
    return hierarchy


def _cp2_shadow_section() -> dict[str, Any]:
    fp = latest_fact_packet()
    vd = latest_verdict()
    vt = latest_votes()
    fp_available = fp is not None
    vd_available = vd is not None

    vote_summary: dict[str, int] = {}
    if vt:
        for v in vt:
            vote_type = v.get("vote", "UNKNOWN")
            vote_summary[vote_type] = vote_summary.get(vote_type, 0) + 1

    return {
        "cp2_status": "SHADOW_ONLY",
        "council_size": CP2_COUNCIL_SIZE,
        "canonical_agents": [
            {
                "agent_id": a["agent_id"],
                "agent_name": a["agent_name"],
                "role": a["role"],
            }
            for a in CP2_CANONICAL_AGENTS
        ],
        "canonical_agent_ids": sorted(list(_CP2_COUNCIL_AGENT_IDS)),
        "fact_packet_available": fp_available,
        "fact_id": fp.get("fact_id") if fp_available else None,
        "fact_hash": fp.get("fact_hash") if fp_available else None,
        "verdict_available": vd_available,
        "verdict_action": vd.get("action") if vd_available else None,
        "verdict_id": vd.get("verdict_id") if vd_available else None,
        "veto_agents": vd.get("veto_agents", []) if vd_available else [],
        "blocking_agents": vd.get("blocking_agents", []) if vd_available else [],
        "quorum_met": vd.get("quorum_result", {}).get("quorum_met") if vd_available else None,
        "vote_summary": vote_summary,
        "legacy_ui_agents": {
            "status": "IGNORED_FOR_RUNTIME_AUTHORITY",
            "note": (
                "Old recovered Paperclip UI records (approximately 41) are preserved "
                "for audit only and are not part of the CP2 Paperclip Agent OS council. "
                "Legacy agents cannot vote in CP2 shadow proceedings."
            ),
        },
        "safety_disclaimer": (
            "CP2 is SHADOW_ONLY. No orders can be placed, no exits can be executed, "
            "no halts can be set from CP2 shadow verdicts. "
            "All votes have action_effect=NONE."
        ),
    }


def _cp3_protocol_section() -> dict[str, Any]:
    signed = latest_signed_verdict()
    vr = latest_validation_result()
    signed_avail = signed is not None
    vr_avail = vr is not None

    return {
        "cp3_status": "SHADOW_VALIDATION_ONLY",
        "signature_available": signed_avail,
        "signature_key_id": signed.get("signature_key_id") if signed_avail else None,
        "signature_algorithm": signed.get("signature_algorithm") if signed_avail else None,
        "signer_id": signed.get("signer_id") if signed_avail else None,
        "signed_payload_hash": signed.get("signed_payload_hash") if signed_avail else None,
        "nonce_hash": signed.get("nonce_hash") if signed_avail else None,
        "validation_available": vr_avail,
        "validation_valid": vr.get("valid") if vr_avail else None,
        "validation_status": vr.get("status") if vr_avail else None,
        "validation_reasons": vr.get("reason_codes", []) if vr_avail else [],
        "validation_warnings": vr.get("warnings", []) if vr_avail else [],
        "action_effect": signed.get("action_effect") if signed_avail else "NONE",
        "runtime_authority": "DISABLED",
        "note": (
            "CP3 is SHADOW_VALIDATION_ONLY. Fixture HMAC-SHA256 proves protocol "
            "shape and replay protection for local tests only. "
            "Production Paperclip authority requires protected signing-key provisioning "
            "and CP4/CP5 enforcement work."
        ),
    }


def _cp4_entry_gate_section() -> dict[str, Any]:
    check = read_latest_gate_check()
    decision = read_latest_gate_decision()
    check_avail = check is not None
    decision_avail = decision is not None

    return {
        "cp4_status": "FOUNDATION_ONLY",
        "runtime_authority": "DISABLED_BY_DEFAULT",
        "gate_check_available": check_avail,
        "fact_id": check.get("fact_id") if check_avail else None,
        "fact_hash": check.get("fact_hash") if check_avail else None,
        "gate_decision_available": decision_avail,
        "decision_allowed": decision.get("allowed") if decision_avail else None,
        "decision_mode": decision.get("mode") if decision_avail else None,
        "decision_status": decision.get("status") if decision_avail else None,
        "decision_verdict_id": decision.get("verdict_id") if decision_avail else None,
        "decision_candidate_id": decision.get("candidate_id") if decision_avail else None,
        "decision_fact_hash": decision.get("fact_hash") if decision_avail else None,
        "decision_blockers": decision.get("blockers", []) if decision_avail else [],
        "nonce_consumed": decision.get("consumed_nonce", False) if decision_avail else False,
        "legacy_41": {
            "status": "IGNORED_FOR_RUNTIME_AUTHORITY",
            "note": (
                "Legacy Paperclip UI agents (approximately 41 records) are preserved for audit only "
                "and are IGNORED_FOR_RUNTIME_AUTHORITY. No legacy agent can vote in CP2/CP4 proceedings."
            ),
        },
        "note": (
            "CP4 is ENTRY_GATE_FOUNDATION_ONLY. No entry path is blocked by default. "
            "Gate mode DISABLED preserves existing behavior. SHADOW_VALIDATE reports would-block "
            "without enforcement. REQUIRED blocks without a valid signed entry verdict. "
            "No production runtime authority is enabled."
        ),
    }


def _cp5_agent_bridge_gate_section() -> dict[str, Any]:
    return {
        "cp5_status": "DEFAULT_DISABLED_HOOK",
        "hook_location": "app.agent_bridge.approve_candidate_and_execute",
        "hook_type": "default_disabled",
        "hook_parameter": "gate_config",
        "default_mode": "DISABLED",
        "runtime_authority": "DISABLED_BY_DEFAULT",
        "note": (
            "CP5 injects a minimal default-disabled Entry Gate hook inside "
            "approve_candidate_and_execute(). When gate_config is None (the default), "
            "the gate is DISABLED and existing behavior is unchanged. "
            "When gate_config is provided with SHADOW_VALIDATE mode, the gate runs in "
            "observe-only mode. When gate_config is provided with REQUIRED mode, "
            "a missing/invalid verdict blocks the paper entry. "
            "No production runtime authority is enabled by default."
        ),
    }


def _cp6_runtime_gate_wiring_section() -> dict[str, Any]:
    latest = read_latest_runtime_gate_policy_decision()
    avail = latest is not None
    return {
        "cp6_status": "POLICY_READY",
        "default_mode": "DISABLED",
        "runtime_authority": "DISABLED_BY_DEFAULT",
        "production_required_mode": "NOT_AVAILABLE_IN_CP6",
        "policy_decision_available": avail,
        "latest_policy_mode": latest.get("mode") if avail else None,
        "latest_effective_mode": latest.get("effective_bridge_gate_mode") if avail else None,
        "latest_status": latest.get("status") if avail else None,
        "latest_candidate_id": latest.get("candidate_id") if avail else None,
        "latest_symbol": latest.get("symbol") if avail else None,
        "latest_blockers": latest.get("blockers", []) if avail else [],
        "dry_run": latest.get("dry_run", True) if avail else True,
        "fixture_mode": latest.get("fixture_mode", False) if avail else False,
        "legacy_41": {
            "status": "IGNORED_FOR_RUNTIME_AUTHORITY",
            "note": "Legacy Paperclip UI agents remain ignored for runtime authority in CP6.",
        },
        "note": (
            "CP6 implements a controlled runtime gate wiring policy/resolver layer. "
            "Default mode is DISABLED. SHADOW_VALIDATE requires complete context. "
            "REQUIRED_TEST_ONLY requires explicit test authorization. "
            "No production runtime authority is enabled. "
            "No production REQUIRED mode is available in CP6. "
            "The resolver does not wire runtime sessions — it only produces a config "
            "that future CP7+ code may use."
        ),
    }


def _cp7_shadow_runtime_wiring_section() -> dict[str, Any]:
    latest = read_latest_shadow_runtime_wiring_decision()
    avail = latest is not None
    return {
        "cp7_status": "SHADOW_WIRING_READY",
        "default_mode": "DISABLED",
        "runtime_authority": "DISABLED_BY_DEFAULT",
        "blocking": "DISABLED",
        "production_required_mode": "NOT_AVAILABLE_IN_CP7",
        "wiring_decision_available": avail,
        "latest_shadow_mode": latest.get("mode") if avail else None,
        "latest_would_block": latest.get("would_block", False) if avail else False,
        "latest_allowed_to_continue": latest.get("allowed_to_continue", True) if avail else True,
        "latest_candidate_id": latest.get("candidate_id") if avail else None,
        "latest_symbol": latest.get("symbol") if avail else None,
        "latest_blockers": latest.get("blockers", []) if avail else [],
        "latest_warnings": latest.get("warnings", []) if avail else [],
        "dry_run": latest.get("dry_run", True) if avail else True,
        "legacy_41": {
            "status": "IGNORED_FOR_RUNTIME_AUTHORITY",
            "note": "Legacy Paperclip UI agents remain ignored for runtime authority in CP7.",
        },
        "note": (
            "CP7 implements controlled SHADOW runtime wiring for the Paperclip Entry Gate. "
            "Default mode is DISABLED. SHADOW_VALIDATE never blocks, never consumes nonce, "
            "and never enables runtime authority. SHADOW_VALIDATE produces a gate_config for "
            "the CP5 agent_bridge hook in observe-only mode. "
            "REQUIRED mode is not available in CP7. "
            "No production runtime authority is enabled. "
            "No blocking gate is enabled."
        ),
    }


def _cp8_shadow_evaluation_section() -> dict[str, Any]:
    report = read_latest_shadow_evaluation_report()
    report_avail = report is not None
    summary = report.get("summary", {}) if report_avail else {}
    governance = report.get("governance_decision", {}) if report_avail else {}
    return {
        "cp8_status": "EVALUATION_READY" if report_avail else "NO_REPORT",
        "runtime_authority": "DISABLED_BY_DEFAULT",
        "production_required_mode": "NOT_AVAILABLE_IN_CP8",
        "blocking": "DISABLED",
        "enforcement": "DISABLED",
        "report_available": report_avail,
        "event_count": summary.get("event_count", 0) if report_avail else 0,
        "valid_event_count": summary.get("valid_event_count", 0) if report_avail else 0,
        "invalid_event_count": summary.get("invalid_event_count", 0) if report_avail else 0,
        "safety_violation_count": summary.get("safety_violation_count", 0) if report_avail else 0,
        "would_block_rate": summary.get("would_block_rate", 0.0) if report_avail else 0.0,
        "binding_anomaly_count": summary.get("binding_anomaly_count", 0) if report_avail else 0,
        "outcome_coverage_count": summary.get("outcome_coverage_count", 0) if report_avail else 0,
        "outcome_coverage_rate": summary.get("outcome_coverage_rate", 0.0) if report_avail else 0.0,
        "promotion_blockers": summary.get("promotion_blockers", []) if report_avail else [],
        "governance_eligible": governance.get("eligible", False) if report_avail else False,
        "governance_status": governance.get("status", "NO_REPORT") if report_avail else "NO_REPORT",
        "governance_confidence_score": governance.get("confidence_score", 0.0) if report_avail else 0.0,
        "legacy_41": {
            "status": "IGNORED_FOR_RUNTIME_AUTHORITY",
            "note": "Legacy Paperclip UI agents remain ignored for runtime authority in CP8.",
        },
        "note": (
            "CP8 implements SHADOW evaluation and promotion governance for the "
            "Paperclip Entry Gate. This section is display-only. "
            "No production runtime authority is enabled. "
            "No blocking is enabled. "
            "No enforcement is enabled. "
            "Automatic promotion is not possible from CP8."
        ),
    }


def _cp9_runtime_observation_section() -> dict[str, Any]:
    report = read_latest_runtime_observation_report()
    report_avail = report is not None
    return {
        "cp9_status": "OBSERVATION_READY" if report_avail else "NO_REPORT",
        "runtime_authority": "DISABLED_BY_DEFAULT",
        "production_required_mode": "NOT_AVAILABLE_IN_CP9",
        "blocking": "DISABLED",
        "enforcement": "DISABLED",
        "automatic_promotion_enabled": False,
        "runtime_authority_enabled": False,
        "production_required_enabled": False,
        "blocking_enabled": False,
        "required_mode_enabled": False,
        "enforcement_enabled": False,
        "paperclip_can_execute_orders": False,
        "paperclip_can_execute_exits": False,
        "paperclip_can_execute_halts": False,
        "order_execution_changed": False,
        "exit_execution_changed": False,
        "halt_execution_changed": False,
        "report_available": report_avail,
        "observation_mode": report.get("mode", "") if report_avail else "",
        "observation_status": report.get("status", "") if report_avail else "",
        "observation_warnings": list(report.get("warnings", [])) if report_avail else [],
        "observation_blockers": list(report.get("blockers", [])) if report_avail else [],
        "observation_would_block": report.get("would_block_if_enforced", False) if report_avail else False,
        "evaluation_event_count": report.get("evaluation_event_count", 0) if report_avail else 0,
        "governance_status": report.get("governance_status", "") if report_avail else "",
        "governance_eligible": report.get("governance_eligible", False) if report_avail else False,
        "legacy_41": {
            "status": "IGNORED_FOR_RUNTIME_AUTHORITY",
            "note": "Legacy Paperclip UI agents remain ignored for runtime authority in CP9.",
        },
        "note": (
            "CP9 adds a controlled SHADOW observation layer for runtime-like candidate observations. "
            "This section is display-only. "
            "No production runtime authority is enabled. "
            "No blocking is enabled. "
            "No enforcement is enabled. "
            "Automatic promotion is not possible from CP9."
        ),
    }


def _cp10_human_review_section() -> dict[str, Any]:
    decision = read_latest_human_review_decision()
    decision_avail = decision is not None
    common_false = {
        "runtime_authority_enabled": False,
        "production_required_enabled": False,
        "blocking_enabled": False,
        "required_mode_enabled": False,
        "enforcement_enabled": False,
        "automatic_promotion_enabled": False,
        "runtime_config_mutated": False,
        "session_loop_wired": False,
        "paperclip_can_execute_orders": False,
        "paperclip_can_execute_exits": False,
        "paperclip_can_execute_halts": False,
        "broker_path_reached": False,
        "order_executed": False,
        "exit_executed": False,
        "halt_executed": False,
        "order_execution_changed": False,
        "exit_execution_changed": False,
        "halt_execution_changed": False,
    }
    if not decision_avail:
        return {
            "cp10_status": "NO_REPORT",
            "mode": "DISABLED",
            "runtime_authority": "DISABLED_BY_DEFAULT",
            "production_required_mode": "NOT_AVAILABLE_IN_CP10",
            "blocking": "DISABLED",
            "enforcement": "DISABLED",
            "automatic_promotion": "DISABLED",
            "runtime_config_mutation": "DISABLED",
            "session_loop_wiring": "DISABLED",
            "human_approval": "NOT_APPLICABLE",
            "review_ready": False,
            "human_approval_recorded": False,
            "approved_for_next_checkpoint_only": False,
            "review_id": None,
            "dossier_id": None,
            "evidence_sources": [],
            "blockers": [],
            "warnings": [],
            "recommended_next_step": None,
            "legacy_41": {
                "status": "IGNORED_FOR_RUNTIME_AUTHORITY",
                "note": "Legacy Paperclip UI agents remain ignored for runtime authority in CP10.",
            },
            "note": (
                "CP10 implements a human-review promotion gate and evidence dossier system. "
                "This section is display-only. "
                "No production runtime authority is enabled. "
                "No REQUIRED mode is available in CP10. "
                "No blocking is enabled. "
                "No enforcement is enabled. "
                "Automatic promotion is not possible from CP10."
            ),
            **common_false,
        }
    status = str(decision.get("status", "NO_REPORT"))
    mode = str(decision.get("mode", "REVIEW_ONLY"))
    review_ready = bool(decision.get("review_ready", False))
    human_approval_recorded = bool(decision.get("human_approval_recorded", False))
    approved_next = bool(decision.get("approved_for_next_checkpoint_only", False))

    if human_approval_recorded and approved_next:
        human_approval_text = "NEXT_CHECKPOINT_ONLY"
    elif human_approval_recorded and not approved_next:
        human_approval_text = "REJECTED"
    else:
        human_approval_text = "NOT_APPROVED"

    return {
        "cp10_status": status,
        "mode": mode,
        "runtime_authority": "DISABLED_BY_DEFAULT",
        "production_required_mode": "NOT_AVAILABLE_IN_CP10",
        "blocking": "DISABLED",
        "enforcement": "DISABLED",
        "automatic_promotion": "DISABLED",
        "runtime_config_mutation": "DISABLED",
        "session_loop_wiring": "DISABLED",
        "human_approval": human_approval_text,
        "review_ready": review_ready,
        "human_approval_recorded": human_approval_recorded,
        "approved_for_next_checkpoint_only": approved_next,
        "review_id": decision.get("review_id"),
        "dossier_id": None,
        "evidence_sources": [decision.get("evidence_summary", {}).get("source", "cached")] if decision.get("evidence_summary") else [],
        "blockers": list(decision.get("blockers", [])),
        "warnings": list(decision.get("warnings", [])),
        "recommended_next_step": decision.get("recommended_next_step"),
        "legacy_41": {
            "status": "IGNORED_FOR_RUNTIME_AUTHORITY",
            "note": "Legacy Paperclip UI agents remain ignored for runtime authority in CP10.",
        },
        "note": (
            "CP10 implements a human-review promotion gate and evidence dossier system. "
            "This section is display-only. "
            "No production runtime authority is enabled. "
            "No REQUIRED mode is available in CP10. "
            "No blocking is enabled. "
            "No enforcement is enabled. "
            "Automatic promotion is not possible from CP10."
        ),
        **common_false,
    }


def _cp11_execution_design_section() -> dict[str, Any]:
    decision = read_latest_execution_design_decision()
    contract = read_latest_execution_authority_contract()
    safety = read_latest_execution_safety_contract()
    decision_avail = decision is not None
    contract_avail = contract is not None
    safety_avail = safety is not None
    common_false = {
        "runtime_authority_enabled": False,
        "paperclip_paper_execution_enabled": False,
        "production_required_enabled": False,
        "blocking_enabled": False,
        "required_mode_enabled": False,
        "enforcement_enabled": False,
        "automatic_promotion_enabled": False,
        "runtime_config_mutated": False,
        "session_loop_wired": False,
        "agent_bridge_modified": False,
        "broker_path_modified": False,
        "paperclip_can_execute_orders": False,
        "paperclip_can_execute_exits": False,
        "paperclip_can_execute_halts": False,
        "broker_path_reached": False,
        "order_executed": False,
        "exit_executed": False,
        "halt_executed": False,
        "order_execution_changed": False,
        "exit_execution_changed": False,
        "halt_execution_changed": False,
        "live_trading_enabled": False,
    }
    if not decision_avail:
        return {
            "cp11_status": "NO_REPORT",
            "mode": "DISABLED",
            "runtime_authority": "DISABLED_BY_DEFAULT",
            "paper_execution": "NOT_ENABLED_IN_CP11",
            "production_required_mode": "NOT_AVAILABLE_IN_CP11",
            "blocking": "DISABLED",
            "enforcement": "DISABLED",
            "automatic_promotion": "DISABLED",
            "runtime_config_mutation": "DISABLED",
            "session_loop_wiring": "DISABLED",
            "agent_bridge_change": "DISABLED",
            "broker_path_change": "DISABLED",
            "human_approval": "NOT_APPLICABLE",
            "design_ready": False,
            "human_approval_recorded": False,
            "approved_for_cp12_design_only": False,
            "design_id": None,
            "contract_id": None,
            "safety_contract_id": None,
            "evidence_sources": [],
            "blockers": [],
            "warnings": [],
            "recommended_next_step": None,
            "legacy_41": {
                "status": "IGNORED_FOR_RUNTIME_AUTHORITY",
                "note": "Legacy Paperclip UI agents remain ignored for runtime authority in CP11.",
            },
            "note": (
                "CP11 is a controlled PAPER execution design gate. "
                "This section is display-only. "
                "No production runtime authority is enabled. "
                "No PAPER execution is enabled in CP11. "
                "No REQUIRED mode is available in CP11. "
                "No blocking is enabled. "
                "No enforcement is enabled. "
                "Automatic promotion is not possible from CP11."
            ),
            **common_false,
        }
    status = str(decision.get("status", "NO_REPORT"))
    mode = str(decision.get("mode", "DESIGN_ONLY"))
    design_ready = bool(decision.get("design_ready", False))
    human_approval_recorded = bool(decision.get("human_approval_recorded", False))
    approved_cp12 = bool(decision.get("approved_for_cp12_design_only", False))

    if human_approval_recorded and approved_cp12:
        human_approval_text = "CP12_DESIGN_ONLY"
    elif human_approval_recorded and not approved_cp12:
        human_approval_text = "REJECTED"
    else:
        human_approval_text = "NOT_APPROVED"

    return {
        "cp11_status": status,
        "mode": mode,
        "runtime_authority": "DISABLED_BY_DEFAULT",
        "paper_execution": "NOT_ENABLED_IN_CP11",
        "production_required_mode": "NOT_AVAILABLE_IN_CP11",
        "blocking": "DISABLED",
        "enforcement": "DISABLED",
        "automatic_promotion": "DISABLED",
        "runtime_config_mutation": "DISABLED",
        "session_loop_wiring": "DISABLED",
        "agent_bridge_change": "DISABLED",
        "broker_path_change": "DISABLED",
        "human_approval": human_approval_text,
        "design_ready": design_ready,
        "human_approval_recorded": human_approval_recorded,
        "approved_for_cp12_design_only": approved_cp12,
        "design_id": decision.get("design_id"),
        "contract_id": contract.get("contract_id") if contract_avail else None,
        "safety_contract_id": safety.get("contract_id") if safety_avail else None,
        "evidence_sources": [decision.get("evidence_summary", {}).get("source", "cached")] if decision.get("evidence_summary") else [],
        "blockers": list(decision.get("blockers", [])),
        "warnings": list(decision.get("warnings", [])),
        "recommended_next_step": decision.get("recommended_next_step"),
        "legacy_41": {
            "status": "IGNORED_FOR_RUNTIME_AUTHORITY",
            "note": "Legacy Paperclip UI agents remain ignored for runtime authority in CP11.",
        },
        "note": (
            "CP11 is a controlled PAPER execution design gate. "
            "This section is display-only. "
            "No production runtime authority is enabled. "
            "No PAPER execution is enabled in CP11. "
            "No REQUIRED mode is available in CP11. "
            "No blocking is enabled. "
            "No enforcement is enabled. "
            "Automatic promotion is not possible from CP11."
        ),
        **common_false,
    }


def _cp12_entry_recommendation_section() -> dict[str, Any]:
    recommendation = read_latest_entry_recommendation()
    contract = read_latest_entry_recommendation_contract()
    rec_avail = recommendation is not None
    contract_avail = contract is not None
    common_false = {
        "runtime_authority_enabled": False,
        "paperclip_paper_execution_enabled": False,
        "paperclip_order_execution_enabled": False,
        "paper_order_execution_enabled": False,
        "live_order_execution_enabled": False,
        "production_required_enabled": False,
        "blocking_enabled": False,
        "required_mode_enabled": False,
        "enforcement_enabled": False,
        "automatic_promotion_enabled": False,
        "runtime_config_mutated": False,
        "session_loop_wired": False,
        "agent_bridge_modified": False,
        "broker_path_modified": False,
        "broker_path_reached": False,
        "paperclip_can_execute_orders": False,
        "paperclip_can_execute_exits": False,
        "paperclip_can_execute_halts": False,
        "order_executed": False,
        "exit_executed": False,
        "halt_executed": False,
        "order_execution_changed": False,
        "exit_execution_changed": False,
        "halt_execution_changed": False,
        "live_trading_enabled": False,
        "exit_authority_enabled": False,
        "halt_authority_enabled": False,
        "can_execute_order": False,
        "can_submit_to_broker": False,
        "can_mutate_runtime": False,
        "can_wire_session_loop": False,
        "python_veto_required": True,
    }
    if not rec_avail:
        return {
            "cp12_status": "NO_REPORT",
            "mode": "DISABLED",
            "runtime_authority": "DISABLED",
            "order_execution": "DISABLED",
            "paper_order_execution": "DISABLED",
            "live_order_execution": "DISABLED",
            "broker_call": "DISABLED",
            "dhan_call": "DISABLED",
            "required_mode": "NOT_AVAILABLE_IN_CP12",
            "blocking": "DISABLED",
            "enforcement": "DISABLED",
            "automatic_promotion": "DISABLED",
            "runtime_config_mutation": "DISABLED",
            "session_loop_wiring": "DISABLED",
            "agent_bridge_change": "DISABLED",
            "broker_path_change": "DISABLED",
            "exit_authority": "DISABLED",
            "halt_authority": "DISABLED",
            "python_veto": "REQUIRED",
            "final30_binding": "MISSING",
            "fact_packet_binding": "MISSING",
            "signed_verdict_binding": "MISSING",
            "recommendation_id": None,
            "symbol": None,
            "side": None,
            "evidence_hashes": [],
            "blockers": [],
            "warnings": [],
            "recommended_next_step": None,
            "legacy_41": {
                "status": "IGNORED_FOR_RUNTIME_AUTHORITY",
                "note": "Legacy Paperclip UI agents remain ignored for runtime authority in CP12.",
            },
            "note": (
                "CP12 is a controlled PAPER entry recommendation gate. "
                "This section is display-only. "
                "No production runtime authority is enabled. "
                "No order execution is enabled in CP12. "
                "No PAPER order execution is enabled. "
                "No live order execution is enabled. "
                "No broker call is made. "
                "No Dhan call is made. "
                "Python veto is required before any future action."
            ),
            **common_false,
        }
    status = str(recommendation.get("status", "NO_REPORT"))
    mode = str(recommendation.get("mode", "DISABLED"))
    symbol = str(recommendation.get("symbol", "")) or None
    side = str(recommendation.get("side", "NONE")) or None

    f30_binding = "VALID" if (recommendation.get("final30_hash") and recommendation.get("final30_symbols_hash")) else "INVALID"
    fact_binding = "VALID" if recommendation.get("fact_packet_hash") else "INVALID"
    sv_binding = "VALID" if (recommendation.get("signed_verdict_id") and recommendation.get("signed_verdict_hash")) else "INVALID"

    return {
        "cp12_status": status,
        "mode": mode,
        "runtime_authority": "DISABLED",
        "order_execution": "DISABLED",
        "paper_order_execution": "DISABLED",
        "live_order_execution": "DISABLED",
        "broker_call": "DISABLED",
        "dhan_call": "DISABLED",
        "required_mode": "NOT_AVAILABLE_IN_CP12",
        "blocking": "DISABLED",
        "enforcement": "DISABLED",
        "automatic_promotion": "DISABLED",
        "runtime_config_mutation": "DISABLED",
        "session_loop_wiring": "DISABLED",
        "agent_bridge_change": "DISABLED",
        "broker_path_change": "DISABLED",
        "exit_authority": "DISABLED",
        "halt_authority": "DISABLED",
        "python_veto": "REQUIRED",
        "final30_binding": f30_binding,
        "fact_packet_binding": fact_binding,
        "signed_verdict_binding": sv_binding,
        "recommendation_id": recommendation.get("recommendation_id"),
        "symbol": symbol,
        "side": side,
        "evidence_hashes": [
            recommendation.get("final30_hash", ""),
            recommendation.get("fact_packet_hash", ""),
            recommendation.get("signed_verdict_hash", ""),
        ],
        "blockers": list(recommendation.get("blockers", [])),
        "warnings": list(recommendation.get("warnings", [])),
        "recommended_next_step": recommendation.get("recommended_next_step"),
        "legacy_41": {
            "status": "IGNORED_FOR_RUNTIME_AUTHORITY",
            "note": "Legacy Paperclip UI agents remain ignored for runtime authority in CP12.",
        },
        "note": (
            "CP12 is a controlled PAPER entry recommendation gate. "
            "This section is display-only. "
            "No production runtime authority is enabled. "
            "No order execution is enabled in CP12. "
            "No PAPER order execution is enabled. "
            "No live order execution is enabled. "
            "No broker call is made. "
            "No Dhan call is made. "
            "Python veto is required before any future action."
        ),
        **common_false,
    }


def _cp13_entry_veto_section() -> dict[str, Any]:
    veto = read_latest_veto()
    contract = read_latest_veto_contract()
    veto_avail = veto is not None
    contract_avail = contract is not None
    common_false = {
        "runtime_authority_enabled": False,
        "paperclip_paper_execution_enabled": False,
        "paperclip_order_execution_enabled": False,
        "paper_order_execution_enabled": False,
        "live_order_execution_enabled": False,
        "production_required_enabled": False,
        "blocking_enabled": False,
        "required_mode_enabled": False,
        "enforcement_enabled": False,
        "automatic_promotion_enabled": False,
        "runtime_config_mutated": False,
        "session_loop_wired": False,
        "agent_bridge_modified": False,
        "broker_path_modified": False,
        "broker_path_reached": False,
        "broker_payload_created": False,
        "order_ticket_created": False,
        "paperclip_can_execute_orders": False,
        "paperclip_can_execute_exits": False,
        "paperclip_can_execute_halts": False,
        "order_executed": False,
        "exit_executed": False,
        "halt_executed": False,
        "order_execution_changed": False,
        "exit_execution_changed": False,
        "halt_execution_changed": False,
        "live_trading_enabled": False,
        "exit_authority_enabled": False,
        "halt_authority_enabled": False,
        "can_execute_order": False,
        "can_submit_to_broker": False,
        "can_mutate_runtime": False,
        "can_wire_session_loop": False,
        "python_veto_artifact_only": True,
    }
    if not veto_avail:
        return {
            "cp13_status": "NO_REPORT",
            "mode": "DISABLED",
            "runtime_authority": "DISABLED",
            "order_execution": "DISABLED",
            "paper_order_execution": "DISABLED",
            "live_order_execution": "DISABLED",
            "broker_call": "DISABLED",
            "dhan_call": "DISABLED",
            "broker_payload": "DISABLED",
            "order_ticket": "DISABLED",
            "required_mode": "NOT_AVAILABLE_IN_CP13",
            "blocking": "DISABLED",
            "enforcement": "DISABLED",
            "automatic_promotion": "DISABLED",
            "runtime_config_mutation": "DISABLED",
            "session_loop_wiring": "DISABLED",
            "agent_bridge_change": "DISABLED",
            "broker_path_change": "DISABLED",
            "exit_authority": "DISABLED",
            "halt_authority": "DISABLED",
            "python_veto_artifact": "NOT_CREATED",
            "final30_binding": "MISSING",
            "fact_packet_binding": "MISSING",
            "signed_verdict_binding": "MISSING",
            "veto_id": None,
            "symbol": None,
            "accept_means_cp14_dry_run_envelope_only": True,
            "blockers": [],
            "warnings": [],
            "recommended_next_step": None,
            "legacy_41": {
                "status": "IGNORED_FOR_RUNTIME_AUTHORITY",
                "note": "Legacy Paperclip UI agents remain ignored for runtime authority in CP13.",
            },
            "note": (
                "CP13 is a non-executing Python veto artifact gate. "
                "This section is display-only. "
                "No production runtime authority is enabled. "
                "No order execution is enabled in CP13. "
                "No broker payload is created. "
                "No order ticket is created. "
                "No broker call is made. "
                "No Dhan call is made. "
                "ACCEPT means CP14 dry-run-envelope eligibility only."
            ),
            **common_false,
        }
    status = str(veto.get("status", "NO_REPORT"))
    mode = str(veto.get("mode", "DISABLED"))
    symbol = str(veto.get("symbol", "")) or None

    f30_binding = "VALID" if veto.get("final30_hash") else "INVALID"
    fact_binding = "VALID" if veto.get("fact_packet_hash") else "INVALID"
    sv_binding = "VALID" if (veto.get("signed_verdict_id") and veto.get("signed_verdict_hash")) else "INVALID"

    return {
        "cp13_status": status,
        "mode": mode,
        "runtime_authority": "DISABLED",
        "order_execution": "DISABLED",
        "paper_order_execution": "DISABLED",
        "live_order_execution": "DISABLED",
        "broker_call": "DISABLED",
        "dhan_call": "DISABLED",
        "broker_payload": "DISABLED",
        "order_ticket": "DISABLED",
        "required_mode": "NOT_AVAILABLE_IN_CP13",
        "blocking": "DISABLED",
        "enforcement": "DISABLED",
        "automatic_promotion": "DISABLED",
        "runtime_config_mutation": "DISABLED",
        "session_loop_wiring": "DISABLED",
        "agent_bridge_change": "DISABLED",
        "broker_path_change": "DISABLED",
        "exit_authority": "DISABLED",
        "halt_authority": "DISABLED",
        "python_veto_artifact": "CREATED" if veto_avail else "NOT_CREATED",
        "final30_binding": f30_binding,
        "fact_packet_binding": fact_binding,
        "signed_verdict_binding": sv_binding,
        "veto_id": veto.get("veto_id"),
        "symbol": symbol,
        "accept_means_cp14_dry_run_envelope_only": True,
        "evidence_hashes": [
            veto.get("final30_hash", ""),
            veto.get("fact_packet_hash", ""),
            veto.get("signed_verdict_hash", ""),
        ],
        "blockers": list(veto.get("blockers", [])),
        "warnings": list(veto.get("warnings", [])),
        "recommended_next_step": veto.get("recommended_next_step"),
        "legacy_41": {
            "status": "IGNORED_FOR_RUNTIME_AUTHORITY",
            "note": "Legacy Paperclip UI agents remain ignored for runtime authority in CP13.",
        },
        "note": (
            "CP13 is a non-executing Python veto artifact gate. "
            "This section is display-only. "
            "No production runtime authority is enabled. "
            "No order execution is enabled in CP13. "
            "No broker payload is created. "
            "No order ticket is created. "
            "No broker call is made. "
            "No Dhan call is made. "
            "ACCEPT means CP14 dry-run-envelope eligibility only."
        ),
        **common_false,
    }


def _cp14_order_dry_run_section() -> dict[str, Any]:
    envelope = read_latest_dry_run_envelope()
    contract = read_latest_dry_run_contract()
    env_avail = envelope is not None
    con_avail = contract is not None
    common_false = {
        "runtime_authority_enabled": False,
        "paperclip_paper_execution_enabled": False,
        "paperclip_order_execution_enabled": False,
        "paper_order_execution_enabled": False,
        "live_order_execution_enabled": False,
        "production_required_enabled": False,
        "blocking_enabled": False,
        "required_mode_enabled": False,
        "enforcement_enabled": False,
        "automatic_promotion_enabled": False,
        "runtime_config_mutated": False,
        "session_loop_wired": False,
        "agent_bridge_modified": False,
        "broker_path_modified": False,
        "broker_path_reached": False,
        "broker_payload_created": False,
        "broker_payload_allowed": False,
        "broker_payload_submittable": False,
        "order_ticket_created": False,
        "order_ticket_allowed": False,
        "order_ticket_submittable": False,
        "paper_broker_called": False,
        "paperclip_can_execute_orders": False,
        "paperclip_can_execute_exits": False,
        "paperclip_can_execute_halts": False,
        "order_executed": False,
        "exit_executed": False,
        "halt_executed": False,
        "order_execution_changed": False,
        "exit_execution_changed": False,
        "halt_execution_changed": False,
        "live_trading_enabled": False,
        "exit_authority_enabled": False,
        "halt_authority_enabled": False,
        "can_execute_order": False,
        "can_submit_to_broker": False,
        "broker_payload_schema_present": False,
        "broker_route_present": False,
        "broker_method_present": False,
        "executable_quantity_present": False,
        "executable_price_present": False,
        "order_type_present": False,
    }
    if not env_avail:
        return {
            "cp14_status": "NO_REPORT",
            "mode": "DISABLED",
            "dry_run_envelope_only": True,
            "non_executing": True,
            "non_submittable": True,
            "broker_payload_forbidden": True,
            "order_ticket_forbidden": True,
            "accepted_for_cp15_design_only": False,
            "runtime_authority": "DISABLED",
            "order_execution": "DISABLED",
            "paper_order_execution": "DISABLED",
            "live_order_execution": "DISABLED",
            "broker_call": "DISABLED",
            "dhan_call": "DISABLED",
            "envelope_id": None,
            "symbol": None,
            "side": None,
            "cp13_veto_id": None,
            "cp12_recommendation_id": None,
            "blockers": [],
            "warnings": [],
            "recommended_next_step": None,
            "legacy_41": {
                "status": "IGNORED_FOR_RUNTIME_AUTHORITY",
                "note": "Legacy Paperclip UI agents remain ignored for runtime authority in CP14.",
            },
            "note": (
                "CP14 is a non-executing, non-submittable PAPER order dry-run envelope. "
                "This section is display-only. "
                "No production runtime authority is enabled. "
                "No order execution is enabled in CP14. "
                "No broker payload is created. "
                "No order ticket is created. "
                "No broker call is made. "
                "No Dhan call is made. "
                "READY means CP15 default-disabled bridge design only."
            ),
            **common_false,
        }
    status = str(envelope.get("status", "NO_REPORT"))
    mode = str(envelope.get("mode", "DISABLED"))
    ready_for_cp15_design = (
        status == "DRY_RUN_ENVELOPE_READY_FOR_CP15_DESIGN_ONLY"
        and mode == "DRY_RUN_ENVELOPE_ONLY"
    )
    symbol = str(envelope.get("symbol", "")) or None
    side = str(envelope.get("side", "")) or None
    return {
        "cp14_status": status,
        "mode": mode,
        "dry_run_envelope_only": True,
        "non_executing": True,
        "non_submittable": True,
        "broker_payload_forbidden": True,
        "order_ticket_forbidden": True,
        "accepted_for_cp15_design_only": ready_for_cp15_design,
        "contract_id": contract.get("contract_id") if con_avail else None,
        "runtime_authority": "DISABLED",
        "order_execution": "DISABLED",
        "paper_order_execution": "DISABLED",
        "live_order_execution": "DISABLED",
        "broker_call": "DISABLED",
        "dhan_call": "DISABLED",
        "envelope_id": envelope.get("envelope_id"),
        "symbol": symbol,
        "side": side,
        "cp13_veto_id": envelope.get("cp13_veto_id"),
        "cp12_recommendation_id": envelope.get("cp12_recommendation_id"),
        "blockers": list(envelope.get("blocker_codes", [])),
        "warnings": list(envelope.get("warnings", [])),
        "recommended_next_step": envelope.get("recommended_next_step"),
        "legacy_41": {
            "status": "IGNORED_FOR_RUNTIME_AUTHORITY",
            "note": "Legacy Paperclip UI agents remain ignored for runtime authority in CP14.",
        },
        "note": (
            "CP14 is a non-executing, non-submittable PAPER order dry-run envelope. "
            "This section is display-only. "
            "No production runtime authority is enabled. "
            "No order execution is enabled in CP14. "
            "No broker payload is created. "
            "No order ticket is created. "
            "No broker call is made. "
            "No Dhan call is made. "
            "READY means CP15 default-disabled bridge design only."
        ),
        **common_false,
    }


def _cp15_order_dry_run_bridge_section() -> dict[str, Any]:
    ctx = read_latest_bridge_context()
    audit = read_latest_bridge_audit()
    ctx_avail = ctx is not None
    audit_avail = audit is not None

    common_false = {
        "runtime_authority_enabled": False,
        "paperclip_paper_execution_enabled": False,
        "paperclip_order_execution_enabled": False,
        "paper_order_execution_enabled": False,
        "live_order_execution_enabled": False,
        "production_required_enabled": False,
        "blocking_enabled": False,
        "required_mode_enabled": False,
        "enforcement_enabled": False,
        "automatic_promotion_enabled": False,
        "runtime_config_mutated": False,
        "session_loop_wired": False,
        "agent_bridge_execution_enabled": False,
        "agent_bridge_default_behavior_changed": False,
        "broker_path_modified": False,
        "broker_path_reached": False,
        "broker_payload_created": False,
        "broker_payload_allowed": False,
        "broker_payload_submittable": False,
        "order_ticket_created": False,
        "order_ticket_allowed": False,
        "order_ticket_submittable": False,
        "paper_broker_called": False,
        "broker_called": False,
        "dhan_called": False,
        "provider_called": False,
        "paperclip_can_execute_orders": False,
        "paperclip_can_execute_exits": False,
        "paperclip_can_execute_halts": False,
        "order_executed": False,
        "exit_executed": False,
        "halt_executed": False,
        "order_execution_changed": False,
        "exit_execution_changed": False,
        "halt_execution_changed": False,
        "live_trading_enabled": False,
        "exit_authority_enabled": False,
        "halt_authority_enabled": False,
        "can_submit_to_broker": False,
        "can_execute_order": False,
    }

    if not ctx_avail and not audit_avail:
        return {
            "cp15_status": "NO_REPORT",
            "mode": "DISABLED",
            "default_enabled": False,
            "audit_only": True,
            "allowed_to_continue": True,
            "can_influence_order_decision": False,
            "order_execution": "DISABLED",
            "paper_order_execution": "DISABLED",
            "live_order_execution": "DISABLED",
            "broker_payload": "DISABLED",
            "order_ticket": "DISABLED",
            "broker_call": "DISABLED",
            "paper_broker_call": "DISABLED",
            "dhan_call": "DISABLED",
            "runtime_authority": "DISABLED",
            "required_mode": "NOT_AVAILABLE_IN_CP15",
            "blocking": "DISABLED",
            "enforcement": "DISABLED",
            "automatic_promotion": "DISABLED",
            "runtime_config_mutation": "DISABLED",
            "session_loop_wiring": "DISABLED",
            "agent_bridge_execution_change": "DISABLED",
            "broker_path_change": "DISABLED",
            "exit_authority": "DISABLED",
            "halt_authority": "DISABLED",
            "attached_means": "AUDIT_ONLY_CONTEXT",
            "ready_means": "CP16_TEST_ONLY_ADAPTER_DESIGN_ONLY",
            "cp14_envelope_binding": "MISSING",
            "cp13_veto_binding": "MISSING",
            "cp12_recommendation_binding": "MISSING",
            "final30_binding": "MISSING",
            "fact_packet_binding": "MISSING",
            "signed_verdict_binding": "MISSING",
            "context_id": None,
            "audit_id": None,
            "cp14_envelope_id": None,
            "cp13_veto_id": None,
            "cp12_recommendation_id": None,
            "symbol": None,
            "side": None,
            "blockers": [],
            "warnings": [],
            "next_step": None,
            "legacy_41": {
                "status": "IGNORED_FOR_RUNTIME_AUTHORITY",
                "note": "Legacy Paperclip UI agents remain ignored for runtime authority in CP15.",
            },
            "note": (
                "CP15 is a default-disabled, audit-only Agent Bridge dry-run hook. "
                "This section is display-only. "
                "No production runtime authority is enabled. "
                "No order execution is enabled in CP15. "
                "No broker payload is created. "
                "No order ticket is created. "
                "No broker call is made. "
                "No Dhan call is made. "
                "Attached means audit-only context. "
                "READY means CP16 test-only adapter design only."
            ),
            **common_false,
        }

    ctx_mode = str(ctx.get("mode", "DISABLED")) if ctx_avail else "DISABLED"
    ctx_status = str(ctx.get("status", "NO_REPORT")) if ctx_avail else "NO_REPORT"
    outcome = str(audit.get("outcome", "NO_REPORT")) if audit_avail else "NO_REPORT"
    status = outcome if outcome != "NO_REPORT" else ctx_status

    attached = (
        ctx_avail
        and audit_avail
        and ctx_mode == "AUDIT_ONLY"
        and ctx_status == "AUDIT_ATTACHED_DRY_RUN_CONTEXT_ONLY"
        and outcome == "AUDIT_ATTACHED_DRY_RUN_CONTEXT_ONLY"
    )

    f30_binding = "VALID" if (attached and ctx.get("final30_hash")) else "INVALID"
    fact_binding = "VALID" if (attached and ctx.get("fact_packet_hash")) else "INVALID"
    sv_binding = "VALID" if (attached and ctx.get("signed_verdict_id") and ctx.get("signed_verdict_hash")) else "INVALID"
    cp13_binding = "VALID" if (attached and ctx.get("cp13_veto_id")) else "INVALID"
    cp12_binding = "VALID" if (attached and ctx.get("cp12_recommendation_id")) else "INVALID"
    cp14_binding = "VALID" if (attached and ctx.get("cp14_envelope_id")) else "INVALID"

    return {
        "cp15_status": status,
        "mode": ctx_mode,
        "default_enabled": False,
        "audit_only": True,
        "allowed_to_continue": True,
        "can_influence_order_decision": False,
        "order_execution": "DISABLED",
        "paper_order_execution": "DISABLED",
        "live_order_execution": "DISABLED",
        "broker_payload": "DISABLED",
        "order_ticket": "DISABLED",
        "broker_call": "DISABLED",
        "paper_broker_call": "DISABLED",
        "dhan_call": "DISABLED",
        "runtime_authority": "DISABLED",
        "required_mode": "NOT_AVAILABLE_IN_CP15",
        "blocking": "DISABLED",
        "enforcement": "DISABLED",
        "automatic_promotion": "DISABLED",
        "runtime_config_mutation": "DISABLED",
        "session_loop_wiring": "DISABLED",
        "agent_bridge_execution_change": "DISABLED",
        "broker_path_change": "DISABLED",
        "exit_authority": "DISABLED",
        "halt_authority": "DISABLED",
        "attached_means": "AUDIT_ONLY_CONTEXT",
        "ready_means": "CP16_TEST_ONLY_ADAPTER_DESIGN_ONLY",
        "cp14_envelope_binding": cp14_binding,
        "cp13_veto_binding": cp13_binding,
        "cp12_recommendation_binding": cp12_binding,
        "final30_binding": f30_binding,
        "fact_packet_binding": fact_binding,
        "signed_verdict_binding": sv_binding,
        "context_id": ctx.get("context_id") if ctx_avail else None,
        "audit_id": audit.get("audit_id") if audit_avail else None,
        "cp14_envelope_id": ctx.get("cp14_envelope_id") if ctx_avail else None,
        "cp13_veto_id": ctx.get("cp13_veto_id") if ctx_avail else None,
        "cp12_recommendation_id": ctx.get("cp12_recommendation_id") if ctx_avail else None,
        "symbol": ctx.get("symbol") if ctx_avail else None,
        "side": ctx.get("side") if ctx_avail else None,
        "blockers": list(ctx.get("blocker_codes", [])) if ctx_avail else [],
        "warnings": list(ctx.get("warnings", [])) if ctx_avail else [],
        "next_step": ctx.get("next_step") if ctx_avail else None,
        "legacy_41": {
            "status": "IGNORED_FOR_RUNTIME_AUTHORITY",
            "note": "Legacy Paperclip UI agents remain ignored for runtime authority in CP15.",
        },
        "note": (
            "CP15 is a default-disabled, audit-only Agent Bridge dry-run hook. "
            "This section is display-only. "
            "No production runtime authority is enabled. "
            "No order execution is enabled in CP15. "
            "No broker payload is created. "
            "No order ticket is created. "
            "No broker call is made. "
            "No Dhan call is made. "
            "Attached means audit-only context. "
            "READY means CP16 test-only adapter design only."
        ),
        **common_false,
    }


def _cp16_paper_execution_adapter_section() -> dict[str, Any]:
    contract = read_latest_adapter_contract()
    null_adapter = read_latest_null_adapter()
    preview = read_latest_readiness_preview()
    pkg = read_latest_adapter_package()
    contract_avail = contract is not None
    null_avail = null_adapter is not None
    preview_avail = preview is not None

    common_false = {
        "runtime_authority_enabled": False,
        "paperclip_paper_execution_enabled": False,
        "paperclip_order_execution_enabled": False,
        "paper_order_execution_enabled": False,
        "live_order_execution_enabled": False,
        "production_required_enabled": False,
        "blocking_enabled": False,
        "required_mode_enabled": False,
        "enforcement_enabled": False,
        "automatic_promotion_enabled": False,
        "runtime_config_mutated": False,
        "session_loop_wired": False,
        "agent_bridge_execution_enabled": False,
        "agent_bridge_default_behavior_changed": False,
        "broker_path_modified": False,
        "broker_path_reached": False,
        "broker_payload_created": False,
        "broker_payload_allowed": False,
        "broker_payload_submittable": False,
        "order_ticket_created": False,
        "order_ticket_allowed": False,
        "order_ticket_submittable": False,
        "paper_broker_called": False,
        "broker_called": False,
        "dhan_called": False,
        "provider_called": False,
        "paperclip_can_execute_orders": False,
        "paperclip_can_execute_exits": False,
        "paperclip_can_execute_halts": False,
        "order_executed": False,
        "exit_executed": False,
        "halt_executed": False,
        "order_execution_changed": False,
        "exit_execution_changed": False,
        "halt_execution_changed": False,
        "live_trading_enabled": False,
        "exit_authority_enabled": False,
        "halt_authority_enabled": False,
        "can_submit_to_broker": False,
        "can_execute_order": False,
    }

    if not contract_avail and not null_avail and not preview_avail:
        return {
            "cp16_status": "NO_REPORT",
            "mode": "DISABLED",
            "default_enabled": False,
            "fixture_only": True,
            "null_adapter_only": True,
            "readiness_preview_only": True,
            "can_execute_order": "FALSE",
            "can_submit_to_broker": "FALSE",
            "paper_order_execution": "DISABLED",
            "live_order_execution": "DISABLED",
            "broker_payload": "DISABLED",
            "order_ticket": "DISABLED",
            "executable_quantity": "DISABLED",
            "executable_price": "DISABLED",
            "order_type": "DISABLED",
            "broker_call": "DISABLED",
            "paper_broker_call": "DISABLED",
            "dhan_call": "DISABLED",
            "provider_call": "DISABLED",
            "runtime_authority": "DISABLED",
            "required_mode": "NOT_AVAILABLE_IN_CP16",
            "blocking": "DISABLED",
            "enforcement": "DISABLED",
            "automatic_promotion": "DISABLED",
            "runtime_config_mutation": "DISABLED",
            "session_loop_wiring": "DISABLED",
            "agent_bridge_change": "DISABLED",
            "broker_path_change": "DISABLED",
            "exit_authority": "DISABLED",
            "halt_authority": "DISABLED",
            "ready_means": "CP17_FIXTURE_ONLY_REHEARSAL_DESIGN_ONLY",
            "cp15_bridge_binding": "MISSING",
            "cp14_envelope_binding": "MISSING",
            "cp13_veto_binding": "MISSING",
            "cp12_recommendation_binding": "MISSING",
            "final30_binding": "MISSING",
            "fact_packet_binding": "MISSING",
            "signed_verdict_binding": "MISSING",
            "contract_id": None,
            "preview_id": None,
            "symbol": None,
            "side": None,
            "blockers": [],
            "warnings": [],
            "next_step": None,
            "legacy_41": {
                "status": "IGNORED_FOR_RUNTIME_AUTHORITY",
                "note": "Legacy Paperclip UI agents remain ignored for runtime authority in CP16.",
            },
            "note": (
                "CP16 is a test-only PAPER execution null-adapter design. "
                "This section is display-only. "
                "No production runtime authority is enabled. "
                "No order execution is enabled in CP16. "
                "No broker payload is created. "
                "No order ticket is created. "
                "No broker call is made. "
                "No Dhan call is made. "
                "READY means CP17 fixture-only rehearsal design only."
            ),
            **common_false,
        }

    c_status = str(contract.get("status", "NO_REPORT")) if contract_avail else "NO_REPORT"
    c_mode = str(contract.get("mode", "DISABLED")) if contract_avail else "DISABLED"

    ready = c_status == "NULL_ADAPTER_READY_FOR_CP17_FIXTURE_REHEARSAL_ONLY"

    cp15_binding = "VALID" if (ready and contract.get("cp15_bridge_context_id")) else "INVALID"
    cp14_binding = "VALID" if (ready and contract.get("cp14_envelope_id")) else "INVALID"
    cp13_binding = "VALID" if (ready and contract.get("cp13_veto_id")) else "INVALID"
    cp12_binding = "VALID" if (ready and contract.get("cp12_recommendation_id")) else "INVALID"
    f30_binding = "VALID" if (ready and contract.get("final30_hash")) else "INVALID"
    fact_binding = "VALID" if (ready and contract.get("fact_packet_hash")) else "INVALID"
    sv_binding = "VALID" if (ready and contract.get("signed_verdict_id")) else "INVALID"

    return {
        "cp16_status": c_status,
        "mode": c_mode,
        "default_enabled": False,
        "fixture_only": True,
        "null_adapter_only": True,
        "readiness_preview_only": True,
        "can_execute_order": "FALSE",
        "can_submit_to_broker": "FALSE",
        "paper_order_execution": "DISABLED",
        "live_order_execution": "DISABLED",
        "broker_payload": "DISABLED",
        "order_ticket": "DISABLED",
        "executable_quantity": "DISABLED",
        "executable_price": "DISABLED",
        "order_type": "DISABLED",
        "broker_call": "DISABLED",
        "paper_broker_call": "DISABLED",
        "dhan_call": "DISABLED",
        "provider_call": "DISABLED",
        "runtime_authority": "DISABLED",
        "required_mode": "NOT_AVAILABLE_IN_CP16",
        "blocking": "DISABLED",
        "enforcement": "DISABLED",
        "automatic_promotion": "DISABLED",
        "runtime_config_mutation": "DISABLED",
        "session_loop_wiring": "DISABLED",
        "agent_bridge_change": "DISABLED",
        "broker_path_change": "DISABLED",
        "exit_authority": "DISABLED",
        "halt_authority": "DISABLED",
        "ready_means": "CP17_FIXTURE_ONLY_REHEARSAL_DESIGN_ONLY",
        "cp15_bridge_binding": cp15_binding,
        "cp14_envelope_binding": cp14_binding,
        "cp13_veto_binding": cp13_binding,
        "cp12_recommendation_binding": cp12_binding,
        "final30_binding": f30_binding,
        "fact_packet_binding": fact_binding,
        "signed_verdict_binding": sv_binding,
        "contract_id": contract.get("contract_id") if contract_avail else None,
        "preview_id": preview.get("preview_id") if preview_avail else None,
        "symbol": contract.get("symbol") if contract_avail else None,
        "side": contract.get("side") if contract_avail else None,
        "blockers": list(contract.get("blocker_codes", [])) if contract_avail else [],
        "warnings": list(contract.get("warnings", [])) if contract_avail else [],
        "next_step": contract.get("next_step") if contract_avail else None,
        "legacy_41": {
            "status": "IGNORED_FOR_RUNTIME_AUTHORITY",
            "note": "Legacy Paperclip UI agents remain ignored for runtime authority in CP16.",
        },
        "note": (
            "CP16 is a test-only PAPER execution null-adapter design. "
            "This section is display-only. "
            "No production runtime authority is enabled. "
            "No order execution is enabled in CP16. "
            "No broker payload is created. "
            "No order ticket is created. "
            "No broker call is made. "
            "No Dhan call is made. "
            "READY means CP17 fixture-only rehearsal design only."
        ),
        **common_false,
    }


def build_dashboard_status() -> dict[str, Any]:
    daily = _dict(_read_json("daily_state.json", {}))
    positions_raw = _read_json("positions.json", [])
    orders = _list(_read_json("orders.json", []))
    final30 = _dict(_read_json("final_30_candidates.json", {}))
    final30_today = _dict(_read_json("final_30_today.json", {}))
    paper_session = _dict(_read_json("paper_session_state.json", {}))
    latest_cycle = _dict(_read_last_json_line("paper_session_cycles.jsonl", {}))
    war_session = _dict(_read_json("war_room_session.json", {}))
    decision = _dict(_read_json("war_room_decision_board.json", {}))
    agent_registry = _list(_read_json("war_room_agent_registry.json", []))
    auto_approval = _dict(_read_json("war_room_paper_auto_approval.json", {}))
    healer = _dict(_read_json("auto_healer_status.json", {}))
    provider = _dict(_read_json("dhan_market_snapshot.json", {}))
    provider_state = _dict(_read_json("dhan_provider_state.json", {}))
    market_supervisor = _dict(_read_json("market_open_supervisor_state.json", {}))
    universe = _dict(_read_json("active_universe_today.json", {}))
    scan = _dict(_read_json("universe_scan_snapshot.json", {}))
    state_health = _dict(_read_json("state_file_health.json", {}))
    runtime = _dict(_read_json("runtime_fingerprint.json", {}))

    trading_mode = str(runtime.get("trading_mode") or "PAPER").upper()
    live_order_enabled = _bool(auto_approval.get("live_order_enabled"), _bool(runtime.get("live_order_enabled")))
    allow_live_trading = _bool(auto_approval.get("allow_live_trading"), _bool(runtime.get("allow_live_trading")))
    broker_called = _bool(auto_approval.get("real_broker_order_path_called"))
    credentials_printed = _bool(auto_approval.get("credentials_printed"))
    live_not_allowed = trading_mode == "PAPER" and not live_order_enabled and not allow_live_trading
    safety_ok = live_not_allowed and not broker_called and not credentials_printed

    market_status = _first(
        market_supervisor,
        "calendar_status",
        "status",
        default=_first(decision, "market_status", default="UNKNOWN"),
    )
    market_open = _bool(market_supervisor.get("market_open"), str(market_status).upper() == "MARKET_OPEN")
    provider_status = _first(provider, "provider_status", default=_first(provider_state, "status", default="UNKNOWN"))
    provider_usable = _bool(provider.get("usable_for_strategy"))
    provider_ready = _bool(provider.get("data_ready_for_paper_cycle"), provider_usable)

    agent_rows = _agent_hierarchy(agent_registry)
    ready_agents = sum(1 for row in agent_rows if str(row.get("status", "")).upper() in {"READY", "ACTIVE", "RUNNING", "HEALTHY"})
    blocked_agents = sum(1 for row in agent_rows if str(row.get("status", "")).upper() in {"BLOCKED", "ERROR", "FAILED", "MARKET_CLOSED_BLOCKED"})
    agent_status = "READY" if agent_rows and blocked_agents == 0 else "BLOCKED" if blocked_agents else "UNKNOWN"

    symbols = _list(final30.get("symbols"))
    if not symbols:
        symbols = _list(universe.get("symbols"))[:30]
    paper_positions = _paper_positions(positions_raw)

    payload = {
        "header": {
            "title": "Paperclip AI / NSE Paper Trading Engine",
            "mode": "PAPER",
            "safety_status": "PAPER_ONLY_SAFE" if safety_ok else "BLOCKED",
            "server_time_utc": datetime.now(timezone.utc).isoformat(),
        },
        "system_safety": {
            "TRADING_MODE": trading_mode,
            "LIVE_NOT_ALLOWED": live_not_allowed,
            "live_order_enabled": live_order_enabled,
            "allow_live_trading": allow_live_trading,
            "real_broker_order_path_called": broker_called,
            "credentials_printed": credentials_printed,
            "state_file_health": state_health.get("state_file_health", "UNKNOWN"),
        },
        "nse_market_status": {
            "market_status": market_status,
            "market_open": market_open,
            "provider_status": provider_status,
            "provider_readiness_state": "READY" if provider_ready else "NOT_READY",
            "provider_trading_ready": provider_ready,
            "provider_validation_usable": provider_usable,
            "provider_cooldown_active": _bool(provider.get("cooldown_active")),
        },
        "final30": {
            "final_30_lock_status": final30_today.get("status", "UNKNOWN"),
            "final_30_count": final30.get("final_30_count", len(symbols)),
            "final_30_health": final30.get("final_30_health", "UNKNOWN"),
            "runtime_scan_symbols_count": final30.get("symbols_scanned", scan.get("scanned_count", 0)),
            "symbols": symbols,
        },
        "paper_session": {
            "tmux_session_state": "NOT_PROBED_READ_ONLY",
            "current_status": paper_session.get("status", "UNKNOWN"),
            "latest_cycle": latest_cycle.get("cycle_id") or latest_cycle.get("status") or "NONE",
            "paper_trades_today": _first(daily, "paper_trades", "trades", default=0),
            "current_session_orders_placed": len(orders),
            "open_positions_count": len(paper_positions),
            "paper_auto_approval": auto_approval.get("status", "STOPPED"),
            "no_new_entries_after": latest_cycle.get("no_new_entries_after", "15:10 IST"),
            "force_exit_after": latest_cycle.get("force_exit_after", "15:20 IST"),
        },
        "open_positions": paper_positions,
        "agents_war_room": {
            "war_room_session_active": _bool(war_session.get("active")),
            "war_room_phase": war_session.get("phase", decision.get("phase", "UNKNOWN")),
            "agent_status": agent_status,
            "total_agents": len(agent_rows),
            "ready_agents": ready_agents,
            "blocked_agents": blocked_agents,
            "final_decision": decision.get("final_decision", "NO_DECISION"),
            "no_trade_reason": decision.get("no_trade_reason") or decision.get("diagnostic_reason") or "NONE",
        },
        "agent_hierarchy": agent_rows,
        "auto_healer": {
            "auto_healer_status": healer.get("auto_healer_status", "UNKNOWN"),
            "health_classification": healer.get("health_classification", "UNKNOWN"),
            "day_state": healer.get("day_state", "UNKNOWN"),
            "current_blockers": _list(healer.get("current_blockers")),
            "last_heal_action": healer.get("last_heal_action", "NONE"),
            "last_heal_result": healer.get("last_heal_result", "NONE"),
            "escalation_required": _bool(healer.get("escalation_required")),
        },
        "scanner_universe": {
            "active_universe_count": universe.get("active_universe_count", len(_list(universe.get("symbols")))),
            "final30_count": final30.get("final_30_count", len(symbols)),
            "broad_universe_diagnostics": _dict(scan.get("broad_universe_diagnostics")),
            "not_scanned_by_design": scan.get("not_scanned_by_design_count", 0),
            "missing_ltp_informational": scan.get("missing_ltp_count", 0),
            "stale_ltp_informational": scan.get("stale_ltp_count", 0),
            "scan_status": universe.get("status", scan.get("scanner_diagnostics", "UNKNOWN")),
        },
        "paperclip_verdict_protocol": _cp3_protocol_section(),
        "paperclip_agent_os": _cp2_shadow_section(),
        "paperclip_entry_gate_cp4": _cp4_entry_gate_section(),
        "paperclip_agent_bridge_gate_cp5": _cp5_agent_bridge_gate_section(),
        "paperclip_runtime_gate_wiring_cp6": _cp6_runtime_gate_wiring_section(),
        "paperclip_shadow_runtime_wiring_cp7": _cp7_shadow_runtime_wiring_section(),
        "paperclip_shadow_evaluation_cp8": _cp8_shadow_evaluation_section(),
        "paperclip_runtime_observation_cp9": _cp9_runtime_observation_section(),
        "paperclip_human_review_promotion_gate_cp10": _cp10_human_review_section(),
        "paperclip_execution_design_gate_cp11": _cp11_execution_design_section(),
        "paperclip_entry_recommendation_cp12": _cp12_entry_recommendation_section(),
        "paperclip_entry_veto_cp13": _cp13_entry_veto_section(),
        "paperclip_order_dry_run_envelope_cp14": _cp14_order_dry_run_section(),
        "paperclip_agent_bridge_dry_run_hook_cp15": _cp15_order_dry_run_bridge_section(),
        "paperclip_paper_execution_adapter_cp16": _cp16_paper_execution_adapter_section(),
        "legacy_ui_clutter": {
            "status": "IGNORED_FOR_RUNTIME_AUTHORITY",
            "note": "Old recovered Paperclip UI records (approximately 41) are preserved for audit only. They are NOT runtime authority. Legacy agents cannot vote in CP2 shadow council.",
            "preservation_note": "Actual DB cleanup/removal is planned for CP9 only: backup -> read-only export -> classify -> human approval -> quarantine/delete.",
        },
        "agent_truth": {
            "source": "app.paperclip_manifest.py",
            "canonical_manifest_agents": _MANIFEST_TOTAL,
            "authoritative_manifest_agents": _AUTHORITATIVE_COUNT,
            "runtime_executed_core_agents": _RUNTIME_CORE_COUNT,
            "registry_only_agents": _REGISTRY_ONLY_COUNT,
            "disabled_for_trading": _DISABLED_COUNT,
            "advisory_only": _ADVISORY_COUNT,
            "note": (
                "The old Paperclip UI shows about 41 records, which may include historical, duplicate, "
                "display-only, or unmapped entries. This checkpoint did not classify the actual DB. "
                "Canonical manifest is engine-side truth. "
                "Runtime execution is a smaller code-evidenced subset. The default report is static "
                "and does not inspect the old DB."
            ),
            "safety": "No manifest agent can touch live order path. PAPER mode invariants preserved.",
        },
        "organization_system": {
            "project_root": str(PROJECT_ROOT),
            "current_branch": _git_value("branch", "--show-current"),
            "latest_commit": _git_value("log", "-1", "--oneline"),
            "runtime_mode": trading_mode,
            "served_module": runtime.get("served_module", "app.api_server:app"),
            "server_time_utc": datetime.now(timezone.utc).isoformat(),
            "safe_next_command": healer.get("next_safe_command") or "Open /paperclip/dashboard/status.json",
        },
    }
    return sanitize_dashboard_data(payload)


def dashboard_html() -> str:
    sections = [
        ("System Safety", "system_safety"),
        ("NSE Market Status", "nse_market_status"),
        ("Final30", "final30"),
        ("Paper Session", "paper_session"),
        ("Open Positions", "open_positions"),
        ("Auto-Healer", "auto_healer"),
        ("Scanner / Universe", "scanner_universe"),
        ("Paperclip Agent OS Shadow Mode", "paperclip_agent_os"),
        ("Paperclip Verdict Protocol CP3", "paperclip_verdict_protocol"),
        ("Paperclip Entry Gate CP4", "paperclip_entry_gate_cp4"),
        ("Paperclip Agent Bridge Gate CP5", "paperclip_agent_bridge_gate_cp5"),
        ("Paperclip Runtime Gate Wiring CP6", "paperclip_runtime_gate_wiring_cp6"),
        ("Paperclip SHADOW Runtime Wiring CP7", "paperclip_shadow_runtime_wiring_cp7"),
        ("Paperclip SHADOW Evaluation + Promotion Governance CP8", "paperclip_shadow_evaluation_cp8"),
        ("Paperclip SHADOW Runtime Observation CP9", "paperclip_runtime_observation_cp9"),
        ("Paperclip Human Review Promotion Gate CP10", "paperclip_human_review_promotion_gate_cp10"),
        ("Paperclip PAPER Execution Design Gate CP11", "paperclip_execution_design_gate_cp11"),
        ("Paperclip PAPER Entry Recommendation CP12", "paperclip_entry_recommendation_cp12"),
        ("Paperclip Python Entry Veto CP13", "paperclip_entry_veto_cp13"),
        ("Paperclip PAPER Order Dry-Run Envelope CP14", "paperclip_order_dry_run_envelope_cp14"),
        ("Paperclip Agent Bridge Dry-Run Hook CP15", "paperclip_agent_bridge_dry_run_hook_cp15"),
        ("Paperclip PAPER Execution Null Adapter CP16", "paperclip_paper_execution_adapter_cp16"),
        ("Organization / System Overview", "organization_system"),
    ]
    cards = "".join(
        f'<section class="card"><h2>{html.escape(title)}</h2><div id="{html.escape(key)}" class="content">Loading cached status...</div></section>'
        for title, key in sections
    )
    legacy_cards = (
        '<details class="legacy"><summary>Legacy agent views '
        '(IGNORED_FOR_RUNTIME_AUTHORITY)</summary>'
        '<h2>Legacy Engine War Room Status</h2>'
        '<div id="agents_war_room" class="content">Collapsed legacy view</div>'
        '<h2>Legacy Code Registry Hierarchy</h2>'
        '<div id="agent_hierarchy" class="content">Collapsed legacy view</div>'
        '<h2>Checkpoint 1 Manifest Truth</h2>'
        '<div id="agent_truth" class="content">Collapsed legacy view</div>'
        '<h2>Legacy Paperclip UI Agents</h2>'
        '<div id="legacy_ui_clutter" class="content">Collapsed legacy view</div>'
        '</details>'
    )
    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Paperclip AI Dashboard</title>
  <style>
    :root {{ color-scheme: dark; --bg:#08111f; --card:#111d2e; --line:#26374d; --text:#e7eef8; --muted:#91a4bd; --ok:#42d392; --bad:#ff6b6b; --accent:#65a9ff; }}
    * {{ box-sizing:border-box; }} body {{ margin:0; font:14px/1.45 system-ui,sans-serif; background:var(--bg); color:var(--text); }}
    header {{ padding:24px clamp(18px,4vw,56px); border-bottom:1px solid var(--line); background:#0b1728; position:sticky; top:0; z-index:2; }}
    h1 {{ margin:0 0 6px; font-size:clamp(22px,3vw,34px); }} h2 {{ margin:0 0 14px; font-size:17px; color:#cfe2ff; }}
    .meta {{ color:var(--muted); display:flex; gap:18px; flex-wrap:wrap; }} .badge {{ padding:3px 9px; border-radius:999px; border:1px solid var(--line); }}
    main {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(310px,1fr)); gap:16px; padding:20px clamp(18px,4vw,56px) 48px; }}
    .card,details.legacy {{ background:var(--card); border:1px solid var(--line); border-radius:12px; padding:18px; min-width:0; }}
    details.legacy {{ grid-column:1/-1; }} details.legacy summary {{ cursor:pointer; color:var(--muted); }} details.legacy h2 {{ margin-top:18px; }}
    .row {{ display:grid; grid-template-columns:minmax(145px,1fr) minmax(110px,1.2fr); gap:10px; padding:7px 0; border-top:1px solid rgba(38,55,77,.55); }}
    .key {{ color:var(--muted); overflow-wrap:anywhere; }} .value {{ text-align:right; overflow-wrap:anywhere; }}
    .ok {{ color:var(--ok); }} .bad {{ color:var(--bad); }} .wide {{ grid-column:1/-1; }}
    table {{ width:100%; border-collapse:collapse; }} th,td {{ text-align:left; padding:7px; border-top:1px solid var(--line); }}
    a {{ color:var(--accent); }} #error {{ color:var(--bad); margin-left:12px; }}
  </style>
</head>
<body>
<header>
  <h1>Paperclip AI / NSE Paper Trading Engine</h1>
  <div class="meta"><span class="badge">Mode: <strong>PAPER</strong></span><span id="safety" class="badge">Safety: loading</span><span>Read-only cached dashboard</span><a href="/paperclip/dashboard/status.json">status.json</a><span id="error"></span></div>
</header>
<main>{cards}{legacy_cards}</main>
<script>
const endpoint = '/paperclip/dashboard/status.json';
const escapeHtml = value => String(value).replace(/[&<>"']/g, char => ({{'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}}[char]));
const text = value => escapeHtml(value === null || value === undefined ? 'N/A' : typeof value === 'object' ? JSON.stringify(value) : String(value));
const statusClass = value => {{ const s=String(value).toUpperCase(); return (/TRUE|PASS|READY|OK|PAPER_ONLY_SAFE|MARKET_OPEN/.test(s) && !/NOT_|BLOCK|FAIL|ERROR|FALSE/.test(s)) ? 'ok' : (/FALSE|BLOCK|FAIL|ERROR|CORRUPT|LIVE/.test(s) ? 'bad' : ''); }};
function renderObject(node, value) {{
  if (Array.isArray(value)) {{
    if (!value.length) {{ node.innerHTML='<div class="key">No open paper positions</div>'; return; }}
    node.innerHTML=value.map((row,i)=>`<div class="row"><span class="key">${{i+1}}</span><span class="value">${{text(row)}}</span></div>`).join(''); return;
  }}
  node.innerHTML=Object.entries(value || {{}}).map(([k,v])=>`<div class="row"><span class="key">${{k}}</span><span class="value ${{statusClass(v)}}">${{text(v)}}</span></div>`).join('');
}}
async function refresh() {{
  try {{ const response=await fetch(endpoint, {{cache:'no-store'}}); if(!response.ok) throw new Error(`HTTP ${{response.status}}`); const data=await response.json();
    document.getElementById('safety').textContent='Safety: '+data.header.safety_status; document.getElementById('safety').className='badge '+statusClass(data.header.safety_status);
    for (const [key,value] of Object.entries(data)) {{ const node=document.getElementById(key); if(node) renderObject(node,value); }} document.getElementById('error').textContent='';
  }} catch(error) {{ document.getElementById('error').textContent='Status unavailable: '+error.message; }}
}}
refresh(); setInterval(refresh, 15000);
</script>
</body></html>"""
