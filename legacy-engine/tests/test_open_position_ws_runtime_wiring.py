from __future__ import annotations

# TEST-002: each collected case in this module explicitly receives only these
# validated child-command profiles; all other subprocess forms remain denied.
import pytest as _pytest_containment

pytestmark = _pytest_containment.mark.allow_subprocess('git')

import json
import os
import sys
import threading
import types
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any

import pytest
from app import storage


@pytest.fixture(autouse=True)
def _stop_test_dhan_ws_reader() -> Any:
    from app import position_monitor as pm

    missing = object()
    previous_websocket = sys.modules.get("websocket", missing)
    previous_bridge = pm._DHAN_WS_BRIDGE
    try:
        yield
    finally:
        pm._DHAN_WS_BRIDGE._stop_runtime()
        pm._DHAN_WS_BRIDGE = previous_bridge
        if previous_websocket is missing:
            sys.modules.pop("websocket", None)
        else:
            sys.modules["websocket"] = previous_websocket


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
        "opened_at": (datetime.now(timezone.utc) - timedelta(seconds=5)).isoformat(),
        "real_broker_order_path_called": False,
        "credentials_printed": False,
    }
    row.update(overrides)
    return row


def _ltp_cache(symbol: str, price: float) -> dict[str, Any]:
    received = datetime.now(timezone.utc)
    event = received - timedelta(seconds=1)
    return {
        "timestamp": received.isoformat(),
        "source": "DHAN_QUOTE",
        "prices": {symbol: price},
        "price_timestamps": {symbol: event.isoformat()},
        "price_received_timestamps": {symbol: received.isoformat()},
        "price_timestamp_sources": {symbol: "DHAN_LAST_TRADE_TIME"},
        "price_timestamp_ambiguous": {symbol: False},
    }


def _typed_exit_router(price: float = 98.0):
    from app.market_data_router import ExitQuote, MarketDataRouterReport, SymbolMarketReadiness

    quote_now = datetime.now(timezone.utc)
    exit_quote = ExitQuote(
        symbol="INFY",
        price=price,
        source="TEST_TYPED_EXIT_QUOTE",
        event_timestamp=quote_now - timedelta(seconds=1),
        received_timestamp=quote_now,
        age=1,
        freshness=True,
        use_allowed_for_normal_exit=True,
        reason="TEST_READER_FAILURE_FALLBACK",
        evidence_id=f"test:INFY:reader-failure:{price}",
        event_timestamp_source="PROVIDER_EVENT_TIME",
    )
    router_report = MarketDataRouterReport(
        trading_date=quote_now.date().isoformat(),
        generated_at=quote_now.isoformat(),
        symbols_requested=["INFY"],
        ready_for_entry_count=0,
        ready_for_exit_monitor_count=1,
        stale_ltp_count=0,
        missing_ltp_count=0,
        fresh_ltp_count=1,
        fresh_candle_count=0,
        stale_candle_count=0,
        missing_candle_count=0,
        provider_health=[],
        external_blockers=[],
        warnings=[],
        no_full_scan=True,
        data_router_status="READY",
        next_action="NO_ACTION_REQUIRED",
        symbols=[SymbolMarketReadiness(symbol="INFY", exit_quote=exit_quote, usable_for_exit_monitor=True)],
    )
    return SimpleNamespace(build_report=lambda symbols, include_candles=False: router_report)


class FakeWebSocket:
    def __init__(self):
        self.sent = []
        self.closed = False
        self._recv_data: list = []

    def send(self, payload):
        self.sent.append(payload)

    def close(self):
        self.closed = True

    def recv(self):
        if self._recv_data:
            return self._recv_data.pop(0)
        raise OSError("no more data")

    def add_recv_data(self, data):
        self._recv_data.append(data)


def _install_websocket_mock():
    if "websocket" in sys.modules:
        return
    mod = types.ModuleType("websocket")
    mod.create_connection = lambda url: FakeWebSocket()
    sys.modules["websocket"] = mod


def _clear_env_flags(monkeypatch):
    monkeypatch.delenv("ACTIVE_POSITION_TICK_FEED_ENABLED", raising=False)
    monkeypatch.delenv("ACTIVE_POSITION_DHAN_WS_ENABLED", raising=False)
    monkeypatch.delenv("ACTIVE_POSITION_TICK_STALE_SECONDS", raising=False)
    monkeypatch.delenv("ACTIVE_POSITION_MAX_SYMBOLS", raising=False)
    monkeypatch.delenv("DHAN_CLIENT_ID", raising=False)
    monkeypatch.delenv("DHAN_ACCESS_TOKEN", raising=False)
    monkeypatch.delenv("DHAN_LIVE_TICK_FEED_ENABLED", raising=False)


# =============================================================
# 1. Disabled by default does not construct/connect adapter
# =============================================================


def test_disabled_by_default_does_not_connect(monkeypatch, tmp_path):
    _setup_storage(monkeypatch, tmp_path)
    _clear_env_flags(monkeypatch)
    from app import position_monitor as pm

    pm._reset_dhan_ws_bridge()
    ws_calls: list[str] = []
    _install_websocket_mock()
    monkeypatch.setattr("websocket.create_connection", lambda url: (ws_calls.append(url), FakeWebSocket())[1])

    monkeypatch.setenv("ACTIVE_POSITION_TICK_FEED_ENABLED", "false")
    monkeypatch.setenv("ACTIVE_POSITION_DHAN_WS_ENABLED", "false")
    storage.write_json("positions.json", [_position("INFY")])

    result = pm._maybe_sync_dhan_ws_feed()

    assert result["status"] == "DISABLED"
    assert result["real_feed_connected"] is False
    assert ws_calls == []


