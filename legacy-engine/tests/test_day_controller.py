from __future__ import annotations

import pytest


def test_day_controller_simulation_requires_root_before_telemetry(monkeypatch):
    import app.day_controller as dc

    monkeypatch.setattr(
        dc,
        "collect_telemetry",
        lambda **kwargs: (_ for _ in ()).throw(AssertionError("telemetry must not run")),
    )

    with pytest.raises(dc.storage.StateRootSafetyError, match="state root"):
        dc.status(simulate_market_open=True)


def test_day_controller_rejects_state_root_without_simulation(monkeypatch, tmp_path):
    import app.day_controller as dc

    monkeypatch.setattr(
        dc,
        "collect_telemetry",
        lambda **kwargs: (_ for _ in ()).throw(AssertionError("telemetry must not run")),
    )

    with pytest.raises(dc.storage.StateRootSafetyError, match="only with"):
        dc.status(state_root=str(tmp_path / "unused-root"))
    with pytest.raises(dc.storage.StateRootSafetyError, match="only with"):
        dc.run_once(state_root=str(tmp_path / "unused-root"))


def test_day_controller_cli_rejects_state_root_without_simulation(monkeypatch, tmp_path):
    import scripts.day_controller as cli

    monkeypatch.setattr(
        cli,
        "controller_status",
        lambda **kwargs: (_ for _ in ()).throw(AssertionError("status must not run")),
    )

    with pytest.raises(SystemExit) as exc:
        cli.main(["--status", "--state-root", str(tmp_path / "unused-root")])

    assert exc.value.code == 2


def test_day_controller_status_is_paper_only(monkeypatch):
    import app.day_controller as dc

    monkeypatch.setattr(
        dc,
        "collect_telemetry",
        lambda simulate_market_open=False: {
            "day_state": "PAPER_ORDER_READY",
            "market_open": True,
            "provider": {"provider_readiness_state": "PROVIDER_FRESH_ENOUGH"},
            "final30": {"final_30_lock_status": "LOCKED", "final_30_count": 30},
            "session": {"canonical_paper_session_active": True},
            "fast_monitor": {"fast_monitor_status": "NO_OPEN_POSITIONS"},
        },
    )
    monkeypatch.setattr(dc, "build_status", lambda simulate_market_open=False, no_heal=True: {"health_classification": "GREEN_READY", "current_blockers": [], "next_safe_command": "nse-paper-watch --once", "auto_healer_status": "PASS"})

    out = dc.status()

    assert out["controller_status"] == "PASS"
    assert out["paper_only"] is True
    assert out["live_order_enabled"] is False
    assert out["allow_live_trading"] is False


def test_day_controller_status_creates_no_state_files(monkeypatch):
    from app import storage
    import app.day_controller as dc

    missing = storage.get_state_root() / "day-controller-query-must-not-exist.json"
    before = sorted(path.relative_to(storage.get_state_root()) for path in storage.get_state_root().rglob("*"))

    monkeypatch.setattr(
        dc,
        "collect_telemetry",
        lambda simulate_market_open=False: storage.read_json(missing.name, {}) or {},
    )
    monkeypatch.setattr(
        dc,
        "build_status",
        lambda simulate_market_open=False, no_heal=True: {
            "health_classification": "ORANGE_WAIT_RETRY",
            "current_blockers": [],
        },
    )

    dc.status()

    after = sorted(path.relative_to(storage.get_state_root()) for path in storage.get_state_root().rglob("*"))
    assert after == before
    assert not missing.exists()
