from __future__ import annotations

import base64
import json
import os
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from nse_v5.storage import atomic_write, sha256_file


def build(session: Path) -> dict:
    event_path = session / "redecoded-v2-precorrection" / "events.jsonl"
    events = [json.loads(line) for line in event_path.open() if line.strip()]
    negatives = [row for row in events if "NEGATIVE_LAST_QUANTITY" in row.get("quality_flags", [])]
    evidence = []
    for row in negatives:
        ref = row["raw_reference"]
        source, suffix = ref.split("#packet_index=")
        index = int(suffix)
        raw_path = session / source
        raw_rows = [json.loads(line) for line in raw_path.open() if line.strip()]
        target = next(item for item in raw_rows if item["packet_index"] == index)
        payload = base64.b64decode(target["payload_b64"])
        signed_ltq = struct.unpack_from("<h", payload, 12)[0]
        surrounding = []
        for item in raw_rows:
            if abs(item["packet_index"] - index) <= 2:
                surrounding.append({"packet_index": item["packet_index"],
                                    "received_utc_ns": item["received_utc_ns"],
                                    "connection_id": item["connection_id"],
                                    "payload_sha256": __import__("hashlib").sha256(base64.b64decode(item["payload_b64"])).hexdigest(),
                                    "payload_b64": item["payload_b64"]})
        evidence.append({
            "security_id": row.get("exchange_security_id"),
            "packet_timestamp_epoch": row.get("ltt_epoch"),
            "received_utc_ns": row.get("received_utc_ns"),
            "connection_id": row.get("connection_id"),
            "packet_index": index,
            "parser_version": row.get("parser_version"),
            "raw_reference": ref,
            "raw_payload_sha256": sha256_file(raw_path),
            "raw_payload_b64": target["payload_b64"],
            "decoded_signed_ltq": signed_ltq,
            "surrounding_packets": surrounding,
        })
    return {
        "kind": "V5_NEGATIVE_LTQ_FORENSIC_EVIDENCE",
        "economic": False,
        "sealed_data_accessed": False,
        "field_layout": "Full packet LTQ at byte offset 12, little-endian signed int16",
        "negative_count": len(evidence),
        "root_cause": "DOCUMENTED_SIGNED_INT16_DECODING; PROVIDER_SEMANTICS_OF_NEGATIVE_VALUE_UNRESOLVED",
        "research_semantics": "RESEARCH_GRADE_WITH_LIMITATION; PRESERVE_SIGNED_VALUE; NEVER_COERCE_TO_POSITIVE_QUANTITY",
        "events": evidence,
    }


if __name__ == "__main__":
    root = Path(os.environ.get("NSE_V5_ROOT", "/var/lib/nse-v5"))
    session_date = os.environ.get("V5_SESSION_DATE", "2026-10-14")
    session = root / "prospective" / session_date
    record = build(session)
    atomic_write(session / "incidents" / "negative_ltq_forensics.json",
                 (json.dumps(record, sort_keys=True, separators=(",", ":")) + "\n").encode())
    print(json.dumps({"negative_count": record["negative_count"],
                      "sha256": sha256_file(session / "incidents" / "negative_ltq_forensics.json")}, sort_keys=True))
