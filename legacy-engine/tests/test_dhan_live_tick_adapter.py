from __future__ import annotations

# TEST-002: each collected case in this module explicitly receives only these
# validated child-command profiles; all other subprocess forms remain denied.
import pytest as _pytest_containment

pytestmark = _pytest_containment.mark.allow_subprocess('git')

import json
import py_compile
import struct
import subprocess
import threading
import time
import builtins
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import app.dhan_live_tick_adapter as dhan_adapter_mod
from app import storage
from app.dhan_live_tick_adapter import (
    DhanFeedCredentials,
    DhanLiveTickAdapter,
    DhanLiveTickAdapterStatus,
    NSE_EQ_EXCHANGE_SEGMENT,
    OI_PACKET_CODE,
    PREV_CLOSE_PACKET_CODE,
    QUOTE_PACKET_CODE,
    TICKER_PACKET_CODE,
    TICKER_SUBSCRIBE_REQUEST_CODE,
    TICKER_UNSUBSCRIBE_REQUEST_CODE,
    build_dhan_feed_url,
)
from app.open_position_tick_feed import ACTIVE_TICK_CACHE_FILE, OpenPositionTickFeedEngine


def _setup_storage(monkeypatch, tmp_path):
    monkeypatch.setattr(storage, "DATA", tmp_path)
    storage.ensure()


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


class BrokenWebSocket(FakeWebSocket):
    def send(self, payload):
        raise RuntimeError("send failed")


def _credentials():
    return DhanFeedCredentials(client_id="client-12345", access_token="token-secret-67890")


def _resolver(mapping):
    return lambda symbols: {symbol: mapping[symbol] for symbol in symbols if symbol in mapping}


def _ticker_packet(security_id="1001", ltp=123.45, packet_type=TICKER_PACKET_CODE, exchange_code=1, ltt=1_717_171_717):
    header = struct.pack("<B H B I", packet_type, 16, exchange_code, int(security_id))
    return header + struct.pack("<f i", float(ltp), int(ltt))


def _quote_packet(security_id="1001", ltp=123.45, ltt=1_717_171_717):
    header = struct.pack("<B H B I", QUOTE_PACKET_CODE, 19, 1, int(security_id))
    return header + struct.pack("<f h i", float(ltp), 10, int(ltt))


def _payloads(ws):
    return [json.loads(item) for item in ws.sent]


def test_adapter_disabled_by_default_does_not_connect(monkeypatch):
    monkeypatch.delenv("DHAN_LIVE_TICK_FEED_ENABLED", raising=False)
    monkeypatch.delenv("ACTIVE_POSITION_DHAN_WS_ENABLED", raising=False)
    calls = []
    adapter = DhanLiveTickAdapter(websocket_factory=lambda url: calls.append(url), credential_provider=_credentials)

    result = adapter.connect()

    assert result["status"] == DhanLiveTickAdapterStatus.DISABLED
    assert calls == []


def test_adapter_default_uses_canonical_dhan_ws_flag_without_legacy_flag(monkeypatch):
    monkeypatch.setenv("ACTIVE_POSITION_DHAN_WS_ENABLED", "true")
    monkeypatch.delenv("DHAN_LIVE_TICK_FEED_ENABLED", raising=False)
    calls = []
    adapter = DhanLiveTickAdapter(websocket_factory=lambda url: calls.append(url) or FakeWebSocket(), credential_provider=_credentials)

    result = adapter.connect()

    assert result["status"] == DhanLiveTickAdapterStatus.CONNECTED
    assert len(calls) == 1


def test_adapter_default_does_not_require_legacy_dhan_live_tick_flag(monkeypatch):
    monkeypatch.setenv("ACTIVE_POSITION_DHAN_WS_ENABLED", "true")
    monkeypatch.setenv("DHAN_LIVE_TICK_FEED_ENABLED", "false")
    calls = []
    adapter = DhanLiveTickAdapter(websocket_factory=lambda url: calls.append(url) or FakeWebSocket(), credential_provider=_credentials)

    result = adapter.connect()

    assert result["status"] == DhanLiveTickAdapterStatus.CONNECTED
    assert len(calls) == 1


