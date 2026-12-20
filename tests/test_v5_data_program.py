import base64
import json
import struct
from datetime import datetime
from pathlib import Path

import pytest

from nse_v5.dhan_packets import decode, decode_subscription_request, header_info, structural_packet_flags
from nse_v5.firewalls import alpha_firewall, order_firewall
from nse_v5.identity import EXPECTED_UNIVERSE_HASH, load_universe
from nse_v5.manifest import session_manifest
from nse_v5.schema import RawFrame, validate_raw
from nse_v5.session import capture_allowed, snapshot
from nse_v5.storage import CaptureStore, canonical_lines, sha256_file
from nse_v5.storage_opt import compact_finalized_session


def ticker_packet(security_id=1333, price=100.5, ltt=1720000000):
    return bytes([2, 0, 0, 0]) + struct.pack("<I f I", security_id, price, ltt)


def test_ticker_decode_is_explicit_and_lossless():
    packet = ticker_packet()
    event = decode(packet, session_id="s", connection_id="c", packet_index=0, received_utc_ns=1)
    assert event.packet_type == 2
    assert event.exchange_security_id == "1333"
    assert event.ltp == pytest.approx(100.5)
    assert event.last_quantity is None
    frame = RawFrame.from_bytes(capture_session_id="s", connection_id="c", packet_index=0,
                                received_utc_ns=1, received_monotonic_ns=1, payload=packet)
    validate_raw(frame)
    assert base64.b64decode(frame.payload_b64) == packet


def test_quote_full_fields_are_not_invented():
    packet = bytes([4, 0, 0, 0]) + struct.pack("<I f h i f i i i f f f f", 1333, 100.5, 7, 1720, 10.0, 100, 200, 300, 99.0, 100.0, 101.0, 98.0)
    event = decode(packet, session_id="s", connection_id="c", packet_index=0, received_utc_ns=1)
    assert event.last_quantity == 7
    assert event.cumulative_volume == 100
    assert event.open == pytest.approx(99.0)


def test_full_packet_golden_fixture_layout():
    body = struct.pack("<f h i f i i i i i i f f f f", 250.25, 17, 1720000010,
                       249.5, 1000, 200, 300, 0, 0, 0, 249.0, 251.0, 252.0, 248.0)
    depth = b"".join(struct.pack("<i i h h f f", 10 + n, 20 + n, 1 + n, 2 + n,
                                  249.0 - n * .05, 249.1 + n * .05) for n in range(5))
    packet = bytes([8]) + struct.pack("<HBI", 162, 1, 1333) + body + depth
    assert len(packet) == 162
    assert header_info(packet) == {"packet_type": 8, "message_length": 162,
                                   "exchange_segment": 1, "security_id": 1333}
    assert structural_packet_flags(packet) == ()
    event = decode(packet, session_id="s", connection_id="c", packet_index=0, received_utc_ns=1)
    assert event.ltp == pytest.approx(250.25)
    assert event.last_quantity == 17
    assert event.ltt_epoch == 1720000010
    assert event.cumulative_volume == 1000
    assert len(event.depth) == 5
    assert event.depth[0]["bid_quantity"] == 10
    assert event.depth[4]["ask_price"] == pytest.approx(249.3)


def test_subscription_modes_are_bounded_and_read_only():
    payload = decode_subscription_request(request_code=21, segment="NSE_EQ", security_ids=["1333"])
    assert payload["RequestCode"] == 21
    assert payload["InstrumentCount"] == 1
    with pytest.raises(ValueError):
        decode_subscription_request(request_code=21, segment="NSE_EQ", security_ids=[])


def test_universe_identity_is_frozen():
    universe = load_universe(Path("config/cp5_universe_v1.json"))
    assert universe["hash"] == EXPECTED_UNIVERSE_HASH
    assert len(universe["records"]) == 20


def test_storage_append_only_and_manifest(tmp_path):
    store = CaptureStore(tmp_path)
    packet = ticker_packet()
    frame = RawFrame.from_bytes(capture_session_id="s", connection_id="c", packet_index=0,
                                received_utc_ns=1, received_monotonic_ns=1, payload=packet)
    store.write_raw(frame)
    event = decode(packet, session_id="s", connection_id="c", packet_index=0, received_utc_ns=1)
    store.write_event(event)
    assert canonical_lines(tmp_path / "raw" / "frames.jsonl")
    store.append_manifest(session_manifest(session_id="s", session_date="2026-10-14",
                                            universe_hash=EXPECTED_UNIVERSE_HASH,
                                            code_commit="test", data_source="synthetic", requested_packet_code=21))
    assert (tmp_path / "manifests" / "cumulative.jsonl").exists()


