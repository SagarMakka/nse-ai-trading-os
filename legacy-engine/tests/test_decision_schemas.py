from __future__ import annotations

import json

import pytest

from app.decision_schemas import (
    SCHEMA_VERSION,
    ALLOWED_CODES,
    BLOCKED_CODE,
    UNKNOWN_CODE,
    NOT_APPLICABLE_CODE,
    SchemaStatus,
    DecisionBase,
    ProviderDecision,
    Final30Decision,
    StrategyDecision,
    RiskDecision,
    AgentBridgeDecision,
    PaperOrderDecision,
    FastMonitorDecision,
    AutoHealerDecision,
    FinalRuntimeDecision,
    decision_to_dict,
    provider_decision_from_contract,
    final30_decision_from_snapshot,
    strategy_decision_from_candidate,
    risk_decision_from_risk_result,
    agent_bridge_decision_from_bridge_result,
    paper_order_decision_from_order_result,
    fast_monitor_decision_from_status,
    auto_healer_decision_from_action_report,
    final_runtime_decision_from_runtime_truth,
)
from app.provider_data_contract import (
    ProviderSummaryContract,
    SymbolProviderContract,
)
from app.runtime_truth_graph import (
    RuntimeTruthGraph,
    PaperSafetyFacts,
    ProviderFacts,
    Final30Facts,
    PaperSessionFacts,
    PositionMonitorFacts,
    EodFacts,
    RiskPaperEntryFacts,
    GREEN_READY_PAPER_ENTRY_ALLOWED,
    BLOCKED_PROVIDER_FAILED,
    BLOCKED_RUNTIME_CONTRADICTION,
)


def _green_graph() -> RuntimeTruthGraph:
    return RuntimeTruthGraph(
        safety=PaperSafetyFacts(trading_mode="PAPER", LIVE_NOT_ALLOWED=True),
        provider=ProviderFacts(provider_readiness_state="CORE_DATA_READY"),
        final30=Final30Facts(lock_status="LOCKED", count=30,
                             trade_data_status="FINAL30_TRADE_DATA_READY",
                             trade_data_ready_count=25, min_trade_ready_final30=20),
        session=PaperSessionFacts(tmux_session_state="active"),
        monitor=PositionMonitorFacts(open_positions_count=0),
        eod=EodFacts(session_closed_clean=False),
        risk=RiskPaperEntryFacts(paper_entry_allowed=True),
        verdict=GREEN_READY_PAPER_ENTRY_ALLOWED,
    )


# ===================================================================
# 1. ProviderDecision tests
# ===================================================================
class TestProviderDecision:
    def test_provider_failed_produces_blocked(self):
        summary = ProviderSummaryContract(
            provider_readiness_state="PROVIDER_FAILED",
            fresh_ltp_count=0,
            fresh_candle_count=0,
        )
        dec = provider_decision_from_contract(summary)
        assert dec.status == SchemaStatus.BLOCKED.value
        assert dec.allowed is False
        assert dec.blocker_code == "PROVIDER_FAILED"

    def test_provider_ok_candles_ready_produces_allowed(self):
        summary = ProviderSummaryContract(
            provider_status="OK",
            provider_readiness_state="CORE_DATA_READY",
            fresh_ltp_count=30,
            fresh_candle_count=30,
            source_summary="LIVE_DHAN",
            trading_ready=True,
        )
        dec = provider_decision_from_contract(summary)
        assert dec.status == SchemaStatus.ALLOWED.value
        assert dec.allowed is True
        assert dec.provider_ready is True
        assert dec.ltp_ready is True
        assert dec.candles_ready is True

    def test_provider_auth_failed_produces_blocked(self):
        summary = ProviderSummaryContract(
            provider_status="UNAUTHORIZED",
            provider_readiness_state="PROVIDER_AUTH_FAILED",
            fresh_ltp_count=0,
            fresh_candle_count=0,
        )
        dec = provider_decision_from_contract(summary)
        assert dec.status == SchemaStatus.BLOCKED.value
        assert dec.blocker_code == "PROVIDER_AUTH_FAILED"

    def test_missing_summary_no_crash(self):
        dec = provider_decision_from_contract(None)
        assert dec.status == SchemaStatus.UNKNOWN.value
        assert dec.allowed is False

    def test_provider_decision_serializes_to_json(self):
        summary = ProviderSummaryContract(
            provider_status="OK",
            provider_readiness_state="CORE_DATA_READY",
            fresh_ltp_count=30,
            fresh_candle_count=30,
        )
        dec = provider_decision_from_contract(summary)
        d = decision_to_dict(dec)
        assert isinstance(d, dict)
        assert d["schema_version"] == SCHEMA_VERSION
        assert d["status"] == SchemaStatus.ALLOWED.value
        assert json.dumps(d)