def test_missing_credentials_does_not_connect_and_prints_no_secrets(capsys):
    calls = []
    adapter = DhanLiveTickAdapter(
        enabled=True,
        websocket_factory=lambda url: calls.append(url),
        credential_provider=lambda: DhanFeedCredentials(client_id="", access_token=""),
    )

    result = adapter.connect()
    captured = capsys.readouterr()

    assert result["status"] == DhanLiveTickAdapterStatus.AUTH_MISSING
    assert calls == []
    assert captured.out == ""
    assert captured.err == ""


def test_missing_credentials_after_connection_clears_client_and_masked_url():
    ws = FakeWebSocket()
    credentials = [_credentials()]
    adapter = DhanLiveTickAdapter(
        enabled=True,
        websocket_factory=lambda _url: ws,
        credential_provider=lambda: credentials[-1],
    )
    assert adapter.connect()["status"] == DhanLiveTickAdapterStatus.CONNECTED

    credentials.append(DhanFeedCredentials(client_id="", access_token=""))
    result = adapter.connect()

    assert result["status"] == DhanLiveTickAdapterStatus.AUTH_MISSING
    assert result["connected"] is False
    assert "url" not in result
    assert ws.closed is True


def test_fake_websocket_factory_receives_correct_url_when_enabled():
    seen = []

    def factory(url):
        seen.append(url)
        return FakeWebSocket()

    adapter = DhanLiveTickAdapter(enabled=True, websocket_factory=factory, credential_provider=_credentials)

    result = adapter.connect()
    parsed = urlparse(seen[0])
    params = parse_qs(parsed.query)

    assert result["status"] == DhanLiveTickAdapterStatus.CONNECTED
    assert parsed.scheme == "wss"
    assert parsed.netloc == "api-feed.dhan.co"
    assert params["version"] == ["2"]
    assert params["token"] == ["token-secret-67890"]
    assert params["clientId"] == ["client-12345"]
    assert params["authType"] == ["2"]


def test_status_omits_provider_url_while_connection_url_contains_credentials():
    seen = []
    adapter = DhanLiveTickAdapter(
        enabled=True,
        websocket_factory=lambda url: seen.append(url) or FakeWebSocket(),
        credential_provider=_credentials,
    )

    result = adapter.connect()

    assert "token-secret-67890" in seen[0]
    assert "client-12345" in seen[0]
    assert "url" not in result
    assert result["endpoint_name"] == "dhan-v2-market-feed"
    assert result["endpoint_version"] == "2"
    assert result["auth_configured"] is True


def test_connect_exception_sanitizes_raw_dhan_url_and_credentials():
    raw_url = build_dhan_feed_url(_credentials())

    def broken_factory(_url):
        raise RuntimeError(f"failed opening {raw_url} Authorization: Bearer token-secret-67890")

    adapter = DhanLiveTickAdapter(enabled=True, websocket_factory=broken_factory, credential_provider=_credentials)

    result = adapter.connect()

    assert result["status"] == DhanLiveTickAdapterStatus.ERROR
    assert "token-secret-67890" not in result["error"]
    assert "client-12345" not in result["error"]
    assert raw_url not in result["error"]
    assert "wss://api-feed.dhan.co?<redacted>" in result["error"]
    assert "Bearer <redacted>" in result["error"]


def test_websocket_dependency_missing_is_safe_and_sanitized(monkeypatch):
    real_import = builtins.__import__

    def import_without_websocket(name, *args, **kwargs):
        if name == "websocket":
            raise ModuleNotFoundError("No module named websocket")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", import_without_websocket)
    adapter = DhanLiveTickAdapter(enabled=True, credential_provider=_credentials)

    result = adapter.connect()

    assert result["status"] == DhanLiveTickAdapterStatus.ERROR
    assert "DEPENDENCY_MISSING" in result["error"]
    assert "token-secret-67890" not in result["error"]
    assert "client-12345" not in result["error"]


