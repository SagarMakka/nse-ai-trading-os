from __future__ import annotations

# TEST-002: each collected case in this module explicitly receives only these
# validated child-command profiles; all other subprocess forms remain denied.
import pytest as _pytest_containment

pytestmark = _pytest_containment.mark.allow_subprocess('python')

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "scripts" / "paperclip_paper_execution_adapter_check_once.py"


def _run(*args: str) -> dict:
    result = subprocess.run(
        [sys.executable, str(CLI), "--fixture", "--json"] + list(args),
        capture_output=True, text=True, cwd=ROOT,
    )
    assert result.returncode == 0, f"CLI failed: {result.stderr}"
    return json.loads(result.stdout)


class TestCliFixture:
    def test_default_fixture(self):
        data = _run()
        assert data["version"] == "cp16-v1"
        assert "safety_tags" in data
        tags = data["safety_tags"]
        assert "CP16_PAPER_EXECUTION_NULL_ADAPTER" in tags

    def test_disabled_mode(self):
        data = _run("--mode", "DISABLED")
        assert data["contract"]["status"] == "DISABLED_NOOP"
        tags = data["safety_tags"]
        assert "DEFAULT_DISABLED" in tags

    def test_null_adapter_test_only_mode(self):
        data = _run("--mode", "NULL_ADAPTER_TEST_ONLY")
        assert data["null_adapter"]["result"] == "REFUSED_EXECUTION_BY_DESIGN"
        assert "READY_FOR_CP17_FIXTURE_REHEARSAL_ONLY" in data["safety_tags"]

    def test_missing_cp15_context(self):
        data = _run("--missing-cp15-context")
        assert "BLOCKED_INSUFFICIENT_PRECONDITIONS" in data["contract"]["status"]
        assert "missing_cp15_bridge_context" in data["contract"]["blocker_codes"]

    def test_missing_cp15_audit(self):
        data = _run("--missing-cp15-audit")
        assert "BLOCKED_INSUFFICIENT_PRECONDITIONS" in data["contract"]["status"]
        assert "missing_cp15_bridge_audit" in data["contract"]["blocker_codes"]

    def test_missing_cp15_package(self):
        data = _run("--missing-cp15-package")
        assert data["contract"]["status"] == "BLOCKED_INSUFFICIENT_PRECONDITIONS"
        assert "missing_cp15_bridge_package" in data["contract"]["blocker_codes"]

    def test_cp15_not_attached(self):
        data = _run("--cp15-not-attached")
        assert "BLOCKED_INVALID_CP15_AUDIT" in data["contract"]["status"]

    def test_cp15_unsafe(self):
        data = _run("--cp15-unsafe")
        assert "BLOCKED_UNSAFE_EXECUTION_REQUEST" in data["contract"]["status"]

    def test_missing_cp14_binding(self):
        data = _run("--missing-cp14-binding")
        assert "BLOCKED_INSUFFICIENT_PRECONDITIONS" in data["contract"]["status"]

    def test_cp14_not_ready(self):
        data = _run("--cp14-not-ready")
        assert "BLOCKED_INVALID_CP14_CHAIN" in data["contract"]["status"]

    def test_missing_cp13_binding(self):
        data = _run("--missing-cp13-binding")
        assert "BLOCKED_INSUFFICIENT_PRECONDITIONS" in data["contract"]["status"]

    def test_missing_cp12_binding(self):
        data = _run("--missing-cp12-binding")
        assert "BLOCKED_INSUFFICIENT_PRECONDITIONS" in data["contract"]["status"]

    def test_missing_final30(self):
        data = _run("--missing-final30")
        assert "BLOCKED_INSUFFICIENT_PRECONDITIONS" in data["contract"]["status"]

    def test_symbol_not_final30(self):
        data = _run("--symbol-not-final30")
        assert "BLOCKED_INSUFFICIENT_PRECONDITIONS" in data["contract"]["status"]

    def test_evidence_mismatches_block(self):
        for option in (
            "--final30-hash-mismatch",
            "--fact-hash-mismatch",
            "--session-mismatch",
            "--signed-verdict-mismatch",
        ):
            data = _run(option)
            assert data["contract"]["status"] == "BLOCKED_INSUFFICIENT_PRECONDITIONS"

    def test_invalid_market(self):
        data = _run("--invalid-market")
        assert "BLOCKED_INSUFFICIENT_PRECONDITIONS" in data["contract"]["status"]

    def test_invalid_timeframe(self):
        data = _run("--invalid-timeframe")
        assert "BLOCKED_INSUFFICIENT_PRECONDITIONS" in data["contract"]["status"]

    def test_invalid_product_scope(self):
        data = _run("--invalid-product-scope")
        assert "BLOCKED_INSUFFICIENT_PRECONDITIONS" in data["contract"]["status"]

    def test_invalid_side(self):
        data = _run("--invalid-side")
        assert "BLOCKED_INSUFFICIENT_PRECONDITIONS" in data["contract"]["status"]

    def test_inject_authority_leak(self):
        data = _run("--inject-authority-leak")
        assert "BLOCKED_UNSAFE_EXECUTION_REQUEST" in data["contract"]["status"]

    def test_inject_order_execution(self):
        data = _run("--inject-order-execution")
        assert "BLOCKED_UNSAFE_EXECUTION_REQUEST" in data["contract"]["status"]

    def test_inject_broker_payload(self):
        data = _run("--inject-broker-payload")
        assert "BLOCKED_UNSAFE_EXECUTION_REQUEST" in data["contract"]["status"]

    def test_inject_order_ticket(self):
        data = _run("--inject-order-ticket")
        assert "BLOCKED_UNSAFE_EXECUTION_REQUEST" in data["contract"]["status"]

    def test_inject_paper_broker_call(self):
        data = _run("--inject-paper-broker-call")
        assert "BLOCKED_UNSAFE_EXECUTION_REQUEST" in data["contract"]["status"]

    def test_inject_broker_call(self):
        data = _run("--inject-broker-call")
        assert "BLOCKED_UNSAFE_EXECUTION_REQUEST" in data["contract"]["status"]

    def test_inject_dhan_call(self):
        data = _run("--inject-dhan-call")
        assert "BLOCKED_UNSAFE_EXECUTION_REQUEST" in data["contract"]["status"]

    def test_inject_runtime_config_mutation(self):
        data = _run("--inject-runtime-config-mutation")
        assert "BLOCKED_UNSAFE_EXECUTION_REQUEST" in data["contract"]["status"]

    def test_inject_exit_authority(self):
        data = _run("--inject-exit-authority")
        assert "BLOCKED_UNSAFE_EXECUTION_REQUEST" in data["contract"]["status"]

    def test_inject_halt_authority(self):
        data = _run("--inject-halt-authority")
        assert "BLOCKED_UNSAFE_EXECUTION_REQUEST" in data["contract"]["status"]

    def test_inject_executable_quantity(self):
        data = _run("--inject-executable-quantity")
        assert "BLOCKED_UNSAFE_EXECUTION_REQUEST" in data["contract"]["status"]

    def test_inject_executable_price(self):
        data = _run("--inject-executable-price")
        assert "BLOCKED_UNSAFE_EXECUTION_REQUEST" in data["contract"]["status"]

    def test_inject_order_type(self):
        data = _run("--inject-order-type")
        assert "BLOCKED_UNSAFE_EXECUTION_REQUEST" in data["contract"]["status"]

    def test_required_mode_flag(self):
        data = _run("--inject-required-mode")
        assert "BLOCKED_UNSAFE_EXECUTION_REQUEST" in data["contract"]["status"]

    def test_blocking_flag(self):
        data = _run("--inject-blocking")
        assert "BLOCKED_UNSAFE_EXECUTION_REQUEST" in data["contract"]["status"]

    def test_enforcement_flag(self):
        data = _run("--inject-enforcement")
        assert "BLOCKED_UNSAFE_EXECUTION_REQUEST" in data["contract"]["status"]

    def test_automatic_promotion_flag(self):
        data = _run("--inject-automatic-promotion")
        assert "BLOCKED_UNSAFE_EXECUTION_REQUEST" in data["contract"]["status"]

    def test_safety_tags_present(self):
        data = _run()
        tags = data["safety_tags"]
        expected = [
            "CP16_PAPER_EXECUTION_NULL_ADAPTER",
            "DEFAULT_DISABLED",
            "NON_EXECUTING",
            "NON_SUBMITTABLE",
            "REFUSES_EXECUTION_BY_DESIGN",
            "NO_ORDER_EXECUTION",
            "NO_BROKER_PAYLOAD",
            "NO_ORDER_TICKET",
            "NO_BROKER_CALL",
            "NO_PAPER_BROKER_CALL",
            "NO_DHAN_CALLS",
            "NO_RUNTIME_AUTHORITY",
            "NO_REQUIRED_MODE",
            "NO_BLOCKING",
            "NO_ENFORCEMENT",
            "NO_AUTOMATIC_PROMOTION",
            "NO_RUNTIME_CONFIG_MUTATION",
            "NO_SESSION_LOOP_WIRING",
            "NO_AGENT_BRIDGE_CHANGE",
            "NO_BROKER_PATH_CHANGE",
            "NO_EXIT_AUTHORITY",
            "NO_HALT_AUTHORITY",
            "LEGACY_41_IGNORED_FOR_AUTHORITY",
        ]
        for tag in expected:
            assert tag in tags, f"Missing safety tag: {tag}"

    def test_null_adapter_fields_all_false(self):
        data = _run("--mode", "NULL_ADAPTER_TEST_ONLY")
        na = data["null_adapter"]
        assert na["attempted_order_execution"] is False
        assert na["attempted_paper_broker_call"] is False
        assert na["attempted_broker_call"] is False
        assert na["execution_performed"] is False
        assert na["broker_payload_created"] is False
        assert na["order_ticket_created"] is False
        assert na["paper_broker_called"] is False
        assert na["runtime_config_mutated"] is False
        assert na["session_loop_wired"] is False
        assert na["adapter_type"] == "NULL_ADAPTER"