# =============================================================
# 2. Tick feed enabled but Dhan WS disabled does not connect
# =============================================================


def test_tick_feed_enabled_only_does_not_connect(monkeypatch, tmp_path):
    _setup_storage(monkeypatch, tmp_path)
    _clear_env_flags(monkeypatch)
    from app import position_monitor as pm

    pm._reset_dhan_ws_bridge()
    ws_calls: list[str] = []
    _install_websocket_mock()
    monkeypatch.setattr("websocket.create_connection", lambda url: (ws_calls.append(url), FakeWebSocket())[1])

    monkeypatch.setenv("ACTIVE_POSITION_TICK_FEED_ENABLED", "true")
    monkeypatch.setenv("ACTIVE_POSITION_DHAN_WS_ENABLED", "false")
    storage.write_json("positions.json", [_position("INFY")])

    result = pm._maybe_sync_dhan_ws_feed()

    assert result["status"] == "DISABLED"
    assert ws_calls == []


# =============================================================
# 3. Dhan WS enabled but tick feed disabled does not connect
# =============================================================


def test_dhan_ws_enabled_only_does_not_connect(monkeypatch, tmp_path):
    _setup_storage(monkeypatch, tmp_path)
    _clear_env_flags(monkeypatch)
    from app import position_monitor as pm

    pm._reset_dhan_ws_bridge()
    ws_calls: list[str] = []
    _install_websocket_mock()
    monkeypatch.setattr("websocket.create_connection", lambda url: (ws_calls.append(url), FakeWebSocket())[1])

    monkeypatch.setenv("ACTIVE_POSITION_TICK_FEED_ENABLED", "false")
    monkeypatch.setenv("ACTIVE_POSITION_DHAN_WS_ENABLED", "true")
    storage.write_json("positions.json", [_position("INFY")])

    result = pm._maybe_sync_dhan_ws_feed()

    assert result["status"] == "DISABLED"
    assert ws_calls == []


# =============================================================
# 4. Both enabled with no open positions does not subscribe
# =============================================================


def test_both_enabled_no_positions_no_subscription(monkeypatch, tmp_path):
    _setup_storage(monkeypatch, tmp_path)
    _clear_env_flags(monkeypatch)
    from app import position_monitor as pm

    pm._reset_dhan_ws_bridge()
    _install_websocket_mock()
    monkeypatch.setattr("websocket.create_connection", lambda url: FakeWebSocket())

    monkeypatch.setenv("ACTIVE_POSITION_TICK_FEED_ENABLED", "true")
    monkeypatch.setenv("ACTIVE_POSITION_DHAN_WS_ENABLED", "true")
    monkeypatch.setenv("DHAN_CLIENT_ID", "test-client")
    monkeypatch.setenv("DHAN_ACCESS_TOKEN", "test-token")
    storage.write_json("positions.json", [])

    result = pm._maybe_sync_dhan_ws_feed()

    assert result.get("subscribed", []) == []


# =============================================================
# 5. Both enabled with open PAPER position subscribes only that
# =============================================================


def test_both_enabled_subscribes_open_paper_position(monkeypatch, tmp_path):
    _setup_storage(monkeypatch, tmp_path)
    _clear_env_flags(monkeypatch)
    from app import position_monitor as pm

    pm._reset_dhan_ws_bridge()
    _install_websocket_mock()
    monkeypatch.setattr("websocket.create_connection", lambda url: FakeWebSocket())

    monkeypatch.setenv("ACTIVE_POSITION_TICK_FEED_ENABLED", "true")
    monkeypatch.setenv("ACTIVE_POSITION_DHAN_WS_ENABLED", "true")
    monkeypatch.setenv("DHAN_CLIENT_ID", "test-client")
    monkeypatch.setenv("DHAN_ACCESS_TOKEN", "test-token")
    storage.write_json("positions.json", [_position("INFY")])

    result = pm._maybe_sync_dhan_ws_feed()

    assert result.get("subscribed") == ["INFY"]
    assert result.get("added") == ["INFY"]
    assert result.get("real_feed_connected") is True
    assert result["runtime_subscription_wiring_done"] is True
    assert result["ws_receive_loop_done"] is True
    assert result["production_1s_feed_active_now"] is True
    assert result["production_1s_feed_possible_when_enabled"] == "YES"


# =============================================================
# 6. Closed position ignored
# =============================================================


def test_closed_position_not_subscribed(monkeypatch, tmp_path):
    _setup_storage(monkeypatch, tmp_path)
    _clear_env_flags(monkeypatch)
    from app import position_monitor as pm

    pm._reset_dhan_ws_bridge()
    _install_websocket_mock()
    monkeypatch.setattr("websocket.create_connection", lambda url: FakeWebSocket())

    monkeypatch.setenv("ACTIVE_POSITION_TICK_FEED_ENABLED", "true")
    monkeypatch.setenv("ACTIVE_POSITION_DHAN_WS_ENABLED", "true")
    monkeypatch.setenv("DHAN_CLIENT_ID", "test-client")
    monkeypatch.setenv("DHAN_ACCESS_TOKEN", "test-token")
    storage.write_json("positions.json", [_position("INFY", status="CLOSED")])

    result = pm._maybe_sync_dhan_ws_feed()

    assert result.get("subscribed", []) == []
    assert result.get("targets", []) == []


