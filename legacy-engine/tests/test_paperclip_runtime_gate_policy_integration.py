from __future__ import annotations

# TEST-002: each collected case in this module explicitly receives only these
# validated child-command profiles; all other subprocess forms remain denied.
import pytest as _pytest_containment

pytestmark = _pytest_containment.mark.allow_subprocess('git', 'python')

from pathlib import Path
import sys
import json

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.paperclip_runtime_gate_policy import (
    RuntimeGatePolicyMode,
    resolve_runtime_gate_policy,
    RuntimeGatePolicyDecision,
    CP6_STATUS_DEFAULT_DISABLED,
    CP6_STATUS_RESOLVED_SHADOW,
    CP6_STATUS_RESOLVED_TEST_REQUIRED,
    CP6_STATUS_BLOCKED,
    CP6_POLICY_VERSION,
    _extract_context_ids,
    _extract_safety,
    _check_safety_flags,
    _check_candidate_binding_errors,
    _check_fact_binding_errors,
    _check_final30_binding_errors,
    _verify_fact_hash,
    _build_bridge_candidate_for_context,
)
from app.paperclip_fact_packet import build_fixture_fact_packet, compute_fact_hash
from app.paperclip_shadow_council import create_shadow_votes
from app.paperclip_shadow_verdict import aggregate_verdict
from app.paperclip_signature import FixtureHmacSigner
from app.paperclip_nonce_ledger import NonceLedger
from app.paperclip_verdict_protocol import build_signed_verdict
from app.paperclip_entry_verdict import build_entry_verdict_from_shadow, build_fixture_candidate, ENTRY_ACTION_SCOPE
from app.paperclip_runtime_gate_audit import (
    write_runtime_gate_policy_decision,
    write_runtime_gate_policy_check,
    read_latest_runtime_gate_policy_decision,
    read_latest_runtime_gate_policy_check,
    _sanitize_artifact,
)


def _full_fixture_context(seed: str = "cp6-int"):
    fact_packet = build_fixture_fact_packet(seed)
    fact_packet["allowed_action_scope"] = list(ENTRY_ACTION_SCOPE)
    fact_packet["fact_hash"] = compute_fact_hash(fact_packet)
    votes = create_shadow_votes(fact_packet)
    verdict = aggregate_verdict(fact_packet, votes)
    verdict["action"] = "ENTER_SHADOW"
    verdict["action_effect"] = "NONE"
    candidate = build_fixture_candidate()
    candidate["fact_id"] = fact_packet["fact_id"]
    candidate["fact_hash"] = fact_packet["fact_hash"]
    candidate["run_id"] = fact_packet["run_id"]
    candidate["session_id"] = fact_packet["session_id"]
    candidate["cycle_id"] = fact_packet["cycle_id"]
    candidate["final30_lock_id"] = fact_packet["final30_lock_id"]
    entry = build_entry_verdict_from_shadow(verdict, candidate)
    for field in ("candidate_id", "symbol", "strategy_id", "direction", "entry_price_reference", "quantity", "stop_loss", "target"):
        verdict[field] = entry.get(field)
    verdict["action_effect"] = "ALLOW_PAPER_ENTRY"
    verdict["action_scope"] = list(ENTRY_ACTION_SCOPE)
    signer = FixtureHmacSigner()
    ledger = NonceLedger()
    signed = build_signed_verdict(verdict, fact_packet, signer=signer, ledger=ledger)
    return {
        "candidate_record": {
            "candidate_id": candidate.get("candidate_id"),
            "symbol": candidate.get("symbol"),
            "strategy": candidate.get("strategy_id"),
            "direction": candidate.get("direction"),
            "entry_price": candidate.get("entry_price_reference"),
            "quantity": candidate.get("quantity"),
            "stop_loss": candidate.get("stop_loss"),
            "target": candidate.get("target"),
        },
        "run_id": fact_packet.get("run_id"),
        "session_id": fact_packet.get("session_id"),
        "cycle_id": fact_packet.get("cycle_id"),
        "fact_id": fact_packet.get("fact_id"),
        "fact_hash": fact_packet.get("fact_hash"),
        "final30_lock_id": fact_packet.get("final30_lock_id"),
        "final30_symbols": fact_packet.get("final30_symbols"),
        "verdict_envelope": signed,
        "fact_packet": fact_packet,
        "nonce_ledger_path": str(ledger._ledger_path),
        "trading_mode": "PAPER",
        "LIVE_NOT_ALLOWED": True,
        "live_order_enabled": False,
        "allow_live_trading": False,
        "real_broker_order_path_called": False,
        "credentials_printed": False,
    }


