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
CLI = ROOT / "scripts" / "paperclip_order_dry_run_check_once.py"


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
        assert "CP14_ORDER_DRY_RUN_ENVELOPE" in r.stdout
        assert "DRY_RUN_ENVELOPE_ONLY" in r.stdout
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
        assert "NO_AGENT_BRIDGE_CHANGE" in r.stdout
        assert "NO_BROKER_PATH_CHANGE" in r.stdout
        assert "NO_EXIT_AUTHORITY" in r.stdout
        assert "NO_HALT_AUTHORITY" in r.stdout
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
        assert data["version"] == "cp14-v1"
        assert "envelope" in data
        assert "contract" in data
        assert "safety_tags" in data
        assert "CP14_ORDER_DRY_RUN_ENVELOPE" in data["safety_tags"]
        envelope = data["envelope"]
        assert envelope["status"] == "DRY_RUN_ENVELOPE_READY_FOR_CP15_DESIGN_ONLY"
        assert envelope["non_executing"] is True
        assert envelope["non_submittable"] is True

    def test_disabled_mode(self):
        r = _run("--fixture", "--mode", "DISABLED")
        assert r.returncode == 0
        assert "DISABLED_NOOP" in r.stdout


class TestCLIMissingEvidence:
    def test_missing_cp13_veto(self):
        r = _run("--fixture", "--missing-cp13-veto")
        assert r.returncode == 0
        assert "INSUFFICIENT_PRECONDITIONS" in r.stdout

    def test_missing_cp13_contract(self):
        r = _run("--fixture", "--missing-cp13-contract")
        assert r.returncode == 0
        assert "INSUFFICIENT_PRECONDITIONS" in r.stdout

    def test_missing_cp13_package(self):
        r = _run("--fixture", "--missing-cp13-package")
        assert r.returncode == 0
        assert "INSUFFICIENT_PRECONDITIONS" in r.stdout

    def test_cp13_not_accepted(self):
        r = _run("--fixture", "--cp13-not-accepted")
        assert r.returncode == 0
        assert "BLOCKED_BY_CP13" in r.stdout or "BLOCKED_BY_SAFETY" in r.stdout

    def test_cp13_safety_blocked(self):
        r = _run("--fixture", "--cp13-safety-blocked")
        assert r.returncode == 0
        assert "BLOCKED" in r.stdout


class TestCLIFinal30:
    def test_missing_final30(self):
        r = _run("--fixture", "--missing-final30")
        assert r.returncode == 0
        assert "BLOCKED_BY_FINAL30" in r.stdout

    def test_symbol_not_final30(self):
        r = _run("--fixture", "--symbol-not-final30")
        assert r.returncode == 0
        assert "BLOCKED_BY_FINAL30" in r.stdout


class TestCLIFactPacket:
    def test_missing_fact_packet(self):
        r = _run("--fixture", "--missing-fact-packet")
        assert r.returncode == 0
        assert "BLOCKED_BY_FACT_PACKET" in r.stdout

    def test_fact_hash_mismatch(self):
        r = _run("--fixture", "--fact-hash-mismatch")
        assert r.returncode == 0
        assert "BLOCKED_BY_FACT_PACKET" in r.stdout

    def test_missing_session(self):
        r = _run("--fixture", "--missing-session")
        assert r.returncode == 0
        assert "BLOCKED" in r.stdout


class TestCLISignedVerdict:
    def test_missing_signed_verdict(self):
        r = _run("--fixture", "--missing-signed-verdict")
        assert r.returncode == 0
        assert "BLOCKED_BY_SIGNED_VERDICT" in r.stdout

    def test_signed_verdict_mismatch(self):
        r = _run("--fixture", "--signed-verdict-mismatch")
        assert r.returncode == 0
        assert "BLOCKED_BY_SIGNED_VERDICT" in r.stdout


class TestCLIInject:
    def test_inject_authority_leak(self):
        r = _run("--fixture", "--inject-authority-leak")
        assert r.returncode == 0
        assert "BLOCKED_BY_SAFETY" in r.stdout

    def test_inject_order_execution(self):
        r = _run("--fixture", "--inject-order-execution")
        assert r.returncode == 0
        assert "BLOCKED" in r.stdout

    def test_inject_broker_payload(self):
        r = _run("--fixture", "--inject-broker-payload")
        assert r.returncode == 0
        assert "BLOCKED" in r.stdout

    def test_inject_order_ticket(self):
        r = _run("--fixture", "--inject-order-ticket")
        assert r.returncode == 0
        assert "BLOCKED" in r.stdout

    def test_inject_broker_path(self):
        r = _run("--fixture", "--inject-broker-path")
        assert r.returncode == 0
        assert "BLOCKED" in r.stdout

    def test_inject_paper_broker_call(self):
        r = _run("--fixture", "--inject-paper-broker-call")
        assert r.returncode == 0
        assert "BLOCKED" in r.stdout

    def test_inject_runtime_config_mutation(self):
        r = _run("--fixture", "--inject-runtime-config-mutation")
        assert r.returncode == 0
        assert "BLOCKED" in r.stdout

    def test_inject_session_wiring(self):
        r = _run("--fixture", "--inject-session-wiring")
        assert r.returncode == 0
        assert "BLOCKED" in r.stdout

    def test_inject_exit_authority(self):
        r = _run("--fixture", "--inject-exit-authority")
        assert r.returncode == 0
        assert "BLOCKED" in r.stdout

    def test_inject_halt_authority(self):
        r = _run("--fixture", "--inject-halt-authority")
        assert r.returncode == 0
        assert "BLOCKED" in r.stdout


class TestCLISafety:
    def test_invalid_binding_options_fail_safe(self):
        for option in (
            "--final30-hash-mismatch",
            "--session-mismatch",
            "--invalid-market",
            "--invalid-timeframe",
            "--invalid-product-scope",
            "--invalid-side",
        ):
            r = _run("--fixture", option)
            assert r.returncode == 0
            assert "DRY_RUN_ENVELOPE_READY_FOR_CP15_DESIGN_ONLY" not in r.stdout
            assert "BLOCKED_BY_" in r.stdout or "INSUFFICIENT_PRECONDITIONS" in r.stdout

    def test_unsafe_flags_not_executable(self):
        r = _run("--fixture", "--inject-authority-leak", "--json")
        assert r.returncode == 0
        data = json.loads(r.stdout)
        envelope = data["envelope"]
        assert envelope["can_execute_order"] is False
        assert envelope["non_executing"] is True
        assert envelope["non_submittable"] is True

    def test_no_dhan_broker_claims(self):
        r = _run("--fixture", "--json")
        assert r.returncode == 0
        output = r.stdout.lower()
        assert "dhan" not in r.stdout or "NO_DHAN_CALLS" in r.stdout
        assert "broker" not in output or "NO_BROKER" in r.stdout or "broker_payload" in output
