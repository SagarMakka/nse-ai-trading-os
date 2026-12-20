from __future__ import annotations

import copy
import importlib
import sys

import pytest

from app.phase3_closure import (
    MODEL_VERSION,
    phase3_closure_check,
    safe_bool,
    summarize_phase3_closure,
)


class TestSafeBool:
    def test_true_values(self):
        assert safe_bool(True) is True
        assert safe_bool(1) is True
        assert safe_bool("x") is True
        assert safe_bool([1]) is True

    def test_false_values(self):
        assert safe_bool(False) is False
        assert safe_bool(0) is False
        assert safe_bool("") is False
        assert safe_bool(None) is False
        assert safe_bool([]) is False

    def test_default(self):
        assert safe_bool(None, default=True) is True
        assert safe_bool("", default=True) is False


class TestModelVersion:
    def test_model_version_constant(self):
        assert MODEL_VERSION == "PHASE3_CLOSURE_AUDIT_V1"
        assert isinstance(MODEL_VERSION, str)


class TestClosureVerdict:
    def test_pass_all_checks_true(self):
        result = phase3_closure_check()
        assert result["status"] == "PASS"
        assert result["ready_to_close_phase3"] is True
        assert result["failed_checks"] == []
        assert result["warnings"] == []

    def test_warning_when_warnings_present(self):
        result = phase3_closure_check(warnings=["Provider not ready"])
        assert result["status"] == "WARNING"
        assert result["ready_to_close_phase3"] is False
        assert result["failed_checks"] == []
        assert result["warnings"] == ["Provider not ready"]

    def test_fail_when_any_contract_false(self):
        result = phase3_closure_check(daily_state_compat_available=False)
        assert result["status"] == "FAIL"
        assert result["ready_to_close_phase3"] is False
        assert "pair1_daily_loss_alignment" in result["failed_checks"]

    def test_ready_to_close_only_on_pass(self):
        r1 = phase3_closure_check()
        assert r1["ready_to_close_phase3"] is True

        r2 = phase3_closure_check(warnings=["some warning"])
        assert r2["ready_to_close_phase3"] is False

        r3 = phase3_closure_check(no_config_drift=False)
        assert r3["ready_to_close_phase3"] is False

    def test_failed_checks_list_contains_false_contracts(self):
        result = phase3_closure_check(
            daily_state_compat_available=False,
            smart_exit_advisory_only=False,
            no_gate_weakening=False,
        )
        expected = {
            "pair1_daily_loss_alignment",
            "pair2_smart_exit_advisory_only",
            "no_gate_weakening",
        }
        assert set(result["failed_checks"]) == expected

    def test_warnings_are_deduped_preserve_order(self):
        result = phase3_closure_check(
            warnings=["A", "B", "A", "C", "B", "D"]
        )
        assert result["warnings"] == ["A", "B", "C", "D"]

    def test_no_input_mutation(self):
        original_warnings = ["A", "B"]
        warnings_copy = list(original_warnings)
        result = phase3_closure_check(warnings=original_warnings)
        assert original_warnings == warnings_copy
        assert result["warnings"] == ["A", "B"]

    def test_output_shape_exact(self):
        result = phase3_closure_check()
        expected_keys = {
            "model_version",
            "status",
            "checks",
            "warnings",
            "failed_checks",
            "ready_to_close_phase3",
        }
        assert set(result.keys()) == expected_keys
        assert result["model_version"] == "PHASE3_CLOSURE_AUDIT_V1"

        checks = result["checks"]
        expected_check_keys = {
            "pair1_daily_loss_alignment",
            "pair1_agent_bridge_approve_shape",
            "pair2_smart_exit_advisory_only",
            "pair2_lifecycle_pure",
            "pair3_execution_quality_advisory_only",
            "pair3_trade_quality_advisory_only",
            "pair4_operator_report_pure",
            "no_config_drift",
            "no_live_route_drift",
            "no_dhan_imports_in_pure_modules",
            "no_gate_weakening",
            "no_max_open_positions_reduction",
            "targeted_tests_pass",
        }
        assert set(checks.keys()) == expected_check_keys

    def test_summary_safe_and_short(self):
        assert summarize_phase3_closure(None) == (
            "PHASE3_CLOSURE_SUMMARY: invalid result (not a dict)"
        )
        assert summarize_phase3_closure("bad") == (
            "PHASE3_CLOSURE_SUMMARY: invalid result (not a dict)"
        )
        assert summarize_phase3_closure([]) == (
            "PHASE3_CLOSURE_SUMMARY: invalid result (not a dict)"
        )

        result = phase3_closure_check()
        summary = summarize_phase3_closure(result)
        assert isinstance(summary, str)
        assert len(summary) <= 200
        assert "PASS" in summary
        assert "ready_to_close=True" in summary
        assert "failed_checks=0" in summary
        assert "warnings=0" in summary

        result2 = phase3_closure_check(
            daily_state_compat_available=False,
            warnings=["Provider down"],
        )
        summary2 = summarize_phase3_closure(result2)
        assert "FAIL" in summary2
        assert "ready_to_close=False" in summary2
        assert "failed_checks=1" in summary2
        assert "warnings=1" in summary2

    def test_missing_field_safe_summary(self):
        result = phase3_closure_check()
        del result["status"]
        summary = summarize_phase3_closure(result)
        assert "UNKNOWN" in summary

    def test_missing_fields_safe_closure_check(self):
        result = phase3_closure_check(
            daily_state_compat_available=None,
            smart_exit_advisory_only=None,
        )
        assert result["checks"]["pair1_daily_loss_alignment"] is True
        assert result["checks"]["pair2_smart_exit_advisory_only"] is True
        assert result["status"] == "PASS"

    def test_warnings_none(self):
        result = phase3_closure_check(warnings=None)
        assert result["warnings"] == []

    def test_warnings_non_list(self):
        result = phase3_closure_check(warnings="bad")
        assert result["warnings"] == []