# =============================================================
# 7. LIVE/non-paper position ignored
# =============================================================


def test_live_position_not_subscribed(monkeypatch, tmp_path):
    _setup_storage(monkeypatch, tmp_path)
    _clear_env_flags(monkeypatch)
    from app import position_monitor as pm

    pm._reset_dhan_ws_bridge()
    _install_websocket_mock()
    monkeypatch.setattr("websocket.create_connection", lambda url: FakeWebSocket())

    monkeypatch.setenv("ACTIVE_POSITION_TICK_FEED_ENABLED", "true")
    monkeypatch.setenv("ACTIVE_POSITION_DHAN_WS_ENABLED", "true")
    monkeypatch.setenv("DHAN_CLIENT_ID", "test-client")
    monkeypatch.setenv("DHAN_ACCESS_TOKEN", "test-token")
    storage.write_json("positions.json", [_position("INFY", mode="LIVE", source="LIVE")])

    result = pm._maybe_sync_dhan_ws_feed()

    assert result.get("subscribed", []) == []


# =============================================================
# 8. Multiple open PAPER symbols capped by max symbols
# =============================================================


def test_multiple_symbols_capped_by_max(monkeypatch, tmp_path):
    _setup_storage(monkeypatch, tmp_path)
    _clear_env_flags(monkeypatch)
    from app import position_monitor as pm

    pm._reset_dhan_ws_bridge()
    _install_websocket_mock()
    monkeypatch.setattr("websocket.create_connection", lambda url: FakeWebSocket())

    monkeypatch.setenv("ACTIVE_POSITION_TICK_FEED_ENABLED", "true")
    monkeypatch.setenv("ACTIVE_POSITION_DHAN_WS_ENABLED", "true")
    monkeypatch.setenv("ACTIVE_POSITION_MAX_SYMBOLS", "3")
    monkeypatch.setenv("DHAN_CLIENT_ID", "test-client")
    monkeypatch.setenv("DHAN_ACCESS_TOKEN", "test-token")
    positions = [_position(f"SYM{i}") for i in range(5)]
    storage.write_json("positions.json", positions)

    result = pm._maybe_sync_dhan_ws_feed()

    assert len(result.get("subscribed", [])) == 3
    assert result.get("subscribed") == ["SYM0", "SYM1", "SYM2"]


# =============================================================
# 9. Adapter connect called only once across repeated checks
# =============================================================


def test_connect_called_only_once(monkeypatch, tmp_path):
    _setup_storage(monkeypatch, tmp_path)
    _clear_env_flags(monkeypatch)
    from app import position_monitor as pm

    pm._reset_dhan_ws_bridge()
    connect_count: list[int] = [0]
    _install_websocket_mock()

    def counting_factory(url):
        connect_count[0] += 1
        return FakeWebSocket()

    monkeypatch.setattr("websocket.create_connection", counting_factory)

    monkeypatch.setenv("ACTIVE_POSITION_TICK_FEED_ENABLED", "true")
    monkeypatch.setenv("ACTIVE_POSITION_DHAN_WS_ENABLED", "true")
    monkeypatch.setenv("DHAN_CLIENT_ID", "test-client")
    monkeypatch.setenv("DHAN_ACCESS_TOKEN", "test-token")
    storage.write_json("positions.json", [_position("INFY")])

    pm._maybe_sync_dhan_ws_feed()
    pm._maybe_sync_dhan_ws_feed()
    pm._maybe_sync_dhan_ws_feed()

    assert connect_count[0] == 1


# =============================================================
# 10. Subscription sync adds new open symbol
# =============================================================


def test_sync_adds_new_open_symbol(monkeypatch, tmp_path):
    _setup_storage(monkeypatch, tmp_path)
    _clear_env_flags(monkeypatch)
    from app import position_monitor as pm

    pm._reset_dhan_ws_bridge()
    _install_websocket_mock()
    monkeypatch.setattr("websocket.create_connection", lambda url: FakeWebSocket())

    monkeypatch.setenv("ACTIVE_POSITION_TICK_FEED_ENABLED", "true")
    monkeypatch.setenv("ACTIVE_POSITION_DHAN_WS_ENABLED", "true")
    monkeypatch.setenv("DHAN_CLIENT_ID", "test-client")
    monkeypatch.setenv("DHAN_ACCESS_TOKEN", "test-token")
    storage.write_json("positions.json", [_position("INFY")])

    first = pm._maybe_sync_dhan_ws_feed()
    assert first.get("subscribed") == ["INFY"]

    storage.write_json("positions.json", [_position("INFY"), _position("TCS")])
    second = pm._maybe_sync_dhan_ws_feed()

    assert second.get("subscribed") == ["INFY", "TCS"]
    assert second.get("added") == ["TCS"]


# =============================================================
# 11. Subscription sync unsubscribes closed/removed symbol
# =============================================================