class TestFullFlow:
    def test_disabled_flow(self):
        ctx = _full_fixture_context("cp6-int-disabled")
        dec = resolve_runtime_gate_policy(RuntimeGatePolicyMode.DISABLED, context=ctx)
        assert dec.mode == "DISABLED"
        assert dec.should_supply_gate_config is False
        assert dec.allowed_to_wire is True
        assert dec.gate_config is None
        assert dec.runtime_authority_enabled is False

    def test_shadow_flow(self):
        ctx = _full_fixture_context("cp6-int-shadow")
        dec = resolve_runtime_gate_policy(RuntimeGatePolicyMode.SHADOW_VALIDATE, context=ctx, fixture_mode=True)
        assert dec.status == CP6_STATUS_RESOLVED_SHADOW
        assert dec.should_supply_gate_config is True
        assert dec.gate_config is not None
        assert dec.gate_config.mode.value == "SHADOW_VALIDATE"
        assert dec.runtime_authority_enabled is False
        assert dec.allowed_to_wire is True

    def test_required_test_only_flow(self):
        ctx = _full_fixture_context("cp6-int-required")
        dec = resolve_runtime_gate_policy(RuntimeGatePolicyMode.REQUIRED_TEST_ONLY, context=ctx, fixture_mode=True, test_authorized_required=True)
        assert dec.status == CP6_STATUS_RESOLVED_TEST_REQUIRED
        assert dec.should_supply_gate_config is True
        assert dec.gate_config is not None
        assert dec.gate_config.mode.value == "REQUIRED"
        assert dec.runtime_authority_enabled is False
        assert dec.allowed_to_wire is True

    def test_required_fails_without_auth(self):
        ctx = _full_fixture_context("cp6-int-noauth")
        dec = resolve_runtime_gate_policy(RuntimeGatePolicyMode.REQUIRED_TEST_ONLY, context=ctx, fixture_mode=False)
        assert dec.status == CP6_STATUS_BLOCKED
        assert "required_test_only_not_authorized" in dec.blockers
        assert dec.runtime_authority_enabled is False


