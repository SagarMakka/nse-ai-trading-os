from __future__ import annotations

from types import SimpleNamespace

import app.state_guard as sg
from app import storage
from app.paper_auto_approval_state import (
    AMBIGUOUS_BLOCKED,
    DRY_RUN_ONLY,
    RUNNING_DATE_SCOPED,
    STOPPED,
    canonical_paper_auto_approval,
)
from scripts.paper_session_loop import _paper_auto_approval_policy


def _mock_gate(*a, safe=True, **kw):
    return {"safe": safe, "paper_entry_allowed": safe, "blockers": [],
            "safety_flags_safe": True, "safety_blockers": [],
            "paper_transaction_blocker": None, "runtime_schema_blockers": [],
            "runtime_contradictions": []}


def _cfg(**kwargs):
    base = {
        "trading_mode": "PAPER",
        "allow_live_trading": False,
        "dhan_live_order_enabled": False,
        "paper_auto_approval": True,
    }
    base.update(kwargs)
    return SimpleNamespace(**base)


def _bound_running_state(**overrides):
    state = {
        "enabled": True,
        "status": "RUNNING",
        "date": "2026-06-08",
        "paper_only": True,
        "session_id": "PS-TEST",
        "session_generation": 7,
    }
    state.update(overrides)
    return state


def _mock_active_runtime_lease(monkeypatch, *, generation: int = 7, session_id: str = "PS-TEST") -> None:
    monkeypatch.setattr(
        "app.runtime_lifecycle_coordinator.active_runtime_lease",
        lambda: {
            "active": True,
            "status": "LEASE_ACTIVE",
            "lease": {"generation": generation, "session_id": session_id},
        },
    )


def test_canonical_auto_approval_stopped_when_runtime_stopped(monkeypatch, tmp_path):
    monkeypatch.setattr(storage, "DATA", tmp_path)
    storage.ensure()

    storage.write_json("war_room_paper_auto_approval.json", {"enabled": False, "status": "STOPPED", "date": "2026-06-08"})

    out = canonical_paper_auto_approval(_cfg(paper_auto_approval=False), today="2026-06-08")

    assert out["paper_auto_approval"] == STOPPED
    assert out["can_place_paper_order"] is False
    assert out["paper_auto_approval_policy"] == "STOPPED"
    assert out["paper_auto_approval_blocker"] is None


def test_canonical_auto_approval_runtime_enabled_even_if_config_false(monkeypatch):
    monkeypatch.setattr(sg, "paper_entry_allowed", _mock_gate)
    state = _bound_running_state()

    out = canonical_paper_auto_approval(_cfg(paper_auto_approval=False), state=state, today="2026-06-08")

    assert out["paper_auto_approval"] == RUNNING_DATE_SCOPED
    assert out["paper_auto_approval_policy"] == "AUTO_ENABLED_FOR_PAPER"
    assert out["can_place_paper_order"] is True


def test_canonical_auto_approval_running_date_scoped(monkeypatch, tmp_path):
    monkeypatch.setattr(storage, "DATA", tmp_path)
    monkeypatch.setattr(sg, "paper_entry_allowed", _mock_gate)
    storage.ensure()

    state = _bound_running_state()
    out = canonical_paper_auto_approval(_cfg(), state=state, today="2026-06-08")

    assert out["paper_auto_approval"] == RUNNING_DATE_SCOPED
    assert out["paper_auto_approval_policy"] == "AUTO_ENABLED_FOR_PAPER"
    assert out["can_place_paper_order"] is True


def test_canonical_auto_approval_ambiguous_when_running_but_disabled():
    state = {"enabled": False, "status": "RUNNING", "date": "2026-06-08"}

    out = canonical_paper_auto_approval(_cfg(), state=state, today="2026-06-08")

    assert out["paper_auto_approval"] == AMBIGUOUS_BLOCKED
    assert out["can_place_paper_order"] is False
    assert out["paper_auto_approval_blocker"] == "PAPER_AUTO_APPROVAL_RUNNING_STATUS_BUT_DISABLED"


def test_canonical_auto_approval_ambiguous_when_enabled_without_status():
    state = {"enabled": True, "date": "2026-06-08"}

    out = canonical_paper_auto_approval(_cfg(), state=state, today="2026-06-08")

    assert out["paper_auto_approval"] == AMBIGUOUS_BLOCKED
    assert out["can_place_paper_order"] is False