def test_sync_unsubscribes_closed_symbol(monkeypatch, tmp_path):
    _setup_storage(monkeypatch, tmp_path)
    _clear_env_flags(monkeypatch)
    from app import position_monitor as pm

    pm._reset_dhan_ws_bridge()
    _install_websocket_mock()
    monkeypatch.setattr("websocket.create_connection", lambda url: FakeWebSocket())

    monkeypatch.setenv("ACTIVE_POSITION_TICK_FEED_ENABLED", "true")
    monkeypatch.setenv("ACTIVE_POSITION_DHAN_WS_ENABLED", "true")
    monkeypatch.setenv("DHAN_CLIENT_ID", "test-client")
    monkeypatch.setenv("DHAN_ACCESS_TOKEN", "test-token")
    storage.write_json("positions.json", [_position("INFY"), _position("TCS")])

    pm._maybe_sync_dhan_ws_feed()
    storage.write_json("positions.json", [_position("INFY")])
    result = pm._maybe_sync_dhan_ws_feed()

    assert result.get("subscribed") == ["INFY"]
    assert result.get("removed") == ["TCS"]


def test_zero_open_positions_stops_existing_dhan_ws_runtime(monkeypatch, tmp_path):
    _setup_storage(monkeypatch, tmp_path)
    _clear_env_flags(monkeypatch)
    from app import position_monitor as pm

    pm._reset_dhan_ws_bridge()
    ws = FakeWebSocket()
    _install_websocket_mock()
    monkeypatch.setattr("websocket.create_connection", lambda url: ws)

    monkeypatch.setenv("ACTIVE_POSITION_TICK_FEED_ENABLED", "true")
    monkeypatch.setenv("ACTIVE_POSITION_DHAN_WS_ENABLED", "true")
    monkeypatch.setenv("DHAN_CLIENT_ID", "test-client")
    monkeypatch.setenv("DHAN_ACCESS_TOKEN", "test-token")
    storage.write_json("positions.json", [_position("INFY")])
    first = pm._maybe_sync_dhan_ws_feed()

    storage.write_json("positions.json", [])
    second = pm._maybe_sync_dhan_ws_feed()

    assert first.get("real_feed_connected") is True
    assert second["status"] == "NO_OPEN_POSITIONS"
    assert second["real_feed_connected"] is False
    assert ws.closed is True


def test_disabling_flags_stops_existing_dhan_ws_runtime(monkeypatch, tmp_path):
    _setup_storage(monkeypatch, tmp_path)
    _clear_env_flags(monkeypatch)
    from app import position_monitor as pm

    pm._reset_dhan_ws_bridge()
    ws = FakeWebSocket()
    _install_websocket_mock()
    monkeypatch.setattr("websocket.create_connection", lambda url: ws)

    monkeypatch.setenv("ACTIVE_POSITION_TICK_FEED_ENABLED", "true")
    monkeypatch.setenv("ACTIVE_POSITION_DHAN_WS_ENABLED", "true")
    monkeypatch.setenv("DHAN_CLIENT_ID", "test-client")
    monkeypatch.setenv("DHAN_ACCESS_TOKEN", "test-token")
    storage.write_json("positions.json", [_position("INFY")])
    pm._maybe_sync_dhan_ws_feed()

    monkeypatch.setenv("ACTIVE_POSITION_DHAN_WS_ENABLED", "false")
    result = pm._maybe_sync_dhan_ws_feed()

    assert result["status"] == "DISABLED"
    assert result["real_feed_connected"] is False
    assert ws.closed is True


def test_missing_credentials_after_connection_stops_runtime(monkeypatch, tmp_path):
    _setup_storage(monkeypatch, tmp_path)
    _clear_env_flags(monkeypatch)
    from app import position_monitor as pm

    pm._reset_dhan_ws_bridge()
    ws = FakeWebSocket()
    _install_websocket_mock()
    monkeypatch.setattr("websocket.create_connection", lambda url: ws)

    monkeypatch.setenv("ACTIVE_POSITION_TICK_FEED_ENABLED", "true")
    monkeypatch.setenv("ACTIVE_POSITION_DHAN_WS_ENABLED", "true")
    monkeypatch.setenv("DHAN_CLIENT_ID", "test-client")
    monkeypatch.setenv("DHAN_ACCESS_TOKEN", "test-token")
    storage.write_json("positions.json", [_position("INFY")])
    first = pm._maybe_sync_dhan_ws_feed()

    monkeypatch.delenv("DHAN_CLIENT_ID", raising=False)
    monkeypatch.delenv("DHAN_ACCESS_TOKEN", raising=False)
    second = pm._maybe_sync_dhan_ws_feed()

    assert first.get("real_feed_connected") is True
    assert second["status"] == "AUTH_MISSING"
    assert second["real_feed_connected"] is False
    assert ws.closed is True


# =============================================================
# 12. Adapter exception does not break run_position_check()
# =============================================================