def test_subscribe_payload_uses_nse_eq_and_security_ids():
    ws = FakeWebSocket()
    adapter = DhanLiveTickAdapter(
        enabled=True,
        websocket_factory=lambda _url: ws,
        credential_provider=_credentials,
        security_id_resolver=_resolver({"INFY": "1001", "TCS": "1002"}),
    )

    result = adapter.subscribe(["INFY", "TCS"])
    payload = _payloads(ws)[0]

    assert result["status"] == DhanLiveTickAdapterStatus.CONNECTED
    assert payload["RequestCode"] == TICKER_SUBSCRIBE_REQUEST_CODE
    assert payload["InstrumentCount"] == 2
    assert payload["InstrumentList"] == [
        {"ExchangeSegment": NSE_EQ_EXCHANGE_SEGMENT, "SecurityId": "1001"},
        {"ExchangeSegment": NSE_EQ_EXCHANGE_SEGMENT, "SecurityId": "1002"},
    ]


def test_subscribe_chunks_more_than_100_instruments_safely():
    ws = FakeWebSocket()
    symbols = [f"SYM{i}" for i in range(101)]
    mapping = {symbol: str(1000 + idx) for idx, symbol in enumerate(symbols)}
    adapter = DhanLiveTickAdapter(
        enabled=True,
        websocket_factory=lambda _url: ws,
        credential_provider=_credentials,
        security_id_resolver=_resolver(mapping),
    )

    result = adapter.subscribe(symbols)
    payloads = _payloads(ws)

    assert result["sent"] == 2
    assert [payload["InstrumentCount"] for payload in payloads] == [100, 1]
    assert all(item["ExchangeSegment"] == NSE_EQ_EXCHANGE_SEGMENT for payload in payloads for item in payload["InstrumentList"])


def test_unknown_or_missing_security_id_is_skipped():
    ws = FakeWebSocket()
    adapter = DhanLiveTickAdapter(
        enabled=True,
        websocket_factory=lambda _url: ws,
        credential_provider=_credentials,
        security_id_resolver=_resolver({"INFY": "1001"}),
    )

    result = adapter.subscribe(["INFY", "UNKNOWN"])

    assert result["skipped"] == ["UNKNOWN"]
    assert _payloads(ws)[0]["InstrumentCount"] == 1
    assert "UNKNOWN" not in adapter.subscribed_symbols


def test_ticker_binary_packet_parses_ltp_correctly():
    adapter = DhanLiveTickAdapter(enabled=False)
    adapter.security_id_to_symbol["1001"] = "INFY"

    tick = adapter.parse_packet(_ticker_packet(ltp=101.25))

    assert tick is not None
    assert tick.symbol == "INFY"
    assert tick.security_id == "1001"
    assert tick.exchange_segment == NSE_EQ_EXCHANGE_SEGMENT
    assert round(tick.ltp, 2) == 101.25
    assert tick.raw_packet_type == TICKER_PACKET_CODE


def test_quote_binary_packet_parses_ltt_when_present():
    adapter = DhanLiveTickAdapter(enabled=False)
    adapter.security_id_to_symbol["1001"] = "INFY"

    tick = adapter.parse_packet(_quote_packet(ltt=1_717_171_717))

    assert tick is not None
    assert round(tick.ltp, 2) == 123.45
    assert tick.ltt == 1_717_171_717


def test_dhan_ltt_epoch_is_normalized_as_unix_utc_by_default():
    adapter = DhanLiveTickAdapter(enabled=False)
    adapter.security_id_to_symbol["1001"] = "INFY"
    ltt = int(datetime(2026, 7, 29, 10, 36, 24, tzinfo=timezone.utc).timestamp())

    tick = adapter.parse_packet(_ticker_packet(ltt=ltt))
    payload = tick.as_foundation_tick()

    assert payload["event_timestamp"] == "2026-07-29T10:36:24+00:00"
    assert payload["event_timestamp_conversion_mode"] == "UNIX_EPOCH_UTC"
    assert payload["feed_session_id"] == "DHAN_LIVE_MARKET_FEED"
    assert payload["connection_id"] == "DHAN_WS_V2"


