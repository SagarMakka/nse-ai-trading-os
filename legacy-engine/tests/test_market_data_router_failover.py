from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from app.market_data_router import BACKUP, PRIMARY, MarketDataProvider, MarketDataRouter, MarketDataSource


class StaticProvider(MarketDataProvider):
    def __init__(
        self,
        name: str,
        *,
        kind: str,
        priority: int,
        ltp_age: int = 1,
        candle_age: int = 1,
        ltp: float = 100.0,
        candle_count: int = 5,
    ) -> None:
        self.name = name
        self.ltp_age = ltp_age
        self.candle_age = candle_age
        self.ltp = ltp
        self.candle_count = candle_count
        self.source = MarketDataSource(name=name, kind=kind, priority=priority, health_status="OK")

    def get_ltp(self, symbols: list[str]) -> dict[str, Any]:
        ts = datetime.now(timezone.utc) - timedelta(seconds=self.ltp_age)
        return {
            symbol: {
                "symbol": symbol,
                "ltp": self.ltp,
                "event_timestamp": ts.isoformat(),
                "received_timestamp": datetime.now(timezone.utc).isoformat(),
                "timestamp": ts.isoformat(),
                "event_timestamp_source": "provider_event_time",
                "event_timestamp_ambiguous": False,
                "source": self.name,
                "security_id": f"SEC-{symbol}",
            }
            for symbol in symbols
        }

    def get_candles(self, symbols: list[str], interval: str | None = None, lookback: int | None = None) -> dict[str, Any]:
        _ = interval, lookback
        latest = datetime.now(timezone.utc) - timedelta(minutes=1, seconds=self.candle_age)
        candles = [
            {
                "timestamp": (latest - timedelta(minutes=idx)).isoformat(),
                "interval": "1minute",
                "open": 100,
                "high": 101,
                "low": 99,
                "close": 100 + idx,
            }
            for idx in range(self.candle_count)
        ]
        return {symbol: {"symbol": symbol, "source": self.name, "interval": "1minute", "candles": candles} for symbol in symbols}


def _report(dhan: StaticProvider, backup: StaticProvider):
    router = MarketDataRouter(
        [dhan, backup],
        ltp_ttl_seconds=60,
        candle_ttl_seconds=300,
        exit_ltp_ttl_seconds=15,
        required_candle_count=5,
    )
    return router.build_report(["RELIANCE"])


def test_dhan_ltp_stale_backup_ltp_fresh_selects_backup() -> None:
    report = _report(
        StaticProvider("dhan", kind=PRIMARY, priority=10, ltp_age=600, candle_age=1),
        StaticProvider("backup", kind=BACKUP, priority=20, ltp_age=1, candle_age=1),
    )
    row = report.symbols[0]

    assert row.ltp_fresh is True
    assert row.selected_ltp_source == "backup"
    assert report.selected_ltp_sources == {"RELIANCE": "backup"}


def test_dhan_candles_stale_backup_candles_fresh_selects_backup() -> None:
    report = _report(
        StaticProvider("dhan", kind=PRIMARY, priority=10, ltp_age=1, candle_age=900),
        StaticProvider("backup", kind=BACKUP, priority=20, ltp_age=600, candle_age=1),
    )
    row = report.symbols[0]

    assert row.candles_fresh is True
    assert row.selected_ltp_source == "dhan"
    assert row.selected_candle_source == "backup"
    assert report.selected_candle_sources == {"RELIANCE": "backup"}


def test_dhan_fresh_backup_stale_selects_dhan() -> None:
    report = _report(
        StaticProvider("dhan", kind=PRIMARY, priority=10, ltp_age=1, candle_age=1),
        StaticProvider("backup", kind=BACKUP, priority=20, ltp_age=700, candle_age=900),
    )
    row = report.symbols[0]

    assert row.usable_for_entry is True
    assert row.selected_ltp_source == "dhan"
    assert row.selected_candle_source == "dhan"
