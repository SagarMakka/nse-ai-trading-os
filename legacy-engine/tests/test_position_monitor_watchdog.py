from __future__ import annotations
from datetime import datetime, timezone

import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from app import storage


def _freeze_ltp_freshness_time(monkeypatch):
    fixed = datetime(2026, 7, 10, 7, 0, tzinfo=timezone.utc)
    import app.symbol_ltp_freshness as freshness

    class FrozenDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return fixed.astimezone(tz) if tz else fixed.replace(tzinfo=None)

        @classmethod
        def fromisoformat(cls, value):
            return datetime.fromisoformat(value)

    monkeypatch.setattr(freshness, "datetime", FrozenDateTime)
    return fixed


def _cfg(**overrides):
    base = {
        "trading_mode": "PAPER",
        "allow_live_trading": False,
        "dhan_live_order_enabled": False,
        "dhan_exchange_segment": "NSE_EQ",
    }
    base.update(overrides)
    return SimpleNamespace(**base)


def _setup(monkeypatch, tmp_path):
    monkeypatch.setattr(storage, "DATA", tmp_path)
    storage.ensure()
    today = datetime.now(timezone.utc).astimezone(ZoneInfo("Asia/Kolkata")).date().isoformat()
    storage.write_json(
        "daily_state.json",
        {"date": today, "trades": 0, "paper_trades": 0, "realized_pnl": 0.0},
    )
    import app.position_monitor as pm

    monkeypatch.setattr(pm, "load_config", lambda: _cfg())
    monkeypatch.setattr(pm, "calendar_status", lambda _segment="NSE_EQ": {"market_open": True, "calendar_status": "MARKET_OPEN"})
    return pm


