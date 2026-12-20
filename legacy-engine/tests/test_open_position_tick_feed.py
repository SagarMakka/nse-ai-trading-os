from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app import storage


def _freeze_position_manager_time(monkeypatch):
    fixed = datetime(2026, 7, 10, 7, 0, tzinfo=timezone.utc)
    import app.position_manager as pm
    import app.candle_evidence as candle_evidence

    class FrozenDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return fixed.astimezone(tz) if tz else fixed.replace(tzinfo=None)

        @classmethod
        def fromisoformat(cls, value):
            return datetime.fromisoformat(value)

    monkeypatch.setattr(pm, "datetime", FrozenDateTime)
    monkeypatch.setattr(candle_evidence, "datetime", FrozenDateTime)
    return fixed


def _setup_storage(monkeypatch, tmp_path):
    monkeypatch.setattr(storage, "DATA", tmp_path)
    storage.ensure()


def _position(symbol="INFY", **overrides):
    row = {
        "order_id": f"ORD-{symbol}",
        "mode": "PAPER",
        "source": "PAPER",
        "status": "OPEN",
        "symbol": symbol,
        "direction": "BUY",
        "entry_price": 100.0,
        "stop_loss": 99.0,
        "target": 102.0,
        "quantity": 1,
        "opened_at": (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat(),
        "real_broker_order_path_called": False,
        "credentials_printed": False,
    }
    row.update(overrides)
    return row


class FakeStreamClient:
    def __init__(self):
        self.subscribed = []
        self.unsubscribed = []
        self.callback = None

    def subscribe(self, symbols, callback):
        self.subscribed.append(list(symbols))
        self.callback = callback

    def unsubscribe(self, symbols):
        self.unsubscribed.append(list(symbols))


def test_disabled_by_default_does_not_start_or_write_cache(monkeypatch, tmp_path):
    _setup_storage(monkeypatch, tmp_path)
    monkeypatch.delenv("ACTIVE_POSITION_TICK_FEED_ENABLED", raising=False)
    from app.open_position_tick_feed import ACTIVE_TICK_CACHE_FILE, OpenPositionTickFeedEngine

    client = FakeStreamClient()
    engine = OpenPositionTickFeedEngine(stream_client=client, positions_loader=lambda: [_position()])

    result = engine.sync_subscriptions()

    assert result["started"] is False
    assert client.subscribed == []
    assert not (tmp_path / ACTIVE_TICK_CACHE_FILE).exists()


def test_no_open_positions_causes_no_subscription(monkeypatch, tmp_path):
    _setup_storage(monkeypatch, tmp_path)
    from app.open_position_tick_feed import OpenPositionTickFeedEngine

    client = FakeStreamClient()
    engine = OpenPositionTickFeedEngine(stream_client=client, positions_loader=lambda: [], enabled=True)

    result = engine.sync_subscriptions()

    assert result["started"] is False
    assert result["subscribed"] == []
    assert client.subscribed == []


def test_enabled_without_stream_client_does_not_claim_connected(monkeypatch, tmp_path):
    _setup_storage(monkeypatch, tmp_path)
    from app.open_position_tick_feed import OpenPositionTickFeedEngine, TickFeedStatus

    engine = OpenPositionTickFeedEngine(positions_loader=lambda: [_position()], enabled=True)

    result = engine.sync_subscriptions()

    assert result["started"] is False
    assert result["status"] == TickFeedStatus.DISCONNECTED
    assert result["real_feed_connected"] is False
    assert result["targets"] == ["INFY"]
    assert result["subscribed"] == []


def test_only_open_paper_positions_are_subscription_targets(monkeypatch, tmp_path):
    _setup_storage(monkeypatch, tmp_path)
    from app.open_position_tick_feed import open_paper_position_symbols

    positions = [
        _position("INFY"),
        _position("TCS", status="CLOSED"),
        _position("RELIANCE", mode="LIVE", source="LIVE"),
        _position("SBIN", mode="SIM", source="SIM"),
        _position("BAD SYMBOL"),
        {"status": "OPEN", "mode": "PAPER", "symbol": ""},
    ]

    assert open_paper_position_symbols(positions) == ["INFY"]


def test_max_active_symbols_cap_is_enforced(monkeypatch, tmp_path):
    _setup_storage(monkeypatch, tmp_path)
    from app.open_position_tick_feed import open_paper_position_symbols

    positions = [_position(f"SYM{i}") for i in range(5)]

    assert open_paper_position_symbols(positions, max_symbols=3) == ["SYM0", "SYM1", "SYM2"]


def test_fake_tick_updates_active_cache(monkeypatch, tmp_path):
    _setup_storage(monkeypatch, tmp_path)
    from app.open_position_tick_feed import ACTIVE_TICK_CACHE_FILE, OpenPositionTickFeedEngine

    engine = OpenPositionTickFeedEngine(positions_loader=lambda: [_position()], enabled=True)
    row = engine.on_tick({"symbol": "INFY", "ltp": 101.25, "sequence": 7})
    cache = storage.read_json(ACTIVE_TICK_CACHE_FILE, {})

    assert row["ltp"] == 101.25
    assert cache["ticks"]["INFY"]["source"] == "ACTIVE_POSITION_TICK_FEED"
    assert cache["ticks"]["INFY"]["sequence"] == 7


def test_fresh_tick_is_selected_for_sl_target_source(monkeypatch, tmp_path):
    _setup_storage(monkeypatch, tmp_path)
    monkeypatch.setenv("ACTIVE_POSITION_TICK_FEED_ENABLED", "true")
    from app.open_position_tick_feed import OpenPositionTickCache
    from app.position_manager import _select_sl_target_price

    now_dt = datetime.now(timezone.utc)
    now = now_dt.isoformat()
    OpenPositionTickCache().write_tick(
        "INFY",
        101.5,
        event_timestamp=now,
        received_at=now,
        event_timestamp_source="DHAN_LIVE_LTT",
        event_timestamp_ambiguous=False,
    )
    storage.write_json(
        "dhan_ltp_cache.json",
        {
            "timestamp": now,
            "prices": {"INFY": 100.0},
            "price_timestamps": {"INFY": now},
            "price_received_timestamps": {"INFY": now},
            "price_timestamp_sources": {"INFY": "DHAN_LAST_TRADE_TIME"},
            "price_timestamp_ambiguous": {"INFY": False},
        },
    )

    price, source, active_ctx, _rest_ctx, ltp_ctx, _candle_ctx = _select_sl_target_price("INFY", {"INFY": 100.0})

    assert price is None
    assert source == "TYPED_EXIT_QUOTE_REQUIRED"
    assert active_ctx["fresh"] is True
    assert ltp_ctx["fresh"] is True


def test_fresh_tick_cache_is_ignored_when_feature_disabled(monkeypatch, tmp_path):
    _setup_storage(monkeypatch, tmp_path)
    monkeypatch.delenv("ACTIVE_POSITION_TICK_FEED_ENABLED", raising=False)
    from app.open_position_tick_feed import OpenPositionTickCache
    from app.position_manager import _select_sl_target_price

    now_dt = datetime.now(timezone.utc)
    now = now_dt.isoformat()
    OpenPositionTickCache().write_tick("INFY", 101.5, received_at=now)
    storage.write_json("dhan_ltp_cache.json", {"timestamp": now, "prices": {"INFY": 100.0}, "price_timestamps": {"INFY": now}})

    price, source, active_ctx, _rest_ctx, _ltp_ctx, _candle_ctx = _select_sl_target_price("INFY", {"INFY": 100.0})

    assert price is None
    assert source == "TYPED_EXIT_QUOTE_REQUIRED"
    assert active_ctx["source"] == "ACTIVE_TICK_DISABLED"


def test_stale_tick_is_ignored_and_global_ltp_used(monkeypatch, tmp_path):
    _setup_storage(monkeypatch, tmp_path)
    monkeypatch.setenv("ACTIVE_POSITION_TICK_FEED_ENABLED", "true")
    from app.open_position_tick_feed import OpenPositionTickCache
    from app.position_manager import _select_sl_target_price

    stale = (datetime.now(timezone.utc) - timedelta(seconds=10)).isoformat()
    now = datetime.now(timezone.utc).isoformat()
    OpenPositionTickCache().write_tick("INFY", 105.0, received_at=stale)
    storage.write_json("dhan_ltp_cache.json", {"timestamp": now, "prices": {"INFY": 100.5}, "price_timestamps": {"INFY": now}})

    price, source, active_ctx, _rest_ctx, _ltp_ctx, _candle_ctx = _select_sl_target_price("INFY", {"INFY": 100.5})

    assert price is None
    assert source == "TYPED_EXIT_QUOTE_REQUIRED"
    assert active_ctx["fresh"] is False


def test_malformed_tick_does_not_crash(monkeypatch, tmp_path):
    _setup_storage(monkeypatch, tmp_path)
    from app.open_position_tick_feed import OpenPositionTickFeedEngine

    engine = OpenPositionTickFeedEngine(enabled=True)

    assert engine.on_tick({"symbol": "BAD SYMBOL", "ltp": "nope"}) is None


def test_feed_client_exception_does_not_break_position_check(monkeypatch, tmp_path):
    _setup_storage(monkeypatch, tmp_path)
    import app.position_monitor as pm

    storage.write_json("positions.json", [_position()])
    now = datetime.now(timezone.utc).isoformat()
    storage.write_json("dhan_ltp_cache.json", {"timestamp": now, "prices": {"INFY": 100.5}, "price_timestamps": {"INFY": now}})

    class BrokenEngine:
        def sync_subscriptions(self):
            raise RuntimeError("feed unavailable")

    monkeypatch.setattr(pm, "OpenPositionTickFeedEngine", lambda: BrokenEngine())

    heartbeat = pm.run_position_check(loop_interval_seconds=1.0)

    assert heartbeat["tick_feed_status"]["status"] == "ERROR"
    assert heartbeat["monitor_active"] is True


def test_subscription_updates_when_positions_change(monkeypatch, tmp_path):
    _setup_storage(monkeypatch, tmp_path)
    from app.open_position_tick_feed import OpenPositionTickFeedEngine

    positions = [_position("INFY")]
    client = FakeStreamClient()
    engine = OpenPositionTickFeedEngine(stream_client=client, positions_loader=lambda: positions, enabled=True)

    first = engine.sync_subscriptions()
    positions.append(_position("TCS"))
    second = engine.sync_subscriptions()

    assert first["added"] == ["INFY"]
    assert second["added"] == ["TCS"]
    assert second["subscribed"] == ["INFY", "TCS"]


def test_unsubscribe_removed_or_closed_symbols(monkeypatch, tmp_path):
    _setup_storage(monkeypatch, tmp_path)
    from app.open_position_tick_feed import OpenPositionTickFeedEngine

    positions = [_position("INFY"), _position("TCS")]
    client = FakeStreamClient()
    engine = OpenPositionTickFeedEngine(stream_client=client, positions_loader=lambda: positions, enabled=True)
    engine.sync_subscriptions()

    positions[:] = [_position("INFY")]
    result = engine.sync_subscriptions()

    assert result["removed"] == ["TCS"]
    assert client.unsubscribed[-1] == ["TCS"]


def test_position_manager_prefers_active_tick_over_global_ltp(monkeypatch, tmp_path):
    _setup_storage(monkeypatch, tmp_path)
    monkeypatch.setenv("ACTIVE_POSITION_TICK_FEED_ENABLED", "true")
    from app.open_position_tick_feed import OpenPositionTickCache
    from app.position_manager import update_positions

    now = datetime.now(timezone.utc).isoformat()
    storage.write_json("orders.json", [{"order_id": "ORD-INFY", "mode": "PAPER", "symbol": "INFY", "status": "FILLED"}])
    storage.write_json("positions.json", [_position("INFY")])
    storage.write_json("dhan_ltp_cache.json", {"timestamp": now, "prices": {"INFY": 100.0}, "price_timestamps": {"INFY": now}})
    OpenPositionTickCache().write_tick(
        "INFY",
        102.5,
        event_timestamp=now,
        received_at=now,
        event_timestamp_source="DHAN_LIVE_LTT",
        event_timestamp_ambiguous=False,
    )

    from app.market_data_router import ActivePositionTickMarketDataProvider, MarketDataRouter

    quote = MarketDataRouter(
        [ActivePositionTickMarketDataProvider()],
        now_fn=lambda: datetime.now(timezone.utc),
    ).build_report(["INFY"], include_candles=False).symbols[0].exit_quote

    update_positions({"INFY": 100.0}, exit_quotes={"INFY": quote})
    pos = storage.read_json("positions.json", [])[0]

    assert pos["status"] == "CLOSED"
    assert pos["exit_reason"] == "TARGET"
    assert pos["last_sl_check_source"] == "ROUTER_EXIT_QUOTE:active_position_tick"
    assert pos["exit_quote_event_timestamp_source"] == "DHAN_LIVE_LTT"


def test_position_manager_does_not_fall_back_to_raw_global_ltp_when_tick_stale(monkeypatch, tmp_path):
    _setup_storage(monkeypatch, tmp_path)
    monkeypatch.setenv("ACTIVE_POSITION_TICK_FEED_ENABLED", "true")
    from app.open_position_tick_feed import OpenPositionTickCache
    from app.position_manager import update_positions

    stale = (datetime.now(timezone.utc) - timedelta(seconds=10)).isoformat()
    now = datetime.now(timezone.utc).isoformat()
    storage.write_json("orders.json", [{"order_id": "ORD-INFY", "mode": "PAPER", "symbol": "INFY", "status": "FILLED"}])
    storage.write_json("positions.json", [_position("INFY")])
    storage.write_json("dhan_ltp_cache.json", {"timestamp": now, "prices": {"INFY": 102.5}, "price_timestamps": {"INFY": now}})
    OpenPositionTickCache().write_tick("INFY", 100.0, received_at=stale)

    update_positions({"INFY": 102.5})
    pos = storage.read_json("positions.json", [])[0]

    assert pos["status"] == "OPEN"
    assert pos["last_sl_check_source"] == "TYPED_EXIT_QUOTE_REQUIRED"


def test_position_manager_does_not_use_untyped_candle_for_irreversible_exit(monkeypatch, tmp_path):
    _setup_storage(monkeypatch, tmp_path)
    import app.position_manager as pm

    now_dt = _freeze_position_manager_time(monkeypatch)
    now = now_dt.isoformat()
    storage.write_json("orders.json", [{"order_id": "ORD-INFY", "mode": "PAPER", "symbol": "INFY", "status": "FILLED"}])
    storage.write_json("positions.json", [_position("INFY", opened_at=(now_dt - timedelta(hours=1)).isoformat())])
    storage.write_json("dhan_ltp_cache.json", {"timestamp": now, "prices": {}})
    event = (now_dt - timedelta(minutes=6)).isoformat()
    storage.write_json("dhan_candle_cache.json", {"timestamp": now, "INFY": {"fetched_at": now, "interval": "5minute", "candles": [{"timestamp": event, "high": 102.5, "low": 100.0, "close": 102.2}]}})

    pm.update_positions({})
    pos = storage.read_json("positions.json", [])[0]

    assert pos["status"] == "OPEN"
    assert pos["last_sl_check_source"] == "TYPED_EXIT_QUOTE_REQUIRED"


def test_float_monitor_interval_supports_half_second(monkeypatch, tmp_path):
    _setup_storage(monkeypatch, tmp_path)
    import app.position_monitor as pm

    storage.write_json("positions.json", [])

    heartbeat = pm.run_position_check(loop_interval_seconds=0.5)

    assert heartbeat["loop_interval_seconds"] == 0.5


def test_evaluation_cadence_does_not_call_provider(monkeypatch, tmp_path):
    _setup_storage(monkeypatch, tmp_path)
    import app.position_monitor as pm

    storage.write_json("positions.json", [_position()])
    now = datetime.now(timezone.utc).isoformat()
    storage.write_json("dhan_ltp_cache.json", {"timestamp": now, "prices": {"INFY": 100.5}, "price_timestamps": {"INFY": now}})
    calls = {"updates": 0}

    def fake_update(prices, exit_quotes=None):
        calls["updates"] += 1
        assert prices == {"INFY": 100.5}
        assert isinstance(exit_quotes, dict)

    monkeypatch.setattr(pm, "update_positions", fake_update)
    monkeypatch.setattr(pm, "_maybe_sync_tick_feed", lambda: {"started": False, "status": "DISABLED"})

    heartbeat = pm.run_position_check(loop_interval_seconds=0.5)

    assert heartbeat["loop_interval_seconds"] == 0.5
    assert calls["updates"] == 1


def test_rest_fallback_limiter_respects_one_request_per_second(monkeypatch, tmp_path):
    _setup_storage(monkeypatch, tmp_path)
    from app.open_position_tick_feed import RestFallbackLimiter

    clock = {"now": 10.0}
    limiter = RestFallbackLimiter(clock=lambda: clock["now"])

    assert limiter.allow() is True
    assert limiter.allow() is False
    clock["now"] = 10.99
    assert limiter.allow() is False
    clock["now"] = 11.0
    assert limiter.allow() is True


def test_new_module_source_safety():
    import pathlib

    text = pathlib.Path("app/open_position_tick_feed.py").read_text()
    forbidden = [
        "broker" + "_router",
        "paper" + "_broker",
        "dhan" + "_broker",
        "place" + "_order",
        "live" + "_order",
        "risk" + "_engine",
        "allow" + "_live" + "_trading",
        "client" + "_id",
        "access" + "_token",
    ]

    assert not any(token in text for token in forbidden)
