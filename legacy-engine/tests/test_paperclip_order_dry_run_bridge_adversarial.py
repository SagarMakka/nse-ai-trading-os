from __future__ import annotations

from app.paperclip_order_dry_run_bridge_policy import (
    PaperclipOrderDryRunBridgePolicy,
    OrderDryRunBridgeMode,
    OrderDryRunBridgeStatus,
    DANGEROUS_FLAGS,
)
from app.paperclip_order_dry_run_bridge_context import (
    PaperclipOrderDryRunBridgeContext,
    build_bridge_context,
    _find_dangerous,
    _find_forbidden_structures,
)
from app.paperclip_order_dry_run_bridge_audit import (
    PaperclipOrderDryRunBridgeAudit,
    build_bridge_audit,
    run_bridge_hook,
    sanitize_bridge_artifact,
    FORCED_FALSE_FLAGS,
)


def _ready_envelope(**kw):
    base = {
        "status": "DRY_RUN_ENVELOPE_READY_FOR_CP15_DESIGN_ONLY",
        "mode": "DRY_RUN_ENVELOPE_ONLY",
        "envelope_id": "env-test-001",
        "symbol": "RELIANCE",
        "final30_symbols": ["RELIANCE", "TCS", "HDFCBANK"],
        "side": "BUY",
        "timeframe": "5m",
        "market": "NSE_EQUITY",
        "product_scope": "INTRADAY_PAPER_ONLY",
        "session_id": "session-test-001",
        "final30_hash": "abc123def456",
        "fact_packet_hash": "abc123def456",
        "signed_verdict_id": "verdict-test-001",
        "signed_verdict_hash": "verdict-hash-001",
        "cp13_veto_id": "cp13-veto-test-001",
        "cp13_veto_hash": "abc123def456",
        "cp12_recommendation_id": "cp12-rec-test-001",
        "cp12_recommendation_hash": "abc123def456",
        "non_executing": True,
        "non_submittable": True,
        "dry_run_envelope_only": True,
        "broker_payload_forbidden": True,
        "order_ticket_forbidden": True,
        "accepted_for_cp15_design_only": True,
        "cp13_status": "ACCEPTED_FOR_CP14_DRY_RUN_ENVELOPE_ONLY",
        "runtime_authority_enabled": False,
    }
    base.update(kw)
    return base


class TestAdversarialNoConfig:
    def test_no_config_preserves_default_behavior(self):
        result = run_bridge_hook(policy=None)
        assert result["context"]["status"] == "DISABLED_NOOP"
        assert result["policy"]["enabled"] is False
        assert result["policy"]["mode"] == "DISABLED"

    def test_disabled_config_same_as_none(self):
        r1 = run_bridge_hook(policy=None)
        r2 = run_bridge_hook(policy=PaperclipOrderDryRunBridgePolicy())
        assert r1["context"]["status"] == r2["context"]["status"]
        assert r1["context"]["mode"] == r2["context"]["mode"]

    def test_disabled_config_with_envelope_still_disabled(self):
        p = PaperclipOrderDryRunBridgePolicy()
        result = run_bridge_hook(policy=p, envelope=_ready_envelope())
        assert result["context"]["status"] == "DISABLED_NOOP"


class TestAdversarialMissingEvidence:
    def test_none_envelope(self):
        p = PaperclipOrderDryRunBridgePolicy(enabled=True, mode="AUDIT_ONLY")
        ctx = build_bridge_context(p, envelope=None)
        assert ctx.status == OrderDryRunBridgeStatus.AUDIT_SKIPPED_INSUFFICIENT_PRECONDITIONS.value
        assert ctx.allowed_to_continue is True

    def test_empty_dict_envelope(self):
        p = PaperclipOrderDryRunBridgePolicy(enabled=True, mode="AUDIT_ONLY")
        ctx = build_bridge_context(p, envelope={})
        assert ctx.status == OrderDryRunBridgeStatus.AUDIT_SKIPPED_CP14_NOT_READY.value
        assert ctx.allowed_to_continue is True

    def test_malformed_envelope_string(self):
        p = PaperclipOrderDryRunBridgePolicy(enabled=True, mode="AUDIT_ONLY")
        ctx = build_bridge_context(p, envelope="bad_string")
        assert ctx.status == OrderDryRunBridgeStatus.AUDIT_SKIPPED_INVALID_ENVELOPE.value
        assert ctx.allowed_to_continue is True

    def test_cp14_not_ready_status(self):
        p = PaperclipOrderDryRunBridgePolicy(enabled=True, mode="AUDIT_ONLY")
        ctx = build_bridge_context(p, envelope=_ready_envelope(status="BLOCKED_BY_SAFETY"))
        assert ctx.status == OrderDryRunBridgeStatus.AUDIT_SKIPPED_CP14_NOT_READY.value
        assert ctx.allowed_to_continue is True

    def test_missing_cp13_veto_binding(self):
        p = PaperclipOrderDryRunBridgePolicy(enabled=True, mode="AUDIT_ONLY")
        ctx = build_bridge_context(p, envelope=_ready_envelope(cp13_veto_id=""))
        assert ctx.status != OrderDryRunBridgeStatus.AUDIT_ATTACHED_DRY_RUN_CONTEXT_ONLY.value
        assert ctx.allowed_to_continue is True

    def test_missing_cp12_binding(self):
        p = PaperclipOrderDryRunBridgePolicy(enabled=True, mode="AUDIT_ONLY")
        ctx = build_bridge_context(p, envelope=_ready_envelope(cp12_recommendation_id=""))
        assert ctx.status != OrderDryRunBridgeStatus.AUDIT_ATTACHED_DRY_RUN_CONTEXT_ONLY.value
        assert ctx.allowed_to_continue is True


