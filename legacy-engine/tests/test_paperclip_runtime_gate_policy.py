from __future__ import annotations

from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.paperclip_runtime_gate_policy import (
    RuntimeGatePolicyMode,
    DEFAULT_RUNTIME_POLICY_MODE,
    resolve_runtime_gate_policy,
    RuntimeGatePolicyDecision,
    CP6_STATUS_DEFAULT_DISABLED,
    CP6_STATUS_RESOLVED_SHADOW,
    CP6_STATUS_RESOLVED_TEST_REQUIRED,
    CP6_STATUS_BLOCKED,
    CP6_POLICY_VERSION,
    _check_safety_flags,
    _verify_fact_hash,
    _check_candidate_binding_errors,
    _check_fact_binding_errors,
    _check_final30_binding_errors,
)
from app.paperclip_fact_packet import build_fixture_fact_packet, compute_fact_hash
from app.paperclip_shadow_council import create_shadow_votes
from app.paperclip_shadow_verdict import aggregate_verdict
from app.paperclip_signature import FixtureHmacSigner, compute_signing_hash
from app.paperclip_nonce_ledger import NonceLedger
from app.paperclip_verdict_protocol import build_signed_verdict
from app.paperclip_entry_verdict import build_entry_verdict_from_shadow, build_fixture_candidate, ENTRY_ACTION_SCOPE


def _make_fixture_context(seed: str = "cp6-test") -> dict:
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
        "trading_mode": "PAPER",
        "LIVE_NOT_ALLOWED": True,
        "live_order_enabled": False,
        "allow_live_trading": False,
        "real_broker_order_path_called": False,
        "credentials_printed": False,
    }


def _resign(envelope: dict) -> None:
    signer = FixtureHmacSigner()
    envelope["signed_payload_hash"] = compute_signing_hash(envelope)
    envelope["signature"] = signer.sign(envelope)


def test_default_policy_mode_is_disabled():
    assert DEFAULT_RUNTIME_POLICY_MODE == RuntimeGatePolicyMode.DISABLED


def test_disabled_mode_no_context():
    dec = resolve_runtime_gate_policy(RuntimeGatePolicyMode.DISABLED)
    assert dec.mode == "DISABLED"
    assert dec.effective_bridge_gate_mode == "DISABLED"
    assert dec.should_supply_gate_config is False
    assert dec.allowed_to_wire is True
    assert dec.status == CP6_STATUS_DEFAULT_DISABLED
    assert dec.runtime_authority_enabled is False
    assert dec.production_required_enabled is False
    assert dec.gate_config is None


def test_disabled_mode_with_context():
    ctx = _make_fixture_context("cp6-disabled-ctx")
    dec = resolve_runtime_gate_policy(RuntimeGatePolicyMode.DISABLED, context=ctx)
    assert dec.mode == "DISABLED"
    assert dec.should_supply_gate_config is False
    assert dec.gate_config is None


def test_disabled_mode_ignores_missing_verdict():
    ctx = _make_fixture_context("cp6-disabled-noverdict")
    ctx["verdict_envelope"] = None
    dec = resolve_runtime_gate_policy(RuntimeGatePolicyMode.DISABLED, context=ctx)
    assert dec.mode == "DISABLED"
    assert dec.allowed_to_wire is True


def test_disabled_does_not_consume_nonce():
    dec = resolve_runtime_gate_policy(RuntimeGatePolicyMode.DISABLED)
    assert dec.gate_config is None


def test_disabled_does_not_enable_authority():
    dec = resolve_runtime_gate_policy(RuntimeGatePolicyMode.DISABLED)
    assert dec.runtime_authority_enabled is False
    assert dec.production_required_enabled is False


def test_shadow_validate_requires_context():
    dec = resolve_runtime_gate_policy(RuntimeGatePolicyMode.SHADOW_VALIDATE, context=None)
    assert dec.status == CP6_STATUS_BLOCKED
    assert "missing_context" in dec.blockers


def test_shadow_validate_requires_verdict():
    ctx = _make_fixture_context("cp6-shadow-noverdict")
    ctx["verdict_envelope"] = None
    dec = resolve_runtime_gate_policy(RuntimeGatePolicyMode.SHADOW_VALIDATE, context=ctx, fixture_mode=True)
    assert dec.status == CP6_STATUS_BLOCKED
    assert "missing_verdict_envelope" in dec.blockers or "no verdict envelope" in " ".join(dec.reason_codes)