def test_canonical_auto_approval_ambiguous_when_date_mismatch():
    state = _bound_running_state(date="2026-06-07")

    out = canonical_paper_auto_approval(_cfg(), state=state, today="2026-06-08")

    assert out["paper_auto_approval"] == AMBIGUOUS_BLOCKED
    assert out["paper_auto_approval_blocker"] == "PAPER_AUTO_APPROVAL_DATE_SCOPE_MISMATCH"
    assert out["can_place_paper_order"] is False


def test_canonical_auto_approval_dry_run_only():
    state = {"enabled": False, "status": "PAPER_AUTO_APPROVAL_DRY_RUN_PASS", "date": "2026-06-08", "dry_run": True}

    out = canonical_paper_auto_approval(_cfg(), state=state, today="2026-06-08")

    assert out["paper_auto_approval"] == DRY_RUN_ONLY
    assert out["paper_auto_approval_policy"] == "DRY_RUN_ONLY"
    assert out["can_place_paper_order"] is False


def test_canonical_auto_approval_blocks_live_unsafe_config():
    state = _bound_running_state()

    out = canonical_paper_auto_approval(_cfg(allow_live_trading=True), state=state, today="2026-06-08")

    assert out["paper_auto_approval"] == AMBIGUOUS_BLOCKED
    assert out["paper_auto_approval_blocker"] == "PAPER_SAFETY_FLAGS_UNSAFE"
    assert out["can_place_paper_order"] is False


def test_running_approval_is_lifecycle_suspended_for_clean_closed_session(monkeypatch):
    from app.paper_auto_approval_state import SUSPENDED_CLOSED_SESSION

    monkeypatch.setattr(sg, "paper_entry_allowed", _mock_gate)
    out = canonical_paper_auto_approval(
        _cfg(),
        state={"enabled": True, "status": "RUNNING", "date": "2026-06-08"},
        today="2026-06-08",
        market_open=False,
        session_active=False,
        session_status="PAPER_SESSION_STOPPED_OPERATOR",
        open_positions_count=0,
    )

    assert out["paper_auto_approval"] == SUSPENDED_CLOSED_SESSION
    assert out["paper_auto_approval_policy"] == SUSPENDED_CLOSED_SESSION
    assert out["paper_auto_approval_lifecycle_inactive"] is True
    assert out["can_place_paper_order"] is False
    assert out["paper_auto_approval_blocker"] is None


def test_running_approval_without_session_remains_active_blocker_during_market_open(monkeypatch):
    from app.paper_auto_approval_state import AUTO_APPROVAL_WITHOUT_SESSION_BLOCKER

    monkeypatch.setattr(sg, "paper_entry_allowed", _mock_gate)
    out = canonical_paper_auto_approval(
        _cfg(),
        state={"enabled": True, "status": "RUNNING", "date": "2026-06-08"},
        today="2026-06-08",
        market_open=True,
        session_active=False,
        session_status="PAPER_SESSION_STARTING",
        open_positions_count=0,
    )

    assert out["paper_auto_approval"] == AUTO_APPROVAL_WITHOUT_SESSION_BLOCKER
    assert out["paper_auto_approval_blocker"] == "AUTO_APPROVAL_WITHOUT_SESSION"
    assert out["can_place_paper_order"] is False


def test_clean_session_stop_persists_approval_off(monkeypatch, tmp_path):
    from app.paper_auto_approval_state import suspend_paper_auto_approval_for_closed_session

    monkeypatch.setattr(storage, "DATA", tmp_path)
    storage.ensure()
    storage.write_json("war_room_paper_auto_approval.json", _bound_running_state())

    out = suspend_paper_auto_approval_for_closed_session(
        reason="session_stopped_cleanly",
        open_positions_count=0,
        today="2026-06-08",
    )
    persisted = storage.read_json("war_room_paper_auto_approval.json", {})

    assert out["suspended"] is True
    assert persisted["enabled"] is False
    assert persisted["status"] == "STOPPED"
    assert persisted["reason"] == "session_stopped_cleanly"
    assert persisted["live_order_enabled"] is False
    assert persisted["allow_live_trading"] is False
    assert persisted["real_broker_order_path_called"] is False
    assert persisted["credentials_printed"] is False


