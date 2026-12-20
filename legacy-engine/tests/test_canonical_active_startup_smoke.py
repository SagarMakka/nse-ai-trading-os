from __future__ import annotations

import os
from pathlib import Path

import pytest


def _ready_status() -> dict:
    return {
        "state": "ACTIVE_CANONICAL_SQLITE",
        "ready": True,
        "projection_healthy": True,
        "silent_json_fallback": False,
        "sqlite_authority": "CANONICAL",
        "generation": "fixture-generation",
        "projection_health": {"status": "OK"},
    }


def _wire_success(monkeypatch, tmp_path):
    import app.canonical_active_startup_smoke as smoke

    root = tmp_path / "state"
    root.mkdir()
    for name, payload in {
        "orders.json": "[]",
        "positions.json": "[]",
        "daily_state.json": "{}",
        "trade_journal.json": "[]",
        "paper_transaction_journal.json": "{}",
    }.items():
        (root / name).write_text(payload)
    monkeypatch.setattr(smoke, "blocking_runtime_lease", lambda: {"blocked": False, "status": "NO_BLOCKING_LEASE"})
    monkeypatch.setattr(smoke, "_canonical_ready", lambda _root: _ready_status())
    monkeypatch.setattr(smoke, "reserve_starting_lease", lambda **_kw: {"generation": 7, "session_id": "SMOKE-7"})
    monkeypatch.setattr(smoke, "bind_lease_to_process", lambda **_kw: {"ok": True, "lease": {"process_identity": "identity-7"}})
    monkeypatch.setattr(smoke, "block_auto_approval", lambda **_kw: {"ok": True, "enabled": False})
    monkeypatch.setattr(smoke, "acquire_monitor_lease", lambda **_kw: {"ok": True, "generation": 4})
    monkeypatch.setattr(smoke, "release_monitor_owner_if_safe", lambda **_kw: {"ok": True, "status": "MONITOR_OWNER_RELEASED"})
    monkeypatch.setattr(smoke, "release_runtime_lease", lambda **_kw: {"ok": True, "status": "LEASE_RELEASED"})
    monkeypatch.setattr(smoke, "_post_smoke_reconciliation", lambda *_args: {"issue_codes": [], "ready": True})
    return smoke, root


def test_smoke_uses_lifecycle_and_monitor_then_releases(monkeypatch, tmp_path):
    smoke, root = _wire_success(monkeypatch, tmp_path)
    beats = []

    out = smoke.run(
        state_root=root,
        report_path=tmp_path / "outside-report.json",
        pid=os.getpid(),
        heartbeat=lambda **kw: beats.append(kw) or {"ok": True, "status": "LEASE_HEARTBEAT_OK"},
    )

    assert out["status"] == "CANONICAL_ACTIVE_STARTUP_SMOKE_PASSED"
    assert out["candidate_approval"] == "BLOCKED"
    assert out["order_creation"] == "BLOCKED"
    assert out["economic_projection_hashes_unchanged"] is True
    assert beats == [{"pid": os.getpid(), "generation": 7, "status": "RUNNING"}]


def test_smoke_rejects_duplicate_before_any_mutation(monkeypatch, tmp_path):
    smoke, root = _wire_success(monkeypatch, tmp_path)
    monkeypatch.setattr(smoke, "blocking_runtime_lease", lambda: {"blocked": True, "status": "LEASE_ACTIVE"})
    monkeypatch.setattr(smoke, "reserve_starting_lease", lambda **_kw: pytest.fail("must not reserve a duplicate"))

    with pytest.raises(smoke.CanonicalActiveStartupSmokeError, match="DUPLICATE_BLOCKED:LEASE_ACTIVE"):
        smoke.run(state_root=root, report_path=tmp_path / "outside-report.json")


def test_smoke_releases_lifecycle_when_monitor_bootstrap_fails(monkeypatch, tmp_path):
    smoke, root = _wire_success(monkeypatch, tmp_path)
    calls = []
    monkeypatch.setattr(smoke, "acquire_monitor_lease", lambda **_kw: {"ok": False, "status": "MONITOR_OWNER_ALREADY_ACTIVE"})
    monkeypatch.setattr(smoke, "release_runtime_lease", lambda **kw: calls.append(kw) or {"ok": True, "status": "LEASE_RELEASED"})

    with pytest.raises(smoke.CanonicalActiveStartupSmokeError, match="MONITOR_BLOCKED"):
        smoke.run(state_root=root, report_path=tmp_path / "outside-report.json")

    assert calls == [{"reason": "canonical_active_startup_smoke_complete", "generation": 7}]


def test_smoke_refuses_repository_report_path(monkeypatch, tmp_path):
    smoke, root = _wire_success(monkeypatch, tmp_path)
    repository_report = Path(smoke.__file__).resolve().parents[1] / "smoke-report.json"

    with pytest.raises(smoke.CanonicalActiveStartupSmokeError, match="REPORT_MUST_BE_EXTERNAL"):
        smoke.run(state_root=root, report_path=repository_report)