# ===================================================================
# 2. Final30Decision tests
# ===================================================================
class TestFinal30Decision:
    def test_final30_insufficient_produces_blocked(self):
        facts = {
            "lock_status": "LOCKED",
            "trade_data_status": "FINAL30_NOT_TRADE_READY",
            "trade_data_ready_count": 0,
            "min_trade_ready_final30": 20,
            "count": 30,
        }
        dec = final30_decision_from_snapshot(raw_facts=facts)
        assert dec.status == SchemaStatus.BLOCKED.value
        assert dec.allowed is False
        assert dec.allowed_for_strategy is False

    def test_final30_ready_allowed(self):
        facts = {
            "lock_status": "LOCKED",
            "trade_data_status": "FINAL30_TRADE_DATA_READY",
            "trade_data_ready_count": 25,
            "min_trade_ready_final30": 20,
            "count": 30,
        }
        dec = final30_decision_from_snapshot(raw_facts=facts)
        assert dec.status == SchemaStatus.ALLOWED.value
        assert dec.allowed is True
        assert dec.allowed_for_strategy is True

    def test_final30_not_locked_blocked(self):
        facts = {"lock_status": "MISSING"}
        dec = final30_decision_from_snapshot(raw_facts=facts)
        assert dec.status == SchemaStatus.BLOCKED.value
        assert dec.allowed is False
        assert "FINAL30_NOT_LOCKED" in dec.blocker_code

    def test_final30_missing_snapshot_no_crash(self):
        dec = final30_decision_from_snapshot(None, None)
        assert dec.status == SchemaStatus.UNKNOWN.value

    def test_final30_serializes_to_json(self):
        facts = {"lock_status": "LOCKED", "trade_data_status": "FINAL30_TRADE_DATA_READY",
                 "trade_data_ready_count": 25, "min_trade_ready_final30": 20, "count": 30}
        dec = final30_decision_from_snapshot(raw_facts=facts)
        d = decision_to_dict(dec)
        assert json.dumps(d)


# ===================================================================
# 3. StrategyDecision tests
# ===================================================================
class TestStrategyDecision:
    def test_strategy_proceed_creates_can_pass_to_risk(self):
        dec = strategy_decision_from_candidate(
            decision="PROCEED",
            symbol="RELIANCE",
            direction="BUY",
            entry_price=2500.0,
            stop_loss=2450.0,
            target=2600.0,
            confidence=75.0,
            strategy_id="MOMENTUM",
            score=80.0,
            reason="BEST_EXPLAINABLE_SCORE",
        )
        assert dec.status == SchemaStatus.ALLOWED.value
        assert dec.allowed is True
        assert dec.can_pass_to_risk is True
        assert dec.symbol == "RELIANCE"
        assert dec.direction == "BUY"

    def test_strategy_no_trade_creates_allowed_false(self):
        dec = strategy_decision_from_candidate(
            decision="NO_TRADE",
            reason="NO_STRATEGY_SETUP",
        )
        assert dec.status == SchemaStatus.BLOCKED.value
        assert dec.allowed is False
        assert dec.can_pass_to_risk is False
        assert dec.reason_code == "NO_STRATEGY_SETUP"

    def test_strategy_missing_input_no_crash(self):
        dec = strategy_decision_from_candidate(None)
        assert dec.status == SchemaStatus.BLOCKED.value
        assert dec.can_pass_to_risk is False

    def test_strategy_serializes_to_json(self):
        dec = strategy_decision_from_candidate(decision="PROCEED", symbol="TCS",
                                                direction="BUY", entry_price=3500.0)
        d = decision_to_dict(dec)
        assert json.dumps(d)