def _open_position():
    return {
        "order_id": "PAPER-TEST",
        "mode": "PAPER",
        "status": "OPEN",
        "symbol": "INFY",
        "direction": "BUY",
        "entry_price": 100.0,
        "stop_loss": 99.0,
        "target": 102.0,
        "quantity": 1,
        "opened_at": (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat(),
    }


def test_no_open_positions_monitor_not_required(monkeypatch, tmp_path):
    pm = _setup(monkeypatch, tmp_path)

    health = pm.fast_monitor_health()

    assert health["fast_monitor_status"] == "NO_OPEN_POSITIONS"
    assert health["monitor_blocking_new_entries"] is False
    assert health["open_positions_count"] == 0


def test_no_open_positions_monitor_not_required_during_market_open_validation(monkeypatch, tmp_path):
    pm = _setup(monkeypatch, tmp_path)

    health = pm.fast_monitor_health(market_open=True)

    assert health["fast_monitor_status"] == "NO_OPEN_POSITIONS"
    assert health["monitor_blocking_new_entries"] is False
    assert health["monitor_owner_status"] != "MONITOR_OWNER_NOT_ACTIVE"


def test_open_position_fresh_heartbeat_ok(monkeypatch, tmp_path):
    pm = _setup(monkeypatch, tmp_path)
    storage.write_json("positions.json", [_open_position()])
    now_dt = datetime.now(timezone.utc)
    now = now_dt.isoformat()
    storage.write_json(
        pm.HEARTBEAT_FILE,
        {
            "timestamp": now,
            "monitor_active": True,
            "loop_interval_seconds": 0.5,
            "last_check_at": now,
            "last_checked_positions_count": 1,
            "open_positions_count": 1,
            "status": "FAST_MONITOR_READY",
            "ltp_fresh": True,
            "open_position_symbols_monitored": ["INFY"],
        },
    )

    health = pm.fast_monitor_health()

    assert health["fast_monitor_status"] == "FAST_MONITOR_READY"
    assert health["monitor_blocking_new_entries"] is False
    assert health["fast_monitor_loop_interval_seconds"] == 0.5
    assert health["open_position_symbols_monitored"] == ["INFY"]


def test_open_position_stale_heartbeat_blocks_new_entries(monkeypatch, tmp_path):
    pm = _setup(monkeypatch, tmp_path)
    storage.write_json("positions.json", [_open_position()])
    old = (datetime.now(timezone.utc) - timedelta(seconds=30)).isoformat()
    storage.write_json(
        pm.HEARTBEAT_FILE,
        {
            "timestamp": old,
            "monitor_active": True,
            "loop_interval_seconds": 0.5,
            "last_check_at": old,
            "last_checked_positions_count": 1,
            "open_positions_count": 1,
            "status": "FAST_MONITOR_READY",
        },
    )

    health = pm.fast_monitor_health()

    assert health["fast_monitor_status"] == "FAST_MONITOR_STALE"
    assert health["monitor_blocking_new_entries"] is True
    assert health["monitor_block_reason"] == "FAST_MONITOR_STALE"


def test_open_position_missing_heartbeat_blocks_new_entries(monkeypatch, tmp_path):
    pm = _setup(monkeypatch, tmp_path)
    storage.write_json("positions.json", [_open_position()])

    health = pm.fast_monitor_health()

    assert health["fast_monitor_status"] == "FAST_MONITOR_STALE"
    assert health["monitor_blocking_new_entries"] is True
    assert health["monitor_block_reason"] == "FAST_MONITOR_STALE"


def test_paper_entry_preflight_blocks_stale_monitor_without_order_or_live_path(monkeypatch, tmp_path):
    pm = _setup(monkeypatch, tmp_path)
    storage.write_json("positions.json", [_open_position()])
    old = (datetime.now(timezone.utc) - timedelta(seconds=30)).isoformat()
    storage.write_json(pm.HEARTBEAT_FILE, {"timestamp": old, "monitor_active": True, "loop_interval_seconds": 0.5, "last_check_at": old, "status": "FAST_MONITOR_READY"})

    from app.paper_broker import place_order

    out = place_order(
        {"candidate_id": "CAND-MONITOR-STALE", "symbol": "RELIANCE", "direction": "BUY", "entry_price": 100.0, "stop_loss": 99.0, "target": 102.0, "strategy": "TEST"},
        {"quantity": 1, "risk_per_share": 1.0},
    )

    assert out["blocked"] is True
    assert out["entry_rejected_reason"] == "FAST_MONITOR_STALE"
    assert out["real_broker_order_path_called"] is False
    assert out["credentials_printed"] is False
    assert storage.read_json("orders.json", []) == []


def test_position_monitor_status_safety_flags_unchanged(monkeypatch, tmp_path, capsys):
    _setup(monkeypatch, tmp_path)
    import scripts.position_monitor_loop as cli

    monkeypatch.setattr(cli, "load_config", lambda: _cfg())

    assert cli.main(["--status"]) == 0
    out = json.loads(capsys.readouterr().out)

    assert out["trading_mode"] == "PAPER"
    assert out["LIVE_NOT_ALLOWED"] is True
    assert out["live_order_enabled"] is False
    assert out["allow_live_trading"] is False
    assert out["real_broker_order_path_called"] is False
    assert out["credentials_printed"] is False


def test_position_monitor_fails_safe_when_ltp_missing_even_if_candle_cache_has_gap(monkeypatch, tmp_path):
    pm = _setup(monkeypatch, tmp_path)
    storage.write_json("orders.json", [{"order_id": "CANDLE-GAP", "mode": "PAPER", "symbol": "INFY", "status": "FILLED"}])
    storage.write_json("positions.json", [_open_position() | {"order_id": "CANDLE-GAP"}])
    now_dt = datetime.now(timezone.utc)
    now = now_dt.isoformat()
    storage.write_json("dhan_ltp_cache.json", {"timestamp": now, "prices": {}})
    storage.write_json(
        "dhan_candle_cache.json",
        {
            "timestamp": now,
            "INFY": {
                "fetched_at": now,
                "interval": "5minute",
                "candles": [{"timestamp": (now_dt - timedelta(minutes=6)).isoformat(), "high": 100.5, "low": 98.4, "close": 98.8}],
            },
        },
    )

    heartbeat = pm.run_position_check(loop_interval_seconds=2)
    positions = storage.read_json("positions.json", [])

    assert heartbeat["status"] == "FAST_MONITOR_PROVIDER_FAILED"
    assert heartbeat["loop_interval_seconds"] == 0.5
    assert positions[0]["status"] == "OPEN"
    assert positions[0]["last_sl_check_source"] == "ROUTER_EXIT_QUOTE_UNUSABLE"


def test_open_position_monitor_target_interval_is_half_second(monkeypatch, tmp_path):
    pm = _setup(monkeypatch, tmp_path)
    storage.write_json("positions.json", [_open_position()])
    monkeypatch.setattr(pm, "update_positions", lambda prices, exit_quotes=None: {"closed_positions": [], "open_positions": [_open_position()]})

    heartbeat = pm.run_position_check(loop_interval_seconds=2)

    assert heartbeat["status"] == "FAST_MONITOR_PROVIDER_FAILED"
    assert heartbeat["loop_interval_seconds"] == 0.5
    assert heartbeat["monitor_blocking_new_entries"] is True


def test_fast_monitor_uses_only_open_position_symbols(monkeypatch, tmp_path):
    pm = _setup(monkeypatch, tmp_path)
    storage.write_json("positions.json", [_open_position()])
    now = datetime.now(timezone.utc).isoformat()
    storage.write_json(
        "dhan_ltp_cache.json",
        {
            "timestamp": now,
            "prices": {"INFY": 100.5, "RELIANCE": 999.0},
            "price_timestamps": {"INFY": now, "RELIANCE": now},
        },
    )
    captured = {}

    def fake_update(prices, exit_quotes=None):
        captured["prices"] = prices
        captured["exit_quotes"] = exit_quotes
        return {"closed_positions": [], "open_positions": [_open_position() | {"ltp_fresh": True, "last_sl_check_source": "LTP"}]}

    monkeypatch.setattr(pm, "update_positions", fake_update)

    heartbeat = pm.run_position_check()

    assert captured["prices"] == {"INFY": 100.5}
    assert heartbeat["checked_open_position_symbols"] == ["INFY"]


def test_fast_monitor_refreshes_missing_open_position_ltp(monkeypatch, tmp_path):
    pm = _setup(monkeypatch, tmp_path)
    storage.write_json("positions.json", [_open_position()])
    now = datetime.now(timezone.utc).isoformat()
    storage.write_json("dhan_ltp_cache.json", {"timestamp": now, "prices": {"RELIANCE": 999.0}})
    captured = {}
    refresh_calls = []

    def fake_ltp_snapshot(symbols, cfg, force_refresh=False):
        refresh_calls.append((list(symbols), force_refresh))
        storage.write_json(
            "dhan_ltp_cache.json",
            {
                "timestamp": now,
                "prices": {"INFY": 100.5, "RELIANCE": 999.0},
                "price_timestamps": {"INFY": now, "RELIANCE": now},
            },
        )
        return {"provider_status": "LIVE_DHAN", "returned_symbols_count": len(symbols), "cache_age_seconds": 0}

    def fake_update(prices, exit_quotes=None):
        captured["prices"] = prices
        captured["exit_quotes"] = exit_quotes
        return {"closed_positions": [], "open_positions": [_open_position() | {"ltp_fresh": True, "last_sl_check_source": "LTP"}]}

    import app.dhan_market_data as dhan

    monkeypatch.setattr(dhan, "get_dhan_ltp_snapshot", fake_ltp_snapshot)
    monkeypatch.setattr(pm, "update_positions", fake_update)

    heartbeat = pm.run_position_check()

    assert refresh_calls == [(["INFY"], True)]
    assert captured["prices"] == {"INFY": 100.5}
    assert heartbeat["open_position_ltp_refresh"]["status"] == "LIVE_DHAN"
    assert heartbeat["checked_open_position_symbols"] == ["INFY"]


def test_fast_monitor_ltp_refresh_preserves_locked_final30_scope(monkeypatch, tmp_path):
    pm = _setup(monkeypatch, tmp_path)
    storage.write_json("positions.json", [_open_position()])
    storage.write_json("final_30_today.json", {"final_30_symbols": ["INFY", "TCS", "RELIANCE"]})
    now = datetime.now(timezone.utc).isoformat()
    storage.write_json("dhan_ltp_cache.json", {"timestamp": now, "prices": {"RELIANCE": 999.0}})
    refresh_calls = []

    def fake_ltp_snapshot(symbols, cfg, force_refresh=False):
        refresh_calls.append((list(symbols), force_refresh))
        storage.write_json(
            "dhan_ltp_cache.json",
            {
                "timestamp": now,
                "prices": {"INFY": 100.5, "TCS": 3000.0, "RELIANCE": 999.0},
                "price_timestamps": {"INFY": now, "TCS": now, "RELIANCE": now},
            },
        )
        return {"provider_status": "LIVE_DHAN", "returned_symbols_count": len(symbols), "cache_age_seconds": 0}

    import app.dhan_market_data as dhan

    monkeypatch.setattr(dhan, "get_dhan_ltp_snapshot", fake_ltp_snapshot)
    monkeypatch.setattr(pm, "update_positions", lambda prices, exit_quotes=None: {"closed_positions": [], "open_positions": [_open_position() | {"ltp_fresh": True, "last_sl_check_source": "LTP"}]})

    heartbeat = pm.run_position_check()

    assert refresh_calls == [(["INFY", "TCS", "RELIANCE"], True)]
    assert heartbeat["open_position_ltp_refresh"]["requested_symbols_count"] == 3


def test_fast_monitor_refreshes_when_locked_final30_symbol_missing(monkeypatch, tmp_path):
    pm = _setup(monkeypatch, tmp_path)
    storage.write_json("positions.json", [_open_position()])
    storage.write_json("final_30_today.json", {"final_30_symbols": ["INFY", "TCS"]})
    now = datetime.now(timezone.utc).isoformat()
    storage.write_json("dhan_ltp_cache.json", {"timestamp": now, "prices": {"INFY": 100.5}, "price_timestamps": {"INFY": now}})
    refresh_calls = []

    def fake_ltp_snapshot(symbols, cfg, force_refresh=False):
        refresh_calls.append((list(symbols), force_refresh))
        storage.write_json(
            "dhan_ltp_cache.json",
            {
                "timestamp": now,
                "prices": {"INFY": 100.5, "TCS": 3000.0},
                "price_timestamps": {"INFY": now, "TCS": now},
            },
        )
        return {"provider_status": "LIVE_DHAN", "returned_symbols_count": len(symbols), "cache_age_seconds": 0}

    import app.dhan_market_data as dhan

    monkeypatch.setattr(dhan, "get_dhan_ltp_snapshot", fake_ltp_snapshot)
    monkeypatch.setattr(pm, "update_positions", lambda prices, exit_quotes=None: {"closed_positions": [], "open_positions": [_open_position() | {"ltp_fresh": True, "last_sl_check_source": "LTP"}]})

    heartbeat = pm.run_position_check()

    assert refresh_calls == [(["INFY", "TCS"], True)]
    assert heartbeat["open_position_ltp_refresh"]["requested_symbols_count"] == 2


def _write_position_for_exit(position):
    storage.write_json("orders.json", [{"order_id": position["order_id"], "mode": "PAPER", "symbol": position["symbol"], "status": "FILLED"}])
    storage.write_json("positions.json", [position])


def _write_ltp_cache(symbol: str = "INFY", price: float = 100.5, *, timestamp: str | None = None, include_symbol_timestamp: bool = True):
    ts = timestamp or datetime.now(timezone.utc).isoformat()
    payload = {"timestamp": ts, "prices": {symbol: price}}
    if include_symbol_timestamp:
        payload["price_timestamps"] = {symbol: ts}
        payload["price_received_timestamps"] = {symbol: datetime.now(timezone.utc).isoformat()}
        payload["price_timestamp_sources"] = {symbol: "DHAN_LAST_TRADE_TIME"}
        payload["price_timestamp_ambiguous"] = {symbol: False}
    storage.write_json("dhan_ltp_cache.json", payload)
    return ts


def _typed_exit_quote(symbol: str, price: float, timestamp: str | None = None) -> dict:
    ts = timestamp or datetime.now(timezone.utc).isoformat()
    return {
        "symbol": symbol,
        "price": price,
        "evidence_type": "LTP",
        "disagreement_status": "CONSENSUS_OK",
        "source": "dhan",
        "event_timestamp": ts,
        "received_timestamp": ts,
        "event_timestamp_source": "OFFLINE_FIXTURE_EVENT_TIME",
        "event_timestamp_ambiguous": False,
        "evidence_id": f"fixture:{symbol}:{ts}:{price}",
        "freshness": True,
        "use_allowed_for_normal_exit": True,
        "rejection_reason": None,
    }


def test_symbol_ltp_freshness_rejects_stale_symbol_timestamp(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)
    from app.position_manager import _latest_ltp_context

    now = _freeze_ltp_freshness_time(monkeypatch)
    stale = (now - timedelta(seconds=600)).isoformat()
    storage.write_json(
        "dhan_ltp_cache.json",
        {
            "timestamp": now.isoformat(),
            "prices": {"INFY": 98.9},
            "price_timestamps": {"INFY": stale},
            "price_received_timestamps": {"INFY": now.isoformat()},
            "price_timestamp_sources": {"INFY": "DHAN_LAST_TRADE_TIME"},
            "price_timestamp_ambiguous": {"INFY": False},
        },
    )

    ctx = _latest_ltp_context("INFY", {"INFY": 98.9})

    assert ctx["fresh"] is False
    assert ctx["freshness_reason"] == "SYMBOL_LTP_STALE"
    assert ctx["global_timestamp"] == now.isoformat()


def test_symbol_ltp_freshness_rejects_missing_symbol_timestamp(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)
    from app.position_manager import _latest_ltp_context

    now = datetime.now(timezone.utc).isoformat()
    storage.write_json("dhan_ltp_cache.json", {"timestamp": now, "prices": {"INFY": 98.9}})

    ctx = _latest_ltp_context("INFY", {"INFY": 98.9})

    assert ctx["fresh"] is False
    assert ctx["freshness_reason"] == "SYMBOL_LTP_TIMESTAMP_MISSING"
    assert ctx["timestamp"] is None


def test_symbol_ltp_freshness_accepts_fresh_symbol_timestamp(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)
    from app.position_manager import _latest_ltp_context

    now = _write_ltp_cache("INFY", 98.9)

    ctx = _latest_ltp_context("INFY", {"INFY": 98.9})

    assert ctx["fresh"] is True
    assert ctx["freshness_reason"] == "SYMBOL_LTP_FRESH"
    assert ctx["timestamp"] == now


def test_position_manager_does_not_exit_on_stale_symbol_ltp(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)
    from app.position_manager import update_positions

    pos = _open_position() | {"order_id": "STALE-LTP"}
    _write_position_for_exit(pos)
    now = _freeze_ltp_freshness_time(monkeypatch)
    stale = (now - timedelta(seconds=600)).isoformat()
    storage.write_json(
        "dhan_ltp_cache.json",
        {
            "timestamp": now.isoformat(),
            "prices": {"INFY": 98.5},
            "price_timestamps": {"INFY": stale},
            "price_received_timestamps": {"INFY": now.isoformat()},
            "price_timestamp_sources": {"INFY": "DHAN_LAST_TRADE_TIME"},
            "price_timestamp_ambiguous": {"INFY": False},
        },
    )

    out = update_positions({"INFY": 98.5})
    stored = storage.read_json("positions.json", [])[0]

    assert out["closed_positions"] == []
    assert stored["status"] == "OPEN"
    assert stored["last_sl_check_status"] == "TYPED_EXIT_QUOTE_REQUIRED"
    assert stored["ltp_fresh"] is False
    assert stored["ltp_freshness_reason"] == "SYMBOL_LTP_STALE"


def test_position_monitor_refreshes_stale_or_missing_symbol_timestamp(monkeypatch, tmp_path):
    pm = _setup(monkeypatch, tmp_path)
    now = datetime.now(timezone.utc)
    stale = (now - timedelta(seconds=600)).isoformat()
    storage.write_json(
        "dhan_ltp_cache.json",
        {
            "timestamp": now.isoformat(),
            "prices": {"INFY": 100.5},
            "price_timestamps": {"INFY": stale},
        },
    )

    assert pm._open_position_ltp_refresh_needed(["INFY"]) is True

    storage.write_json("dhan_ltp_cache.json", {"timestamp": now.isoformat(), "prices": {"INFY": 100.5}})

    assert pm._open_position_ltp_refresh_needed(["INFY"]) is True


def test_buy_stop_loss_triggers_paper_exit(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)
    from app.position_manager import update_positions

    pos = _open_position() | {"order_id": "BUY-SL"}
    _write_position_for_exit(pos)
    _write_ltp_cache("INFY", 98.9)

    out = update_positions(
        {"INFY": 98.9},
        exit_quotes={"INFY": _typed_exit_quote("INFY", 98.9)},
    )
    closed = out["closed_positions"][0]

    assert closed["status"] == "CLOSED"
    assert closed["exit_reason"] == "STOP_LOSS_GAP"
    assert closed["paper_only"] is True
    assert closed["expected_stop_or_target"] == 99.0
    assert closed["trigger_ltp"] == 98.9


def test_buy_target_triggers_paper_exit(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)
    from app.position_manager import update_positions

    pos = _open_position() | {"order_id": "BUY-TARGET"}
    _write_position_for_exit(pos)
    _write_ltp_cache("INFY", 102.5)

    out = update_positions(
        {"INFY": 102.5},
        exit_quotes={"INFY": _typed_exit_quote("INFY", 102.5)},
    )
    closed = out["closed_positions"][0]

    assert closed["status"] == "CLOSED"
    assert closed["exit_reason"] == "TARGET"
    assert closed["expected_stop_or_target"] == 102.0


def test_sell_stop_loss_triggers_paper_exit(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)
    from app.position_manager import update_positions

    pos = _open_position() | {"order_id": "SELL-SL", "direction": "SELL", "stop_loss": 101.0, "target": 98.0}
    _write_position_for_exit(pos)
    _write_ltp_cache("INFY", 101.2)

    out = update_positions(
        {"INFY": 101.2},
        exit_quotes={"INFY": _typed_exit_quote("INFY", 101.2)},
    )
    closed = out["closed_positions"][0]

    assert closed["status"] == "CLOSED"
    assert closed["exit_reason"] == "STOP_LOSS_GAP"
    assert closed["expected_stop_or_target"] == 101.0


def test_sell_target_triggers_paper_exit(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)
    from app.position_manager import update_positions

    pos = _open_position() | {"order_id": "SELL-TARGET", "direction": "SELL", "stop_loss": 101.0, "target": 98.0}
    _write_position_for_exit(pos)
    _write_ltp_cache("INFY", 97.8)

    out = update_positions(
        {"INFY": 97.8},
        exit_quotes={"INFY": _typed_exit_quote("INFY", 97.8)},
    )
    closed = out["closed_positions"][0]

    assert closed["status"] == "CLOSED"
    assert closed["exit_reason"] == "TARGET"
    assert closed["expected_stop_or_target"] == 98.0


def test_duplicate_exit_is_blocked(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)
    from app.position_manager import update_positions

    pos = _open_position() | {"order_id": "DUP", "exit_request_id": "DUP:STOP_LOSS"}
    _write_position_for_exit(pos)
    _write_ltp_cache("INFY", 98.0)

    out = update_positions({"INFY": 98.0})
    stored = storage.read_json("positions.json", [])[0]

    assert out["closed_positions"] == []
    assert out["duplicate_exit_attempts_blocked"] == 1
    assert stored["status"] == "OPEN"
    assert stored["duplicate_exit_block_reason"] == "DUPLICATE_EXIT_BLOCKED"


def test_exit_pending_position_does_not_exit_twice(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)
    from app.position_manager import update_positions

    pos = _open_position() | {"order_id": "PENDING", "status": "EXIT_PENDING"}
    _write_position_for_exit(pos)
    _write_ltp_cache("INFY", 98.0)

    out = update_positions({"INFY": 98.0})
    stored = storage.read_json("positions.json", [])[0]

    assert out["closed_positions"] == []
    assert out["duplicate_exit_attempts_blocked"] == 1
    assert stored["status"] == "EXIT_PENDING"


def test_stale_ltp_for_open_position_blocks_new_entries(monkeypatch, tmp_path):
    pm = _setup(monkeypatch, tmp_path)
    storage.write_json("positions.json", [_open_position()])
    now = datetime.now(timezone.utc).isoformat()
    storage.write_json(
        pm.HEARTBEAT_FILE,
        {
            "timestamp": now,
            "monitor_active": True,
            "loop_interval_seconds": 0.5,
            "last_check_at": now,
            "open_positions_count": 1,
            "status": "FAST_MONITOR_PROVIDER_FAILED",
            "ltp_fresh": False,
            "stale_ltp_symbols": ["INFY"],
        },
    )

    health = pm.fast_monitor_health()

    assert health["fast_monitor_status"] == "FAST_MONITOR_PROVIDER_FAILED"
    assert health["monitor_blocking_new_entries"] is True
    assert health["monitor_block_reason"] == "FAST_MONITOR_PROVIDER_FAILED"


def test_dhan_rate_limit_blocks_new_entries(monkeypatch, tmp_path):
    pm = _setup(monkeypatch, tmp_path)
    storage.write_json("positions.json", [_open_position()])
    now = datetime.now(timezone.utc).isoformat()
    storage.write_json(
        pm.HEARTBEAT_FILE,
        {
            "timestamp": now,
            "monitor_active": True,
            "loop_interval_seconds": 1.0,
            "last_check_at": now,
            "open_positions_count": 1,
            "status": "FAST_MONITOR_DHAN_RATE_LIMITED",
            "ltp_fresh": False,
        },
    )

    health = pm.fast_monitor_health()

    assert health["fast_monitor_status"] == "FAST_MONITOR_DHAN_RATE_LIMITED"
    assert health["monitor_blocking_new_entries"] is True


def test_restart_with_open_position_resumes_monitor(monkeypatch, tmp_path):
    pm = _setup(monkeypatch, tmp_path)
    storage.write_json("positions.json", [_open_position()])
    _write_ltp_cache("INFY", 100.5)

    heartbeat = pm.run_position_check()

    assert heartbeat["last_checked_positions_count"] == 1
    assert heartbeat["checked_open_position_symbols"] == ["INFY"]
    assert heartbeat["loop_interval_seconds"] == 0.5


def test_eod_force_close_overrides_normal_exit(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)
    from app.position_manager import force_close_open_paper_positions

    opened_at = datetime.now(timezone.utc) - timedelta(hours=1)
    today = opened_at.astimezone(ZoneInfo("Asia/Kolkata")).date().isoformat()
    pos = _open_position() | {"order_id": "EOD", "opened_at": opened_at.isoformat()}
    _write_position_for_exit(pos)

    out = force_close_open_paper_positions(
        reason="EOD_FORCE_CLOSE",
        target_date=today,
        exit_quotes={"INFY": _typed_exit_quote("INFY", 100.2)},
    )
    stored = storage.read_json("positions.json", [])[0]

    assert out["ok"] is True
    assert stored["status"] == "CLOSED"
    assert stored["exit_reason"] == "EOD_FORCE_CLOSE"
    assert stored["paper_only"] is True
