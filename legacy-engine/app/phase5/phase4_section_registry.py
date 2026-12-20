"""
Phase 5A section registry — pure registry of expected Phase 4
advisory section names and required keys.

No Phase 4 imports. No runtime imports. No file I/O.
"""

from copy import deepcopy
from typing import Any

REGISTRY_VERSION = "phase5a.registry.v1"

PHASE4_SECTION_REGISTRY: dict[str, dict[str, Any]] = {
    "MARKET_REGIME": {
        "phase": "4.1",
        "module": "app/phase4/market_regime.py",
        "required_keys": ("model_version", "regime", "advisory_only"),
        "optional_keys": ("confidence", "regime_quality", "evidence",
                          "invalidating_evidence", "allowed_playbooks",
                          "blocked_playbooks", "metrics", "warnings"),
        "requires_advisory_only": True,
        "requires_execution_none": True,
        "requires_learning_none": False,
        "requires_governance_none": False,
        "requires_mutation_false": False,
        "display_allowed": True,
    },
    "EVIDENCE_BOARD": {
        "phase": "4.1",
        "module": "app/phase4/evidence_board.py",
        "required_keys": ("model_version", "status", "advisory_only"),
        "optional_keys": ("symbol", "decision", "primary_reason", "evidence",
                          "blockers", "warnings", "scores", "regime",
                          "quality", "risk", "next_best_action"),
        "requires_advisory_only": True,
        "requires_execution_none": True,
        "requires_learning_none": False,
        "requires_governance_none": False,
        "requires_mutation_false": False,
        "display_allowed": True,
    },
    "CURRENT_DAY_MARKET_PULSE": {
        "phase": "4.3",
        "module": "app/phase4/current_day_pulse.py",
        "required_keys": ("model_version", "status", "advisory_only"),
        "optional_keys": ("scan_scope", "call_budget", "pulse_candidates",
                          "sector_summary", "warnings"),
        "requires_advisory_only": True,
        "requires_execution_none": True,
        "requires_learning_none": False,
        "requires_governance_none": False,
        "requires_mutation_false": False,
        "display_allowed": True,
    },
    "PLAYBOOK_ROUTER": {
        "phase": "4.2",
        "module": "app/phase4/playbook_router.py",
        "required_keys": ("model_version", "route_status", "advisory_only"),
        "optional_keys": ("playbook_id", "playbook_family", "maturity_state",
                          "confidence_score", "confidence_adjustment",
                          "allowed_playbooks", "blocked_playbooks",
                          "reasons", "warnings", "inputs_used"),
        "requires_advisory_only": True,
        "requires_execution_none": True,
        "requires_learning_none": False,
        "requires_governance_none": False,
        "requires_mutation_false": False,
        "display_allowed": True,
    },
    "PLAYBOOK_GOVERNANCE": {
        "phase": "4.2",
        "module": "app/phase4/playbook_governance.py",
        "required_keys": ("model_version", "playbook_id", "governance_status",
                          "advisory_only"),
        "optional_keys": ("previous_state", "recommended_state",
                          "eligible_for_promotion", "eligible_for_demotion",
                          "metrics", "thresholds", "reasons", "warnings"),
        "requires_advisory_only": True,
        "requires_execution_none": True,
        "requires_learning_none": True,
        "requires_governance_none": True,
        "requires_mutation_false": True,
        "display_allowed": True,
    },
    "CONTROLLED_REPLACEMENT": {
        "phase": "4.4",
        "module": "app/phase4/controlled_replacement.py",
        "required_keys": ("model_version", "status", "advisory_only"),
        "optional_keys": ("override_slots", "replacement_recommendations",
                          "blocked_symbols", "retained_symbols", "policy",
                          "warnings", "reasons"),
        "requires_advisory_only": True,
        "requires_execution_none": True,
        "requires_learning_none": False,
        "requires_governance_none": False,
        "requires_mutation_false": False,
        "display_allowed": True,
    },
    "CONTROLLED_REPLACEMENT_ADVISORY": {
        "phase": "4.4E/4.4F",
        "module": "app/phase4/replacement_report.py",
        "required_keys": ("section_name", "status", "summary",
                          "advisory_only"),
        "optional_keys": ("override_slots", "replacement_recommendations",
                          "blocked_symbols", "retained_symbols",
                          "warnings", "reasons", "replacement_applied"),
        "requires_advisory_only": True,
        "requires_execution_none": True,
        "requires_learning_none": False,
        "requires_governance_none": False,
        "requires_mutation_false": False,
        "display_allowed": True,
    },
    "OPERATOR_INTELLIGENCE": {
        "phase": "4 Batch-A",
        "module": "app/phase4/operator_intelligence.py",
        "required_keys": ("section_name", "status", "advisory_only",
                          "execution_action"),
        "optional_keys": ("summary", "market_regime", "current_day_pulse",
                          "evidence_board", "playbook_route",
                          "playbook_governance", "replacement_advisory",
                          "warnings", "health"),
        "requires_advisory_only": True,
        "requires_execution_none": True,
        "requires_learning_none": False,
        "requires_governance_none": False,
        "requires_mutation_false": False,
        "display_allowed": True,
    },
    "PLAYBOOK_INTELLIGENCE": {
        "phase": "4 Batch-A",
        "module": "app/phase4/playbook_intelligence.py",
        "required_keys": ("section_name", "status", "advisory_only",
                          "execution_action"),
        "optional_keys": ("summary", "playbook_scorecard", "regime_verdict",
                          "route_result", "governance_result",
                          "warnings", "health"),
        "requires_advisory_only": True,
        "requires_execution_none": True,
        "requires_learning_none": False,
        "requires_governance_none": False,
        "requires_mutation_false": False,
        "display_allowed": True,
    },
    "PHASE4_BATCH_A_REPORT": {
        "phase": "4 Batch-A",
        "module": "app/phase4/report_composer.py",
        "required_keys": ("report_name", "status", "advisory_only",
                          "execution_action"),
        "optional_keys": ("summary", "operator_intelligence",
                          "playbook_intelligence", "replacement_preview",
                          "extra_sections", "metadata", "warnings"),
        "requires_advisory_only": True,
        "requires_execution_none": True,
        "requires_learning_none": False,
        "requires_governance_none": False,
        "requires_mutation_false": False,
        "display_allowed": True,
    },
    "ENTRY_QUALITY_INTELLIGENCE": {
        "phase": "4 Batch-B",
        "module": "app/phase4/entry_quality_intelligence.py",
        "required_keys": ("section_name", "status", "advisory_only",
                          "execution_action"),
        "optional_keys": ("summary", "entry_score", "entry_grade",
                          "reasoning", "warnings"),
        "requires_advisory_only": True,
        "requires_execution_none": True,
        "requires_learning_none": False,
        "requires_governance_none": False,
        "requires_mutation_false": False,
        "display_allowed": True,
    },
    "TRADE_DECISION_EXPLAINER": {
        "phase": "4 Batch-B",
        "module": "app/phase4/trade_decision_explainer.py",
        "required_keys": ("section_name", "status", "advisory_only",
                          "execution_action"),
        "optional_keys": ("summary", "decision", "reasoning",
                          "supporting_evidence", "warnings"),
        "requires_advisory_only": True,
        "requires_execution_none": True,
        "requires_learning_none": False,
        "requires_governance_none": False,
        "requires_mutation_false": False,
        "display_allowed": True,
    },
    "POSITION_LIFECYCLE_INTELLIGENCE": {
        "phase": "4 Batch-B",
        "module": "app/phase4/position_lifecycle_intelligence.py",
        "required_keys": ("section_name", "status", "advisory_only",
                          "execution_action"),
        "optional_keys": ("summary", "position_health", "duration",
                          "risk_metrics", "warnings"),
        "requires_advisory_only": True,
        "requires_execution_none": True,
        "requires_learning_none": False,
        "requires_governance_none": False,
        "requires_mutation_false": False,
        "display_allowed": True,
    },
    "SMART_EXIT_INTELLIGENCE": {
        "phase": "4 Batch-B",
        "module": "app/phase4/smart_exit_intelligence.py",
        "required_keys": ("section_name", "status", "advisory_only",
                          "execution_action"),
        "optional_keys": ("summary", "exit_score", "exit_grade",
                          "reasoning", "warnings"),
        "requires_advisory_only": True,
        "requires_execution_none": True,
        "requires_learning_none": False,
        "requires_governance_none": False,
        "requires_mutation_false": False,
        "display_allowed": True,
    },
    "LEARNING_OBSERVATION_INTELLIGENCE": {
        "phase": "4 Batch-C",
        "module": "app/phase4/learning_observation_intelligence.py",
        "required_keys": ("section_name", "status", "advisory_only",
                          "execution_action"),
        "optional_keys": ("summary", "observations", "patterns",
                          "warnings"),
        "requires_advisory_only": True,
        "requires_execution_none": True,
        "requires_learning_none": True,
        "requires_governance_none": False,
        "requires_mutation_false": True,
        "display_allowed": True,
    },
    "OUTCOME_ATTRIBUTION_INTELLIGENCE": {
        "phase": "4 Batch-C",
        "module": "app/phase4/outcome_attribution_intelligence.py",
        "required_keys": ("section_name", "status", "advisory_only",
                          "execution_action"),
        "optional_keys": ("summary", "attributions", "win_loss_analysis",
                          "warnings"),
        "requires_advisory_only": True,
        "requires_execution_none": True,
        "requires_learning_none": True,
        "requires_governance_none": False,
        "requires_mutation_false": True,
        "display_allowed": True,
    },
    "HYPOTHESIS_RESEARCH_INTELLIGENCE": {
        "phase": "4 Batch-C",
        "module": "app/phase4/hypothesis_research_intelligence.py",
        "required_keys": ("section_name", "status", "advisory_only",
                          "execution_action"),
        "optional_keys": ("summary", "hypotheses", "research_notes",
                          "warnings"),
        "requires_advisory_only": True,
        "requires_execution_none": True,
        "requires_learning_none": True,
        "requires_governance_none": False,
        "requires_mutation_false": True,
        "display_allowed": True,
    },
    "CONFIDENCE_CALIBRATION_INTELLIGENCE": {
        "phase": "4 Batch-C",
        "module": "app/phase4/confidence_calibration_intelligence.py",
        "required_keys": ("section_name", "status", "advisory_only",
                          "execution_action"),
        "optional_keys": ("summary", "calibration_score", "confidence_buckets",
                          "warnings"),
        "requires_advisory_only": True,
        "requires_execution_none": True,
        "requires_learning_none": True,
        "requires_governance_none": False,
        "requires_mutation_false": True,
        "display_allowed": True,
    },
    "RESEARCH_LOOP_INTELLIGENCE": {
        "phase": "4 Batch-C",
        "module": "app/phase4/research_loop_intelligence.py",
        "required_keys": ("section_name", "status", "advisory_only",
                          "execution_action"),
        "optional_keys": ("summary", "loop_health", "iterations",
                          "warnings"),
        "requires_advisory_only": True,
        "requires_execution_none": True,
        "requires_learning_none": True,
        "requires_governance_none": False,
        "requires_mutation_false": True,
        "display_allowed": True,
    },
    "FINAL_GOVERNANCE_INTELLIGENCE": {
        "phase": "4 Batch-D",
        "module": "app/phase4/final_governance_intelligence.py",
        "required_keys": ("section_name", "status", "advisory_only",
                          "execution_action"),
        "optional_keys": ("summary", "governance_verdict", "section_reviews",
                          "warnings"),
        "requires_advisory_only": True,
        "requires_execution_none": True,
        "requires_learning_none": True,
        "requires_governance_none": True,
        "requires_mutation_false": True,
        "display_allowed": True,
    },
    "EXECUTION_OPERATIONS_AUDIT_INTELLIGENCE": {
        "phase": "4 Batch-D",
        "module": "app/phase4/execution_operations_audit_intelligence.py",
        "required_keys": ("section_name", "status", "advisory_only",
                          "execution_action"),
        "optional_keys": ("summary", "audit_findings", "operations_health",
                          "warnings"),
        "requires_advisory_only": True,
        "requires_execution_none": True,
        "requires_learning_none": False,
        "requires_governance_none": False,
        "requires_mutation_false": False,
        "display_allowed": True,
    },
    "DHAN_DATA_MAP_INTELLIGENCE": {
        "phase": "4 Batch-D",
        "module": "app/phase4/dhan_data_map_intelligence.py",
        "required_keys": ("section_name", "status", "advisory_only",
                          "execution_action"),
        "optional_keys": ("summary", "data_map", "provider_health",
                          "warnings"),
        "requires_advisory_only": True,
        "requires_execution_none": True,
        "requires_learning_none": False,
        "requires_governance_none": False,
        "requires_mutation_false": False,
        "display_allowed": True,
    },
}


