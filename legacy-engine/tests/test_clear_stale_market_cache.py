from __future__ import annotations

from types import SimpleNamespace

from app import storage


def _cfg(**overrides):
    base = {
        "trading_mode": "PAPER",
        "allow_live_trading": False,
        "dhan_live_order_enabled": False,
    }
    base.update(overrides)
    return SimpleNamespace(**base)


def test_clear_stale_market_cache_quarantines_only_market_cache(monkeypatch, tmp_path):
    monkeypatch.setattr(storage, "DATA", tmp_path)
    storage.ensure()
    import scripts.clear_stale_market_cache as clear

    monkeypatch.setattr(clear, "load_config", lambda: _cfg())
    storage.write_json("dhan_ltp_cache.json", {"prices": {"RELIANCE": 1}})
    storage.write_json("dhan_candle_cache.json", {"RELIANCE": {"candles": [{"close": 1}]}})
    storage.write_json("dhan_market_snapshot.json", {"provider_status": "CACHE_FALLBACK"})
    storage.write_json("dhan_provider_state.json", {"provider_block_reason": "STALE"})
    storage.write_json("orders.json", [{"order_id": "KEEP"}])
    storage.write_json("positions.json", [{"order_id": "KEEP", "status": "CLOSED"}])
    storage.write_json("trade_journal.json", [{"order_id": "KEEP"}])

    out = clear.quarantine_market_cache("2026-06-05")

    assert out["ok"] is True
    assert out["orders_positions_trade_history_touched"] is False
    assert storage.read_json("orders.json", [])[0]["order_id"] == "KEEP"
    assert storage.read_json("positions.json", [])[0]["order_id"] == "KEEP"
    assert storage.read_json("trade_journal.json", [])[0]["order_id"] == "KEEP"
    assert storage.read_json("dhan_ltp_cache.json", {})["status"] == "QUARANTINED_STALE_MARKET_CACHE"
    archive = storage.read_json(out["archive"], {})
    assert archive["files"]["dhan_ltp_cache.json"]["prices"]["RELIANCE"] == 1


def test_clear_stale_market_cache_blocks_unsafe_live_flags(monkeypatch, tmp_path):
    monkeypatch.setattr(storage, "DATA", tmp_path)
    storage.ensure()
    import scripts.clear_stale_market_cache as clear

    monkeypatch.setattr(clear, "load_config", lambda: _cfg(allow_live_trading=True))
    out = clear.quarantine_market_cache("2026-06-05")

    assert out["ok"] is False
    assert out["status"] == "SAFETY_BLOCKER_LIVE_FLAGS"
    assert out["live_flags"]["allow_live_trading"] is True
