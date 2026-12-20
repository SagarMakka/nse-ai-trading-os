from __future__ import annotations

import base64
import hashlib
import json
import math
from dataclasses import asdict, dataclass, field
from typing import Any

from . import NORMALIZATION_VERSION, PARSER_VERSION, RAW_PROTOCOL_VERSION, SCHEMA_VERSION


def canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def sha256_obj(value: Any) -> str:
    return hashlib.sha256(canonical_json(value).encode()).hexdigest()


@dataclass(frozen=True)
class RawFrame:
    capture_session_id: str
    connection_id: str
    packet_index: int
    received_utc_ns: int
    received_monotonic_ns: int
    packet_type: int | None
    payload_length: int
    payload_b64: str
    parser_version: str = PARSER_VERSION
    raw_protocol_version: str = RAW_PROTOCOL_VERSION
    reconnect_generation: int = 0
    source: str = "dhan_websocket"

    @classmethod
    def from_bytes(cls, *, capture_session_id: str, connection_id: str,
                   packet_index: int, received_utc_ns: int,
                   received_monotonic_ns: int, payload: bytes,
                   reconnect_generation: int = 0) -> "RawFrame":
        return cls(capture_session_id, connection_id, packet_index,
                   received_utc_ns, received_monotonic_ns,
                   payload[0] if payload else None, len(payload),
                   base64.b64encode(payload).decode("ascii"),
                   reconnect_generation=reconnect_generation)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class NormalizedEvent:
    capture_session_id: str
    connection_id: str
    packet_index: int
    received_utc_ns: int
    exchange_security_id: str | None
    packet_type: int
    ltp: float | None = None
    ltt_epoch: int | None = None
    last_quantity: int | None = None
    cumulative_volume: int | None = None
    average_traded_price: float | None = None
    total_buy_quantity: int | None = None
    total_sell_quantity: int | None = None
    open: float | None = None
    high: float | None = None
    low: float | None = None
    close: float | None = None
    open_interest: int | None = None
    highest_open_interest: int | None = None
    lowest_open_interest: int | None = None
    depth: list[dict[str, Any]] | None = None
    market_status: int | None = None
    parser_version: str = PARSER_VERSION
    normalization_version: str = NORMALIZATION_VERSION
    quality_flags: tuple[str, ...] = field(default_factory=tuple)
    raw_reference: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def validate_raw(frame: RawFrame) -> None:
    if frame.packet_index < 0 or frame.payload_length < 0:
        raise ValueError("invalid raw frame index/length")
    if len(base64.b64decode(frame.payload_b64)) != frame.payload_length:
        raise ValueError("raw payload length mismatch")
    if not frame.capture_session_id or not frame.connection_id:
        raise ValueError("raw frame identity is required")


def validate_event(event: NormalizedEvent) -> None:
    if event.packet_type not in {1, 2, 4, 5, 6, 7, 8, 50}:
        raise ValueError("unknown Dhan packet type")
    if event.packet_index < 0 or event.received_utc_ns <= 0:
        raise ValueError("invalid normalized event identity")
    for field_name in ("last_quantity", "cumulative_volume", "total_buy_quantity", "total_sell_quantity"):
        value = getattr(event, field_name)
        if value is not None and not isinstance(value, int):
            raise ValueError(f"non-integer {field_name}")


def structural_flags(event: NormalizedEvent, subscribed_ids: set[str]) -> tuple[str, ...]:
    flags = []
    if event.exchange_security_id not in subscribed_ids:
        flags.append("UNEXPECTED_SECURITY_ID")
    for field_name in ("ltp", "average_traded_price", "open", "high", "low", "close"):
        value = getattr(event, field_name)
        if value is not None and not math.isfinite(value):
            flags.append("NONFINITE_PRICE")
    for field_name in ("last_quantity", "cumulative_volume", "total_buy_quantity", "total_sell_quantity",
                       "open_interest", "highest_open_interest", "lowest_open_interest"):
        value = getattr(event, field_name)
        if value is not None and value < 0:
            flags.append(f"NEGATIVE_{field_name.upper()}")
    if event.ltt_epoch is not None and not (0 < event.ltt_epoch < 4102444800):
        flags.append("INVALID_LTT_EPOCH")
    if event.packet_type == 8:
        depth = event.depth or []
        if len(depth) != 5:
            flags.append("DEPTH_LEVEL_COUNT_INVALID")
        for level in depth:
            if any(level.get(k) is not None and level[k] < 0 for k in
                   ("bid_quantity", "ask_quantity", "bid_orders", "ask_orders")):
                flags.append("NEGATIVE_DEPTH_QUANTITY")
            if level.get("bid_price") is not None and level.get("ask_price") is not None:
                if not math.isfinite(level["bid_price"]) or not math.isfinite(level["ask_price"]):
                    flags.append("NONFINITE_DEPTH_PRICE")
    return tuple(dict.fromkeys(flags))

