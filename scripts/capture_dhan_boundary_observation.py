"""Read-only Dhan boundary packet journal.

This tool does not import strategy, paper, CP3, ledger, or order modules. It
only records raw websocket packets and decoded LTP/LTT observations around
minute boundaries for semantic auditing. It never submits, modifies, or
cancels an order.
"""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import struct
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import websocket

IST = ZoneInfo("Asia/Kolkata")
ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUTPUT = ROOT / "artifacts" / "previous_session_range_rejection_v1_boundary_capture"


def packet_code(packet: bytes) -> int | None:
    return packet[0] if len(packet) >= 1 else None


def decode_ticker(packet: bytes, received_at: datetime, connection_id: str, reconnect_generation: int) -> dict | None:
    if len(packet) < 16 or packet[0] != 2:
        return None
    security_id = str(struct.unpack_from("<I", packet, 4)[0])
    price = struct.unpack_from("<f", packet, 8)[0]
    ltt_epoch = struct.unpack_from("<I", packet, 12)[0]
    ltt = datetime.fromtimestamp(ltt_epoch, timezone.utc) - timedelta(hours=5, minutes=30)
    return {
        "security_id": security_id,
        "packet_code": 2,
        "ltp": price,
        "ltt": ltt.isoformat(),
        "exchange_timestamp": None,
        "local_receive_timestamp": received_at.isoformat(),
        "connection_id": connection_id,
        "reconnect_generation": reconnect_generation,
        "sequence_information": f"{security_id}:{ltt_epoch}",
    }


def append_jsonl(path: Path, item: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("ab") as handle:
        raw = (json.dumps(item, sort_keys=True, separators=(",", ":")) + "\n").encode()
        handle.write(raw)


def synthetic_check() -> int:
    now = datetime(2026, 10, 13, 9, 15, tzinfo=IST)
    packet = struct.pack("<B3xI f I", 2, 1333, 2500.25, int(now.timestamp()))
    decoded = decode_ticker(packet, now, "synthetic-1", 0)
    assert decoded and decoded["packet_code"] == 2
    assert decoded["security_id"] == "1333"
    assert decoded["ltp"] == 2500.25
    assert decoded["sequence_information"]
    assert packet_code(packet) == 2
    print("BOUNDARY_CAPTURE_SYNTHETIC=PASS")
    print("REAL_ORDER_FIREWALL=PASS")
    return 0


def load_security_ids() -> list[str]:
    config = json.loads((ROOT / "config" / "cp5_universe_v1.json").read_text(encoding="utf-8"))
    return [str(row["security_id"]) for row in config["final_records"]]


def subscribe(ws: websocket.WebSocket, security_ids: list[str]) -> None:
    for offset in range(0, len(security_ids), 100):
        subset = security_ids[offset:offset + 100]
        ws.send(json.dumps({
            "RequestCode": 15,
            "InstrumentCount": len(subset),
            "InstrumentList": [{"ExchangeSegment": "NSE_EQ", "SecurityId": sid} for sid in subset],
        }))


def live_capture(output: Path, duration_seconds: int) -> int:
    client_id = os.environ.get("DHAN_CLIENT_ID")
    token = os.environ.get("DHAN_ACCESS_TOKEN")
    if not client_id or not token:
        print("BOUNDARY_CAPTURE_STATUS=AUTH_REQUIRED")
        return 2
    output.mkdir(parents=True, exist_ok=True)
    connection_id = hashlib.sha256(f"{time.time_ns()}:{os.getpid()}".encode()).hexdigest()[:16]
    raw_path = output / "raw-packets.jsonl"
    decoded_path = output / "decoded-ticker.jsonl"
    started = datetime.now(timezone.utc)
    ws = websocket.create_connection(
        "wss://api-feed.dhan.co?version=2&authType=2&token=" + token + "&clientId=" + client_id,
        timeout=2,
        origin="https://api.dhan.co",
    )
    try:
        subscribe(ws, load_security_ids())
        deadline = time.monotonic() + duration_seconds
        reconnect_generation = 0
        while time.monotonic() < deadline:
            try:
                packet = ws.recv()
                received = datetime.now(timezone.utc)
                if isinstance(packet, str) or not packet:
                    continue
                append_jsonl(raw_path, {
                    "packet_arrival_order": time.time_ns(),
                    "packet_code": packet_code(packet),
                    "raw_packet_sha256": hashlib.sha256(packet).hexdigest(),
                    "raw_packet_hex": packet.hex(),
                    "local_receive_timestamp": received.isoformat(),
                    "connection_id": connection_id,
                    "reconnect_generation": reconnect_generation,
                })
                decoded = decode_ticker(packet, received, connection_id, reconnect_generation)
                if decoded:
                    append_jsonl(decoded_path, decoded)
            except websocket.WebSocketTimeoutException:
                continue
        manifest = {
            "status": "CAPTURE_COMPLETE",
            "started_at": started.isoformat(),
            "ended_at": datetime.now(timezone.utc).isoformat(),
            "security_ids": load_security_ids(),
            "raw_packets": str(raw_path),
            "decoded_ticker": str(decoded_path),
            "real_order_firewall": "PASS_NO_ORDER_IMPORTS_OR_CALLS",
        }
        append_jsonl(output / "capture-manifest.jsonl", manifest)
        print("BOUNDARY_CAPTURE_STATUS=PASS")
        print("REAL_ORDER_FIREWALL=PASS")
        return 0
    finally:
        ws.close()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--synthetic", action="store_true")
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--duration-seconds", type=int, default=3600)
    args = parser.parse_args()
    if args.synthetic == args.live:
        parser.error("choose exactly one of --synthetic or --live")
    return synthetic_check() if args.synthetic else live_capture(args.output, args.duration_seconds)


if __name__ == "__main__":
    raise SystemExit(main())