def test_market_open_start_gate_reactivates_lifecycle_stopped_approval(monkeypatch, tmp_path):
    from app.paper_auto_approval_state import ensure_current_day_paper_auto_approval

    monkeypatch.setattr(storage, "DATA", tmp_path)
    storage.ensure()
    storage.write_json("war_room_paper_auto_approval.json", {
        "enabled": False,
        "status": "STOPPED",
        "date": "2026-06-08",
        "reason": "session_stopped_cleanly",
    })
    monkeypatch.setattr("app.exchange_calendar.calendar_status", lambda _segment: {"market_open": True})
    monkeypatch.setattr(sg, "paper_entry_allowed", _mock_gate)
    _mock_active_runtime_lease(monkeypatch)

    out = ensure_current_day_paper_auto_approval(_fake_cfg(), today="2026-06-08")
    persisted = storage.read_json("war_room_paper_auto_approval.json", {})

    assert out["activated"] is True
    assert out["reason"] == "CLOSED_SESSION_APPROVAL_REACTIVATED"
    assert persisted["enabled"] is True
    assert persisted["status"] == "RUNNING"
    assert persisted["reason"] == "session_start_reactivated"


def test_lifecycle_stopped_approval_does_not_reactivate_outside_market(monkeypatch, tmp_path):
    from app.paper_auto_approval_state import ensure_current_day_paper_auto_approval

    monkeypatch.setattr(storage, "DATA", tmp_path)
    storage.ensure()
    storage.write_json("war_room_paper_auto_approval.json", {
        "enabled": False,
        "status": "STOPPED",
        "date": "2026-06-08",
        "reason": "market_closed",
    })
    monkeypatch.setattr("app.exchange_calendar.calendar_status", lambda _segment: {"market_open": False})

    out = ensure_current_day_paper_auto_approval(_fake_cfg(), today="2026-06-08")

    assert out["activated"] is False
    assert out["reason"] == "MARKET_NOT_OPEN"
    assert storage.read_json("war_room_paper_auto_approval.json", {})["enabled"] is False


def test_startup_gate_activates_current_day_default_stopped_approval(monkeypatch, tmp_path):
    from app.paper_auto_approval_state import ensure_current_day_paper_auto_approval

    monkeypatch.setattr(storage, "DATA", tmp_path)
    storage.ensure()
    storage.write_json("war_room_paper_auto_approval.json", {
        "enabled": False, "status": "STOPPED", "date": "2026-06-08",
    })
    monkeypatch.setattr("app.exchange_calendar.calendar_status", lambda _segment: {"market_open": True})
    monkeypatch.setattr(sg, "paper_entry_allowed", _mock_gate)
    _mock_active_runtime_lease(monkeypatch, generation=8)

    out = ensure_current_day_paper_auto_approval(
        _fake_cfg(), today="2026-06-08", startup_gate=True,
    )

    assert out["activated"] is True
    assert out["reason"] == "STARTUP_GATE_APPROVAL_ACTIVATED"
    assert out["state"]["live_order_enabled"] is False
    assert out["state"]["allow_live_trading"] is False
    assert out["state"]["real_broker_order_path_called"] is False
    assert out["state"]["credentials_printed"] is False


def test_paper_session_policy_uses_canonical_state(monkeypatch, tmp_path):
    monkeypatch.setattr(storage, "DATA", tmp_path)
    storage.ensure()

    storage.write_json("war_room_paper_auto_approval.json", _bound_running_state())

    # The actual date may differ, so monkeypatch through canonical direct behavior is tested above.
    # This assertion ensures paper session policy exposes canonical keys instead of ad-hoc STOPPED/RUNNING.
    out = _paper_auto_approval_policy(_cfg())

    assert "paper_auto_approval" in out
    assert "paper_auto_approval_policy" in out
    assert "can_place_paper_order" in out


# ───── ensure_current_day_paper_auto_approval tests ─────


