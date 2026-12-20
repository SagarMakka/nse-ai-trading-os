from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from typing import Iterable


@dataclass
class QualityAccumulator:
    packet_types: Counter
    security_packets: Counter
    first_received_ns: int | None = None
    last_received_ns: int | None = None
    timestamp_reversals: int = 0
    parser_errors: int = 0
    duplicate_basis: int = 0

    @classmethod
    def create(cls) -> "QualityAccumulator":
        return cls(Counter(), Counter())

    def observe(self, event) -> None:
        self.packet_types[str(event.packet_type)] += 1
        if event.exchange_security_id:
            self.security_packets[event.exchange_security_id] += 1
        if self.last_received_ns is not None and event.received_utc_ns < self.last_received_ns:
            self.timestamp_reversals += 1
        self.first_received_ns = event.received_utc_ns if self.first_received_ns is None else min(self.first_received_ns, event.received_utc_ns)
        self.last_received_ns = event.received_utc_ns if self.last_received_ns is None else max(self.last_received_ns, event.received_utc_ns)

    def report(self) -> dict:
        return {"packet_types": dict(self.packet_types), "security_packets": dict(self.security_packets),
                "first_received_utc_ns": self.first_received_ns, "last_received_utc_ns": self.last_received_ns,
                "timestamp_reversals": self.timestamp_reversals, "parser_errors": self.parser_errors,
                "duplicate_basis_count": self.duplicate_basis}

