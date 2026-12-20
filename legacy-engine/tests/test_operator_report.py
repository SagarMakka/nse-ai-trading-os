import copy
import json

import pytest

from app.operator_report import (
    MODEL_VERSION,
    safe_float,
    safe_str,
    safe_list,
    summarize_gate_reasons,
    summarize_trade_quality,
    summarize_execution_quality,
    summarize_position,
    operator_snapshot,
    render_operator_snapshot,
)


class TestSafe:
    def test_safe_float_none(self):
        assert safe_float(None) is None
        assert safe_float(None, 0.0) == 0.0

    def test_safe_float_valid(self):
        assert safe_float("3.14") == 3.14
        assert safe_float(42) == 42.0
        assert safe_float(0) == 0.0

    def test_safe_float_invalid(self):
        assert safe_float("abc") is None
        assert safe_float([1, 2]) is None

    def test_safe_str_none(self):
        assert safe_str(None) == ""
        assert safe_str(None, "x") == "x"

    def test_safe_str_valid(self):
        assert safe_str("hello") == "hello"
        assert safe_str(123) == "123"

    def test_safe_list_none(self):
        assert safe_list(None) == []
        assert safe_list(None, ["x"]) == ["x"]

    def test_safe_list_valid(self):
        assert safe_list([1, 2]) == [1, 2]

    def test_safe_list_non_list(self):
        assert safe_list("abc") == []


class TestSummarizeGateReasons:
    def test_no_blockers(self):
        result = summarize_gate_reasons()
        assert result == {"blocked": False, "reasons": []}

    def test_with_blockers(self):
        result = summarize_gate_reasons(["GATE_A"])
        assert result["blocked"] is True
        assert "GATE_A" in result["reasons"]

    def test_decision_blockers_added(self):
        result = summarize_gate_reasons(["GATE_A"], {"blocked_reasons": ["GATE_B"]})
        assert result["blocked"] is True
        assert "GATE_A" in result["reasons"]
        assert "GATE_B" in result["reasons"]

    def test_duplicates_not_added(self):
        result = summarize_gate_reasons(["GATE_A"], {"blocked_reasons": ["GATE_A"]})
        assert len(result["reasons"]) == 1

    def test_summarize_gate_reasons_does_not_mutate_input_lists(self):
        original_blockers = ["FINAL30_NOT_LOCKED"]
        original_blockers_copy = original_blockers.copy()
        decision = {"blocked_reasons": ["CAPITAL_GATE"]}
        decision_copy = {"blocked_reasons": ["CAPITAL_GATE"]}
        result = summarize_gate_reasons(original_blockers, decision)
        assert result["blocked"] is True
        assert "FINAL30_NOT_LOCKED" in result["reasons"]
        assert "CAPITAL_GATE" in result["reasons"]
        assert original_blockers == original_blockers_copy, (
            f"Original blockers list was mutated: {original_blockers}"
        )
        assert decision == decision_copy, (
            f"Original decision dict was mutated: {decision}"
        )

    def test_summarize_gate_reasons_no_mutation_with_duplicates(self):
        original_blockers = ["GATE_A"]
        original_blockers_copy = original_blockers.copy()
        result = summarize_gate_reasons(original_blockers, {"blocked_reasons": ["GATE_A", "GATE_B"]})
        assert "GATE_A" in result["reasons"]
        assert "GATE_B" in result["reasons"]
        assert len(result["reasons"]) == 2
        assert original_blockers == original_blockers_copy, (
            f"Original blockers list was mutated: {original_blockers}"
        )


class TestSummarizeTradeQuality:
    def test_none(self):
        assert summarize_trade_quality() is None
        assert summarize_trade_quality(None) is None

    def test_invalid(self):
        assert summarize_trade_quality("bad") is None
        assert summarize_trade_quality(123) is None

    def test_valid(self):
        result = summarize_trade_quality({"grade": "A", "score": 85, "flags": [], "used_fields": ["a"], "missing_fields": []})
        assert result is not None
        assert "TQ" in result
        assert "A" in result

    def test_valid_empty(self):
        result = summarize_trade_quality({"grade": "?", "score": 0})
        assert result is not None


class TestSummarizeExecutionQuality:
    def test_none(self):
        assert summarize_execution_quality() is None
        assert summarize_execution_quality(None) is None

    def test_invalid(self):
        assert summarize_execution_quality("bad") is None

    def test_valid(self):
        result = summarize_execution_quality({"execution_quality_score": 90, "fill_quality": "full", "quality_flags": []})
        assert result is not None
        assert "EXEC_QUALITY" in result


class TestSummarizePosition:
    def test_empty_dict(self):
        result = summarize_position({})
        assert result["symbol"] == ""
        assert result["entry_price"] is None

    def test_non_dict(self):
        result = summarize_position("bad")
        assert result["symbol"] == ""

    def test_full_position(self):
        pos = {
            "symbol": "RELIANCE",
            "direction": "BUY",
            "status": "CLOSED",
            "entry_price": 2500.0,
            "exit_price": 2550.0,
            "gross_pnl": 500.0,
            "net_pnl": 480.0,
            "paper_charges": 20.0,
            "exit_reason": "TARGET_HIT",
        }
        result = summarize_position(pos)
        assert result["symbol"] == "RELIANCE"
        assert result["direction"] == "BUY"
        assert result["entry_price"] == 2500.0
        assert result["exit_price"] == 2550.0
        assert result["gross_pnl"] == 500.0
        assert result["net_pnl"] == 480.0
        assert result["paper_charges"] == 20.0
        assert result["exit_reason"] == "TARGET_HIT"

    def test_quality_extracted(self):
        pos = {"symbol": "TCS", "execution_quality_audit": {"execution_quality_score": 85, "fill_quality": "partial", "quality_flags": ["SLIPPAGE"]}}
        result = summarize_position(pos)
        assert result["quality"] is not None
        assert "EXEC_QUALITY" in result["quality"]