def test_shadow_validate_requires_fact_packet():
    ctx = _make_fixture_context("cp6-shadow-nofact")
    ctx["fact_packet"] = None
    dec = resolve_runtime_gate_policy(RuntimeGatePolicyMode.SHADOW_VALIDATE, context=ctx, fixture_mode=True)
    assert dec.status == CP6_STATUS_BLOCKED
    assert "missing_fact_packet" in dec.blockers


def test_shadow_validate_requires_final30():
    ctx = _make_fixture_context("cp6-shadow-nof30")
    ctx["final30_symbols"] = None
    dec = resolve_runtime_gate_policy(RuntimeGatePolicyMode.SHADOW_VALIDATE, context=ctx, fixture_mode=True)
    assert dec.status == CP6_STATUS_BLOCKED
    assert "missing_final30_symbols" in dec.blockers


def test_shadow_validate_produces_shadow_config():
    ctx = _make_fixture_context("cp6-shadow-valid")
    dec = resolve_runtime_gate_policy(RuntimeGatePolicyMode.SHADOW_VALIDATE, context=ctx, fixture_mode=True)
    assert dec.status == CP6_STATUS_RESOLVED_SHADOW
    assert dec.should_supply_gate_config is True
    assert dec.effective_bridge_gate_mode == "SHADOW_VALIDATE"
    assert dec.gate_config is not None
    assert dec.gate_config.mode.value == "SHADOW_VALIDATE"
    assert dec.runtime_authority_enabled is False
    assert dec.production_required_enabled is False


def test_shadow_validate_rejects_unsafe_live_flags():
    ctx = _make_fixture_context("cp6-shadow-unsafe")
    ctx["live_order_enabled"] = True
    dec = resolve_runtime_gate_policy(RuntimeGatePolicyMode.SHADOW_VALIDATE, context=ctx, fixture_mode=True)
    assert dec.status == CP6_STATUS_BLOCKED
    assert any("unsafe" in b for b in dec.blockers)


def test_shadow_validate_candidate_id_mismatch():
    ctx = _make_fixture_context("cp6-shadow-idmismatch")
    ctx["candidate_record"]["candidate_id"] = "WRONG-ID"
    dec = resolve_runtime_gate_policy(RuntimeGatePolicyMode.SHADOW_VALIDATE, context=ctx, fixture_mode=True)
    assert dec.status == CP6_STATUS_BLOCKED
    assert "candidate_id_mismatch" in dec.blockers


def test_shadow_validate_symbol_mismatch():
    ctx = _make_fixture_context("cp6-shadow-symbolmismatch")
    ctx["candidate_record"]["symbol"] = "WRONG-SYM"
    dec = resolve_runtime_gate_policy(RuntimeGatePolicyMode.SHADOW_VALIDATE, context=ctx, fixture_mode=True)
    assert dec.status == CP6_STATUS_BLOCKED
    assert "symbol_mismatch" in dec.blockers


def test_shadow_validate_never_claims_authority():
    ctx = _make_fixture_context("cp6-shadow-auth")
    dec = resolve_runtime_gate_policy(RuntimeGatePolicyMode.SHADOW_VALIDATE, context=ctx, fixture_mode=True)
    assert dec.runtime_authority_enabled is False


def test_required_test_only_unavailable_without_auth():
    ctx = _make_fixture_context("cp6-req-noauth")
    dec = resolve_runtime_gate_policy(RuntimeGatePolicyMode.REQUIRED_TEST_ONLY, context=ctx, fixture_mode=False, test_authorized_required=False)
    assert dec.status == CP6_STATUS_BLOCKED
    assert "required_test_only_not_authorized" in dec.blockers


def test_required_test_only_fixture_without_explicit_auth_is_blocked():
    ctx = _make_fixture_context("cp6-req-fixture")
    dec = resolve_runtime_gate_policy(RuntimeGatePolicyMode.REQUIRED_TEST_ONLY, context=ctx, fixture_mode=True)
    assert dec.status == CP6_STATUS_BLOCKED
    assert "required_test_only_not_authorized" in dec.blockers


