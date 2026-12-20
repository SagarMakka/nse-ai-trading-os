from __future__ import annotations

import asyncio
from dataclasses import replace
import json
import os
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

import websocket

from .dhan_packets import decode, decode_subscription_request
from .schema import RawFrame, structural_flags
from .storage import CaptureStore

try:
    import resource
except ImportError:  # pragma: no cover - Windows target-test compatibility
    resource = None


class ReadOnlyCollector:
    """Raw-first collector. It has no order or portfolio operations."""
    FEED = "wss://api-feed.dhan.co?version=2&authType=2"

    def __init__(self, *, root: Path, client_id: str, token: str,
                 security_ids: list[str], request_code: int = 21,
                 context_subscriptions: list[dict] | None = None,
                 phase_provider=None):
        self.root, self.client_id, self.token = root, client_id, token
        self.security_ids, self.request_code = security_ids, request_code
        self.context_subscriptions = context_subscriptions or []
        self.phase_provider = phase_provider
        self.expected_security_ids = set(self.security_ids)
        self.expected_security_ids.update(str(item["security_id"]) for item in self.context_subscriptions)
        self.last_socket_read_monotonic_ns = None
        self.last_raw_frame_monotonic_ns = None
        self.last_raw_write_monotonic_ns = None
        self.last_health_emit_monotonic_ns = 0
        self.session_id = uuid.uuid4().hex
        self.connection_id = ""
        self.reconnect_generation = 0
        self.packet_index = 0

    @staticmethod
    def _rss_bytes() -> int | None:
        try:
            pages = int(Path("/proc/self/statm").read_text().split()[1])
            return pages * os.sysconf("SC_PAGE_SIZE")
        except (FileNotFoundError, IndexError, ValueError, OSError):
            try:
                if resource is None:
                    return None
                return int(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss) * 1024
            except (AttributeError, OSError):
                return None

    def _health(self, store: CaptureStore, *, socket_state: str,
                disk_write_latency_ns: int | None = None, force: bool = False) -> None:
        now = time.monotonic_ns()
        if not force and now - self.last_health_emit_monotonic_ns < 5_000_000_000:
            return
        self.last_health_emit_monotonic_ns = now
        store.health({
            "kind": "INGRESS_HEARTBEAT",
            "utc_ns": time.time_ns(),
            "event_loop_heartbeat_monotonic_ns": now,
            "last_socket_read_monotonic_ns": self.last_socket_read_monotonic_ns,
            "last_raw_frame_monotonic_ns": self.last_raw_frame_monotonic_ns,
            "last_raw_write_monotonic_ns": self.last_raw_write_monotonic_ns,
            "raw_writer_queue_depth": 0,
            "connection_generation": self.reconnect_generation,
            "connection_id": self.connection_id,
            "current_subscription_count": len(self.expected_security_ids),
            "socket_state": socket_state,
            "process_cpu_ns": time.process_time_ns(),
            "process_rss_bytes": self._rss_bytes(),
            "disk_write_latency_ns": disk_write_latency_ns,
            "economic": False,
            "sealed_data_accessed": False,
        })

    def _connection(self):
        self.connection_id = uuid.uuid4().hex
        return websocket.create_connection(self.FEED + "&token=" + self.token + "&clientId=" + self.client_id,
                                            timeout=3, origin="https://api.dhan.co")

    def collect(self, *, max_packets: int | None = None, stop_after_seconds: int | None = None,
                stop_at_utc_ns: int | None = None,
                stop_at_monotonic_ns: int | None = None,
                should_stop=None, max_reconnects: int = 3) -> dict:
        started = time.monotonic()
        stop_reason = "NORMAL"
        store = CaptureStore(self.root)
        reconnects = 0
        boundary_recorded = False

        def should_close() -> bool:
            nonlocal boundary_recorded
            reached = ((stop_at_utc_ns is not None and time.time_ns() >= stop_at_utc_ns) or
                       (stop_at_monotonic_ns is not None and
                        time.monotonic_ns() >= stop_at_monotonic_ns))
            if reached and not boundary_recorded:
                store.incident({"kind": "CLOSE_BOUNDARY_REACHED", "utc_ns": time.time_ns(),
                                "economic": False, "sealed_data_accessed": False})
                self._health(store, socket_state="CLOSE_BOUNDARY_REACHED", force=True)
                boundary_recorded = True
            return reached or (should_stop is not None and should_stop())
        while True:
            if max_packets is not None and self.packet_index >= max_packets:
                stop_reason = "MAX_PACKETS"
                break
            if stop_after_seconds is not None and time.monotonic() - started >= stop_after_seconds:
                stop_reason = "TIME_LIMIT"
                break
            if should_close():
                stop_reason = "SESSION_BOUNDARY"
                break

            store.incident({"kind": "CONNECT_START", "connection_id": self.connection_id,
                            "reconnect_generation": self.reconnect_generation,
                            "utc_ns": time.time_ns()})
            socket = None
            last_packet_index = None
            last_packet_utc_ns = None
            try:
                socket = self._connection()
                store.incident({"kind": "CONNECT_SUCCESS", "connection_id": self.connection_id,
                                "reconnect_generation": self.reconnect_generation,
                                "utc_ns": time.time_ns()})
                subscriptions = [{"segment": "NSE_EQ", "security_ids": self.security_ids}]
                subscriptions.extend({"segment": item["exchange_segment"],
                                      "security_ids": [str(item["security_id"])]}
                                     for item in self.context_subscriptions)
                for subscription in subscriptions:
                    payload = decode_subscription_request(request_code=self.request_code,
                                                          segment=subscription["segment"],
                                                          security_ids=subscription["security_ids"])
                    socket.send(json.dumps(payload))
                store.incident({"kind": "SUBSCRIPTION_SENT", "request_code": self.request_code,
                                "instrument_count": len(self.security_ids) + sum(len(item["security_ids"]) for item in subscriptions[1:]),
                                "subscriptions": subscriptions,
                                "connection_id": self.connection_id, "utc_ns": time.time_ns()})
                store.incident({"kind": "SUBSCRIPTION_ACK_UNOBSERVABLE",
                                "connection_id": self.connection_id, "utc_ns": time.time_ns()})
                self._health(store, socket_state="SUBSCRIBED", force=True)
                first_packet = True
                while True:
                    if max_packets is not None and self.packet_index >= max_packets:
                        stop_reason = "MAX_PACKETS"
                        break
                    if stop_after_seconds is not None and time.monotonic() - started >= stop_after_seconds:
                        stop_reason = "TIME_LIMIT"
                        break
                    if should_close():
                        stop_reason = "SESSION_BOUNDARY"
                        break
                    try:
                        packet = socket.recv()
                    except websocket.WebSocketTimeoutException:
                        self._health(store, socket_state="READ_TIMEOUT")
                        continue
                    except (OSError, websocket.WebSocketException) as exc:
                        store.incident({"kind": "FEED_DISCONNECT", "error_class": type(exc).__name__,
                                        "connection_id": self.connection_id,
                                        "reconnect_generation": self.reconnect_generation,
                                        "utc_ns": time.time_ns()})
                        stop_reason = "FEED_DISCONNECT"
                        break
                    if isinstance(packet, str):
                        store.incident({"kind": "TEXT_FRAME", "length": len(packet),
                                        "connection_id": self.connection_id, "utc_ns": time.time_ns()})
                        continue
                    received_utc_ns, mono_ns = time.time_ns(), time.monotonic_ns()
                    self.last_socket_read_monotonic_ns = mono_ns
                    self.last_raw_frame_monotonic_ns = mono_ns
                    if first_packet:
                        store.incident({"kind": "FIRST_PACKET", "connection_id": self.connection_id,
                                        "reconnect_generation": self.reconnect_generation,
                                        "packet_index": self.packet_index, "utc_ns": received_utc_ns})
                        first_packet = False
                    frame = RawFrame.from_bytes(capture_session_id=self.session_id,
                                                connection_id=self.connection_id,
                                                packet_index=self.packet_index,
                                                received_utc_ns=received_utc_ns,
                                                received_monotonic_ns=mono_ns,
                                                payload=bytes(packet),
                                                reconnect_generation=self.reconnect_generation)
                    session_phase = self.phase_provider() if self.phase_provider else "CONTINUOUS"
                    store.phase_label(packet_index=self.packet_index,
                                     session_phase=session_phase,
                                     received_utc_ns=received_utc_ns,
                                     connection_id=self.connection_id,
                                     reconnect_generation=self.reconnect_generation)
                    write_started = time.monotonic_ns()
                    store.write_raw(frame)
                    write_latency_ns = time.monotonic_ns() - write_started
                    self.last_raw_write_monotonic_ns = time.monotonic_ns()
                    event = decode(bytes(packet), session_id=self.session_id,
                                   connection_id=self.connection_id, packet_index=self.packet_index,
                                   received_utc_ns=received_utc_ns)
                    if event is not None:
                        event = replace(event,
                                        quality_flags=tuple(structural_flags(event, self.expected_security_ids)),
                                        raw_reference=f"raw/frames.jsonl#packet_index={self.packet_index}")
                        store.write_event(event)
                    else:
                        store.incident({"kind": "UNKNOWN_PACKET", "packet_index": self.packet_index,
                                        "packet_type": bytes(packet)[0] if packet else None,
                                        "connection_id": self.connection_id, "utc_ns": received_utc_ns})
                    self._health(store, socket_state="RECEIVING",
                                 disk_write_latency_ns=write_latency_ns)
                    last_packet_index = self.packet_index
                    last_packet_utc_ns = received_utc_ns
                    self.packet_index += 1
            except (OSError, websocket.WebSocketException) as exc:
                stop_reason = "FEED_CONNECT_FAILURE"
                store.incident({"kind": "FEED_CONNECT_FAILURE", "error_class": type(exc).__name__,
                                "reconnect_generation": self.reconnect_generation,
                                "utc_ns": time.time_ns()})
            finally:
                if last_packet_index is not None:
                    store.incident({"kind": "LAST_PACKET", "connection_id": self.connection_id,
                                    "reconnect_generation": self.reconnect_generation,
                                    "packet_index": last_packet_index, "utc_ns": last_packet_utc_ns})
                try:
                    if socket is not None:
                        socket.close()
                except (AttributeError, OSError):
                    pass

            if stop_reason in {"MAX_PACKETS", "TIME_LIMIT", "SESSION_BOUNDARY"}:
                break
            reconnects += 1
            if reconnects > max_reconnects:
                stop_reason = "RECONNECT_LIMIT"
                break
            self.reconnect_generation += 1
            store.incident({"kind": "RECONNECT", "reconnect_generation": self.reconnect_generation,
                            "attempt": reconnects, "utc_ns": time.time_ns()})
        return {"session_id": self.session_id, "packets": self.packet_index,
                "request_code": self.request_code, "stop_reason": stop_reason,
                "reconnects": reconnects,
                "real_order_path_disabled": True}

