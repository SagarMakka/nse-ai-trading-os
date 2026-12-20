from __future__ import annotations

from datetime import datetime, timezone

from app.paper_runtime_lifecycle import (
    AUTO_APPROVAL_CONTRADICTION,
    AUTO_APPROVAL_STALE_DIAGNOSTIC,
    AUTO_APPROVAL_WITHOUT_SESSION_BLOCKER,
    MONITORING_POSITION,
    NO_SESSION,
    STALE_SESSION_DIAGNOSTIC,
    build_paper_runtime_lifecycle,
)


NOW = datetime(2026, 7, 9, 5, 0, tzinfo=timezone.utc)


def test_auto_approval_running_without_session_blocks() -> None:
    lifecycle = build_paper_runtime_lifecycle(
        paper_session_state={"status": "PAPER_SESSION_ORDER_PLACED", "updated_at": NOW.isoformat()},
        auto_approval_state={"enabled": True, "status": "RUNNING", "date": "2026-07-09"},
        orders=[],
        positions=[],
        session_process_active=False,
        session_tmux_active=False,
        market_open=True,
        now=NOW,
    )

    assert lifecycle.lifecycle_status == AUTO_APPROVAL_CONTRADICTION
    assert lifecycle.paper_auto_approval_state == AUTO_APPROVAL_WITHOUT_SESSION_BLOCKER
    assert lifecycle.auto_approval_can_run_now is False
    assert "AUTO_APPROVAL_WITHOUT_SESSION" in lifecycle.blockers
    assert lifecycle.can_allow_entry is False


def test_stale_auto_approval_file_without_process_is_diagnostic() -> None:
    lifecycle = build_paper_runtime_lifecycle(
        paper_session_state={"status": "STOPPED", "updated_at": NOW.isoformat()},
        auto_approval_state={"enabled": True, "status": "RUNNING", "date": "2026-07-08"},
        orders=[],
        positions=[],
        session_process_active=False,
        session_tmux_active=False,
        market_open=True,
        now=NOW,
    )

    assert lifecycle.paper_auto_approval_state == AUTO_APPROVAL_STALE_DIAGNOSTIC
    assert lifecycle.auto_approval_can_run_now is False
    assert lifecycle.can_allow_auto_approval is False


def test_order_placed_without_process_no_position_is_historical_diagnostic() -> None:
    lifecycle = build_paper_runtime_lifecycle(
        paper_session_state={"status": "PAPER_SESSION_ORDER_PLACED", "updated_at": NOW.isoformat()},
        auto_approval_state={"enabled": False, "status": "STOPPED", "date": "2026-07-09"},
        orders=[{"order_id": "PAPER-1", "status": "COMPLETE", "timestamp": NOW.isoformat()}],
        positions=[],
        session_process_active=False,
        session_tmux_active=False,
        market_open=True,
        now=NOW,
    )

    assert lifecycle.lifecycle_status == STALE_SESSION_DIAGNOSTIC
    assert "SESSION_NOT_RUNNING" in lifecycle.blockers
    assert "ORDER_STATE_HISTORICAL_DIAGNOSTIC" in lifecycle.warnings
    assert lifecycle.can_allow_entry is False


def test_order_placed_with_open_position_is_persistent_monitoring_risk() -> None:
    lifecycle = build_paper_runtime_lifecycle(
        paper_session_state={"status": "PAPER_SESSION_ORDER_PLACED", "updated_at": NOW.isoformat()},
        auto_approval_state={"enabled": False, "status": "STOPPED", "date": "2026-07-09"},
        orders=[{"order_id": "PAPER-1", "status": "COMPLETE", "timestamp": NOW.isoformat()}],
        positions=[{"symbol": "ITC", "status": "OPEN", "mode": "PAPER"}],
        session_process_active=False,
        session_tmux_active=False,
        market_open=True,
        now=NOW,
    )

    assert lifecycle.lifecycle_status == MONITORING_POSITION
    assert lifecycle.open_positions_count == 1
    assert "SESSION_NOT_RUNNING_WITH_OPEN_POSITION" in lifecycle.blockers
    assert lifecycle.can_resume_session is True


def test_no_open_positions_stopped_session_is_no_session() -> None:
    lifecycle = build_paper_runtime_lifecycle(
        paper_session_state={},
        auto_approval_state={"enabled": False, "status": "STOPPED", "date": "2026-07-09"},
        orders=[],
        positions=[],
        session_process_active=False,
        session_tmux_active=False,
        market_open=False,
        now=NOW,
    )

    assert lifecycle.lifecycle_status == NO_SESSION
    assert lifecycle.open_positions_count == 0
    assert lifecycle.pending_exits_count == 0
    assert lifecycle.can_allow_entry is False

