from __future__ import annotations

import json
import os
import sqlite3
import hashlib
import time
import threading
from contextlib import contextmanager
from uuid import uuid4
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Iterable
from zoneinfo import ZoneInfo

from app import storage
from app.candidate_normalizer import candidate_symbol, normalize_candidates
from app.instruments import find_security_ids
from app.storage import read_json, write_json
from app.zerodha_instruments import bare_symbol, load_zerodha_instruments_cache


IST = ZoneInfo("Asia/Kolkata")

PROVIDER_DHAN = "DHAN"
PROVIDER_ZERODHA = "ZERODHA"
PROVIDERS = (PROVIDER_DHAN, PROVIDER_ZERODHA)

IDENTITY_REGISTRY_READY = "IDENTITY_REGISTRY_READY"
IDENTITY_REGISTRY_PARTIAL = "IDENTITY_REGISTRY_PARTIAL"
IDENTITY_MAPPING_MISSING = "IDENTITY_MAPPING_MISSING"
IDENTITY_MAPPING_AMBIGUOUS = "IDENTITY_MAPPING_AMBIGUOUS"
IDENTITY_MASTER_UNAVAILABLE = "IDENTITY_MASTER_UNAVAILABLE"
IDENTITY_REGISTRY_STALE = "IDENTITY_REGISTRY_STALE"
IDENTITY_REGISTRY_DEGRADED_READY = "IDENTITY_REGISTRY_DEGRADED_READY"
IDENTITY_REGISTRY_INSUFFICIENT_TRADABLE_SYMBOLS = "IDENTITY_REGISTRY_INSUFFICIENT_TRADABLE_SYMBOLS"

HEALTHY = "HEALTHY"
DEGRADED = "DEGRADED"
PARTIAL_SYMBOL_FAILURE = "PARTIAL_SYMBOL_FAILURE"
RECONNECTING = "RECONNECTING"
RECOVERING = "RECOVERING"
UNUSABLE = "UNUSABLE"
AUTH_FAILED = "AUTH_FAILED"
MARKET_CLOSED = "MARKET_CLOSED"
WARMING_UP = "WARMING_UP"

FEED_ALIVE_SYMBOL_TRADING = "FEED_ALIVE_SYMBOL_TRADING"
FEED_ALIVE_NO_RECENT_SYMBOL_TRADE = "FEED_ALIVE_NO_RECENT_SYMBOL_TRADE"
SYMBOL_FEED_UNOBSERVED = "SYMBOL_FEED_UNOBSERVED"
SYMBOL_DATA_STALE = "SYMBOL_DATA_STALE"
PROVIDER_FEED_STALE = "PROVIDER_FEED_STALE"
PROVIDER_FEED_DEGRADED = "PROVIDER_FEED_DEGRADED"
PROVIDER_DISCONNECTED = "PROVIDER_DISCONNECTED"
PROVIDER_FEED_HEALTHY = "PROVIDER_FEED_HEALTHY"
PROVIDER_FEED_LAGGING = "PROVIDER_FEED_LAGGING"
MARKET_DATA_PIPELINE_LAGGING = "MARKET_DATA_PIPELINE_LAGGING"
MARKET_DATA_INGESTION_QUEUE_HEALTHY = "MARKET_DATA_INGESTION_QUEUE_HEALTHY"
MARKET_DATA_INGESTION_QUEUE_PRESSURED = "MARKET_DATA_INGESTION_QUEUE_PRESSURED"
MARKET_DATA_INGESTION_QUEUE_OVERFLOW = "MARKET_DATA_INGESTION_QUEUE_OVERFLOW"
EXCHANGE_OR_MARKET_HALT = "EXCHANGE_OR_MARKET_HALT"

CANDLE_BUILDING = "CANDLE_BUILDING"
CANDLE_COMPLETE = "CANDLE_COMPLETE"
CANDLE_COMPLETE_NO_TRADES = "CANDLE_COMPLETE_NO_TRADES"
CANDLE_WARMING_UP = "CANDLE_WARMING_UP"
CANDLE_GAP_PENDING = "CANDLE_GAP_PENDING"
CANDLE_GAP_REPAIRED = "CANDLE_GAP_REPAIRED"
CANDLE_PROVIDER_SWITCHED = "CANDLE_PROVIDER_SWITCHED"
CANDLE_INVALID = "CANDLE_INVALID"

READY_REDUNDANT = "READY_REDUNDANT"
READY_DEGRADED_PRIMARY_ONLY = "READY_DEGRADED_PRIMARY_ONLY"
BLOCKED_MARKET_DATA_PLANE_NOT_RUNNING = "BLOCKED_MARKET_DATA_PLANE_NOT_RUNNING"
BLOCKED_IDENTITY_REGISTRY = "BLOCKED_IDENTITY_REGISTRY"
BLOCKED_IDENTITY_REGISTRY_INSUFFICIENT = "BLOCKED_IDENTITY_REGISTRY_INSUFFICIENT"
BLOCKED_BOTH_PROVIDERS = "BLOCKED_BOTH_PROVIDERS"
BLOCKED_PROVIDER_BOOTSTRAP = "BLOCKED_PROVIDER_BOOTSTRAP"
BLOCKED_CANONICAL_DATA_STALE = "BLOCKED_CANONICAL_DATA_STALE"
BLOCKED_CANDLE_WARMUP = "BLOCKED_CANDLE_WARMUP"
BLOCKED_CANDLE_GAP = "BLOCKED_CANDLE_GAP"
BLOCKED_FIVE_MINUTE_CANDLES = "BLOCKED_FIVE_MINUTE_CANDLES"
BLOCKED_DHAN_FRESHNESS_INSUFFICIENT = "BLOCKED_DHAN_FRESHNESS_INSUFFICIENT"
BLOCKED_DHAN_COVERAGE_INSUFFICIENT = "BLOCKED_DHAN_COVERAGE_INSUFFICIENT"
BLOCKED_MARKET_DATA_PIPELINE_LAG = "BLOCKED_MARKET_DATA_PIPELINE_LAG"
BLOCKED_MARKET_DATA_INGESTION_QUEUE_OVERFLOW = "BLOCKED_MARKET_DATA_INGESTION_QUEUE_OVERFLOW"
BLOCKED_FINAL30_NOT_READY = "BLOCKED_FINAL30_NOT_READY"
BLOCKED_FINAL30_TRADE_DATA = "BLOCKED_FINAL30_TRADE_DATA"
BLOCKED_PROVIDER_DIVERGENCE = "BLOCKED_PROVIDER_DIVERGENCE"
OUTSIDE_SAFE_START_WINDOW = "OUTSIDE_SAFE_START_WINDOW"

PREMARKET_STOPPED = "PREMARKET_STOPPED"
IDENTITY_PREPARING = "IDENTITY_PREPARING"
IDENTITY_READY = "IDENTITY_READY"
PROVIDERS_CONNECTING = "PROVIDERS_CONNECTING"
BOOTSTRAPPING = "BOOTSTRAPPING"
WARMING_UP_STATE = "WARMING_UP"
MARKET_DATA_READY = "MARKET_DATA_READY"
DEGRADED_STATE = "DEGRADED"
REPAIRING = "REPAIRING"
STOPPING = "STOPPING"
STOPPED = "STOPPED"
FAILED = "FAILED"
MARKET_DATA_PLANE_RUNNING = "MARKET_DATA_PLANE_RUNNING"
MARKET_DATA_PLANE_START_BLOCKED = "MARKET_DATA_PLANE_START_BLOCKED"
MARKET_DATA_PLANE_STORE_READY_ONLY = "MARKET_DATA_PLANE_STORE_READY_ONLY"
MARKET_DATA_PLANE_FAILED = "MARKET_DATA_PLANE_FAILED"

LEGACY_PROJECTION = "LEGACY_PROJECTION"
EMERGENCY_RECOVERY = "EMERGENCY_RECOVERY"
NON_TRADE_AUTHORIZING = "NON_TRADE_AUTHORIZING"

SCHEMA_VERSION = 1
STORE_FILE = "canonical_market_data.sqlite"
STATUS_FILE = "canonical_market_data_plane_status.json"
REGISTRY_FILE = "instrument_identity_registry.json"
MARKET_DATA_WORKER_COMMAND_MARKERS = ("scripts/nse_market_data_plane.py", "run", "--paper")
DEFAULT_HEARTBEAT_STALE_SECONDS = 15
MARKET_DATA_WORKER_LEASE_TTL_SECONDS = 45
_PROCESS_LIFECYCLE_FIELDS = (
    "owner",
    "owner_pid",
    "owner_command",
    "owner_started_at",
    "lifecycle_generation",
    "process_generation",
    "heartbeat_at",
    "heartbeat_stale_seconds",
)


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def today_ist(now: datetime | None = None) -> str:
    return (now or utc_now()).astimezone(IST).date().isoformat()


def parse_ts(raw: Any) -> datetime | None:
    if isinstance(raw, datetime):
        return raw.astimezone(timezone.utc) if raw.tzinfo else raw.replace(tzinfo=timezone.utc)
    if raw in {None, ""}:
        return None
    if isinstance(raw, (int, float)):
        value = float(raw)
        if value > 10_000_000_000:
            value /= 1000.0
        return datetime.fromtimestamp(value, tz=timezone.utc)
    try:
        parsed = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        return parsed.astimezone(timezone.utc) if parsed.tzinfo else parsed.replace(tzinfo=IST).astimezone(timezone.utc)
    except Exception:
        return None


def iso(ts: datetime | None) -> str | None:
    return ts.astimezone(timezone.utc).isoformat() if isinstance(ts, datetime) else None


def event_age_seconds(event_ts: datetime | None, *, now: datetime | None = None) -> float | None:
    if event_ts is None:
        return None
    return ((now or utc_now()) - event_ts).total_seconds()


def pipeline_lag_seconds(socket_ts: datetime | None, receive_ts: datetime | None) -> float | None:
    if socket_ts is None or receive_ts is None:
        return None
    return (receive_ts - socket_ts).total_seconds()


def event_is_fresh(event_ts: datetime | None, receive_ts: datetime | None, *, socket_ts: datetime | None = None, now: datetime | None = None, freshness_seconds: int = 20) -> bool:
    if event_ts is None:
        return False
    now = now or utc_now()
    age = (now - event_ts).total_seconds()
    lag = pipeline_lag_seconds(socket_ts, receive_ts)
    same_trading_date = event_ts.astimezone(IST).date().isoformat() == today_ist(now)
    return bool(same_trading_date and -5 <= age <= freshness_seconds and (lag is None or lag <= freshness_seconds))


def provider_packet_recent(event: "NormalizedProviderEvent", *, now: datetime | None = None, freshness_seconds: int = 20) -> bool:
    now = now or utc_now()
    receive_ts = event.socket_receive_timestamp or event.local_receive_timestamp or event.provider_timestamp
    if receive_ts is None:
        return False
    receive_age = (now - receive_ts).total_seconds()
    lag = pipeline_lag_seconds(event.socket_receive_timestamp, event.local_receive_timestamp)
    return bool(-5 <= receive_age <= freshness_seconds and (lag is None or lag <= freshness_seconds))


def classify_symbol_trade_activity(
    event: "NormalizedProviderEvent" | None,
    *,
    connected: bool = True,
    now: datetime | None = None,
    freshness_seconds: int = 20,
) -> str:
    if not connected:
        return PROVIDER_DISCONNECTED
    if event is None:
        return SYMBOL_FEED_UNOBSERVED
    lag = pipeline_lag_seconds(event.socket_receive_timestamp, event.local_receive_timestamp)
    if lag is not None and lag > freshness_seconds:
        return MARKET_DATA_PIPELINE_LAGGING
    if event_is_fresh(
        event.exchange_timestamp,
        event.local_receive_timestamp,
        socket_ts=event.socket_receive_timestamp,
        now=now,
        freshness_seconds=freshness_seconds,
    ):
        return FEED_ALIVE_SYMBOL_TRADING
    if provider_packet_recent(event, now=now, freshness_seconds=freshness_seconds):
        return FEED_ALIVE_NO_RECENT_SYMBOL_TRADE
    return SYMBOL_DATA_STALE


def market_data_process_identity(pid: int | None) -> dict[str, Any]:
    try:
        pid = int(pid or 0)
    except Exception:
        pid = 0
    if pid <= 0:
        return {"pid": pid, "alive": False, "command": ""}
    proc_root = Path("/proc") / str(pid)
    try:
        raw = (proc_root / "cmdline").read_bytes()
        command = raw.replace(b"\x00", b" ").decode("utf-8", errors="replace").strip()
    except Exception:
        command = ""
    process_state = ""
    process_start_time = ""
    executable = ""
    try:
        for line in (proc_root / "status").read_text(errors="replace").splitlines():
            if line.startswith("State:"):
                process_state = line.split(":", 1)[1].strip()
                break
    except Exception:
        process_state = ""
    try:
        parts = (proc_root / "stat").read_text(errors="replace").split()
        process_start_time = parts[21] if len(parts) > 21 else ""
    except Exception:
        process_start_time = ""
    try:
        executable = os.readlink(proc_root / "exe")
    except Exception:
        executable = ""
    zombie = process_state.startswith("Z")
    alive = proc_root.exists() and bool(command) and not zombie
    identity = None
    if alive:
        identity = hashlib.sha256(
            repr({"pid": pid, "start": process_start_time, "exe": executable, "command": command}).encode()
        ).hexdigest()[:32]
    return {
        "pid": pid,
        "alive": alive,
        "command": command,
        "process_start_time": process_start_time,
        "executable": executable,
        "identity": identity,
        "process_state": process_state,
        "zombie": zombie,
        "command_matches_market_data_worker": all(marker in command for marker in MARKET_DATA_WORKER_COMMAND_MARKERS),
    }


def _heartbeat_fresh(payload: dict[str, Any], *, now: datetime | None = None) -> bool:
    heartbeat = parse_ts(payload.get("heartbeat_at") or payload.get("updated_at"))
    if heartbeat is None:
        return False
    ttl = int(payload.get("heartbeat_stale_seconds") or DEFAULT_HEARTBEAT_STALE_SECONDS)
    return ((now or utc_now()) - heartbeat).total_seconds() <= ttl


def write_market_data_plane_status(payload: dict[str, Any], *, now: datetime | None = None) -> dict[str, Any]:
    current = read_json(STATUS_FILE, {}) or {}
    if not isinstance(current, dict):
        current = {}
    incoming = dict(payload)
    current_generation = int(current.get("lifecycle_generation") or current.get("process_generation") or 0)
    incoming_generation = int(incoming.get("lifecycle_generation") or incoming.get("process_generation") or 0)
    if current_generation and incoming_generation and incoming_generation < current_generation:
        return current
    current_process = market_data_process_identity(current.get("owner_pid"))
    current_running = bool(
        current_process.get("alive")
        and current_process.get("command_matches_market_data_worker")
        and _heartbeat_fresh(current, now=now)
    )
    incoming_has_owner = bool(incoming.get("owner_pid") and incoming.get("owner_command"))
    if current_running and not incoming_has_owner:
        for field in _PROCESS_LIFECYCLE_FIELDS:
            if field in current and field not in incoming:
                incoming[field] = current[field]
        if incoming.get("market_data_plane_state") not in {MARKET_DATA_PLANE_RUNNING, MARKET_DATA_READY, WARMING_UP_STATE, DEGRADED_STATE}:
            incoming["market_data_plane_state"] = current.get("market_data_plane_state")
    write_json(STATUS_FILE, incoming)
    return incoming


def symbol_key(value: Any) -> str:
    if isinstance(value, dict):
        value = candidate_symbol(value) or value.get("symbol")
    return bare_symbol(value).upper().strip()


def dedupe_symbols(values: Iterable[Any], *, limit: int = 450) -> list[str]:
    out: list[str] = []
    for row in normalize_candidates(list(values)):
        symbol = symbol_key(row)
        if symbol and symbol not in out:
            out.append(symbol)
        if len(out) >= limit:
            break
    return out


def as_float(value: Any) -> float | None:
    try:
        if value in {None, ""}:
            return None
        return float(value)
    except Exception:
        return None


def state_path(name: str | Path | None = None) -> Path:
    if name is None:
        name = STORE_FILE
    relative = str(name)
    return storage.resolve_state_path(relative)


@dataclass(frozen=True)
class MarketDataPlanePolicy:
    enabled: bool = True
    primary_provider: str = PROVIDER_DHAN
    backup_provider: str = PROVIDER_ZERODHA
    candidate_subscription_limit: int = 450
    provider_freshness_seconds: int = 15
    symbol_freshness_seconds: int = 20
    provider_health_check_interval_seconds: int = 2
    bootstrap_retry_limit: int = 2
    reconnect_backoff_seconds: int = 3
    resubscribe_retry_limit: int = 3
    failure_observation_seconds: int = 10
    consecutive_unhealthy_checks: int = 2
    recovery_healthy_seconds: int = 30
    minimum_lease_seconds: int = 30
    candle_boundary_preferred_switch: bool = True
    emergency_immediate_failover: bool = True
    provider_recovery_quarantine_seconds: int = 60
    divergence_threshold_bps: float = 35.0
    candle_finalization_grace_seconds: int = 5
    gap_repair_retry_limit: int = 2
    final30_freshness_sla_seconds: int = 20
    supervised_single_provider_degraded_allowed: bool = True
    unattended_dual_provider_required: bool = True
    raw_tape_retention_days: int = 7
    canonical_data_retention_days: int = 14
    provider_event_batch_size: int = 250
    min_trade_ready_final30: int = 20
    min_active_subscription_symbols: int = 20
    supervised_primary_min_freshness_ratio: float = 0.90
    supervised_primary_min_subscription_coverage_ratio: float = 0.90
    ingestion_queue_max_size: int = 4096
    ingestion_batch_max_events: int = 128
    ingestion_batch_flush_interval_seconds: float = 0.10
    ingestion_shutdown_drain_timeout_seconds: float = 5.0
    status_publish_interval_seconds: float = 2.0

    @classmethod
    def from_config(cls, cfg: Any | None = None) -> "MarketDataPlanePolicy":
        def get(name: str, default: Any) -> Any:
            return getattr(cfg, name, os.getenv(name.upper(), default)) if cfg is not None else os.getenv(name.upper(), default)

        def b(name: str, default: bool) -> bool:
            value = get(name, default)
            return value if isinstance(value, bool) else str(value).strip().lower() in {"1", "true", "yes", "on"}

        def i(name: str, default: int) -> int:
            try:
                return int(get(name, default))
            except Exception:
                return default

        def f(name: str, default: float) -> float:
            try:
                return float(get(name, default))
            except Exception:
                return default

        return cls(
            enabled=b("market_data_plane_enabled", True),
            primary_provider=str(get("market_data_plane_primary_provider", PROVIDER_DHAN) or PROVIDER_DHAN).upper(),
            backup_provider=str(get("market_data_plane_backup_provider", PROVIDER_ZERODHA) or PROVIDER_ZERODHA).upper(),
            candidate_subscription_limit=i("market_data_plane_candidate_subscription_limit", 450),
            provider_freshness_seconds=i("market_data_plane_provider_freshness_seconds", 15),
            symbol_freshness_seconds=i("market_data_plane_symbol_freshness_seconds", 20),
            provider_health_check_interval_seconds=i("market_data_plane_provider_health_check_interval_seconds", 2),
            bootstrap_retry_limit=i("market_data_plane_bootstrap_retry_limit", 2),
            reconnect_backoff_seconds=i("market_data_plane_reconnect_backoff_seconds", 3),
            resubscribe_retry_limit=i("market_data_plane_resubscribe_retry_limit", 3),
            failure_observation_seconds=i("market_data_plane_failure_observation_seconds", 10),
            consecutive_unhealthy_checks=i("market_data_plane_consecutive_unhealthy_checks", 2),
            recovery_healthy_seconds=i("market_data_plane_recovery_healthy_seconds", 30),
            minimum_lease_seconds=i("market_data_plane_minimum_lease_seconds", 30),
            candle_boundary_preferred_switch=b("market_data_plane_candle_boundary_preferred_switch", True),
            emergency_immediate_failover=b("market_data_plane_emergency_immediate_failover", True),
            provider_recovery_quarantine_seconds=i("market_data_plane_provider_recovery_quarantine_seconds", 60),
            divergence_threshold_bps=f("market_data_plane_divergence_threshold_bps", 35.0),
            candle_finalization_grace_seconds=i("market_data_plane_candle_finalization_grace_seconds", 5),
            gap_repair_retry_limit=i("market_data_plane_gap_repair_retry_limit", 2),
            final30_freshness_sla_seconds=i("market_data_plane_final30_freshness_sla_seconds", 20),
            supervised_single_provider_degraded_allowed=b("market_data_plane_supervised_single_provider_degraded_allowed", True),
            unattended_dual_provider_required=b("market_data_plane_unattended_dual_provider_required", True),
            raw_tape_retention_days=i("market_data_plane_raw_tape_retention_days", 7),
            canonical_data_retention_days=i("market_data_plane_canonical_data_retention_days", 14),
            provider_event_batch_size=i("market_data_plane_provider_event_batch_size", 250),
            min_trade_ready_final30=i("market_data_plane_min_trade_ready_final30", 20),
            min_active_subscription_symbols=i("market_data_plane_min_active_subscription_symbols", 20),
            supervised_primary_min_freshness_ratio=f("market_data_plane_supervised_primary_min_freshness_ratio", 0.90),
            supervised_primary_min_subscription_coverage_ratio=f("market_data_plane_supervised_primary_min_subscription_coverage_ratio", 0.90),
            ingestion_queue_max_size=i("market_data_plane_ingestion_queue_max_size", 4096),
            ingestion_batch_max_events=i("market_data_plane_ingestion_batch_max_events", 128),
            ingestion_batch_flush_interval_seconds=f("market_data_plane_ingestion_batch_flush_interval_seconds", 0.10),
            ingestion_shutdown_drain_timeout_seconds=f("market_data_plane_ingestion_shutdown_drain_timeout_seconds", 5.0),
            status_publish_interval_seconds=f("market_data_plane_status_publish_interval_seconds", 2.0),
        )