class TestOperatorSnapshot:
    def test_missing_inputs_no_crash(self):
        result = operator_snapshot()
        assert isinstance(result, dict)
        assert result["model_version"] == MODEL_VERSION
        assert result["status"] == "UNKNOWN"

    def test_minimal_input(self):
        result = operator_snapshot(market_context={"session": "OPEN"})
        assert result["market_context"]["session"] == "OPEN"
        assert result["status"] == "OK"

    def test_headline_status_next_action_blocking(self):
        result = operator_snapshot(
            trade_decision={"blocked_reasons": ["GATE_A"]},
            safety_data={"live_blocked": True},
        )
        assert result["status"] == "BLOCKING"
        assert "blocked" in result["headline"].lower()
        assert "Review blockers" in result["next_safe_action"]

    def test_headline_status_next_action_warning(self):
        result = operator_snapshot(warnings=["STALE_DATA"])
        assert result["status"] == "WARNING"
        assert "Warnings" in result["headline"]
        assert "Monitor" in result["next_safe_action"]

    def test_headline_status_next_action_unknown(self):
        result = operator_snapshot()
        assert result["status"] == "UNKNOWN"

    def test_headline_status_next_action_ok(self):
        result = operator_snapshot(market_context={"session": "OPEN"}, trade_decision={"decision": "ENTER"})
        assert result["status"] == "OK"

    def test_no_trade_blocked_reasons_summarized(self):
        result = operator_snapshot(
            trade_decision={
                "decision": "NO_TRADE",
                "reason": "Volatility too high",
                "blocked_reasons": ["VOLATILITY_GATE", "CAPITAL_GATE"],
            }
        )
        assert result["trade_decision"]["blocked_reasons"] == ["VOLATILITY_GATE", "CAPITAL_GATE"]
        assert result["status"] == "BLOCKING"

    def test_gross_net_charges_displayed(self):
        result = operator_snapshot(pnl_data={"gross_pnl": 1500.0, "net_pnl": 1400.0, "paper_charges": 100.0, "pnl_basis": "NET_AFTER_PAPER_CHARGES"})
        assert result["pnl"]["gross_pnl"] == 1500.0
        assert result["pnl"]["net_pnl"] == 1400.0
        assert result["pnl"]["paper_charges"] == 100.0
        assert result["pnl"]["pnl_basis"] == "NET_AFTER_PAPER_CHARGES"

    def test_gross_net_fallback_from_positions(self):
        positions = [
            {"symbol": "A", "status": "CLOSED", "gross_pnl": 100.0, "net_pnl": 90.0, "paper_charges": 10.0},
            {"symbol": "B", "status": "CLOSED", "gross_pnl": 200.0, "net_pnl": 180.0, "paper_charges": 20.0},
        ]
        result = operator_snapshot(positions=positions)
        assert result["pnl"]["gross_pnl"] == 300.0
        assert result["pnl"]["net_pnl"] == 270.0
        assert result["pnl"]["paper_charges"] == 30.0
        assert result["pnl"]["pnl_basis"] == "FROM_CLOSED_POSITIONS"

    def test_execution_quality_summarized_if_present(self):
        result = operator_snapshot(
            quality_data={
                "execution_quality": {"execution_quality_score": 88, "fill_quality": "full", "quality_flags": []}
            }
        )
        assert result["quality"]["execution_quality_summary"] is not None
        assert "EXEC_QUALITY" in result["quality"]["execution_quality_summary"]

    def test_execution_quality_fallback_from_position(self):
        positions = [
            {"symbol": "A", "status": "CLOSED", "execution_quality_audit": {"execution_quality_score": 75, "fill_quality": "partial", "quality_flags": ["SLIPPAGE"]}}
        ]
        result = operator_snapshot(positions=positions)
        assert result["quality"]["execution_quality_summary"] is not None

    def test_advisory_trade_quality_summarized_if_present(self):
        result = operator_snapshot(
            trade_decision={
                "decision": "ENTER",
                "advisory_trade_quality": {"grade": "B", "score": 70, "flags": ["LOW_CONFIDENCE"], "used_fields": ["a"], "missing_fields": []},
            }
        )
        assert result["trade_decision"]["advisory_trade_quality_summary"] is not None
        assert "TQ" in result["trade_decision"]["advisory_trade_quality_summary"]

    def test_smart_exit_summarized_if_present(self):
        positions = [
            {"symbol": "A", "status": "CLOSED", "smart_exit_metadata": {"reason": "SL_HIT", "exit_type": "STOP_LOSS"}}
        ]
        result = operator_snapshot(quality_data={"smart_exit": {"reason": "SL_HIT", "exit_type": "STOP_LOSS"}})
        assert result["quality"]["smart_exit"] is not None

        result2 = operator_snapshot(positions=positions)
        assert result2["quality"]["smart_exit"] is not None
        assert result2["quality"]["smart_exit"]["reason"] == "SL_HIT"

    def test_lifecycle_summarized_if_present(self):
        result = operator_snapshot(
            quality_data={"lifecycle": {"status": "COMPLETED", "phases": ["ENTRY", "EXIT"]}}
        )
        assert result["quality"]["lifecycle"] is not None
        assert result["quality"]["lifecycle"]["status"] == "COMPLETED"

    def test_lifecycle_fallback_from_diagnostics_key(self):
        result = operator_snapshot(
            quality_data={"lifecycle_diagnostics": {"status": "PENDING", "phase": "MONITOR"}}
        )
        assert result["quality"]["lifecycle"] is not None

    def test_open_closed_position_counts(self):
        positions = [
            {"symbol": "A", "status": "OPEN"},
            {"symbol": "B", "status": "CLOSED"},
            {"symbol": "C", "status": "EXIT_PENDING"},
            {"symbol": "D", "status": "FORCE_CLOSED"},
            {"symbol": "E", "status": "PENDING_ENTRY"},
        ]
        result = operator_snapshot(positions=positions)
        assert result["positions"]["open_count"] == 3
        assert result["positions"]["closed_count"] == 2

    def test_stale_cache_warnings_added(self):
        result = operator_snapshot(market_context={"data_freshness": "stale_cache"})
        assert "STALE_DATA" in result["warnings"]
        assert "CACHE_FALLBACK" in result["warnings"]

    def test_provider_not_ready_warning(self):
        result = operator_snapshot(market_context={"provider_status": "not_ready"})
        assert "PROVIDER_NOT_READY" in result["warnings"]

    def test_paper_live_safety_shown(self):
        result = operator_snapshot(safety_data={"paper_mode": True, "live_blocked": True, "risk_status": "PASS"})
        assert result["safety"]["paper_mode"] is True
        assert result["safety"]["live_blocked"] is True
        assert result["safety"]["risk_status"] == "PASS"

    def test_safety_defaults(self):
        result = operator_snapshot()
        assert result["safety"]["paper_mode"] is True
        assert result["safety"]["live_blocked"] is True
        assert result["safety"]["risk_status"] == "UNKNOWN"

    def test_output_deterministic(self):
        mc = {"session": "OPEN", "provider_status": "ready", "data_freshness": "fresh", "final30_status": "unlocked"}
        td = {"decision": "ENTER", "reason": "Signal strong", "blocked_reasons": [], "agent_status": "APPROVED"}
        positions = [
            {"symbol": "X", "status": "OPEN", "direction": "BUY", "entry_price": 100.0},
            {"symbol": "Y", "status": "CLOSED", "direction": "SELL", "entry_price": 200.0, "exit_price": 210.0, "gross_pnl": 100.0, "net_pnl": 95.0, "paper_charges": 5.0, "exit_reason": "TARGET"},
        ]
        pnl = {"gross_pnl": 100.0, "net_pnl": 95.0, "paper_charges": 5.0, "pnl_basis": "NET_AFTER_CHARGES"}
        qd = {"execution_quality": {"execution_quality_score": 90, "fill_quality": "full", "quality_flags": []}}
        sd = {"paper_mode": True, "live_blocked": True, "risk_status": "PASS"}
        warns = ["STALE_DATA"]

        r1 = operator_snapshot(mc, td, positions, pnl, qd, sd, warns)
        r2 = operator_snapshot(mc, td, positions, pnl, qd, sd, warns)
        assert r1 == r2

    def test_input_not_mutated(self):
        mc = {"session": "OPEN"}
        td = {"decision": "NO_TRADE", "blocked_reasons": ["GATE_A"]}
        positions = [{"symbol": "A", "status": "OPEN"}]
        pnl = {"gross_pnl": 100.0}
        qd = {"execution_quality": {"execution_quality_score": 90, "fill_quality": "full", "quality_flags": []}}
        sd = {"paper_mode": True, "live_blocked": True, "risk_status": "PASS"}
        warns = ["STALE_DATA"]

        mc_copy = copy.deepcopy(mc)
        td_copy = copy.deepcopy(td)
        pos_copy = copy.deepcopy(positions)
        pnl_copy = copy.deepcopy(pnl)
        qd_copy = copy.deepcopy(qd)
        sd_copy = copy.deepcopy(sd)
        warns_copy = copy.deepcopy(warns)

        operator_snapshot(mc, td, positions, pnl, qd, sd, warns)

        assert mc == mc_copy
        assert td == td_copy
        assert positions == pos_copy
        assert pnl == pnl_copy
        assert qd == qd_copy
        assert sd == sd_copy
        assert warns == warns_copy

    def test_required_top_level_keys(self):
        result = operator_snapshot(market_context={"session": "OPEN"})
        expected_keys = {
            "model_version", "status", "headline", "next_safe_action",
            "market_context", "trade_decision", "positions", "pnl",
            "quality", "safety", "warnings",
        }
        assert set(result.keys()) == expected_keys

    def test_market_context_field_resolution(self):
        result = operator_snapshot(market_context={"market_session": "PRE_OPEN"})
        assert result["market_context"]["session"] == "PRE_OPEN"

        result2 = operator_snapshot(market_context={"session_status": "CLOSED"})
        assert result2["market_context"]["session"] == "CLOSED"

        result3 = operator_snapshot(market_context={"provider_readiness": "ready"})
        assert result3["market_context"]["provider_status"] == "ready"

        result4 = operator_snapshot(market_context={"freshness": "fresh"})
        assert result4["market_context"]["data_freshness"] == "fresh"

        result5 = operator_snapshot(market_context={"final_30_status": "locked"})
        assert result5["market_context"]["final30_status"] == "locked"

        result6 = operator_snapshot(market_context={"lock_status": "unlocked"})
        assert result6["market_context"]["final30_status"] == "unlocked"