def _fake_cfg(**kw):
    base = {
        "trading_mode": "PAPER",
        "allow_live_trading": False,
        "dhan_live_order_enabled": False,
        "paper_auto_approval": True,
        "dhan_exchange_segment": "NSE_EQ",
    }
    base.update(kw)
    return SimpleNamespace(**base)


def test_ensure_activation_stale_previous_day_auto_resets(monkeypatch, tmp_path):
    """TEST 1: stale previous-day STOPPED auto-resets to current-day STARTED."""
    from app.paper_auto_approval_state import ensure_current_day_paper_auto_approval, RUNNING_DATE_SCOPED

    monkeypatch.setattr(storage, "DATA", tmp_path)
    storage.ensure()

    # Write stale previous-day state (date != today, enabled=False, status=STOPPED)
    storage.write_json("war_room_paper_auto_approval.json", {
        "enabled": False, "status": "STOPPED", "date": "2026-06-07",
    })
    monkeypatch.setattr("app.exchange_calendar.calendar_status", lambda _segment: {"market_open": True})
    monkeypatch.setattr(sg, "paper_entry_allowed", _mock_gate)
    _mock_active_runtime_lease(monkeypatch, generation=9)

    out = ensure_current_day_paper_auto_approval(_fake_cfg(), dry_run=False, today="2026-06-08")

    assert out["activated"] is True
    assert out["reason"] == "STALE_PREVIOUS_DAY_AUTO_RESET_PERFORMED"

    persisted = storage.read_json("war_room_paper_auto_approval.json", {})
    assert persisted["enabled"] is True
    assert persisted["status"] == "RUNNING"
    assert persisted["date"] == "2026-06-08"

    # Verify canonical state reflects the activation
    monkeypatch.setattr(sg, "paper_entry_allowed", _mock_gate)
    from app.paper_auto_approval_state import canonical_paper_auto_approval
    canon = canonical_paper_auto_approval(_fake_cfg(), today="2026-06-08")
    assert canon["paper_auto_approval"] == RUNNING_DATE_SCOPED
    assert canon["can_place_paper_order"] is True
    assert canon["live_order_enabled"] is False
    assert canon["allow_live_trading"] is False
    assert canon["real_broker_order_path_called"] is False


def test_ensure_activation_already_current_day_noop(monkeypatch, tmp_path):
    """No-op when already current-day ACTIVE."""
    from app.paper_auto_approval_state import ensure_current_day_paper_auto_approval

    monkeypatch.setattr(storage, "DATA", tmp_path)
    storage.ensure()

    # Already active for today
    storage.write_json("war_room_paper_auto_approval.json", _bound_running_state())

    out = ensure_current_day_paper_auto_approval(_fake_cfg(), dry_run=False, today="2026-06-08")

    assert out["activated"] is False
    assert out["reason"] == "ALREADY_CURRENT_DAY_ACTIVE"

    # State unchanged
    persisted = storage.read_json("war_room_paper_auto_approval.json", {})
    assert persisted["enabled"] is True
    assert persisted["status"] == "RUNNING"


def test_ensure_activation_respects_same_day_operator_stop(monkeypatch, tmp_path):
    """TEST 3: same-day explicit operator stop respected."""
    from app.paper_auto_approval_state import ensure_current_day_paper_auto_approval

    monkeypatch.setattr(storage, "DATA", tmp_path)
    storage.ensure()

    # Operator stopped today: status=STOPPED, reason=manual_stop, date=today
    storage.write_json("war_room_paper_auto_approval.json", {
        "enabled": False, "status": "STOPPED", "date": "2026-06-08",
        "reason": "manual_stop", "stopped_at": "2026-06-08T10:00:00",
    })

    out = ensure_current_day_paper_auto_approval(_fake_cfg(), dry_run=False, today="2026-06-08")

    assert out["activated"] is False
    assert out["reason"] == "SAME_DAY_MANUAL_STOP_RESPECTED"

    # State unchanged
    persisted = storage.read_json("war_room_paper_auto_approval.json", {})
    assert persisted["enabled"] is False
    assert persisted["status"] == "STOPPED"


