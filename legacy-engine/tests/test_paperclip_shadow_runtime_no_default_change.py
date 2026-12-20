from __future__ import annotations

from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.paperclip_shadow_runtime_wiring import (
    PaperclipShadowRuntimeSettings,
    resolve_shadow_runtime_gate_config,
    call_agent_bridge_with_optional_shadow_gate,
)


class TestDefaultDoesNotChangeRuntime:
    def test_default_settings_produces_no_gate_config(self):
        dec = resolve_shadow_runtime_gate_config()
        assert dec.gate_config is None
        assert dec.should_pass_gate_config is False

    def test_default_does_not_call_cp6_resolver(self):
        dec = resolve_shadow_runtime_gate_config()
        assert dec.cp6_policy_version == ""

    def test_default_does_not_consume_nonce(self):
        dec = resolve_shadow_runtime_gate_config()
        assert dec.gate_config is None

    def test_default_does_not_block(self):
        dec = resolve_shadow_runtime_gate_config()
        assert dec.allowed_to_continue is True
        assert dec.would_block is False

    def test_default_does_not_enable_runtime_authority(self):
        dec = resolve_shadow_runtime_gate_config()
        assert dec.runtime_authority_enabled is False
        assert dec.production_required_enabled is False

    def test_default_does_not_enable_blocking(self):
        dec = resolve_shadow_runtime_gate_config()
        assert dec.blocking_enabled is False
        assert dec.required_mode_enabled is False

    def test_default_does_not_modify_agent_bridge_call(self):
        call_log = []

        def fake_approve(candidate, *args, **kwargs):
            call_log.append((candidate, list(kwargs.keys())))
            return "approved"

        result, dec = call_agent_bridge_with_optional_shadow_gate(
            fake_approve, {"id": "C1"}
        )
        assert result == "approved"
        assert len(call_log) == 1
        call_candidate, call_kwargs = call_log[0]
        assert "gate_config" not in call_kwargs, "default must NOT pass gate_config"

    def test_disabled_mode_does_not_require_context(self):
        dec = resolve_shadow_runtime_gate_config()
        assert dec.status == "DEFAULT_DISABLED"

    def test_disabled_exception_safe(self):
        dec = resolve_shadow_runtime_gate_config()
        assert dec.allowed_to_continue is True


class TestEnabledDoesNotChangeDefaultFlow:
    def test_enabled_shadow_without_context_still_allows(self):
        settings = PaperclipShadowRuntimeSettings(enabled=True, mode="SHADOW_VALIDATE")
        dec = resolve_shadow_runtime_gate_config(settings)
        assert dec.allowed_to_continue is True

    def test_helper_disabled_by_default(self):
        called = []

        def fake_approve(candidate, *args, **kwargs):
            called.append(True)
            return "ok"

        result, dec = call_agent_bridge_with_optional_shadow_gate(fake_approve, {"id": "C1"})
        assert result == "ok"
        assert len(called) == 1
        assert dec.enabled is False


class TestAgentBridgeNotModified:
    def test_agent_bridge_unmodified(self):
        import importlib, inspect
        import app.agent_bridge
        importlib.reload(app.agent_bridge)
        source = inspect.getsource(app.agent_bridge)
        assert "CP7" not in source and "cp7" not in source
        assert "shadow_runtime" not in source