def _sanitize_section_name(value: Any) -> str:
    if isinstance(value, str):
        return value.strip().upper()
    return ""


def list_registered_sections() -> list[str]:
    return sorted(PHASE4_SECTION_REGISTRY.keys())


def get_section_spec(section_name: Any) -> dict:
    name = _sanitize_section_name(section_name)
    if not name:
        return {
            "exists": False,
            "spec": {},
            "error": "invalid_or_empty_section_name",
        }
    spec = PHASE4_SECTION_REGISTRY.get(name)
    if spec is None:
        return {
            "exists": False,
            "spec": {},
            "error": f"section_not_registered: {name}",
        }
    return {
        "exists": True,
        "spec": dict(spec),
        "error": "",
    }


def is_registered_section(section_name: Any) -> bool:
    name = _sanitize_section_name(section_name)
    if not name:
        return False
    return name in PHASE4_SECTION_REGISTRY


def validate_section_keys(section: dict | None = None) -> dict:
    errors: list[str] = []
    warnings: list[str] = []

    raw = deepcopy(section) if isinstance(section, dict) else {}
    if not raw:
        errors.append("section_empty_or_invalid")
        return {
            "registered": False,
            "missing_required_keys": [],
            "unknown_keys": [],
            "section_name": "",
            "errors": list(errors),
            "warnings": list(warnings),
        }

    section_name = _sanitize_section_name(raw.get("section_name", ""))
    if not section_name:
        section_name = _sanitize_section_name(
            raw.get("name", raw.get("model_version", ""))
        )
    if not section_name:
        errors.append("section_name_missing")

    spec_result = get_section_spec(section_name)
    registered = spec_result["exists"]

    if not registered:
        errors.append(spec_result.get("error", "section_not_registered"))
        return {
            "registered": False,
            "missing_required_keys": [],
            "unknown_keys": [],
            "section_name": section_name,
            "errors": list(errors),
            "warnings": list(warnings),
        }

    spec = spec_result["spec"]
    required = spec.get("required_keys", ())
    optional = set(spec.get("optional_keys", ()))
    all_valid = set(required) | optional

    missing: list[str] = []
    for rk in required:
        if rk not in raw:
            missing.append(rk)

    unknown: list[str] = []
    for k in raw:
        if k not in all_valid:
            unknown.append(k)

    if missing:
        errors.append(f"missing_required_keys: {', '.join(missing)}")

    return {
        "registered": True,
        "missing_required_keys": sorted(missing),
        "unknown_keys": sorted(unknown),
        "section_name": section_name,
        "errors": list(errors),
        "warnings": list(warnings),
    }