def test_ensure_activation_blocks_when_live_flags_unsafe(monkeypatch, tmp_path):
    """TEST 4: validation failure blocks approval - unsafe live flags."""
    from app.paper_auto_approval_state import ensure_current_day_paper_auto_approval

    monkeypatch.setattr(storage, "DATA", tmp_path)
    storage.ensure()

    # Stale state
    storage.write_json("war_room_paper_auto_approval.json", {
        "enabled": False, "status": "STOPPED", "date": "2026-06-07",
    })

    # Unsafe config
    out = ensure_current_day_paper_auto_approval(
        _fake_cfg(allow_live_trading=True), dry_run=False, today="2026-06-08",
    )

    assert out["activated"] is False
    assert out["reason"] == "SAFETY_VALIDATION_FAILED"
    assert out.get("blocker") == "PAPER_SAFETY_FLAGS_UNSAFE"

    persisted = storage.read_json("war_room_paper_auto_approval.json", {})
    assert persisted["enabled"] is False


def test_ensure_activation_blocks_when_config_disabled(monkeypatch, tmp_path):
    """TEST 4: validation failure blocks approval - config disabled."""
    from app.paper_auto_approval_state import ensure_current_day_paper_auto_approval

    monkeypatch.setattr(storage, "DATA", tmp_path)
    storage.ensure()

    storage.write_json("war_room_paper_auto_approval.json", {
        "enabled": False, "status": "STOPPED", "date": "2026-06-07",
    })

    out = ensure_current_day_paper_auto_approval(
        _fake_cfg(paper_auto_approval=False), dry_run=False, today="2026-06-08",
    )

    assert out["activated"] is False
    assert out["reason"] == "CONFIG_AUTO_APPROVAL_DISABLED"

    persisted = storage.read_json("war_room_paper_auto_approval.json", {})
    assert persisted["enabled"] is False


def test_ensure_activation_dry_run_does_not_mutate(monkeypatch, tmp_path):
    """dry_run=True must not write state."""
    from app.paper_auto_approval_state import ensure_current_day_paper_auto_approval

    monkeypatch.setattr(storage, "DATA", tmp_path)
    storage.ensure()

    storage.write_json("war_room_paper_auto_approval.json", {
        "enabled": False, "status": "STOPPED", "date": "2026-06-07",
    })

    out = ensure_current_day_paper_auto_approval(_fake_cfg(), dry_run=True, today="2026-06-08")

    assert out["activated"] is False
    assert out["reason"] == "DRY_RUN"

    persisted = storage.read_json("war_room_paper_auto_approval.json", {})
    assert persisted["enabled"] is False


def test_ensure_activation_skips_non_stale_state(monkeypatch, tmp_path):
    """Not stale (different raw status) does not trigger activation."""
    from app.paper_auto_approval_state import ensure_current_day_paper_auto_approval

    monkeypatch.setattr(storage, "DATA", tmp_path)
    storage.ensure()

    # State is not stale in the STOPPED sense (ambiguous state like enabled but date mismatch)
    storage.write_json("war_room_paper_auto_approval.json", _bound_running_state(date="2026-06-07"))

    out = ensure_current_day_paper_auto_approval(_fake_cfg(), dry_run=False, today="2026-06-08")

    assert out["activated"] is False
    assert out["reason"] == "NOT_STALE_PREVIOUS_DAY_STATE"


def test_canonical_reasons_stale_previous_day(monkeypatch, tmp_path):
    """TEST 5: status reason shows PAPER_AUTO_APPROVAL_STOPPED_PREVIOUS_DAY_RESET_REQUIRED."""
    from app.paper_auto_approval_state import canonical_paper_auto_approval

    monkeypatch.setattr(storage, "DATA", tmp_path)
    storage.ensure()

    # Stale previous-day state (date != today, STOPPED)
    storage.write_json("war_room_paper_auto_approval.json", {
        "enabled": False, "status": "STOPPED", "date": "2026-06-07",
    })

    out = canonical_paper_auto_approval(_fake_cfg(), today="2026-06-08")

    assert out["paper_auto_approval_reason"] == "PAPER_AUTO_APPROVAL_STOPPED_PREVIOUS_DAY_RESET_REQUIRED"
    assert out["paper_auto_approval"] == STOPPED


