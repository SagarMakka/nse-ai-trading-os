from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone, timedelta
from typing import Any

IST = timezone(timedelta(hours=5, minutes=30))

FACT_PACKET_SCHEMA_VERSION = "1.0.0"
ALLOWED_ACTION_SCOPE = ["SHADOW_ONLY"]
SOURCE = "CP2_SHADOW"

_SECRET_PATTERNS = (
    ".env", "access_token", "api_key", "auth_header", "authentication",
    "authorization", "bearer", "cookie",
    "client_id", "credential", "dhan", "env_content",
    "password", "private_key", "secret", "token",
)


def _redact_secrets(value: Any) -> Any:
    if isinstance(value, dict):
        sanitized: dict[str, Any] = {}
        for key, item in value.items():
            key_lower = str(key).lower()
            if any(p in key_lower for p in _SECRET_PATTERNS):
                continue
            sanitized[key] = _redact_secrets(item)
        return sanitized
    if isinstance(value, (list, tuple)):
        return [_redact_secrets(item) for item in value]
    if isinstance(value, str):
        key_lower = value.lower()
        if any(p in key_lower for p in _SECRET_PATTERNS):
            return "[REDACTED]"
    return value


def compute_fact_hash(packet: dict[str, Any]) -> str:
    core = {
        k: v for k, v in packet.items()
        if k not in {"fact_hash", "issued_at_ist", "expires_at_ist"}
    }
    canonical = json.dumps(core, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def compute_fact_id(packet: dict[str, Any]) -> str:
    raw = packet.get("run_id", "") + packet.get("session_id", "") + packet.get("cycle_id", "")
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def _ist_now() -> str:
    return datetime.now(IST).isoformat(timespec="seconds")


def _ist_future(minutes: int = 5) -> str:
    return (datetime.now(IST) + timedelta(minutes=minutes)).isoformat(timespec="seconds")


def _scoped_symbol_facts(
    final30_symbols: list[str],
    symbol_facts: dict[str, Any],
) -> dict[str, Any]:
    by_symbol = {
        str(symbol).strip().upper(): facts
        for symbol, facts in symbol_facts.items()
        if str(symbol).strip()
    }
    return {
        symbol: _redact_secrets(by_symbol[symbol])
        for symbol in final30_symbols
        if symbol in by_symbol
    }


class FactPacketBuilder:
    def __init__(self) -> None:
        self._fixture_counter = 0

    def build_fixture(self, seed: str = "cp2-fixture-001") -> dict[str, Any]:
        self._fixture_counter += 1
        ts = _ist_now()
        ts_future = _ist_future(5)
        run_id = f"fixture-run-{seed}"
        session_id = f"fixture-session-{seed}"
        cycle_id = f"fixture-cycle-{seed}"

        packet: dict[str, Any] = {
            "schema_version": FACT_PACKET_SCHEMA_VERSION,
            "fact_id": "",
            "fact_hash": "",
            "issued_at_ist": ts,
            "expires_at_ist": ts_future,
            "run_id": run_id,
            "session_id": session_id,
            "cycle_id": cycle_id,
            "market_phase": "FIXTURE_MODE",
            "final30_lock_id": f"fixture_final30_lock_{seed}",
            "final30_lock_hash": hashlib.sha256(seed.encode()).hexdigest(),
            "final30_symbols": ["FIXTURE1", "FIXTURE2", "FIXTURE3"],
            "symbol_facts": {
                "FIXTURE1": {
                    "ltp": 1500.0,
                    "change_pct": 0.5,
                    "volume": 100000,
                    "avg_trade_value": 5000000,
                },
                "FIXTURE2": {
                    "ltp": 2500.0,
                    "change_pct": -0.3,
                    "volume": 50000,
                    "avg_trade_value": 3000000,
                },
                "FIXTURE3": {
                    "ltp": 800.0,
                    "change_pct": 1.2,
                    "volume": 200000,
                    "avg_trade_value": 8000000,
                },
            },
            "position_facts": {},
            "order_facts": [],
            "risk_limit_facts": {
                "max_daily_loss": 50000,
                "max_position_size": 100000,
                "max_leverage": 2.0,
                "current_used_margin": 0,
                "current_drawdown": 0,
            },
            "provider_readiness_facts": {
                "provider_status": "FIXTURE",
                "provider_ready": True,
                "data_freshness_seconds": 0,
            },
            "runtime_blockers": [],
            "allowed_action_scope": list(ALLOWED_ACTION_SCOPE),
            "source": SOURCE,
        }

        packet["fact_id"] = compute_fact_id(packet)
        packet["fact_hash"] = compute_fact_hash(packet)
        return packet

    def build(
        self,
        run_id: str,
        session_id: str,
        cycle_id: str,
        market_phase: str,
        final30_lock_id: str | None = None,
        final30_lock_hash: str | None = None,
        final30_symbols: list[str] | None = None,
        symbol_facts: dict[str, Any] | None = None,
        position_facts: dict[str, Any] | None = None,
        order_facts: list[dict[str, Any]] | None = None,
        risk_limit_facts: dict[str, Any] | None = None,
        provider_readiness_facts: dict[str, Any] | None = None,
        runtime_blockers: list[str] | None = None,
    ) -> dict[str, Any]:
        ts = _ist_now()
        ts_future = _ist_future(5)
        scoped_symbols = list(dict.fromkeys(
            str(symbol).strip().upper()
            for symbol in (final30_symbols or [])
            if str(symbol).strip()
        ))

        packet: dict[str, Any] = {
            "schema_version": FACT_PACKET_SCHEMA_VERSION,
            "fact_id": "",
            "fact_hash": "",
            "issued_at_ist": ts,
            "expires_at_ist": ts_future,
            "run_id": run_id,
            "session_id": session_id,
            "cycle_id": cycle_id,
            "market_phase": market_phase,
            "final30_lock_id": final30_lock_id or f"final30_lock_{run_id}",
            "final30_lock_hash": final30_lock_hash or hashlib.sha256(run_id.encode()).hexdigest(),
            "final30_symbols": scoped_symbols,
            "symbol_facts": _scoped_symbol_facts(scoped_symbols, symbol_facts or {}),
            "position_facts": _redact_secrets(position_facts or {}),
            "order_facts": _redact_secrets(order_facts or []),
            "risk_limit_facts": _redact_secrets(risk_limit_facts or {}),
            "provider_readiness_facts": _redact_secrets(provider_readiness_facts or {}),
            "runtime_blockers": _redact_secrets(runtime_blockers or []),
            "allowed_action_scope": list(ALLOWED_ACTION_SCOPE),
            "source": SOURCE,
        }
        packet["fact_id"] = compute_fact_id(packet)
        packet["fact_hash"] = compute_fact_hash(packet)
        return packet


def build_fixture_fact_packet(seed: str = "cp2-fixture-001") -> dict[str, Any]:
    return FactPacketBuilder().build_fixture(seed=seed)