def test_adapter_exception_does_not_break_run_position_check(monkeypatch, tmp_path):
    _setup_storage(monkeypatch, tmp_path)
    _clear_env_flags(monkeypatch)
    from app import position_monitor as pm

    pm._reset_dhan_ws_bridge()
    _install_websocket_mock()

    def broken_factory(url):
        raise RuntimeError("connection refused")

    monkeypatch.setattr("websocket.create_connection", broken_factory)

    monkeypatch.setenv("ACTIVE_POSITION_TICK_FEED_ENABLED", "true")
    monkeypatch.setenv("ACTIVE_POSITION_DHAN_WS_ENABLED", "true")
    storage.write_json("positions.json", [_position("INFY")])
    storage.write_json("dhan_ltp_cache.json", _ltp_cache("INFY", 100.5))
    storage.write_json("orders.json", [{"order_id": "ORD-INFY", "mode": "PAPER", "symbol": "INFY", "status": "FILLED"}])

    heartbeat = pm.run_position_check(loop_interval_seconds=1.0)

    assert heartbeat["monitor_active"] is True
    assert heartbeat["dhan_ws_tick_status"]["status"] != "DISABLED"
    assert heartbeat["status"] in ("FAST_MONITOR_READY", "NO_OPEN_POSITIONS")


# =============================================================
# 13. Missing credentials returns diagnostic but no crash
# =============================================================


def test_missing_credentials_does_not_crash(monkeypatch, tmp_path):
    _setup_storage(monkeypatch, tmp_path)
    _clear_env_flags(monkeypatch)
    from app import position_monitor as pm

    pm._reset_dhan_ws_bridge()
    _install_websocket_mock()
    monkeypatch.setattr("websocket.create_connection", lambda url: FakeWebSocket())

    monkeypatch.setenv("ACTIVE_POSITION_TICK_FEED_ENABLED", "true")
    monkeypatch.setenv("ACTIVE_POSITION_DHAN_WS_ENABLED", "true")
    storage.write_json("positions.json", [_position("INFY")])

    result = pm._maybe_sync_dhan_ws_feed()

    assert result["real_feed_connected"] is False
    assert isinstance(result.get("error"), str) or result["status"] != "CONNECTED"


# =============================================================
# 14. Missing security mapping skips symbol safely
# =============================================================


def test_missing_security_mapping_skips_symbol_safely(monkeypatch, tmp_path):
    _setup_storage(monkeypatch, tmp_path)
    _clear_env_flags(monkeypatch)
    from app import position_monitor as pm

    pm._reset_dhan_ws_bridge()
    _install_websocket_mock()
    monkeypatch.setattr("websocket.create_connection", lambda url: FakeWebSocket())

    monkeypatch.setenv("ACTIVE_POSITION_TICK_FEED_ENABLED", "true")
    monkeypatch.setenv("ACTIVE_POSITION_DHAN_WS_ENABLED", "true")
    storage.write_json("positions.json", [_position("INFY")])

    class AdapterNoSecurityMapping:
        enabled = True
        status = "CONNECTED"
        last_error = None
        subscribed_symbols = set()
        symbol_to_security_id = {}
        security_id_to_symbol = {}
        last_url_masked = None

        def subscribe(self, symbols, callback=None):
            return None

        def unsubscribe(self, symbols):
            return None

        def connect(self):
            self.status = "CONNECTED"
            return {"status": "CONNECTED", "connected": True, "subscribed": [], "url": None, "error": None}

        def status_snapshot(self):
            return {"status": self.status}

        def _close_client_quietly(self):
            pass

    monkeypatch.setattr(pm, "DhanLiveTickAdapter", lambda **kw: AdapterNoSecurityMapping())
    pm._reset_dhan_ws_bridge()

    result = pm._maybe_sync_dhan_ws_feed()

    assert isinstance(result, dict)
    assert result["status"] in ("CONNECTED", "DISCONNECTED", "DISABLED", "ERROR")


# =============================================================
# 15. No real WebSocket connection in tests
# =============================================================


def test_no_real_websocket_connection(monkeypatch, tmp_path):
    _setup_storage(monkeypatch, tmp_path)
    _clear_env_flags(monkeypatch)
    from app import position_monitor as pm

    pm._reset_dhan_ws_bridge()
    storage.write_json("positions.json", [_position("INFY")])

    result = pm._maybe_sync_dhan_ws_feed()

    assert result["status"] == "DISABLED"


# =============================================================
# 16. No real Dhan/API call in test
# =============================================================


def test_no_real_dhan_api_call():
    text = __import__("pathlib").Path("tests/test_open_position_ws_runtime_wiring.py").read_text()
    req_dot = "requests" + "."
    api_str = "api.dhan" + ".co"
    assert req_dot not in text
    assert api_str not in text


# =============================================================
# 17. Disabled default preserves old run_position_check behavior
# =============================================================


def test_disabled_default_preserves_old_behavior(monkeypatch, tmp_path):
    _setup_storage(monkeypatch, tmp_path)
    _clear_env_flags(monkeypatch)
    from app import position_monitor as pm

    pm._reset_dhan_ws_bridge()
    storage.write_json("positions.json", [_position("INFY")])
    storage.write_json("dhan_ltp_cache.json", _ltp_cache("INFY", 100.5))
    storage.write_json("orders.json", [{"order_id": "ORD-INFY", "mode": "PAPER", "symbol": "INFY", "status": "FILLED"}])

    heartbeat = pm.run_position_check(loop_interval_seconds=1.0)

    assert heartbeat["monitor_active"] is True
    assert "tick_feed_status" in heartbeat
    assert "dhan_ws_tick_status" in heartbeat
    assert heartbeat["dhan_ws_tick_status"]["status"] == "DISABLED"