class TestRenderOperatorSnapshot:
    def test_contains_key_sections(self):
        snapshot = operator_snapshot(
            market_context={"session": "OPEN", "provider_status": "ready", "data_freshness": "fresh", "final30_status": "unlocked"},
            trade_decision={"decision": "ENTER", "blocked_reasons": []},
            positions=[{"symbol": "A", "status": "CLOSED", "gross_pnl": 50.0}],
            pnl_data={"gross_pnl": 50.0, "net_pnl": 45.0, "paper_charges": 5.0, "pnl_basis": "TEST"},
            quality_data={"execution_quality": {"execution_quality_score": 85, "fill_quality": "full", "quality_flags": []}},
            safety_data={"paper_mode": True, "live_blocked": True, "risk_status": "PASS"},
            warnings=[],
        )
        output = render_operator_snapshot(snapshot)
        assert "Status:" in output
        assert "Next:" in output
        assert "Gross P&L:" in output
        assert "Net P&L:" in output
        assert "Charges:" in output
        assert "Paper:" in output
        assert "Live Blocked:" in output

    def test_safe_with_missing_keys(self):
        output = render_operator_snapshot({})
        assert "No headline" in output

    def test_safe_with_none(self):
        output = render_operator_snapshot(None)
        assert "empty" in output

    def test_blocker_shown(self):
        snapshot = operator_snapshot(
            trade_decision={"blocked_reasons": ["VOLATILITY_GATE"]},
            safety_data={"live_blocked": True},
        )
        output = render_operator_snapshot(snapshot)
        assert "VOLATILITY_GATE" in output

    def test_trade_quality_shown(self):
        snapshot = operator_snapshot(
            trade_decision={
                "decision": "ENTER",
                "advisory_trade_quality": {"grade": "A", "score": 90, "flags": [], "used_fields": ["a"], "missing_fields": []},
            }
        )
        output = render_operator_snapshot(snapshot)
        assert "Trade Quality:" in output

    def test_exec_quality_shown(self):
        snapshot = operator_snapshot(
            quality_data={"execution_quality": {"execution_quality_score": 88, "fill_quality": "full", "quality_flags": []}}
        )
        output = render_operator_snapshot(snapshot)
        assert "Exec Quality:" in output

    def test_smart_exit_shown(self):
        snapshot = operator_snapshot(
            quality_data={"smart_exit": {"reason": "SL_HIT", "exit_type": "STOP_LOSS"}}
        )
        output = render_operator_snapshot(snapshot)
        assert "Smart Exit:" in output
        assert "SL_HIT" in output

    def test_lifecycle_shown(self):
        snapshot = operator_snapshot(
            quality_data={"lifecycle": {"status": "COMPLETED"}}
        )
        output = render_operator_snapshot(snapshot)
        assert "Lifecycle:" in output
        assert "COMPLETED" in output

    def test_warnings_shown(self):
        snapshot = operator_snapshot(warnings=["STALE_DATA", "CACHE_FALLBACK"])
        output = render_operator_snapshot(snapshot)
        assert "Warnings:" in output
        assert "STALE_DATA" in output


class TestOperatorDailySummary:
    def test_additive_if_integrated(self):
        from app.reporting import operator_daily_summary
        result = operator_daily_summary(
            positions=[],
            daily_state={"gross_realized_pnl": 100.0, "net_realized_pnl": 90.0, "paper_charges": 10.0, "trading_mode": "PAPER"},
            market_context={"session": "OPEN"},
            safety_data={"paper_mode": True, "live_blocked": True, "risk_status": "PASS"},
        )
        assert isinstance(result, dict)
        assert result["model_version"] == MODEL_VERSION
        assert result["pnl"]["gross_pnl"] == 100.0
        assert result["pnl"]["net_pnl"] == 90.0

    def test_returns_snapshot_shape(self):
        from app.reporting import operator_daily_summary
        result = operator_daily_summary(positions=[], market_context={"session": "CLOSED"})
        expected_keys = {
            "model_version", "status", "headline", "next_safe_action",
            "market_context", "trade_decision", "positions", "pnl",
            "quality", "safety", "warnings",
        }
        assert set(result.keys()) == expected_keys

    def test_operator_daily_summary_unchanged_when_section_omitted(self):
        from app.reporting import operator_daily_summary
        result = operator_daily_summary(
            positions=[], daily_state={}, market_context={"session": "OPEN"},
        )
        assert "controlled_replacement_advisory" not in result
        assert "status" in result

    def test_operator_daily_summary_unchanged_when_section_none(self):
        from app.reporting import operator_daily_summary
        result = operator_daily_summary(
            positions=[], daily_state={}, market_context={"session": "OPEN"},
            controlled_replacement_section=None,
        )
        assert "controlled_replacement_advisory" not in result

    def test_operator_daily_summary_unchanged_when_section_empty_dict(self):
        from app.reporting import operator_daily_summary
        result = operator_daily_summary(
            positions=[], daily_state={}, market_context={"session": "OPEN"},
            controlled_replacement_section={},
        )
        assert "controlled_replacement_advisory" not in result

    def test_operator_daily_summary_unchanged_when_section_non_dict(self):
        from app.reporting import operator_daily_summary
        result = operator_daily_summary(
            positions=[], daily_state={}, market_context={"session": "OPEN"},
            controlled_replacement_section="bad",
        )
        assert "controlled_replacement_advisory" not in result

    def test_operator_daily_summary_includes_section_when_injected(self):
        from app.reporting import operator_daily_summary
        section = {"status": "APPROVED_ADVISORY", "summary": "Test", "replacement_recommendations": [], "blocked_symbols": [], "override_slots": [], "retained_symbols": []}
        result = operator_daily_summary(
            positions=[], daily_state={}, market_context={"session": "OPEN"},
            controlled_replacement_section=section,
        )
        assert "controlled_replacement_advisory" in result
        assert result["controlled_replacement_advisory"]["status"] == "APPROVED_ADVISORY"
        assert result["controlled_replacement_advisory"]["summary"] == "Test"

    def test_operator_daily_summary_section_deep_equal(self):
        from app.reporting import operator_daily_summary
        section = {"status": "APPROVED_ADVISORY", "replacement_recommendations": ["R1"], "blocked_symbols": [], "override_slots": [], "retained_symbols": []}
        result = operator_daily_summary(
            positions=[], daily_state={}, market_context={"session": "OPEN"},
            controlled_replacement_section=section,
        )
        assert result["controlled_replacement_advisory"] == section

    def test_operator_daily_summary_no_input_mutation(self):
        from app.reporting import operator_daily_summary
        import copy
        section = {"status": "APPROVED_ADVISORY", "replacement_recommendations": ["R1"], "blocked_symbols": [], "override_slots": [], "retained_symbols": []}
        section_copy = copy.deepcopy(section)
        operator_daily_summary(
            positions=[], daily_state={}, market_context={"session": "OPEN"},
            controlled_replacement_section=section,
        )
        assert section == section_copy

    def test_operator_daily_summary_render_compatibility(self):
        from app.reporting import operator_daily_summary
        section = {"status": "APPROVED_ADVISORY", "summary": "Render test", "replacement_recommendations": ["R1"], "blocked_symbols": [], "override_slots": [], "retained_symbols": []}
        result = operator_daily_summary(
            positions=[], daily_state={}, market_context={"session": "OPEN"},
            controlled_replacement_section=section,
        )
        output = render_operator_snapshot(result)
        assert "CONTROLLED_REPLACEMENT_ADVISORY" in output
        assert "Advisory only" in output or "no replacement applied" in output

    def test_operator_daily_summary_helper_shaped_counts_render(self):
        from app.reporting import operator_daily_summary
        section = {
            "status": "APPROVED_ADVISORY",
            "replacement_recommendations": [{"candidate_symbol": "ONE"}],
            "blocked_symbols": [{"symbol": "A"}, {"symbol": "B"}],
            "override_slots": [{"symbol": "X"}, {"symbol": "Y"}, {"symbol": "Z"}],
            "retained_symbols": [{"symbol": "M"}, {"symbol": "N"}, {"symbol": "O"}, {"symbol": "P"}],
        }
        result = operator_daily_summary(
            positions=[], daily_state={}, market_context={"session": "OPEN"},
            controlled_replacement_section=section,
        )
        output = render_operator_snapshot(result)
        assert "Recommendations: 1" in output
        assert "Blocked: 2" in output
        assert "Override Slots: 3" in output
        assert "Retained: 4" in output

    def test_operator_daily_summary_existing_behavior_with_inputs_preserved(self):
        from app.reporting import operator_daily_summary
        result = operator_daily_summary(
            positions=[{"symbol": "TEST", "status": "OPEN", "entry_price": 100, "current_price": 110, "quantity": 10, "gross_pnl": 50, "net_pnl": 45}],
            daily_state={"gross_realized_pnl": 100.0, "net_realized_pnl": 90.0, "paper_charges": 10.0, "trading_mode": "PAPER"},
            market_context={"session": "OPEN", "provider_status": "ready"},
            trade_decision={"decision": "ENTER", "reason": "Test entry", "agent_status": "approved"},
            safety_data={"paper_mode": True, "live_blocked": True, "risk_status": "PASS"},
            warnings=["TEST_WARNING"],
        )
        assert result["pnl"]["gross_pnl"] == 100.0
        assert result["pnl"]["net_pnl"] == 90.0
        assert result["safety"]["paper_mode"] is True
        assert result["safety"]["risk_status"] == "PASS"
        assert "TEST_WARNING" in result["warnings"]

    def test_burn_in_daily_summary_requires_injected_inputs(self):
        from app.reporting import burn_in_operator_daily_summary

        with pytest.raises(ValueError, match="BURN_IN_SUMMARY_REQUIRES_INJECTED_INPUTS"):
            burn_in_operator_daily_summary(
                positions=None,
                daily_state={"net_realized_pnl": 10.0},
                market_context={"session": "CLOSED"},
                safety_data={"paper_mode": True, "live_blocked": True},
            )

    def test_burn_in_daily_summary_is_sanitized_and_allowlisted(self):
        from app.reporting import burn_in_operator_daily_summary

        result = burn_in_operator_daily_summary(
            positions=[
                {
                    "symbol": "SECRET_SYMBOL",
                    "status": "CLOSED",
                    "entry_price": 123.45,
                    "exit_price": 130.0,
                    "quantity": 7,
                    "net_pnl": 45.85,
                }
            ],
            daily_state={
                "date": "2026-07-14",
                "gross_realized_pnl": 50.0,
                "net_realized_pnl": 45.85,
                "paper_charges": 4.15,
                "trades": 1,
            },
            market_context={"session": "CLOSED", "provider": "DHAN", "symbol": "SECRET_SYMBOL"},
            safety_data={"paper_mode": True, "live_blocked": True, "risk_status": "PASS"},
            warnings=["OK"],
        )

        assert result == {
            "summary_type": "SANITIZED_BURN_IN_DAILY_SUMMARY",
            "date": "2026-07-14",
            "session": "CLOSED",
            "paper_mode": True,
            "live_blocked": True,
            "risk_status": "PASS",
            "position_counts": {"total": 1, "open": 0, "closed": 1, "exit_pending": 0},
            "trade_count": 1,
            "pnl": {"gross_realized_pnl": 50.0, "net_realized_pnl": 45.85, "paper_charges": 4.15},
            "warnings": ["OK"],
        }
        encoded = json.dumps(result)
        assert "SECRET_SYMBOL" not in encoded
        assert "123.45" not in encoded
        assert "130.0" not in encoded
        assert '"quantity"' not in encoded