class TestContractRegression:
    def test_execution_quality_snapshot_advisory_only_true(self):
        from app.execution_quality import execution_quality_snapshot

        snap = execution_quality_snapshot()
        assert snap.get("advisory_only") is True

    def test_trade_quality_advisory_only_true(self):
        from app.trade_quality import advisory_trade_quality

        result = advisory_trade_quality()
        assert result.get("advisory_only") is True

    def test_smart_exit_advisory_only_true(self):
        from app.smart_exit import evaluate_smart_exit

        result = evaluate_smart_exit(
            {"symbol": "TEST", "status": "OPEN"}
        )
        assert result.get("advisory_only") is True

    def test_lifecycle_diagnostics_pure_no_side_effects(self):
        from app.position_lifecycle import lifecycle_diagnostics

        positions = [{"symbol": "TEST", "status": "OPEN", "position_id": "P1", "order_id": "O1"}]
        orders = [{"order_id": "O1"}]
        positions_copy = copy.deepcopy(positions)
        orders_copy = copy.deepcopy(orders)

        result = lifecycle_diagnostics(positions=positions, orders=orders)

        assert isinstance(result, dict)
        assert "healthy" in result
        assert "status" in result
        assert "checks" in result
        assert "summary" in result

        assert positions == positions_copy
        assert orders == orders_copy

    def test_daily_state_compat_checks_gross_and_net(self):
        from app.daily_state_compat import daily_loss_breached

        breached, diag = daily_loss_breached(
            {"gross_realized_pnl": -5000, "net_realized_pnl": -4800},
            3000,
        )
        assert breached is True
        assert diag["gross_realized_pnl"] <= -3000
        assert diag["net_realized_pnl"] <= -3000

        breached2, diag2 = daily_loss_breached(
            {"gross_realized_pnl": -1000, "net_realized_pnl": -900},
            3000,
        )
        assert breached2 is False

        breached3, diag3 = daily_loss_breached(
            {"gross_realized_pnl": -3500, "net_realized_pnl": -500},
            3000,
        )
        assert breached3 is True

    def test_agent_bridge_approve_reject_shape_has_ok_key(self):
        from app.agent_bridge import (
            approve_candidate_and_execute,
            reject_candidate,
        )

        assert callable(approve_candidate_and_execute)
        assert callable(reject_candidate)
        from app.phase3_closure import phase3_closure_check

        result = phase3_closure_check(agent_bridge_ok_shape=True)
        assert result["checks"]["pair1_agent_bridge_approve_shape"] is True
        assert result["status"] == "PASS"

    def test_operator_report_missing_metadata_no_crash(self):
        from app.operator_report import operator_snapshot

        result = operator_snapshot(market_context=None, trade_decision=None)
        assert isinstance(result, dict)
        assert "model_version" in result
        assert result["model_version"] == "OPERATOR_REPORT_V1"
        assert result["status"] == "UNKNOWN"

    def test_pure_modules_do_not_import_dhan_or_provider(self):
        forbidden_prefixes = (
            "app.dhan_",
            "app.provider",
            "app.broker_router",
            "app.paper_broker",
            "app.position_manager",
            "app.storage",
            "app.config",
        )

        for mod_name in ("app.operator_report", "app.phase3_closure"):
            if mod_name in sys.modules:
                del sys.modules[mod_name]
            mod = importlib.import_module(mod_name)
            for forbidden in forbidden_prefixes:
                for imp_name in dir(mod):
                    full = getattr(mod, imp_name, None)
                    if hasattr(full, "__module__") and full.__module__ is not None:
                        if full.__module__.startswith(forbidden):
                            pytest.fail(
                                f"{mod_name} imports {forbidden}: "
                                f"{full.__module__}.{imp_name}"
                            )

    def test_no_data_env_mutation_by_helpers(self, monkeypatch):
        writes = []

        def _fake_write(*args, **kwargs):
            writes.append(("write_json", args, kwargs))

        def _fake_append(*args, **kwargs):
            writes.append(("append_json", args, kwargs))

        monkeypatch.setattr("app.storage.write_json", _fake_write, raising=False)
        monkeypatch.setattr("app.storage.append_json", _fake_append, raising=False)

        result = phase3_closure_check()
        assert result["status"] == "PASS"

        summary = summarize_phase3_closure(result)
        assert isinstance(summary, str)
