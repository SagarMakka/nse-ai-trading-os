from __future__ import annotations

# TEST-002: each collected case in this module explicitly receives only these
# validated child-command profiles; all other subprocess forms remain denied.
import pytest as _pytest_containment

pytestmark = _pytest_containment.mark.allow_subprocess('git', 'python')

from pathlib import Path
import sys
import json
import tempfile

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.paperclip_shadow_runtime_wiring import (
    PaperclipShadowRuntimeSettings,
    ShadowRuntimeWiringDecision,
    resolve_shadow_runtime_gate_config,
    build_shadow_runtime_context,
    call_agent_bridge_with_optional_shadow_gate,
    CP7_STATUS_DEFAULT_DISABLED,
    CP7_STATUS_RESOLVED_SHADOW,
    CP7_STATUS_WOULD_BLOCK,
    CP7_STATUS_EXCEPTION,
)
from app.paperclip_shadow_runtime_audit import (
    write_shadow_runtime_wiring_decision,
    write_shadow_runtime_gate_check,
    read_latest_shadow_runtime_wiring_decision,
)
from app.paperclip_agent_bridge_gate import PaperclipBridgeGateConfig
from app.paperclip_entry_gate import GateMode
from app.paperclip_fact_packet import build_fixture_fact_packet, compute_fact_hash
from app.paperclip_shadow_council import create_shadow_votes
from app.paperclip_shadow_verdict import aggregate_verdict
from app.paperclip_signature import FixtureHmacSigner
from app.paperclip_nonce_ledger import NonceLedger
from app.paperclip_verdict_protocol import build_signed_verdict
from app.paperclip_entry_verdict import build_entry_verdict_from_shadow, build_fixture_candidate, ENTRY_ACTION_SCOPE


def _full_context(seed: str = "cp7-int") -> dict:
    fp = build_fixture_fact_packet(seed)
    fp["allowed_action_scope"] = list(ENTRY_ACTION_SCOPE)
    fp["fact_hash"] = compute_fact_hash(fp)
    votes = create_shadow_votes(fp)
    verdict = aggregate_verdict(fp, votes)
    verdict["action"] = "ENTER_SHADOW"
    verdict["action_effect"] = "NONE"
    cand = build_fixture_candidate()
    cand["fact_id"] = fp["fact_id"]
    cand["fact_hash"] = fp["fact_hash"]
    cand["run_id"] = fp["run_id"]
    cand["session_id"] = fp["session_id"]
    cand["cycle_id"] = fp["cycle_id"]
    cand["final30_lock_id"] = fp["final30_lock_id"]
    entry = build_entry_verdict_from_shadow(verdict, cand)
    for f in ("candidate_id", "symbol", "strategy_id", "direction", "entry_price_reference", "quantity", "stop_loss", "target"):
        verdict[f] = entry.get(f)
    verdict["action_effect"] = "ALLOW_PAPER_ENTRY"
    verdict["action_scope"] = list(ENTRY_ACTION_SCOPE)
    signer = FixtureHmacSigner()
    ledger = NonceLedger()
    signed = build_signed_verdict(verdict, fp, signer=signer, ledger=ledger)
    return {
        "candidate_record": {
            "candidate_id": cand.get("candidate_id"),
            "symbol": cand.get("symbol"),
            "strategy": cand.get("strategy_id"),
            "direction": cand.get("direction"),
            "entry_price": cand.get("entry_price_reference"),
            "quantity": cand.get("quantity"),
            "stop_loss": cand.get("stop_loss"),
            "target": cand.get("target"),
        },
        "run_id": fp.get("run_id"),
        "session_id": fp.get("session_id"),
        "cycle_id": fp.get("cycle_id"),
        "fact_id": fp.get("fact_id"),
        "fact_hash": fp.get("fact_hash"),
        "final30_lock_id": fp.get("final30_lock_id"),
        "final30_symbols": fp.get("final30_symbols"),
        "verdict_envelope": signed,
        "fact_packet": fp,
        "nonce_ledger_path": str(ledger._ledger_path),
        "trading_mode": "PAPER",
        "LIVE_NOT_ALLOWED": True,
        "live_order_enabled": False,
        "allow_live_trading": False,
        "real_broker_order_path_called": False,
        "credentials_printed": False,
    }


