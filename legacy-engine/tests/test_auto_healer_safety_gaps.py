from __future__ import annotations

from types import SimpleNamespace


def test_safety_blockers_include_kill_switch_halt(monkeypatch, tmp_path):
    from app import storage
    import app.state_guard as guard

    monkeypatch.setattr(storage, "DATA", tmp_path)
    storage.write_json("kill_switch.json", {"halted": True, "reason": "operator halt"})
    monkeypatch.setattr(guard, "runtime_schema_blockers", lambda: [])
    monkeypatch.setattr("app.runtime_contradictions.collect_runtime_facts", lambda cfg=None: object())
    monkeypatch.setattr("app.runtime_contradictions.detect_runtime_contradictions", lambda facts: [])
    monkeypatch.setattr("app.runtime_contradictions.runtime_contradiction_blockers", lambda contradictions: [])

    blockers = guard.safety_blockers(SimpleNamespace(trading_mode="PAPER", allow_live_trading=False, dhan_live_order_enabled=False))

    assert "KILL_SWITCH_HALTED" in blockers


def test_paper_auto_approval_playbook_requires_operator_approval(monkeypatch):
    import app.recovery_playbooks as playbooks

    def fail_write(*_args, **_kwargs):
        raise AssertionError("auto-healer must not enable paper auto approval")

    monkeypatch.setattr(playbooks, "write_json", fail_write)

    out = playbooks.heal_paper_auto_approval_ambiguity(
        {
            "paper_auto_approval": {"configured": True, "enabled": False, "next_safe_command": "nse-start"},
            "provider": {"provider_readiness_state": "PROVIDER_FRESH_ENOUGH"},
            "final30": {"final_30_lock_status": "LOCKED"},
        },
        no_heal=False,
    )

    assert out.status == "AWAITING_APPROVAL"
    assert out.action == "NEEDS_OPERATOR_APPROVAL"
    assert out.manual_action_required is True