# ===================================================================
# 4. RiskDecision tests
# ===================================================================
class TestRiskDecision:
    def test_risk_notional_cap_creates_rejected(self):
        dec = risk_decision_from_risk_result(
            {"approved": False, "reason": "TRADE_NOTIONAL_EXCEEDS_CAP", "notional": 50000,
             "max_notional_per_trade": 25000},
            approved=False,
            reason="TRADE_NOTIONAL_EXCEEDS_CAP",
        )
        assert dec.status == SchemaStatus.BLOCKED.value
        assert dec.allowed is False
        assert dec.can_pass_to_agent_bridge is False
        assert dec.blocker_code == "TRADE_NOTIONAL_EXCEEDS_CAP"

    def test_risk_approved_allows_pass_to_agent_bridge(self):
        dec = risk_decision_from_risk_result(
            {"approved": True, "quantity": 100, "notional": 25000, "max_notional_per_trade": 25000},
            approved=True,
        )
        assert dec.status == SchemaStatus.ALLOWED.value
        assert dec.allowed is True
        assert dec.can_pass_to_agent_bridge is True
        assert dec.quantity == 100

    def test_risk_missing_input_no_crash(self):
        dec = risk_decision_from_risk_result(None)
        assert dec.status == SchemaStatus.BLOCKED.value
        assert dec.can_pass_to_agent_bridge is False

    def test_risk_serializes_to_json(self):
        dec = risk_decision_from_risk_result({"approved": True, "quantity": 50})
        d = decision_to_dict(dec)
        assert json.dumps(d)


# ===================================================================
# 5. AgentBridgeDecision tests
# ===================================================================
class TestAgentBridgeDecision:
    def test_bridge_blocked_cannot_pass_to_paper_broker(self):
        dec = agent_bridge_decision_from_bridge_result(
            {"ok": False, "blocked": True, "reason": "Rejected on re-risk: STOP_LOSS_BREACH"},
            ok=False, blocked=True,
            reason="Rejected on re-risk: STOP_LOSS_BREACH",
        )
        assert dec.status == SchemaStatus.BLOCKED.value
        assert dec.allowed is False
        assert dec.can_pass_to_paper_broker is False

    def test_bridge_approved_allows_pass_to_paper_broker(self):
        dec = agent_bridge_decision_from_bridge_result(
            {"ok": True, "blocked": False, "candidate": {"status": "EXECUTED"}},
            ok=True, blocked=False,
        )
        assert dec.status == SchemaStatus.ALLOWED.value
        assert dec.allowed is True
        assert dec.can_pass_to_paper_broker is True

    def test_bridge_missing_input_no_crash(self):
        dec = agent_bridge_decision_from_bridge_result(None)
        assert dec.can_pass_to_paper_broker is False

    def test_bridge_serializes_to_json(self):
        dec = agent_bridge_decision_from_bridge_result({"ok": True})
        d = decision_to_dict(dec)
        assert json.dumps(d)


# ===================================================================
# 6. PaperOrderDecision tests
# ===================================================================
class TestPaperOrderDecision:
    def test_order_placed_live_path_not_touched(self):
        dec = paper_order_decision_from_order_result(
            {"order_id": "PAPER-ABC123", "symbol": "RELIANCE", "quantity": 50,
             "entry_price": 2500.0, "direction": "BUY", "strategy": "MOMENTUM",
             "status": "FILLED", "real_broker_order_path_called": False},
            order_id="PAPER-ABC123", symbol="RELIANCE", quantity=50, status="FILLED",
            is_live_path=False,
        )
        assert dec.status == SchemaStatus.ALLOWED.value
        assert dec.allowed is True
        assert dec.is_live_path_touched is False
        assert dec.order_status == "ORDER_PLACED"

    def test_order_rejected_produces_blocked(self):
        dec = paper_order_decision_from_order_result(
            {"blocked": True, "status": "REJECTED", "entry_rejected_reason": "MISSING_STOP_LOSS_BLOCK_ORDER"},
            is_live_path=False,
        )
        assert dec.status == SchemaStatus.BLOCKED.value
        assert dec.allowed is False
        assert dec.blocker_code == "MISSING_STOP_LOSS_BLOCK_ORDER"

    def test_live_path_touched_detected(self):
        dec = paper_order_decision_from_order_result(
            {"status": "FILLED", "real_broker_order_path_called": True},
            is_live_path=True,
        )
        assert dec.is_live_path_touched is True
        assert len(dec.warnings) > 0
        assert dec.status == SchemaStatus.BLOCKED.value
        assert dec.allowed is False
        assert dec.blocker_code == "REAL_BROKER_ORDER_PATH_CALLED"

    def test_order_missing_input_no_crash(self):
        dec = paper_order_decision_from_order_result(None)
        assert dec.order_status == "NO_ORDER"

    def test_order_serializes_to_json(self):
        dec = paper_order_decision_from_order_result({"status": "FILLED", "order_id": "PAPER-X"})
        d = decision_to_dict(dec)
        assert json.dumps(d)