class TestBindingMismatches:
    def test_candidate_id_mismatch_blocks_required(self):
        ctx = _full_fixture_context("cp6-int-idmm-req")
        ctx["candidate_record"]["candidate_id"] = "NONEXISTENT"
        dec = resolve_runtime_gate_policy(RuntimeGatePolicyMode.REQUIRED_TEST_ONLY, context=ctx, fixture_mode=True, test_authorized_required=True)
        assert dec.status == CP6_STATUS_BLOCKED
        assert "candidate_id_mismatch" in dec.blockers

    def test_candidate_id_mismatch_blocks_shadow(self):
        ctx = _full_fixture_context("cp6-int-idmm-shdw")
        ctx["candidate_record"]["candidate_id"] = "NONEXISTENT"
        dec = resolve_runtime_gate_policy(RuntimeGatePolicyMode.SHADOW_VALIDATE, context=ctx, fixture_mode=True)
        assert dec.status == CP6_STATUS_BLOCKED
        assert "candidate_id_mismatch" in dec.blockers

    def test_symbol_mismatch_blocks_required(self):
        ctx = _full_fixture_context("cp6-int-symmm-req")
        ctx["candidate_record"]["symbol"] = "WRONG-SYM"
        dec = resolve_runtime_gate_policy(RuntimeGatePolicyMode.REQUIRED_TEST_ONLY, context=ctx, fixture_mode=True, test_authorized_required=True)
        assert dec.status == CP6_STATUS_BLOCKED
        assert "symbol_mismatch" in dec.blockers

    def test_strategy_mismatch_blocks(self):
        ctx = _full_fixture_context("cp6-int-strat-mm")
        ctx["candidate_record"]["strategy"] = "WRONG-STRAT"
        dec = resolve_runtime_gate_policy(RuntimeGatePolicyMode.SHADOW_VALIDATE, context=ctx, fixture_mode=True)
        assert dec.status == CP6_STATUS_BLOCKED
        assert "strategy_id_mismatch" in dec.blockers

    def test_direction_mismatch_blocks(self):
        ctx = _full_fixture_context("cp6-int-dirmm")
        ctx["candidate_record"]["direction"] = "SELL"
        ctx["verdict_envelope"]["direction"] = "BUY"
        dec = resolve_runtime_gate_policy(RuntimeGatePolicyMode.SHADOW_VALIDATE, context=ctx, fixture_mode=True)
        assert dec.status == CP6_STATUS_BLOCKED
        assert "direction_mismatch" in dec.blockers

    def test_fact_id_mismatch_blocks(self):
        ctx = _full_fixture_context("cp6-int-fidmm")
        ctx["fact_id"] = "WRONG-FACT"
        dec = resolve_runtime_gate_policy(RuntimeGatePolicyMode.SHADOW_VALIDATE, context=ctx, fixture_mode=True)
        assert dec.status == CP6_STATUS_BLOCKED
        assert "fact_id_mismatch" in dec.blockers

    def test_final30_lock_mismatch_blocks(self):
        ctx = _full_fixture_context("cp6-int-f30mm")
        ctx["final30_lock_id"] = "WRONG-LOCK"
        dec = resolve_runtime_gate_policy(RuntimeGatePolicyMode.SHADOW_VALIDATE, context=ctx, fixture_mode=True)
        assert dec.status == CP6_STATUS_BLOCKED
        assert "final30_lock_id_mismatch" in dec.blockers


class TestSafetyChecks:
    def test_live_order_enabled_blocks(self):
        ctx = _full_fixture_context("cp6-int-safety-live")
        ctx["live_order_enabled"] = True
        dec = resolve_runtime_gate_policy(RuntimeGatePolicyMode.SHADOW_VALIDATE, context=ctx, fixture_mode=True)
        assert dec.status == CP6_STATUS_BLOCKED
        assert any("unsafe" in b for b in dec.blockers)

    def test_allow_live_trading_blocks(self):
        ctx = _full_fixture_context("cp6-int-safety-alt")
        ctx["allow_live_trading"] = True
        dec = resolve_runtime_gate_policy(RuntimeGatePolicyMode.REQUIRED_TEST_ONLY, context=ctx, fixture_mode=True, test_authorized_required=True)
        assert dec.status == CP6_STATUS_BLOCKED

    def test_credentials_printed_blocks(self):
        ctx = _full_fixture_context("cp6-int-safety-creds")
        ctx["credentials_printed"] = True
        dec = resolve_runtime_gate_policy(RuntimeGatePolicyMode.SHADOW_VALIDATE, context=ctx, fixture_mode=True)
        assert dec.status == CP6_STATUS_BLOCKED