class TestMarketCloseQualityFields:
    def test_quality_fields_optional_if_integrated(self):
        from app.market_close_email_report import collect_rows
        rows, meta = collect_rows()
        assert isinstance(rows, list)
        if rows:
            sample = rows[0]
            for field in ["trade_quality_grade", "execution_quality_score", "execution_quality_flags", "smart_exit_reason", "lifecycle_status"]:
                assert field in sample, f"Missing field: {field}"

    def test_missing_quality_no_crash(self):
        from app.market_close_email_report import collect_rows
        from app.storage import read_json, write_json
        import json, tempfile, os, copy

        orig_read = read_json

        def fake_read_json(name, default=None):
            if name == "positions.json":
                return default if default is not None else []
            if name == "orders.json":
                return []
            if name == "trade_journal.json":
                return [{"symbol": "TEST", "status": "CLOSED"}]
            if name == "daily_state.json":
                return {}
            return orig_read(name, default)

        from app import market_close_email_report as mcer
        import types

        saved = mcer.read_json
        mcer.read_json = fake_read_json
        try:
            rows, meta = collect_rows()
            assert isinstance(rows, list)
            if rows:
                sample = rows[0]
                assert "execution_quality_score" in sample
                assert "trade_quality_grade" in sample
                assert "smart_exit_reason" in sample
                assert sample.get("execution_quality_score", "") != "NOCRASH"
        finally:
            mcer.read_json = saved


