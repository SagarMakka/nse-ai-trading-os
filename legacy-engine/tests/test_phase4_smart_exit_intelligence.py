from __future__ import annotations

from copy import deepcopy

import pytest

from app.phase4.smart_exit_intelligence import (
    SECTION_NAME,
    ADVISORY_ONLY,
    build_smart_exit_intelligence,
    summarize_smart_exit_intelligence,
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


class TestBuildSmartExitIntelligence:
    def test_baseline_empty_input_returns_data_insufficient(self):
        result = build_smart_exit_intelligence()
        assert isinstance(result, dict)
        assert result["status"] == "DATA_INSUFFICIENT"
        assert result["advisory_only"] is True
        assert result["execution_action"] == "NONE"
        assert result["section_name"] == SECTION_NAME

    def test_all_required_keys_exist(self):
        result = build_smart_exit_intelligence()
        expected_keys = {
            "section_name", "status", "summary",
            "exit_quality_state", "exit_pressure",
            "profit_protection", "trend_decay",
            "reversal_risk", "time_decay",
            "stale_position_risk", "operator_review_points",
            "warnings", "advisory_only", "execution_action",
        }
        assert result.keys() == expected_keys

    def test_meaningful_artifacts_return_ready(self):
        result = build_smart_exit_intelligence(
            smart_exit={"exit_pressure": "NONE"},
            position={"symbol": "RELIANCE"},
        )
        assert result["status"] == "READY"
        assert result["exit_quality_state"] == "STABLE"
        assert result["exit_pressure"] == "NONE"

    def test_high_pressure_causes_warn(self):
        result = build_smart_exit_intelligence(
            smart_exit={"exit_pressure": "HIGH"},
            position={"symbol": "RELIANCE"},
        )
        assert result["status"] == "WARN"
        assert result["exit_quality_state"] == "RISK_REVIEW"

    def test_medium_pressure_causes_warn(self):
        result = build_smart_exit_intelligence(
            smart_exit={"exit_pressure": "MEDIUM"},
            position={"symbol": "RELIANCE"},
        )
        assert result["status"] == "WARN"
        assert result["exit_quality_state"] == "REVIEW"

    def test_stale_position_risk_causes_warn(self):
        result = build_smart_exit_intelligence(
            smart_exit={"stale_position_risk": ["Aged position"]},
            position={"symbol": "RELIANCE"},
        )
        assert result["status"] == "WARN"

    def test_reversal_risk_causes_warn(self):
        result = build_smart_exit_intelligence(
            smart_exit={"reversal_risk": ["Bearish divergence"]},
            position={"symbol": "RELIANCE"},
        )
        assert result["status"] == "WARN"

    def test_time_decay_causes_warn(self):
        result = build_smart_exit_intelligence(
            smart_exit={"time_decay": ["Theta risk"]},
            position={"symbol": "RELIANCE"},
        )
        assert result["status"] == "WARN"

    def test_warnings_cause_warn(self):
        result = build_smart_exit_intelligence(
            position={"symbol": "RELIANCE"},
            warnings=["Market alert"],
        )
        assert result["status"] == "WARN"

    def test_exit_pressure_extraction(self):
        result = build_smart_exit_intelligence(
            smart_exit={"pressure": "HIGH"},
            position={"symbol": "RELIANCE"},
        )
        assert result["exit_pressure"] == "HIGH"

    def test_exit_pressure_unknown(self):
        result = build_smart_exit_intelligence(
            smart_exit={"exit_pressure": "UNKNOWN"},
            position={"symbol": "RELIANCE"},
        )
        assert result["exit_pressure"] == "UNKNOWN"

    def test_exit_pressure_no_key(self):
        result = build_smart_exit_intelligence(
            smart_exit={},
            position={"symbol": "RELIANCE"},
        )
        assert result["exit_pressure"] == "UNKNOWN"

    def test_malformed_inputs_do_not_raise(self):
        result = build_smart_exit_intelligence(
            smart_exit="not_a_dict",
            position=None,
            market_context={},
            trade_quality=[1, 2, 3],
            warnings="not_a_list",
        )
        assert isinstance(result, dict)
        assert result["status"] in ("DATA_INSUFFICIENT", "READY", "WARN")

    def test_none_all_inputs(self):
        result = build_smart_exit_intelligence(
            smart_exit=None,
            position=None,
            market_context=None,
            trade_quality=None,
            execution_quality=None,
            warnings=None,
        )
        assert result["status"] == "DATA_INSUFFICIENT"

    def test_string_input(self):
        result = build_smart_exit_intelligence(
            smart_exit="bad",
        )
        assert isinstance(result, dict)

    def test_int_input(self):
        result = build_smart_exit_intelligence(
            smart_exit=42,
        )
        assert isinstance(result, dict)

    def test_no_input_mutation(self):
        se = {"exit_pressure": "NONE"}
        original = deepcopy(se)
        build_smart_exit_intelligence(smart_exit=se, position={"symbol": "RELIANCE"})
        assert se == original

    def test_deterministic_output(self):
        kwargs = {
            "smart_exit": {"exit_pressure": "LOW"},
            "position": {"symbol": "RELIANCE"},
        }
        r1 = build_smart_exit_intelligence(**kwargs)
        r2 = build_smart_exit_intelligence(**kwargs)
        assert r1 == r2

    def test_advisory_only_true(self):
        result = build_smart_exit_intelligence()
        assert result["advisory_only"] is True

    def test_execution_action_none(self):
        result = build_smart_exit_intelligence()
        assert result["execution_action"] == "NONE"

    def test_profit_protection_copied(self):
        result = build_smart_exit_intelligence(
            smart_exit={"profit_protection": ["Trail stop at 5%"]},
            position={"symbol": "RELIANCE"},
        )
        assert "Trail stop at 5%" in result["profit_protection"]

    def test_trend_decay_copied(self):
        result = build_smart_exit_intelligence(
            smart_exit={"trend_decay": ["Momentum fading"]},
            position={"symbol": "RELIANCE"},
        )
        assert "Momentum fading" in result["trend_decay"]

    def test_reversal_risk_copied(self):
        result = build_smart_exit_intelligence(
            smart_exit={"reversal_risk": ["RSI divergence"]},
            position={"symbol": "RELIANCE"},
        )
        assert "RSI divergence" in result["reversal_risk"]

    def test_time_decay_copied(self):
        result = build_smart_exit_intelligence(
            smart_exit={"time_decay": ["Theta -2%"]},
            position={"symbol": "RELIANCE"},
        )
        assert "Theta -2%" in result["time_decay"]

    def test_stale_position_risk_copied(self):
        result = build_smart_exit_intelligence(
            smart_exit={"stale_position_risk": ["Held 10 days"]},
            position={"symbol": "RELIANCE"},
        )
        assert "Held 10 days" in result["stale_position_risk"]

    def test_symbol_from_position(self):
        result = build_smart_exit_intelligence(
            position={"symbol": "INFY"},
        )
        assert result["status"] != "DATA_INSUFFICIENT"

    def test_symbol_from_smart_exit(self):
        result = build_smart_exit_intelligence(
            smart_exit={"symbol": "TCS"},
        )
        assert result["status"] != "DATA_INSUFFICIENT"

    def test_market_context_used(self):
        result = build_smart_exit_intelligence(
            market_context={"volatility": "HIGH"},
            position={"symbol": "RELIANCE"},
        )
        assert result["status"] == "READY"

    def test_operator_review_points_populated(self):
        result = build_smart_exit_intelligence(
            smart_exit={"reversal_risk": ["Divergence"]},
            position={"symbol": "RELIANCE"},
        )
        assert len(result["operator_review_points"]) >= 1

    def test_scalar_dangerous_phrase_sanitized(self):
        result = build_smart_exit_intelligence(
            position={"symbol": "close now"},
        )
        symbol_field = ""
        if "symbol" in result:
            symbol_field = result.get("symbol", "")
        assert "close now" not in str(result.get("operator_review_points", []))

    def test_list_dangerous_phrase_sanitized(self):
        result = build_smart_exit_intelligence(
            smart_exit={"profit_protection": ["square off now"]},
            position={"symbol": "RELIANCE"},
        )
        for item in result["profit_protection"]:
            assert "square off now" not in item.lower()

    def test_summary_no_dangerous_phrases(self):
        result = build_smart_exit_intelligence(
            smart_exit={"exit_pressure": "LOW"},
            position={"symbol": "RELIANCE"},
        )
        summary_lower = result["summary"].lower()
        for term in DANGEROUS_PHRASES:
            assert term not in summary_lower, f"Found dangerous: {term}"

    def test_passive_labels_not_over_banned(self):
        result = build_smart_exit_intelligence(
            smart_exit={"exit_pressure": "LOW"},
            position={"symbol": "RELIANCE"},
        )
        output_str = str(result).lower()
        expected_labels = [
            "smart_exit",
            "exit_quality",
            "execution_action",
            "advisory_only",
        ]
        for label in expected_labels:
            assert label in output_str, f"Missing passive label: {label}"
        assert "no execution action" in str(summarize_smart_exit_intelligence(result)).lower()

    def test_no_close_now_in_output(self):
        result = build_smart_exit_intelligence(
            smart_exit={"exit_pressure": "LOW"},
            position={"symbol": "RELIANCE"},
        )
        result_str = str(result).lower()
        assert "close now" not in result_str

    def test_no_square_off_now_in_output(self):
        result = build_smart_exit_intelligence(
            smart_exit={"exit_pressure": "LOW"},
            position={"symbol": "RELIANCE"},
        )
        result_str = str(result).lower()
        assert "square off now" not in result_str

    def test_no_execute_exit_in_output(self):
        result = build_smart_exit_intelligence(
            smart_exit={"exit_pressure": "LOW"},
            position={"symbol": "RELIANCE"},
        )
        result_str = str(result).lower()
        assert "execute exit" not in result_str

    def test_trade_quality_context_accepted(self):
        result = build_smart_exit_intelligence(
            trade_quality={"score": 75},
            position={"symbol": "RELIANCE"},
        )
        assert result["status"] == "READY"

    def test_execution_quality_context_accepted(self):
        result = build_smart_exit_intelligence(
            execution_quality={"score": 80},
            position={"symbol": "RELIANCE"},
        )
        assert result["status"] == "READY"


class TestSummarizeSmartExitIntelligence:
    def test_none_input(self):
        result = summarize_smart_exit_intelligence(None)
        assert "no data" in result

    def test_empty_dict(self):
        result = summarize_smart_exit_intelligence({})
        assert "no data" in result

    def test_valid_section(self):
        section = build_smart_exit_intelligence(
            smart_exit={"exit_pressure": "LOW"},
            position={"symbol": "RELIANCE"},
        )
        result = summarize_smart_exit_intelligence(section)
        assert "Smart Exit Intelligence" in result
        assert "Advisory only" in result

    def test_summary_contains_advisory(self):
        section = build_smart_exit_intelligence(
            smart_exit={"exit_pressure": "LOW"},
            position={"symbol": "RELIANCE"},
        )
        result = summarize_smart_exit_intelligence(section)
        assert "advisory" in result.lower() or "Advisory" in result

    def test_summary_contains_no_execution_action(self):
        section = build_smart_exit_intelligence(
            smart_exit={"exit_pressure": "LOW"},
            position={"symbol": "RELIANCE"},
        )
        result = summarize_smart_exit_intelligence(section)
        assert "no execution action" in result.lower()

    def test_summary_no_dangerous_phrases(self):
        section = build_smart_exit_intelligence(
            smart_exit={"exit_pressure": "LOW"},
            position={"symbol": "RELIANCE"},
        )
        result = summarize_smart_exit_intelligence(section)
        result_lower = result.lower()
        for term in DANGEROUS_PHRASES:
            assert term not in result_lower, f"Found dangerous: {term}"

    def test_prebuilt_malicious_section_sanitized(self):
        section = {
            "section_name": "SMART_EXIT_INTELLIGENCE",
            "status": "WARN",
            "summary": "exit review",
            "exit_quality_state": "RISK_REVIEW",
            "exit_pressure": "HIGH",
            "profit_protection": ["place order"],
            "trend_decay": ["sell now"],
            "reversal_risk": ["buy now"],
            "time_decay": ["exit now"],
            "stale_position_risk": ["close now"],
            "operator_review_points": ["square off now"],
            "warnings": ["execute exit"],
        }
        result = summarize_smart_exit_intelligence(section)
        result_lower = result.lower()
        for term in DANGEROUS_PHRASES:
            assert term not in result_lower, f"Found dangerous: {term}"

    def test_scalar_dangerous_in_section_sanitized(self):
        section = {
            "section_name": "SMART_EXIT_INTELLIGENCE",
            "status": "execute exit",
            "summary": "test",
            "exit_quality_state": "STABLE",
            "exit_pressure": "LOW",
            "profit_protection": [],
            "trend_decay": [],
            "reversal_risk": [],
            "time_decay": [],
            "stale_position_risk": [],
            "operator_review_points": [],
            "warnings": [],
        }
        result = summarize_smart_exit_intelligence(section)
        assert "execute exit" not in result.lower()

    def test_final_fallback_removes_unsafe_text(self):
        section = {
            "section_name": "SMART_EXIT_INTELLIGENCE",
            "status": "READY",
            "summary": "trade now immediately",
            "exit_quality_state": "STABLE",
            "exit_pressure": "LOW",
            "profit_protection": [],
            "trend_decay": [],
            "reversal_risk": [],
            "time_decay": [],
            "stale_position_risk": [],
            "operator_review_points": [],
            "warnings": [],
        }
        result = summarize_smart_exit_intelligence(section)
        assert "trade now" not in result.lower()
        assert "advisory text sanitized" in result

    def test_no_close_now(self):
        section = build_smart_exit_intelligence(
            smart_exit={"exit_pressure": "LOW"},
            position={"symbol": "RELIANCE"},
        )
        result = summarize_smart_exit_intelligence(section)
        assert "close now" not in result.lower()

    def test_no_square_off_now(self):
        section = build_smart_exit_intelligence(
            smart_exit={"exit_pressure": "LOW"},
            position={"symbol": "RELIANCE"},
        )
        result = summarize_smart_exit_intelligence(section)
        assert "square off now" not in result.lower()

    def test_no_execute_exit(self):
        section = build_smart_exit_intelligence(
            smart_exit={"exit_pressure": "LOW"},
            position={"symbol": "RELIANCE"},
        )
        result = summarize_smart_exit_intelligence(section)
        assert "execute exit" not in result.lower()

    def test_passive_labels_survive(self):
        section = build_smart_exit_intelligence(
            smart_exit={"exit_pressure": "LOW"},
            position={"symbol": "RELIANCE"},
        )
        result = summarize_smart_exit_intelligence(section)
        result_lower = result.lower()
        assert "advisory only" in result_lower or "advisory" in result_lower
        assert "no execution action" in result_lower
        assert "smart exit" in result_lower
