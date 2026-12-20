from __future__ import annotations

import json
from pathlib import Path

from app.paperclip_order_dry_run_bridge_policy import (
    PaperclipOrderDryRunBridgePolicy,
    OrderDryRunBridgeMode,
    OrderDryRunBridgeStatus,
    DANGEROUS_FLAGS,
)
from app.paperclip_order_dry_run_bridge_context import (
    PaperclipOrderDryRunBridgeContext,
    build_bridge_context,
)
from app.paperclip_order_dry_run_bridge_audit import (
    PaperclipOrderDryRunBridgeAudit,
    build_bridge_audit,
    run_bridge_hook,
    sanitize_bridge_artifact,
    read_latest_bridge_context,
    read_latest_bridge_audit,
    read_latest_bridge_package,
)


def _ready_envelope(**kw):
    base = {
        "status": "DRY_RUN_ENVELOPE_READY_FOR_CP15_DESIGN_ONLY",
        "mode": "DRY_RUN_ENVELOPE_ONLY",
        "envelope_id": "env-int-001",
        "symbol": "TCS",
        "final30_symbols": ["TCS", "RELIANCE", "HDFCBANK"],
        "side": "BUY",
        "timeframe": "5m",
        "market": "NSE_EQUITY",
        "product_scope": "INTRADAY_PAPER_ONLY",
        "session_id": "session-int-001",
        "final30_hash": "f30hash001",
        "fact_packet_hash": "f30hash001",
        "signed_verdict_id": "sv-int-001",
        "signed_verdict_hash": "sv-hash-int-001",
        "cp13_veto_id": "cp13-veto-int-001",
        "cp13_veto_hash": "f30hash001",
        "cp12_recommendation_id": "cp12-rec-int-001",
        "cp12_recommendation_hash": "f30hash001",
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


def _run_ready(policy, envelope, project_root=None):
    contract = {"contract_id": "cp14-contract-int", "scope": "PAPER_ORDER_DRY_RUN_ENVELOPE_ONLY"}
    package = {"envelope": envelope, "contract": contract, "settings": {"mode": "DRY_RUN_ENVELOPE_ONLY"}}
    return run_bridge_hook(
        policy=policy, envelope=envelope, contract=contract, package=package,
        project_root=project_root,
    )


class TestIntegrationFullLifecycle:
    def test_active_hook_requires_bound_contract_and_package(self):
        p = PaperclipOrderDryRunBridgePolicy(enabled=True, mode="AUDIT_ONLY")
        env = _ready_envelope()
        missing = run_bridge_hook(policy=p, envelope=env)
        assert missing["context"]["status"] == "AUDIT_SKIPPED_INSUFFICIENT_PRECONDITIONS"
        contract = {"contract_id": "cp14-contract-int", "scope": "PAPER_ORDER_DRY_RUN_ENVELOPE_ONLY"}
        mismatched = run_bridge_hook(
            policy=p, envelope=env, contract=contract,
            package={"envelope": {}, "contract": contract},
        )
        assert mismatched["context"]["status"] == "AUDIT_SKIPPED_INVALID_ENVELOPE"

    def test_full_policy_context_audit_flow(self):
        p = PaperclipOrderDryRunBridgePolicy(enabled=True, mode="AUDIT_ONLY")
        env = _ready_envelope()
        result = _run_ready(p, env)
        assert result["policy"]["enabled"] is True
        assert result["policy"]["mode"] == "AUDIT_ONLY"
        assert result["context"]["status"] == "AUDIT_ATTACHED_DRY_RUN_CONTEXT_ONLY"
        assert result["audit"]["outcome"] == "AUDIT_ATTACHED_DRY_RUN_CONTEXT_ONLY"
        assert result["context"]["allowed_to_continue"] is True
        assert result["audit"]["allowed_to_continue"] is True

    def test_disabled_lifecycle(self):
        p = PaperclipOrderDryRunBridgePolicy()
        env = _ready_envelope()
        result = _run_ready(p, env)
        assert result["context"]["status"] == "DISABLED_NOOP"
        assert result["audit"]["outcome"] == "DISABLED_NOOP"

    def test_missing_envelope_lifecycle(self):
        p = PaperclipOrderDryRunBridgePolicy(enabled=True, mode="AUDIT_ONLY")
        result = run_bridge_hook(policy=p, envelope=None)
        assert "SKIPPED" in result["context"]["status"]
        assert "SKIPPED" in result["audit"]["outcome"]
        assert result["context"]["allowed_to_continue"] is True

    def test_safety_injection_lifecycle(self):
        p = PaperclipOrderDryRunBridgePolicy(enabled=True, mode="AUDIT_ONLY")
        env = _ready_envelope(broker_payload_created=True)
        result = _run_ready(p, env)
        assert result["context"]["status"] == "AUDIT_SKIPPED_SAFETY"
        assert "unsafe_flag" in str(result["context"]["blocker_codes"])

    def test_binding_missing_lifecycle(self):
        p = PaperclipOrderDryRunBridgePolicy(enabled=True, mode="AUDIT_ONLY")
        env = _ready_envelope(cp13_veto_id="")
        result = run_bridge_hook(policy=p, envelope=env)
        assert "INSUFFICIENT_PRECONDITIONS" in result["context"]["status"]

    def test_clean_envelope_all_bindings_present(self):
        p = PaperclipOrderDryRunBridgePolicy(enabled=True, mode="AUDIT_ONLY")
        ctx = build_bridge_context(p, envelope=_ready_envelope())
        assert ctx.status == "AUDIT_ATTACHED_DRY_RUN_CONTEXT_ONLY"
        assert ctx.cp14_envelope_id == "env-int-001"
        assert ctx.symbol == "TCS"
        assert ctx.cp13_veto_id == "cp13-veto-int-001"
        assert ctx.cp12_recommendation_id == "cp12-rec-int-001"

    def test_artifact_consistency(self, tmpdir):
        root = Path(tmpdir)
        p = PaperclipOrderDryRunBridgePolicy(enabled=True, mode="AUDIT_ONLY")
        env = _ready_envelope()
        result = _run_ready(p, env, project_root=root)
        ctx_file = read_latest_bridge_context(project_root=root)
        audit_file = read_latest_bridge_audit(project_root=root)
        pkg_file = read_latest_bridge_package(project_root=root)
        assert ctx_file is not None
        assert audit_file is not None
        assert pkg_file is not None
        assert ctx_file["status"] == "AUDIT_ATTACHED_DRY_RUN_CONTEXT_ONLY"
        assert ctx_file["context_id"] == result["context"]["context_id"]
        assert audit_file["audit_id"] == result["audit"]["audit_id"]
        assert pkg_file["context"]["context_id"] == ctx_file["context_id"]
        assert pkg_file["audit"]["audit_id"] == audit_file["audit_id"]

    def test_validation_summary_present(self):
        p = PaperclipOrderDryRunBridgePolicy(enabled=True, mode="AUDIT_ONLY")
        ctx = build_bridge_context(p, envelope=_ready_envelope())
        assert ctx.validation_summary is not None
        assert ctx.validation_summary.get("cp14_status_valid") is True
        assert ctx.validation_summary.get("bindings_valid") is True
        assert ctx.validation_summary.get("no_dangerous_flags") is True

    def test_dangerous_flags_stay_false_across_all_layers(self):
        p = PaperclipOrderDryRunBridgePolicy(enabled=True, mode="AUDIT_ONLY")
        result = run_bridge_hook(policy=p, envelope=_ready_envelope())
        for section in ("policy", "context", "audit"):
            for flag in DANGEROUS_FLAGS:
                assert result[section].get(flag, False) is False, f"{flag} in {section}"

    def test_next_step_attached(self):
        p = PaperclipOrderDryRunBridgePolicy(enabled=True, mode="AUDIT_ONLY")
        ctx = build_bridge_context(p, envelope=_ready_envelope())
        assert ctx.next_step == "REQUEST_CP16_TEST_ONLY_PAPER_EXECUTION_ADAPTER_DESIGN"

    def test_next_step_disabled(self):
        p = PaperclipOrderDryRunBridgePolicy()
        ctx = build_bridge_context(p)
        assert ctx.next_step == "KEEP_OBSERVING"

    def test_policy_hash_in_audit(self):
        p = PaperclipOrderDryRunBridgePolicy(enabled=True, mode="AUDIT_ONLY")
        env = _ready_envelope()
        ctx = build_bridge_context(p, envelope=env)
        audit = build_bridge_audit(p, ctx, envelope=env)
        assert audit.policy_hash != ""
        assert audit.bridge_context_hash != ""
        assert audit.cp14_envelope_hash != ""

    def test_nonce_not_in_artifacts(self):
        data = {"raw_nonce": "abc123", "nonce": "def456", "safe": "keep"}
        sanitized = sanitize_bridge_artifact(data)
        assert "raw_nonce" not in sanitized
        assert "nonce" not in sanitized
        assert sanitized["safe"] == "keep"
