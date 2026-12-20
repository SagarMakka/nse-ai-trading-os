"""Lossless decoding of documented Dhan response packets.

Unknown bytes are never discarded by the collector: the raw frame remains the
authority.  This decoder only populates fields explicitly described by Dhan's
feed protocol and never infers trade completeness or exchange sequencing.
"""
from __future__ import annotations

import struct
from typing import Any

from .schema import NormalizedEvent


PACKET_NAMES = {1: "INDEX", 2: "TICKER", 4: "QUOTE", 5: "OI", 6: "PREV_CLOSE",
                7: "MARKET_STATUS", 8: "FULL", 50: "DISCONNECT"}


def packet_type(payload: bytes) -> int | None:
    return payload[0] if payload else None


def header_info(payload: bytes) -> dict[str, int | None]:
    return {"packet_type": packet_type(payload),
            "message_length": struct.unpack_from("<H", payload, 1)[0] if len(payload) >= 3 else None,
            "exchange_segment": payload[3] if len(payload) >= 4 else None,
            "security_id": _u32(payload, 4) if len(payload) >= 8 else None}


def structural_packet_flags(payload: bytes) -> tuple[str, ...]:
    info = header_info(payload)
    flags = []
    if len(payload) < 8:
        flags.append("SHORT_HEADER")
    if info["message_length"] not in (None, 0, len(payload)):
        flags.append("MESSAGE_LENGTH_MISMATCH")
    if info["packet_type"] == 8 and len(payload) < 162:
        flags.append("SHORT_FULL_PACKET")
    return tuple(flags)


def _u32(payload: bytes, offset: int) -> int | None:
    return struct.unpack_from("<I", payload, offset)[0] if len(payload) >= offset + 4 else None


def _i32(payload: bytes, offset: int) -> int | None:
    return struct.unpack_from("<i", payload, offset)[0] if len(payload) >= offset + 4 else None


def _i16(payload: bytes, offset: int) -> int | None:
    return struct.unpack_from("<h", payload, offset)[0] if len(payload) >= offset + 2 else None


def _f32(payload: bytes, offset: int) -> float | None:
    return struct.unpack_from("<f", payload, offset)[0] if len(payload) >= offset + 4 else None


def decode(payload: bytes, *, session_id: str, connection_id: str,
           packet_index: int, received_utc_ns: int) -> NormalizedEvent | None:
    code = packet_type(payload)
    if code not in PACKET_NAMES:
        return None
    security_id = str(_u32(payload, 4)) if len(payload) >= 8 else None
    if code == 2:
        return NormalizedEvent(session_id, connection_id, packet_index, received_utc_ns,
                               security_id, code, ltp=_f32(payload, 8),
                               ltt_epoch=_u32(payload, 12))
    if code == 4:
        # Official quote layout after the 8-byte response header: LTP, int16
        # LTQ, int32 LTT, ATP, volume, sell/buy quantity, then OHLC.
        values = dict(ltp=_f32(payload, 8), last_quantity=_i16(payload, 12),
                      ltt_epoch=_i32(payload, 14), average_traded_price=_f32(payload, 18),
                      cumulative_volume=_i32(payload, 22), total_sell_quantity=_i32(payload, 26),
                      total_buy_quantity=_i32(payload, 30), open=_f32(payload, 34),
                      close=_f32(payload, 38), high=_f32(payload, 42), low=_f32(payload, 46))
        return NormalizedEvent(session_id, connection_id, packet_index, received_utc_ns,
                               security_id, code, **values)
    if code == 8:
        # Official full layout: quote fields, OI triplet, OHLC, then five
        # 20-byte depth levels.  The raw frame remains authoritative.
        values = dict(ltp=_f32(payload, 8), last_quantity=_i16(payload, 12),
                      ltt_epoch=_i32(payload, 14), average_traded_price=_f32(payload, 18),
                      cumulative_volume=_i32(payload, 22), total_sell_quantity=_i32(payload, 26),
                      total_buy_quantity=_i32(payload, 30), open_interest=_i32(payload, 34),
                      highest_open_interest=_i32(payload, 38), lowest_open_interest=_i32(payload, 42),
                      open=_f32(payload, 46), close=_f32(payload, 50), high=_f32(payload, 54),
                      low=_f32(payload, 58))
        depth = []
        for level in range(5):
            offset = 62 + level * 20
            if len(payload) < offset + 20:
                break
            depth.append({"bid_quantity": _i32(payload, offset),
                          "ask_quantity": _i32(payload, offset + 4),
                          "bid_orders": _i16(payload, offset + 8),
                          "ask_orders": _i16(payload, offset + 10),
                          "bid_price": _f32(payload, offset + 12),
                          "ask_price": _f32(payload, offset + 16)})
        return NormalizedEvent(session_id, connection_id, packet_index, received_utc_ns,
                               security_id, code, depth=depth, **values)
    if code == 6:
        return NormalizedEvent(session_id, connection_id, packet_index, received_utc_ns,
                               security_id, code, close=_f32(payload, 8))
    if code == 7:
        return NormalizedEvent(session_id, connection_id, packet_index, received_utc_ns,
                               security_id, code, market_status=_u32(payload, 8))
    if code == 50:
        return NormalizedEvent(session_id, connection_id, packet_index, received_utc_ns,
                               security_id, code)
    return NormalizedEvent(session_id, connection_id, packet_index, received_utc_ns,
                           security_id, code)


def decode_subscription_request(*, request_code: int, segment: str,
                                security_ids: list[str]) -> dict[str, Any]:
    if request_code not in {15, 17, 21, 23}:
        raise ValueError("unsupported read-only subscription code")
    if not security_ids or len(security_ids) > 100:
        raise ValueError("subscription batch must contain 1..100 instruments")
    return {"RequestCode": request_code, "InstrumentCount": len(security_ids),
            "InstrumentList": [{"ExchangeSegment": segment, "SecurityId": str(x)}
                               for x in security_ids]}

