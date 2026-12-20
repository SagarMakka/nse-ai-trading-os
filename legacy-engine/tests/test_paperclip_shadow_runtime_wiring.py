from __future__ import annotations

from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.paperclip_shadow_runtime_wiring import (
    PaperclipShadowRuntimeSettings,
    ShadowRuntimeWiringDecision,
    ShadowRuntimeMode,
    resolve_shadow_runtime_gate_config,
    build_shadow_runtime_context,
    call_agent_bridge_with_optional_shadow_gate,
    CP7_STATUS_DEFAULT_DISABLED,
    CP7_STATUS_RESOLVED_SHADOW,
    CP7_STATUS_WOULD_BLOCK,
    CP7_STATUS_EXCEPTION,
    CP7_POLICY_VERSION,
    DEFAULT_SHADOW_RUNTIME_MODE,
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


def _build_fixture_context(seed: str = "cp7-test") -> dict:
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


class TestDefaults:
    def test_default_settings_enabled_false(self):
        s = PaperclipShadowRuntimeSettings()
        assert s.enabled is False
        assert s.mode == "DISABLED"
        assert s.is_active() is False

    def test_default_mode_disabled(self):
        assert DEFAULT_SHADOW_RUNTIME_MODE == ShadowRuntimeMode.DISABLED

    def test_disabled_decision_no_context(self):
        dec = resolve_shadow_runtime_gate_config()
        assert dec.enabled is False
        assert dec.mode == "DISABLED"
        assert dec.should_pass_gate_config is False
        assert dec.allowed_to_continue is True
        assert dec.would_block is False
        assert dec.status == CP7_STATUS_DEFAULT_DISABLED

    def test_disabled_decision_with_context(self):
        ctx = _build_fixture_context("cp7-dis-ctx")
        dec = resolve_shadow_runtime_gate_config(context=ctx)
        assert dec.enabled is False
        assert dec.should_pass_gate_config is False

    def test_disabled_no_gate_config(self):
        dec = resolve_shadow_runtime_gate_config()
        assert dec.gate_config is None

    def test_disabled_no_runtime_authority(self):
        dec = resolve_shadow_runtime_gate_config()
        assert dec.runtime_authority_enabled is False
        assert dec.production_required_enabled is False
        assert dec.paperclip_can_execute_orders is False
        assert dec.paperclip_can_execute_exits is False
        assert dec.paperclip_can_execute_halts is False
        assert dec.blocking_enabled is False
        assert dec.required_mode_enabled is False


class TestSettingsValidation:
    def test_validate_default_ok(self):
        s = PaperclipShadowRuntimeSettings()
        assert s.validate() == []

    def test_validate_rejects_runtime_authority(self):
        s = PaperclipShadowRuntimeSettings(runtime_authority_enabled=True)
        errors = s.validate()
        assert any("runtime_authority_enabled" in e for e in errors)

    def test_validate_rejects_production_required(self):
        s = PaperclipShadowRuntimeSettings(production_required_enabled=True)
        errors = s.validate()
        assert any("production_required_enabled" in e for e in errors)

    def test_validate_rejects_allow_required(self):
        s = PaperclipShadowRuntimeSettings(allow_required=True)
        errors = s.validate()
        assert any("allow_required" in e for e in errors)

    def test_validate_rejects_allow_blocking(self):
        s = PaperclipShadowRuntimeSettings(allow_blocking=True)
        errors = s.validate()
        assert any("allow_blocking" in e for e in errors)

    def test_validate_rejects_invalid_mode(self):
        s = PaperclipShadowRuntimeSettings(mode="REQUIRED")
        errors = s.validate()
        assert any("mode" in e for e in errors)


class TestShadowValidate:
    def test_shadow_no_context_still_continues(self):
        settings = PaperclipShadowRuntimeSettings(enabled=True, mode="SHADOW_VALIDATE")
        dec = resolve_shadow_runtime_gate_config(settings, context=None)
        assert dec.allowed_to_continue is True
        assert dec.would_block is True
        assert dec.status == CP7_STATUS_WOULD_BLOCK
        assert dec.runtime_authority_enabled is False

    def test_shadow_valid_context_produces_config(self):
        ctx = _build_fixture_context("cp7-shdw-valid")
        settings = PaperclipShadowRuntimeSettings(enabled=True, mode="SHADOW_VALIDATE")
        dec = resolve_shadow_runtime_gate_config(settings, context=ctx)
        assert dec.status == CP7_STATUS_RESOLVED_SHADOW
        assert dec.should_pass_gate_config is True
        assert dec.allowed_to_continue is True
        assert dec.would_block is False
        assert dec.gate_config is not None
        assert dec.gate_config.mode == GateMode.SHADOW_VALIDATE
        assert dec.runtime_authority_enabled is False

    def test_shadow_never_creates_required_config(self):
        ctx = _build_fixture_context("cp7-shdw-noreq")
        settings = PaperclipShadowRuntimeSettings(enabled=True, mode="SHADOW_VALIDATE")
        dec = resolve_shadow_runtime_gate_config(settings, context=ctx)
        if dec.gate_config is not None:
            assert dec.gate_config.mode != GateMode.REQUIRED
            assert dec.gate_config.consume_required_nonce is False

    def test_shadow_never_blocks(self):
        ctx = _build_fixture_context("cp7-shdw-noblk")
        settings = PaperclipShadowRuntimeSettings(enabled=True, mode="SHADOW_VALIDATE")
        dec = resolve_shadow_runtime_gate_config(settings, context=ctx)
        assert dec.allowed_to_continue is True

    def test_shadow_never_consumes_nonce(self):
        ctx = _build_fixture_context("cp7-shdw-nonce")
        settings = PaperclipShadowRuntimeSettings(enabled=True, mode="SHADOW_VALIDATE")
        dec = resolve_shadow_runtime_gate_config(settings, context=ctx)
        assert dec.gate_config is None or dec.gate_config.consume_required_nonce is False

    def test_shadow_reports_would_block_for_unsafe_flags(self):
        ctx = _build_fixture_context("cp7-shdw-unsafe")
        ctx["live_order_enabled"] = True
        settings = PaperclipShadowRuntimeSettings(enabled=True, mode="SHADOW_VALIDATE")
        dec = resolve_shadow_runtime_gate_config(settings, context=ctx)
        assert dec.would_block is True
        assert dec.allowed_to_continue is True
        assert any("unsafe" in b for b in dec.blockers)

    def test_shadow_reports_would_block_for_missing_verdict(self):
        ctx = _build_fixture_context("cp7-shdw-noverd")
        ctx["verdict_envelope"] = None
        settings = PaperclipShadowRuntimeSettings(enabled=True, mode="SHADOW_VALIDATE")
        dec = resolve_shadow_runtime_gate_config(settings, context=ctx)
        assert dec.would_block is True
        assert dec.allowed_to_continue is True

    def test_shadow_reports_would_block_for_missing_fact(self):
        ctx = _build_fixture_context("cp7-shdw-nofact")
        ctx["fact_packet"] = None
        settings = PaperclipShadowRuntimeSettings(enabled=True, mode="SHADOW_VALIDATE")
        dec = resolve_shadow_runtime_gate_config(settings, context=ctx)
        assert dec.would_block is True
        assert dec.allowed_to_continue is True

    def test_shadow_reports_would_block_for_binding_mismatch(self):
        ctx = _build_fixture_context("cp7-shdw-bindmm")
        ctx["candidate_record"]["candidate_id"] = "MISMATCHED-ID"
        settings = PaperclipShadowRuntimeSettings(enabled=True, mode="SHADOW_VALIDATE")
        dec = resolve_shadow_runtime_gate_config(settings, context=ctx)
        assert dec.would_block is True
        assert "candidate_id_mismatch" in dec.blockers
        assert dec.allowed_to_continue is True

    def test_shadow_never_claims_runtime_authority(self):
        ctx = _build_fixture_context("cp7-shdw-auth")
        settings = PaperclipShadowRuntimeSettings(enabled=True, mode="SHADOW_VALIDATE")
        dec = resolve_shadow_runtime_gate_config(settings, context=ctx)
        assert dec.runtime_authority_enabled is False
        assert dec.production_required_enabled is False
        assert dec.blocking_enabled is False
        assert dec.required_mode_enabled is False


class TestNoRequired:
    def test_required_mode_not_available(self):
        settings = PaperclipShadowRuntimeSettings(enabled=True, mode="REQUIRED", allow_required=True)
        dec = resolve_shadow_runtime_gate_config(settings, context={"trading_mode": "PAPER"})
        assert dec.blocking_enabled is False
        assert dec.required_mode_enabled is False
        assert dec.gate_config is None or dec.gate_config.mode != GateMode.REQUIRED

    def test_allow_required_reported_as_blocker(self):
        settings = PaperclipShadowRuntimeSettings(enabled=True, mode="SHADOW_VALIDATE", allow_required=True)
        dec = resolve_shadow_runtime_gate_config(settings)
        assert any("allow_required" in b for b in dec.blockers)

    def test_allow_blocking_reported_as_blocker(self):
        settings = PaperclipShadowRuntimeSettings(enabled=True, mode="SHADOW_VALIDATE", allow_blocking=True)
        dec = resolve_shadow_runtime_gate_config(settings)
        assert any("allow_blocking" in b for b in dec.blockers)

    def test_no_cp7_code_path_enables_production_required(self):
        ctx = _build_fixture_context("cp7-noreq")
        for mode in ("DISABLED", "SHADOW_VALIDATE"):
            settings = PaperclipShadowRuntimeSettings(enabled=(mode == "SHADOW_VALIDATE"), mode=mode)
            dec = resolve_shadow_runtime_gate_config(settings, context=ctx)
            assert dec.production_required_enabled is False
            assert dec.required_mode_enabled is False

    def test_no_cp7_code_path_sets_blocking(self):
        ctx = _build_fixture_context("cp7-noblk")
        settings = PaperclipShadowRuntimeSettings(enabled=True, mode="SHADOW_VALIDATE")
        dec = resolve_shadow_runtime_gate_config(settings, context=ctx)
        assert dec.blocking_enabled is False


class TestBindingAndSecurity:
    def test_context_builder_does_not_invent_safe_runtime_flags(self):
        context = build_shadow_runtime_context()
        assert context["trading_mode"] is None
        assert context["LIVE_NOT_ALLOWED"] is None
        assert context["live_order_enabled"] is None
        assert context["allow_live_trading"] is None
        assert context["real_broker_order_path_called"] is None
        assert context["credentials_printed"] is None

        settings = PaperclipShadowRuntimeSettings(enabled=True, mode="SHADOW_VALIDATE")
        dec = resolve_shadow_runtime_gate_config(settings, context=context)
        assert dec.would_block is True
        assert dec.allowed_to_continue is True

    def test_candidate_expected_values_from_context_not_verdict(self):
        ctx = _build_fixture_context("cp7-bind-truth")
        ctx["candidate_record"]["candidate_id"] = "REAL-CANDIDATE"
        ctx["verdict_envelope"]["candidate_id"] = "FORGED-CANDIDATE"
        settings = PaperclipShadowRuntimeSettings(enabled=True, mode="SHADOW_VALIDATE")
        dec = resolve_shadow_runtime_gate_config(settings, context=ctx)
        assert dec.candidate_id == "REAL-CANDIDATE"
        assert "candidate_id_mismatch" in dec.blockers

    def test_wrong_symbol_reported_would_block(self):
        ctx = _build_fixture_context("cp7-bind-sym")
        ctx["candidate_record"]["symbol"] = "WRONG-SYM"
        settings = PaperclipShadowRuntimeSettings(enabled=True, mode="SHADOW_VALIDATE")
        dec = resolve_shadow_runtime_gate_config(settings, context=ctx)
        assert dec.would_block is True
        assert "symbol_mismatch" in dec.blockers

    def test_exception_path_does_not_block_runtime(self):
        settings = PaperclipShadowRuntimeSettings(enabled=True, mode="SHADOW_VALIDATE")
        dec = resolve_shadow_runtime_gate_config(settings, context={"malformed": "input"})
        assert dec.allowed_to_continue is True
        assert dec.runtime_authority_enabled is False

    def test_exception_path_does_not_claim_approval(self):
        settings = PaperclipShadowRuntimeSettings(enabled=True, mode="SHADOW_VALIDATE")
        dec = resolve_shadow_runtime_gate_config(settings, context={"broken": "data"})
        assert dec.would_block is True or dec.status == CP7_STATUS_WOULD_BLOCK


class TestOptionalHelper:
    def test_resolver_exception_never_suppresses_approve_call(self, monkeypatch):
        import app.paperclip_shadow_runtime_wiring as wiring

        calls = []

        def raise_from_resolver(*args, **kwargs):
            raise RuntimeError("observer failure")

        def fake_approve(candidate, *args, **kwargs):
            calls.append((candidate, kwargs))
            return "approved_without_shadow_gate"

        monkeypatch.setattr(wiring, "resolve_shadow_runtime_gate_config", raise_from_resolver)
        settings = PaperclipShadowRuntimeSettings(enabled=True, mode="SHADOW_VALIDATE")
        result, dec = wiring.call_agent_bridge_with_optional_shadow_gate(
            fake_approve, {"id": "C1"}, settings=settings, context={}
        )

        assert result == "approved_without_shadow_gate"
        assert calls == [({"id": "C1"}, {})]
        assert dec.status == CP7_STATUS_EXCEPTION
        assert dec.allowed_to_continue is True
        assert dec.should_pass_gate_config is False
        assert dec.runtime_authority_enabled is False

    def test_disabled_helper_preserves_call_shape(self):
        called_with: list = []

        def fake_approve(candidate, *args, **kwargs):
            called_with.append((candidate, args, kwargs))
            return "approved"

        result, dec = call_agent_bridge_with_optional_shadow_gate(
            fake_approve, {"id": "C1"}
        )
        assert result == "approved"
        assert dec.enabled is False
        assert len(called_with) == 1

    def test_shadow_helper_passes_gate_config(self):
        ctx = _build_fixture_context("cp7-helper-shadow")
        settings = PaperclipShadowRuntimeSettings(enabled=True, mode="SHADOW_VALIDATE")
        passed_gc: list = []

        def fake_approve(candidate, *args, **kwargs):
            passed_gc.append(kwargs.get("gate_config"))
            return "shadow_approved"

        result, dec = call_agent_bridge_with_optional_shadow_gate(
            fake_approve, {"id": ctx["candidate_record"]["candidate_id"]},
            settings=settings, context=ctx,
        )
        assert result == "shadow_approved"
        assert dec.should_pass_gate_config is True
        assert len(passed_gc) == 1
        assert passed_gc[0] is not None
        assert passed_gc[0].mode == GateMode.SHADOW_VALIDATE

    def test_shadow_helper_never_passes_required_config(self):
        ctx = _build_fixture_context("cp7-helper-noreq")
        settings = PaperclipShadowRuntimeSettings(enabled=True, mode="SHADOW_VALIDATE")
        passed_gc: list = []

        def fake_approve(candidate, *args, **kwargs):
            passed_gc.append(kwargs.get("gate_config"))
            return "ok"

        result, dec = call_agent_bridge_with_optional_shadow_gate(
            fake_approve, {"id": ctx["candidate_record"]["candidate_id"]},
            settings=settings, context=ctx,
        )
        if passed_gc[0] is not None:
            assert passed_gc[0].mode != GateMode.REQUIRED

    def test_shadow_helper_never_suppresses_approve_call(self):
        ctx = _build_fixture_context("cp7-helper-call")
        settings = PaperclipShadowRuntimeSettings(enabled=True, mode="SHADOW_VALIDATE")
        call_count = [0]

        def fake_approve(candidate, *args, **kwargs):
            call_count[0] += 1
            return "ok"

        result, dec = call_agent_bridge_with_optional_shadow_gate(
            fake_approve, {"id": "C1"},
            settings=settings, context=ctx,
        )
        assert call_count[0] == 1


class TestDecisionToDict:
    def test_to_dict_includes_key_fields(self):
        dec = ShadowRuntimeWiringDecision.disabled_default()
        d = dec.to_dict()
        assert d["enabled"] is False
        assert d["mode"] == "DISABLED"
        assert d["runtime_authority_enabled"] is False
        assert d["production_required_enabled"] is False
        assert d["blocking_enabled"] is False
        assert d["required_mode_enabled"] is False
        assert d["policy_version"] == CP7_POLICY_VERSION

    def test_to_dict_never_shows_authority_true(self):
        dec = resolve_shadow_runtime_gate_config()
        d = dec.to_dict()
        assert d["runtime_authority_enabled"] is False
        assert d["production_required_enabled"] is False