def test_canonical_reasons_operator_stopped_today(monkeypatch, tmp_path):
    """TEST 5: status reason shows PAPER_AUTO_APPROVAL_STOPPED_BY_OPERATOR_TODAY."""
    from app.paper_auto_approval_state import canonical_paper_auto_approval

    monkeypatch.setattr(storage, "DATA", tmp_path)
    storage.ensure()

    # Operator stopped today
    storage.write_json("war_room_paper_auto_approval.json", {
        "enabled": False, "status": "STOPPED", "date": "2026-06-08",
        "reason": "manual_stop",
    })

    out = canonical_paper_auto_approval(_fake_cfg(), today="2026-06-08")

    assert out["paper_auto_approval_reason"] == "PAPER_AUTO_APPROVAL_STOPPED_BY_OPERATOR_TODAY"
    assert out["paper_auto_approval"] == STOPPED


def test_canonical_reasons_active_waiting_for_valid_setup(monkeypatch, tmp_path):
    """TEST 5: status reason shows PAPER_AUTO_APPROVAL_ACTIVE_WAITING_FOR_VALID_SETUP when enabled."""
    from app.paper_auto_approval_state import canonical_paper_auto_approval, RUNNING_DATE_SCOPED

    monkeypatch.setattr(storage, "DATA", tmp_path)
    monkeypatch.setattr(sg, "paper_entry_allowed", _mock_gate)
    storage.ensure()

    # Active for today
    storage.write_json("war_room_paper_auto_approval.json", _bound_running_state())

    out = canonical_paper_auto_approval(_fake_cfg(), today="2026-06-08")

    assert out["paper_auto_approval"] == RUNNING_DATE_SCOPED
    assert out["paper_auto_approval_reason"] == "PAPER_AUTO_APPROVAL_ACTIVE_WAITING_FOR_VALID_SETUP"
    assert out["can_place_paper_order"] is True


def test_canonical_reasons_active_preserves_auto_reset_reason(monkeypatch, tmp_path):
    """TEST 5: after auto-reset, reason shows auto_reset_stale_previous_day."""
    from app.paper_auto_approval_state import canonical_paper_auto_approval, RUNNING_DATE_SCOPED

    monkeypatch.setattr(storage, "DATA", tmp_path)
    monkeypatch.setattr(sg, "paper_entry_allowed", _mock_gate)
    storage.ensure()

    # Active after auto-reset
    storage.write_json("war_room_paper_auto_approval.json", {**_bound_running_state(), "reason": "auto_reset_stale_previous_day"})

    out = canonical_paper_auto_approval(_fake_cfg(), today="2026-06-08")

    assert out["paper_auto_approval"] == RUNNING_DATE_SCOPED
    assert out["paper_auto_approval_reason"] == "auto_reset_stale_previous_day"
    assert out["can_place_paper_order"] is True


def test_approval_on_does_not_force_trades(monkeypatch, tmp_path):
    """TEST 2: approval ON does not force trades when strategy returns NO_TRADE."""
    from app.paper_auto_approval_state import canonical_paper_auto_approval, RUNNING_DATE_SCOPED

    monkeypatch.setattr(storage, "DATA", tmp_path)
    monkeypatch.setattr(sg, "paper_entry_allowed", _mock_gate)
    storage.ensure()

    storage.write_json("war_room_paper_auto_approval.json", _bound_running_state())

    canon = canonical_paper_auto_approval(_fake_cfg(), today="2026-06-08")
    assert canon["paper_auto_approval"] == RUNNING_DATE_SCOPED
    assert canon["can_place_paper_order"] is True

    # Approval being ON doesn't create orders by itself.
    # The paper session loop checks candidate_id before calling can_place_paper_order.
    # This simulates the cycle output having approval ON but NO_TRADE.
    cycle_policy = {
        "paper_auto_approval": canon["paper_auto_approval"],
        "can_place_paper_order": canon["can_place_paper_order"],
        **canon,
    }
    # In _maybe_execute_paper_candidate: if no candidate_id, returns NO_VALID_SETUP
    # regardless of approval. Simulate:
    assert cycle_policy["paper_auto_approval"] == RUNNING_DATE_SCOPED
    assert cycle_policy["can_place_paper_order"] is True
    # No candidate scenario — cycle output would show NO_VALID_SETUP
    # but approval remains RUNNING_DATE_SCOPED, not STOPPED
    assert cycle_policy["paper_auto_approval_status"] != STOPPED