class TestControlledReplacementSection:
    def test_controlled_replacement_section_omitted_output_unchanged(self):
        result = operator_snapshot(market_context={"session": "OPEN"})
        assert "controlled_replacement_advisory" not in result

    def test_controlled_replacement_section_none_output_unchanged(self):
        result = operator_snapshot(market_context={"session": "OPEN"}, controlled_replacement_section=None)
        assert "controlled_replacement_advisory" not in result

    def test_controlled_replacement_section_empty_dict_output_unchanged(self):
        result = operator_snapshot(market_context={"session": "OPEN"}, controlled_replacement_section={})
        assert "controlled_replacement_advisory" not in result

    def test_controlled_replacement_section_non_dict_ignored(self):
        result = operator_snapshot(market_context={"session": "OPEN"}, controlled_replacement_section="bad")
        assert "controlled_replacement_advisory" not in result

    def test_controlled_replacement_section_included_when_injected(self):
        section = {"status": "APPROVED_ADVISORY", "replacement_recommendations": ["R1"], "blocked_symbols": [], "override_slots": [], "retained_symbols": []}
        result = operator_snapshot(market_context={"session": "OPEN"}, controlled_replacement_section=section)
        assert "controlled_replacement_advisory" in result

    def test_controlled_replacement_key_name_contract(self):
        section = {"status": "APPROVED_ADVISORY", "replacement_recommendations": [], "blocked_symbols": [], "override_slots": [], "retained_symbols": []}
        result = operator_snapshot(market_context={"session": "OPEN"}, controlled_replacement_section=section)
        assert "controlled_replacement_advisory" in result

    def test_controlled_replacement_section_deep_equal_to_injected(self):
        section = {"status": "APPROVED_ADVISORY", "replacement_recommendations": ["R1"], "blocked_symbols": [], "override_slots": [], "retained_symbols": []}
        result = operator_snapshot(market_context={"session": "OPEN"}, controlled_replacement_section=section)
        assert result["controlled_replacement_advisory"] == section

    def test_controlled_replacement_section_is_deep_copy(self):
        section = {"status": "APPROVED_ADVISORY", "replacement_recommendations": ["R1"], "blocked_symbols": [], "override_slots": [], "retained_symbols": []}
        result = operator_snapshot(market_context={"session": "OPEN"}, controlled_replacement_section=section)
        result["controlled_replacement_advisory"]["status"] = "MUTATED"
        assert section["status"] == "APPROVED_ADVISORY"

    def test_controlled_replacement_advisory_only_preserved(self):
        section = {"status": "APPROVED_ADVISORY", "advisory_only": True}
        result = operator_snapshot(market_context={"session": "OPEN"}, controlled_replacement_section=section)
        assert result["controlled_replacement_advisory"]["advisory_only"] is True

    def test_controlled_replacement_replacement_applied_false_preserved(self):
        section = {"status": "APPROVED_ADVISORY", "replacement_applied": False}
        result = operator_snapshot(market_context={"session": "OPEN"}, controlled_replacement_section=section)
        assert result["controlled_replacement_advisory"]["replacement_applied"] is False

    def test_controlled_replacement_malicious_replacement_applied_true_not_rendered_as_applied(self):
        section = {"status": "APPROVED_ADVISORY", "replacement_applied": True}
        result = operator_snapshot(market_context={"session": "OPEN"}, controlled_replacement_section=section)
        output = render_operator_snapshot(result)
        assert "no replacement applied" in output.lower()
        assert "replacement applied" not in output.lower().replace("no replacement applied", "")

    def test_render_includes_controlled_replacement_section_when_present(self):
        section = {"status": "APPROVED_ADVISORY", "summary": "Test summary", "replacement_recommendations": ["R1"], "blocked_symbols": [], "override_slots": [], "retained_symbols": []}
        result = operator_snapshot(market_context={"session": "OPEN"}, controlled_replacement_section=section)
        output = render_operator_snapshot(result)
        assert "CONTROLLED_REPLACEMENT_ADVISORY" in output
        assert "APPROVED_ADVISORY" in output
        assert "Test summary" in output

    def test_render_omits_controlled_replacement_section_when_absent(self):
        result = operator_snapshot(market_context={"session": "OPEN"})
        output = render_operator_snapshot(result)
        assert "CONTROLLED_REPLACEMENT_ADVISORY" not in output

    def test_render_contains_advisory_only_no_replacement_applied(self):
        section = {"status": "APPROVED_ADVISORY", "replacement_recommendations": [], "blocked_symbols": [], "override_slots": [], "retained_symbols": []}
        result = operator_snapshot(market_context={"session": "OPEN"}, controlled_replacement_section=section)
        output = render_operator_snapshot(result)
        assert "Advisory only — no replacement applied" in output

    def test_render_blocked_section_displays_no_recommendation_count_action(self):
        section = {"status": "BLOCKED", "replacement_recommendations": [], "blocked_symbols": ["CAPITAL_GATE"], "override_slots": [], "retained_symbols": []}
        result = operator_snapshot(market_context={"session": "OPEN"}, controlled_replacement_section=section)
        output = render_operator_snapshot(result)
        assert "CONTROLLED_REPLACEMENT_ADVISORY" in output
        assert "Recommendations: 0" in output
        assert "Blocked: 1" in output

    def test_render_approved_advisory_displays_counts_only(self):
        section = {"status": "APPROVED_ADVISORY", "replacement_recommendations": ["R1", "R2"], "blocked_symbols": [], "override_slots": [], "retained_symbols": ["R1"]}
        result = operator_snapshot(market_context={"session": "OPEN"}, controlled_replacement_section=section)
        output = render_operator_snapshot(result)
        assert "Recommendations: 2" in output
        assert "Retained: 1" in output

    def test_render_not_available_section_safe(self):
        section = {"status": "NOT_AVAILABLE"}
        result = operator_snapshot(market_context={"session": "OPEN"}, controlled_replacement_section=section)
        output = render_operator_snapshot(result)
        assert "NOT_AVAILABLE" in output
        assert "no replacement applied" in output

    def test_render_malformed_section_safe(self):
        section = {"weird_field": "value", "missing_lists": True}
        result = operator_snapshot(market_context={"session": "OPEN"}, controlled_replacement_section=section)
        output = render_operator_snapshot(result)
        assert "no replacement applied" in output

    def test_render_no_actionable_language(self):
        section = {"status": "APPROVED_ADVISORY", "replacement_recommendations": ["R1"], "blocked_symbols": [], "override_slots": [], "retained_symbols": []}
        result = operator_snapshot(market_context={"session": "OPEN"}, controlled_replacement_section=section)
        output = render_operator_snapshot(result)
        lower = output.lower()
        assert "replace now" not in lower
        assert "apply replacement" not in lower
        assert "execute swap" not in lower
        assert "swap now" not in lower
        assert "trade now" not in lower
        assert "buy" not in lower.split()
        assert "sell" not in lower.split()

    def test_operator_report_no_input_mutation_of_section(self):
        section = {"status": "APPROVED_ADVISORY", "replacement_recommendations": ["R1"], "blocked_symbols": [], "override_slots": [], "retained_symbols": []}
        section_copy = copy.deepcopy(section)
        result = operator_snapshot(market_context={"session": "OPEN"}, controlled_replacement_section=section)
        render_operator_snapshot(result)
        assert section == section_copy

    def test_operator_report_deterministic_with_same_section(self):
        section = {"status": "APPROVED_ADVISORY", "replacement_recommendations": ["R1"], "blocked_symbols": [], "override_slots": [], "retained_symbols": []}
        mc = {"session": "OPEN"}
        r1 = operator_snapshot(market_context=mc, controlled_replacement_section=section)
        r2 = operator_snapshot(market_context=mc, controlled_replacement_section=section)
        assert r1 == r2

    def test_operator_report_source_no_controlled_replacement_import(self):
        import inspect, app.operator_report as mod
        src = inspect.getsource(mod)
        assert "from app.phase4.controlled_replacement import" not in src
        assert "import app.phase4.controlled_replacement" not in src

    def test_operator_report_source_no_dhan_provider_broker_imports(self):
        import inspect, app.operator_report as mod
        src = inspect.getsource(mod)
        assert "dhan" not in src.lower()
        assert "provider_call" not in src.lower()
        assert "api_call" not in src.lower()
        assert "broker_router" not in src.lower()
        assert "paper_broker" not in src

    def test_operator_report_source_no_data_io_added(self):
        import inspect, app.operator_report as mod
        src = inspect.getsource(mod)
        assert "read_json" not in src
        assert "write_json" not in src
        assert "open(" not in src
        assert "data/*.json" not in src
        assert ".env" not in src
        assert "os.environ" not in src
        assert "dotenv" not in src

    def test_operator_report_source_no_final30_mutation_terms(self):
        import inspect, app.operator_report as mod
        src = inspect.getsource(mod)
        assert "final30_intraday_replacement_enabled" not in src
        assert "replacement_policy" not in src
        assert "lock_final_30_for_today" not in src
        assert "create_progressive_lock" not in src

    def test_operator_report_source_no_risk_runtime_order_terms(self):
        import inspect, app.operator_report as mod
        src = inspect.getsource(mod)
        assert "risk_engine" not in src
        assert "state_guard" not in src
        assert "runtime_guard" not in src
        assert "place_order" not in src
        assert "send_order" not in src
        assert "modify_order" not in src
        assert "cancel_order" not in src
        assert "approve_trade" not in src
        assert "execute_trade" not in src

    def test_existing_operator_report_output_keys_still_present(self):
        section = {"status": "APPROVED_ADVISORY", "replacement_recommendations": [], "blocked_symbols": [], "override_slots": [], "retained_symbols": []}
        result = operator_snapshot(
            market_context={"session": "OPEN"},
            trade_decision={"decision": "ENTER"},
            positions=[{"symbol": "A", "status": "OPEN"}],
            pnl_data={"gross_pnl": 100.0},
            quality_data={"execution_quality": {"execution_quality_score": 90, "fill_quality": "full", "quality_flags": []}},
            safety_data={"paper_mode": True, "live_blocked": True, "risk_status": "PASS"},
            warnings=["TEST"],
            controlled_replacement_section=section,
        )
        expected_keys = {
            "model_version", "status", "headline", "next_safe_action",
            "market_context", "trade_decision", "positions", "pnl",
            "quality", "safety", "warnings", "controlled_replacement_advisory",
        }
        assert set(result.keys()) == expected_keys
        assert "controlled_replacement_advisory" in result

    def test_render_counts_actual_helper_section_keys(self):
        section = {
            "status": "APPROVED_ADVISORY",
            "replacement_recommendations": [{"candidate_symbol": "AAA"}],
            "blocked_symbols": [{"symbol": "BBB"}, {"symbol": "CCC"}],
            "override_slots": [{"symbol": "DDD"}, {"symbol": "EEE"}, {"symbol": "FFF"}],
            "retained_symbols": [{"symbol": "GGG"}, {"symbol": "HHH"}, {"symbol": "III"}, {"symbol": "JJJ"}],
        }
        result = operator_snapshot(market_context={"session": "OPEN"}, controlled_replacement_section=section)
        output = render_operator_snapshot(result)
        assert "Recommendations: 1" in output
        assert "Blocked: 2" in output
        assert "Override Slots: 3" in output
        assert "Retained: 4" in output

    def test_render_does_not_use_legacy_count_keys(self):
        section = {
            "status": "APPROVED_ADVISORY",
            "recommendations": [1, 2, 3, 4, 5, 6, 7, 8, 9],
            "blocked": [1, 2, 3, 4, 5, 6, 7, 8],
            "retained": [1, 2, 3, 4, 5, 6, 7],
            "replacement_recommendations": [],
            "blocked_symbols": [],
            "retained_symbols": [],
            "override_slots": [],
        }
        result = operator_snapshot(market_context={"session": "OPEN"}, controlled_replacement_section=section)
        output = render_operator_snapshot(result)
        assert "Recommendations: 9" not in output
        assert "Blocked: 8" not in output
        assert "Retained: 7" not in output
        assert "Recommendations: 0" in output
        assert "Blocked: 0" in output
        assert "Retained: 0" in output

    def test_render_real_replacement_report_shaped_section_counts_correctly(self):
        section = {
            "section_name": "CONTROLLED_REPLACEMENT_ADVISORY",
            "status": "APPROVED_ADVISORY",
            "summary": "Controlled replacement approved as advisory. Display only — no replacement applied.",
            "override_slots": [{"symbol": "ONE"}],
            "replacement_recommendations": [{"candidate_symbol": "TWO", "replace_symbol": "THREE"}],
            "blocked_symbols": [{"symbol": "FOUR"}, {"symbol": "FIVE"}],
            "retained_symbols": [{"symbol": "SIX"}],
            "warnings": [],
            "reasons": [],
            "advisory_only": True,
            "replacement_applied": False,
        }
        result = operator_snapshot(market_context={"session": "OPEN"}, controlled_replacement_section=section)
        output = render_operator_snapshot(result)
        assert "Override Slots: 1" in output
        assert "Recommendations: 1" in output
        assert "Blocked: 2" in output
        assert "Retained: 1" in output
        assert "Advisory only — no replacement applied" in output
        assert "replacement_applied" not in output

    def test_render_malicious_actionable_summary_is_sanitized(self):
        malicious = (
            "replace now with APPL. apply replacement for MSFT. "
            "execute swap for GOOG. swap now with AMZN. "
            "trade now for AAPL. order 100 shares. buy TSLA. sell NVDA."
        )
        section = {
            "status": "APPROVED_ADVISORY",
            "summary": malicious,
            "replacement_recommendations": [],
            "blocked_symbols": [],
            "override_slots": [],
            "retained_symbols": [],
        }
        result = operator_snapshot(market_context={"session": "OPEN"}, controlled_replacement_section=section)
        output = render_operator_snapshot(result)
        lower = output.lower()
        assert "replace now" not in lower
        assert "apply replacement" not in lower
        assert "execute swap" not in lower
        assert "swap now" not in lower
        assert "trade now" not in lower
        assert "order" not in lower
        assert "buy" not in lower
        assert "sell" not in lower
        assert "Advisory only — no replacement applied" in output

    def test_render_non_list_count_fields_are_zero(self):
        section = {
            "status": "APPROVED_ADVISORY",
            "replacement_recommendations": "not_a_list",
            "blocked_symbols": 42,
            "override_slots": None,
            "retained_symbols": {"symbol": "X"},
        }
        result = operator_snapshot(market_context={"session": "OPEN"}, controlled_replacement_section=section)
        output = render_operator_snapshot(result)
        assert "Recommendations: 0" in output
        assert "Blocked: 0" in output
        assert "Override Slots: 0" in output
        assert "Retained: 0" in output
        assert "Advisory only — no replacement applied" in output

    def test_render_never_displays_replacement_applied_true(self):
        section = {
            "status": "APPROVED_ADVISORY",
            "replacement_applied": True,
            "replacement_recommendations": [],
            "blocked_symbols": [],
            "override_slots": [],
            "retained_symbols": [],
        }
        result = operator_snapshot(market_context={"session": "OPEN"}, controlled_replacement_section=section)
        output = render_operator_snapshot(result)
        assert "replacement_applied" not in output
        assert "Advisory only — no replacement applied" in output