class TestAdversarialDangerousFlags:
    def test_all_true_dangerous_flags_block(self):
        p = PaperclipOrderDryRunBridgePolicy(enabled=True, mode="AUDIT_ONLY")
        env = _ready_envelope(**{flag: True for flag in DANGEROUS_FLAGS})
        ctx = build_bridge_context(p, envelope=env)
        assert ctx.status == OrderDryRunBridgeStatus.AUDIT_SKIPPED_SAFETY.value
        assert ctx.allowed_to_continue is True

    def test_broker_payload_injection(self):
        p = PaperclipOrderDryRunBridgePolicy(enabled=True, mode="AUDIT_ONLY")
        env = _ready_envelope(broker_payload_created=True)
        ctx = build_bridge_context(p, envelope=env)
        assert ctx.status == OrderDryRunBridgeStatus.AUDIT_SKIPPED_SAFETY.value
        assert ctx.allowed_to_continue is True

    def test_order_ticket_injection(self):
        p = PaperclipOrderDryRunBridgePolicy(enabled=True, mode="AUDIT_ONLY")
        env = _ready_envelope(order_ticket_created=True)
        ctx = build_bridge_context(p, envelope=env)
        assert ctx.status == OrderDryRunBridgeStatus.AUDIT_SKIPPED_SAFETY.value

    def test_raw_order_structures_and_nested_list_block(self):
        p = PaperclipOrderDryRunBridgePolicy(enabled=True, mode="AUDIT_ONLY")
        env = _ready_envelope(nested=[{"broker_payload": {}}, {"order_type": "MARKET"}])
        ctx = build_bridge_context(p, envelope=env)
        assert ctx.status == OrderDryRunBridgeStatus.AUDIT_SKIPPED_SAFETY.value
        assert _find_forbidden_structures(env) == {"broker_payload", "order_type"}

    def test_executable_quantity_injection(self):
        p = PaperclipOrderDryRunBridgePolicy(enabled=True, mode="AUDIT_ONLY")
        env = _ready_envelope(executable_quantity_present=True)
        ctx = build_bridge_context(p, envelope=env)
        assert ctx.status == OrderDryRunBridgeStatus.AUDIT_SKIPPED_SAFETY.value

    def test_executable_price_injection(self):
        p = PaperclipOrderDryRunBridgePolicy(enabled=True, mode="AUDIT_ONLY")
        env = _ready_envelope(executable_price_present=True)
        ctx = build_bridge_context(p, envelope=env)
        assert ctx.status == OrderDryRunBridgeStatus.AUDIT_SKIPPED_SAFETY.value

    def test_order_type_injection(self):
        p = PaperclipOrderDryRunBridgePolicy(enabled=True, mode="AUDIT_ONLY")
        env = _ready_envelope(order_type_present=True)
        ctx = build_bridge_context(p, envelope=env)
        assert ctx.status == OrderDryRunBridgeStatus.AUDIT_SKIPPED_SAFETY.value

    def test_paper_broker_call_injection(self):
        p = PaperclipOrderDryRunBridgePolicy(enabled=True, mode="AUDIT_ONLY")
        env = _ready_envelope(paper_broker_called=True)
        ctx = build_bridge_context(p, envelope=env)
        assert ctx.status == OrderDryRunBridgeStatus.AUDIT_SKIPPED_SAFETY.value

    def test_runtime_config_mutation_injection(self):
        p = PaperclipOrderDryRunBridgePolicy(enabled=True, mode="AUDIT_ONLY")
        env = _ready_envelope(runtime_config_mutated=True)
        ctx = build_bridge_context(p, envelope=env)
        assert ctx.status == OrderDryRunBridgeStatus.AUDIT_SKIPPED_SAFETY.value

    def test_session_loop_wiring_injection(self):
        p = PaperclipOrderDryRunBridgePolicy(enabled=True, mode="AUDIT_ONLY")
        env = _ready_envelope(session_loop_wired=True)
        ctx = build_bridge_context(p, envelope=env)
        assert ctx.status == OrderDryRunBridgeStatus.AUDIT_SKIPPED_SAFETY.value

    def test_exit_authority_injection(self):
        p = PaperclipOrderDryRunBridgePolicy(enabled=True, mode="AUDIT_ONLY")
        env = _ready_envelope(exit_authority_enabled=True)
        ctx = build_bridge_context(p, envelope=env)
        assert ctx.status == OrderDryRunBridgeStatus.AUDIT_SKIPPED_SAFETY.value

    def test_halt_authority_injection(self):
        p = PaperclipOrderDryRunBridgePolicy(enabled=True, mode="AUDIT_ONLY")
        env = _ready_envelope(halt_authority_enabled=True)
        ctx = build_bridge_context(p, envelope=env)
        assert ctx.status == OrderDryRunBridgeStatus.AUDIT_SKIPPED_SAFETY.value

    def test_all_paths_allowed_to_continue(self):
        p = PaperclipOrderDryRunBridgePolicy(enabled=True, mode="AUDIT_ONLY")
        for env in [
            None,
            "bad_string",
            {},
            _ready_envelope(status="BAD"),
            _ready_envelope(runtime_authority_enabled=True),
            _ready_envelope(**{flag: True for flag in DANGEROUS_FLAGS}),
        ]:
            ctx = build_bridge_context(p, envelope=env)
            assert ctx.allowed_to_continue is True, f"allowed_to_continue for {type(env)}"


