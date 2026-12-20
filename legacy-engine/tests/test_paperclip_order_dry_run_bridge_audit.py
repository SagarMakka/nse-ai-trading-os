from __future__ import annotations

import json
import tempfile
from pathlib import Path

from app.paperclip_order_dry_run_bridge_policy import (
    PaperclipOrderDryRunBridgePolicy,
    OrderDryRunBridgeMode,
    DANGEROUS_FLAGS,
    CP15_AGENT_BRIDGE_DRY_RUN_HOOK_VERSION,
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
    FORCED_FALSE_FLAGS,
    read_latest_bridge_context,
    read_latest_bridge_audit,
    read_latest_bridge_package,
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


def _run_ready(policy, envelope, project_root=None):
    contract = {"contract_id": "cp14-contract-test", "scope": "PAPER_ORDER_DRY_RUN_ENVELOPE_ONLY"}
    package = {"envelope": envelope, "contract": contract, "settings": {"mode": "DRY_RUN_ENVELOPE_ONLY"}}
    return run_bridge_hook(
        policy=policy, envelope=envelope, contract=contract, package=package,
        project_root=project_root,
    )


class TestBridgeAuditDefaults:
    def test_default_audit_safety(self):
        audit = PaperclipOrderDryRunBridgeAudit()
        assert audit.audit_only is True
        assert audit.allowed_to_continue is True
        assert audit.no_execution is True
        assert audit.no_broker_payload is True
        assert audit.no_order_ticket is True
        assert audit.no_paper_broker_call is True
        assert audit.no_runtime_mutation is True
        assert audit.no_session_wiring is True
        assert audit.agent_bridge_default_behavior_changed is False

    def test_to_dict_all_safe(self):
        audit = PaperclipOrderDryRunBridgeAudit()
        d = audit.to_dict()
        assert d["audit_only"] is True
        assert d["allowed_to_continue"] is True
        assert d["no_execution"] is True
        assert d["no_broker_payload"] is True
        assert d["no_order_ticket"] is True
        assert d["no_paper_broker_call"] is True
        assert d["no_runtime_mutation"] is True
        assert d["no_session_wiring"] is True
        assert d["agent_bridge_default_behavior_changed"] is False
        assert d["version"] == CP15_AGENT_BRIDGE_DRY_RUN_HOOK_VERSION


class TestBuildBridgeAudit:
    def test_disabled_audit(self):
        p = PaperclipOrderDryRunBridgePolicy.default_disabled()
        ctx = build_bridge_context(p)
        audit = build_bridge_audit(p, ctx)
        assert audit.audit_only is True
        assert audit.allowed_to_continue is True
        assert audit.agent_bridge_default_behavior_changed is False
        assert audit.no_execution is True

    def test_attached_audit(self):
        p = PaperclipOrderDryRunBridgePolicy(enabled=True, mode="AUDIT_ONLY")
        env = _ready_envelope()
        ctx = build_bridge_context(p, envelope=env)
        audit = build_bridge_audit(p, ctx, env)
        assert audit.outcome == "AUDIT_ATTACHED_DRY_RUN_CONTEXT_ONLY"
        assert audit.audit_only is True
        assert audit.allowed_to_continue is True
        assert audit.cp14_envelope_hash != ""

    def test_skipped_audit(self):
        p = PaperclipOrderDryRunBridgePolicy(enabled=True, mode="AUDIT_ONLY")
        ctx = build_bridge_context(p, envelope=None)
        audit = build_bridge_audit(p, ctx)
        assert "SKIPPED" in audit.outcome


class TestRunBridgeHook:
    def test_no_policy_defaults_disabled(self):
        result = run_bridge_hook(policy=None)
        ctx = result["context"]
        assert ctx["status"] == "DISABLED_NOOP"
        assert ctx["mode"] == "DISABLED"
        assert ctx["allowed_to_continue"] is True

    def test_audit_only_attaches(self):
        p = PaperclipOrderDryRunBridgePolicy(enabled=True, mode="AUDIT_ONLY")
        result = _run_ready(p, _ready_envelope())
        ctx = result["context"]
        assert ctx["status"] == "AUDIT_ATTACHED_DRY_RUN_CONTEXT_ONLY"
        assert ctx["allowed_to_continue"] is True
        assert ctx["cp14_envelope_id"] == "env-test-001"

    def test_missing_envelope_skips(self):
        p = PaperclipOrderDryRunBridgePolicy(enabled=True, mode="AUDIT_ONLY")
        result = run_bridge_hook(policy=p, envelope=None)
        ctx = result["context"]
        assert "SKIPPED" in ctx["status"]
        assert ctx["allowed_to_continue"] is True

    def test_result_has_all_keys(self):
        p = PaperclipOrderDryRunBridgePolicy(enabled=True, mode="AUDIT_ONLY")
        result = run_bridge_hook(policy=p, envelope=_ready_envelope())
        assert "policy" in result
        assert "context" in result
        assert "audit" in result

    def test_no_dangerous_flags_in_result(self):
        p = PaperclipOrderDryRunBridgePolicy(enabled=True, mode="AUDIT_ONLY")
        result = run_bridge_hook(policy=p, envelope=_ready_envelope())
        for section in ("policy", "context", "audit"):
            for flag in DANGEROUS_FLAGS:
                assert result[section].get(flag, False) is False, f"{flag} in {section} should be False"


class TestSanitizer:
    def test_forces_all_flags_false(self):
        data = {flag: True for flag in FORCED_FALSE_FLAGS}
        data["safe_key"] = "keep_me"
        sanitized = sanitize_bridge_artifact(data)
        for flag in FORCED_FALSE_FLAGS:
            assert sanitized[flag] is False, f"{flag} should be False after sanitize"
        assert sanitized["safe_key"] == "keep_me"

    def test_strips_sensitive_keys(self):
        data = {"secret": "s3cr3t", "normal": "keep", ".env": "DANGER"}
        sanitized = sanitize_bridge_artifact(data)
        assert "secret" not in sanitized
        assert ".env" not in sanitized
        assert sanitized["normal"] == "keep"

    def test_redacts_sensitive_strings(self):
        data = {"note": "my secret key is abc123"}
        sanitized = sanitize_bridge_artifact(data)
        assert sanitized["note"] == "[REDACTED]"

    def test_recursive_sanitize(self):
        data = {
            "nested": {
                "secret": "hidden",
                "inner": {"runtime_authority_enabled": True},
            }
        }
        sanitized = sanitize_bridge_artifact(data)
        assert "secret" not in sanitized["nested"]
        assert sanitized["nested"]["inner"]["runtime_authority_enabled"] is False


class TestStore:
    def test_read_write_context_roundtrip(self, tmpdir):
        root = Path(tmpdir)
        p = PaperclipOrderDryRunBridgePolicy(enabled=True, mode="AUDIT_ONLY")
        result = _run_ready(p, _ready_envelope(), project_root=root)
        ctx = read_latest_bridge_context(project_root=root)
        assert ctx is not None
        assert ctx["status"] == "AUDIT_ATTACHED_DRY_RUN_CONTEXT_ONLY"
        assert ctx["allowed_to_continue"] is True

    def test_read_write_audit_roundtrip(self, tmpdir):
        root = Path(tmpdir)
        p = PaperclipOrderDryRunBridgePolicy(enabled=True, mode="AUDIT_ONLY")
        result = run_bridge_hook(policy=p, envelope=_ready_envelope(), project_root=root)
        audit = read_latest_bridge_audit(project_root=root)
        assert audit is not None
        assert audit["audit_only"] is True
        assert audit["allowed_to_continue"] is True

    def test_read_write_package_roundtrip(self, tmpdir):
        root = Path(tmpdir)
        p = PaperclipOrderDryRunBridgePolicy(enabled=True, mode="AUDIT_ONLY")
        result = run_bridge_hook(policy=p, envelope=_ready_envelope(), project_root=root)
        pkg = read_latest_bridge_package(project_root=root)
        assert pkg is not None
        assert "context" in pkg
        assert "audit" in pkg

    def test_missing_artifact_returns_none(self, tmpdir):
        root = Path(tmpdir)
        assert read_latest_bridge_context(project_root=root) is None
        assert read_latest_bridge_audit(project_root=root) is None
        assert read_latest_bridge_package(project_root=root) is None

    def test_corrupt_artifact_returns_none(self, tmpdir):
        root = Path(tmpdir)
        d = root / "data" / "paperclip_order_dry_run_bridge"
        d.mkdir(parents=True, exist_ok=True)
        (d / "latest_order_dry_run_bridge_context.json").write_text("not json", encoding="utf-8")
        assert read_latest_bridge_context(project_root=root) is None

    def test_written_artifacts_have_no_dangerous_flags(self, tmpdir):
        root = Path(tmpdir)
        p = PaperclipOrderDryRunBridgePolicy(enabled=True, mode="AUDIT_ONLY")
        result = run_bridge_hook(policy=p, envelope=_ready_envelope(), project_root=root)
        ctx = read_latest_bridge_context(project_root=root)
        for flag in DANGEROUS_FLAGS:
            assert ctx.get(flag, False) is False, f"{flag} should be False in written artifact"
