from __future__ import annotations

from copy import deepcopy

import pytest

from app.phase4.position_lifecycle_intelligence import (
    SECTION_NAME,
    ADVISORY_ONLY,
    build_position_lifecycle_intelligence,
    summarize_position_lifecycle_intelligence,
)

DANGEROUS_PHRASES = [
    "replace now",
    "apply replacement",
    "execute swap",
    "swap now",
    "trade now",
    "place order",
    "send order",
    "modify order",
    "cancel order",
    "buy now",
    "sell now",
    "exit now",
    "close now",
    "square off now",
    "place exit",
    "send exit",
    "execute exit",
    "enter now",
    "approve entry",
    "take trade",
]

PASSIVE_LABELS = [
    "trade_quality",
    "execution_quality",
    "smart_exit",
    "exit_quality",
    "entry_quality",
    "position_lifecycle",
    "execution_action",
    "No execution action",
    "advisory_only",
    "risk_review",
    "entry_review",
    "exit_review",
]


class TestBuildPositionLifecycleIntelligence:
    def test_baseline_empty_input_returns_data_insufficient(self):
        result = build_position_lifecycle_intelligence()
        assert isinstance(result, dict)
        assert result["status"] == "DATA_INSUFFICIENT"
        assert result["advisory_only"] is True
        assert result["execution_action"] == "NONE"
        assert result["section_name"] == SECTION_NAME

    def test_all_required_keys_exist(self):
        result = build_position_lifecycle_intelligence()
        expected_keys = {
            "section_name", "status", "summary",
            "lifecycle_state", "position_count", "order_count",
            "journal_event_count", "hold_review_items",
            "exit_review_items", "stale_position_risk",
            "duplicate_or_orphan_risk", "operator_review_points",
            "warnings", "advisory_only", "execution_action",
        }
        assert result.keys() == expected_keys

    def test_meaningful_artifacts_return_ready(self):
        result = build_position_lifecycle_intelligence(
            positions=[{"symbol": "RELIANCE", "qty": 10}],
        )
        assert result["status"] == "READY"
        assert result["position_count"] == 1
        assert result["lifecycle_state"] == "STABLE"

    def test_stale_position_risk_causes_warn(self):
        result = build_position_lifecycle_intelligence(
            positions=[{"symbol": "RELIANCE", "qty": 10}],
            lifecycle_diagnostics={"stale_position_risk": ["Position aged > 5 days"]},
        )
        assert result["status"] == "WARN"
        assert result["lifecycle_state"] == "RISK_REVIEW"

    def test_duplicate_or_orphan_risk_causes_warn(self):
        result = build_position_lifecycle_intelligence(
            positions=[{"symbol": "RELIANCE", "qty": 10}],
            lifecycle_diagnostics={"duplicate_or_orphan_risk": ["Duplicate entry detected"]},
        )
        assert result["status"] == "WARN"

    def test_warnings_cause_warn(self):
        result = build_position_lifecycle_intelligence(
            positions=[{"symbol": "RELIANCE", "qty": 10}],
            warnings=["System warning"],
        )
        assert result["status"] == "WARN"

    def test_exit_review_items_as_passive_label(self):
        result = build_position_lifecycle_intelligence(
            positions=[{"symbol": "RELIANCE", "qty": 10}],
            lifecycle_diagnostics={"exit_review_items": ["Review stop loss"]},
        )
        assert result["status"] == "WARN"
        assert len(result["exit_review_items"]) == 1
        assert "exit now" not in str(result).lower()

    def test_hold_review_items(self):
        result = build_position_lifecycle_intelligence(
            positions=[{"symbol": "RELIANCE", "qty": 10}],
            lifecycle_diagnostics={"hold_review_items": ["Consider holding"]},
        )
        assert "Consider holding" in result["hold_review_items"]

    def test_position_and_order_counts(self):
        result = build_position_lifecycle_intelligence(
            positions=[{"symbol": "A"}, {"symbol": "B"}],
            orders=[{"id": "1"}, {"id": "2"}, {"id": "3"}],
            journal=[{"event": "entry"}, {"event": "exit"}],
        )
        assert result["position_count"] == 2
        assert result["order_count"] == 3
        assert result["journal_event_count"] == 2

    def test_malformed_inputs_do_not_raise(self):
        result = build_position_lifecycle_intelligence(
            positions="not_a_list",
            orders=None,
            journal={},
            lifecycle_diagnostics=[1, 2, 3],
            warnings="not_a_list",
        )
        assert isinstance(result, dict)
        assert result["status"] in ("DATA_INSUFFICIENT", "READY", "WARN")

    def test_none_all_inputs(self):
        result = build_position_lifecycle_intelligence(
            positions=None,
            orders=None,
            journal=None,
            lifecycle_diagnostics=None,
            smart_exit=None,
            warnings=None,
        )
        assert result["status"] == "DATA_INSUFFICIENT"

    def test_no_input_mutation(self):
        positions = [{"symbol": "RELIANCE", "qty": 10}]
        original = deepcopy(positions)
        build_position_lifecycle_intelligence(positions=positions)
        assert positions == original

    def test_deterministic_output(self):
        kwargs = {
            "positions": [{"symbol": "RELIANCE", "qty": 10}],
        }
        r1 = build_position_lifecycle_intelligence(**kwargs)
        r2 = build_position_lifecycle_intelligence(**kwargs)
        assert r1 == r2

    def test_advisory_only_true(self):
        result = build_position_lifecycle_intelligence()
        assert result["advisory_only"] is True

    def test_execution_action_none(self):
        result = build_position_lifecycle_intelligence()
        assert result["execution_action"] == "NONE"

    def test_smart_exit_input_used(self):
        result = build_position_lifecycle_intelligence(
            smart_exit={"exit_review_items": ["Check trailing"]},
        )
        assert result["status"] == "WARN"
        assert "Check trailing" in result["exit_review_items"]

    def test_operator_review_points_populated(self):
        result = build_position_lifecycle_intelligence(
            lifecycle_diagnostics={
                "stale_position_risk": ["Stale"],
                "duplicate_or_orphan_risk": ["Duplicate"],
            },
        )
        assert len(result["operator_review_points"]) >= 1

    def test_scalar_dangerous_phrase_sanitized(self):
        result = build_position_lifecycle_intelligence(
            lifecycle_diagnostics={
                "stale_position_risk": ["exit now"],
            },
        )
        for item in result["stale_position_risk"]:
            assert "exit now" not in item.lower()

    def test_list_dangerous_phrase_sanitized(self):
        result = build_position_lifecycle_intelligence(
            lifecycle_diagnostics={
                "exit_review_items": ["close now"],
            },
        )
        for item in result["exit_review_items"]:
            assert "close now" not in item.lower()

    def test_summary_no_dangerous_phrases(self):
        result = build_position_lifecycle_intelligence(
            positions=[{"symbol": "RELIANCE", "qty": 10}],
        )
        summary_lower = result["summary"].lower()
        for term in DANGEROUS_PHRASES:
            assert term not in summary_lower, f"Found dangerous: {term}"

    def test_passive_labels_not_over_banned(self):
        result = build_position_lifecycle_intelligence(
            positions=[{"symbol": "RELIANCE", "qty": 10}],
        )
        output_str = str(result).lower()
        expected_labels = [
            "position_lifecycle",
            "execution_action",
            "advisory_only",
        ]
        for label in expected_labels:
            assert label in output_str, f"Missing passive label: {label}"
        assert "no execution action" in str(summarize_position_lifecycle_intelligence(result)).lower()

    def test_exit_review_items_does_not_contain_exit_now(self):
        result = build_position_lifecycle_intelligence(
            lifecycle_diagnostics={
                "exit_review_items": ["Monitor trailing stop"],
            },
        )
        for item in result["exit_review_items"]:
            assert "exit now" not in item.lower()

    def test_lifecycle_diagnostics_malicious_keys_sanitized(self):
        result = build_position_lifecycle_intelligence(
            lifecycle_diagnostics={
                "stale_position_risk": ["place order now"],
            },
        )
        for item in result["stale_position_risk"]:
            assert item == "[advisory text sanitized]" or "place order" not in item.lower()


