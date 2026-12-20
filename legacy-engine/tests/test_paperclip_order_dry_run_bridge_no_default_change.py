from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from app import agent_bridge

from app.paperclip_order_dry_run_bridge_policy import (
    PaperclipOrderDryRunBridgePolicy,
    OrderDryRunBridgeMode,
    CP15_AGENT_BRIDGE_DRY_RUN_HOOK_VERSION,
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


class TestDefaultBehaviorUnchanged:
    def test_agent_bridge_logs_only_valid_attached_context(self, monkeypatch):
        records = []
        monkeypatch.setattr(agent_bridge, "_log", lambda event, payload: records.append((event, payload)))
        agent_bridge._dry_run_bridge_context_log({
            "status": "AUDIT_SKIPPED_SAFETY", "mode": "AUDIT_ONLY",
            "audit_only": True, "allowed_to_continue": True,
        })
        assert records == []
        agent_bridge._dry_run_bridge_context_log({
            "status": "AUDIT_ATTACHED_DRY_RUN_CONTEXT_ONLY", "mode": "AUDIT_ONLY",
            "audit_only": True, "allowed_to_continue": True,
            "context_id": "ctx-1",
        })
        assert records[0][1]["audit_only"] is True
        assert records[0][1]["allowed_to_continue"] is True

    def test_agent_bridge_audit_write_failure_cannot_change_behavior(self, monkeypatch):
        def fail_log(*_args, **_kwargs):
            raise OSError("audit unavailable")

        monkeypatch.setattr(agent_bridge, "_log", fail_log)
        agent_bridge._dry_run_bridge_context_log({
            "status": "AUDIT_ATTACHED_DRY_RUN_CONTEXT_ONLY", "mode": "AUDIT_ONLY",
            "audit_only": True, "allowed_to_continue": True,
        })
    def test_no_config_same_as_no_policy(self):
        result_none = run_bridge_hook(policy=None)
        result_disabled = run_bridge_hook(policy=PaperclipOrderDryRunBridgePolicy())
        assert result_none["context"]["status"] == "DISABLED_NOOP"
        assert result_disabled["context"]["status"] == "DISABLED_NOOP"
        assert result_none["context"]["mode"] == "DISABLED"
        assert result_disabled["context"]["mode"] == "DISABLED"

    def test_disabled_config_same_as_no_config(self):
        result_none = run_bridge_hook(policy=None)
        result_disabled = run_bridge_hook(policy=PaperclipOrderDryRunBridgePolicy())
        ctx_none = result_none["context"]
        ctx_disabled = result_disabled["context"]
        assert ctx_none["status"] == ctx_disabled["status"]
        assert ctx_none["mode"] == ctx_disabled["mode"]
        assert ctx_none["allowed_to_continue"] == ctx_disabled["allowed_to_continue"]
        assert ctx_none["audit_only"] == ctx_disabled["audit_only"]

    def test_disabled_no_extra_fields(self):
        result = run_bridge_hook(policy=PaperclipOrderDryRunBridgePolicy())
        ctx = result["context"]
        assert "cp14_envelope_id" not in ctx or ctx["cp14_envelope_id"] == ""
        assert "cp14_envelope_hash" not in ctx or ctx["cp14_envelope_hash"] == ""

    def test_disabled_not_audit_attached(self):
        result = run_bridge_hook(policy=PaperclipOrderDryRunBridgePolicy())
        ctx = result["context"]
        assert ctx["status"] != "AUDIT_ATTACHED_DRY_RUN_CONTEXT_ONLY"

    def test_disabled_audit_same_as_no_config(self):
        r1 = run_bridge_hook(policy=None)
        r2 = run_bridge_hook(policy=PaperclipOrderDryRunBridgePolicy())
        assert r1["audit"]["outcome"] == r2["audit"]["outcome"]
        assert r1["audit"]["audit_only"] == r2["audit"]["audit_only"]
        assert r1["audit"]["allowed_to_continue"] == r2["audit"]["allowed_to_continue"]

    def test_disabled_no_new_authority_claims(self):
        result = run_bridge_hook(policy=PaperclipOrderDryRunBridgePolicy())
        for section in ("policy", "context", "audit"):
            for flag in DANGEROUS_FLAGS:
                assert result[section].get(flag, False) is False, f"{flag} in {section} should be False"

    def test_no_cp15_fields_when_disabled(self):
        p = PaperclipOrderDryRunBridgePolicy()
        result = run_bridge_hook(policy=p, envelope=_ready_envelope())
        ctx = result["context"]
        assert ctx["cp14_envelope_id"] == ""
        assert ctx["status"] == "DISABLED_NOOP"

    def test_same_approval_semantics(self):
        p_none = run_bridge_hook(policy=None)
        p_def = run_bridge_hook(policy=PaperclipOrderDryRunBridgePolicy())
        assert p_none["context"]["allowed_to_continue"] is True
        assert p_def["context"]["allowed_to_continue"] is True

    def test_same_audit_only_flag(self):
        p_none = run_bridge_hook(policy=None)
        p_def = run_bridge_hook(policy=PaperclipOrderDryRunBridgePolicy())
        assert p_none["audit"]["audit_only"] is True
        assert p_def["audit"]["audit_only"] is True

    def test_disabled_does_not_set_envelope_hash(self):
        p = PaperclipOrderDryRunBridgePolicy()
        result = run_bridge_hook(policy=p, envelope=_ready_envelope())
        assert result["audit"]["cp14_envelope_hash"] == ""

    def test_no_behavior_flag_set_when_disabled(self):
        p = PaperclipOrderDryRunBridgePolicy()
        result = run_bridge_hook(policy=p)
        assert result["audit"]["agent_bridge_default_behavior_changed"] is False

    def test_policy_to_dict_version_consistent(self):
        p = PaperclipOrderDryRunBridgePolicy()
        d = p.to_dict()
        assert d["version"] == CP15_AGENT_BRIDGE_DRY_RUN_HOOK_VERSION
        assert d["audit_only"] is True
        assert d["allowed_to_continue_always"] is True