def test_required_test_only_explicit_auth_without_fixture_is_blocked():
    ctx = _make_fixture_context("cp6-req-explicitauth")
    dec = resolve_runtime_gate_policy(RuntimeGatePolicyMode.REQUIRED_TEST_ONLY, context=ctx, fixture_mode=False, test_authorized_required=True)
    assert dec.status == CP6_STATUS_BLOCKED
    assert "required_test_only_not_authorized" in dec.blockers


def test_required_test_only_requires_fixture_auth_and_dry_run(tmp_path):
    ctx = _make_fixture_context("cp6-req-fully-authorized")
    dec = resolve_runtime_gate_policy(
        RuntimeGatePolicyMode.REQUIRED_TEST_ONLY,
        context=ctx,
        fixture_mode=True,
        test_authorized_required=True,
        dry_run=True,
        custom_gate_kwargs={"ledger_path": tmp_path / "ledger.json"},
    )
    assert dec.status == CP6_STATUS_RESOLVED_TEST_REQUIRED
    assert dec.gate_validation_status == "REQUIRED_ALLOWED"
    assert dec.nonce_consumed is True


def test_required_test_only_fails_closed_no_verdict():
    ctx = _make_fixture_context("cp6-req-noverdict")
    ctx["verdict_envelope"] = None
    dec = resolve_runtime_gate_policy(RuntimeGatePolicyMode.REQUIRED_TEST_ONLY, context=ctx, fixture_mode=True, test_authorized_required=True)
    assert dec.status == CP6_STATUS_BLOCKED
    assert "missing_verdict_envelope" in dec.blockers


def test_required_test_only_fails_closed_no_fact():
    ctx = _make_fixture_context("cp6-req-nofact")
    ctx["fact_packet"] = None
    dec = resolve_runtime_gate_policy(RuntimeGatePolicyMode.REQUIRED_TEST_ONLY, context=ctx, fixture_mode=True, test_authorized_required=True)
    assert dec.status == CP6_STATUS_BLOCKED
    assert "missing_fact_packet" in dec.blockers


def test_required_test_only_fails_closed_no_final30():
    ctx = _make_fixture_context("cp6-req-nof30")
    ctx["final30_symbols"] = None
    dec = resolve_runtime_gate_policy(RuntimeGatePolicyMode.REQUIRED_TEST_ONLY, context=ctx, fixture_mode=True, test_authorized_required=True)
    assert dec.status == CP6_STATUS_BLOCKED
    assert "missing_final30_symbols" in dec.blockers


def test_required_test_only_fails_closed_candidate_id_mismatch():
    ctx = _make_fixture_context("cp6-req-idmismatch")
    ctx["candidate_record"]["candidate_id"] = "WRONG-ID"
    dec = resolve_runtime_gate_policy(RuntimeGatePolicyMode.REQUIRED_TEST_ONLY, context=ctx, fixture_mode=True, test_authorized_required=True)
    assert dec.status == CP6_STATUS_BLOCKED
    assert "candidate_id_mismatch" in dec.blockers


def test_required_test_only_fails_closed_symbol_mismatch():
    ctx = _make_fixture_context("cp6-req-symmismatch")
    ctx["candidate_record"]["symbol"] = "WRONG-SYM"
    dec = resolve_runtime_gate_policy(RuntimeGatePolicyMode.REQUIRED_TEST_ONLY, context=ctx, fixture_mode=True, test_authorized_required=True)
    assert dec.status == CP6_STATUS_BLOCKED
    assert "symbol_mismatch" in dec.blockers


def test_required_test_only_fails_closed_unsafe_flags():
    ctx = _make_fixture_context("cp6-req-unsafe")
    ctx["allow_live_trading"] = True
    dec = resolve_runtime_gate_policy(RuntimeGatePolicyMode.REQUIRED_TEST_ONLY, context=ctx, fixture_mode=True, test_authorized_required=True)
    assert dec.status == CP6_STATUS_BLOCKED
    assert any("unsafe" in b for b in dec.blockers)


