from __future__ import annotations

from types import SimpleNamespace

import app.state_guard as sg
from app.paper_auto_approval_state import (
    AUTO_APPROVAL_STALE_DIAGNOSTIC,
    AUTO_APPROVAL_WITHOUT_SESSION_BLOCKER,
    RUNNING_DATE_SCOPED,
    canonical_paper_auto_approval,
)


def _cfg() -> SimpleNamespace:
    return SimpleNamespace(
        trading_mode="PAPER",
        allow_live_trading=False,
        dhan_live_order_enabled=False,
        paper_auto_approval=True,
    )


def _gate(*_args, **_kwargs) -> dict:
    return {"safe": True, "paper_entry_allowed": True, "blockers": []}


def test_running_auto_approval_requires_active_session(monkeypatch) -> None:
    monkeypatch.setattr(sg, "paper_entry_allowed", _gate)

    out = canonical_paper_auto_approval(
        _cfg(),
        state={"enabled": True, "status": "RUNNING", "date": "2026-07-09"},
        today="2026-07-09",
        market_open=True,
        session_active=False,
        session_status="PAPER_SESSION_ORDER_PLACED",
        open_positions_count=0,
    )

    assert out["paper_auto_approval"] == AUTO_APPROVAL_WITHOUT_SESSION_BLOCKER
    assert out["paper_auto_approval_blocker"] == "AUTO_APPROVAL_WITHOUT_SESSION"
    assert out["can_place_paper_order"] is False
    assert out["auto_approval_can_run_now"] is False


def test_stale_running_auto_approval_without_session_is_diagnostic(monkeypatch) -> None:
    monkeypatch.setattr(sg, "paper_entry_allowed", _gate)

    out = canonical_paper_auto_approval(
        _cfg(),
        state={"enabled": True, "status": "RUNNING", "date": "2026-07-08"},
        today="2026-07-09",
        market_open=True,
        session_active=False,
        session_status="STOPPED",
        open_positions_count=0,
    )

    assert out["paper_auto_approval"] == AUTO_APPROVAL_STALE_DIAGNOSTIC
    assert out["can_place_paper_order"] is False


def test_running_auto_approval_allowed_with_active_session(monkeypatch) -> None:
    monkeypatch.setattr(sg, "paper_entry_allowed", _gate)

    out = canonical_paper_auto_approval(
        _cfg(),
        state={
            "enabled": True,
            "status": "RUNNING",
            "date": "2026-07-09",
            "session_id": "PS-BOUND",
            "session_generation": 7,
        },
        today="2026-07-09",
        market_open=True,
        session_active=True,
        session_status="PAPER_SESSION_RUNNING",
        open_positions_count=0,
    )

    assert out["paper_auto_approval"] == RUNNING_DATE_SCOPED
    assert out["can_place_paper_order"] is True


def test_running_auto_approval_requires_generation_bound_evidence(monkeypatch) -> None:
    monkeypatch.setattr(sg, "paper_entry_allowed", _gate)

    out = canonical_paper_auto_approval(
        _cfg(),
        state={"enabled": True, "status": "RUNNING", "date": "2026-07-09"},
        today="2026-07-09",
        market_open=True,
        session_active=True,
        session_status="PAPER_SESSION_RUNNING",
        open_positions_count=0,
    )

    assert out["paper_auto_approval"] == "AMBIGUOUS_BLOCKED"
    assert out["paper_auto_approval_blocker"] == "PAPER_AUTO_APPROVAL_MISSING_SESSION_BINDING"
    assert out["can_place_paper_order"] is False
