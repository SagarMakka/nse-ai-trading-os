from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from app import storage
from app.market_data_router import BACKUP, PRIMARY, MarketDataProvider, MarketDataRouter, MarketDataSource
from app.provider_intelligence import CANDLE, LTP, build_observation, record_provider_observations

class StaticProvider(MarketDataProvider):
    def __init__(self, name: str, *, kind: str, priority: int) -> None:
        self.source = MarketDataSource(name=name, kind=kind, priority=priority, supports_ltp=True, supports_candles=True)

    def get_ltp(self, symbols: list[str]) -> dict:
        now = datetime.now(timezone.utc)
        return {
            symbol: {
                "symbol": symbol,
                "ltp": 100.0,
                "event_timestamp": now.isoformat(),
                "received_timestamp": now.isoformat(),
                "timestamp": now.isoformat(),
                "event_timestamp_source": "provider_event_time",
                "event_timestamp_ambiguous": False,
                "source": self.source.name,
            }
            for symbol in symbols
        }

    def get_candles(self, symbols: list[str], interval: str | None = None, lookback: int | None = None) -> dict:
        _ = interval, lookback
        base = datetime.now(timezone.utc) - timedelta(minutes=1)
        candles = [
            {
                "timestamp": (base - timedelta(minutes=idx)).isoformat(),
                "interval": "1minute",
                "open": 1,
                "high": 2,
                "low": 1,
                "close": 2,
            }
            for idx in range(4, -1, -1)
        ]
        return {symbol: {"symbol": symbol, "source": self.source.name, "interval": "1minute", "candles": candles} for symbol in symbols}


def _cfg(**overrides):
    base = {
        "provider_intelligence_enabled": True,
        "provider_intelligence_min_observations": 4,
        "provider_intelligence_min_sessions": 2,
        "provider_intelligence_rolling_sessions": 5,
        "min_trade_ready_candle_count": 5,
    }
    base.update(overrides)
    return SimpleNamespace(**base)


def _seed_history(data_type: str) -> None:
    observations = []
    for day in (1, 1, 2, 2):
        observations.append(build_observation(
            provider_name="dhan",
            data_type=data_type,
            symbol="RELIANCE",
            success=False,
            fresh=False,
            stale=True,
            timestamp=datetime(2026, 7, day, 5, 0, tzinfo=timezone.utc),
        ))
        observations.append(build_observation(
            provider_name="zerodha",
            data_type=data_type,
            symbol="RELIANCE",
            success=True,
            fresh=True,
            timestamp=datetime(2026, 7, day, 5, 0, tzinfo=timezone.utc),
        ))
    record_provider_observations(observations)


def test_router_exposes_provider_intelligence_summary(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(storage, "DATA", tmp_path)
    router = MarketDataRouter(
        [StaticProvider("dhan", kind=PRIMARY, priority=10), StaticProvider("zerodha", kind=BACKUP, priority=85)],
        cfg=_cfg(provider_intelligence_min_observations=20),
        ltp_ttl_seconds=60,
        candle_ttl_seconds=300,
        required_candle_count=5,
    )

    report = router.build_report(["RELIANCE"])

    assert report.provider_intelligence_summary["provider_intelligence_status"] in {
        "PROVIDER_INTELLIGENCE_OBSERVE",
        "PROVIDER_INTELLIGENCE_OK",
    }
    assert "selected_ltp_provider" in report.provider_intelligence_summary


def test_router_selects_healthy_backup_when_primary_degraded(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(storage, "DATA", tmp_path)
    _seed_history(LTP)
    router = MarketDataRouter(
        [StaticProvider("dhan", kind=PRIMARY, priority=10), StaticProvider("zerodha", kind=BACKUP, priority=85)],
        cfg=_cfg(),
        ltp_ttl_seconds=60,
        candle_ttl_seconds=300,
        required_candle_count=5,
    )

    row = router.build_report(["RELIANCE"]).symbols[0]

    assert row.selected_ltp_source == "zerodha"


def test_router_uses_configured_primary_when_evidence_insufficient(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(storage, "DATA", tmp_path)
    router = MarketDataRouter(
        [StaticProvider("dhan", kind=PRIMARY, priority=10), StaticProvider("zerodha", kind=BACKUP, priority=85)],
        cfg=_cfg(provider_intelligence_min_observations=20),
        ltp_ttl_seconds=60,
        candle_ttl_seconds=300,
        required_candle_count=5,
    )

    row = router.build_report(["RELIANCE"]).symbols[0]

    assert row.selected_ltp_source == "dhan"


def test_router_records_backup_used_count(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(storage, "DATA", tmp_path)
    _seed_history(CANDLE)
    router = MarketDataRouter(
        [StaticProvider("dhan", kind=PRIMARY, priority=10), StaticProvider("zerodha", kind=BACKUP, priority=85)],
        cfg=_cfg(),
        ltp_ttl_seconds=60,
        candle_ttl_seconds=300,
        required_candle_count=5,
    )

    report = router.build_report(["RELIANCE"])

    assert report.selected_candle_sources == {"RELIANCE": "zerodha"}
    history = storage.read_json("provider_intelligence_history.json", {})
    assert any(row.get("backup_used") for row in history.get("observations", []))