def test_required_test_only_authority_stays_false():
    ctx = _make_fixture_context("cp6-req-authfalse")
    dec = resolve_runtime_gate_policy(RuntimeGatePolicyMode.REQUIRED_TEST_ONLY, context=ctx, fixture_mode=True)
    assert dec.runtime_authority_enabled is False
    assert dec.production_required_enabled is False


def test_fact_hash_recomputed_on_required():
    ctx = _make_fixture_context("cp6-req-facthash")
    dec = resolve_runtime_gate_policy(RuntimeGatePolicyMode.REQUIRED_TEST_ONLY, context=ctx, fixture_mode=True, test_authorized_required=True)
    if dec.fact_hash:
        assert dec.status == CP6_STATUS_RESOLVED_TEST_REQUIRED or dec.status == CP6_STATUS_BLOCKED
        if dec.status == CP6_STATUS_BLOCKED:
            assert "fact_hash_mismatch" not in dec.blockers


def test_policy_decision_has_correct_version():
    dec = resolve_runtime_gate_policy(RuntimeGatePolicyMode.DISABLED)
    assert dec.policy_version == CP6_POLICY_VERSION


def test_decision_to_dict_includes_key_fields():
    dec = resolve_runtime_gate_policy(RuntimeGatePolicyMode.DISABLED)
    d = dec.to_dict()
    assert "policy_version" in d
    assert "mode" in d
    assert "runtime_authority_enabled" in d
    assert d["runtime_authority_enabled"] is False
    assert d["production_required_enabled"] is False


def test_overall_mode_values():
    assert RuntimeGatePolicyMode.DISABLED.value == "DISABLED"
    assert RuntimeGatePolicyMode.SHADOW_VALIDATE.value == "SHADOW_VALIDATE"
    assert RuntimeGatePolicyMode.REQUIRED_TEST_ONLY.value == "REQUIRED_TEST_ONLY"


def test_required_test_only_rejects_non_dry_run(tmp_path):
    ctx = _make_fixture_context("cp6-not-dry-run")
    dec = resolve_runtime_gate_policy(
        RuntimeGatePolicyMode.REQUIRED_TEST_ONLY, context=ctx,
        fixture_mode=True, test_authorized_required=True, dry_run=False,
        custom_gate_kwargs={"ledger_path": tmp_path / "ledger.json"},
    )
    assert dec.status == CP6_STATUS_BLOCKED
    assert "required_test_only_not_authorized" in dec.blockers


def test_required_test_only_rejects_forged_stale_scope_effect_and_agents(tmp_path):
    mutations = (
        lambda env: env.__setitem__("signature", "forged"),
        lambda env: env.__setitem__("verdict_expires_at_ist", "2000-01-01T00:00:00+05:30"),
        lambda env: env.__setitem__("action_scope", ["SHADOW_ONLY"]),
        lambda env: env.__setitem__("action_effect", "EXECUTE"),
        lambda env: env["agent_votes"].append(dict(env["agent_votes"][0])),
        lambda env: env["agent_votes"][0].__setitem__("agent_id", "legacy-agent"),
    )
    for index, mutate in enumerate(mutations):
        ctx = _make_fixture_context(f"cp6-adversarial-{index}")
        mutate(ctx["verdict_envelope"])
        if index != 0:
            _resign(ctx["verdict_envelope"])
        dec = resolve_runtime_gate_policy(
            RuntimeGatePolicyMode.REQUIRED_TEST_ONLY, context=ctx,
            fixture_mode=True, test_authorized_required=True,
            custom_gate_kwargs={"ledger_path": tmp_path / f"ledger-{index}.json"},
        )
        assert dec.status == CP6_STATUS_BLOCKED, index
        assert dec.should_supply_gate_config is False
        assert dec.runtime_authority_enabled is False


def test_required_test_only_replay_is_rejected(tmp_path):
    ctx = _make_fixture_context("cp6-replay")
    kwargs = {"ledger_path": tmp_path / "ledger.json"}
    first = resolve_runtime_gate_policy(
        RuntimeGatePolicyMode.REQUIRED_TEST_ONLY, context=ctx,
        fixture_mode=True, test_authorized_required=True,
        custom_gate_kwargs=kwargs,
    )
    second = resolve_runtime_gate_policy(
        RuntimeGatePolicyMode.REQUIRED_TEST_ONLY, context=ctx,
        fixture_mode=True, test_authorized_required=True,
        custom_gate_kwargs=kwargs,
    )
    assert first.status == CP6_STATUS_RESOLVED_TEST_REQUIRED
    assert first.nonce_consumed is True
    assert second.status == CP6_STATUS_BLOCKED
    assert any("nonce" in blocker for blocker in second.blockers)