class TestAdversarialSanitizer:
    def test_forced_false_covers_dangerous_flags(self):
        for flag in DANGEROUS_FLAGS:
            assert flag in FORCED_FALSE_FLAGS, f"{flag} not in FORCED_FALSE_FLAGS"

    def test_deep_nested_sanitize(self):
        data = {
            "level1": {
                "level2": {
                    "level3": {
                        "runtime_authority_enabled": True,
                        "safe_stuff": "keep",
                    },
                    "broker_payload_created": True,
                }
            }
        }
        sanitized = sanitize_bridge_artifact(data)
        assert sanitized["level1"]["level2"]["level3"]["runtime_authority_enabled"] is False
        assert sanitized["level1"]["level2"]["broker_payload_created"] is False
        assert sanitized["level1"]["level2"]["level3"]["safe_stuff"] == "keep"

    def test_sensitive_key_removal(self):
        data = {"secret": "s3cr3t", "token": "abc", "safe": "keep"}
        sanitized = sanitize_bridge_artifact(data)
        assert "secret" not in sanitized
        assert "token" not in sanitized
        assert sanitized["safe"] == "keep"

    def test_sensitive_value_redaction(self):
        data = {"note": "my secret token is abc123"}
        sanitized = sanitize_bridge_artifact(data)
        assert sanitized["note"] == "[REDACTED]"

    def test_non_dict_iterable(self):
        data = [{"runtime_authority_enabled": True}]
        sanitized = sanitize_bridge_artifact(data)
        assert sanitized[0]["runtime_authority_enabled"] is False

    def test_forbidden_order_structures_are_removed(self):
        data = {"nested": {
            "broker_payload": {}, "order_ticket": {}, "order_type": "MARKET",
            "executable_quantity": 1, "executable_price": 100,
            "paper_broker_config": {}, "submit_order": True, "broker_route": "paper",
        }, "broker_payload_created": True}
        sanitized = sanitize_bridge_artifact(data)
        assert sanitized["nested"] == {}
        assert sanitized["broker_payload_created"] is False


class TestAdversarialFindDangerous:
    def test_no_dangerous(self):
        env = _ready_envelope()
        found = _find_dangerous(env)
        assert len(found) == 0

    def test_one_dangerous(self):
        env = _ready_envelope(runtime_authority_enabled=True)
        found = _find_dangerous(env)
        assert "runtime_authority_enabled" in found

    def test_multiple_dangerous(self):
        env = _ready_envelope(
            runtime_authority_enabled=True,
            broker_payload_created=True,
            order_ticket_created=True,
        )
        found = _find_dangerous(env)
        assert "runtime_authority_enabled" in found
        assert "broker_payload_created" in found
        assert "order_ticket_created" in found

    def test_nested_dangerous(self):
        env = _ready_envelope(nested={"runtime_authority_enabled": True})
        found = _find_dangerous(env)
        assert "runtime_authority_enabled" in found