@dataclass(frozen=True)
class InstrumentIdentity:
    exchange: str
    tradingsymbol: str
    series: str = "EQ"
    isin: str | None = None
    dhan_security_id: str | None = None
    dhan_exchange_segment: str = "NSE_EQ"
    zerodha_instrument_token: int | None = None
    zerodha_exchange: str = "NSE"
    tradable: bool = False
    tick_size: float | None = None
    lot_size: int | None = None
    mapping_confidence: float = 0.0
    mapping_source: str = "INSTRUMENT_MASTERS"
    mapping_date: str = ""
    mapping_validation_status: str = IDENTITY_MAPPING_MISSING
    failure_reasons: tuple[str, ...] = ()

    @property
    def canonical_symbol(self) -> str:
        return self.tradingsymbol

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["canonical_symbol"] = self.canonical_symbol
        data["failure_reasons"] = list(self.failure_reasons)
        return data


@dataclass(frozen=True)
class NormalizedProviderEvent:
    canonical_symbol: str
    exchange: str
    series: str
    provider: str
    provider_instrument_id: str
    feed_session_id: str
    connection_id: str
    exchange_timestamp: datetime
    provider_timestamp: datetime | None
    local_receive_timestamp: datetime
    monotonic_receive_marker: float
    last_price: float
    cumulative_volume: int | None = None
    last_traded_quantity: int | None = None
    bid: float | None = None
    ask: float | None = None
    sequence: int | None = None
    quality_flags: tuple[str, ...] = ()
    raw_event_ref: str | None = None
    socket_receive_timestamp: datetime | None = None
    normalized_event_created_timestamp: datetime | None = None
    local_commit_timestamp: datetime | None = None

    def to_record(self) -> dict[str, Any]:
        # Hot-path serializer: avoid dataclasses.asdict() deep-copy overhead
        # for every raw/canonical write.  Events are immutable and contain only
        # scalar/tuple fields, so a shallow explicit record is semantically
        # equivalent while keeping the writer capacity above live tick bursts.
        return {
            "canonical_symbol": self.canonical_symbol,
            "exchange": self.exchange,
            "series": self.series,
            "provider": self.provider,
            "provider_instrument_id": self.provider_instrument_id,
            "feed_session_id": self.feed_session_id,
            "connection_id": self.connection_id,
            "exchange_timestamp": iso(self.exchange_timestamp),
            "provider_timestamp": iso(self.provider_timestamp),
            "local_receive_timestamp": iso(self.local_receive_timestamp),
            "monotonic_receive_marker": self.monotonic_receive_marker,
            "last_price": self.last_price,
            "cumulative_volume": self.cumulative_volume,
            "last_traded_quantity": self.last_traded_quantity,
            "bid": self.bid,
            "ask": self.ask,
            "sequence": self.sequence,
            "quality_flags": list(self.quality_flags),
            "raw_event_ref": self.raw_event_ref,
            "socket_receive_timestamp": iso(self.socket_receive_timestamp),
            "normalized_event_created_timestamp": iso(self.normalized_event_created_timestamp),
            "local_commit_timestamp": iso(self.local_commit_timestamp),
        }

    @classmethod
    def from_quote(cls, symbol: str, provider: str, quote: dict[str, Any], identity: InstrumentIdentity | None = None) -> "NormalizedProviderEvent | None":
        price = as_float(quote.get("last_price") or quote.get("ltp") or quote.get("price"))
        event_ts = parse_ts(quote.get("exchange_timestamp") or quote.get("event_timestamp") or quote.get("timestamp"))
        if not symbol or price is None or event_ts is None:
            return None
        received = parse_ts(quote.get("local_receive_timestamp") or quote.get("received_timestamp") or quote.get("fetched_timestamp")) or utc_now()
        socket_received = parse_ts(quote.get("socket_receive_timestamp"))
        normalized_created = parse_ts(quote.get("normalized_event_created_timestamp"))
        local_commit = parse_ts(quote.get("local_commit_timestamp"))
        provider_ts = parse_ts(quote.get("provider_timestamp") or quote.get("fetched_timestamp"))
        provider_id = (
            quote.get("provider_instrument_id")
            or quote.get("security_id")
            or quote.get("instrument_token")
            or (identity.dhan_security_id if provider == PROVIDER_DHAN and identity else None)
            or (identity.zerodha_instrument_token if provider == PROVIDER_ZERODHA and identity else None)
            or ""
        )
        return cls(
            canonical_symbol=symbol_key(symbol),
            exchange=(identity.exchange if identity else "NSE"),
            series=(identity.series if identity else "EQ"),
            provider=provider.upper(),
            provider_instrument_id=str(provider_id),
            feed_session_id=str(quote.get("feed_session_id") or "REST_BOOTSTRAP"),
            connection_id=str(quote.get("connection_id") or "REST_BOOTSTRAP"),
            exchange_timestamp=event_ts,
            provider_timestamp=provider_ts,
            local_receive_timestamp=received,
            socket_receive_timestamp=socket_received,
            normalized_event_created_timestamp=normalized_created,
            local_commit_timestamp=local_commit,
            monotonic_receive_marker=float(quote.get("monotonic_receive_marker") or time.monotonic()),
            last_price=price,
            cumulative_volume=int(quote["cumulative_volume"]) if quote.get("cumulative_volume") not in {None, ""} else None,
            last_traded_quantity=int(quote["last_traded_quantity"]) if quote.get("last_traded_quantity") not in {None, ""} else None,
            bid=as_float(quote.get("bid")),
            ask=as_float(quote.get("ask")),
            sequence=int(quote["sequence"]) if quote.get("sequence") not in {None, ""} else None,
            quality_flags=tuple(str(x) for x in quote.get("quality_flags") or ()),
            raw_event_ref=quote.get("raw_event_ref"),
        )