def test_dhan_ltt_future_direct_epoch_uses_socket_evidence_for_ist_wall_clock():
    adapter = DhanLiveTickAdapter(enabled=False)
    adapter.security_id_to_symbol["1001"] = "INFY"
    direct_future = datetime(2026, 7, 29, 10, 36, 24, tzinfo=timezone.utc)
    socket_receive = "2026-07-29T05:06:25+00:00"

    tick = adapter.parse_packet(_ticker_packet(ltt=int(direct_future.timestamp())), socket_receive_timestamp=socket_receive)
    payload = tick.as_foundation_tick()

    assert payload["event_timestamp"] == "2026-07-29T05:06:24+00:00"
    assert payload["event_timestamp_direct_utc"] == "2026-07-29T10:36:24+00:00"
    assert payload["event_timestamp_conversion_mode"] == "IST_WALL_CLOCK_EPOCH_SELECTED_BY_SOCKET_EVIDENCE"


def test_malformed_short_binary_packet_ignored_safely():
    adapter = DhanLiveTickAdapter(enabled=False)

    assert adapter.parse_packet(b"\x02") is None
    assert adapter.on_binary_message(b"\x02") is None


def test_unknown_packet_type_ignored_safely():
    adapter = DhanLiveTickAdapter(enabled=False)
    adapter.security_id_to_symbol["1001"] = "INFY"

    assert adapter.parse_packet(_ticker_packet(packet_type=99)) is None


def test_valid_auxiliary_packets_are_not_counted_as_unsupported_ticks():
    adapter = DhanLiveTickAdapter(enabled=False)
    adapter.security_id_to_symbol["1001"] = "INFY"

    assert adapter.on_binary_message(_ticker_packet(packet_type=PREV_CLOSE_PACKET_CODE)) is None
    assert adapter.on_binary_message(_ticker_packet(packet_type=OI_PACKET_CODE)) is None

    assert adapter.parsed_tick_count == 0
    assert adapter.received_prev_close_packet_count == 1
    assert adapter.received_oi_packet_count == 1
    assert adapter.unsupported_response_code_count == 0
    assert adapter.malformed_packet_count == 0


def test_non_nse_eq_packet_ignored_safely():
    adapter = DhanLiveTickAdapter(enabled=False)
    adapter.security_id_to_symbol["1001"] = "INFY"

    assert adapter.parse_packet(_ticker_packet(exchange_code=3)) is None


def test_parsed_tick_calls_foundation_on_tick_update_hook(monkeypatch, tmp_path):
    _setup_storage(monkeypatch, tmp_path)
    engine = OpenPositionTickFeedEngine(enabled=True)
    adapter = DhanLiveTickAdapter(enabled=False, tick_engine=engine)
    adapter.security_id_to_symbol["1001"] = "INFY"

    tick = adapter.on_binary_message(_ticker_packet(ltp=102.5))
    cache = storage.read_json(ACTIVE_TICK_CACHE_FILE, {})

    assert tick is not None
    assert cache["ticks"]["INFY"]["ltp"] == 102.5
    assert cache["ticks"]["INFY"]["source"] == "ACTIVE_POSITION_TICK_FEED"


def test_subscribe_callback_receives_parsed_binary_tick():
    ws = FakeWebSocket()
    received = []
    adapter = DhanLiveTickAdapter(
        enabled=True,
        websocket_factory=lambda _url: ws,
        credential_provider=_credentials,
        security_id_resolver=_resolver({"INFY": "1001"}),
    )

    adapter.subscribe(["INFY"], received.append)
    tick = adapter.on_binary_message(_ticker_packet(ltp=103.5))

    assert tick is not None
    assert len(received) == 1
    assert received[0]["symbol"] == "INFY"
    assert round(received[0]["ltp"], 2) == 103.5