# ===================================================================
# 7. FastMonitorDecision tests
# ===================================================================
class TestFastMonitorDecision:
    def test_monitor_stale_blocks_entry(self):
        dec = fast_monitor_decision_from_status(
            status="FAST_MONITOR_STALE",
            open_positions=3,
            blocking=True,
            block_reason="FAST_MONITOR_STALE",
        )
        assert dec.status == SchemaStatus.BLOCKED.value
        assert dec.allowed is False
        assert dec.blocker_code == "FAST_MONITOR_STALE"

    def test_no_open_positions_is_safe(self):
        dec = fast_monitor_decision_from_status(
            status="unknown",
            open_positions=0,
        )
        assert dec.status == SchemaStatus.ALLOWED.value
        assert dec.allowed is True
        assert dec.reason_code == "NO_OPEN_POSITIONS"

    def test_monitor_ready_with_positions_allowed(self):
        dec = fast_monitor_decision_from_status(
            status="FAST_MONITOR_READY",
            open_positions=2,
        )
        assert dec.status == SchemaStatus.ALLOWED.value
        assert dec.allowed is True

    def test_monitor_missing_input_no_crash(self):
        dec = fast_monitor_decision_from_status(None)
        assert dec.status == SchemaStatus.UNKNOWN.value
        assert dec.allowed is False
        assert dec.reason_code == "FAST_MONITOR_INPUT_MISSING"

    def test_monitor_serializes_to_json(self):
        dec = fast_monitor_decision_from_status(status="FAST_MONITOR_READY", open_positions=2)
        d = decision_to_dict(dec)
        assert json.dumps(d)


