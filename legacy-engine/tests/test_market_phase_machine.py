from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import app.exchange_calendar as exchange_calendar
from app.market_phase_machine import market_phase_from_calendar
from app.morning_truth_state import resolve_truth
from app.nse_time import NSE_TZ, is_market_open_window, to_ist


def _calendar(monkeypatch, instant: datetime) -> dict:
    monkeypatch.setattr(exchange_calendar, "_holidays", lambda: {"NSE_EQ": {"2026-01-26": "Republic Day"}})
    return exchange_calendar.calendar_status(now=instant)


def test_utc_0353_is_market_open_0923_ist(monkeypatch):
    instant = datetime(2026, 6, 19, 3, 53, tzinfo=timezone.utc)
    calendar = _calendar(monkeypatch, instant)
    assert to_ist(instant).isoformat() == "2026-06-19T09:23:00+05:30"
    assert market_phase_from_calendar(calendar) == "MARKET_OPEN_HYDRATING"


def test_utc_0340_is_pre_market_0910_ist(monkeypatch):
    calendar = _calendar(monkeypatch, datetime(2026, 6, 19, 3, 40, tzinfo=timezone.utc))
    assert market_phase_from_calendar(calendar) == "PRE_MARKET_WAITING_FOR_OPEN"


def test_utc_1001_is_post_market_1531_ist(monkeypatch):
    calendar = _calendar(monkeypatch, datetime(2026, 6, 19, 10, 1, tzinfo=timezone.utc))
    assert market_phase_from_calendar(calendar) == "POST_MARKET_RECONCILED"


def test_weekend_is_market_holiday_closed(monkeypatch):
    for day in (20, 21):
        calendar = _calendar(monkeypatch, datetime(2026, 6, day, 6, 30, tzinfo=timezone.utc))
        assert market_phase_from_calendar(calendar) == "MARKET_HOLIDAY_CLOSED"
        state = resolve_truth(market_calendar=calendar, paper_session={"status": "RUNNING"})
        assert state.market_phase == "MARKET_HOLIDAY_CLOSED"


def test_weekday_noon_ist_is_never_post_market(monkeypatch):
    calendar = _calendar(monkeypatch, datetime(2026, 6, 19, 12, 0, tzinfo=NSE_TZ))
    state = resolve_truth(market_calendar=calendar, paper_session={"status": "EOD_RECONCILED"})
    assert state.market_phase == "MARKET_OPEN_HYDRATING"
    assert state.market_phase != "POST_MARKET_RECONCILED"


def test_provider_auth_failure_during_open_does_not_become_post_market(monkeypatch):
    calendar = _calendar(monkeypatch, datetime(2026, 6, 19, 3, 53, tzinfo=timezone.utc))
    state = resolve_truth(
        market_calendar=calendar,
        provider={
            "provider_status": "AUTH_FAILED",
            "provider_readiness_state": "PROVIDER_AUTH_FAILED",
            "cooldown_active": False,
        },
    )
    assert state.market_phase == "MARKET_OPEN_HYDRATING"
    assert state.final_verdict_label() == "RED_TRUE_BLOCKED_OPERATOR_ACTION_REQUIRED"


def test_market_open_window_uses_ist_for_aware_utc():
    assert is_market_open_window(datetime(2026, 6, 19, 3, 53, tzinfo=timezone.utc))
    assert not is_market_open_window(datetime(2026, 6, 19, 10, 1, tzinfo=timezone.utc))


def test_provider_diagnose_wrapper_and_install_definition_are_safe():
    root = Path(__file__).resolve().parents[1]
    wrapper = (root / "nse-provider-diagnose").read_text()
    installer = (root / "scripts/install_cli_wrappers.sh").read_text()
    assert "scripts/provider_diagnose.py" in wrapper
    assert '"$@"' in wrapper
    assert "DHAN_ACCESS_TOKEN" not in wrapper
    assert "nse-provider-diagnose" in installer
    assert "/usr/local/bin/nse-provider-diagnose" in installer