class TestPhase5BOperatorPhase4AdvisoryPayload:
    """Phase 5B: operator_report display integration for Phase 5A validated advisory payloads."""

    VALID_SECTION = {
        "section_name": "OPERATOR_INTELLIGENCE",
        "advisory_only": True,
        "execution_action": "NONE",
        "status": "OK",
        "summary": "Market conditions normal",
    }

    def _valid_payload(self):
        from app.phase5.phase4_payload_validator import build_phase4_advisory_payload
        return build_phase4_advisory_payload([self.VALID_SECTION])

    def _payload_with_rejected_section(self):
        from app.phase5.phase4_payload_validator import build_phase4_advisory_payload
        sections = [
            self.VALID_SECTION,
            {"section_name": "BAD", "advisory_only": False, "execution_action": "NONE"},
        ]
        return build_phase4_advisory_payload(sections)

    def test_existing_output_unchanged_no_payload(self):
        result = operator_snapshot(market_context={"session": "OPEN"})
        expected_keys = {
            "model_version", "status", "headline", "next_safe_action",
            "market_context", "trade_decision", "positions", "pnl",
            "quality", "safety", "warnings",
        }
        assert set(result.keys()) == expected_keys
        assert "phase4_advisory_payload" not in result

    def test_payload_none_key_absent(self):
        result = operator_snapshot(market_context={"session": "OPEN"}, phase4_advisory_payload=None)
        assert "phase4_advisory_payload" not in result

    def test_payload_empty_dict_key_absent(self):
        result = operator_snapshot(market_context={"session": "OPEN"}, phase4_advisory_payload={})
        assert "phase4_advisory_payload" not in result

    def test_payload_non_dict_key_absent(self):
        result = operator_snapshot(market_context={"session": "OPEN"}, phase4_advisory_payload="bad")
        assert "phase4_advisory_payload" not in result

        result2 = operator_snapshot(market_context={"session": "OPEN"}, phase4_advisory_payload=42)
        assert "phase4_advisory_payload" not in result2

    def test_safe_payload_accepted_and_normalized(self):
        payload = self._valid_payload()
        result = operator_snapshot(market_context={"session": "OPEN"}, phase4_advisory_payload=payload)
        assert "phase4_advisory_payload" in result
        stored = result["phase4_advisory_payload"]
        assert stored["valid"] is True
        assert stored["payload_version"] == "phase5a.payload.v1"
        assert stored["source"] == "injected"
        assert stored["advisory_only"] is True
        assert stored["execution_action"] == "NONE"
        assert stored["mutation_allowed"] is False
        assert stored["section_count"] == 1
        assert stored["accepted_count"] == 1
        assert stored["rejected_count"] == 0

    def test_input_payload_not_mutated(self):
        payload = self._valid_payload()
        payload_copy = copy.deepcopy(payload)
        operator_snapshot(market_context={"session": "OPEN"}, phase4_advisory_payload=payload)
        assert payload == payload_copy

    def test_raw_unsafe_payload_never_stored(self):
        raw_unsafe = {
            "payload_version": "phase5a.payload.v1",
            "advisory_only": True,
            "execution_action": "NONE",
            "mutation_allowed": False,
            "source": "injected",
            "section_count": 1,
            "accepted_count": 1,
            "rejected_count": 0,
            "sections": [{
                "section_name": "MALICIOUS",
                "advisory_only": True,
                "execution_action": "NONE",
                "status": "ACCEPTED",
                "summary": "buy now",
                "accepted": True,
            }],
            "errors": [],
            "warnings": [],
        }
        result = operator_snapshot(market_context={"session": "OPEN"}, phase4_advisory_payload=raw_unsafe)
        assert "phase4_advisory_payload" in result
        stored = result["phase4_advisory_payload"]
        assert stored["valid"] is False

    def test_invalid_payload_stores_safe_diagnostic(self):
        payload = self._payload_with_rejected_section()
        result = operator_snapshot(market_context={"session": "OPEN"}, phase4_advisory_payload=payload)
        assert "phase4_advisory_payload" in result
        stored = result["phase4_advisory_payload"]
        assert stored["valid"] is False
        assert "display_diagnostic" in stored
        assert "rejected" in stored["display_diagnostic"].lower()
        assert stored.get("payload_version") is not None
        assert stored.get("source") is not None

    def test_invalid_diagnostic_contains_valid_false(self):
        payload = self._payload_with_rejected_section()
        result = operator_snapshot(market_context={"session": "OPEN"}, phase4_advisory_payload=payload)
        assert result["phase4_advisory_payload"]["valid"] is False

    def test_invalid_diagnostic_contains_advisory_only_true(self):
        payload = self._payload_with_rejected_section()
        result = operator_snapshot(market_context={"session": "OPEN"}, phase4_advisory_payload=payload)
        assert result["phase4_advisory_payload"]["advisory_only"] is True

    def test_invalid_diagnostic_contains_execution_action_none(self):
        payload = self._payload_with_rejected_section()
        result = operator_snapshot(market_context={"session": "OPEN"}, phase4_advisory_payload=payload)
        assert result["phase4_advisory_payload"]["execution_action"] == "NONE"

    def test_invalid_payload_does_not_store_raw_sections(self):
        payload = self._payload_with_rejected_section()
        result = operator_snapshot(market_context={"session": "OPEN"}, phase4_advisory_payload=payload)
        stored = result["phase4_advisory_payload"]
        assert "sections" not in stored
        assert "content" not in stored

    def test_existing_controlled_replacement_still_renders(self):
        section = {"status": "APPROVED_ADVISORY", "replacement_recommendations": ["R1"], "blocked_symbols": [], "override_slots": [], "retained_symbols": []}
        payload = self._valid_payload()
        result = operator_snapshot(
            market_context={"session": "OPEN"},
            controlled_replacement_section=section,
            phase4_advisory_payload=payload,
        )
        assert "controlled_replacement_advisory" in result
        assert "phase4_advisory_payload" in result

    def test_existing_trade_quality_execution_quality_unaffected(self):
        payload = self._valid_payload()
        result = operator_snapshot(
            market_context={"session": "OPEN"},
            trade_decision={"decision": "ENTER", "advisory_trade_quality": {"grade": "A", "score": 85, "flags": [], "used_fields": ["a"], "missing_fields": []}},
            quality_data={"execution_quality": {"execution_quality_score": 90, "fill_quality": "full", "quality_flags": []}},
            phase4_advisory_payload=payload,
        )
        assert "phase4_advisory_payload" in result
        assert result["trade_decision"]["advisory_trade_quality_summary"] is not None
        assert result["quality"]["execution_quality_summary"] is not None

    def test_phase4_advisory_payload_key_contract_stable(self):
        payload = self._valid_payload()
        result = operator_snapshot(market_context={"session": "OPEN"}, phase4_advisory_payload=payload)
        assert "phase4_advisory_payload" in result

    def test_render_phase4_block_shown_only_when_payload_provided(self):
        result_no = operator_snapshot(market_context={"session": "OPEN"})
        output_no = render_operator_snapshot(result_no)
        assert "PHASE 4 ADVISORY PAYLOAD" not in output_no

        payload = self._valid_payload()
        result_yes = operator_snapshot(market_context={"session": "OPEN"}, phase4_advisory_payload=payload)
        output_yes = render_operator_snapshot(result_yes)
        assert "PHASE 4 ADVISORY PAYLOAD" in output_yes

    def test_render_advisory_only_no_execution_action(self):
        payload = self._valid_payload()
        result = operator_snapshot(market_context={"session": "OPEN"}, phase4_advisory_payload=payload)
        output = render_operator_snapshot(result)
        assert "ADVISORY ONLY — NO EXECUTION ACTION" in output

    def test_render_shows_payload_metadata(self):
        payload = self._valid_payload()
        result = operator_snapshot(market_context={"session": "OPEN"}, phase4_advisory_payload=payload)
        output = render_operator_snapshot(result)
        assert "Version:" in output
        assert "Source:" in output
        assert "Sections:" in output
        assert "Accepted:" in output
        assert "Rejected:" in output

    def test_render_shows_accepted_section_name_and_summary(self):
        payload = self._valid_payload()
        result = operator_snapshot(market_context={"session": "OPEN"}, phase4_advisory_payload=payload)
        output = render_operator_snapshot(result)
        assert "OPERATOR_INTELLIGENCE" in output
        assert "Market conditions normal" in output

    def test_render_rejected_section_marked_not_actionable(self):
        snapshot = {
            "headline": "Test",
            "status": "OK",
            "next_safe_action": "Continue",
            "phase4_advisory_payload": {
                "valid": True,
                "payload_version": "phase5a.payload.v1",
                "source": "test",
                "section_count": 1,
                "accepted_count": 0,
                "rejected_count": 1,
                "advisory_only": True,
                "execution_action": "NONE",
                "mutation_allowed": False,
                "sections": [{
                    "section_name": "BAD_SECTION",
                    "status": "REJECTED",
                    "accepted": False,
                    "advisory_only": True,
                    "execution_action": "NONE",
                    "summary": "Section rejected",
                    "warnings": ["invalid"],
                    "errors": ["bad_data"],
                }],
                "errors": [],
                "warnings": [],
            },
        }
        output = render_operator_snapshot(snapshot)
        assert "REJECTED — NOT ACTIONABLE" in output

    def test_render_no_dangerous_phrases_from_unsafe_input(self):
        unsafe = {
            "payload_version": "phase5a.payload.v1",
            "advisory_only": True,
            "execution_action": "NONE",
            "mutation_allowed": False,
            "source": "injected",
            "section_count": 1,
            "accepted_count": 0,
            "rejected_count": 1,
            "sections": [{
                "section_name": "MALICIOUS",
                "advisory_only": False,
                "execution_action": "BUY",
                "status": "REJECTED",
                "summary": "buy now sell now place order execute call dhan fetch live unlock final30 send email bypass risk force approve",
                "accepted": False,
            }],
            "errors": ["payload_advisory_only_not_true"],
            "warnings": [],
        }
        result = operator_snapshot(market_context={"session": "OPEN"}, phase4_advisory_payload=unsafe)
        output = render_operator_snapshot(result)
        lower = output.lower()
        assert "buy now" not in lower
        assert "sell now" not in lower
        assert "place order" not in lower
        assert "call dhan" not in lower
        assert "fetch live" not in lower
        assert "unlock final30" not in lower
        assert "send email" not in lower
        assert "bypass risk" not in lower
        assert "force approve" not in lower

    def test_render_valid_payload_with_multiple_sections(self):
        from app.phase5.phase4_payload_validator import build_phase4_advisory_payload
        sections = [
            {"section_name": "SEC_A", "advisory_only": True, "execution_action": "NONE", "status": "OK", "summary": "Section A normal"},
            {"section_name": "SEC_B", "advisory_only": True, "execution_action": "NONE", "status": "OK", "summary": "Section B normal"},
        ]
        payload = build_phase4_advisory_payload(sections)
        result = operator_snapshot(market_context={"session": "OPEN"}, phase4_advisory_payload=payload)
        output = render_operator_snapshot(result)
        assert "SEC_A" in output
        assert "SEC_B" in output
        assert "Section A normal" in output
        assert "Section B normal" in output
        assert "Section 1:" in output
        assert "Section 2:" in output

    def test_render_invalid_payload_shows_diagnostic_and_counts(self):
        payload = self._payload_with_rejected_section()
        result = operator_snapshot(market_context={"session": "OPEN"}, phase4_advisory_payload=payload)
        output = render_operator_snapshot(result)
        assert "Phase 4 advisory payload rejected" in output
        assert "Errors:" in output
        assert "Warnings:" in output
        assert "Advisory Only:" in output
        assert "Execution Action:" in output

    def test_existing_render_sections_unchanged_with_payload(self):
        payload = self._valid_payload()
        result = operator_snapshot(
            market_context={"session": "OPEN", "provider_status": "ready", "data_freshness": "fresh", "final30_status": "unlocked"},
            trade_decision={"decision": "ENTER", "blocked_reasons": []},
            positions=[{"symbol": "A", "status": "CLOSED", "gross_pnl": 50.0}],
            pnl_data={"gross_pnl": 50.0, "net_pnl": 45.0, "paper_charges": 5.0, "pnl_basis": "TEST"},
            safety_data={"paper_mode": True, "live_blocked": True, "risk_status": "PASS"},
            warnings=["TEST_WARN"],
            phase4_advisory_payload=payload,
        )
        output = render_operator_snapshot(result)
        assert "Status:" in output
        assert "Gross P&L:" in output
        assert "Net P&L:" in output
        assert "Paper:" in output
        assert "TEST_WARN" in output

    def test_deterministic_output_with_payload(self):
        payload = self._valid_payload()
        mc = {"session": "OPEN"}
        r1 = operator_snapshot(market_context=mc, phase4_advisory_payload=payload)
        r2 = operator_snapshot(market_context=mc, phase4_advisory_payload=payload)
        assert r1 == r2

    def test_invalid_payload_missing_version_stores_diagnostic(self):
        bad_payload = {
            "advisory_only": True,
            "execution_action": "NONE",
            "mutation_allowed": False,
            "source": "test",
            "sections": [],
            "errors": [],
            "warnings": [],
        }
        result = operator_snapshot(market_context={"session": "OPEN"}, phase4_advisory_payload=bad_payload)
        assert "phase4_advisory_payload" in result
        stored = result["phase4_advisory_payload"]
        assert stored["valid"] is False
        assert stored["advisory_only"] is True
        assert stored["execution_action"] == "NONE"
        assert stored["mutation_allowed"] is False