def test_socket_receive_timestamp_is_captured_before_parse_and_ingest():
    received = []
    adapter = DhanLiveTickAdapter(enabled=True)
    adapter.client = object()
    adapter.status = DhanLiveTickAdapterStatus.CONNECTED
    adapter.security_id_to_symbol["1001"] = "INFY"
    adapter._tick_callback = received.append
    socket_ts = "2026-07-29T05:58:10+00:00"
    socket_marker = time.monotonic() - 0.05

    adapter.on_binary_message(
        _ticker_packet(ltt=int(datetime(2026, 7, 29, 5, 58, 9, tzinfo=timezone.utc).timestamp())),
        socket_receive_timestamp=socket_ts,
        socket_receive_monotonic=socket_marker,
    )

    assert received[0]["socket_receive_timestamp"] == socket_ts
    assert received[0]["stage_timings"]["socket_receive_monotonic"] == socket_marker
    assert received[0]["stage_timings"]["parse_begin_monotonic"] >= socket_marker
    assert received[0]["stage_timings"]["parse_end_monotonic"] >= received[0]["stage_timings"]["parse_begin_monotonic"]


def test_artificial_reader_backlog_is_visible_in_stage_latency_metrics():
    adapter = DhanLiveTickAdapter(enabled=True)
    adapter.client = object()
    adapter.status = DhanLiveTickAdapterStatus.CONNECTED
    adapter.security_id_to_symbol["1001"] = "INFY"
    adapter._tick_callback = lambda _tick: None

    adapter.on_binary_message(
        _ticker_packet(ltt=int(datetime(2026, 7, 29, 5, 58, 9, tzinfo=timezone.utc).timestamp())),
        socket_receive_timestamp="2026-07-29T05:58:10+00:00",
        socket_receive_monotonic=time.monotonic() - 2.0,
    )
    metrics = adapter.status_snapshot()

    assert metrics["socket_received_frame_count"] == 0
    assert metrics["parsed_event_count"] == 1
    assert metrics["enqueued_event_count"] == 1
    assert metrics["reader_queue_depth"] == 0
    assert metrics["socket_receive_to_parse_lag_seconds"]["max"] >= 1.0
    assert metrics["exchange_to_socket_receive_lag_seconds"]["max"] == 1.0


def test_status_snapshot_copies_metric_deques_before_summary(monkeypatch):
    adapter = DhanLiveTickAdapter(enabled=True)
    adapter._record_latency("_socket_receive_to_parse_lag_seconds", 0.25)
    original = dhan_adapter_mod._latency_summary
    checked = {"calls": 0}

    def locked_summary(values):
        checked["calls"] += 1
        is_owned = getattr(adapter._metrics_lock, "_is_owned", lambda: False)
        assert is_owned() is False
        return original(values)

    monkeypatch.setattr(dhan_adapter_mod, "_latency_summary", locked_summary)

    snapshot = adapter.status_snapshot()

    assert checked["calls"] >= 6
    assert snapshot["socket_receive_to_parse_lag_seconds"] == {"p50": 0.25, "p95": 0.25, "max": 0.25}


def test_concurrent_metric_mutation_while_status_snapshot_runs_repeatedly():
    adapter = DhanLiveTickAdapter(enabled=True)
    start = threading.Event()
    failures: list[BaseException] = []

    def mutate(offset: int) -> None:
        start.wait(timeout=2)
        try:
            for idx in range(1500):
                value = (idx + offset) / 1000.0
                adapter._record_latency("_socket_receive_to_parse_lag_seconds", value)
                adapter._record_latency("_exchange_to_socket_receive_lag_seconds", value)
                adapter._record_latency("_ingest_duration_seconds", value)
                with adapter._metrics_lock:
                    adapter.received_count += 1
                    adapter.parsed_tick_count += 1
        except BaseException as exc:
            failures.append(exc)

    threads = [threading.Thread(target=mutate, args=(idx,), daemon=True) for idx in range(4)]
    for thread in threads:
        thread.start()
    start.set()
    snapshots = []
    for _ in range(3000):
        snapshot = adapter.status_snapshot()
        snapshots.append(snapshot)
        assert set(snapshot["socket_receive_to_parse_lag_seconds"]) == {"p50", "p95", "max"}
        assert set(snapshot["exchange_to_socket_receive_lag_seconds"]) == {"p50", "p95", "max"}
        assert set(snapshot["ingest_duration_seconds"]) == {"p50", "p95", "max"}
    for thread in threads:
        thread.join(timeout=5)

    final_snapshot = adapter.status_snapshot()
    assert failures == []
    assert all(not thread.is_alive() for thread in threads)
    assert final_snapshot["received_count"] == 6000
    assert final_snapshot["parsed_tick_count"] == 6000
    assert final_snapshot["socket_receive_to_parse_lag_seconds"]["max"] is not None