class TestSummarizePositionLifecycleIntelligence:
    def test_none_input(self):
        result = summarize_position_lifecycle_intelligence(None)
        assert "no data" in result

    def test_empty_dict(self):
        result = summarize_position_lifecycle_intelligence({})
        assert "no data" in result

    def test_valid_section(self):
        section = build_position_lifecycle_intelligence(
            positions=[{"symbol": "RELIANCE", "qty": 10}],
        )
        result = summarize_position_lifecycle_intelligence(section)
        assert "Position Lifecycle Intelligence" in result
        assert "Advisory only" in result

    def test_summary_contains_advisory(self):
        section = build_position_lifecycle_intelligence(
            positions=[{"symbol": "RELIANCE", "qty": 10}],
        )
        result = summarize_position_lifecycle_intelligence(section)
        assert "advisory" in result.lower() or "Advisory" in result

    def test_summary_contains_no_execution_action(self):
        section = build_position_lifecycle_intelligence(
            positions=[{"symbol": "RELIANCE", "qty": 10}],
        )
        result = summarize_position_lifecycle_intelligence(section)
        assert "no execution action" in result.lower()

    def test_summary_no_dangerous_phrases(self):
        section = build_position_lifecycle_intelligence(
            positions=[{"symbol": "RELIANCE", "qty": 10}],
        )
        result = summarize_position_lifecycle_intelligence(section)
        result_lower = result.lower()
        for term in DANGEROUS_PHRASES:
            assert term not in result_lower, f"Found dangerous: {term}"

    def test_prebuilt_malicious_section_sanitized(self):
        section = {
            "section_name": "POSITION_LIFECYCLE_INTELLIGENCE",
            "status": "WARN",
            "summary": "lifecycle review",
            "lifecycle_state": "RISK_REVIEW",
            "position_count": 1,
            "order_count": 0,
            "journal_event_count": 0,
            "hold_review_items": ["place order"],
            "exit_review_items": ["exit now"],
            "stale_position_risk": ["sell now"],
            "duplicate_or_orphan_risk": ["buy now"],
            "operator_review_points": ["trade now"],
            "warnings": ["close now"],
        }
        result = summarize_position_lifecycle_intelligence(section)
        result_lower = result.lower()
        for term in DANGEROUS_PHRASES:
            assert term not in result_lower, f"Found dangerous: {term}"

    def test_scalar_dangerous_in_section_sanitized(self):
        section = {
            "section_name": "POSITION_LIFECYCLE_INTELLIGENCE",
            "status": "square off now",
            "summary": "test",
            "lifecycle_state": "STABLE",
            "position_count": 0,
            "order_count": 0,
            "journal_event_count": 0,
            "hold_review_items": [],
            "exit_review_items": [],
            "stale_position_risk": [],
            "duplicate_or_orphan_risk": [],
            "operator_review_points": [],
            "warnings": [],
        }
        result = summarize_position_lifecycle_intelligence(section)
        assert "square off now" not in result.lower()

    def test_final_fallback_removes_unsafe_text(self):
        section = {
            "section_name": "POSITION_LIFECYCLE_INTELLIGENCE",
            "status": "READY",
            "summary": "apply replacement immediately",
            "lifecycle_state": "STABLE",
            "position_count": 0,
            "order_count": 0,
            "journal_event_count": 0,
            "hold_review_items": [],
            "exit_review_items": [],
            "stale_position_risk": [],
            "duplicate_or_orphan_risk": [],
            "operator_review_points": [],
            "warnings": [],
        }
        result = summarize_position_lifecycle_intelligence(section)
        assert "apply replacement" not in result.lower()
        assert "advisory text sanitized" in result

    def test_no_exit_now_in_summary(self):
        section = build_position_lifecycle_intelligence(
            positions=[{"symbol": "RELIANCE", "qty": 10}],
            lifecycle_diagnostics={"exit_review_items": ["Review stop"]},
        )
        result = summarize_position_lifecycle_intelligence(section)
        assert "exit now" not in result.lower()

    def test_passive_labels_survive(self):
        section = build_position_lifecycle_intelligence(
            positions=[{"symbol": "RELIANCE", "qty": 10}],
        )
        result = summarize_position_lifecycle_intelligence(section)
        result_lower = result.lower()
        assert "advisory only" in result_lower or "advisory" in result_lower
        assert "no execution action" in result_lower
        assert "position lifecycle" in result_lower
