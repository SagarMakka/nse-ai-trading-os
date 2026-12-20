from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any
from zoneinfo import ZoneInfo

from app import storage
from app.market_data_router import (
    BACKUP,
    PRIMARY,
    PRICE_DISAGREEMENT_BLOCK_ENTRY,
    TRUE_EXTERNAL_PROVIDER_BLOCKER,
    MarketDataProvider,
    MarketDataRouter,
    MarketDataSource,
    evaluate_open_position_protection,
)
from app.trade_data_readiness import final30_trade_data_status
from app.zerodha_instruments import save_zerodha_instruments_cache
from app.zerodha_market_data import ZerodhaMarketDataProvider
from app.zerodha_ws_ltp import ingest_zerodha_ltp_ticks
from scripts import paper_watch

IST = ZoneInfo("Asia/Kolkata")
FIXED_ROUTER_NOW = datetime(2026, 7, 11, 6, 0, tzinfo=timezone.utc)


class StaticProvider(MarketDataProvider):
    def __init__(
        self,
        name: str,
        *,
        kind: str,
        priority: int,
        ltp: float | None = 100.0,
        ltp_age: int = 1,
        candle_age: int = 1,
        candle_count: int = 5,
        now_fn=None,
    ) -> None:
        self.name = name
        self.ltp = ltp
        self.ltp_age = ltp_age
        self.candle_age = candle_age
        self.candle_count = candle_count
        self._now_fn = now_fn or (lambda: datetime.now(timezone.utc))
        self.source = MarketDataSource(name=name, kind=kind, priority=priority, health_status="OK")

    def get_ltp(self, symbols: list[str]) -> dict[str, Any]:
        if self.ltp is None:
            return {}
        ts = self._now_fn() - timedelta(seconds=self.ltp_age)
        return {
            symbol: {
                "symbol": symbol,
                "ltp": self.ltp,
                "event_timestamp": ts.isoformat(),
                "received_timestamp": (ts + timedelta(milliseconds=100)).isoformat(),
                "event_timestamp_source": "provider_event_time",
                "event_timestamp_ambiguous": False,
                "timestamp": ts.isoformat(),
                "source": self.name,
                "security_id": f"SEC-{symbol}",
            }
            for symbol in symbols
        }

    def get_candles(self, symbols: list[str], interval: str | None = None, lookback: int | None = None) -> dict[str, Any]:
        _ = interval, lookback
        latest = self._now_fn() - timedelta(minutes=5, seconds=self.candle_age)
        candles = [
            {
                "timestamp": (latest - timedelta(minutes=idx * 5)).isoformat(),
                "interval": interval or "5minute",
                "open": 100,
                "high": 101,
                "low": 99,
                "close": 100 + idx,
            }
            for idx in range(self.candle_count)
        ]
        return {symbol: {"symbol": symbol, "source": self.name, "interval": interval or "5minute", "candles": candles} for symbol in symbols}


def _cfg(**overrides):
    base = {
        "trading_mode": "PAPER",
        "allow_live_trading": False,
        "dhan_live_order_enabled": False,
        "zerodha_market_data_enabled": True,
        "zerodha_api_key": "kite-key",
        "zerodha_access_token": "kite-token",
        "zerodha_use_websocket": False,
        "zerodha_use_rest_backup": True,
        "zerodha_ltp_stale_seconds": 5,
        "zerodha_candle_stale_seconds": 1800,
        "monitor_ltp_soft_stale_seconds": 5,
        "monitor_ltp_hard_stale_seconds": 15,
        "paper_stale_monitor_auto_squareoff": True,
        "live_stale_monitor_auto_squareoff": False,
        "min_trade_ready_final30": 1,
        "min_trade_ready_candle_count": 5,
    }
    base.update(overrides)
    return SimpleNamespace(**base)


def _fake_zerodha_http(price: float = 100.0, now_fn=None):
    def fake(path, params=None, api_key=None, access_token=None, timeout=10):
        if path == "/quote/ltp":
            event = (now_fn() if now_fn else datetime.now(timezone.utc)) - timedelta(seconds=1)
            return {
                "status": "success",
                "data": {
                    "NSE:RELIANCE": {
                        "instrument_token": 738561,
                        "last_price": price,
                        "last_trade_time": event.isoformat(),
                    }
                },
            }
        if path.startswith("/instruments/historical/"):
            base = (now_fn() if now_fn else datetime.now(timezone.utc)).astimezone(timezone.utc)
            now = base - timedelta(minutes=5, seconds=1)
            candles = [
                [(now - timedelta(minutes=idx * 5)).isoformat(), 100 + idx, 101 + idx, 99 + idx, 100 + idx, 1000]
                for idx in range(4, -1, -1)
            ]
            return {"status": "success", "data": {"candles": candles}}
        return {"status": "success", "data": {}}

    return fake


