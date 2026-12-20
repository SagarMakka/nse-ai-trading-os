from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app import storage


def _setup_storage(monkeypatch, tmp_path):
    monkeypatch.setattr(storage, "DATA", tmp_path)
    storage.ensure()


def _position(symbol="INFY", **overrides):
    row = {
        "mode": "PAPER",
        "source": "PAPER",
        "status": "OPEN",
        "symbol": symbol,
    }
    row.update(overrides)
    return row


def test_active_rest_fallback_cache_is_selected_between_tick_and_global_ltp(monkeypatch, tmp_path):
    _setup_storage(monkeypatch, tmp_path)
    monkeypatch.setenv("ACTIVE_POSITION_REST_FALLBACK_ENABLED", "true")
    from app.open_position_fresh_data import ActivePositionRestFallbackCache
    from app.position_manager import _select_sl_target_price

    now = datetime.now(timezone.utc).isoformat()
    storage.write_json("dhan_ltp_cache.json", {"timestamp": now, "prices": {"INFY": 100.0}, "price_timestamps": {"INFY": now}})
    ActivePositionRestFallbackCache().write_price(
        "INFY",
        101.25,
        event_timestamp=now,
        received_at=now,
        event_timestamp_source="PROVIDER_EVENT_TIME",
        event_timestamp_ambiguous=False,
    )

    price, source, active_ctx, rest_ctx, ltp_ctx, _candle_ctx = _select_sl_target_price("INFY", {"INFY": 100.0})

    assert price is None
    assert source == "TYPED_EXIT_QUOTE_REQUIRED"
    assert active_ctx["fresh"] is False
    assert rest_ctx["fresh"] is True
    assert ltp_ctx["fresh"] is False


def test_active_rest_fallback_cache_is_ignored_when_feature_disabled(monkeypatch, tmp_path):
    _setup_storage(monkeypatch, tmp_path)
    monkeypatch.delenv("ACTIVE_POSITION_REST_FALLBACK_ENABLED", raising=False)
    from app.open_position_fresh_data import ActivePositionRestFallbackCache
    from app.position_manager import _select_sl_target_price

    now = datetime.now(timezone.utc).isoformat()
    storage.write_json("dhan_ltp_cache.json", {"timestamp": now, "prices": {"INFY": 100.0}, "price_timestamps": {"INFY": now}})
    ActivePositionRestFallbackCache().write_price("INFY", 101.25, fetched_at=now)

    price, source, _active_ctx, rest_ctx, _ltp_ctx, _candle_ctx = _select_sl_target_price("INFY", {"INFY": 100.0})

    assert price is None
    assert source == "TYPED_EXIT_QUOTE_REQUIRED"
    assert rest_ctx["source"] == "ACTIVE_REST_FALLBACK_DISABLED"


def test_stale_active_rest_fallback_uses_global_ltp(monkeypatch, tmp_path):
    _setup_storage(monkeypatch, tmp_path)
    monkeypatch.setenv("ACTIVE_POSITION_REST_FALLBACK_ENABLED", "true")
    from app.open_position_fresh_data import ActivePositionRestFallbackCache
    from app.position_manager import _select_sl_target_price

    stale = (datetime.now(timezone.utc) - timedelta(seconds=10)).isoformat()
    now = datetime.now(timezone.utc).isoformat()
    storage.write_json("dhan_ltp_cache.json", {"timestamp": now, "prices": {"INFY": 100.5}, "price_timestamps": {"INFY": now}})
    ActivePositionRestFallbackCache().write_price("INFY", 101.25, fetched_at=stale)

    price, source, _active_ctx, rest_ctx, _ltp_ctx, _candle_ctx = _select_sl_target_price("INFY", {"INFY": 100.5})

    assert price is None
    assert source == "TYPED_EXIT_QUOTE_REQUIRED"
    assert rest_ctx["fresh"] is False


def test_bounded_rest_fallback_is_disabled_by_default(monkeypatch, tmp_path):
    _setup_storage(monkeypatch, tmp_path)
    monkeypatch.delenv("ACTIVE_POSITION_REST_FALLBACK_ENABLED", raising=False)
    from app.open_position_fresh_data import BoundedOpenPositionRestFallback

    calls = {"count": 0}

    def provider(_symbols):
        calls["count"] += 1
        return {"INFY": 101.0}

    fallback = BoundedOpenPositionRestFallback(provider=provider, positions_loader=lambda: [_position()])

    result = fallback.refresh_if_allowed()

    assert result["status"] == "DISABLED"
    assert calls["count"] == 0


def test_bounded_rest_fallback_uses_open_paper_symbols_only(monkeypatch, tmp_path):
    _setup_storage(monkeypatch, tmp_path)
    from app.open_position_fresh_data import ACTIVE_REST_FALLBACK_CACHE_FILE, BoundedOpenPositionRestFallback

    seen = {"symbols": None}

    def provider(symbols):
        seen["symbols"] = symbols
        return {"INFY": 101.0}

    fallback = BoundedOpenPositionRestFallback(
        provider=provider,
        positions_loader=lambda: [
            _position("INFY"),
            _position("TCS", status="CLOSED"),
            _position("RELIANCE", mode="LIVE", source="LIVE"),
            _position("BAD SYMBOL"),
        ],
        enabled=True,
    )

    result = fallback.refresh_if_allowed()
    cache = storage.read_json(ACTIVE_REST_FALLBACK_CACHE_FILE, {})

    assert result["status"] == "OK"
    assert seen["symbols"] == ["INFY"]
    assert cache["prices"]["INFY"]["ltp"] == 101.0


def test_bounded_rest_fallback_respects_one_request_per_second(monkeypatch, tmp_path):
    _setup_storage(monkeypatch, tmp_path)
    from app.open_position_fresh_data import BoundedOpenPositionRestFallback

    clock = {"now": 20.0}
    calls = {"count": 0}

    def provider(_symbols):
        calls["count"] += 1
        return {"INFY": 101.0}

    fallback = BoundedOpenPositionRestFallback(
        provider=provider,
        positions_loader=lambda: [_position()],
        enabled=True,
        clock=lambda: clock["now"],
    )

    assert fallback.refresh_if_allowed()["status"] == "OK"
    assert fallback.refresh_if_allowed()["status"] == "RATE_LIMITED"
    clock["now"] = 20.99
    assert fallback.refresh_if_allowed()["status"] == "RATE_LIMITED"
    clock["now"] = 21.0
    assert fallback.refresh_if_allowed()["status"] == "OK"
    assert calls["count"] == 2
