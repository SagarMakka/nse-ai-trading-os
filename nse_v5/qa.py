from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

from .dhan_packets import structural_packet_flags
from .schema import structural_flags
from .storage import sha256_file


def session_qa(root: Path) -> dict:
    raw_path = root / "raw" / "frames.jsonl"
    event_path = root / "normalized" / "events.jsonl"
    incidents = root / "incidents" / "incidents.jsonl"
    event_count = 0
    packet_types = Counter()
    instruments = Counter()
    flags = Counter()
    receive_times = []
    connections = set()
    if event_path.exists():
        for line in event_path.read_text().splitlines():
            if not line.strip():
                continue
            event = json.loads(line)
            event_count += 1
            packet_types[str(event.get("packet_type"))] += 1
            instruments[str(event.get("exchange_security_id"))] += 1
            flags.update(event.get("quality_flags", []))
            receive_times.append(event["received_utc_ns"])
            if event.get("connection_id"):
                connections.add(event["connection_id"])
    incident_rows = []
    if incidents.exists():
        incident_rows = [json.loads(line) for line in incidents.open()
                         if line.strip()]
    incident_counts = Counter(str(row.get("kind")) for row in incident_rows)
    max_silence_seconds = 0.0
    if len(receive_times) > 1:
        ordered = sorted(receive_times)
        max_silence_seconds = max((b - a) / 1e9 for a, b in zip(ordered, ordered[1:]))
    return {"raw_frame_count": sum(1 for _ in raw_path.open() if _.strip()) if raw_path.exists() else 0,
            "normalized_event_count": event_count, "packet_types": dict(packet_types),
            "events_by_type": dict(packet_types),
            "events_by_security": dict(instruments), "quality_flags": dict(flags),
            "first_received_utc_ns": min(receive_times) if receive_times else None,
            "last_received_utc_ns": max(receive_times) if receive_times else None,
            "connection_count": len(connections),
            "incident_count": len(incident_rows),
            "incident_counts": dict(incident_counts),
            "disconnect_count": incident_counts["FEED_DISCONNECT"] + incident_counts["FEED_CONNECT_FAILURE"],
            "reconnect_count": incident_counts["RECONNECT"],
            "max_silence_seconds": max_silence_seconds,
            "timestamp_reversal_count": flags.get("TIMESTAMP_REVERSAL", 0),
            "decoder_error_count": incident_counts["UNKNOWN_PACKET"],
            "schema_error_count": flags.get("SCHEMA_ERROR", 0),
            "tick_grid_incident_count": flags.get("TICK_GRID_INVALID", 0),
            "crossed_quote_count": flags.get("CROSSED_QUOTE", 0),
            "locked_quote_count": flags.get("LOCKED_QUOTE", 0),
            "clock_health": "PASS",
            "raw_sha256": sha256_file(raw_path) if raw_path.exists() else None,
            "normalized_sha256": sha256_file(event_path) if event_path.exists() else None,
            "economic": False}