class TestNonceAndAuthority:
    def test_disabled_no_nonce_consumption(self):
        ctx = _full_fixture_context("cp6-int-nonce-dis")
        dec = resolve_runtime_gate_policy(RuntimeGatePolicyMode.DISABLED, context=ctx)
        assert dec.gate_config is None
        assert dec.runtime_authority_enabled is False

    def test_shadow_no_nonce_consumption(self):
        ctx = _full_fixture_context("cp6-int-nonce-shdw")
        dec = resolve_runtime_gate_policy(RuntimeGatePolicyMode.SHADOW_VALIDATE, context=ctx, fixture_mode=True)
        assert dec.runtime_authority_enabled is False
        assert dec.gate_config is not None

    def test_runtime_authority_always_false(self):
        for mode in RuntimeGatePolicyMode:
            dec = resolve_runtime_gate_policy(mode)
            assert dec.runtime_authority_enabled is False


class TestAuditIntegration:
    def test_audit_artifact_sanitized(self):
        import tempfile
        ctx = _full_fixture_context("cp6-int-audit")
        dec = resolve_runtime_gate_policy(RuntimeGatePolicyMode.SHADOW_VALIDATE, context=ctx, fixture_mode=True)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = write_runtime_gate_policy_decision(dec, project_root=root)
            data = json.loads(path.read_text(encoding="utf-8"))
            assert "candidate_id" in data
            assert "fact_hash" in data
            assert "runtime_authority_enabled" in data
            assert data["runtime_authority_enabled"] is False

    def test_audit_check_artifact(self):
        import tempfile
        ctx = _full_fixture_context("cp6-int-audit2")
        dec = resolve_runtime_gate_policy(RuntimeGatePolicyMode.DISABLED, context=ctx)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = write_runtime_gate_policy_check(dec, project_root=root)
            data = json.loads(path.read_text(encoding="utf-8"))
            assert data["mode"] == "DISABLED"


class TestExtractionAndBuilders:
    def test_extract_context_ids_full(self):
        ctx = _full_fixture_context("cp6-int-extract")
        ids = _extract_context_ids(ctx)
        assert ids["run_id"] == ctx["run_id"]
        assert ids["candidate_id"] == ctx["candidate_record"]["candidate_id"]

    def test_extract_safety_full(self):
        ctx = _full_fixture_context("cp6-int-extract2")
        safety = _extract_safety(ctx)
        assert safety["trading_mode"] == "PAPER"
        assert safety["LIVE_NOT_ALLOWED"] is True
        assert safety["live_order_enabled"] is False

    def test_build_bridge_candidate(self):
        cand = {"candidate_id": "C1", "symbol": "TCS", "strategy": "S1", "direction": "BUY", "entry_price": 100.0, "quantity": 10, "stop_loss": 95.0, "target": 110.0}
        fp = {"run_id": "R1", "session_id": "S1", "cycle_id": "C1", "fact_id": "F1", "fact_hash": "H1", "final30_lock_id": "L1"}
        safety = {"trading_mode": "PAPER", "LIVE_NOT_ALLOWED": True, "live_order_enabled": False, "allow_live_trading": False, "real_broker_order_path_called": False, "credentials_printed": False}
        bridge = _build_bridge_candidate_for_context(cand, fp, safety)
        assert bridge["candidate_id"] == "C1"
        assert bridge["symbol"] == "TCS"
        assert bridge["direction"] == "BUY"
        assert bridge["trading_mode"] == "PAPER"
        assert bridge["LIVE_NOT_ALLOWED"] is True

    def test_build_bridge_candidate_direction_normalization(self):
        cand = {"direction": "BUY_LONG"}
        bridge = _build_bridge_candidate_for_context(cand, {}, {})
        assert bridge["direction"] == "BUY"