def _save_reliance_token(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(storage, "DATA", tmp_path)
    storage.ensure()
    save_zerodha_instruments_cache(
        {"NSE:RELIANCE": {"exchange": "NSE", "tradingsymbol": "RELIANCE", "instrument_token": 738561}},
        now=datetime.now(timezone.utc),
    )


def _zerodha_provider(cfg=None, *, price: float = 100.0, now_fn=None):
    return ZerodhaMarketDataProvider(cfg or _cfg(), http_get_json=_fake_zerodha_http(price, now_fn=now_fn), now_fn=now_fn)


def test_dhan_stale_zerodha_fresh_router_selects_zerodha(monkeypatch, tmp_path) -> None:
    _save_reliance_token(monkeypatch, tmp_path)
    router = MarketDataRouter(
        [
            StaticProvider("dhan", kind=PRIMARY, priority=10, ltp_age=600, candle_age=900, now_fn=lambda: FIXED_ROUTER_NOW),
            _zerodha_provider(price=100.0, now_fn=lambda: FIXED_ROUTER_NOW),
        ],
        cfg=_cfg(),
        ltp_ttl_seconds=60,
        candle_ttl_seconds=300,
        exit_ltp_ttl_seconds=15,
        required_candle_count=5,
        now_fn=lambda: FIXED_ROUTER_NOW,
    )

    row = router.build_report(["RELIANCE"]).symbols[0]

    assert row.selected_ltp_source == "zerodha"
    assert row.selected_candle_source == "zerodha"
    assert row.usable_for_entry is True


def test_dhan_fresh_zerodha_missing_router_selects_dhan(monkeypatch, tmp_path) -> None:
    _save_reliance_token(monkeypatch, tmp_path)
    cfg = _cfg(zerodha_use_rest_backup=False, zerodha_use_websocket=False)
    router = MarketDataRouter(
        [StaticProvider("dhan", kind=PRIMARY, priority=10), ZerodhaMarketDataProvider(cfg)],
        cfg=cfg,
        ltp_ttl_seconds=60,
        candle_ttl_seconds=300,
        exit_ltp_ttl_seconds=15,
        required_candle_count=5,
    )

    row = router.build_report(["RELIANCE"]).symbols[0]

    assert row.selected_ltp_source == "dhan"
    assert row.selected_candle_source == "dhan"


def test_both_dhan_and_zerodha_stale_blocks(monkeypatch, tmp_path) -> None:
    _save_reliance_token(monkeypatch, tmp_path)
    cfg = _cfg(zerodha_use_rest_backup=False, zerodha_use_websocket=False)
    router = MarketDataRouter(
        [StaticProvider("dhan", kind=PRIMARY, priority=10, ltp_age=600, candle_age=900), ZerodhaMarketDataProvider(cfg)],
        cfg=cfg,
        ltp_ttl_seconds=60,
        candle_ttl_seconds=300,
        exit_ltp_ttl_seconds=15,
        required_candle_count=5,
    )

    report = router.build_report(["RELIANCE"])

    assert report.data_router_status == TRUE_EXTERNAL_PROVIDER_BLOCKER
    assert TRUE_EXTERNAL_PROVIDER_BLOCKER in report.external_blockers


def test_dhan_zerodha_disagreement_blocks_entry(monkeypatch, tmp_path) -> None:
    _save_reliance_token(monkeypatch, tmp_path)
    router = MarketDataRouter(
        [StaticProvider("dhan", kind=PRIMARY, priority=10, ltp=100.0), _zerodha_provider(price=102.0)],
        cfg=_cfg(),
        ltp_ttl_seconds=60,
        candle_ttl_seconds=300,
        exit_ltp_ttl_seconds=15,
        required_candle_count=5,
        disagreement_bps=50,
    )

    row = router.build_report(["RELIANCE"]).symbols[0]

    assert row.provider_disagreement is True
    assert row.blocker == PRICE_DISAGREEMENT_BLOCK_ENTRY


def test_websocket_ingest_ltp_does_not_authorize_normal_protection(monkeypatch, tmp_path) -> None:
    _save_reliance_token(monkeypatch, tmp_path)
    now = datetime.now(timezone.utc)
    ingest_zerodha_ltp_ticks([{"instrument_token": 738561, "last_price": 100.0}], {738561: "RELIANCE"}, now=now)
    cfg = _cfg(zerodha_use_websocket=True, zerodha_use_rest_backup=False)
    router = MarketDataRouter(
        [ZerodhaMarketDataProvider(cfg, now_fn=lambda: now)],
        cfg=cfg,
        ltp_ttl_seconds=60,
        candle_ttl_seconds=300,
        exit_ltp_ttl_seconds=15,
    )

    report = router.build_report(["RELIANCE"])
    out = evaluate_open_position_protection(
        [{"symbol": "RELIANCE", "status": "OPEN", "mode": "PAPER", "stop_loss": 99.0, "target": 103.0}],
        report,
        cfg=cfg,
    )

    assert report.symbols[0].selected_ltp_source == "zerodha_ws"
    assert report.symbols[0].exit_quote.use_allowed_for_normal_exit is False
    assert report.symbols[0].exit_quote.rejection_reason == "LTP_EVENT_TIMESTAMP_AMBIGUOUS"
    assert out["status"] == "HARD_STALE_FAILSAFE"
    assert out["positions"][0]["protection_level"] == "TEMPORARILY_UNPROTECTED"


def test_open_position_dhan_stale_zerodha_stale_selects_squareoff(monkeypatch, tmp_path) -> None:
    _save_reliance_token(monkeypatch, tmp_path)
    now = datetime.now(timezone.utc)
    ingest_zerodha_ltp_ticks([{"instrument_token": 738561, "last_price": 100.0}], {738561: "RELIANCE"}, now=now - timedelta(seconds=30))
    cfg = _cfg(zerodha_use_websocket=True, zerodha_use_rest_backup=False)
    router = MarketDataRouter(
        [StaticProvider("dhan", kind=PRIMARY, priority=10, ltp_age=30, candle_age=900), ZerodhaMarketDataProvider(cfg, now_fn=lambda: now)],
        cfg=cfg,
        ltp_ttl_seconds=60,
        candle_ttl_seconds=300,
        exit_ltp_ttl_seconds=15,
    )

    out = evaluate_open_position_protection(
        [{"symbol": "RELIANCE", "status": "OPEN", "mode": "PAPER", "stop_loss": 99.0, "target": 103.0}],
        router.build_report(["RELIANCE"]),
        cfg=cfg,
    )

    assert out["status"] == "HARD_STALE_FAILSAFE"
    assert out["next_action"] == "PAPER_STALE_MONITOR_SQUAREOFF"
    assert out["squareoff_live_allowed"] is False


def test_final30_readiness_passes_with_zerodha_backup(monkeypatch, tmp_path) -> None:
    _save_reliance_token(monkeypatch, tmp_path)
    router = MarketDataRouter(
        [
            StaticProvider("dhan", kind=PRIMARY, priority=10, ltp_age=600, candle_age=900, now_fn=lambda: FIXED_ROUTER_NOW),
            _zerodha_provider(price=100.0, now_fn=lambda: FIXED_ROUTER_NOW),
        ],
        cfg=_cfg(),
        ltp_ttl_seconds=60,
        candle_ttl_seconds=300,
        exit_ltp_ttl_seconds=15,
        required_candle_count=5,
        now_fn=lambda: FIXED_ROUTER_NOW,
    )
    report = router.build_report(["RELIANCE"])

    out = final30_trade_data_status(
        ["RELIANCE"],
        _cfg(),
        security_map={"RELIANCE": "738561"},
        allow_security_lookup=False,
        router_report=report,
    )

    assert out["final30_trade_data_status"] == "FINAL30_TRADE_DATA_READY"
    assert out["trade_data_ready_count"] == 1
    assert out["market_data_router"]["selected_ltp_sources"] == {"RELIANCE": "zerodha"}


def test_paper_watch_displays_selected_source_zerodha_without_hang(monkeypatch, tmp_path) -> None:
    _save_reliance_token(monkeypatch, tmp_path)
    router = MarketDataRouter(
        [StaticProvider("dhan", kind=PRIMARY, priority=10, ltp_age=600, candle_age=900), _zerodha_provider(price=100.0)],
        cfg=_cfg(),
        ltp_ttl_seconds=60,
        candle_ttl_seconds=300,
        exit_ltp_ttl_seconds=15,
        required_candle_count=5,
    )
    report = router.build_report(["RELIANCE"])

    assert "RELIANCE=zerodha" in paper_watch._source_map_text(report.selected_ltp_sources)
    assert report.no_full_scan is True
