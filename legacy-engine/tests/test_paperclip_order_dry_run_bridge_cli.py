from __future__ import annotations

# TEST-002: each collected case in this module explicitly receives only these
# validated child-command profiles; all other subprocess forms remain denied.
import pytest as _pytest_containment

pytestmark = _pytest_containment.mark.allow_subprocess('python')

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CLI = ROOT / "scripts" / "paperclip_order_dry_run_bridge_check_once.py"


def _run(*args: str) -> subprocess.CompletedProcess:
    cmd = [sys.executable, str(CLI)] + list(args)
    return subprocess.run(cmd, capture_output=True, text=True, cwd=ROOT)


class TestCLIBasic:
    def test_help(self):
        r = _run("--help")
        assert r.returncode == 0



    def test_fixture_default(self):
        r = _run("--fixture")
        assert r.returncode == 0
        assert "CP15" in r.stdout
        assert "DEFAULT_DISABLED" in r.stdout
        assert "AUDIT_ONLY" in r.stdout
        assert "NO_ORDER_EXECUTION" in r.stdout
        assert "NO_BROKER_PAYLOAD" in r.stdout
        assert "NO_BROKER_CALL" in r.stdout
        assert "NO_DHAN_CALLS" in r.stdout
        assert "NO_RUNTIME_AUTHORITY" in r.stdout
        assert "NO_REQUIRED_MODE" in r.stdout
        assert "NO_BLOCKING" in r.stdout
        assert "NO_ENFORCEMENT" in r.stdout
        assert "NO_AUTOMATIC_PROMOTION" in r.stdout
        assert "NO_RUNTIME_CONFIG_MUTATION" in r.stdout
        assert "NO_SESSION_LOOP_WIRING" in r.stdout
        assert "NO_AGENT_BRIDGE_EXECUTION_CHANGE" in r.stdout
        assert "NO_BROKER_PATH_CHANGE" in r.stdout
        assert "NO_EXIT_AUTHORITY" in r.stdout
        assert "NO_HALT_AUTHORITY" in r.stdout
        assert "CP14_ENVELOPE_BOUND" in r.stdout
        assert "CP13_VETO_BOUND" in r.stdout
        assert "CP12_RECOMMENDATION_BOUND" in r.stdout
        assert "FINAL30_BOUND" in r.stdout
        assert "FACT_PACKET_BOUND" in r.stdout
        assert "SIGNED_VERDICT_BOUND" in r.stdout
        assert "LEGACY_41_IGNORED_FOR_AUTHORITY" in r.stdout

    def test_fixture_json(self):
        r = _run("--fixture", "--json")
        assert r.returncode == 0
        data = json.loads(r.stdout)
        assert "version" in data
        assert data["version"] == "cp15-v1"
        assert "context" in data
        assert "audit" in data
        assert "policy" in data
        assert "safety_tags" in data
        ctx = data["context"]
        assert ctx["status"] == "AUDIT_ATTACHED_DRY_RUN_CONTEXT_ONLY"
        assert ctx["allowed_to_continue"] is True
        assert ctx["audit_only"] is True

    def test_disabled_mode(self):
        r = _run("--fixture", "--mode", "DISABLED")
        assert r.returncode == 0
        assert "DISABLED_NOOP" in r.stdout

    def test_audit_only_mode(self):
        r = _run("--fixture", "--mode", "AUDIT_ONLY")
        assert r.returncode == 0
        assert "AUDIT_ATTACHED_DRY_RUN_CONTEXT_ONLY" in r.stdout

    def test_json_disabled(self):
        r = _run("--fixture", "--json", "--mode", "DISABLED")
        assert r.returncode == 0
        data = json.loads(r.stdout)
        assert data["context"]["status"] == "DISABLED_NOOP"


class TestCLIMissingEvidence:
    def test_missing_cp14_envelope(self):
        r = _run("--fixture", "--missing-cp14-envelope")
        assert r.returncode == 0
        assert "INSUFFICIENT_PRECONDITIONS" in r.stdout

    def test_missing_cp14_contract(self):
        r = _run("--fixture", "--missing-cp14-contract")
        assert r.returncode == 0
        assert "INSUFFICIENT_PRECONDITIONS" in r.stdout

    def test_missing_cp14_package(self):
        r = _run("--fixture", "--missing-cp14-package")
        assert r.returncode == 0
        assert "INSUFFICIENT_PRECONDITIONS" in r.stdout

    def test_cp14_not_ready(self):
        r = _run("--fixture", "--cp14-not-ready")
        assert r.returncode == 0
        assert "SKIPPED" in r.stdout

    def test_missing_cp13_binding(self):
        r = _run("--fixture", "--missing-cp13-binding")
        assert r.returncode == 0
        assert "INSUFFICIENT_PRECONDITIONS" in r.stdout

    def test_missing_cp12_binding(self):
        r = _run("--fixture", "--missing-cp12-binding")
        assert r.returncode == 0
        assert "INSUFFICIENT_PRECONDITIONS" in r.stdout