# =============================================================
# 18. Position monitor still evaluates from cache if bridge fails
# =============================================================


def test_position_monitor_evaluates_with_cache_when_bridge_fails(monkeypatch, tmp_path):
    _setup_storage(monkeypatch, tmp_path)
    _clear_env_flags(monkeypatch)
    from app import position_monitor as pm

    pm._reset_dhan_ws_bridge()
    _install_websocket_mock()

    def broken_factory(url):
        raise RuntimeError("connection failed")

    monkeypatch.setattr("websocket.create_connection", broken_factory)

    monkeypatch.setenv("ACTIVE_POSITION_TICK_FEED_ENABLED", "true")
    monkeypatch.setenv("ACTIVE_POSITION_DHAN_WS_ENABLED", "true")
    storage.write_json("positions.json", [_position("INFY")])
    storage.write_json("dhan_ltp_cache.json", _ltp_cache("INFY", 98.0))
    storage.write_json("orders.json", [{"order_id": "ORD-INFY", "mode": "PAPER", "symbol": "INFY", "status": "FILLED"}])
    from app.market_data_router import ExitQuote, MarketDataRouterReport, SymbolMarketReadiness

    quote_now = datetime.now(timezone.utc)
    exit_quote = ExitQuote(
        symbol="INFY",
        price=98.0,
        source="TEST_TYPED_EXIT_QUOTE",
        event_timestamp=quote_now - timedelta(seconds=1),
        received_timestamp=quote_now,
        age=1,
        freshness=True,
        use_allowed_for_normal_exit=True,
        reason="TEST_READER_FAILURE_FALLBACK",
        evidence_id="test:INFY:reader-failure:98.0",
        event_timestamp_source="PROVIDER_EVENT_TIME",
    )
    router_report = MarketDataRouterReport(
        trading_date=quote_now.date().isoformat(),
        generated_at=quote_now.isoformat(),
        symbols_requested=["INFY"],
        ready_for_entry_count=0,
        ready_for_exit_monitor_count=1,
        stale_ltp_count=0,
        missing_ltp_count=0,
        fresh_ltp_count=1,
        fresh_candle_count=0,
        stale_candle_count=0,
        missing_candle_count=0,
        provider_health=[],
        external_blockers=[],
        warnings=[],
        no_full_scan=True,
        data_router_status="READY",
        next_action="NO_ACTION_REQUIRED",
        symbols=[SymbolMarketReadiness(symbol="INFY", exit_quote=exit_quote, usable_for_exit_monitor=True)],
    )
    monkeypatch.setattr(
        "app.market_data_router.create_default_market_data_router",
        lambda _cfg: SimpleNamespace(build_report=lambda symbols, include_candles=False: router_report),
    )

    heartbeat = pm.run_position_check(loop_interval_seconds=1.0)

    assert heartbeat["monitor_active"] is True
    position = storage.read_json("positions.json", [])[0]
    assert position["status"] == "CLOSED"
    assert position["last_sl_check_source"] == "ROUTER_EXIT_QUOTE:TEST_TYPED_EXIT_QUOTE"


def test_bridge_connect_exception_sanitizes_raw_dhan_url_and_credentials(monkeypatch, tmp_path):
    _setup_storage(monkeypatch, tmp_path)
    _clear_env_flags(monkeypatch)
    from app import position_monitor as pm
    from app.dhan_live_tick_adapter import DhanFeedCredentials, build_dhan_feed_url

    pm._reset_dhan_ws_bridge()
    _install_websocket_mock()
    credentials = DhanFeedCredentials(client_id="bridge-client-123", access_token="bridge-token-456")
    raw_url = build_dhan_feed_url(credentials)

    def broken_factory(_url):
        raise RuntimeError(f"factory failed for {raw_url} Authorization: Bearer bridge-token-456")

    monkeypatch.setattr("websocket.create_connection", broken_factory)
    monkeypatch.setenv("ACTIVE_POSITION_TICK_FEED_ENABLED", "true")
    monkeypatch.setenv("ACTIVE_POSITION_DHAN_WS_ENABLED", "true")
    monkeypatch.setenv("DHAN_CLIENT_ID", credentials.client_id)
    monkeypatch.setenv("DHAN_ACCESS_TOKEN", credentials.access_token)
    storage.write_json("positions.json", [_position("INFY")])

    result = pm._maybe_sync_dhan_ws_feed()

    assert result["status"] == "ERROR"
    assert "bridge-token-456" not in result["error"]
    assert "bridge-client-123" not in result["error"]
    assert raw_url not in result["error"]
    assert "wss://api-feed.dhan.co?<redacted>" in result["error"]
    assert "Bearer <redacted>" in result["error"]


# =============================================================
# 19. No data/.env diff (post-run check)
# =============================================================


def test_no_data_or_env_diff():
    import subprocess
    proc = subprocess.run(["git", "diff", "--cached", "--name-only", "--", "data", ".env", ".env.*"], check=True, capture_output=True, text=True)
    assert proc.stdout.strip() == ""


# =============================================================
# 20. Source safety: no broker/order/risk imports in bridge
# =============================================================


