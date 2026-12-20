from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any

from app.market_data_router import (
    PRIMARY,
    MarketDataProvider,
    MarketDataRouter,
    MarketDataSource,
    evaluate_pre_entry_protection_gate,
)


class ReadyProvider(MarketDataProvider):
    def __init__(self, *, ltp_age: int) -> None:
        self.ltp_age = ltp_age
        self.source = MarketDataSource(name="dhan", kind=PRIMARY, priority=10, health_status="OK")

    def get_ltp(self, symbols: list[str]) -> dict[str, Any]:
        ts = datetime.now(timezone.utc) - timedelta(seconds=self.ltp_age)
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
        latest = datetime.now(timezone.utc) - timedelta(minutes=1)
        candles = [
            {
                "timestamp": (latest - timedelta(minutes=idx)).isoformat(),
                "interval": "1minute",
                "open": 100,
                "high": 101,
                "low": 99,
                "close": 100 + idx,
            }
            for idx in range(5)
        ]
        return {symbol: {"symbol": symbol, "source": "dhan", "interval": "1minute", "candles": candles} for symbol in symbols}


def _cfg() -> SimpleNamespace:
    return SimpleNamespace(
        trading_mode="PAPER",
        allow_live_trading=False,
        dhan_live_order_enabled=False,
    )


def _report(ltp_age: int):
    router = MarketDataRouter(
        [ReadyProvider(ltp_age=ltp_age)],
        ltp_ttl_seconds=60,
        candle_ttl_seconds=300,
        exit_ltp_ttl_seconds=5,
        required_candle_count=5,
    )
    return router.build_report(["RELIANCE"])


def test_pre_entry_gate_rejects_if_exit_monitor_quote_is_not_fresh() -> None:
    out = evaluate_pre_entry_protection_gate(
        "RELIANCE",
        _report(ltp_age=8),
        fast_monitor={"fast_monitor_status": "NO_OPEN_POSITIONS", "monitor_blocking_new_entries": False},
        stop_loss=99.0,
        target=103.0,
        open_positions=[],
        cfg=_cfg(),
    )

    assert out["ok"] is False
    assert out["status"] == "PROTECTION_NOT_READY"
    assert "EXIT_MONITOR_QUOTE_NOT_FRESH" in out["blockers"]
    assert out["usable_for_entry"] is True
    assert out["usable_for_exit_monitor"] is False
    assert out["real_broker_order_path_called"] is False


def test_pre_entry_gate_allows_when_entry_and_exit_monitor_readiness_pass() -> None:
    out = evaluate_pre_entry_protection_gate(
        "RELIANCE",
        _report(ltp_age=2),
        fast_monitor={"fast_monitor_status": "NO_OPEN_POSITIONS", "monitor_blocking_new_entries": False},
        stop_loss=99.0,
        target=103.0,
        open_positions=[],
        cfg=_cfg(),
    )

    assert out["ok"] is True
    assert out["status"] == "PROTECTION_READY"
    assert out["next_safe_action"] == "PLACE_PAPER_ORDER"
    assert out["usable_for_entry"] is True
    assert out["usable_for_exit_monitor"] is True
    assert out["real_broker_order_path_called"] is False
    assert out["credentials_printed"] is False