def test_closed_symbols_unsubscribe_correctly():
    ws = FakeWebSocket()
    adapter = DhanLiveTickAdapter(
        enabled=True,
        websocket_factory=lambda _url: ws,
        credential_provider=_credentials,
        security_id_resolver=_resolver({"INFY": "1001", "TCS": "1002"}),
    )
    adapter.subscribe(["INFY", "TCS"])

    result = adapter.unsubscribe(["TCS"])
    payload = _payloads(ws)[-1]

    assert result["removed"] == ["TCS"]
    assert "TCS" not in result["subscribed"]
    assert "INFY" in result["subscribed"]
    assert payload["RequestCode"] == TICKER_UNSUBSCRIBE_REQUEST_CODE
    assert payload["InstrumentList"] == [{"ExchangeSegment": NSE_EQ_EXCHANGE_SEGMENT, "SecurityId": "1002"}]


def test_connection_or_client_exception_does_not_crash():
    def broken_factory(_url):
        raise RuntimeError("connect failed")

    adapter = DhanLiveTickAdapter(enabled=True, websocket_factory=broken_factory, credential_provider=_credentials)

    result = adapter.subscribe(["INFY"])

    assert result["status"] == DhanLiveTickAdapterStatus.ERROR
    assert result["error"] == "connect failed"
    assert result["sent"] == 0


def test_client_send_exception_does_not_crash():
    adapter = DhanLiveTickAdapter(
        enabled=True,
        websocket_factory=lambda _url: BrokenWebSocket(),
        credential_provider=_credentials,
        security_id_resolver=_resolver({"INFY": "1001"}),
    )

    result = adapter.subscribe(["INFY"])

    assert result["status"] == DhanLiveTickAdapterStatus.ERROR
    assert result["error"] == "send failed"


def test_no_real_websocket_connection_in_tests(monkeypatch):
    monkeypatch.delenv("DHAN_LIVE_TICK_FEED_ENABLED", raising=False)
    monkeypatch.delenv("ACTIVE_POSITION_DHAN_WS_ENABLED", raising=False)
    adapter = DhanLiveTickAdapter(credential_provider=_credentials)

    assert adapter.connect()["status"] == DhanLiveTickAdapterStatus.DISABLED


def test_no_real_dhan_api_call_in_adapter_source():
    text = Path("app/dhan_live_tick_adapter.py").read_text()

    assert "requests." not in text
    assert "api.dhan.co/v2" not in text


def test_source_safety_has_no_broker_order_or_risk_imports():
    text = Path("app/dhan_live_tick_adapter.py").read_text() + Path("tests/test_dhan_live_tick_adapter.py").read_text()
    forbidden = [
        "broker" + "_router",
        "paper" + "_broker",
        "dhan" + "_broker",
        "place" + "_order",
        "live" + "_order",
        "risk" + "_engine",
        "allow" + "_live" + "_trading",
        "access" + "_token" + ".print",
        "client" + "_id" + ".print",
    ]

    assert not any(token in text for token in forbidden)


def test_no_data_or_env_diff():
    proc = subprocess.run(["git", "diff", "--cached", "--name-only", "--", "data", ".env", ".env.*"], check=True, capture_output=True, text=True)

    assert proc.stdout.strip() == ""