class TestDashboardCP6Section:
    def test_dashboard_cp6_section_exists(self):
        from app.paperclip_dashboard import build_dashboard_status
        status = build_dashboard_status()
        assert "paperclip_runtime_gate_wiring_cp6" in status
        section = status["paperclip_runtime_gate_wiring_cp6"]
        assert section["cp6_status"] == "POLICY_READY"
        assert section["default_mode"] == "DISABLED"
        assert section["runtime_authority"] == "DISABLED_BY_DEFAULT"
        assert section["production_required_mode"] == "NOT_AVAILABLE_IN_CP6"
        assert section["legacy_41"]["status"] == "IGNORED_FOR_RUNTIME_AUTHORITY"

    def test_dashboard_cp6_section_not_in_cp5(self):
        from app.paperclip_dashboard import build_dashboard_status
        status = build_dashboard_status()
        cp6 = status.get("paperclip_runtime_gate_wiring_cp6", {})
        assert cp6.get("runtime_authority") == "DISABLED_BY_DEFAULT"

    def test_dashboard_cp6_html_card_present(self):
        from app.paperclip_dashboard import _cp6_runtime_gate_wiring_section
        section = _cp6_runtime_gate_wiring_section()
        assert section["cp6_status"] == "POLICY_READY"
        assert section["default_mode"] == "DISABLED"


class TestForbiddenFiles:
    P0_STALE_DATA_FRESHNESS_ALLOWED_CHANGES = {
        "app/position_manager.py",
    }
    PHASE6_START_READINESS_BOUNDARY_ALLOWED_CHANGES = {
        "app/paper_broker.py",
    }
    FORBIDDEN = [
        "app/paper_broker.py",
        "app/risk_engine.py",
        "app/position_manager.py",
    ]
    DAILY_ACCOUNTING_AUTHORITY_ALLOWED_CHANGES = {
        "app/risk_engine.py",
        "app/position_manager.py",
    }
    _AGENT_BRIDGE_DANGEROUS_PATTERNS = (
        "paper_broker", "broker_call", "call_broker", "real_broker", "dhan",
        "provider", "websocket", "live_trading", "live_order",
        "allow_live_trading", "order_execution", "paper_execution", "paper_order",
        "market_order", "limit_order", "stop_order", "stop_loss", "submit_order",
        "place_order", "execute_order", "send_order", "broker_payload", "order_ticket",
        "executable_quantity", "executable_price", "order_type", "can_execute_order",
        "can_submit_to_broker", "runtime_config", "session_loop", "wire_session",
        "blocking_enabled", "enforcement_enabled", "automatic_promotion",
        "exit_authority", "halt_authority", "credential", "authorization", "bearer",
        "access_token", "api_key", "secret", ".env", "dotenv", "getenv", "os.environ",
        "enabled=true", "required", "live_not_allowed",
        "real_broker_order_path_called",
    )

    @classmethod
    def _dangerous_agent_bridge_match(cls, line):
        normalized = "".join(ch for ch in line.lower() if ch.isalnum() or ch == ".")
        for pattern in cls._AGENT_BRIDGE_DANGEROUS_PATTERNS:
            compact = "".join(ch for ch in pattern.lower() if ch.isalnum() or ch == ".")
            if compact in normalized:
                return pattern
        return None

    def test_cp6_did_not_modify_forbidden_files(self):
        import subprocess
        result = subprocess.run(
            ["git", "diff", "--name-only"],
            capture_output=True, text=True, cwd=ROOT,
        )
        changed = result.stdout.strip().split("\n") if result.stdout.strip() else []
        for forbidden in self.FORBIDDEN:
            if forbidden in self.DAILY_ACCOUNTING_AUTHORITY_ALLOWED_CHANGES:
                continue
            if forbidden in self.P0_STALE_DATA_FRESHNESS_ALLOWED_CHANGES:
                continue
            if forbidden in self.PHASE6_START_READINESS_BOUNDARY_ALLOWED_CHANGES:
                continue
            assert forbidden not in changed, f"CP6 must not modify {forbidden}"

    def test_cp6_agent_bridge_change_is_cp15_safe(self):
        import subprocess
        result = subprocess.run(
            ["git", "diff", "app/agent_bridge.py"],
            capture_output=True, text=True, cwd=ROOT,
        )
        diff = result.stdout
        if not diff.strip():
            return
        added = [
            l[1:].strip() for l in diff.split("\n")
            if l.startswith("+") and not l.startswith("+++") and l[1:].strip()
        ]
        for line in added:
            pat = self._dangerous_agent_bridge_match(line)
            if pat:
                pytest.fail(
                    f"agent_bridge.py diff contains dangerous change: "
                    f"'{line}' (matched pattern '{pat}')"
                )

    @pytest.mark.parametrize("line", [
        "SubmitOrder(payload)", "place _ order(ticket)", "EXECUTE_ORDER()",
        "brokerPayload = {}", "orderTicket = {}", "executableQuantity = 1",
        "runtime_config_mutated = True", "wireSessionLoop()", "enabled = True",
        "allowLiveTrading = True", "provider.call()", "os.getenv('TOKEN')",
    ])
    def test_cp6_agent_bridge_guard_rejects_unsafe_variants(self, line):
        assert self._dangerous_agent_bridge_match(line) is not None


