from __future__ import annotations

from datetime import datetime
from types import SimpleNamespace

from app import storage


def _tmp_data(monkeypatch, tmp_path):
    monkeypatch.setattr(storage, "DATA", tmp_path / "data")
    storage.ensure()


def _cfg(**overrides):
    base = {
        "trading_mode": "PAPER",
        "allow_live_trading": False,
        "dhan_live_order_enabled": False,
        "paper_max_open_positions": 10,
        "max_open_positions": 10,
        "paper_max_trades_per_day": 10,
        "max_trades_per_day": 10,
        "nse_no_new_entries_after_ist": "15:10",
    }
    base.update(overrides)
    return SimpleNamespace(**base)


def _ready_status():
    return {
        "safe_next_action": "RUN_PAPER_SESSION",
        "provider_status": "OK",
        "ltp_status": "READY",
        "candle_status": "READY",
        "paper_readiness": "READY_FOR_PAPER_RUNTIME",
    }


def _live_flags_safe():
    return {
        "safe": True,
        "trading_mode": "PAPER",
        "LIVE_NOT_ALLOWED": True,
        "live_order_enabled": False,
        "allow_live_trading": False,
    }


def _locked_final30():
    return {
        "final_30_lock_status": "LOCKED",
        "status": "LOCKED",
        "final_30_count": 30,
        "final_30_symbols": [f"SYM{i}" for i in range(30)],
    }


def _ready_morning_acceptance():
    return {
        "final_verdict": "READY_TO_RUN_PAPER",
        "ready_to_run_paper": True,
        "can_start_now": True,
        "should_not_start": False,
        "primary_blocker": None,
        "next_safe_action": "READY_TO_RUN_PAPER",
    }


def _blocked_morning_acceptance():
    return {
        "final_verdict": "WAITING_FOR_PROVIDER_DATA",
        "ready_to_run_paper": False,
        "can_start_now": False,
        "should_not_start": True,
        "primary_blocker": "PROVIDER_NOT_READY",
        "next_safe_action": "RUN_PROVIDER_HYDRATION",
    }


def _prepare_auto_approval(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import scripts.daily_start as daily

    monkeypatch.setattr(daily, "load_config", lambda: _cfg())
    storage.write_json("positions.json", [])
    storage.write_json("orders.json", [])
    storage.write_json("daily_state.json", {"date": "2026-06-08", "paper_trades": 0, "trades": 0})
    return daily


def _mock_active_runtime_lease(monkeypatch, *, generation: int = 11, session_id: str = "PS-DAILY") -> None:
    monkeypatch.setattr(
        "app.runtime_lifecycle_coordinator.active_runtime_lease",
        lambda: {
            "active": True,
            "status": "LEASE_ACTIVE",
            "lease": {"generation": generation, "session_id": session_id},
        },
    )


def test_morning_acceptance_allows_start_missing_and_bad_are_false():
    import scripts.daily_start as daily

    assert daily._morning_acceptance_allows_start(None) is False
    assert daily._morning_acceptance_allows_start("bad") is False


def test_morning_acceptance_allows_start_ready_report_is_true():
    import scripts.daily_start as daily

    assert daily._morning_acceptance_allows_start(_ready_morning_acceptance()) is True


def test_launch_paper_session_blocks_missing_bad_and_blocked_morning_acceptance(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import scripts.daily_start as daily

    for report in (None, "bad", _blocked_morning_acceptance()):
        out = daily.launch_paper_session_if_safe(
            _ready_status(),
            _live_flags_safe(),
            final30_lock=_locked_final30(),
            morning_acceptance=report,
        )
        assert out["requested"] is False
        assert out["launched"] is False
        assert out["reason"] == "MORNING_ACCEPTANCE_BLOCKED"


def test_arm_auto_approval_blocks_missing_bad_and_blocked_morning_acceptance(monkeypatch, tmp_path):
    daily = _prepare_auto_approval(monkeypatch, tmp_path)

    for idx, report in enumerate((None, "bad", _blocked_morning_acceptance())):
        out = daily.arm_paper_auto_approval_after_startup(
            _ready_status(),
            _live_flags_safe(),
            _locked_final30(),
            now=datetime(2026, 6, 8, 10, idx, tzinfo=daily.IST),
            morning_acceptance=report,
        )
        state = storage.read_json("war_room_paper_auto_approval.json", {})
        assert out["enabled"] is False
        assert out["status"] == "STOPPED"
        assert out["reason"] == "MORNING_ACCEPTANCE_BLOCKED"
        assert "MORNING_ACCEPTANCE_BLOCKED" in out["blockers"]
        assert state["enabled"] is False
        assert state["status"] == "STOPPED"


def test_arm_auto_approval_uses_supplied_now_for_payload_date(monkeypatch, tmp_path):
    daily = _prepare_auto_approval(monkeypatch, tmp_path)
    _mock_active_runtime_lease(monkeypatch)

    supplied_now = datetime(2026, 6, 8, 10, 0, tzinfo=daily.IST)
    out = daily.arm_paper_auto_approval_after_startup(
        _ready_status(),
        _live_flags_safe(),
        _locked_final30(),
        now=supplied_now,
        morning_acceptance=_ready_morning_acceptance(),
    )
    state = storage.read_json("war_room_paper_auto_approval.json", {})

    assert out["enabled"] is True
    assert out["date"] == "2026-06-08"
    assert state["date"] == "2026-06-08"