# ===================================================================
# 8. AutoHealerDecision tests
# ===================================================================
class TestAutoHealerDecision:
    def test_dry_run_returns_no_state_change(self):
        class MockReport:
            action_name = "HEAL_PROVIDER_WARMUP"
            action_verdict = "DRY_RUN_ONLY"
            dry_run = True
            safe_to_run = True
            state_changed = False
            blockers = []
            preconditions = {"LIVE_NOT_ALLOWED": True}
            next_safe_action = "nse-auto-healer --once"
            operator_message = ""

            def to_dict(self):
                return {
                    "action_name": self.action_name,
                    "action_verdict": self.action_verdict,
                    "dry_run": self.dry_run,
                    "safe_to_run": self.safe_to_run,
                    "state_changed": self.state_changed,
                    "blockers": self.blockers,
                    "preconditions": self.preconditions,
                    "next_safe_action": self.next_safe_action,
                    "operator_message": self.operator_message,
                }

        report = MockReport()
        dec = auto_healer_decision_from_action_report(report)
        assert dec.status == SchemaStatus.UNKNOWN.value
        assert dec.allowed is False
        assert dec.dry_run is True
        assert dec.state_changed is False

    def test_auto_healer_success(self):
        class MockReport:
            action_name = "HEAL_PROVIDER_WARMUP"
            action_verdict = "SUCCESS"
            dry_run = False
            safe_to_run = True
            state_changed = True
            blockers = []
            next_safe_action = "nse-auto-healer --status"
            operator_message = ""

            def to_dict(self):
                return {
                    "action_name": self.action_name,
                    "action_verdict": self.action_verdict,
                    "dry_run": self.dry_run,
                    "safe_to_run": self.safe_to_run,
                    "state_changed": self.state_changed,
                    "blockers": self.blockers,
                    "next_safe_action": self.next_safe_action,
                    "operator_message": self.operator_message,
                }

        report = MockReport()
        dec = auto_healer_decision_from_action_report(report)
        assert dec.status == SchemaStatus.ALLOWED.value
        assert dec.state_changed is True

    def test_auto_healer_not_safe(self):
        class MockReport:
            action_name = "HEAL_DUPLICATE_SESSION"
            action_verdict = "NOT_SAFE_TO_RUN"
            dry_run = True
            safe_to_run = False
            state_changed = False
            blockers = ["DUPLICATE_SESSION_WITH_OPEN_POSITIONS"]
            next_safe_action = "nse-auto-healer --status"
            operator_message = ""

            def to_dict(self):
                return {
                    "action_name": self.action_name,
                    "action_verdict": self.action_verdict,
                    "dry_run": self.dry_run,
                    "safe_to_run": self.safe_to_run,
                    "state_changed": self.state_changed,
                    "blockers": self.blockers,
                    "next_safe_action": self.next_safe_action,
                    "operator_message": self.operator_message,
                }

        report = MockReport()
        dec = auto_healer_decision_from_action_report(report)
        assert dec.status == SchemaStatus.BLOCKED.value
        assert dec.allowed is False

    def test_auto_healer_missing_input_no_crash(self):
        dec = auto_healer_decision_from_action_report(None)
        assert dec.action_name in ("", "unknown")
        assert dec.action_verdict == "NO_ACTION_AVAILABLE"

    def test_auto_healer_serializes_to_json(self):
        class MockReport:
            action_name = "HEAL_TEST"
            action_verdict = "DRY_RUN_ONLY"
            dry_run = True
            safe_to_run = True
            state_changed = False
            blockers = []
            next_safe_action = "nse-auto-healer --status"
            operator_message = ""

            def to_dict(self):
                return {
                    "action_name": self.action_name, "action_verdict": self.action_verdict,
                    "dry_run": self.dry_run, "safe_to_run": self.safe_to_run,
                    "state_changed": self.state_changed, "blockers": self.blockers,
                    "next_safe_action": self.next_safe_action, "operator_message": self.operator_message,
                }

        dec = auto_healer_decision_from_action_report(MockReport())
        d = decision_to_dict(dec)
        assert json.dumps(d)