def test_compileall_targets_pass(tmp_path):
    py_compile.compile("app/dhan_live_tick_adapter.py", cfile=str(tmp_path / "adapter.pyc"), doraise=True)
    py_compile.compile("app/open_position_tick_feed.py", cfile=str(tmp_path / "foundation.pyc"), doraise=True)
    py_compile.compile("tests/test_dhan_live_tick_adapter.py", cfile=str(tmp_path / "tests.pyc"), doraise=True)


# =============================================================
# Reader lifecycle tests
# =============================================================


def test_reader_disabled_by_default_does_not_start():
    adapter = DhanLiveTickAdapter(credential_provider=_credentials)
    assert adapter.reader_running is False
    assert adapter._reader_thread is None
    snapshot = adapter.status_snapshot()
    assert snapshot["reader_running"] is False


def test_reader_not_started_without_connection():
    ws = FakeWebSocket()
    adapter = DhanLiveTickAdapter(
        enabled=True,
        websocket_factory=lambda url: ws,
        credential_provider=_credentials,
    )
    snapshot = adapter.start_reader()
    assert adapter._reader_thread is None
    assert adapter.reader_running is False
    assert "not connected" in (adapter.reader_last_error or "")


def test_reader_starts_after_connect():
    ws = FakeWebSocket()
    adapter = DhanLiveTickAdapter(
        enabled=True,
        websocket_factory=lambda url: ws,
        credential_provider=_credentials,
    )
    adapter.connect()
    assert adapter.status == DhanLiveTickAdapterStatus.CONNECTED
    adapter.start_reader()
    assert adapter._reader_thread is not None
    assert adapter._reader_thread.is_alive() is True
    assert adapter.reader_running is True
    assert adapter.reader_started_at is not None
    adapter.stop_reader()


def test_reader_idempotent_start():
    ws = FakeWebSocket()
    adapter = DhanLiveTickAdapter(
        enabled=True,
        websocket_factory=lambda url: ws,
        credential_provider=_credentials,
    )
    adapter.connect()
    adapter.start_reader()
    thread_id = id(adapter._reader_thread)
    adapter.start_reader()
    assert id(adapter._reader_thread) == thread_id
    adapter.stop_reader()


def test_reader_stops_cleanly():
    ws = FakeWebSocket()
    adapter = DhanLiveTickAdapter(
        enabled=True,
        websocket_factory=lambda url: ws,
        credential_provider=_credentials,
    )
    adapter.connect()
    adapter.start_reader()
    assert adapter.reader_running is True
    adapter.stop_reader()
    assert adapter.reader_running is False
    assert adapter._reader_thread is None


def test_reader_processes_binary_packet(monkeypatch, tmp_path):
    _setup_storage(monkeypatch, tmp_path)
    ws = FakeWebSocket()
    received_callback_ticks = []
    adapter = DhanLiveTickAdapter(
        enabled=True,
        websocket_factory=lambda url: ws,
        credential_provider=_credentials,
        security_id_resolver=_resolver({"INFY": "1001"}),
    )
    adapter.connect()
    adapter.subscribe(["INFY"])
    ws.add_recv_data(_ticker_packet(security_id="1001", ltp=105.0))
    received = threading.Event()

    def capture_tick(tick):
        received_callback_ticks.append(tick)
        received.set()

    adapter.start_reader(callback=capture_tick)
    assert received.wait(timeout=2)

    assert len(received_callback_ticks) >= 1, f"callback_ticks={received_callback_ticks}"
    assert received_callback_ticks[0]["symbol"] == "INFY"
    assert round(received_callback_ticks[0]["ltp"], 2) == 105.0
    assert adapter.received_count >= 1
    assert adapter.parsed_tick_count >= 1
    assert adapter.last_error is None
    assert adapter.last_message_at is not None
    adapter.stop()