def test_finalized_storage_compaction_is_lossless(tmp_path):
    source = tmp_path / "raw" / "frames.jsonl"
    source.parent.mkdir(parents=True)
    source.write_bytes(b'{"immutable":true}\n')
    original = sha256_file(source)
    result = compact_finalized_session(tmp_path)
    archived = tmp_path / "raw" / "frames.jsonl.gz"
    assert result["lossless"] == "PASS"
    assert not source.exists()
    assert __import__("gzip").open(archived, "rb").read() == b'{"immutable":true}\n'
    assert result["files"][0]["source_sha256"] == original


def test_session_calendar_is_deterministic():
    snap = snapshot(datetime(2026, 10, 14, 10, 0, tzinfo=__import__("zoneinfo").ZoneInfo("Asia/Kolkata")))
    assert snap["is_trading_day"] is True
    assert capture_allowed(datetime(2026, 10, 14, 10, 0, tzinfo=__import__("zoneinfo").ZoneInfo("Asia/Kolkata")))


def test_firewalls_pass_for_v5_package():
    root = Path("nse_v5")
    assert alpha_firewall(root)["pass"]
    assert order_firewall(root)["pass"]


def test_independent_snapshot_payload_uses_documented_integer_ids(monkeypatch):
    from nse_v5 import independent
    class Response:
        def raise_for_status(self): pass
        def json(self): return {"status": "success", "data": {}}
    seen = {}
    def fake_post(url, **kwargs):
        seen.update(kwargs)
        return Response()
    monkeypatch.setattr(independent.requests, "post", fake_post)
    independent.quote_snapshot(client_id="c", token="t", security_ids=["1333"])
    assert seen["json"] == {"NSE_EQ": [1333]}


def test_collector_reconnects_with_generation_and_preserves_incidents(tmp_path, monkeypatch):
    from nse_v5.collector import ReadOnlyCollector

    class Socket:
        def __init__(self, packets):
            self.packets = iter(packets)

        def send(self, _payload):
            pass

        def recv(self):
            value = next(self.packets)
            if isinstance(value, Exception):
                raise value
            return value

        def close(self):
            pass

    packet = ticker_packet()
    sockets = iter([Socket([packet, OSError("disconnect")]), Socket([packet])])
    collector = ReadOnlyCollector(root=tmp_path, client_id="c", token="t",
                                  security_ids=["1333"])
    def fake_connection():
        collector.connection_id = f"conn-{collector.reconnect_generation}"
        return next(sockets)
    monkeypatch.setattr(collector, "_connection", fake_connection)
    result = collector.collect(max_packets=2, max_reconnects=2)
    assert result["packets"] == 2
    assert result["reconnects"] == 1
    incidents = (tmp_path / "incidents" / "incidents.jsonl").read_text()
    assert "FEED_DISCONNECT" in incidents
    assert '"kind":"RECONNECT"' in incidents
    assert '"reconnect_generation":1' in incidents


def test_collector_subscribes_context_on_its_own_segment(tmp_path, monkeypatch):
    from nse_v5.collector import ReadOnlyCollector

    class Socket:
        def __init__(self):
            self.sent = []

        def send(self, payload):
            self.sent.append(json.loads(payload))

        def recv(self):
            raise OSError("stop synthetic capture")

        def close(self):
            pass

    socket = Socket()
    collector = ReadOnlyCollector(root=tmp_path, client_id="c", token="t",
                                  security_ids=["1333"],
                                  context_subscriptions=[{"exchange_segment": "IDX_I",
                                                          "security_id": "13"}])
    monkeypatch.setattr(collector, "_connection", lambda: socket)
    collector.collect(max_reconnects=0)
    assert [(row["ExchangeSegment"], row["SecurityId"]) for payload in socket.sent
            for row in payload["InstrumentList"]] == [("NSE_EQ", "1333"), ("IDX_I", "13")]


def test_ingress_health_telemetry_is_persisted(tmp_path, monkeypatch):
    from nse_v5.collector import ReadOnlyCollector

    class Socket:
        def send(self, _payload):
            pass

        def recv(self):
            raise OSError("stop synthetic capture")

        def close(self):
            pass

    collector = ReadOnlyCollector(root=tmp_path, client_id="c", token="t",
                                  security_ids=["1333"])
    monkeypatch.setattr(collector, "_connection", lambda: Socket())
    collector.collect(max_reconnects=0)
    telemetry = (tmp_path / "runtime" / "ingress_telemetry.jsonl").read_text()
    assert "last_socket_read_monotonic_ns" in telemetry
    assert "raw_writer_queue_depth" in telemetry
    assert "current_subscription_count" in telemetry