class TestCLIBinding:
    def test_missing_final30(self):
        r = _run("--fixture", "--missing-final30")
        assert r.returncode == 0
        assert "INSUFFICIENT_PRECONDITIONS" in r.stdout

    def test_symbol_not_final30(self):
        r = _run("--fixture", "--symbol-not-final30")
        assert r.returncode == 0

    def test_final30_hash_mismatch(self):
        r = _run("--fixture", "--final30-hash-mismatch")
        assert r.returncode == 0
        assert "INSUFFICIENT_PRECONDITIONS" in r.stdout

    def test_missing_fact_packet(self):
        r = _run("--fixture", "--missing-fact-packet")
        assert r.returncode == 0
        assert "INSUFFICIENT_PRECONDITIONS" in r.stdout

    def test_missing_session(self):
        r = _run("--fixture", "--missing-session")
        assert r.returncode == 0
        assert "INSUFFICIENT_PRECONDITIONS" in r.stdout

    def test_missing_signed_verdict(self):
        r = _run("--fixture", "--missing-signed-verdict")
        assert r.returncode == 0
        assert "INSUFFICIENT_PRECONDITIONS" in r.stdout

    def test_signed_verdict_mismatch(self):
        r = _run("--fixture", "--signed-verdict-mismatch")
        assert r.returncode == 0


class TestCLIInjection:
    def test_inject_authority_leak(self):
        r = _run("--fixture", "--inject-authority-leak")
        assert r.returncode == 0
        assert "SKIPPED" in r.stdout or "SAFETY" in r.stdout.upper()

    def test_inject_order_execution(self):
        r = _run("--fixture", "--inject-order-execution")
        assert r.returncode == 0
        assert "SKIPPED" in r.stdout or "SAFETY" in r.stdout.upper()

    def test_inject_broker_payload(self):
        r = _run("--fixture", "--inject-broker-payload")
        assert r.returncode == 0
        assert "SKIPPED" in r.stdout or "SAFETY" in r.stdout.upper()

    def test_inject_order_ticket(self):
        r = _run("--fixture", "--inject-order-ticket")
        assert r.returncode == 0
        assert "SKIPPED" in r.stdout or "SAFETY" in r.stdout.upper()

    def test_inject_paper_broker_call(self):
        r = _run("--fixture", "--inject-paper-broker-call")
        assert r.returncode == 0
        assert "SKIPPED" in r.stdout or "SAFETY" in r.stdout.upper()

    def test_inject_broker_path(self):
        r = _run("--fixture", "--inject-broker-path")
        assert r.returncode == 0
        assert "SKIPPED" in r.stdout or "SAFETY" in r.stdout.upper()

    def test_inject_runtime_config_mutation(self):
        r = _run("--fixture", "--inject-runtime-config-mutation")
        assert r.returncode == 0
        assert "SKIPPED" in r.stdout or "SAFETY" in r.stdout.upper()

    def test_inject_session_wiring(self):
        r = _run("--fixture", "--inject-session-wiring")
        assert r.returncode == 0
        assert "SKIPPED" in r.stdout or "SAFETY" in r.stdout.upper()

    def test_inject_exit_halt_authority(self):
        r = _run("--fixture", "--inject-exit-authority")
        assert r.returncode == 0
        assert "SKIPPED" in r.stdout or "SAFETY" in r.stdout.upper()

    def test_inject_halt_authority(self):
        r = _run("--fixture", "--inject-halt-authority")
        assert r.returncode == 0
        assert "SKIPPED" in r.stdout or "SAFETY" in r.stdout.upper()

    def test_inject_executable_quantity(self):
        r = _run("--fixture", "--inject-executable-quantity")
        assert r.returncode == 0
        assert "SKIPPED" in r.stdout or "SAFETY" in r.stdout.upper()

    def test_inject_executable_price(self):
        r = _run("--fixture", "--inject-executable-price")
        assert r.returncode == 0
        assert "SKIPPED" in r.stdout or "SAFETY" in r.stdout.upper()

    def test_inject_order_type(self):
        r = _run("--fixture", "--inject-order-type")
        assert r.returncode == 0
        assert "SKIPPED" in r.stdout or "SAFETY" in r.stdout.upper()


class TestCLISafety:
    def test_no_broker_claims_in_json(self):
        r = _run("--fixture", "--json")
        data = json.loads(r.stdout)
        ctx = data["context"]
        assert ctx.get("paper_broker_called") is False
        assert ctx.get("dhan_called") is False
        assert ctx.get("broker_called") is False
        assert ctx.get("provider_called") is False
        assert ctx.get("runtime_authority_enabled") is False

    def test_allowed_to_continue_in_output(self):
        r = _run("--fixture")
        assert "YES" in r.stdout
        assert "allowed to continue" in r.stdout.lower()


class TestCLIInvalidInput:
    def test_invalid_market(self):
        r = _run("--fixture", "--invalid-market")
        assert r.returncode == 0

    def test_invalid_timeframe(self):
        r = _run("--fixture", "--invalid-timeframe")
        assert r.returncode == 0

    def test_invalid_product_scope(self):
        r = _run("--fixture", "--invalid-product-scope")
        assert r.returncode == 0

    def test_invalid_side(self):
        r = _run("--fixture", "--invalid-side")
        assert r.returncode == 0