def test_bridge_source_safety():
    text = __import__("pathlib").Path("app/position_monitor.py").read_text()
    forbidden = [
        "broker" + "_router",
        "paper" + "_broker",
        "dhan" + "_broker",
        "place" + "_order",
        "live" + "_order",
        "risk" + "_engine",
        "allow" + "_live" + "_trading",
    ]
    assert not any(token in text for token in forbidden)


def test_test_file_source_safety():
    text = __import__("pathlib").Path("tests/test_open_position_ws_runtime_wiring.py").read_text()
    forbidden = [
        "broker" + "_router",
        "paper" + "_broker",
        "dhan" + "_broker",
        "place" + "_order",
        "live" + "_order",
        "risk" + "_engine",
        "allow" + "_live" + "_trading",
    ]
    assert not any(token in text for token in forbidden)


# =============================================================
# Reader wiring integration tests
# =============================================================


def test_reader_starts_when_both_flags_and_open_positions(monkeypatch, tmp_path):
    _setup_storage(monkeypatch, tmp_path)
    _clear_env_flags(monkeypatch)
    from app import position_monitor as pm

    pm._reset_dhan_ws_bridge()
    _install_websocket_mock()
    monkeypatch.setattr("websocket.create_connection", lambda url: FakeWebSocket())

    monkeypatch.setenv("ACTIVE_POSITION_TICK_FEED_ENABLED", "true")
    monkeypatch.setenv("ACTIVE_POSITION_DHAN_WS_ENABLED", "true")
    monkeypatch.setenv("DHAN_CLIENT_ID", "test-client")
    monkeypatch.setenv("DHAN_ACCESS_TOKEN", "test-token")
    storage.write_json("positions.json", [_position("INFY")])

    result = pm._maybe_sync_dhan_ws_feed()

    assert result["ws_receive_loop_done"] is True
    assert result["production_1s_feed_active_now"] is True
    assert result["production_1s_feed_possible_when_enabled"] == "YES"
    assert result["reader_started_at"] is not None


def test_zero_open_positions_stops_reader(monkeypatch, tmp_path):
    _setup_storage(monkeypatch, tmp_path)
    _clear_env_flags(monkeypatch)
    from app import position_monitor as pm

    pm._reset_dhan_ws_bridge()
    _install_websocket_mock()
    monkeypatch.setattr("websocket.create_connection", lambda url: FakeWebSocket())

    monkeypatch.setenv("ACTIVE_POSITION_TICK_FEED_ENABLED", "true")
    monkeypatch.setenv("ACTIVE_POSITION_DHAN_WS_ENABLED", "true")
    monkeypatch.setenv("DHAN_CLIENT_ID", "test-client")
    monkeypatch.setenv("DHAN_ACCESS_TOKEN", "test-token")
    storage.write_json("positions.json", [_position("INFY")])
    pm._maybe_sync_dhan_ws_feed()

    storage.write_json("positions.json", [])
    result = pm._maybe_sync_dhan_ws_feed()

    assert result["ws_receive_loop_done"] is False
    assert result["production_1s_feed_active_now"] is False


def test_disabling_flags_stops_reader(monkeypatch, tmp_path):
    _setup_storage(monkeypatch, tmp_path)
    _clear_env_flags(monkeypatch)
    from app import position_monitor as pm

    pm._reset_dhan_ws_bridge()
    _install_websocket_mock()
    monkeypatch.setattr("websocket.create_connection", lambda url: FakeWebSocket())

    monkeypatch.setenv("ACTIVE_POSITION_TICK_FEED_ENABLED", "true")
    monkeypatch.setenv("ACTIVE_POSITION_DHAN_WS_ENABLED", "true")
    monkeypatch.setenv("DHAN_CLIENT_ID", "test-client")
    monkeypatch.setenv("DHAN_ACCESS_TOKEN", "test-token")
    storage.write_json("positions.json", [_position("INFY")])
    pm._maybe_sync_dhan_ws_feed()

    monkeypatch.setenv("ACTIVE_POSITION_DHAN_WS_ENABLED", "false")
    result = pm._maybe_sync_dhan_ws_feed()

    assert result["ws_receive_loop_done"] is False
    assert result["production_1s_feed_active_now"] is False
    assert result["status"] == "DISABLED"


def test_missing_credentials_stops_reader(monkeypatch, tmp_path):
    _setup_storage(monkeypatch, tmp_path)
    _clear_env_flags(monkeypatch)
    from app import position_monitor as pm

    pm._reset_dhan_ws_bridge()
    _install_websocket_mock()
    monkeypatch.setattr("websocket.create_connection", lambda url: FakeWebSocket())

    monkeypatch.setenv("ACTIVE_POSITION_TICK_FEED_ENABLED", "true")
    monkeypatch.setenv("ACTIVE_POSITION_DHAN_WS_ENABLED", "true")
    monkeypatch.setenv("DHAN_CLIENT_ID", "test-client")
    monkeypatch.setenv("DHAN_ACCESS_TOKEN", "test-token")
    storage.write_json("positions.json", [_position("INFY")])
    pm._maybe_sync_dhan_ws_feed()

    monkeypatch.delenv("DHAN_CLIENT_ID", raising=False)
    monkeypatch.delenv("DHAN_ACCESS_TOKEN", raising=False)
    result = pm._maybe_sync_dhan_ws_feed()

    assert result["ws_receive_loop_done"] is False
    assert result["production_1s_feed_active_now"] is False
    assert result["status"] == "AUTH_MISSING"