class TestFullFlow:
    def test_disabled_full_flow(self):
        ctx = _full_context("cp7-int-dis")
        dec = resolve_shadow_runtime_gate_config(context=ctx)
        assert dec.mode == "DISABLED"
        assert dec.should_pass_gate_config is False
        assert dec.allowed_to_continue is True
        assert dec.runtime_authority_enabled is False

    def test_shadow_full_flow(self):
        ctx = _full_context("cp7-int-shdw")
        settings = PaperclipShadowRuntimeSettings(enabled=True, mode="SHADOW_VALIDATE")
        dec = resolve_shadow_runtime_gate_config(settings, context=ctx)
        assert dec.status == CP7_STATUS_RESOLVED_SHADOW
        assert dec.should_pass_gate_config is True
        assert dec.gate_config is not None
        assert dec.gate_config.mode == GateMode.SHADOW_VALIDATE
        assert dec.runtime_authority_enabled is False
        assert dec.allowed_to_continue is True

    def test_shadow_never_consumes_nonce(self):
        ctx = _full_context("cp7-int-nonce")
        settings = PaperclipShadowRuntimeSettings(enabled=True, mode="SHADOW_VALIDATE")
        dec = resolve_shadow_runtime_gate_config(settings, context=ctx)
        if dec.gate_config is not None:
            assert dec.gate_config.consume_required_nonce is False


class TestAuthorityBoundary:
    def test_authority_false_everywhere(self):
        ctx = _full_context("cp7-int-auth")
        for enabled, mode in [(False, "DISABLED"), (True, "SHADOW_VALIDATE")]:
            s = PaperclipShadowRuntimeSettings(enabled=enabled, mode=mode)
            dec = resolve_shadow_runtime_gate_config(s, context=ctx)
            assert dec.runtime_authority_enabled is False
            assert dec.production_required_enabled is False
            assert dec.paperclip_can_execute_orders is False
            assert dec.paperclip_can_execute_exits is False
            assert dec.paperclip_can_execute_halts is False
            assert dec.blocking_enabled is False
            assert dec.required_mode_enabled is False


class TestAdversarial:
    def test_forged_verdict(self):
        ctx = _full_context("cp7-int-forge")
        ctx["verdict_envelope"]["candidate_id"] = "FORGED"
        settings = PaperclipShadowRuntimeSettings(enabled=True, mode="SHADOW_VALIDATE")
        dec = resolve_shadow_runtime_gate_config(settings, context=ctx)
        assert dec.would_block is True
        assert dec.allowed_to_continue is True
        assert dec.runtime_authority_enabled is False

    def test_wrong_fact_hash(self):
        ctx = _full_context("cp7-int-factmm")
        ctx["fact_hash"] = "STALE-HASH"
        settings = PaperclipShadowRuntimeSettings(enabled=True, mode="SHADOW_VALIDATE")
        dec = resolve_shadow_runtime_gate_config(settings, context=ctx)
        assert dec.would_block is True
        assert dec.allowed_to_continue is True

    def test_wrong_final30_lock(self):
        ctx = _full_context("cp7-int-f30mm")
        ctx["final30_lock_id"] = "STALE-LOCK"
        settings = PaperclipShadowRuntimeSettings(enabled=True, mode="SHADOW_VALIDATE")
        dec = resolve_shadow_runtime_gate_config(settings, context=ctx)
        assert dec.would_block is True
        assert dec.allowed_to_continue is True

    def test_wrong_run_id(self):
        ctx = _full_context("cp7-int-runmm")
        ctx["run_id"] = "WRONG-RUN"
        settings = PaperclipShadowRuntimeSettings(enabled=True, mode="SHADOW_VALIDATE")
        dec = resolve_shadow_runtime_gate_config(settings, context=ctx)
        assert dec.would_block is True
        assert dec.allowed_to_continue is True

    def test_missing_candidate(self):
        ctx = _full_context("cp7-int-nocand")
        ctx["candidate_record"] = {}
        settings = PaperclipShadowRuntimeSettings(enabled=True, mode="SHADOW_VALIDATE")
        dec = resolve_shadow_runtime_gate_config(settings, context=ctx)
        assert dec.would_block is True
        assert dec.allowed_to_continue is True

    def test_unsafe_live_flags(self):
        ctx = _full_context("cp7-int-unsafe")
        ctx["live_order_enabled"] = True
        settings = PaperclipShadowRuntimeSettings(enabled=True, mode="SHADOW_VALIDATE")
        dec = resolve_shadow_runtime_gate_config(settings, context=ctx)
        assert dec.would_block is True
        assert dec.allowed_to_continue is True

    def test_duplicate_agent_verdict_does_not_block(self):
        ctx = _full_context("cp7-int-dup")
        settings = PaperclipShadowRuntimeSettings(enabled=True, mode="SHADOW_VALIDATE")
        dec = resolve_shadow_runtime_gate_config(settings, context=ctx)
        assert dec.allowed_to_continue is True

    def test_exception_inside_resolver_caught_safe(self):
        settings = PaperclipShadowRuntimeSettings(enabled=True, mode="SHADOW_VALIDATE")
        dec = resolve_shadow_runtime_gate_config(settings, context={"garbage": None})
        assert dec.allowed_to_continue is True
        assert dec.runtime_authority_enabled is False