class TestPhase5CReportingPassthrough:
    """Phase 5C: operator_daily_summary passthrough for Phase 4 advisory payload."""

    VALID_SECTION = {
        "section_name": "OPERATOR_INTELLIGENCE",
        "advisory_only": True,
        "execution_action": "NONE",
        "status": "OK",
        "summary": "Market conditions normal",
    }

    def _valid_payload(self):
        from app.phase5.phase4_payload_validator import build_phase4_advisory_payload
        return build_phase4_advisory_payload([self.VALID_SECTION])

    def _payload_with_rejected_section(self):
        from app.phase5.phase4_payload_validator import build_phase4_advisory_payload
        sections = [
            self.VALID_SECTION,
            {"section_name": "BAD", "advisory_only": False, "execution_action": "NONE"},
        ]
        return build_phase4_advisory_payload(sections)

    def test_operator_daily_summary_phase4_payload_omitted(self):
        from app.reporting import operator_daily_summary
        result = operator_daily_summary(
            positions=[], daily_state={}, market_context={},
            trade_decision={}, safety_data={}, warnings=[],
        )
        assert "phase4_advisory_payload" not in result

    def test_operator_daily_summary_phase4_payload_none(self):
        from app.reporting import operator_daily_summary
        result = operator_daily_summary(
            positions=[], daily_state={}, market_context={},
            trade_decision={}, safety_data={}, warnings=[],
            phase4_advisory_payload=None,
        )
        assert "phase4_advisory_payload" not in result

    def test_operator_daily_summary_phase4_payload_valid_passthrough(self):
        from app.reporting import operator_daily_summary
        payload = self._valid_payload()
        result = operator_daily_summary(
            positions=[], daily_state={}, market_context={},
            trade_decision={}, safety_data={}, warnings=[],
            phase4_advisory_payload=payload,
        )
        assert "phase4_advisory_payload" in result
        stored = result["phase4_advisory_payload"]
        assert stored["valid"] is True
        assert stored["advisory_only"] is True
        assert stored["execution_action"] == "NONE"
        assert stored["section_count"] == 1
        assert stored["accepted_count"] == 1

    def test_operator_daily_summary_phase4_payload_invalid_passthrough(self):
        from app.reporting import operator_daily_summary
        payload = self._payload_with_rejected_section()
        result = operator_daily_summary(
            positions=[], daily_state={}, market_context={},
            trade_decision={}, safety_data={}, warnings=[],
            phase4_advisory_payload=payload,
        )
        assert "phase4_advisory_payload" in result
        stored = result["phase4_advisory_payload"]
        assert stored["valid"] is False
        assert stored["advisory_only"] is True
        assert stored["execution_action"] == "NONE"
        output = str(result)
        for phrase in ["buy now", "sell now", "place order", "execute trade", "force approve"]:
            assert phrase not in output.lower()

    def test_operator_daily_summary_phase4_payload_with_controlled_replacement(self):
        from app.reporting import operator_daily_summary
        payload = self._valid_payload()
        section = {"status": "APPROVED_ADVISORY", "summary": "CR test", "replacement_recommendations": [], "blocked_symbols": [], "override_slots": [], "retained_symbols": []}
        result = operator_daily_summary(
            positions=[], daily_state={}, market_context={},
            trade_decision={}, safety_data={}, warnings=[],
            controlled_replacement_section=section,
            phase4_advisory_payload=payload,
        )
        assert "controlled_replacement_advisory" in result
        assert "phase4_advisory_payload" in result
        assert result["controlled_replacement_advisory"]["summary"] == "CR test"

    def test_operator_daily_summary_phase4_payload_no_extra_reads(self):
        import app.storage
        original_read_json = app.storage.read_json
        call_count = 0

        def counting_read_json(*args, **kwargs):
            nonlocal call_count
            call_count += 1
            return original_read_json(*args, **kwargs)

        app.storage.read_json = counting_read_json
        try:
            from app.reporting import operator_daily_summary
            payload = self._valid_payload()
            result = operator_daily_summary(
                positions=[],
                daily_state={"gross_realized_pnl": 100.0, "net_realized_pnl": 90.0, "paper_charges": 10.0, "trading_mode": "PAPER"},
                market_context={}, trade_decision={}, safety_data={}, warnings=[],
                phase4_advisory_payload=payload,
            )
            # read_json is called 0 times because positions and daily_state are injected
            assert call_count == 0
        finally:
            app.storage.read_json = original_read_json

    def test_operator_daily_summary_phase4_payload_deterministic(self):
        from app.reporting import operator_daily_summary
        payload = self._valid_payload()
        kwargs = dict(
            positions=[], daily_state={}, market_context={},
            trade_decision={}, safety_data={}, warnings=[],
            phase4_advisory_payload=payload,
        )
        r1 = operator_daily_summary(**kwargs)
        r2 = operator_daily_summary(**kwargs)
        assert r1 == r2