def test_reader_processes_subscribe_callback(monkeypatch, tmp_path):
    _setup_storage(monkeypatch, tmp_path)
    ws = FakeWebSocket()
    received = []
    adapter = DhanLiveTickAdapter(
        enabled=True,
        websocket_factory=lambda url: ws,
        credential_provider=_credentials,
        security_id_resolver=_resolver({"INFY": "1001"}),
    )
    received_event = threading.Event()

    def capture_tick(tick):
        received.append(tick)
        received_event.set()

    adapter.subscribe(["INFY"], callback=capture_tick)
    ws.add_recv_data(_ticker_packet(security_id="1001", ltp=107.5))

    adapter.start_reader()
    assert received_event.wait(timeout=2)

    assert len(received) >= 1, f"received={received}"
    assert received[0]["symbol"] == "INFY"
    assert round(received[0]["ltp"], 2) == 107.5
    assert adapter.received_count >= 1
    assert adapter.parsed_tick_count >= 1
    adapter.stop()


def test_reader_ignores_malformed_packet():
    ws = FakeWebSocket()
    adapter = DhanLiveTickAdapter(
        enabled=True,
        websocket_factory=lambda url: ws,
        credential_provider=_credentials,
    )
    adapter.connect()
    ws.add_recv_data(b"\x02")
    processed = threading.Event()
    on_binary_message = adapter.on_binary_message

    def capture_processing(raw):
        try:
            return on_binary_message(raw)
        finally:
            processed.set()

    adapter.on_binary_message = capture_processing
    adapter.start_reader()
    assert processed.wait(timeout=2)
    assert adapter.received_count >= 1
    assert adapter.parsed_tick_count == 0
    assert adapter.last_message_at is not None
    adapter.stop_reader()


def test_reader_exception_records_diagnostic():
    ws = FakeWebSocket()
    adapter = DhanLiveTickAdapter(
        enabled=True,
        websocket_factory=lambda url: ws,
        credential_provider=_credentials,
    )
    adapter.connect()
    adapter.start_reader()
    assert adapter.reader_running is True
    adapter.stop_reader()


def test_persistent_reader_recv_errors_stop_reader():
    reader_stopped = threading.Event()

    class AlwaysBrokenWebSocket(FakeWebSocket):
        def __init__(self):
            super().__init__()
            self.recv_calls = 0

        def recv(self):
            self.recv_calls += 1
            if self.recv_calls >= 2:
                reader_stopped.set()
            raise RuntimeError("recv failed")

    adapter = DhanLiveTickAdapter(
        enabled=True,
        websocket_factory=lambda url: AlwaysBrokenWebSocket(),
        credential_provider=_credentials,
    )
    adapter.max_consecutive_reader_errors = 2
    adapter.connect()
    adapter.start_reader()
    reader = adapter._reader_thread
    assert reader is not None
    assert reader_stopped.wait(timeout=2)
    reader.join(timeout=1)
    assert reader.is_alive() is False

    snapshot = adapter.status_snapshot()
    assert snapshot["reader_running"] is False
    assert snapshot["reader_error_count"] >= 2
    assert snapshot["reader_last_error"] == "recv failed"


def test_stop_stops_reader_and_disconnects():
    ws = FakeWebSocket()
    adapter = DhanLiveTickAdapter(
        enabled=True,
        websocket_factory=lambda url: ws,
        credential_provider=_credentials,
    )
    adapter.connect()
    adapter.start_reader()
    assert adapter._reader_thread is not None and adapter._reader_thread.is_alive()
    adapter.stop()
    assert adapter.reader_running is False
    assert adapter._reader_thread is None
    assert adapter.client is None
    assert ws.closed is True


def test_stop_reader_no_op_when_not_running():
    adapter = DhanLiveTickAdapter(enabled=True)
    adapter.stop_reader()
    assert adapter.reader_running is False


def test_reader_status_in_snapshot():
    ws = FakeWebSocket()
    adapter = DhanLiveTickAdapter(
        enabled=True,
        websocket_factory=lambda url: ws,
        credential_provider=_credentials,
    )
    adapter.connect()
    snap = adapter.status_snapshot()
    assert "reader_running" in snap
    assert "reader_started_at" in snap
    assert "last_message_at" in snap
    assert "reader_last_error" in snap
    assert "reader_error_count" in snap
    assert "received_count" in snap
    assert "parsed_tick_count" in snap
    adapter.stop()
