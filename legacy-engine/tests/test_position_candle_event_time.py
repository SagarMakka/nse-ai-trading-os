from __future__ import annotations

from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from app.candle_evidence import candle_evidence, candle_exit_eligibility
from app.position_manager import _exit_decision, _latest_candle_context

IST = ZoneInfo("Asia/Kolkata")


def _position(opened_at: datetime) -> dict:
    return {
        "symbol": "INFY",
        "direction": "BUY",
        "entry_price": 100.0,
        "stop_loss": 95.0,
        "target": 105.0,
        "quantity": 1,
        "opened_at": opened_at.isoformat(),
    }


def _cache_row(event_time: datetime, *, fetched_at: datetime, interval: str = "5minute", high: float = 101.0, low: float = 99.0) -> dict:
    return {
        "source": "DHAN_INTRADAY",
        "interval": interval,
        "fetched_at": fetched_at.isoformat(),
        "candles": [{
            "timestamp": event_time.isoformat(),
            "open": 100.0,
            "high": high,
            "low": low,
            "close": 100.0,
            "volume": 10,
        }],
    }


def test_previous_session_candle_fetched_now_cannot_authorize_exit(monkeypatch):
    now = datetime.now(timezone.utc)
    position = _position(now - timedelta(hours=1))
    monkeypatch.setattr(
        "app.position_manager.read_json",
        lambda name, default: {"INFY": _cache_row(now - timedelta(days=1), fetched_at=now)} if name == "dhan_candle_cache.json" else default,
    )

    context = _latest_candle_context("INFY", position)

    assert context["received_at"] == now.isoformat()
    assert context["event_time"].startswith((now - timedelta(days=1)).date().isoformat())
    assert context["exit_eligible"] is False
    assert context["freshness_reason"] == "PREVIOUS_SESSION"


def test_same_day_pre_entry_candle_cannot_authorize_exit(monkeypatch):
    now = datetime.combine(datetime.now(IST).date(), time(12, 0), tzinfo=IST).astimezone(timezone.utc)
    event = now - timedelta(minutes=10)
    evidence = candle_evidence(
        {"timestamp": event.isoformat(), "high": 106.0, "low": 94.0},
        {"interval": "5minute", "fetched_at": now.isoformat()},
        now=now,
    )

    allowed, reason = candle_exit_eligibility(evidence, (now - timedelta(minutes=2)).isoformat(), now=now)

    assert allowed is False
    assert reason == "CANDLE_BEFORE_POSITION_OPEN"


def test_current_incomplete_candle_cannot_authorize_exit():
    now = datetime.now(timezone.utc)
    evidence = candle_evidence(
        {"timestamp": (now - timedelta(minutes=1)).isoformat(), "high": 106.0, "low": 94.0},
        {"interval": "5minute", "fetched_at": now.isoformat()},
        now=now,
    )

    allowed, reason = candle_exit_eligibility(evidence, (now - timedelta(minutes=10)).isoformat(), now=now)

    assert evidence.completed_bar is False
    assert allowed is False
    assert reason == "INCOMPLETE_BAR"


def test_completed_post_entry_candle_authorizes_exit():
    now = datetime.combine(datetime.now(IST).date(), time(12, 0), tzinfo=IST).astimezone(timezone.utc)
    event = now - timedelta(minutes=10)
    evidence = candle_evidence(
        {"timestamp": event.isoformat(), "high": 106.0, "low": 94.0},
        {"interval": "5minute", "fetched_at": now.isoformat()},
        now=now,
    )

    allowed, reason = candle_exit_eligibility(evidence, (now - timedelta(minutes=20)).isoformat(), now=now)

    assert evidence.completed_bar is True
    assert allowed is True
    assert reason == "COMPLETED_POST_ENTRY_BAR"


def test_fresh_ltp_still_triggers_exit_when_candle_is_old():
    now = datetime.now(timezone.utc)
    position = _position(now - timedelta(hours=1))
    decision = _exit_decision(
        position,
        106.0,
        price_source="LTP",
        ltp_fresh=True,
        candle_ctx={
            "fresh": False,
            "exit_eligible": False,
            "freshness_reason": "PREVIOUS_SESSION",
            "high": 106.0,
            "low": 94.0,
        },
    )

    assert decision["exit_reason"] == "TARGET"
    assert decision["last_sl_check_source"] == "LTP"
    assert decision["candle_fresh"] is False


def test_utc_ist_boundary_uses_event_time_for_trading_date():
    event = datetime(2026, 7, 10, 3, 45, tzinfo=timezone.utc)  # 09:15 IST
    now = datetime(2026, 7, 10, 3, 51, tzinfo=timezone.utc)
    evidence = candle_evidence(
        {"timestamp": event.isoformat()},
        {"interval": "5minute", "fetched_at": now.isoformat()},
        now=now,
    )

    assert evidence.trading_date == "2026-07-10"
    assert evidence.event_time.astimezone(IST).strftime("%H:%M") == "09:15"
    assert evidence.completed_bar is True


def test_dhan_and_zerodha_formats_emit_same_event_contract():
    from app.dhan_market_data import _parse_dhan_candles
    from app.zerodha_market_data import ZerodhaMarketDataProvider

    event = datetime(2026, 7, 10, 3, 45, tzinfo=timezone.utc)
    dhan = _parse_dhan_candles(
        {"data": {"timestamp": [int(event.timestamp())], "open": [100], "high": [101], "low": [99], "close": [100], "volume": [5]}},
        interval="5minute",
        received_at=event + timedelta(minutes=6),
    )[0]
    zerodha_provider = object.__new__(ZerodhaMarketDataProvider)
    zerodha_provider._now = lambda: event + timedelta(minutes=6)
    zerodha = zerodha_provider._normalize_candle_rows(
        [[event.isoformat(), 100, 101, 99, 100, 5]],
        interval="5minute",
        received_at=event + timedelta(minutes=6),
    )[0]

    for row in (dhan, zerodha):
        assert row["event_time"] == event.isoformat()
        assert row["received_at"] == (event + timedelta(minutes=6)).isoformat()
        assert row["trading_date"] == "2026-07-10"
        assert row["interval"] == "5minute"
        assert row["completed_bar"] is True
        assert row["source"] in {"DHAN", "ZERODHA"}