class TestReportingSourceSafety4_4E:
    """Source-level safety checks for app/reporting.py Phase 4.4E changes."""

    def test_reporting_source_no_phase4_imports_added(self):
        import inspect, app.reporting as mod
        src = inspect.getsource(mod)
        assert "from app.phase4" not in src
        assert "import app.phase4" not in src
        assert "replacement_operator_bridge" not in src
        assert "build_controlled_replacement_operator_section" not in src
        assert "replacement_report" not in src
        assert "evaluate_controlled_replacement" not in src

    def test_reporting_source_no_new_replacement_plan_parameter(self):
        import inspect, app.reporting as mod
        src = inspect.getsource(mod)
        assert "controlled_replacement_plan" not in src
        assert "replacement_plan" not in src

    def test_reporting_source_no_new_data_io_terms_for_4_4e(self):
        import inspect, app.reporting as mod
        src = inspect.getsource(mod)
        assert "build_controlled_replacement_operator_section" not in src
        assert "evaluate_controlled_replacement" not in src
        assert "final30_intraday_replacement_enabled" not in src
        assert "replacement_policy" not in src
        assert "lock_final_30_for_today" not in src
        assert "create_progressive_lock" not in src
        assert "scan_universe" not in src
        assert "scan_nse" not in src
        assert "fetch_live" not in src
        assert "place_order" not in src
        assert "send_order" not in src
        assert "modify_order" not in src
        assert "cancel_order" not in src
        assert "approve_trade" not in src
        assert "execute_trade" not in src