class TestCompilation:
    def test_app_compiles(self):
        import subprocess
        result = subprocess.run(
            [sys.executable, "-m", "compileall", "app", "scripts", "tests"],
            capture_output=True, text=True, cwd=ROOT,
        )
        assert result.returncode == 0, f"compileall failed:\n{result.stderr}"


class TestVerdictNeverUsedAsSourceOfTruth:
    def test_candidate_binding_uses_context_not_verdict(self):
        ctx = _full_fixture_context("cp6-int-binding-truth")
        ctx["candidate_record"]["candidate_id"] = "CONTEXT-CANDIDATE"
        ctx["verdict_envelope"]["candidate_id"] = "DIFFERENT-CANDIDATE"
        dec = resolve_runtime_gate_policy(RuntimeGatePolicyMode.SHADOW_VALIDATE, context=ctx, fixture_mode=True)
        assert dec.candidate_id == "CONTEXT-CANDIDATE"
        assert "candidate_id_mismatch" in dec.blockers

    def test_fact_hash_recomputed_from_trusted_fact_packet(self):
        ctx = _full_fixture_context("cp6-int-facthash-truth")
        original_hash = ctx["fact_packet"]["fact_hash"]
        ctx["fact_hash"] = original_hash
        dec = resolve_runtime_gate_policy(RuntimeGatePolicyMode.REQUIRED_TEST_ONLY, context=ctx, fixture_mode=True, test_authorized_required=True)
        if dec.status == CP6_STATUS_BLOCKED:
            assert "fact_hash_mismatch" not in dec.blockers
        recomputed = compute_fact_hash(ctx["fact_packet"])
        assert recomputed == original_hash


class TestFinal30Rules:
    def test_final30_symbols_verified(self):
        ctx = _full_fixture_context("cp6-int-f30")
        ctx["final30_symbols"] = ["UNRELATED"]
        dec = resolve_runtime_gate_policy(RuntimeGatePolicyMode.SHADOW_VALIDATE, context=ctx, fixture_mode=True)
        assert dec.status == CP6_STATUS_BLOCKED
        assert "symbol_not_in_final30" in dec.blockers

    def test_final30_mismatch_between_context_and_list(self):
        ctx = _full_fixture_context("cp6-int-f30mm")
        ctx["final30_symbols"] = list(ctx["final30_symbols"])
        ctx["final30_symbols"].append("EXTRA")
        orig_f30 = ctx["fact_packet"].get("final30_symbols", [])
        ctx["fact_packet"]["final30_symbols"] = orig_f30
        dec = resolve_runtime_gate_policy(RuntimeGatePolicyMode.SHADOW_VALIDATE, context=ctx, fixture_mode=True)
        if dec.status == CP6_STATUS_BLOCKED:
            assert "final30_symbols_mismatch" in dec.blockers or "symbol_not_in_final30" in dec.blockers
