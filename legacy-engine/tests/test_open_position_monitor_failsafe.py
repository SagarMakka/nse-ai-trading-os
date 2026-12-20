from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any

from app.market_data_router import (
    PRIMARY,
    MarketDataProvider,
    MarketDataRouter,
    MarketDataSource,
    evaluate_open_position_protection,
)


class QuoteProvider(MarketDataProvider):
    def __init__(self, *, age_seconds: int) -> None:
        self.age_seconds = age_seconds
        self.source = MarketDataSource(name="dhan", kind=PRIMARY, priority=10, health_status="OK")

    def get_ltp(self, symbols: list[str]) -> dict[str, Any]:
        ts = datetime.now(timezone.utc) - timedelta(seconds=self.age_seconds)
        return {
            symbol: {
                "symbol": symbol,
                "ltp": 100.0,
                "event_timestamp": ts.isoformat(),
                "received_timestamp": datetime.now(timezone.utc).isoformat(),
                "timestamp": ts.isoformat(),
                "event_timestamp_source": "provider_event_time",
                "event_timestamp_ambiguous": False,
                "source": "dhan",
                "security_id": f"SEC-{symbol}",
            }
            for symbol in symbols
        }

    def get_candles(self, symbols: list[str], interval: str | None = None, lookback: int | None = None) -> dict[str, Any]:
        _ = interval, lookback
        return {}


def _cfg() -> SimpleNamespace:
    return SimpleNamespace(
        trading_mode="PAPER",
        allow_live_trading=False,
        dhan_live_order_enabled=False,
        monitor_ltp_soft_stale_seconds=5,
        monitor_ltp_hard_stale_seconds=15,
        paper_stale_monitor_auto_squareoff=True,
        live_stale_monitor_auto_squareoff=False,
    )


def _position() -> dict[str, Any]:
    return {
        "symbol": "RELIANCE",
        "status": "OPEN",
        "mode": "PAPER",
        "opened_at": (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat(),
        "stop_loss": 99.0,
        "target": 103.0,
    }


def _protection(age_seconds: int) -> dict[str, Any]:
    router = MarketDataRouter(
        [QuoteProvider(age_seconds=age_seconds)],
        ltp_ttl_seconds=60,
        candle_ttl_seconds=300,
        exit_ltp_ttl_seconds=15,
    )
    report = router.build_report(["RELIANCE"])
    return evaluate_open_position_protection([_position()], report, cfg=_cfg())


def test_open_position_with_fresh_router_quote_is_monitor_healthy() -> None:
    out = _protection(age_seconds=2)

    assert out["status"] == "PROTECTED"
    assert out["next_action"] == "MONITOR_POSITIONS"
    assert out["block_new_entries"] is False
    assert out["positions"][0]["quote_usable_for_exit_monitor"] is True


def test_open_position_soft_stale_quote_blocks_new_entries() -> None:
    out = _protection(age_seconds=8)

    assert out["status"] == "SOFT_STALE_REFRESH"
    assert out["next_action"] == "MONITOR_LTP_REFRESH"
    assert out["block_new_entries"] is True
    assert "MONITOR_LTP_SOFT_STALE" in out["blockers"]


def test_open_position_hard_stale_quote_selects_paper_squareoff_action() -> None:
    out = _protection(age_seconds=20)

    assert out["status"] == "HARD_STALE_FAILSAFE"
    assert out["next_action"] == "PAPER_STALE_MONITOR_SQUAREOFF"
    assert out["block_new_entries"] is True
    assert out["paper_auto_squareoff_enabled"] is True
    assert out["squareoff_live_allowed"] is False
    assert out["live_auto_squareoff_enabled"] is False
    assert "MONITOR_LTP_HARD_STALE" in out["blockers"]