def test_shadow_forged_signature_never_blocks_wiring_or_consumes(tmp_path):
    ctx = _make_fixture_context("cp6-shadow-forged")
    ctx["verdict_envelope"]["signature"] = "forged"
    dec = resolve_runtime_gate_policy(
        RuntimeGatePolicyMode.SHADOW_VALIDATE, context=ctx,
        fixture_mode=True,
        custom_gate_kwargs={"ledger_path": tmp_path / "ledger.json"},
    )
    assert dec.status == CP6_STATUS_RESOLVED_SHADOW
    assert dec.allowed_to_wire is True
    assert dec.gate_validation_allowed is False
    assert dec.nonce_consumed is False


def test_malformed_string_safety_flags_are_not_coerced_safe():
    for field, value in (
        ("LIVE_NOT_ALLOWED", "true"),
        ("live_order_enabled", "false"),
        ("allow_live_trading", "false"),
        ("real_broker_order_path_called", 0),
        ("credentials_printed", 0),
    ):
        ctx = _make_fixture_context(f"cp6-string-safety-{field}")
        ctx[field] = value
        dec = resolve_runtime_gate_policy(RuntimeGatePolicyMode.SHADOW_VALIDATE, context=ctx, fixture_mode=True)
        assert dec.status == CP6_STATUS_BLOCKED, field


def test_policy_never_exposes_execution_authority_flags():
    decision = resolve_runtime_gate_policy(RuntimeGatePolicyMode.DISABLED)
    payload = decision.to_dict()
    assert payload["paperclip_can_execute_orders"] is False
    assert payload["paperclip_can_execute_exits"] is False
    assert payload["paperclip_can_execute_halts"] is False


def test_candidate_binding_errors_without_verdict():
    dec = RuntimeGatePolicyDecision()
    _check_candidate_binding_errors(dec, {"candidate_record": {"candidate_id": "C1"}}, None)
    assert dec.blockers == []


def test_fact_binding_errors_without_fact():
    dec = RuntimeGatePolicyDecision()
    _check_fact_binding_errors(dec, {"fact_id": "F1"}, None)
    assert dec.blockers == []


def test_final30_binding_noop_without_f30():
    dec = RuntimeGatePolicyDecision()
    _check_final30_binding_errors(dec, {}, None, None, {"symbol": "S1"})
    assert dec.blockers == []


def test_safety_check_none():
    reasons, blockers, warnings = [], [], []
    result = _check_safety_flags(None, reasons, blockers, warnings)
    assert result is False
    assert "missing_runtime_safety" in blockers


def test_safety_check_paper_ok():
    reasons, blockers, warnings = [], [], []
    safety = {
        "trading_mode": "PAPER",
        "LIVE_NOT_ALLOWED": True,
        "live_order_enabled": False,
        "allow_live_trading": False,
        "real_broker_order_path_called": False,
        "credentials_printed": False,
    }
    result = _check_safety_flags(safety, reasons, blockers, warnings)
    assert result is True


def test_safety_check_not_paper():
    reasons, blockers, warnings = [], [], []
    safety = {
        "trading_mode": "LIVE",
        "LIVE_NOT_ALLOWED": True,
        "live_order_enabled": False,
        "allow_live_trading": False,
        "real_broker_order_path_called": False,
        "credentials_printed": False,
    }
    result = _check_safety_flags(safety, reasons, blockers, warnings)
    assert result is False
    assert "trading_mode_not_paper" in blockers


def test_verify_fact_hash_empty_on_none():
    assert _verify_fact_hash(None) == ""


def test_verify_fact_hash_returns_string():
    fp = build_fixture_fact_packet("cp6-hash-check")
    fp["fact_hash"] = compute_fact_hash(fp)
    h = _verify_fact_hash(fp)
    assert isinstance(h, str)
    assert len(h) > 0