# ===================================================================
# 9. FinalRuntimeDecision tests
# ===================================================================
class TestFinalRuntimeDecision:
    def test_blocked_if_any_critical_component_blocked(self):
        provider_dec = ProviderDecision(status=SchemaStatus.BLOCKED.value, allowed=False,
                                        blocker_code="PROVIDER_FAILED")
        final30_dec = Final30Decision(status=SchemaStatus.ALLOWED.value, allowed=True)
        final = final_runtime_decision_from_runtime_truth(
            provider_dec=provider_dec,
            final30_dec=final30_dec,
        )
        assert final.status == SchemaStatus.BLOCKED.value
        assert final.allowed is False
        assert final.can_trade_now is False
        assert final.paper_entry_allowed is False

    def test_all_allowed_produces_green(self, tmp_path):
        provider_dec = ProviderDecision(status=SchemaStatus.ALLOWED.value, allowed=True)
        final30_dec = Final30Decision(status=SchemaStatus.ALLOWED.value, allowed=True)
        strategy_dec = StrategyDecision(status=SchemaStatus.ALLOWED.value, allowed=True,
                                         can_pass_to_risk=True)
        risk_dec = RiskDecision(status=SchemaStatus.ALLOWED.value, allowed=True,
                                 can_pass_to_agent_bridge=True)
        monitor_dec = FastMonitorDecision(status=SchemaStatus.ALLOWED.value, allowed=True)
        dec = FinalRuntimeDecision(status=SchemaStatus.ALLOWED.value, allowed=True)
        final = final_runtime_decision_from_runtime_truth(
            provider_dec=provider_dec, final30_dec=final30_dec,
            strategy_dec=strategy_dec, risk_dec=risk_dec,
            monitor_dec=monitor_dec, healer_dec=dec,
        )
        assert final.status == SchemaStatus.ALLOWED.value
        assert final.allowed is True
        assert final.can_trade_now is True

    def test_from_green_graph(self):
        graph = _green_graph()
        final = final_runtime_decision_from_runtime_truth(graph=graph)
        assert final.final_verdict == GREEN_READY_PAPER_ENTRY_ALLOWED
        assert final.status == SchemaStatus.ALLOWED.value
        assert final.allowed is True

    def test_blocked_graph_does_not_create_false_allowed(self):
        graph = _green_graph()
        graph.verdict = BLOCKED_PROVIDER_FAILED
        graph.provider.provider_readiness_state = "PROVIDER_FAILED"
        final = final_runtime_decision_from_runtime_truth(graph=graph)
        assert final.status == SchemaStatus.BLOCKED.value
        assert final.allowed is False
        assert final.can_trade_now is False
        assert final.paper_entry_allowed is False
        assert final.blocker_code == BLOCKED_PROVIDER_FAILED

    def test_unsafe_graph_does_not_create_false_allowed(self):
        graph = _green_graph()
        graph.verdict = BLOCKED_RUNTIME_CONTRADICTION
        graph.safety.LIVE_NOT_ALLOWED = False
        graph.safety.live_order_enabled = True
        final = final_runtime_decision_from_runtime_truth(graph=graph)
        assert final.status == SchemaStatus.BLOCKED.value
        assert final.allowed is False
        assert "LIVE_NOT_ALLOWED_FALSE" in final.blockers

    def test_blocked_raw_verdict_does_not_create_false_allowed(self):
        final = final_runtime_decision_from_runtime_truth(raw_verdict=BLOCKED_PROVIDER_FAILED)
        assert final.status == SchemaStatus.BLOCKED.value
        assert final.allowed is False
        assert final.can_trade_now is False

    def test_output_includes_next_safe_action(self):
        final = final_runtime_decision_from_runtime_truth()
        assert "next_safe_action" in decision_to_dict(final)

    def test_serializes_to_json(self):
        final = final_runtime_decision_from_runtime_truth()
        d = decision_to_dict(final)
        assert json.dumps(d)

    def test_unknown_if_no_input(self):
        final = final_runtime_decision_from_runtime_truth()
        assert final.status == SchemaStatus.UNKNOWN.value

    def test_trading_date_not_required_to_not_crash(self):
        final = final_runtime_decision_from_runtime_truth()
        assert final.generated_at is not None


# ===================================================================
# Cross-cutting tests
# ===================================================================
class TestCrossCutting:
    def test_unknown_missing_fields_do_not_crash(self):
        dec = ProviderDecision()
        d = decision_to_dict(dec)
        assert d["schema_version"] == SCHEMA_VERSION

    def test_all_schemas_serialize_to_json(self):
        schemas = [
            ProviderDecision(),
            Final30Decision(),
            StrategyDecision(),
            RiskDecision(),
            AgentBridgeDecision(),
            PaperOrderDecision(),
            FastMonitorDecision(),
            AutoHealerDecision(),
            FinalRuntimeDecision(),
        ]
        for s in schemas:
            d = decision_to_dict(s)
            raw = json.dumps(d)
            assert raw

    def test_no_runtime_data_files_written(self, tmp_path):
        import os
        data_files_before = set(os.listdir(tmp_path))
        _ = ProviderDecision()
        _ = Final30Decision()
        data_files_after = set(os.listdir(tmp_path))
        assert data_files_before == data_files_after

    def test_no_broker_risk_files_imported(self):
        from pathlib import Path

        root = Path(__file__).resolve().parents[1]
        checked = [
            root / "app" / "decision_schemas.py",
            root / "scripts" / "decision_schema_check.py",
        ]
        forbidden = (
            "app.agent_bridge",
            "app.paper_broker",
            "app.risk_engine",
            "app.dhan_broker",
        )
        for path in checked:
            text = path.read_text()
            for needle in forbidden:
                assert needle not in text

    def test_schema_version_consistent(self):
        dec = ProviderDecision()
        assert dec.schema_version == SCHEMA_VERSION
        dec2 = FinalRuntimeDecision()
        assert dec2.schema_version == SCHEMA_VERSION

    def test_common_base_fields_present(self):
        dec = ProviderDecision()
        for field in ("schema_version", "generated_at", "source", "status", "allowed",
                       "blocker_code", "reason_code", "human_message", "blockers",
                       "warnings", "evidence", "next_safe_action"):
            assert hasattr(dec, field), f"Missing base field: {field}"