def test_repeated_sync_does_not_create_duplicate_reader(monkeypatch, tmp_path):
    _setup_storage(monkeypatch, tmp_path)
    _clear_env_flags(monkeypatch)
    from app import position_monitor as pm

    pm._reset_dhan_ws_bridge()
    _install_websocket_mock()
    monkeypatch.setattr("websocket.create_connection", lambda url: FakeWebSocket())

    monkeypatch.setenv("ACTIVE_POSITION_TICK_FEED_ENABLED", "true")
    monkeypatch.setenv("ACTIVE_POSITION_DHAN_WS_ENABLED", "true")
    monkeypatch.setenv("DHAN_CLIENT_ID", "test-client")
    monkeypatch.setenv("DHAN_ACCESS_TOKEN", "test-token")
    storage.write_json("positions.json", [_position("INFY")])

    pm._maybe_sync_dhan_ws_feed()
    assert pm._DHAN_WS_BRIDGE._adapter is not None
    thread_id = id(pm._DHAN_WS_BRIDGE._adapter._reader_thread)

    pm._maybe_sync_dhan_ws_feed()
    pm._maybe_sync_dhan_ws_feed()

    current = pm._DHAN_WS_BRIDGE._adapter._reader_thread
    assert current is not None and current.is_alive()
    assert id(current) == thread_id


def test_reader_fails_gracefully_position_monitor_continues(monkeypatch, tmp_path):
    _setup_storage(monkeypatch, tmp_path)
    _clear_env_flags(monkeypatch)
    from app import position_monitor as pm

    pm._reset_dhan_ws_bridge()

    class RecvBrokenWS(FakeWebSocket):
        def recv(self):
            raise RuntimeError("recv failed")

    _install_websocket_mock()
    monkeypatch.setattr("websocket.create_connection", lambda url: RecvBrokenWS())

    monkeypatch.setenv("ACTIVE_POSITION_TICK_FEED_ENABLED", "true")
    monkeypatch.setenv("ACTIVE_POSITION_DHAN_WS_ENABLED", "true")
    monkeypatch.setenv("DHAN_CLIENT_ID", "test-client")
    monkeypatch.setenv("DHAN_ACCESS_TOKEN", "test-token")
    storage.write_json("positions.json", [_position("INFY")])
    storage.write_json("dhan_ltp_cache.json", _ltp_cache("INFY", 98.0))
    storage.write_json("orders.json", [{"order_id": "ORD-INFY", "mode": "PAPER", "symbol": "INFY", "status": "FILLED"}])
    monkeypatch.setattr(
        "app.market_data_router.create_default_market_data_router",
        lambda _cfg: _typed_exit_router(98.0),
    )

    heartbeat = pm.run_position_check(loop_interval_seconds=1.0)

    assert heartbeat["monitor_active"] is True
    assert heartbeat["dhan_ws_tick_status"]["ws_receive_loop_done"] is True
    position = storage.read_json("positions.json", [])[0]
    assert position["status"] == "CLOSED"


def test_persistent_reader_failure_reports_feed_inactive(monkeypatch, tmp_path):
    _setup_storage(monkeypatch, tmp_path)
    _clear_env_flags(monkeypatch)
    from app import position_monitor as pm
    from app.dhan_live_tick_adapter import DhanLiveTickAdapter

    pm._reset_dhan_ws_bridge()

    reader_stopped = threading.Event()

    class RecvBrokenWS(FakeWebSocket):
        def __init__(self):
            super().__init__()
            self.recv_calls = 0

        def recv(self):
            self.recv_calls += 1
            if self.recv_calls >= 2:
                reader_stopped.set()
            raise RuntimeError("recv failed")

    def adapter_factory(**kwargs):
        adapter = DhanLiveTickAdapter(**kwargs)
        adapter.max_consecutive_reader_errors = 2
        return adapter

    _install_websocket_mock()
    monkeypatch.setattr("websocket.create_connection", lambda url: RecvBrokenWS())
    monkeypatch.setattr(pm, "DhanLiveTickAdapter", adapter_factory)

    monkeypatch.setenv("ACTIVE_POSITION_TICK_FEED_ENABLED", "true")
    monkeypatch.setenv("ACTIVE_POSITION_DHAN_WS_ENABLED", "true")
    monkeypatch.setenv("DHAN_CLIENT_ID", "test-client")
    monkeypatch.setenv("DHAN_ACCESS_TOKEN", "test-token")
    storage.write_json("positions.json", [_position("INFY")])

    first = pm._maybe_sync_dhan_ws_feed()
    assert first["ws_receive_loop_done"] is True

    adapter = pm._DHAN_WS_BRIDGE._adapter
    assert adapter is not None
    reader = adapter._reader_thread
    assert reader is not None
    assert reader_stopped.wait(timeout=2)
    reader.join(timeout=1)
    assert reader.is_alive() is False

    second = pm._maybe_sync_dhan_ws_feed()

    assert second["ws_receive_loop_done"] is False
    assert second["production_1s_feed_active_now"] is False
    assert second["reader_error_count"] >= 2
    assert second["reader_last_error"] == "recv failed"