class InstrumentIdentityRegistry:
    def __init__(self, *, now: datetime | None = None) -> None:
        self.now = now or utc_now()

    def build(
        self,
        symbols: list[Any],
        *,
        dhan_lookup: Any | None = None,
        zerodha_cache: dict[str, Any] | None = None,
        previous: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        wanted = dedupe_symbols(symbols)
        if not wanted:
            return self._payload([], [], status=IDENTITY_REGISTRY_PARTIAL, failures=["NO_SYMBOLS_REQUESTED"])
        failures: list[str] = []
        dhan_lookup = dhan_lookup or find_security_ids
        try:
            dhan = dhan_lookup(wanted)
        except Exception:
            dhan = {"mapping": {}, "missing": wanted, "debug": {}}
            failures.append("DHAN_MASTER_UNAVAILABLE")
        zcache = zerodha_cache if zerodha_cache is not None else load_zerodha_instruments_cache()
        zinstruments = zcache.get("instruments") if isinstance(zcache.get("instruments"), dict) else {}
        if not isinstance(zinstruments, dict) or not zinstruments:
            failures.append("ZERODHA_MASTER_UNAVAILABLE")

        rows: list[InstrumentIdentity] = []
        for symbol in wanted:
            reasons: list[str] = []
            debug = (dhan.get("debug") or {}).get(symbol) if isinstance(dhan, dict) else {}
            security_id = ((dhan.get("mapping") or {}).get(symbol) if isinstance(dhan, dict) else None)
            zrow = zinstruments.get(f"NSE:{symbol}") or zinstruments.get(symbol)
            token = zrow.get("instrument_token") if isinstance(zrow, dict) else None
            if not security_id:
                reasons.append("DHAN_SECURITY_ID_MISSING")
            if token in {None, ""}:
                reasons.append("ZERODHA_INSTRUMENT_TOKEN_MISSING")
            ambiguous = bool(isinstance(debug, dict) and debug.get("ambiguous"))
            if ambiguous:
                reasons.append("AMBIGUOUS_PROVIDER_MAPPING")
            status = IDENTITY_REGISTRY_READY if not reasons else IDENTITY_MAPPING_AMBIGUOUS if ambiguous else IDENTITY_MAPPING_MISSING
            rows.append(
                InstrumentIdentity(
                    exchange="NSE",
                    tradingsymbol=symbol,
                    series="EQ",
                    isin=(debug or {}).get("isin") if isinstance(debug, dict) else None,
                    dhan_security_id=str(security_id) if security_id else None,
                    dhan_exchange_segment="NSE_EQ",
                    zerodha_instrument_token=int(token) if token not in {None, ""} else None,
                    zerodha_exchange="NSE",
                    tradable=not reasons,
                    tick_size=as_float((zrow or {}).get("tick_size")) if isinstance(zrow, dict) else None,
                    lot_size=int((zrow or {}).get("lot_size")) if isinstance(zrow, dict) and str((zrow or {}).get("lot_size") or "").isdigit() else None,
                    mapping_confidence=1.0 if not reasons else 0.0,
                    mapping_source="DHAN_MASTER+ZERODHA_MASTER",
                    mapping_date=today_ist(self.now),
                    mapping_validation_status=status,
                    failure_reasons=tuple(reasons),
                )
            )
        if any(row.mapping_validation_status == IDENTITY_MAPPING_AMBIGUOUS for row in rows):
            status = IDENTITY_REGISTRY_PARTIAL
        elif all(row.tradable for row in rows) and not failures:
            status = IDENTITY_REGISTRY_READY
        elif failures and not any(row.dhan_security_id or row.zerodha_instrument_token for row in rows):
            status = IDENTITY_MASTER_UNAVAILABLE
        else:
            status = IDENTITY_REGISTRY_PARTIAL
        payload = self._payload(rows, wanted, status=status, failures=failures)
        if status != IDENTITY_REGISTRY_READY and previous and previous.get("status") == IDENTITY_REGISTRY_READY:
            payload["previous_valid_registry_preserved"] = True
            payload["previous_valid_registry_digest"] = previous.get("registry_digest")
        return payload

    def _payload(self, rows: list[InstrumentIdentity], symbols: list[str], *, status: str, failures: list[str]) -> dict[str, Any]:
        active = [row for row in rows if row.dhan_security_id and row.mapping_validation_status != IDENTITY_MAPPING_AMBIGUOUS]
        mapped = [row for row in rows if row.tradable]
        excluded = [row.canonical_symbol for row in rows if row not in active]
        dhan_only = [
            row.canonical_symbol
            for row in active
            if row.dhan_security_id and not row.zerodha_instrument_token
        ]
        dual = [row.canonical_symbol for row in mapped]
        mappings = {row.canonical_symbol: row.to_dict() for row in rows}
        digest_src = json.dumps(mappings, sort_keys=True, separators=(",", ":"), default=str)
        import hashlib

        return {
            "schema_version": SCHEMA_VERSION,
            "status": status,
            "trading_date": today_ist(self.now),
            "updated_at": iso(self.now),
            "requested_symbol_count": len(symbols),
            "tradable_symbol_count": len(active),
            "dual_provider_symbol_count": len(dual),
            "dhan_only_degraded_symbol_count": len(dhan_only),
            "dhan_only_degraded_symbols": dhan_only,
            "excluded_symbol_count": len(excluded),
            "excluded_symbols": excluded,
            "excluded_symbols_sample": excluded[:10],
            "active_subscription_symbols": [row.canonical_symbol for row in active],
            "active_subscription_symbol_count": len(active),
            "identity_mapping_coverage": round(len(active) / len(symbols), 6) if symbols else 0.0,
            "failures": failures,
            "mappings": mappings,
            "registry_digest": hashlib.sha256(digest_src.encode("utf-8")).hexdigest(),
            "atomic": True,
        }

    @staticmethod
    def load_current(*, now: datetime | None = None) -> dict[str, Any]:
        payload = read_json(REGISTRY_FILE, {}) or {}
        if not isinstance(payload, dict):
            return {"status": IDENTITY_REGISTRY_STALE, "mappings": {}}
        if payload.get("trading_date") != today_ist(now):
            return {**payload, "status": IDENTITY_REGISTRY_STALE}
        return payload

    @staticmethod
    def save_if_valid(
        payload: dict[str, Any],
        *,
        previous: dict[str, Any] | None = None,
        min_active_symbols: int = 20,
        allow_degraded: bool = True,
    ) -> dict[str, Any]:
        status = payload.get("status")
        usable_partial = bool(
            allow_degraded
            and status == IDENTITY_REGISTRY_PARTIAL
            and int(payload.get("active_subscription_symbol_count") or payload.get("tradable_symbol_count") or 0) >= min_active_symbols
        )
        if status == IDENTITY_REGISTRY_READY or usable_partial:
            if usable_partial:
                payload = {
                    **payload,
                    "status": IDENTITY_REGISTRY_DEGRADED_READY,
                    "source_status": IDENTITY_REGISTRY_PARTIAL,
                    "identity_degraded": True,
                    "identity_degraded_reason": "PARTIAL_PROVIDER_MAPPING_ACTIVE_DHAN_SUBSCRIPTION_SUFFICIENT",
                }
            write_json(REGISTRY_FILE, payload)
            return payload
        if status == IDENTITY_REGISTRY_PARTIAL:
            payload = {
                **payload,
                "status": IDENTITY_REGISTRY_INSUFFICIENT_TRADABLE_SYMBOLS,
                "source_status": IDENTITY_REGISTRY_PARTIAL,
                "minimum_active_subscription_symbol_count": min_active_symbols,
            }
        if previous and previous.get("status") == IDENTITY_REGISTRY_READY:
            return {**previous, "preserved_after_failed_refresh": True, "failed_refresh": payload}
        return payload


class CanonicalMarketDataStore:
    def __init__(self, path: str | Path | None = None) -> None:
        self.path = Path(path) if path is not None else state_path(STORE_FILE)
        self.write_guard: Callable[[], dict[str, Any]] | None = None

    def set_write_guard(self, guard: Callable[[], dict[str, Any]] | None) -> None:
        self.write_guard = guard

    def _assert_write_authority(self) -> None:
        if self.write_guard is None:
            return
        result = self.write_guard()
        if not result.get("ok"):
            raise RuntimeError(
                f"MARKET_DATA_WORKER_AUTHORITY_LOST:{result.get('status')}"
            )

    def connect(self) -> sqlite3.Connection:
        storage.assert_state_write_allowed(self.path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute("PRAGMA foreign_keys=ON")
        return conn

    @contextmanager
    def read_connection(self):
        """Open an existing store read-only without schema/WAL side effects.

        A short SQLite busy timeout bounds status/readiness under writer lock
        contention. Missing stores are represented as ``None`` so diagnostic
        readers can fail closed without creating a database.
        """
        if not self.path.is_file():
            yield None
            return
        uri = self.path.resolve().as_uri() + "?mode=ro"
        conn = sqlite3.connect(uri, uri=True, timeout=0.25)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA query_only=ON")
            yield conn
        finally:
            conn.close()

    def worker_authority_snapshot(self) -> dict[str, Any] | None:
        """Read the current worker lease without creating or migrating storage."""
        try:
            with self.read_connection() as conn:
                if conn is None:
                    return None
                row = conn.execute(
                    "SELECT trading_date,generation,status,pid,process_identity,heartbeat_at "
                    "FROM market_data_worker_authority WHERE authority_key=1"
                ).fetchone()
                return dict(row) if row is not None else None
        except sqlite3.Error:
            return None

    def initialize(self) -> None:
        with self.connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS schema_version(version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL);
                INSERT OR IGNORE INTO schema_version(version, applied_at) VALUES(1, datetime('now'));
                CREATE TABLE IF NOT EXISTS market_data_worker_authority(
                    authority_key INTEGER PRIMARY KEY CHECK(authority_key=1),
                    trading_date TEXT NOT NULL,
                    generation INTEGER NOT NULL,
                    lease_revision INTEGER NOT NULL,
                    status TEXT NOT NULL,
                    pid INTEGER,
                    process_identity TEXT,
                    process_start_time TEXT,
                    executable TEXT,
                    command_identity TEXT,
                    heartbeat_at TEXT NOT NULL,
                    expires_at TEXT NOT NULL,
                    stop_intent INTEGER NOT NULL DEFAULT 0,
                    stop_reason TEXT,
                    start_token TEXT,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS instrument_identity_registry(
                    trading_date TEXT NOT NULL,
                    canonical_symbol TEXT NOT NULL,
                    payload TEXT NOT NULL,
                    validation_status TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY(trading_date, canonical_symbol)
                );
                CREATE TABLE IF NOT EXISTS raw_provider_events(
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    provider TEXT NOT NULL,
                    canonical_symbol TEXT NOT NULL,
                    worker_generation INTEGER NOT NULL DEFAULT 0,
                    exchange_timestamp TEXT NOT NULL,
                    local_receive_timestamp TEXT NOT NULL,
                    last_price REAL NOT NULL,
                    cumulative_volume INTEGER,
                    feed_session_id TEXT,
                    connection_id TEXT,
                    quality_flags TEXT NOT NULL,
                    payload TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS canonical_market_events(
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    canonical_symbol TEXT NOT NULL,
                    provider TEXT NOT NULL,
                    lease_generation INTEGER NOT NULL,
                    worker_generation INTEGER NOT NULL DEFAULT 0,
                    exchange_timestamp TEXT NOT NULL,
                    local_receive_timestamp TEXT NOT NULL,
                    last_price REAL NOT NULL,
                    cumulative_volume INTEGER,
                    mixed_provider_candle INTEGER NOT NULL DEFAULT 0,
                    payload TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS provider_health_events(
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    provider TEXT NOT NULL,
                    health_state TEXT NOT NULL,
                    reason TEXT,
                    observed_at TEXT NOT NULL,
                    payload TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS provider_lease_events(
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    scope TEXT NOT NULL,
                    symbol TEXT,
                    old_provider TEXT,
                    new_provider TEXT NOT NULL,
                    reason TEXT NOT NULL,
                    health_evidence TEXT NOT NULL,
                    decision_timestamp TEXT NOT NULL,
                    effective_timestamp TEXT NOT NULL,
                    candle_boundary_status TEXT NOT NULL,
                    lease_generation INTEGER NOT NULL,
                    recovery_eligibility TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS candles_1m(
                    symbol TEXT NOT NULL,
                    bucket_start TEXT NOT NULL,
                    open REAL,
                    high REAL,
                    low REAL,
                    close REAL,
                    volume INTEGER NOT NULL DEFAULT 0,
                    tick_count INTEGER NOT NULL DEFAULT 0,
                    provider_provenance TEXT NOT NULL,
                    first_event_timestamp TEXT,
                    last_event_timestamp TEXT,
                    completion_state TEXT NOT NULL,
                    data_quality_state TEXT NOT NULL,
                    payload TEXT NOT NULL,
                    PRIMARY KEY(symbol, bucket_start)
                );
                CREATE TABLE IF NOT EXISTS candles_5m(
                    symbol TEXT NOT NULL,
                    bucket_start TEXT NOT NULL,
                    open REAL,
                    high REAL,
                    low REAL,
                    close REAL,
                    volume INTEGER NOT NULL DEFAULT 0,
                    tick_count INTEGER NOT NULL DEFAULT 0,
                    provider_provenance TEXT NOT NULL,
                    component_minutes TEXT NOT NULL,
                    completion_state TEXT NOT NULL,
                    data_quality_state TEXT NOT NULL,
                    payload TEXT NOT NULL,
                    PRIMARY KEY(symbol, bucket_start)
                );
            """
            )
            columns = {
                str(row["name"])
                for row in conn.execute("PRAGMA table_info(market_data_worker_authority)")
            }
            if "start_token" not in columns:
                conn.execute("ALTER TABLE market_data_worker_authority ADD COLUMN start_token TEXT")
            raw_columns = {
                str(row["name"])
                for row in conn.execute("PRAGMA table_info(raw_provider_events)")
            }
            if "worker_generation" not in raw_columns:
                conn.execute(
                    "ALTER TABLE raw_provider_events ADD COLUMN worker_generation INTEGER NOT NULL DEFAULT 0"
                )
            canonical_columns = {
                str(row["name"])
                for row in conn.execute("PRAGMA table_info(canonical_market_events)")
            }
            if "worker_generation" not in canonical_columns:
                conn.execute(
                    "ALTER TABLE canonical_market_events ADD COLUMN worker_generation INTEGER NOT NULL DEFAULT 0"
                )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_raw_provider_symbol_time "
                "ON raw_provider_events(provider,canonical_symbol,exchange_timestamp)"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_canonical_symbol_time "
                "ON canonical_market_events(canonical_symbol,exchange_timestamp)"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_raw_provider_generation_symbol_time "
                "ON raw_provider_events(provider,canonical_symbol,worker_generation,local_receive_timestamp DESC,id DESC)"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_canonical_generation_symbol_time "
                "ON canonical_market_events(canonical_symbol,worker_generation,local_receive_timestamp DESC,id DESC)"
            )

    def integrity(self) -> dict[str, Any]:
        self.initialize()
        with self.connect() as conn:
            row = conn.execute("PRAGMA integrity_check").fetchone()
            return {"status": "OK" if row and row[0] == "ok" else "CORRUPT", "integrity_check": row[0] if row else None}

    def replace_registry(self, registry: dict[str, Any]) -> None:
        self._assert_write_authority()
        self.initialize()
        with self.connect() as conn:
            if registry.get("status") not in {IDENTITY_REGISTRY_READY, IDENTITY_REGISTRY_DEGRADED_READY}:
                return
            date = registry.get("trading_date") or today_ist()
            conn.execute("DELETE FROM instrument_identity_registry WHERE trading_date = ?", (date,))
            rows = registry.get("mappings") if isinstance(registry.get("mappings"), dict) else {}
            conn.executemany(
                "INSERT INTO instrument_identity_registry(trading_date, canonical_symbol, payload, validation_status, updated_at) VALUES(?, ?, ?, ?, ?)",
                [
                    (
                        date,
                        symbol,
                        json.dumps(row, sort_keys=True, default=str),
                        row.get("mapping_validation_status") or IDENTITY_MAPPING_MISSING,
                        registry.get("updated_at") or iso(utc_now()),
                    )
                    for symbol, row in rows.items()
                ],
            )

    def append_raw_events(self, events: list[NormalizedProviderEvent], *, worker_generation: int = 0) -> float:
        if not events:
            return 0.0
        self._assert_write_authority()
        self.initialize()
        started = time.monotonic()
        with self.connect() as conn:
            conn.executemany(
                """
                INSERT INTO raw_provider_events(provider, canonical_symbol, worker_generation, exchange_timestamp, local_receive_timestamp, last_price,
                cumulative_volume, feed_session_id, connection_id, quality_flags, payload)
                VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        e.provider,
                        e.canonical_symbol,
                        int(worker_generation),
                        iso(e.exchange_timestamp),
                        iso(e.local_receive_timestamp),
                        e.last_price,
                        e.cumulative_volume,
                        e.feed_session_id,
                        e.connection_id,
                        json.dumps(list(e.quality_flags)),
                        json.dumps(e.to_record(), sort_keys=True, default=str),
                    )
                    for e in events
                ],
            )
        return time.monotonic() - started

    def append_canonical_event(self, event: NormalizedProviderEvent, *, lease_generation: int, worker_generation: int = 0, mixed_provider_candle: bool = False) -> float:
        self._assert_write_authority()
        self.initialize()
        started = time.monotonic()
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO canonical_market_events(canonical_symbol, provider, lease_generation, worker_generation, exchange_timestamp,
                local_receive_timestamp, last_price, cumulative_volume, mixed_provider_candle, payload)
                VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    event.canonical_symbol,
                    event.provider,
                    lease_generation,
                    worker_generation,
                    iso(event.exchange_timestamp),
                    iso(event.local_receive_timestamp),
                    event.last_price,
                    event.cumulative_volume,
                    1 if mixed_provider_candle else 0,
                    json.dumps(event.to_record(), sort_keys=True, default=str),
                ),
            )
        return time.monotonic() - started

    def record_health(self, health: dict[str, Any]) -> None:
        self._assert_write_authority()
        self.initialize()
        with self.connect() as conn:
            conn.execute(
                "INSERT INTO provider_health_events(provider, health_state, reason, observed_at, payload) VALUES(?, ?, ?, ?, ?)",
                (
                    health.get("provider"),
                    health.get("health_state"),
                    health.get("reason"),
                    health.get("observed_at") or iso(utc_now()),
                    json.dumps(health, sort_keys=True, default=str),
                ),
            )

    def record_lease(self, lease: dict[str, Any]) -> None:
        self._assert_write_authority()
        self.initialize()
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO provider_lease_events(scope, symbol, old_provider, new_provider, reason, health_evidence,
                decision_timestamp, effective_timestamp, candle_boundary_status, lease_generation, recovery_eligibility)
                VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    lease.get("scope"),
                    lease.get("symbol"),
                    lease.get("old_provider"),
                    lease.get("new_provider"),
                    lease.get("reason"),
                    json.dumps(lease.get("health_evidence") or {}, sort_keys=True, default=str),
                    lease.get("decision_timestamp"),
                    lease.get("effective_timestamp"),
                    lease.get("candle_boundary_status"),
                    int(lease.get("lease_generation") or 0),
                    lease.get("recovery_eligibility") or "",
                ),
            )

    def latest_lease(self, symbol: str) -> dict[str, Any] | None:
        self.initialize()
        with self.connect() as conn:
            row = conn.execute(
                """
                SELECT * FROM provider_lease_events
                WHERE symbol = ?
                ORDER BY lease_generation DESC, id DESC LIMIT 1
                """,
                (symbol,),
            ).fetchone()
        if not row:
            return None
        return {
            "scope": row["scope"],
            "symbol": row["symbol"],
            "old_provider": row["old_provider"],
            "new_provider": row["new_provider"],
            "reason": row["reason"],
            "decision_timestamp": row["decision_timestamp"],
            "effective_timestamp": row["effective_timestamp"],
            "lease_generation": row["lease_generation"],
        }

    def upsert_candle(self, table: str, candle: dict[str, Any]) -> float:
        if table not in {"candles_1m", "candles_5m"}:
            raise ValueError("invalid candle table")
        self._assert_write_authority()
        self.initialize()
        started = time.monotonic()
        with self.connect() as conn:
            self._upsert_candle_on_conn(conn, table, candle)
        return time.monotonic() - started

    def _upsert_candle_on_conn(self, conn: sqlite3.Connection, table: str, candle: dict[str, Any]) -> None:
        existing = conn.execute(
            f"SELECT completion_state FROM {table} WHERE symbol = ? AND bucket_start = ?",
            (candle["symbol"], candle["bucket_start"]),
        ).fetchone()
        if existing and existing["completion_state"] in {CANDLE_COMPLETE, CANDLE_COMPLETE_NO_TRADES} and candle.get("completion_state") != existing["completion_state"]:
            raise RuntimeError("COMPLETED_CANDLE_IMMUTABLE")
        if table == "candles_1m":
            conn.execute(
                """
                INSERT OR REPLACE INTO candles_1m(symbol, bucket_start, open, high, low, close, volume, tick_count,
                provider_provenance, first_event_timestamp, last_event_timestamp, completion_state, data_quality_state, payload)
                VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    candle["symbol"],
                    candle["bucket_start"],
                    candle.get("open"),
                    candle.get("high"),
                    candle.get("low"),
                    candle.get("close"),
                    int(candle.get("volume") or 0),
                    int(candle.get("tick_count") or 0),
                    json.dumps(candle.get("provider_provenance") or []),
                    candle.get("first_event_timestamp"),
                    candle.get("last_event_timestamp"),
                    candle.get("completion_state"),
                    candle.get("data_quality_state"),
                    json.dumps(candle, sort_keys=True, default=str),
                ),
            )
        else:
            conn.execute(
                """
                INSERT OR REPLACE INTO candles_5m(symbol, bucket_start, open, high, low, close, volume, tick_count,
                provider_provenance, component_minutes, completion_state, data_quality_state, payload)
                VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    candle["symbol"],
                    candle["bucket_start"],
                    candle.get("open"),
                    candle.get("high"),
                    candle.get("low"),
                    candle.get("close"),
                    int(candle.get("volume") or 0),
                    int(candle.get("tick_count") or 0),
                    json.dumps(candle.get("provider_provenance") or []),
                    json.dumps(candle.get("component_minutes") or []),
                    candle.get("completion_state"),
                    candle.get("data_quality_state"),
                    json.dumps(candle, sort_keys=True, default=str),
                ),
            )

    def append_market_data_batch(
        self,
        *,
        raw_events: list[NormalizedProviderEvent],
        worker_generation: int = 0,
        canonical_events: list[tuple[NormalizedProviderEvent, int, bool]],
        lease_events: list[dict[str, Any]],
        candles_1m: list[dict[str, Any]],
        candles_5m: list[dict[str, Any]],
    ) -> float:
        if not raw_events and not canonical_events and not lease_events and not candles_1m and not candles_5m:
            return 0.0
        self._assert_write_authority()
        self.initialize()
        started = time.monotonic()
        with self.connect() as conn:
            if raw_events:
                conn.executemany(
                    """
                    INSERT INTO raw_provider_events(provider, canonical_symbol, worker_generation, exchange_timestamp, local_receive_timestamp, last_price,
                    cumulative_volume, feed_session_id, connection_id, quality_flags, payload)
                    VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    [
                        (
                            e.provider,
                            e.canonical_symbol,
                            int(worker_generation),
                            iso(e.exchange_timestamp),
                            iso(e.local_receive_timestamp),
                            e.last_price,
                            e.cumulative_volume,
                            e.feed_session_id,
                            e.connection_id,
                            json.dumps(list(e.quality_flags)),
                            json.dumps(e.to_record(), sort_keys=True, default=str),
                        )
                        for e in raw_events
                    ],
                )
            if lease_events:
                conn.executemany(
                    """
                    INSERT INTO provider_lease_events(scope, symbol, old_provider, new_provider, reason, health_evidence,
                    decision_timestamp, effective_timestamp, candle_boundary_status, lease_generation, recovery_eligibility)
                    VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    [
                        (
                            lease.get("scope"),
                            lease.get("symbol"),
                            lease.get("old_provider"),
                            lease.get("new_provider"),
                            lease.get("reason"),
                            json.dumps(lease.get("health_evidence") or {}, sort_keys=True, default=str),
                            lease.get("decision_timestamp"),
                            lease.get("effective_timestamp"),
                            lease.get("candle_boundary_status"),
                            int(lease.get("lease_generation") or 0),
                            lease.get("recovery_eligibility") or "",
                        )
                        for lease in lease_events
                    ],
                )
            if canonical_events:
                conn.executemany(
                    """
                    INSERT INTO canonical_market_events(canonical_symbol, provider, lease_generation, worker_generation, exchange_timestamp,
                    local_receive_timestamp, last_price, cumulative_volume, mixed_provider_candle, payload)
                    VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    [
                        (
                            event.canonical_symbol,
                            event.provider,
                            lease_generation,
                            int(worker_generation),
                            iso(event.exchange_timestamp),
                            iso(event.local_receive_timestamp),
                            event.last_price,
                            event.cumulative_volume,
                            1 if mixed_provider_candle else 0,
                            json.dumps(event.to_record(), sort_keys=True, default=str),
                        )
                        for event, lease_generation, mixed_provider_candle in canonical_events
                    ],
                )
            for candle in candles_1m:
                self._upsert_candle_on_conn(conn, "candles_1m", candle)
            for candle in candles_5m:
                self._upsert_candle_on_conn(conn, "candles_5m", candle)
        return time.monotonic() - started

    def candle_completed(self, table: str, symbol: str, bucket_start: str) -> bool:
        if table not in {"candles_1m", "candles_5m"}:
            raise ValueError("invalid candle table")
        self.initialize()
        with self.connect() as conn:
            row = conn.execute(
                f"SELECT completion_state FROM {table} WHERE symbol = ? AND bucket_start = ?",
                (symbol, bucket_start),
            ).fetchone()
        return bool(row and row["completion_state"] in {CANDLE_COMPLETE, CANDLE_COMPLETE_NO_TRADES})

    def completed_candle_keys(self, table: str, keys: Iterable[tuple[str, str]]) -> set[tuple[str, str]]:
        """Return completed candle keys using one batched read.

        The live ingestion writer receives batches of provider events.  The
        previous critical path called ``candle_completed`` for each canonical
        event, which reopened/initialized SQLite for every tick.  On real
        market traffic that work is outside the measured SQLite commit section
        and can dominate batch wall time.  This helper preserves the exact
        immutable-completed-candle semantics while moving the lookup to one
        bounded batch query.
        """

        if table not in {"candles_1m", "candles_5m"}:
            raise ValueError("invalid candle table")
        normalized = sorted({(symbol_key(symbol), str(bucket)) for symbol, bucket in keys if symbol and bucket})
        if not normalized:
            return set()
        self.initialize()
        placeholders = ",".join("(?, ?)" for _ in normalized)
        params = tuple(value for key in normalized for value in key)
        with self.connect() as conn:
            rows = conn.execute(
                f"""
                SELECT symbol, bucket_start
                FROM {table}
                WHERE (symbol, bucket_start) IN ({placeholders})
                  AND completion_state IN (?, ?)
                """,
                (*params, CANDLE_COMPLETE, CANDLE_COMPLETE_NO_TRADES),
            ).fetchall()
        return {(str(row["symbol"]), str(row["bucket_start"])) for row in rows}

    def completed_1m_candles(self, symbols: list[str], *, trading_date: str | None = None) -> list[dict[str, Any]]:
        if not symbols:
            return []
        placeholders = ",".join("?" for _ in symbols)
        date_params: tuple[Any, ...] = ()
        date_clause = ""
        if trading_date:
            day_start = datetime.fromisoformat(f"{trading_date}T09:15:00").replace(tzinfo=IST).astimezone(timezone.utc)
            day_close = datetime.fromisoformat(f"{trading_date}T15:30:00").replace(tzinfo=IST).astimezone(timezone.utc)
            date_clause = " AND bucket_start >= ? AND bucket_start < ?"
            date_params = (iso(day_start), iso(day_close))
        with self.read_connection() as conn:
            if conn is None:
                return []
            rows = conn.execute(
                f"""
                SELECT * FROM candles_1m
                WHERE symbol IN ({placeholders}){date_clause} AND completion_state IN (?, ?)
                ORDER BY bucket_start ASC, symbol ASC
                """,
                (*symbols, *date_params, CANDLE_COMPLETE, CANDLE_COMPLETE_NO_TRADES),
            ).fetchall()
        out: list[dict[str, Any]] = []
        for row in rows:
            payload = {}
            try:
                payload = json.loads(row["payload"] or "{}")
            except Exception:
                payload = {}
            out.append(
                {
                    **payload,
                    "symbol": row["symbol"],
                    "bucket_start": row["bucket_start"],
                    "open": row["open"],
                    "high": row["high"],
                    "low": row["low"],
                    "close": row["close"],
                    "volume": row["volume"],
                    "tick_count": row["tick_count"],
                    "completion_state": row["completion_state"],
                    "data_quality_state": row["data_quality_state"],
                }
            )
        return out

    def rebuild_missing_completed_1m_from_canonical(
        self,
        symbols: list[str],
        *,
        now: datetime | None = None,
        finalization_grace_seconds: int = 0,
    ) -> tuple[list[dict[str, Any]], float]:
        self.initialize()
        symbols = dedupe_symbols(symbols)
        if not symbols:
            return [], 0.0
        now = now or utc_now()
        cutoff = now - timedelta(minutes=1, seconds=finalization_grace_seconds)
        trading_date = today_ist(now)
        placeholders = ",".join("?" for _ in symbols)
        with self.connect() as conn:
            rows = conn.execute(
                f"""
                SELECT id, canonical_symbol, provider, lease_generation, exchange_timestamp, local_receive_timestamp,
                       last_price, cumulative_volume, mixed_provider_candle, payload
                FROM canonical_market_events
                WHERE canonical_symbol IN ({placeholders}) AND exchange_timestamp <= ?
                ORDER BY exchange_timestamp ASC, id ASC
                """,
                (*symbols, iso(now)),
            ).fetchall()
            existing = {
                (row["symbol"], row["bucket_start"])
                for row in conn.execute(
                    f"SELECT symbol, bucket_start FROM candles_1m WHERE symbol IN ({placeholders})",
                    (*symbols,),
                ).fetchall()
            }
        grouped: dict[tuple[str, str], list[sqlite3.Row]] = {}
        for row in rows:
            event_ts = parse_ts(row["exchange_timestamp"])
            if event_ts is None or event_ts.astimezone(IST).date().isoformat() != trading_date:
                continue
            bucket_ts = CandleFactory.bucket_start(event_ts, 1)
            if bucket_ts > cutoff:
                continue
            try:
                payload = json.loads(row["payload"] or "{}")
            except Exception:
                payload = {}
            flags = set(payload.get("quality_flags") or [])
            if "SNAPSHOT_BOOTSTRAP" in flags:
                continue
            bucket = iso(bucket_ts) or ""
            key = (row["canonical_symbol"], bucket)
            if key in existing:
                continue
            grouped.setdefault(key, []).append(row)
        candles: list[dict[str, Any]] = []
        for (symbol, bucket), events in sorted(grouped.items(), key=lambda item: (item[0][1], item[0][0])):
            prices = [float(row["last_price"]) for row in events]
            providers: list[str] = []
            lease_generations: list[int] = []
            mixed_provider = False
            cumulative = [int(row["cumulative_volume"]) for row in events if row["cumulative_volume"] is not None]
            for row in events:
                provider = str(row["provider"] or "")
                if provider and provider not in providers:
                    providers.append(provider)
                generation = int(row["lease_generation"] or 0)
                if generation and generation not in lease_generations:
                    lease_generations.append(generation)
                mixed_provider = mixed_provider or bool(row["mixed_provider_candle"])
            state = CANDLE_PROVIDER_SWITCHED if mixed_provider or len(providers) > 1 else CANDLE_COMPLETE
            volume = max(cumulative) - min(cumulative) if len(cumulative) >= 2 and max(cumulative) >= min(cumulative) else 0
            candles.append(
                {
                    "symbol": symbol,
                    "bucket_start": bucket,
                    "open": prices[0],
                    "high": max(prices),
                    "low": min(prices),
                    "close": prices[-1],
                    "volume": volume,
                    "tick_count": len(events),
                    "provider_provenance": providers,
                    "first_event_timestamp": events[0]["exchange_timestamp"],
                    "last_event_timestamp": events[-1]["exchange_timestamp"],
                    "completion_state": state,
                    "data_quality_state": state,
                    "lease_generations": lease_generations,
                    "rebuilt_from_canonical_events": True,
                }
            )
        started = time.monotonic()
        for candle in candles:
            self.upsert_candle("candles_1m", candle)
        return candles, time.monotonic() - started

    def rebuild_missing_completed_1m_from_canonical_buckets(
        self,
        bucket_keys: Iterable[tuple[str, datetime | str]],
        *,
        now: datetime | None = None,
        finalization_grace_seconds: int = 0,
    ) -> tuple[list[dict[str, Any]], float]:
        self.initialize()
        now = now or utc_now()
        cutoff = now - timedelta(minutes=1, seconds=finalization_grace_seconds)
        trading_date = today_ist(now)
        normalized: set[tuple[str, str]] = set()
        for symbol, raw_bucket in bucket_keys:
            normalized_symbol = symbol_key(symbol)
            bucket_ts = parse_ts(raw_bucket) if not isinstance(raw_bucket, datetime) else raw_bucket
            if not normalized_symbol or bucket_ts is None:
                continue
            bucket_ts = CandleFactory.bucket_start(bucket_ts, 1)
            if bucket_ts > cutoff:
                continue
            if bucket_ts.astimezone(IST).date().isoformat() != trading_date:
                continue
            normalized.add((normalized_symbol, iso(bucket_ts) or ""))
        if not normalized:
            return [], 0.0

        grouped: dict[tuple[str, str], list[sqlite3.Row]] = {}
        with self.connect() as conn:
            existing = {
                (row["symbol"], row["bucket_start"])
                for row in conn.execute(
                    f"SELECT symbol, bucket_start FROM candles_1m WHERE (symbol, bucket_start) IN ({','.join('(?, ?)' for _ in normalized)})",
                    tuple(value for key in sorted(normalized) for value in key),
                ).fetchall()
            }
            missing = sorted(normalized - existing)
            if not missing:
                return [], 0.0
            for symbol, bucket in missing:
                bucket_ts = parse_ts(bucket)
                if bucket_ts is None:
                    continue
                rows = conn.execute(
                    """
                    SELECT id, canonical_symbol, provider, lease_generation, exchange_timestamp, local_receive_timestamp,
                           last_price, cumulative_volume, mixed_provider_candle, payload
                    FROM canonical_market_events
                    WHERE canonical_symbol = ? AND exchange_timestamp >= ? AND exchange_timestamp < ?
                    ORDER BY exchange_timestamp ASC, id ASC
                    """,
                    (symbol, iso(bucket_ts), iso(bucket_ts + timedelta(minutes=1))),
                ).fetchall()
                grouped[(symbol, bucket)] = rows

        candles: list[dict[str, Any]] = []
        for (symbol, bucket), events in sorted(grouped.items(), key=lambda item: (item[0][1], item[0][0])):
            usable: list[sqlite3.Row] = []
            for row in events:
                try:
                    payload = json.loads(row["payload"] or "{}")
                except Exception:
                    payload = {}
                flags = set(payload.get("quality_flags") or [])
                if "SNAPSHOT_BOOTSTRAP" not in flags:
                    usable.append(row)
            if not usable:
                continue
            prices = [float(row["last_price"]) for row in usable]
            providers: list[str] = []
            lease_generations: list[int] = []
            mixed_provider = False
            cumulative = [int(row["cumulative_volume"]) for row in usable if row["cumulative_volume"] is not None]
            for row in usable:
                provider = str(row["provider"] or "")
                if provider and provider not in providers:
                    providers.append(provider)
                generation = int(row["lease_generation"] or 0)
                if generation and generation not in lease_generations:
                    lease_generations.append(generation)
                mixed_provider = mixed_provider or bool(row["mixed_provider_candle"])
            state = CANDLE_PROVIDER_SWITCHED if mixed_provider or len(providers) > 1 else CANDLE_COMPLETE
            volume = max(cumulative) - min(cumulative) if len(cumulative) >= 2 and max(cumulative) >= min(cumulative) else 0
            candles.append(
                {
                    "symbol": symbol,
                    "bucket_start": bucket,
                    "open": prices[0],
                    "high": max(prices),
                    "low": min(prices),
                    "close": prices[-1],
                    "volume": volume,
                    "tick_count": len(usable),
                    "provider_provenance": providers,
                    "first_event_timestamp": usable[0]["exchange_timestamp"],
                    "last_event_timestamp": usable[-1]["exchange_timestamp"],
                    "completion_state": state,
                    "data_quality_state": state,
                    "lease_generations": lease_generations,
                    "rebuilt_from_canonical_events": True,
                }
            )
        started = time.monotonic()
        if candles:
            with self.connect() as conn:
                for candle in candles:
                    self._upsert_candle_on_conn(conn, "candles_1m", candle)
        return candles, time.monotonic() - started

    def aggregate_missing_5m_from_completed_1m(self, symbols: list[str]) -> tuple[list[dict[str, Any]], float]:
        self.initialize()
        symbols = dedupe_symbols(symbols)
        if not symbols:
            return [], 0.0
        candidates = CandleFactory.aggregate_5m(self.completed_1m_candles(symbols))
        if not candidates:
            return [], 0.0
        placeholders = ",".join("(?, ?)" for _ in candidates)
        params: list[Any] = []
        for candle in candidates:
            params.extend([candle["symbol"], candle["bucket_start"]])
        with self.connect() as conn:
            existing = {
                (row["symbol"], row["bucket_start"])
                for row in conn.execute(
                    f"SELECT symbol, bucket_start FROM candles_5m WHERE (symbol, bucket_start) IN ({placeholders})",
                    tuple(params),
                ).fetchall()
            }
        missing = [candle for candle in candidates if (candle["symbol"], candle["bucket_start"]) not in existing]
        started = time.monotonic()
        for candle in missing:
            self.upsert_candle("candles_5m", candle)
        return missing, time.monotonic() - started

    def aggregate_missing_5m_from_completed_1m_buckets(
        self,
        bucket_keys: Iterable[tuple[str, datetime | str]],
    ) -> tuple[list[dict[str, Any]], float]:
        self.initialize()
        normalized: set[tuple[str, str]] = set()
        for symbol, raw_bucket in bucket_keys:
            normalized_symbol = symbol_key(symbol)
            bucket_ts = parse_ts(raw_bucket) if not isinstance(raw_bucket, datetime) else raw_bucket
            if not normalized_symbol or bucket_ts is None:
                continue
            normalized.add((normalized_symbol, iso(CandleFactory.bucket_start(bucket_ts, 5)) or ""))
        if not normalized:
            return [], 0.0
        placeholders = ",".join("(?, ?)" for _ in normalized)
        params = tuple(value for key in sorted(normalized) for value in key)
        candidates: list[dict[str, Any]] = []
        with self.connect() as conn:
            existing = {
                (row["symbol"], row["bucket_start"])
                for row in conn.execute(
                    f"SELECT symbol, bucket_start FROM candles_5m WHERE (symbol, bucket_start) IN ({placeholders})",
                    params,
                ).fetchall()
            }
            for symbol, bucket in sorted(normalized - existing):
                bucket_ts = parse_ts(bucket)
                if bucket_ts is None:
                    continue
                rows = conn.execute(
                    """
                    SELECT * FROM candles_1m
                    WHERE symbol = ? AND bucket_start >= ? AND bucket_start < ? AND completion_state IN (?, ?)
                    ORDER BY bucket_start ASC
                    """,
                    (symbol, bucket, iso(bucket_ts + timedelta(minutes=5)), CANDLE_COMPLETE, CANDLE_COMPLETE_NO_TRADES),
                ).fetchall()
                one_minute: list[dict[str, Any]] = []
                for row in rows:
                    payload = {}
                    try:
                        payload = json.loads(row["payload"] or "{}")
                    except Exception:
                        payload = {}
                    one_minute.append(
                        {
                            **payload,
                            "symbol": row["symbol"],
                            "bucket_start": row["bucket_start"],
                            "open": row["open"],
                            "high": row["high"],
                            "low": row["low"],
                            "close": row["close"],
                            "volume": row["volume"],
                            "tick_count": row["tick_count"],
                            "completion_state": row["completion_state"],
                            "data_quality_state": row["data_quality_state"],
                        }
                    )
                candidates.extend(CandleFactory.aggregate_5m(one_minute))
        started = time.monotonic()
        if candidates:
            with self.connect() as conn:
                for candle in candidates:
                    self._upsert_candle_on_conn(conn, "candles_5m", candle)
        return candidates, time.monotonic() - started

    def five_minute_diagnostics(self, symbols: list[str], *, trading_date: str | None = None) -> dict[str, Any]:
        rows = self.completed_1m_candles(symbols, trading_date=trading_date)
        by_symbol: dict[str, dict[str, dict[str, Any]]] = {}
        for row in rows:
            symbol = str(row.get("symbol") or "")
            bucket = str(row.get("bucket_start") or "")
            if symbol and bucket:
                by_symbol.setdefault(symbol, {})[bucket] = row
        eligible = 0
        incomplete = 0
        missing = 0
        latest_eligible: str | None = None
        for by_bucket in by_symbol.values():
            starts = [parse_ts(bucket) for bucket in by_bucket]
            aligned = sorted({CandleFactory.bucket_start(start, 5) for start in starts if start is not None})
            for window_start in aligned:
                expected = [iso(window_start + timedelta(minutes=i)) for i in range(5)]
                present = [bucket for bucket in expected if bucket in by_bucket]
                if len(present) == 5:
                    eligible += 1
                    latest_eligible = iso(window_start)
                else:
                    incomplete += 1
                    missing += 5 - len(present)
        if not self.path.is_file():
            return {
                "eligible_aligned_window_count": eligible,
                "incomplete_window_count": incomplete,
                "missing_component_minute_count": missing,
                "aggregated_5m_count": 0,
                "duplicate_5m_suppressed_count": eligible,
                "latest_eligible_window_start": latest_eligible,
                "latest_completed_5m_bucket": None,
            }
        date_clause = ""
        date_params: tuple[Any, ...] = ()
        if trading_date:
            day_start = datetime.fromisoformat(f"{trading_date}T09:15:00").replace(tzinfo=IST).astimezone(timezone.utc)
            day_close = datetime.fromisoformat(f"{trading_date}T15:30:00").replace(tzinfo=IST).astimezone(timezone.utc)
            date_clause = " AND symbol IN (" + ",".join("?" for _ in symbols) + ") AND bucket_start >= ? AND bucket_start < ?"
            date_params = (*symbols, iso(day_start), iso(day_close))
        with self.read_connection() as conn:
            if conn is None:
                aggregated = 0
                latest_completed = None
            else:
                count_query = "SELECT COUNT(*) FROM candles_5m WHERE completion_state IN (?, ?)" + date_clause
                latest_query = "SELECT MAX(bucket_start) FROM candles_5m WHERE completion_state IN (?, ?)" + date_clause
                aggregated = conn.execute(count_query, (CANDLE_COMPLETE, CANDLE_COMPLETE_NO_TRADES, *date_params)).fetchone()[0]
                latest_completed = conn.execute(latest_query, (CANDLE_COMPLETE, CANDLE_COMPLETE_NO_TRADES, *date_params)).fetchone()[0]
        return {
            "eligible_aligned_window_count": eligible,
            "incomplete_window_count": incomplete,
            "missing_component_minute_count": missing,
            "aggregated_5m_count": int(aggregated or 0),
            "duplicate_5m_suppressed_count": max(0, eligible - int(aggregated or 0)),
            "latest_eligible_window_start": latest_eligible,
            "latest_completed_5m_bucket": latest_completed,
        }

    def latest_canonical(self, symbols: list[str], *, now: datetime | None = None, freshness_seconds: int = 20, worker_generation: int | None = None) -> dict[str, dict[str, Any]]:
        now = now or utc_now()
        out: dict[str, dict[str, Any]] = {}
        with self.read_connection() as conn:
            if conn is None:
                return out
            for symbol in symbols:
                if worker_generation is None:
                    query = "SELECT * FROM canonical_market_events WHERE canonical_symbol = ? ORDER BY local_receive_timestamp DESC, id DESC LIMIT 1"
                    params = (symbol,)
                else:
                    query = "SELECT * FROM canonical_market_events WHERE canonical_symbol = ? AND worker_generation = ? ORDER BY local_receive_timestamp DESC, id DESC LIMIT 1"
                    params = (symbol, worker_generation)
                row = conn.execute(query, params).fetchone()
                if not row:
                    continue
                payload = {}
                try:
                    payload = json.loads(row["payload"] or "{}")
                except Exception:
                    payload = {}
                event_ts = parse_ts(row["exchange_timestamp"])
                received_ts = parse_ts(row["local_receive_timestamp"])
                socket_ts = parse_ts(payload.get("socket_receive_timestamp"))
                age = int(event_age_seconds(event_ts, now=now)) if event_ts else None
                receive_age = int((now - received_ts).total_seconds()) if received_ts else None
                pipeline_lag = pipeline_lag_seconds(socket_ts, received_ts)
                out[symbol] = {
                    "symbol": symbol,
                    "provider": row["provider"],
                    "ltp": row["last_price"],
                    "event_timestamp": row["exchange_timestamp"],
                    "received_timestamp": row["local_receive_timestamp"],
                    "socket_receive_timestamp": iso(socket_ts),
                    "age_seconds": max(0, age) if age is not None else None,
                    "symbol_trade_age_seconds": max(0, age) if age is not None else None,
                    "receive_age_seconds": max(0, receive_age) if receive_age is not None else None,
                    "pipeline_lag_seconds": round(pipeline_lag, 6) if pipeline_lag is not None else None,
                    "fresh": event_is_fresh(event_ts, received_ts, socket_ts=socket_ts, now=now, freshness_seconds=freshness_seconds),
                    "lease_generation": row["lease_generation"],
                    "canonical": True,
                }
        return out

    def latest_provider_events(self, symbols: list[str], *, now: datetime | None = None, worker_generation: int | None = None) -> dict[str, dict[str, NormalizedProviderEvent]]:
        _ = now or utc_now()
        out: dict[str, dict[str, NormalizedProviderEvent]] = {provider: {} for provider in PROVIDERS}
        with self.read_connection() as conn:
            if conn is None:
                return out
            for symbol in symbols:
                for provider in PROVIDERS:
                    if worker_generation is None:
                        query = "SELECT * FROM raw_provider_events WHERE provider = ? AND canonical_symbol = ? ORDER BY local_receive_timestamp DESC, id DESC LIMIT 1"
                        params = (provider, symbol)
                    else:
                        query = "SELECT * FROM raw_provider_events WHERE provider = ? AND canonical_symbol = ? AND worker_generation = ? ORDER BY local_receive_timestamp DESC, id DESC LIMIT 1"
                        params = (provider, symbol, worker_generation)
                    row = conn.execute(query, params).fetchone()
                    if not row:
                        continue
                    payload = {}
                    try:
                        payload = json.loads(row["payload"] or "{}")
                    except Exception:
                        payload = {}
                    event = NormalizedProviderEvent.from_quote(
                        symbol,
                        provider,
                        {
                            **payload,
                            "symbol": symbol,
                            "last_price": row["last_price"],
                            "exchange_timestamp": row["exchange_timestamp"],
                            "local_receive_timestamp": row["local_receive_timestamp"],
                            "cumulative_volume": row["cumulative_volume"],
                            "feed_session_id": payload.get("feed_session_id") or row["feed_session_id"],
                            "connection_id": payload.get("connection_id") or row["connection_id"],
                        },
                    )
                    if event is not None:
                        out[provider][symbol] = event
        return out

    def candle_coverage(self, symbols: list[str], *, trading_date: str | None = None) -> dict[str, Any]:
        if not symbols:
            return {"completed_1m_count": 0, "completed_5m_count": 0, "missing_1m": [], "missing_5m": []}
        placeholders = ",".join("?" for _ in symbols)
        params: tuple[Any, ...] = tuple(symbols)
        date_clause = ""
        if trading_date:
            day_start = datetime.fromisoformat(f"{trading_date}T09:15:00").replace(tzinfo=IST).astimezone(timezone.utc)
            day_close = datetime.fromisoformat(f"{trading_date}T15:30:00").replace(tzinfo=IST).astimezone(timezone.utc)
            date_clause = " AND bucket_start >= ? AND bucket_start < ?"
            params = (*params, iso(day_start), iso(day_close))
        with self.read_connection() as conn:
            if conn is None:
                one = {}
                five = {}
                rows_one = rows_five = []
            else:
                rows_one = conn.execute(
                    f"SELECT symbol, MAX(bucket_start) AS bucket_start FROM candles_1m WHERE symbol IN ({placeholders}) AND completion_state IN (?, ?){date_clause} GROUP BY symbol",
                    (*params[:len(symbols)], CANDLE_COMPLETE, CANDLE_COMPLETE_NO_TRADES, *params[len(symbols):]),
                )
                rows_five = conn.execute(
                    f"SELECT symbol, MAX(bucket_start) AS bucket_start FROM candles_5m WHERE symbol IN ({placeholders}) AND completion_state IN (?, ?){date_clause} GROUP BY symbol",
                    (*params[:len(symbols)], CANDLE_COMPLETE, CANDLE_COMPLETE_NO_TRADES, *params[len(symbols):]),
                )
            one = {
                row["symbol"]: row
                for row in rows_one
            }
            five = {
                row["symbol"]: row
                for row in rows_five
            }
        return {
            "completed_1m_count": len([s for s in symbols if s in one]),
            "completed_5m_count": len([s for s in symbols if s in five]),
            "missing_1m": [s for s in symbols if s not in one],
            "missing_5m": [s for s in symbols if s not in five],
        }


class MarketDataWorkerAuthority:
    """SQLite-backed single-writer lease for canonical market-data writes.

    Status JSON deliberately has no role in admission.  Every worker owns a
    generation tied to the exact Linux process identity and must renew it
    before continuing canonical writes.
    """

    def __init__(self, store: CanonicalMarketDataStore, *, ttl_seconds: int = MARKET_DATA_WORKER_LEASE_TTL_SECONDS) -> None:
        self.store = store
        self.ttl_seconds = max(1, int(ttl_seconds))
        self.generation: int | None = None
        self.pid: int | None = None
        self.process_identity: str | None = None
        # Heartbeat callers in one worker (the dedicated heartbeat thread and
        # the worker loop) share this authority object. Serialize the
        # read/compare/update sequence so an authorized same-owner heartbeat
        # cannot invalidate its sibling caller's CAS snapshot. A different
        # process still fails the SQL predicates and remains fail-closed.
        self._heartbeat_lock = threading.Lock()

    def _identity(self, pid: int | None = None) -> dict[str, Any]:
        return market_data_process_identity(pid if pid is not None else os.getpid())

    def _expired(self, row: dict[str, Any], now: datetime) -> bool:
        expires = parse_ts(row.get("expires_at"))
        return expires is None or now >= expires

    def _matches(self, row: dict[str, Any]) -> bool:
        current = self._identity(int(row.get("pid") or 0))
        return bool(current.get("alive") and current.get("identity") and current.get("identity") == row.get("process_identity"))

    def reserve_start(self, *, command: str | None = None, now: datetime | None = None) -> dict[str, Any]:
        self.store.initialize()
        now = now or utc_now()
        identity = self._identity(os.getpid())
        if not identity.get("alive") or not identity.get("identity"):
            return {"ok": False, "status": "MARKET_DATA_WORKER_PROCESS_IDENTITY_UNAVAILABLE"}
        token = uuid4().hex
        with self.store.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            existing_row = conn.execute("SELECT * FROM market_data_worker_authority WHERE authority_key=1").fetchone()
            existing = dict(existing_row) if existing_row else {}
            if existing and str(existing.get("status") or "").upper() in {"ACTIVE", "STOPPING", "STARTING"} and not self._expired(existing, now) and self._matches(existing):
                conn.rollback()
                return {"ok": False, "status": "MARKET_DATA_WORKER_AUTHORITY_ALREADY_CLAIMED", "lease": existing}
            generation = int(existing.get("generation") or 0) + 1
            revision = int(existing.get("lease_revision") or 0) + 1
            command_value = command or str(identity.get("command") or "")
            lease = {
                "trading_date": today_ist(now), "generation": generation, "lease_revision": revision,
                "status": "STARTING", "pid": int(identity["pid"]), "process_identity": identity["identity"],
                "process_start_time": identity.get("process_start_time"), "executable": identity.get("executable"),
                "command_identity": hashlib.sha256(command_value.encode()).hexdigest()[:32],
                "heartbeat_at": iso(now), "expires_at": iso(now + timedelta(seconds=self.ttl_seconds)),
                "stop_intent": 0, "stop_reason": None, "start_token": token, "updated_at": iso(now),
            }
            conn.execute(
                """INSERT INTO market_data_worker_authority(authority_key,trading_date,generation,lease_revision,status,pid,process_identity,process_start_time,executable,command_identity,heartbeat_at,expires_at,stop_intent,stop_reason,start_token,updated_at)
                   VALUES(1,:trading_date,:generation,:lease_revision,:status,:pid,:process_identity,:process_start_time,:executable,:command_identity,:heartbeat_at,:expires_at,:stop_intent,:stop_reason,:start_token,:updated_at)
                   ON CONFLICT(authority_key) DO UPDATE SET trading_date=:trading_date,generation=:generation,lease_revision=:lease_revision,status=:status,pid=:pid,process_identity=:process_identity,process_start_time=:process_start_time,executable=:executable,command_identity=:command_identity,heartbeat_at=:heartbeat_at,expires_at=:expires_at,stop_intent=:stop_intent,stop_reason=:stop_reason,start_token=:start_token,updated_at=:updated_at""",
                lease,
            )
        return {"ok": True, "status": "MARKET_DATA_WORKER_START_RESERVED", "lease": lease, "start_token": token}

    def claim(self, *, pid: int | None = None, command: str | None = None, now: datetime | None = None, start_token: str | None = None) -> dict[str, Any]:
        self.store.initialize()
        now = now or utc_now()
        identity = self._identity(pid)
        if not identity.get("alive") or not identity.get("identity"):
            return {"ok": False, "status": "MARKET_DATA_WORKER_PROCESS_IDENTITY_UNAVAILABLE"}
        with self.store.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            existing_row = conn.execute("SELECT * FROM market_data_worker_authority WHERE authority_key=1").fetchone()
            existing = dict(existing_row) if existing_row else {}
            existing_status = str(existing.get("status") or "").upper()
            adopting = bool(
                start_token
                and existing_status == "STARTING"
                and str(existing.get("start_token") or "") == str(start_token)
                and not self._expired(existing, now)
            )
            if existing and not adopting and existing_status in {"ACTIVE", "STOPPING", "STARTING"} and not self._expired(existing, now) and self._matches(existing):
                conn.rollback()
                return {"ok": False, "status": "MARKET_DATA_WORKER_AUTHORITY_ALREADY_CLAIMED", "lease": existing}
            if existing and existing_status == "STARTING" and not adopting and not self._expired(existing, now):
                conn.rollback()
                return {"ok": False, "status": "MARKET_DATA_WORKER_START_IN_PROGRESS", "lease": existing}
            generation = int(existing.get("generation") or 0) if adopting else int(existing.get("generation") or 0) + 1
            revision = int(existing.get("lease_revision") or 0) + 1
            command_value = command or str(identity.get("command") or "")
            lease = {
                "trading_date": today_ist(now), "generation": generation, "lease_revision": revision,
                "status": "ACTIVE", "pid": int(identity["pid"]), "process_identity": identity["identity"],
                "process_start_time": identity.get("process_start_time"), "executable": identity.get("executable"),
                "command_identity": hashlib.sha256(command_value.encode()).hexdigest()[:32],
                "heartbeat_at": iso(now), "expires_at": iso(now + timedelta(seconds=self.ttl_seconds)),
                "stop_intent": 0, "stop_reason": None, "start_token": None, "updated_at": iso(now),
            }
            conn.execute(
                """INSERT INTO market_data_worker_authority(authority_key,trading_date,generation,lease_revision,status,pid,process_identity,process_start_time,executable,command_identity,heartbeat_at,expires_at,stop_intent,stop_reason,start_token,updated_at)
                   VALUES(1,:trading_date,:generation,:lease_revision,:status,:pid,:process_identity,:process_start_time,:executable,:command_identity,:heartbeat_at,:expires_at,:stop_intent,:stop_reason,:start_token,:updated_at)
                   ON CONFLICT(authority_key) DO UPDATE SET trading_date=:trading_date,generation=:generation,lease_revision=:lease_revision,status=:status,pid=:pid,process_identity=:process_identity,process_start_time=:process_start_time,executable=:executable,command_identity=:command_identity,heartbeat_at=:heartbeat_at,expires_at=:expires_at,stop_intent=:stop_intent,stop_reason=:stop_reason,start_token=:start_token,updated_at=:updated_at""",
                lease,
            )
        self.generation, self.pid, self.process_identity = generation, int(identity["pid"]), str(identity["identity"])
        return {"ok": True, "status": "MARKET_DATA_WORKER_AUTHORITY_CLAIMED", "lease": lease}

    def validate(self, *, generation: int | None = None, pid: int | None = None, now: datetime | None = None) -> dict[str, Any]:
        self.store.initialize()
        now = now or utc_now()
        with self.store.connect() as conn:
            row = conn.execute("SELECT * FROM market_data_worker_authority WHERE authority_key=1").fetchone()
        lease = dict(row) if row else {}
        expected_generation = generation if generation is not None else self.generation
        expected_pid = pid if pid is not None else self.pid
        if not lease or str(lease.get("status") or "").upper() != "ACTIVE":
            return {"ok": False, "status": "MARKET_DATA_WORKER_NOT_ACTIVE", "lease": lease}
        if int(lease.get("generation") or 0) != int(expected_generation or 0):
            return {"ok": False, "status": "MARKET_DATA_WORKER_GENERATION_MISMATCH", "lease": lease}
        if int(lease.get("pid") or 0) != int(expected_pid or 0):
            return {"ok": False, "status": "MARKET_DATA_WORKER_PID_MISMATCH", "lease": lease}
        if str(lease.get("trading_date") or "") != today_ist(now):
            return {"ok": False, "status": "MARKET_DATA_WORKER_TRADING_DATE_MISMATCH", "lease": lease}
        if self._expired(lease, now):
            return {"ok": False, "status": "MARKET_DATA_WORKER_LEASE_EXPIRED", "lease": lease}
        if not self._matches(lease):
            return {"ok": False, "status": "MARKET_DATA_WORKER_PROCESS_IDENTITY_INVALID", "lease": lease}
        return {"ok": True, "status": "MARKET_DATA_WORKER_AUTHORITY_VALID", "lease": lease}

    def current(self) -> dict[str, Any]:
        self.store.initialize()
        with self.store.connect() as conn:
            row = conn.execute("SELECT * FROM market_data_worker_authority WHERE authority_key=1").fetchone()
        return dict(row) if row else {}

    def heartbeat(self, *, now: datetime | None = None) -> dict[str, Any]:
        with self._heartbeat_lock:
            now = now or utc_now()
            check = self.validate(now=now)
            if not check.get("ok"):
                return check
            lease = dict(check["lease"])
            with self.store.connect() as conn:
                conn.execute("BEGIN IMMEDIATE")
                updated = conn.execute(
                    "UPDATE market_data_worker_authority SET heartbeat_at=?,expires_at=?,updated_at=?,lease_revision=lease_revision+1 WHERE authority_key=1 AND status='ACTIVE' AND generation=? AND pid=? AND process_identity=? AND lease_revision=?",
                    (iso(now), iso(now + timedelta(seconds=self.ttl_seconds)), iso(now), lease["generation"], lease["pid"], lease["process_identity"], lease["lease_revision"]),
                )
                if updated.rowcount != 1:
                    conn.rollback()
                    return {"ok": False, "status": "MARKET_DATA_WORKER_STALE_CAS", "lease": lease}
            return {"ok": True, "status": "MARKET_DATA_WORKER_HEARTBEAT_OK"}

    def request_stop(self, *, reason: str = "operator_stop", now: datetime | None = None) -> dict[str, Any]:
        self.store.initialize()
        now = now or utc_now()
        with self.store.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT * FROM market_data_worker_authority WHERE authority_key=1").fetchone()
            lease = dict(row) if row else {}
            if not lease:
                return {"ok": True, "status": "MARKET_DATA_WORKER_STOP_ALREADY_ABSENT"}
            conn.execute("UPDATE market_data_worker_authority SET status='STOPPING',stop_intent=1,stop_reason=?,updated_at=?,lease_revision=lease_revision+1 WHERE authority_key=1", (reason, iso(now)))
        return {"ok": True, "status": "MARKET_DATA_WORKER_STOP_INTENT_RECORDED", "lease": lease}

    def release_after_owner_absent(self, *, reason: str = "owner_absent", now: datetime | None = None) -> dict[str, Any]:
        self.store.initialize()
        now = now or utc_now()
        with self.store.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT * FROM market_data_worker_authority WHERE authority_key=1").fetchone()
            lease = dict(row) if row else {}
            if not lease:
                return {"ok": True, "status": "MARKET_DATA_WORKER_ALREADY_RELEASED"}
            if self._matches(lease):
                conn.rollback()
                return {"ok": False, "status": "MARKET_DATA_WORKER_RELEASE_REQUIRES_OWNER_ABSENCE", "lease": lease}
            conn.execute("UPDATE market_data_worker_authority SET status='STOPPED',expires_at=?,updated_at=?,stop_reason=?,lease_revision=lease_revision+1 WHERE authority_key=1", (iso(now), iso(now), reason))
        return {"ok": True, "status": "MARKET_DATA_WORKER_RELEASED", "lease": lease}


class ProviderHealthEngine:
    def __init__(self, policy: MarketDataPlanePolicy | None = None) -> None:
        self.policy = policy or MarketDataPlanePolicy()

    def evaluate(self, provider: str, symbols: list[str], events: dict[str, NormalizedProviderEvent], *, now: datetime | None = None, bootstrap_success: bool = False, connected: bool = True, auth_failed: bool = False, market_open: bool = True, any_provider_activity: bool = False) -> dict[str, Any]:
        now = now or utc_now()
        if auth_failed:
            state = AUTH_FAILED
            reason = "AUTH_FAILED"
        elif not market_open:
            state = MARKET_CLOSED
            reason = "MARKET_CLOSED"
        elif not bootstrap_success and not events and not any_provider_activity:
            state = WARMING_UP
            reason = "BOOTSTRAP_PENDING"
        elif not connected:
            state = RECONNECTING if events else UNUSABLE
            reason = PROVIDER_DISCONNECTED
        else:
            max_pipeline_lag = 0.0
            classifications: dict[str, str] = {}
            for symbol in symbols:
                event = events.get(symbol)
                classification = classify_symbol_trade_activity(
                    event,
                    connected=connected,
                    now=now,
                    freshness_seconds=self.policy.symbol_freshness_seconds,
                )
                classifications[symbol] = classification
                if event is None:
                    continue
                lag = pipeline_lag_seconds(event.socket_receive_timestamp, event.local_receive_timestamp)
                if lag is not None:
                    max_pipeline_lag = max(max_pipeline_lag, lag)
            fresh = sum(1 for value in classifications.values() if value == FEED_ALIVE_SYMBOL_TRADING)
            no_recent = sum(1 for value in classifications.values() if value == FEED_ALIVE_NO_RECENT_SYMBOL_TRADE)
            unobserved = sum(1 for value in classifications.values() if value == SYMBOL_FEED_UNOBSERVED)
            stale = sum(1 for value in classifications.values() if value == SYMBOL_DATA_STALE)
            pipeline_lagging = sum(1 for value in classifications.values() if value == MARKET_DATA_PIPELINE_LAGGING)
            recent_provider_packet_count = sum(
                1
                for event in events.values()
                if provider_packet_recent(event, now=now, freshness_seconds=self.policy.symbol_freshness_seconds)
            )
            subscription_coverage = len(events) / len(symbols) if symbols else 0.0
            transport_healthy = bool(
                connected
                and subscription_coverage >= self.policy.supervised_primary_min_subscription_coverage_ratio
                and pipeline_lagging == 0
                and recent_provider_packet_count > 0
            )
            if pipeline_lagging and fresh == 0:
                state = UNUSABLE
                reason = MARKET_DATA_PIPELINE_LAGGING
            elif pipeline_lagging:
                state = PARTIAL_SYMBOL_FAILURE
                reason = PROVIDER_FEED_LAGGING
            elif transport_healthy:
                state = HEALTHY
                reason = PROVIDER_FEED_HEALTHY
            elif fresh > 0 or no_recent > 0:
                state = DEGRADED
                reason = PROVIDER_FEED_DEGRADED if unobserved or stale else FEED_ALIVE_NO_RECENT_SYMBOL_TRADE
            else:
                state = UNUSABLE
                reason = SYMBOL_FEED_UNOBSERVED if unobserved else PROVIDER_FEED_STALE
        fresh_count = sum(
            1
            for event in events.values()
            if event_is_fresh(
                event.exchange_timestamp,
                event.local_receive_timestamp,
                socket_ts=event.socket_receive_timestamp,
                now=now,
                freshness_seconds=self.policy.symbol_freshness_seconds,
            )
        )
        pipeline_lags = [
            lag
            for event in events.values()
            for lag in [pipeline_lag_seconds(event.socket_receive_timestamp, event.local_receive_timestamp)]
            if lag is not None
        ]
        pipeline_lagging_count = sum(1 for lag in pipeline_lags if lag > self.policy.symbol_freshness_seconds)
        feed_state = (
            MARKET_DATA_PIPELINE_LAGGING
            if pipeline_lagging_count
            else (PROVIDER_FEED_HEALTHY if state == HEALTHY else (PROVIDER_DISCONNECTED if not connected else PROVIDER_FEED_DEGRADED))
        )
        symbol_classifications = {
            symbol: classify_symbol_trade_activity(
                events.get(symbol),
                connected=connected,
                now=now,
                freshness_seconds=self.policy.symbol_freshness_seconds,
            )
            for symbol in symbols
        }
        return {
            "provider": provider,
            "health_state": state,
            "feed_state": feed_state,
            "reason": reason,
            "observed_at": iso(now),
            "connection_alive": connected,
            "bootstrap_snapshot_success": bootstrap_success,
            "symbol_count": len(symbols),
            "fresh_symbol_count": fresh_count,
            "pipeline_lagging_symbol_count": pipeline_lagging_count,
            "max_pipeline_lag_seconds": round(max(pipeline_lags), 6) if pipeline_lags else 0.0,
            "subscription_coverage_ratio": round(len(events) / len(symbols), 6) if symbols else 0.0,
            "candidate_symbol_freshness_ratio": round(fresh_count / len(symbols), 6) if symbols else 0.0,
            "provider_transport_healthy": state == HEALTHY,
            "provider_subscription_coverage_ratio": round(len(events) / len(symbols), 6) if symbols else 0.0,
            "provider_pipeline_healthy": pipeline_lagging_count == 0,
            "symbol_activity_classification_counts": {
                FEED_ALIVE_SYMBOL_TRADING: sum(1 for value in symbol_classifications.values() if value == FEED_ALIVE_SYMBOL_TRADING),
                FEED_ALIVE_NO_RECENT_SYMBOL_TRADE: sum(1 for value in symbol_classifications.values() if value == FEED_ALIVE_NO_RECENT_SYMBOL_TRADE),
                SYMBOL_FEED_UNOBSERVED: sum(1 for value in symbol_classifications.values() if value == SYMBOL_FEED_UNOBSERVED),
                SYMBOL_DATA_STALE: sum(1 for value in symbol_classifications.values() if value == SYMBOL_DATA_STALE),
                MARKET_DATA_PIPELINE_LAGGING: sum(1 for value in symbol_classifications.values() if value == MARKET_DATA_PIPELINE_LAGGING),
                PROVIDER_DISCONNECTED: sum(1 for value in symbol_classifications.values() if value == PROVIDER_DISCONNECTED),
            },
        }


@dataclass
class ProviderLease:
    provider: str
    generation: int = 1
    effective_at: datetime = field(default_factory=utc_now)
    reason: str = "INITIAL_PRIMARY"


class ProviderLeaseArbitrator:
    def __init__(self, policy: MarketDataPlanePolicy | None = None) -> None:
        self.policy = policy or MarketDataPlanePolicy()
        self.global_preference = self.policy.primary_provider
        self.leases: dict[str, ProviderLease] = {}
        self.unhealthy_since: dict[tuple[str, str], datetime] = {}
        self.healthy_since: dict[tuple[str, str], datetime] = {}

    def decide(self, symbol: str, health: dict[str, dict[str, Any]], *, now: datetime | None = None, force: bool = False, audit_initial: bool = False) -> tuple[ProviderLease, dict[str, Any] | None]:
        now = now or utc_now()
        existing = self.leases.get(symbol)
        current = existing or ProviderLease(provider=self.global_preference, effective_at=now, reason="INITIAL_CANONICAL_PROVIDER")
        self.leases.setdefault(symbol, current)
        if existing is None and audit_initial:
            return current, {
                "scope": "SYMBOL",
                "symbol": symbol,
                "old_provider": None,
                "new_provider": current.provider,
                "reason": "INITIAL_CANONICAL_PROVIDER",
                "health_evidence": health,
                "decision_timestamp": iso(now),
                "effective_timestamp": iso(now),
                "candle_boundary_status": "INITIAL_ASSIGNMENT",
                "lease_generation": current.generation,
                "recovery_eligibility": "ACTIVE_PRIMARY_LEASE",
            }
        preferred = self.policy.primary_provider
        backup = self.policy.backup_provider
        current_health = (health.get(current.provider) or {}).get("health_state")
        preferred_health = (health.get(preferred) or {}).get("health_state")
        backup_health = (health.get(backup) or {}).get("health_state")

        observation_key = (symbol, preferred)
        failing_over = current.provider == preferred and current_health not in {HEALTHY, DEGRADED} and backup_health in {HEALTHY, DEGRADED, PARTIAL_SYMBOL_FAILURE}
        recovering = current.provider == backup and preferred_health == HEALTHY
        if not failing_over:
            self.unhealthy_since.pop(observation_key, None)
        if not recovering:
            self.healthy_since.pop(observation_key, None)

        target = current.provider
        reason = ""
        if failing_over:
            unhealthy_at = self.unhealthy_since.setdefault(observation_key, now)
            sustained = (now - unhealthy_at).total_seconds() >= self.policy.failure_observation_seconds
            if force or sustained or self.policy.emergency_immediate_failover:
                target = backup
                reason = "PRIMARY_UNHEALTHY_FAILOVER"
        elif recovering:
            healthy_at = self.healthy_since.setdefault(observation_key, now)
            lease_age = (now - current.effective_at).total_seconds()
            sustained = (now - healthy_at).total_seconds() >= self.policy.recovery_healthy_seconds
            if force or (sustained and lease_age >= self.policy.minimum_lease_seconds):
                target = preferred
                reason = "PRIMARY_RECOVERED"

        if target == current.provider:
            return current, None
        lease = ProviderLease(provider=target, generation=current.generation + 1, effective_at=now, reason=reason)
        self.leases[symbol] = lease
        self.unhealthy_since.pop(observation_key, None)
        self.healthy_since.pop(observation_key, None)
        event = {
            "scope": "SYMBOL",
            "symbol": symbol,
            "old_provider": current.provider,
            "new_provider": target,
            "reason": reason,
            "health_evidence": health,
            "decision_timestamp": iso(now),
            "effective_timestamp": iso(now),
            "candle_boundary_status": "CANDLE_BOUNDARY_PREFERRED" if self.policy.candle_boundary_preferred_switch else "IMMEDIATE",
            "lease_generation": lease.generation,
            "recovery_eligibility": "RECOVERY_AFTER_HYSTERESIS",
        }
        return lease, event

    def disagreement(self, symbol: str, provider_events: dict[str, NormalizedProviderEvent]) -> dict[str, Any]:
        dhan = provider_events.get(PROVIDER_DHAN)
        zerodha = provider_events.get(PROVIDER_ZERODHA)
        if not dhan or not zerodha or dhan.last_price <= 0:
            return {"provider_disagreement": False, "symbol": symbol}
        bps = abs(dhan.last_price - zerodha.last_price) / dhan.last_price * 10_000.0
        return {
            "provider_disagreement": bps > self.policy.divergence_threshold_bps,
            "symbol": symbol,
            "dhan_price": dhan.last_price,
            "zerodha_price": zerodha.last_price,
            "divergence_bps": round(bps, 4),
            "threshold_bps": self.policy.divergence_threshold_bps,
        }


class CandleFactory:
    def __init__(self, *, finalization_grace_seconds: int = 5) -> None:
        self.finalization_grace_seconds = finalization_grace_seconds
        self._one_minute: dict[tuple[str, str], dict[str, Any]] = {}
        self._last_volume: dict[str, int] = {}
        self._seen: set[tuple[str, str, float, int | None]] = set()

    @staticmethod
    def bucket_start(ts: datetime, minutes: int) -> datetime:
        ts = ts.astimezone(timezone.utc).replace(second=0, microsecond=0)
        minute = ts.minute - (ts.minute % minutes)
        return ts.replace(minute=minute)

    def ingest(self, event: NormalizedProviderEvent, *, lease_generation: int) -> dict[str, Any]:
        key_seen = (event.canonical_symbol, iso(event.exchange_timestamp) or "", event.last_price, event.sequence)
        if key_seen in self._seen:
            return {"duplicate": True, "candles": []}
        self._seen.add(key_seen)
        bucket = self.bucket_start(event.exchange_timestamp, 1)
        key = (event.canonical_symbol, iso(bucket) or "")
        candle = self._one_minute.setdefault(
            key,
            {
                "symbol": event.canonical_symbol,
                "bucket_start": iso(bucket),
                "open": event.last_price,
                "high": event.last_price,
                "low": event.last_price,
                "close": event.last_price,
                "volume": 0,
                "tick_count": 0,
                "provider_provenance": [],
                "first_event_timestamp": iso(event.exchange_timestamp),
                "last_event_timestamp": iso(event.exchange_timestamp),
                "completion_state": CANDLE_BUILDING,
                "data_quality_state": CANDLE_BUILDING,
                "lease_generations": [],
            },
        )
        if event.exchange_timestamp < parse_ts(candle["first_event_timestamp"]):
            candle["open"] = event.last_price
            candle["first_event_timestamp"] = iso(event.exchange_timestamp)
        if event.exchange_timestamp >= parse_ts(candle["last_event_timestamp"]):
            candle["close"] = event.last_price
            candle["last_event_timestamp"] = iso(event.exchange_timestamp)
        candle["high"] = max(candle["high"], event.last_price)
        candle["low"] = min(candle["low"], event.last_price)
        candle["tick_count"] += 1
        if event.provider not in candle["provider_provenance"]:
            candle["provider_provenance"].append(event.provider)
        if lease_generation not in candle["lease_generations"]:
            candle["lease_generations"].append(lease_generation)
        if len(candle["provider_provenance"]) > 1:
            candle["completion_state"] = CANDLE_PROVIDER_SWITCHED
            candle["data_quality_state"] = CANDLE_PROVIDER_SWITCHED
        if event.cumulative_volume is not None:
            previous = self._last_volume.get(event.canonical_symbol)
            if previous is not None and event.cumulative_volume >= previous:
                candle["volume"] += event.cumulative_volume - previous
            elif previous is not None and event.cumulative_volume < previous:
                candle["data_quality_state"] = "CUMULATIVE_VOLUME_RESET"
            self._last_volume[event.canonical_symbol] = event.cumulative_volume
        elif event.last_traded_quantity is not None:
            candle["volume"] += max(0, int(event.last_traded_quantity))
        return {"duplicate": False, "candles": [dict(candle)]}

    def finalize_ready(self, *, now: datetime | None = None) -> list[dict[str, Any]]:
        now = now or utc_now()
        finalized: list[dict[str, Any]] = []
        for key, candle in list(self._one_minute.items()):
            bucket = parse_ts(candle["bucket_start"])
            if bucket and now >= bucket + timedelta(minutes=1, seconds=self.finalization_grace_seconds):
                if candle["tick_count"] == 0:
                    candle["completion_state"] = CANDLE_COMPLETE_NO_TRADES
                    candle["data_quality_state"] = CANDLE_COMPLETE_NO_TRADES
                elif candle["completion_state"] == CANDLE_BUILDING:
                    candle["completion_state"] = CANDLE_COMPLETE
                    if candle["data_quality_state"] == CANDLE_BUILDING:
                        candle["data_quality_state"] = CANDLE_COMPLETE
                finalized.append(dict(candle))
                self._one_minute.pop(key, None)
        return finalized

    @staticmethod
    def aggregate_5m(one_minute_candles: list[dict[str, Any]]) -> list[dict[str, Any]]:
        grouped: dict[tuple[str, str], list[dict[str, Any]]] = {}
        for candle in one_minute_candles:
            bucket = parse_ts(candle.get("bucket_start"))
            if not bucket:
                continue
            key = (candle["symbol"], iso(CandleFactory.bucket_start(bucket, 5)) or "")
            grouped.setdefault(key, []).append(candle)
        out: list[dict[str, Any]] = []
        for (symbol, bucket), rows in grouped.items():
            rows.sort(key=lambda r: r["bucket_start"])
            by_bucket = {row.get("bucket_start"): row for row in rows if row.get("bucket_start")}
            if len(by_bucket) < 5:
                continue
            expected = [iso(CandleFactory.bucket_start(parse_ts(bucket), 5) + timedelta(minutes=i)) for i in range(5)] if parse_ts(bucket) else []
            if not expected or any(minute not in by_bucket for minute in expected):
                continue
            rows = [by_bucket[minute] for minute in expected]
            providers: list[str] = []
            for row in rows:
                for provider in row.get("provider_provenance") or []:
                    if provider not in providers:
                        providers.append(provider)
            states = {row.get("completion_state") for row in rows}
            state = CANDLE_PROVIDER_SWITCHED if CANDLE_PROVIDER_SWITCHED in states or len(providers) > 1 else CANDLE_COMPLETE
            out.append(
                {
                    "symbol": symbol,
                    "bucket_start": bucket,
                    "open": rows[0].get("open"),
                    "high": max(row.get("high") for row in rows),
                    "low": min(row.get("low") for row in rows),
                    "close": rows[-1].get("close"),
                    "volume": sum(int(row.get("volume") or 0) for row in rows),
                    "tick_count": sum(int(row.get("tick_count") or 0) for row in rows),
                    "provider_provenance": providers,
                    "component_minutes": [row["bucket_start"] for row in rows],
                    "completion_state": state,
                    "data_quality_state": state,
                }
            )
        return out


class GapRepairPlanner:
    LEVELS = (
        "SHORT_GRACE_WAIT",
        "SAME_PROVIDER_RECONNECT_RESUBSCRIBE",
        "PROVIDER_REST_QUOTE_REFRESH",
        "FAILOVER_TO_HOT_STANDBY",
        "BOUNDED_HISTORICAL_COMPLETED_CANDLE_GAP_FETCH",
        "MARK_SYMBOL_UNAVAILABLE",
        "BLOCK_IF_COVERAGE_BELOW_POLICY",
    )

    def plan(self, symbol: str, reason: str, provider: str | None = None) -> dict[str, Any]:
        return {
            "status": "REPAIR_PLAN_CREATED",
            "reason": reason,
            "provider": provider,
            "symbols": [symbol],
            "levels": list(self.LEVELS),
            "bounded": True,
            "full_market_retry_loop": False,
            "cache_fill_allowed": False,
            "created_at": iso(utc_now()),
        }


class CanonicalMarketDataPlane:
    def __init__(self, *, policy: MarketDataPlanePolicy | None = None, store: CanonicalMarketDataStore | None = None) -> None:
        self.policy = policy or MarketDataPlanePolicy()
        self.store = store or CanonicalMarketDataStore()
        self.health_engine = ProviderHealthEngine(self.policy)
        self.arbitrator = ProviderLeaseArbitrator(self.policy)
        self.candles = CandleFactory(finalization_grace_seconds=self.policy.candle_finalization_grace_seconds)
        self.latest_by_provider: dict[str, dict[str, NormalizedProviderEvent]] = {provider: {} for provider in PROVIDERS}
        self.candidate_symbols: list[str] = []
        self.identity_registry: dict[str, Any] = {}
        self._finalized_1m_for_5m: list[dict[str, Any]] = []
        self._completed_5m_keys: set[tuple[str, str]] = set()
        self.lifecycle_state = PREMARKET_STOPPED
        self.bootstrap_success: dict[str, bool] = {provider: False for provider in PROVIDERS}
        self.repair_attempts = 0
        self.repair_successes = 0
        self.ingestion_queue_status: dict[str, Any] = {}
        self.live_provider_connected: dict[str, bool] = {}
        self.required_worker_generation: int | None = None
        self._suppress_status_write = False
        self._last_status_write_monotonic = 0.0
        self._startup_candle_recovery_done = False

    def prepare_identity(self, symbols: list[Any], *, persist: bool = True) -> dict[str, Any]:
        self.lifecycle_state = IDENTITY_PREPARING
        previous = InstrumentIdentityRegistry.load_current()
        registry = InstrumentIdentityRegistry().build(symbols, previous=previous)
        active = (
            InstrumentIdentityRegistry.save_if_valid(
                registry,
                previous=previous,
                min_active_symbols=self.policy.min_active_subscription_symbols,
                allow_degraded=self.policy.supervised_single_provider_degraded_allowed,
            )
            if persist
            else registry
        )
        if active.get("status") in {IDENTITY_REGISTRY_READY, IDENTITY_REGISTRY_DEGRADED_READY}:
            self.store.replace_registry(active)
            self.lifecycle_state = IDENTITY_READY
        else:
            self.lifecycle_state = MARKET_DATA_PLANE_START_BLOCKED
        self.identity_registry = active
        self.candidate_symbols = list(active.get("active_subscription_symbols") or [])
        self._write_status()
        return active

    def load_registry(self) -> dict[str, Any]:
        self.identity_registry = InstrumentIdentityRegistry.load_current()
        self.candidate_symbols = list(self.identity_registry.get("active_subscription_symbols") or [])
        return self.identity_registry

    def bootstrap(self, provider: str, quotes: dict[str, dict[str, Any]], *, persist: bool = True) -> dict[str, Any]:
        provider = provider.upper()
        mappings = self._mappings()
        events: list[NormalizedProviderEvent] = []
        for symbol, quote in quotes.items():
            identity = mappings.get(symbol_key(symbol))
            event = NormalizedProviderEvent.from_quote(symbol_key(symbol), provider, quote, identity)
            if event:
                events.append(event)
                self.latest_by_provider[provider][event.canonical_symbol] = event
        self.bootstrap_success[provider] = bool(events)
        if persist:
            self.store.append_raw_events(events)
        self.lifecycle_state = BOOTSTRAPPING if not any(self.bootstrap_success.values()) else WARMING_UP_STATE
        self._write_status()
        return {"status": f"{provider}_BOOTSTRAP_READY" if events else f"{provider}_BOOTSTRAP_FAILED", "provider": provider, "event_count": len(events)}

    def ingest(self, event: NormalizedProviderEvent, *, persist: bool = True, publish_status: bool = True, finalize: bool = True, worker_generation: int = 0) -> dict[str, Any]:
        ingest_started_monotonic = time.monotonic()
        ingest_started_at = utc_now()
        sqlite_commit_duration_seconds = 0.0
        raw_persisted_at: datetime | None = None
        canonical_persisted_at: datetime | None = None
        candle_updated_at: datetime | None = None
        provider = event.provider.upper()
        if provider not in PROVIDERS:
            return {"status": "MALFORMED_PROVIDER_EVENT", "reason": "UNKNOWN_PROVIDER"}
        previous = self.latest_by_provider[provider].get(event.canonical_symbol)
        flags = list(event.quality_flags)
        if previous and event.exchange_timestamp < previous.exchange_timestamp:
            flags.append("TIMESTAMP_REGRESSION")
        if flags:
            event = NormalizedProviderEvent(**{**asdict(event), "quality_flags": tuple(flags)})
        if event.normalized_event_created_timestamp is None:
            event = NormalizedProviderEvent(**{**asdict(event), "normalized_event_created_timestamp": ingest_started_at})
        self.latest_by_provider[provider][event.canonical_symbol] = event
        if persist:
            sqlite_commit_duration_seconds += self.store.append_raw_events([event], worker_generation=worker_generation)
            raw_persisted_at = utc_now()
        health = self.provider_health()
        if persist and event.canonical_symbol not in self.arbitrator.leases:
            previous_lease = self.store.latest_lease(event.canonical_symbol)
            if previous_lease:
                effective = parse_ts(previous_lease.get("effective_timestamp")) or utc_now()
                self.arbitrator.leases[event.canonical_symbol] = ProviderLease(
                    provider=str(previous_lease.get("new_provider") or self.policy.primary_provider),
                    generation=int(previous_lease.get("lease_generation") or 1),
                    effective_at=effective,
                    reason=str(previous_lease.get("reason") or "RESTORED_FROM_STORE"),
                )
        lease, lease_event = self.arbitrator.decide(event.canonical_symbol, health, audit_initial=True)
        if lease_event and persist:
            self.store.record_lease(lease_event)
        canonical = event.provider == lease.provider and "TIMESTAMP_REGRESSION" not in event.quality_flags
        disagreement = self.arbitrator.disagreement(
            event.canonical_symbol,
            {p: by_symbol[event.canonical_symbol] for p, by_symbol in self.latest_by_provider.items() if event.canonical_symbol in by_symbol},
        )
        if disagreement.get("provider_disagreement"):
            canonical = False
        candle_result: dict[str, Any] = {"candles": []}
        candle_authorized = "SNAPSHOT_BOOTSTRAP" not in event.quality_flags
        if canonical:
            if persist:
                sqlite_commit_duration_seconds += self.store.append_canonical_event(event, lease_generation=lease.generation, worker_generation=worker_generation)
                canonical_persisted_at = utc_now()
            if candle_authorized:
                bucket = iso(CandleFactory.bucket_start(event.exchange_timestamp, 1)) or ""
                if persist and self.store.candle_completed("candles_1m", event.canonical_symbol, bucket):
                    candle_result = {"candles": [], "skipped": "COMPLETED_CANDLE_IMMUTABLE"}
                else:
                    candle_result = self.candles.ingest(event, lease_generation=lease.generation)
                    candle_updated_at = utc_now()
        finalized: list[dict[str, Any]] = []
        five: list[dict[str, Any]] = []
        if finalize:
            finalized, five = self.finalize_candles(persist=persist)
            self.lifecycle_state = MARKET_DATA_READY if self._canonical_fresh_count() else WARMING_UP_STATE
        if publish_status and not self._suppress_status_write:
            self._write_status()
        local_commit_timestamp = utc_now()
        return {
            "status": "CANONICAL_EVENT_ACCEPTED" if canonical else "PROVIDER_EVENT_STORED_NONCANONICAL",
            "canonical": canonical,
            "lease_provider": lease.provider,
            "lease_generation": lease.generation,
            "lease_event": lease_event,
            "provider_disagreement": disagreement,
            "candle_result": candle_result,
            "finalized_1m_count": len(finalized),
            "finalized_5m_count": len(five),
            "ingest_started_at": iso(ingest_started_at),
            "raw_persisted_at": iso(raw_persisted_at),
            "canonical_persisted_at": iso(canonical_persisted_at),
            "local_commit_timestamp": iso(local_commit_timestamp),
            "candle_updated_at": iso(candle_updated_at),
            "ingest_duration_seconds": round(time.monotonic() - ingest_started_monotonic, 6),
            "sqlite_commit_duration_seconds": round(sqlite_commit_duration_seconds, 6),
        }

    def ingest_batch(self, events: list[NormalizedProviderEvent], *, persist: bool = True, publish_status: bool = True, worker_generation: int = 0) -> dict[str, Any]:
        started = time.monotonic()
        raw_events: list[NormalizedProviderEvent] = []
        normalized_events: list[NormalizedProviderEvent] = []
        canonical_events: list[tuple[NormalizedProviderEvent, int, bool]] = []
        lease_events: list[dict[str, Any]] = []
        affected_1m: set[tuple[str, str]] = set()
        accepted = 0
        pre_batch_latest_by_provider: dict[str, dict[str, NormalizedProviderEvent]] = {
            provider: dict(rows) for provider, rows in self.latest_by_provider.items()
        }
        decision_latest_by_provider: dict[str, dict[str, NormalizedProviderEvent]] = {
            provider: dict(rows) for provider, rows in pre_batch_latest_by_provider.items()
        }
        for incoming in events:
            event = incoming
            provider = event.provider.upper()
            if provider not in PROVIDERS:
                continue
            previous_event = decision_latest_by_provider.setdefault(provider, {}).get(event.canonical_symbol)
            flags = list(event.quality_flags)
            if previous_event and event.exchange_timestamp < previous_event.exchange_timestamp:
                flags.append("TIMESTAMP_REGRESSION")
            if flags:
                event = NormalizedProviderEvent(**{**asdict(event), "quality_flags": tuple(flags)})
            if event.normalized_event_created_timestamp is None:
                event = NormalizedProviderEvent(**{**asdict(event), "normalized_event_created_timestamp": utc_now()})
            decision_latest_by_provider[provider][event.canonical_symbol] = event
            self.latest_by_provider[provider][event.canonical_symbol] = event
            raw_events.append(event)
            normalized_events.append(event)
        health = self.provider_health() if normalized_events else {}
        candidate_1m_keys = {
            (event.canonical_symbol, iso(CandleFactory.bucket_start(event.exchange_timestamp, 1)) or "")
            for event in normalized_events
            if "SNAPSHOT_BOOTSTRAP" not in event.quality_flags
        }
        completed_1m_keys = self.store.completed_candle_keys("candles_1m", candidate_1m_keys) if persist else set()
        restored_lease_symbols: set[str] = set()
        replay_latest_by_provider: dict[str, dict[str, NormalizedProviderEvent]] = {
            provider: dict(rows) for provider, rows in pre_batch_latest_by_provider.items()
        }
        for event in normalized_events:
            if persist and event.canonical_symbol not in self.arbitrator.leases:
                if event.canonical_symbol not in restored_lease_symbols:
                    restored_lease_symbols.add(event.canonical_symbol)
                    previous_lease = self.store.latest_lease(event.canonical_symbol)
                    if previous_lease:
                        effective = parse_ts(previous_lease.get("effective_timestamp")) or utc_now()
                        self.arbitrator.leases[event.canonical_symbol] = ProviderLease(
                            provider=str(previous_lease.get("new_provider") or self.policy.primary_provider),
                            generation=int(previous_lease.get("lease_generation") or 1),
                            effective_at=effective,
                            reason=str(previous_lease.get("reason") or "RESTORED_FROM_STORE"),
                        )
            lease, lease_event = self.arbitrator.decide(event.canonical_symbol, health, audit_initial=True)
            if lease_event:
                lease_events.append(lease_event)
            canonical = event.provider == lease.provider and "TIMESTAMP_REGRESSION" not in event.quality_flags
            replay_latest_by_provider.setdefault(event.provider, {})[event.canonical_symbol] = event
            disagreement = self.arbitrator.disagreement(
                event.canonical_symbol,
                {p: by_symbol[event.canonical_symbol] for p, by_symbol in replay_latest_by_provider.items() if event.canonical_symbol in by_symbol},
            )
            if disagreement.get("provider_disagreement"):
                canonical = False
            if canonical:
                accepted += 1
                canonical_events.append((event, lease.generation, False))
                if "SNAPSHOT_BOOTSTRAP" not in event.quality_flags:
                    bucket = iso(CandleFactory.bucket_start(event.exchange_timestamp, 1)) or ""
                    affected_1m.add((event.canonical_symbol, bucket))
                    if not (persist and (event.canonical_symbol, bucket) in completed_1m_keys):
                        self.candles.ingest(event, lease_generation=lease.generation)
        finalized = self.candles.finalize_ready(now=utc_now())
        if finalized:
            self._finalized_1m_for_5m.extend(finalized)
        five: list[dict[str, Any]] = []
        for candle in finalized:
            affected_1m.add((str(candle.get("symbol") or ""), str(candle.get("bucket_start") or "")))
        rebuilt_1m: list[dict[str, Any]] = []
        sqlite_commit_duration_seconds = 0.0
        if persist:
            sqlite_commit_duration_seconds = self.store.append_market_data_batch(
                raw_events=raw_events,
                worker_generation=worker_generation,
                canonical_events=canonical_events,
                lease_events=lease_events,
                candles_1m=finalized,
                candles_5m=[],
            )
            recovery_now = utc_now()
            if not self._startup_candle_recovery_done:
                rebuilt_1m, rebuild_duration = self.store.rebuild_missing_completed_1m_from_canonical(
                    self.active_subscription_symbols(),
                    now=recovery_now,
                    finalization_grace_seconds=self.policy.candle_finalization_grace_seconds,
                )
                five, aggregate_duration = self.store.aggregate_missing_5m_from_completed_1m(self.active_subscription_symbols())
                self._startup_candle_recovery_done = True
            else:
                rebuilt_1m, rebuild_duration = self.store.rebuild_missing_completed_1m_from_canonical_buckets(
                    affected_1m,
                    now=recovery_now,
                    finalization_grace_seconds=self.policy.candle_finalization_grace_seconds,
                )
                affected_5m = {(str(candle.get("symbol") or ""), str(candle.get("bucket_start") or "")) for candle in finalized + rebuilt_1m}
                five, aggregate_duration = self.store.aggregate_missing_5m_from_completed_1m_buckets(affected_5m)
            sqlite_commit_duration_seconds += rebuild_duration + aggregate_duration
            for candle in five:
                self._completed_5m_keys.add((candle["symbol"], candle["bucket_start"]))
        self.lifecycle_state = MARKET_DATA_READY if self._canonical_fresh_count_from_memory(now=utc_now()) else WARMING_UP_STATE
        if publish_status:
            self._write_status(rate_limited=True)
        return {
            "status": "CANONICAL_BATCH_ACCEPTED",
            "batch_size": len(events),
            "accepted_count": accepted,
            "raw_event_count": len(events),
            "canonical_event_count": accepted,
            "finalized_1m_count": len(finalized) + len(rebuilt_1m),
            "finalized_5m_count": len(five),
            "batch_duration_seconds": round(time.monotonic() - started, 6),
            "batch_commit_duration_seconds": round(sqlite_commit_duration_seconds, 6),
            "events_committed_per_second": round(len(events) / max(time.monotonic() - started, 0.000001), 6) if events else 0.0,
            "local_commit_timestamp": iso(utc_now()),
        }

    def finalize_candles(self, *, now: datetime | None = None, persist: bool = True) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        now = now or utc_now()
        finalized = self.candles.finalize_ready(now=now)
        if finalized:
            self._finalized_1m_for_5m.extend(finalized)
        if persist:
            for candle in finalized:
                self.store.upsert_candle("candles_1m", candle)
            if not self._startup_candle_recovery_done:
                rebuilt, _ = self.store.rebuild_missing_completed_1m_from_canonical(
                    self.active_subscription_symbols(),
                    now=now,
                    finalization_grace_seconds=self.policy.candle_finalization_grace_seconds,
                )
                five, _ = self.store.aggregate_missing_5m_from_completed_1m(self.active_subscription_symbols())
                self._startup_candle_recovery_done = True
            else:
                affected_1m = {(str(candle.get("symbol") or ""), str(candle.get("bucket_start") or "")) for candle in finalized}
                rebuilt, _ = self.store.rebuild_missing_completed_1m_from_canonical_buckets(
                    affected_1m,
                    now=now,
                    finalization_grace_seconds=self.policy.candle_finalization_grace_seconds,
                )
                affected_5m = {(str(candle.get("symbol") or ""), str(candle.get("bucket_start") or "")) for candle in finalized + rebuilt}
                five, _ = self.store.aggregate_missing_5m_from_completed_1m_buckets(affected_5m)
            for candle in five:
                self._completed_5m_keys.add((candle["symbol"], candle["bucket_start"]))
            return finalized + rebuilt, five
        source_1m = self._finalized_1m_for_5m
        five = [
            candle
            for candle in CandleFactory.aggregate_5m(source_1m)
            if (candle["symbol"], candle["bucket_start"]) not in self._completed_5m_keys
        ]
        for candle in five:
            self._completed_5m_keys.add((candle["symbol"], candle["bucket_start"]))
        return finalized, five

    def provider_health(self, *, now: datetime | None = None) -> dict[str, dict[str, Any]]:
        now = now or utc_now()
        symbols = self.active_subscription_symbols() or sorted({s for provider_events in self.latest_by_provider.values() for s in provider_events})
        any_provider_activity = any(self.bootstrap_success.values()) or any(bool(events) for events in self.latest_by_provider.values())
        health: dict[str, dict[str, Any]] = {}
        for provider in PROVIDERS:
            provider_events = self.latest_by_provider.get(provider, {})
            health[provider] = self.health_engine.evaluate(
                provider,
                symbols,
                provider_events,
                now=now,
                bootstrap_success=self.bootstrap_success.get(provider, False),
                connected=self.live_provider_connected.get(provider, bool(provider_events)),
                market_open=True,
                any_provider_activity=any_provider_activity,
            )
        return health

    def _worker_queue_healthy(self, queue_status: dict[str, Any] | None) -> bool | None:
        # Older/in-process callers have no worker telemetry. Preserve their
        # existing contract; reconstructed live-worker readiness separately
        # marks missing current-generation evidence unavailable in
        # _consume_current_worker_evidence().
        if not isinstance(queue_status, dict) or not queue_status:
            return None
        try:
            queue_depth = max(0, int(queue_status.get("writer_queue_depth") or 0))
            queue_max_size = max(1, int(queue_status.get("max_size") or 1))
            oldest_queued_age = max(0.0, float(queue_status.get("oldest_queued_event_age_seconds") or 0.0))
            overflow_count = max(0, int(queue_status.get("queue_overflow_count") or 0))
            writer_error_count = max(0, int(queue_status.get("writer_error_count") or 0))
        except (TypeError, ValueError):
            return False
        return bool(
            queue_status.get("state") == MARKET_DATA_INGESTION_QUEUE_HEALTHY
            and queue_status.get("writer_thread_alive") is True
            and overflow_count == 0
            and writer_error_count == 0
            and not queue_status.get("blocker")
            and queue_depth < queue_max_size
            and not (oldest_queued_age > self.policy.symbol_freshness_seconds)
        )

    def diagnostics(self, symbols: list[str] | None = None, *, final30_symbols: list[str] | None = None, now: datetime | None = None) -> dict[str, Any]:
        now = now or utc_now()
        requested_symbols = dedupe_symbols(symbols or self.candidate_symbols or final30_symbols or [], limit=self.policy.candidate_subscription_limit)
        registry = self.identity_registry or InstrumentIdentityRegistry.load_current(now=now)
        active_symbols = list(registry.get("active_subscription_symbols") or self.candidate_symbols or requested_symbols)
        symbols = dedupe_symbols(active_symbols, limit=self.policy.candidate_subscription_limit)
        latest = self.store.latest_canonical(
            symbols,
            now=now,
            freshness_seconds=self.policy.symbol_freshness_seconds,
            worker_generation=self.required_worker_generation,
        ) if self.store.path.exists() else {}
        trading_date = today_ist(now)
        coverage = self.store.candle_coverage(symbols, trading_date=trading_date) if self.store.path.exists() else {"completed_1m_count": 0, "completed_5m_count": 0, "missing_1m": symbols, "missing_5m": symbols}
        five_minute_diag = self.store.five_minute_diagnostics(symbols, trading_date=trading_date) if self.store.path.exists() else {
            "eligible_aligned_window_count": 0,
            "incomplete_window_count": 0,
            "missing_component_minute_count": 0,
            "aggregated_5m_count": 0,
            "duplicate_5m_suppressed_count": 0,
            "latest_eligible_window_start": None,
            "latest_completed_5m_bucket": None,
        }
        if self.store.path.exists() and not any(self.latest_by_provider.values()):
            self.latest_by_provider = self.store.latest_provider_events(
                symbols, now=now, worker_generation=self.required_worker_generation
            )
            for provider in PROVIDERS:
                self.bootstrap_success[provider] = bool(self.latest_by_provider.get(provider))
        health = self.provider_health(now=now)
        fresh_ltp_count = sum(1 for row in latest.values() if row.get("fresh"))
        dhan_provider_fresh_symbols = [
            symbol
            for symbol, event in self.latest_by_provider.get(PROVIDER_DHAN, {}).items()
            if event_is_fresh(
                event.exchange_timestamp,
                event.local_receive_timestamp,
                socket_ts=event.socket_receive_timestamp,
                now=now,
                freshness_seconds=self.policy.symbol_freshness_seconds,
            )
        ]
        canonical_fresh_symbols = [symbol for symbol, row in latest.items() if row.get("fresh")]
        final30_symbols = dedupe_symbols(final30_symbols or [], limit=30)
        final30_latest = {s: latest.get(s) for s in final30_symbols} if final30_symbols else {}
        final30_trade_ready = sum(1 for row in final30_latest.values() if row and row.get("fresh"))
        final30_denominator = len(final30_symbols)
        final30_trade_freshness_ratio = round(final30_trade_ready / final30_denominator, 6) if final30_denominator else None
        dhan_activity_counts = health[PROVIDER_DHAN].get("symbol_activity_classification_counts") or {}
        no_recent_trade_count = int(dhan_activity_counts.get(FEED_ALIVE_NO_RECENT_SYMBOL_TRADE) or 0)
        unobserved_symbol_count = int(dhan_activity_counts.get(SYMBOL_FEED_UNOBSERVED) or 0)
        trade_fresh_symbol_count = final30_trade_ready if final30_symbols else fresh_ltp_count
        trade_freshness_denominator = final30_denominator if final30_symbols else 0
        trade_freshness_ratio = final30_trade_freshness_ratio if final30_symbols else None
        trade_freshness_threshold_universe = "FINAL30" if final30_symbols else "FINAL30"
        queue_status = self.ingestion_queue_status if isinstance(self.ingestion_queue_status, dict) else {}
        queue_state = queue_status.get("state") or MARKET_DATA_INGESTION_QUEUE_HEALTHY
        queue_healthy = self._worker_queue_healthy(queue_status)
        divergence_count = 0
        for symbol in symbols:
            event_map = {p: rows[symbol] for p, rows in self.latest_by_provider.items() if symbol in rows}
            if self.arbitrator.disagreement(symbol, event_map).get("provider_disagreement"):
                divergence_count += 1
        return {
            "market_data_plane_state": self.lifecycle_state,
            "trading_date": today_ist(now),
            "identity_registry_status": registry.get("status") or IDENTITY_REGISTRY_STALE,
            "identity_mapping_coverage": registry.get("identity_mapping_coverage", 0.0),
            "requested_symbol_count": registry.get("requested_symbol_count", len(requested_symbols)),
            "tradable_symbol_count": registry.get("tradable_symbol_count", len(symbols)),
            "excluded_symbol_count": registry.get("excluded_symbol_count", 0),
            "excluded_symbols_sample": registry.get("excluded_symbols_sample", []),
            "active_subscription_symbol_count": len(symbols),
            "candidate_symbol_count": len(symbols),
            "dhan_connection_state": "CONNECTED_SHADOW" if health[PROVIDER_DHAN]["connection_alive"] else "DISCONNECTED",
            "dhan_health_state": health[PROVIDER_DHAN]["health_state"],
            "dhan_feed_state": health[PROVIDER_DHAN].get("feed_state"),
            "provider_transport_healthy": bool(health[PROVIDER_DHAN].get("provider_transport_healthy")),
            "provider_subscription_coverage_ratio": health[PROVIDER_DHAN].get("provider_subscription_coverage_ratio", 0.0),
            "provider_pipeline_healthy": bool(health[PROVIDER_DHAN].get("provider_pipeline_healthy")),
            "provider_ingestion_queue_healthy": queue_healthy,
            "provider_ingestion_queue_state": queue_state,
            "dhan_fresh_symbol_count": health[PROVIDER_DHAN]["fresh_symbol_count"],
            "dhan_pipeline_lagging_symbol_count": health[PROVIDER_DHAN].get("pipeline_lagging_symbol_count", 0),
            "dhan_max_pipeline_lag_seconds": health[PROVIDER_DHAN].get("max_pipeline_lag_seconds", 0.0),
            "dhan_candidate_symbol_freshness_ratio": health[PROVIDER_DHAN]["candidate_symbol_freshness_ratio"],
            "dhan_subscription_coverage": health[PROVIDER_DHAN]["subscription_coverage_ratio"],
            "dhan_fresh_symbols_sample": sorted(dhan_provider_fresh_symbols)[:10],
            "zerodha_connection_state": "CONNECTED_SHADOW" if health[PROVIDER_ZERODHA]["connection_alive"] else "DISCONNECTED",
            "zerodha_health_state": health[PROVIDER_ZERODHA]["health_state"],
            "zerodha_feed_state": health[PROVIDER_ZERODHA].get("feed_state"),
            "zerodha_subscription_coverage": health[PROVIDER_ZERODHA]["subscription_coverage_ratio"],
            "dhan_only_degraded_symbol_count": registry.get("dhan_only_degraded_symbol_count", 0),
            "dhan_only_degraded_symbols_sample": (registry.get("dhan_only_degraded_symbols") or [])[:10],
            "canonical_provider_global_preference": self.policy.primary_provider,
            "symbol_level_failover_count": sum(1 for lease in self.arbitrator.leases.values() if lease.provider != self.policy.primary_provider),
            "provider_switch_count": sum(max(0, lease.generation - 1) for lease in self.arbitrator.leases.values()),
            "canonical_fresh_ltp_count": fresh_ltp_count,
            "canonical_fresh_symbols_sample": sorted(canonical_fresh_symbols)[:10],
            "canonical_fresh_candle_count": coverage["completed_1m_count"],
            "discovery_universe_symbol_count": len(symbols),
            "activity_eligible_symbol_count": int(dhan_activity_counts.get(FEED_ALIVE_SYMBOL_TRADING) or 0),
            "no_recent_trade_symbol_count": no_recent_trade_count,
            "unobserved_symbol_count": unobserved_symbol_count,
            "trade_fresh_symbol_count": trade_fresh_symbol_count,
            "trade_freshness_denominator": trade_freshness_denominator,
            "trade_freshness_ratio": trade_freshness_ratio,
            "trade_freshness_threshold_universe": trade_freshness_threshold_universe,
            "one_minute_completed_candle_coverage": coverage["completed_1m_count"],
            "five_minute_completed_candle_coverage": coverage["completed_5m_count"],
            "five_minute_diagnostics": five_minute_diag,
            "minimum_supervised_primary_freshness_ratio": self.policy.supervised_primary_min_freshness_ratio,
            "minimum_supervised_primary_subscription_coverage_ratio": self.policy.supervised_primary_min_subscription_coverage_ratio,
            "warming_up_count": max(0, len(symbols) - fresh_ltp_count),
            "no_recent_trade_count": no_recent_trade_count,
            "stale_symbol_count": int(dhan_activity_counts.get(SYMBOL_DATA_STALE) or 0),
            "gap_count": len(coverage.get("missing_1m") or []),
            "repair_attempts": self.repair_attempts,
            "repair_successes": self.repair_successes,
            "provider_divergence_count": divergence_count,
            "final30_count": len(final30_symbols),
            "final30_trade_ready_count": final30_trade_ready,
            "final30_trade_freshness_ratio": final30_trade_freshness_ratio,
            "minimum_final30_trade_ready_count": self.policy.min_trade_ready_final30,
            "permit_consumed": False,
            "runtime_started": False,
            "paper_only": True,
            "live_order_enabled": False,
            "next_safe_action": "VERIFY_DAILY_READINESS" if fresh_ltp_count else "START_OR_REPAIR_MARKET_DATA_PLANE",
        }

    def readiness_projection(self, symbols: list[str], *, final30_symbols: list[str] | None = None, supervised: bool = True, unattended: bool = False, safe_start_window_open: bool = True, now: datetime | None = None) -> dict[str, Any]:
        diag = self.diagnostics(symbols, final30_symbols=final30_symbols, now=now)
        blockers: list[str] = []
        if diag["market_data_plane_state"] in {PREMARKET_STOPPED, STOPPED, FAILED, MARKET_DATA_PLANE_FAILED, MARKET_DATA_PLANE_STORE_READY_ONLY, MARKET_DATA_PLANE_START_BLOCKED}:
            blockers.append(BLOCKED_MARKET_DATA_PLANE_NOT_RUNNING)
        if diag["identity_registry_status"] == IDENTITY_REGISTRY_INSUFFICIENT_TRADABLE_SYMBOLS:
            blockers.append(BLOCKED_IDENTITY_REGISTRY_INSUFFICIENT)
        elif diag["identity_registry_status"] not in {IDENTITY_REGISTRY_READY, IDENTITY_REGISTRY_DEGRADED_READY}:
            blockers.append(BLOCKED_IDENTITY_REGISTRY)
        dhan_ok = diag["dhan_health_state"] == HEALTHY
        zerodha_ok = diag["zerodha_health_state"] == HEALTHY
        final30_present = bool(final30_symbols)
        final30_ratio = diag.get("final30_trade_freshness_ratio")
        final30_fresh_ok = bool(final30_present and final30_ratio is not None and final30_ratio >= self.policy.supervised_primary_min_freshness_ratio)
        dhan_supervised_coverage_ok = diag["dhan_subscription_coverage"] >= self.policy.supervised_primary_min_subscription_coverage_ratio
        dhan_supervised_ok = bool(diag.get("provider_transport_healthy") and dhan_supervised_coverage_ok)
        if not dhan_ok and not zerodha_ok and diag["dhan_subscription_coverage"] == 0:
            blockers.append(BLOCKED_BOTH_PROVIDERS)
        if diag["dhan_subscription_coverage"] > 0 and not dhan_supervised_coverage_ok:
            blockers.append(BLOCKED_DHAN_COVERAGE_INSUFFICIENT)
        if diag.get("dhan_pipeline_lagging_symbol_count", 0) > 0:
            blockers.append(BLOCKED_MARKET_DATA_PIPELINE_LAG)
        if diag.get("provider_ingestion_queue_healthy") is False:
            blockers.append(BLOCKED_MARKET_DATA_INGESTION_QUEUE_OVERFLOW)
        if diag["active_subscription_symbol_count"] and diag["canonical_fresh_ltp_count"] == 0 and diag.get("unobserved_symbol_count") == diag["active_subscription_symbol_count"]:
            blockers.append(BLOCKED_PROVIDER_BOOTSTRAP)
        if diag["provider_divergence_count"] > 0:
            blockers.append(BLOCKED_PROVIDER_DIVERGENCE)
        if not final30_present:
            blockers.append(BLOCKED_FINAL30_NOT_READY)
        elif diag["final30_trade_ready_count"] < diag["minimum_final30_trade_ready_count"] or not final30_fresh_ok:
            blockers.append(BLOCKED_FINAL30_NOT_READY)
        if diag["one_minute_completed_candle_coverage"] == 0 and symbols:
            blockers.append(BLOCKED_CANDLE_WARMUP)
        if diag["five_minute_completed_candle_coverage"] == 0 and symbols:
            blockers.append(BLOCKED_FIVE_MINUTE_CANDLES)
        if diag["gap_count"] and diag["one_minute_completed_candle_coverage"] > 0:
            blockers.append(BLOCKED_CANDLE_GAP)
        if not safe_start_window_open:
            blockers.append(OUTSIDE_SAFE_START_WINDOW)
        if unattended and self.policy.unattended_dual_provider_required and not (dhan_ok and zerodha_ok):
            blockers.append(BLOCKED_BOTH_PROVIDERS)
        state = None
        if not blockers and dhan_ok and zerodha_ok:
            state = READY_REDUNDANT
        elif (
            supervised
            and self.policy.supervised_single_provider_degraded_allowed
            and not unattended
            and not any(b in blockers for b in {BLOCKED_IDENTITY_REGISTRY, BLOCKED_IDENTITY_REGISTRY_INSUFFICIENT, BLOCKED_BOTH_PROVIDERS, BLOCKED_PROVIDER_BOOTSTRAP, BLOCKED_CANONICAL_DATA_STALE, BLOCKED_PROVIDER_DIVERGENCE, BLOCKED_FINAL30_NOT_READY, BLOCKED_DHAN_FRESHNESS_INSUFFICIENT, BLOCKED_DHAN_COVERAGE_INSUFFICIENT, BLOCKED_MARKET_DATA_PIPELINE_LAG, BLOCKED_MARKET_DATA_INGESTION_QUEUE_OVERFLOW, BLOCKED_FIVE_MINUTE_CANDLES})
            and (dhan_ok or zerodha_ok or dhan_supervised_ok)
        ):
            state = READY_DEGRADED_PRIMARY_ONLY
            blockers = [b for b in blockers if b not in {BLOCKED_CANDLE_GAP}]
        else:
            state = blockers[0] if blockers else BLOCKED_MARKET_DATA_PLANE_NOT_RUNNING
        return {
            **diag,
            "readiness_state": state,
            "ready": state in {READY_REDUNDANT, READY_DEGRADED_PRIMARY_ONLY},
            "blockers": sorted(set(blockers)),
            "readiness_role": "VERIFIER_NOT_COLLECTOR",
            "starts_paper_runtime": False,
            "consumes_phase6_permit": False,
        }

    def project_legacy_caches(self, symbols: list[str], *, now: datetime | None = None) -> dict[str, Any]:
        now = now or utc_now()
        latest = self.store.latest_canonical(symbols, now=now, freshness_seconds=self.policy.symbol_freshness_seconds)
        ltp_payload = {
            "status": "CANONICAL_LTP_PROJECTION_READY" if latest else "CANONICAL_LTP_PROJECTION_EMPTY",
            "source": "canonical_market_data_plane",
            "projection_type": LEGACY_PROJECTION,
            "recovery_role": EMERGENCY_RECOVERY,
            "trade_authorizing_status": NON_TRADE_AUTHORIZING,
            "canonical": False,
            "projection_timestamp": iso(now),
            "prices": {symbol: row["ltp"] for symbol, row in latest.items()},
            "price_timestamps": {symbol: row["event_timestamp"] for symbol, row in latest.items()},
            "source_providers": {symbol: row["provider"] for symbol, row in latest.items()},
            "freshness": {symbol: row["fresh"] for symbol, row in latest.items()},
        }
        write_json("canonical_ltp_projection.json", ltp_payload)
        return ltp_payload

    def _canonical_fresh_count(self) -> int:
        symbols = self.active_subscription_symbols() or sorted({s for rows in self.latest_by_provider.values() for s in rows})
        if not symbols:
            return 0
        if not self.store.path.exists():
            return 0
        return sum(1 for row in self.store.latest_canonical(symbols, freshness_seconds=self.policy.symbol_freshness_seconds).values() if row.get("fresh"))

    def _canonical_fresh_count_from_memory(self, *, now: datetime | None = None) -> int:
        """Fast writer-loop freshness projection from in-memory provider state.

        This is intentionally used only to decide whether the plane can move
        from WARMING_UP to MARKET_DATA_READY after a write batch.  Official
        daily readiness still uses durable canonical store diagnostics.  The
        writer must not perform a per-symbol latest-canonical SQLite scan after
        every live tick batch merely to update its coarse lifecycle state.
        """

        now = now or utc_now()
        symbols = self.active_subscription_symbols() or sorted({s for rows in self.latest_by_provider.values() for s in rows})
        fresh = 0
        for symbol in symbols:
            lease = self.arbitrator.leases.get(symbol)
            provider = lease.provider if lease else self.policy.primary_provider
            event = self.latest_by_provider.get(provider, {}).get(symbol)
            if event is None:
                continue
            if self.arbitrator.disagreement(
                symbol,
                {p: rows[symbol] for p, rows in self.latest_by_provider.items() if symbol in rows},
            ).get("provider_disagreement"):
                continue
            if event_is_fresh(
                event.exchange_timestamp,
                event.local_receive_timestamp,
                socket_ts=event.socket_receive_timestamp,
                now=now,
                freshness_seconds=self.policy.symbol_freshness_seconds,
            ):
                fresh += 1
        return fresh

    def active_subscription_symbols(self) -> list[str]:
        registry = self.identity_registry if isinstance(self.identity_registry, dict) else {}
        return dedupe_symbols(registry.get("active_subscription_symbols") or self.candidate_symbols or [], limit=self.policy.candidate_subscription_limit)

    def _mappings(self) -> dict[str, InstrumentIdentity]:
        registry = self.identity_registry or InstrumentIdentityRegistry.load_current()
        rows = registry.get("mappings") if isinstance(registry.get("mappings"), dict) else {}
        out: dict[str, InstrumentIdentity] = {}
        for symbol, row in rows.items():
            if isinstance(row, dict):
                out[symbol] = InstrumentIdentity(
                    exchange=row.get("exchange", "NSE"),
                    tradingsymbol=row.get("tradingsymbol") or row.get("canonical_symbol") or symbol,
                    series=row.get("series", "EQ"),
                    isin=row.get("isin"),
                    dhan_security_id=row.get("dhan_security_id"),
                    dhan_exchange_segment=row.get("dhan_exchange_segment", "NSE_EQ"),
                    zerodha_instrument_token=row.get("zerodha_instrument_token"),
                    zerodha_exchange=row.get("zerodha_exchange", "NSE"),
                    tradable=bool(row.get("tradable")),
                    tick_size=as_float(row.get("tick_size")),
                    lot_size=row.get("lot_size"),
                    mapping_confidence=float(row.get("mapping_confidence") or 0.0),
                    mapping_source=row.get("mapping_source", "INSTRUMENT_MASTERS"),
                    mapping_date=row.get("mapping_date", ""),
                    mapping_validation_status=row.get("mapping_validation_status", IDENTITY_MAPPING_MISSING),
                    failure_reasons=tuple(row.get("failure_reasons") or ()),
                )
        return out

    def _write_status(self, *, rate_limited: bool = False, critical: bool = False) -> None:
        now_monotonic = time.monotonic()
        if rate_limited and not critical and now_monotonic - self._last_status_write_monotonic < self.policy.status_publish_interval_seconds:
            return
        self._last_status_write_monotonic = now_monotonic
        write_market_data_plane_status(
            {
                "schema_version": SCHEMA_VERSION,
                "market_data_plane_state": self.lifecycle_state,
                "active_subscription_symbol_count": len(self.active_subscription_symbols()),
                "updated_at": iso(utc_now()),
                "paper_only": True,
                "runtime_started": False,
                "permit_consumed": False,
                "store_path": str(self.store.path),
            },
        )


def load_active_plane_status(*, now: datetime | None = None) -> dict[str, Any]:
    payload = read_json(STATUS_FILE, {}) or {}
    if not isinstance(payload, dict) or not payload:
        return {"market_data_plane_state": PREMARKET_STOPPED, "active": False}
    current = now or utc_now()
    heartbeat = parse_ts(payload.get("heartbeat_at") or payload.get("updated_at"))
    heartbeat_age = int((current - heartbeat).total_seconds()) if heartbeat else None
    ttl = int(payload.get("heartbeat_stale_seconds") or DEFAULT_HEARTBEAT_STALE_SECONDS)
    process = market_data_process_identity(payload.get("owner_pid"))
    state_running = payload.get("market_data_plane_state") in {MARKET_DATA_PLANE_RUNNING, MARKET_DATA_READY, WARMING_UP_STATE, DEGRADED_STATE}
    heartbeat_fresh = heartbeat_age is not None and heartbeat_age <= ttl
    process_ok = bool(process.get("alive") and process.get("command_matches_market_data_worker"))
    active = bool(state_running and heartbeat_fresh and process_ok)
    inactive_reasons: list[str] = []
    if state_running and not process_ok:
        inactive_reasons.append("OWNER_PROCESS_NOT_ALIVE_OR_COMMAND_MISMATCH")
    if state_running and not heartbeat_fresh:
        inactive_reasons.append("HEARTBEAT_STALE_OR_MISSING")
    if not process_ok:
        queue_status = payload.get("ingestion_queue")
        if isinstance(queue_status, dict):
            sanitized_queue = dict(queue_status)
            sanitized_queue["writer_thread_alive"] = False
            if (
                int(sanitized_queue.get("writer_queue_depth") or 0) == 0
                and sanitized_queue.get("blocker") == "MARKET_DATA_INGESTION_QUEUE_DRAIN_TIMEOUT"
            ):
                sanitized_queue["blocker"] = None
            payload = {**payload, "ingestion_queue": sanitized_queue}
    return {
        **payload,
        "active": active,
        "owner_process": process,
        "heartbeat_age_seconds": heartbeat_age,
        "heartbeat_fresh": heartbeat_fresh,
        "inactive_reasons": inactive_reasons,
    }


def _consume_current_worker_evidence(
    plane: CanonicalMarketDataPlane,
    status: dict[str, Any],
    lease: dict[str, Any] | None,
    *,
    target_date: str,
) -> bool:
    """Apply only status evidence bound to the current worker lease."""
    queue = status.get("ingestion_queue") if isinstance(status.get("ingestion_queue"), dict) else None
    try:
        expected_generation = int(status.get("worker_authority_generation") or 0)
        worker_generation = int((lease or {}).get("generation") or 0)
        lease_pid = int((lease or {}).get("pid") or 0)
        owner_pid = int(status.get("owner_pid") or 0)
        expected_subscriptions = max(0, int(status.get("active_subscription_symbol_count") or 0))
    except (TypeError, ValueError):
        expected_generation = worker_generation = lease_pid = owner_pid = expected_subscriptions = 0
    lease_matches = bool(
        lease
        and str(lease.get("status") or "").upper() == "ACTIVE"
        and lease_pid == owner_pid
        and lease.get("trading_date") == target_date
        and expected_generation > 0
        and expected_generation == worker_generation
    )
    expected_symbols_raw = status.get("active_subscription_symbols")
    expected_symbols = (
        {symbol_key(symbol) for symbol in expected_symbols_raw if symbol_key(symbol)}
        if isinstance(expected_symbols_raw, (list, tuple, set))
        else set()
    )
    if expected_symbols:
        expected_subscriptions = len(expected_symbols)
    if lease_matches and isinstance(queue, dict):
        plane.ingestion_queue_status = dict(queue)
        plane.required_worker_generation = worker_generation
    else:
        plane.ingestion_queue_status = {
            "state": "MARKET_DATA_INGESTION_QUEUE_EVIDENCE_UNAVAILABLE",
            "writer_thread_alive": False,
            "queue_overflow_count": 0,
            "writer_error_count": 0,
            "blocker": "CURRENT_WORKER_GENERATION_EVIDENCE_UNAVAILABLE",
        }
    providers = status.get("providers") if isinstance(status.get("providers"), dict) else {}
    for provider in PROVIDERS:
        snapshot = providers.get(provider) if isinstance(providers.get(provider), dict) else {}
        provider_status = str(snapshot.get("status") or "").upper()
        connected = snapshot.get("connected") is True or provider_status in {"CONNECTED", "READY"}
        current_error = snapshot.get("error") or snapshot.get("last_error")
        if current_error:
            connected = False
        if provider_status in {"DISCONNECTED", "STOPPED", "FAILED", "NOT_INITIALIZED", "ERROR"}:
            connected = False
        reader_running = snapshot.get("reader_running") is True
        try:
            if snapshot.get("subscribed_count") is not None:
                subscribed_count = int(snapshot.get("subscribed_count") or 0)
            else:
                subscribed = snapshot.get("subscribed")
                subscribed_count = len(subscribed) if isinstance(subscribed, (list, tuple, set)) else 0
            reader_error_count = max(0, int(snapshot.get("reader_error_count") or 0))
        except (TypeError, ValueError):
            subscribed_count = reader_error_count = 0
        subscribed_symbols_raw = snapshot.get("subscribed_symbols")
        if subscribed_symbols_raw is None and isinstance(snapshot.get("subscribed"), (list, tuple, set)):
            subscribed_symbols_raw = snapshot.get("subscribed")
        subscribed_symbols = (
            {symbol_key(symbol) for symbol in subscribed_symbols_raw if symbol_key(symbol)}
            if isinstance(subscribed_symbols_raw, (list, tuple, set))
            else set()
        )
        subscription_matches = (
            subscribed_symbols == expected_symbols
            if expected_symbols and subscribed_symbols
            else subscribed_count >= expected_subscriptions
        )
        plane.live_provider_connected[provider] = bool(
            lease_matches
            and connected
            and reader_running
            and reader_error_count == 0
            and expected_subscriptions > 0
            and subscription_matches
        )
    return lease_matches


def canonical_readiness_from_store(symbols: list[str], *, final30_symbols: list[str] | None = None, cfg: Any | None = None, now: datetime | None = None) -> dict[str, Any]:
    policy = MarketDataPlanePolicy.from_config(cfg)
    plane = CanonicalMarketDataPlane(policy=policy)
    status = load_active_plane_status(now=now)
    plane.lifecycle_state = status.get("market_data_plane_state", PREMARKET_STOPPED) if status.get("active") else PREMARKET_STOPPED
    if status.get("active") is True:
        lease = plane.store.worker_authority_snapshot()
        _consume_current_worker_evidence(
            plane,
            status,
            lease,
            target_date=today_ist(now or utc_now()),
        )
    plane.load_registry()
    return plane.readiness_projection(dedupe_symbols(symbols, limit=policy.candidate_subscription_limit), final30_symbols=final30_symbols, now=now)