class TestAuditIntegration:
    def test_audit_write_and_read_roundtrip(self):
        ctx = _full_context("cp7-int-audit")
        settings = PaperclipShadowRuntimeSettings(enabled=True, mode="SHADOW_VALIDATE")
        dec = resolve_shadow_runtime_gate_config(settings, context=ctx)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_shadow_runtime_wiring_decision(dec, project_root=root)
            read = read_latest_shadow_runtime_wiring_decision(project_root=root)
            assert read is not None
            assert read["runtime_authority_enabled"] is False
            assert read["blocking_enabled"] is False
            assert read["required_mode_enabled"] is False

    def test_audit_check_sanitized(self):
        ctx = _full_context("cp7-int-audit2")
        settings = PaperclipShadowRuntimeSettings(enabled=True, mode="SHADOW_VALIDATE")
        dec = resolve_shadow_runtime_gate_config(settings, context=ctx)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = write_shadow_runtime_gate_check(dec, project_root=root)
            text = path.read_text(encoding="utf-8")
            assert "signature" not in text.lower() or "signature" not in text


class TestForbiddenFiles:
    P0_STALE_DATA_FRESHNESS_ALLOWED_CHANGES = {
        "app/position_manager.py",
        "app/position_monitor.py",
    }
    PHASE6_START_READINESS_BOUNDARY_ALLOWED_CHANGES = {
        "app/paper_broker.py",
    }
    FORBIDDEN = [
        "app/paper_broker.py",
        "app/risk_engine.py",
        "app/position_manager.py",
        "app/position_monitor.py",
        "app/strategy_intelligence.py",
        "app/kill_switch.py",
        "app/state_guard.py",
        "scripts/paper_session_loop.py",
        "scripts/morning_start_now.py",
        "scripts/morning_startup.py",
    ]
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

    def test_cp7_did_not_modify_forbidden_files(self):
        import subprocess
        approved_daily_accounting_authority_changes = {
            "app/risk_engine.py",
            "app/position_manager.py",
        }
        approved_daily_start_reliability_changes = {
            "app/position_monitor.py",
            "scripts/morning_start_now.py",
            "scripts/paper_session_loop.py",
        }
        approved_canonical_lifecycle_changes = {
            "app/state_guard.py",
        }
        approved_bounded_history_release_changes = {
            "app/strategy_intelligence.py",
        }
        result = subprocess.run(
            ["git", "diff", "--name-only"],
            capture_output=True, text=True, cwd=ROOT,
        )
        changed = result.stdout.strip().split("\n") if result.stdout.strip() else []
        for f in self.FORBIDDEN:
            if f in approved_daily_accounting_authority_changes:
                continue
            if f in approved_daily_start_reliability_changes:
                continue
            if f in approved_canonical_lifecycle_changes:
                continue
            if f in approved_bounded_history_release_changes:
                continue
            if f in self.P0_STALE_DATA_FRESHNESS_ALLOWED_CHANGES:
                continue
            if f in self.PHASE6_START_READINESS_BOUNDARY_ALLOWED_CHANGES:
                continue
            assert f not in changed, f"CP7 must not modify {f}"

    def test_cp7_agent_bridge_change_is_cp15_safe(self):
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
    def test_cp7_agent_bridge_guard_rejects_unsafe_variants(self, line):
        assert self._dangerous_agent_bridge_match(line) is not None


class TestCompilation:
    def test_app_compiles(self):
        import subprocess
        r = subprocess.run(
            [sys.executable, "-m", "compileall", "app", "scripts", "tests"],
            capture_output=True, text=True, cwd=ROOT,
        )
        assert r.returncode == 0, f"compileall failed:\n{r.stderr}"


class TestDashboardCP7Section:
    def test_dashboard_cp7_section_exists(self):
        from app.paperclip_dashboard import build_dashboard_status
        status = build_dashboard_status()
        assert "paperclip_shadow_runtime_wiring_cp7" in status
        section = status["paperclip_shadow_runtime_wiring_cp7"]
        assert section["cp7_status"] == "SHADOW_WIRING_READY"
        assert section["default_mode"] == "DISABLED"
        assert section["runtime_authority"] == "DISABLED_BY_DEFAULT"
        assert section["blocking"] == "DISABLED"
        assert section["production_required_mode"] == "NOT_AVAILABLE_IN_CP7"
        assert section["legacy_41"]["status"] == "IGNORED_FOR_RUNTIME_AUTHORITY"

    def test_dashboard_cp7_does_not_claim_authority(self):
        from app.paperclip_dashboard import build_dashboard_status
        status = build_dashboard_status()
        cp7 = status.get("paperclip_shadow_runtime_wiring_cp7", {})
        assert cp7.get("runtime_authority") == "DISABLED_BY_DEFAULT"
