from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from statistics import mean
from typing import Any
from zoneinfo import ZoneInfo

from app import storage
from app.provider_blocker_lifecycle import lifecycle_from_observations, lifecycle_to_dicts

IST = ZoneInfo("Asia/Kolkata")

PROVIDER_INTELLIGENCE_HISTORY_FILE = "provider_intelligence_history.json"
PROVIDER_INTELLIGENCE_MAX_READ_BYTES = 1_000_000
PROVIDER_INTELLIGENCE_TAIL_READ_BYTES = 512_000
PROVIDER_INTELLIGENCE_MAX_OBSERVATIONS = 5_000
PROVIDER_INTELLIGENCE_OK = "PROVIDER_INTELLIGENCE_OK"
PROVIDER_INTELLIGENCE_OBSERVE = "PROVIDER_INTELLIGENCE_OBSERVE"
PROVIDER_INTELLIGENCE_DEGRADED = "PROVIDER_INTELLIGENCE_DEGRADED"
PROVIDER_INTELLIGENCE_RECOVERED = "PROVIDER_INTELLIGENCE_RECOVERED"
DATA_PROVIDER_UNAVAILABLE = "DATA_PROVIDER_UNAVAILABLE"
TRUE_EXTERNAL_PROVIDER_BLOCKER = "TRUE_EXTERNAL_PROVIDER_BLOCKER"

LTP = "LTP"
CANDLE = "CANDLE"
WEBSOCKET = "WEBSOCKET"
FINAL30 = "FINAL30"
MONITOR = "MONITOR"
DATA_TYPES = (LTP, CANDLE, WEBSOCKET, FINAL30, MONITOR)

PRIMARY = "PRIMARY"
BACKUP = "BACKUP"
DISABLED = "DISABLED"
OBSERVE_ONLY = "OBSERVE_ONLY"

OPERATIONAL_READY = "READY"
OPERATIONAL_RECOVERED = "RECOVERED"
OPERATIONAL_DEGRADED = "DEGRADED"
OPERATIONAL_BLOCKED = "BLOCKED"
OPERATIONAL_UNKNOWN = "UNKNOWN"

CURRENT_ACTIVE_BLOCKER = "CURRENT_ACTIVE_BLOCKER"
CURRENT_PREFLIGHT_READY = "CURRENT_PREFLIGHT_READY"
CURRENT_READINESS_FAILED = "CURRENT_READINESS_FAILED"
HISTORICAL_LOW_SCORE = "HISTORICAL_LOW_SCORE"
RECOVERY_OBSERVED = "RECOVERY_OBSERVED"
INSUFFICIENT_EVIDENCE = "INSUFFICIENT_EVIDENCE"
LIVE_PREFLIGHT_READY = "LIVE_PREFLIGHT_READY"
CURRENT_BLOCKER = "CURRENT_BLOCKER"
HISTORICAL_SCORE = "HISTORICAL_SCORE"


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _session_date(ts: datetime | None = None) -> str:
    return (ts or _utc_now()).astimezone(IST).date().isoformat()


def _recent_session_timestamp(ts: datetime | None, *, max_age_days: int = 1) -> bool:
    if ts is None:
        return False
    today = _utc_now().astimezone(IST).date()
    session_day = ts.astimezone(IST).date()
    age_days = (today - session_day).days
    return 0 <= age_days <= max(0, max_age_days)


def _iso(ts: datetime | None) -> str:
    return (ts or _utc_now()).astimezone(timezone.utc).isoformat()


def _as_float(value: Any, default: float = 0.0) -> float:
    try:
        if value in {None, ""}:
            return default
        return float(value)
    except Exception:
        return default


def _as_int(value: Any, default: int = 0) -> int:
    try:
        if value in {None, ""}:
            return default
        return int(value)
    except Exception:
        return default


def _clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
    return max(low, min(high, value))


def _round(value: float | None, digits: int = 4) -> float:
    return round(float(value or 0.0), digits)


def _upper(value: Any, default: str = "") -> str:
    text = str(value or "").upper().strip()
    return text or default


def _provider(value: Any) -> str:
    text = str(value or "").strip().lower()
    return text or "unknown"


def _classify_error(error_code: Any = None, error_class: Any = None) -> dict[str, bool]:
    text = f"{error_code or ''} {error_class or ''}".upper()
    return {
        "auth_error": any(term in text for term in ("AUTH", "UNAUTHORIZED", "FORBIDDEN", "TOKEN", "CREDENTIAL")),
        "rate_limited": any(term in text for term in ("RATE", "THROTTLE", "LIMIT", "429", "COOLDOWN")),
        "entitlement_error": any(term in text for term in ("ENTITLEMENT", "SUBSCRIPTION", "PERMISSION")),
        "network_error": any(term in text for term in ("NETWORK", "TIMEOUT", "CONNECTION", "DNS", "URLError".upper())),
        "mapping_error": any(term in text for term in ("MAPPING", "INSTRUMENT", "SECURITY_ID", "TOKEN_MISSING")),
    }


@dataclass
class ProviderObservation:
    provider_name: str
    data_type: str
    symbol: str = ""
    timestamp: str = ""
    success: bool = False
    latency_ms: float | None = None
    fresh: bool = False
    stale: bool = False
    missing: bool = False
    error_code: str | None = None
    error_class: str | None = None
    auth_error: bool = False
    rate_limited: bool = False
    entitlement_error: bool = False
    network_error: bool = False
    mapping_error: bool = False
    external_blocker: bool = False
    used_as_selected_source: bool = False
    backup_used: bool = False
    disagreement_bps: float | None = None
    monitor_stale_event: bool = False
    final30_repair_event: bool = False
    session_date: str = ""

    def __post_init__(self) -> None:
        self.provider_name = _provider(self.provider_name)
        self.data_type = _upper(self.data_type, LTP)
        self.symbol = str(self.symbol or "").upper().strip()
        if not self.timestamp:
            self.timestamp = _iso(None)
        if not self.session_date:
            self.session_date = _session_date()
        flags = _classify_error(self.error_code, self.error_class)
        for key, value in flags.items():
            if getattr(self, key) is False and value:
                setattr(self, key, True)
        self.external_blocker = bool(
            self.external_blocker
            or self.auth_error
            or self.entitlement_error
            or self.rate_limited
            or self.network_error
        )


@dataclass
class ProviderSessionStats:
    provider_name: str
    trading_date: str
    ltp_requests: int = 0
    ltp_success: int = 0
    ltp_missing: int = 0
    ltp_stale: int = 0
    candle_requests: int = 0
    candle_success: int = 0
    candle_missing: int = 0
    candle_stale: int = 0
    websocket_connected: bool = False
    websocket_disconnects: int = 0
    websocket_stale_events: int = 0
    open_position_monitor_failures: int = 0
    final30_repair_events: int = 0
    backup_used_count: int = 0
    auth_errors: int = 0
    rate_limit_errors: int = 0
    entitlement_errors: int = 0
    mapping_errors: int = 0
    avg_latency_ms: float | None = None
    p95_latency_ms: float | None = None
    health_score: float = 0.0
    confidence: float = 0.0
    degraded_reason: str | None = None


@dataclass
class ProviderIntelligenceScore:
    provider_name: str
    data_type: str
    rolling_sessions: int
    success_rate: float
    freshness_rate: float
    missing_rate: float
    stale_rate: float
    error_rate: float
    latency_score: float
    monitor_safety_score: float
    final_score: float
    confidence: float
    recommended_role: str
    recommended_action: str
    reason: str
    blockers: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    historical_incidents: list[str] = field(default_factory=list)
    recovered_blockers: list[str] = field(default_factory=list)
    latest_success_at: str | None = None
    latest_incident_at: str | None = None
    observation_count: int = 0
    session_count: int = 0
    enough_evidence: bool = False
    operational_availability: str = OPERATIONAL_UNKNOWN
    long_term_score: float = 0.0
    current_readiness_status: str = OPERATIONAL_UNKNOWN
    current_active_blockers: list[str] = field(default_factory=list)
    historical_blockers: list[str] = field(default_factory=list)
    low_score_is_historical_only: bool = False
    disabled_due_to_current_blocker: bool = False
    disabled_due_to_low_score_only: bool = False
    usable_as_backup_now: bool = False
    usable_for_router_now: bool = False
    recommendation_basis: str = INSUFFICIENT_EVIDENCE
    latest_current_success_at: str | None = None
    blocker_lifecycle: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class ProviderSelectionDecision:
    data_type: str
    primary_provider: str | None = None
    backup_provider: str | None = None
    selected_provider: str | None = None
    failover_allowed: bool = False
    failover_reason: str | None = None
    demotion_reason: str | None = None
    promotion_reason: str | None = None
    confidence: float = 0.0
    enough_evidence: bool = False
    external_blockers: list[str] = field(default_factory=list)
    safety_blockers: list[str] = field(default_factory=list)
    next_action: str = "COLLECT_MORE_PROVIDER_EVIDENCE"
    current_active_blockers: list[str] = field(default_factory=list)
    recommendation_basis: str = INSUFFICIENT_EVIDENCE
    operational_availability: str = OPERATIONAL_UNKNOWN
    available_provider_count: int = 0


@dataclass
class ProviderIntelligenceReport:
    generated_at: str
    trading_date: str
    providers: list[str]
    selected_primary_by_data_type: dict[str, str]
    selected_backup_by_data_type: dict[str, str]
    provider_scores: list[dict[str, Any]]
    degraded_providers: list[str]
    external_blockers: list[str]
    active_external_blockers: list[str]
    historical_incidents: list[str]
    recovered_providers: list[str]
    recommended_operator_actions: list[str]
    router_policy_update: dict[str, Any]
    advisory_only: bool = True
    warnings: list[str] = field(default_factory=list)
    selection_decisions: list[dict[str, Any]] = field(default_factory=list)
    provider_intelligence_status: str = PROVIDER_INTELLIGENCE_OBSERVE
    current_active_incidents: list[str] = field(default_factory=list)
    current_active_blockers: list[str] = field(default_factory=list)
    operational_availability_by_provider: dict[str, dict[str, str]] = field(default_factory=dict)
    long_term_score_by_provider: dict[str, dict[str, float]] = field(default_factory=dict)
    recommendation_basis: str = INSUFFICIENT_EVIDENCE
    invariant_warnings: list[str] = field(default_factory=list)


def provider_observation_from_dict(row: dict[str, Any]) -> ProviderObservation | None:
    if not isinstance(row, dict):
        return None
    try:
        fields = ProviderObservation.__dataclass_fields__
        return ProviderObservation(**{key: row.get(key) for key in fields if key in row})
    except Exception:
        return None


def provider_observation_to_dict(obs: ProviderObservation) -> dict[str, Any]:
    return asdict(obs)


def _parse_ts(raw: Any) -> datetime | None:
    if raw in {None, ""}:
        return None
    if isinstance(raw, datetime):
        return raw.astimezone(timezone.utc) if raw.tzinfo else raw.replace(tzinfo=timezone.utc)
    try:
        parsed = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)
    except Exception:
        return None


def _latest_timestamp(rows: list[ProviderObservation], predicate: Any) -> datetime | None:
    timestamps = [_parse_ts(obs.timestamp) for obs in rows if predicate(obs)]
    timestamps = [ts for ts in timestamps if ts is not None]
    return max(timestamps) if timestamps else None


def _after_or_equal(left: datetime | None, right: datetime | None) -> bool:
    return bool(left is not None and (right is None or left >= right))


def _provider_history_path(file_name: str) -> Any:
    return storage.DATA / file_name


def _looks_like_observation(row: Any) -> bool:
    return (
        isinstance(row, dict)
        and bool(row.get("provider_name"))
        and bool(row.get("data_type"))
        and any(key in row for key in ("success", "fresh", "missing", "stale", "error_code", "error_class"))
    )


def _extract_observation_rows_from_text(text: str, *, max_rows: int) -> list[dict[str, Any]]:
    decoder = json.JSONDecoder()
    rows: list[dict[str, Any]] = []
    pos = 0
    while len(rows) < max_rows:
        start = text.find("{", pos)
        if start < 0:
            break
        try:
            value, end = decoder.raw_decode(text[start:])
        except Exception:
            pos = start + 1
            continue
        pos = start + max(1, end)
        if _looks_like_observation(value):
            rows.append(value)
    return rows[-max_rows:]


def _read_large_provider_history_tail(file_name: str, *, size: int) -> dict[str, Any]:
    path = _provider_history_path(file_name)
    tail_size = min(size, PROVIDER_INTELLIGENCE_TAIL_READ_BYTES)
    with path.open("rb") as handle:
        handle.seek(max(0, size - tail_size))
        text = handle.read(tail_size).decode("utf-8", errors="ignore")
    rows = _extract_observation_rows_from_text(text, max_rows=PROVIDER_INTELLIGENCE_MAX_OBSERVATIONS)
    warning = f"PROVIDER_INTELLIGENCE_HISTORY_BOUNDED_READ:size_bytes={size}:rows={len(rows)}"
    return {
        "version": 1,
        "observations": rows,
        "warnings": [warning],
        "bounded_read": True,
        "source_size_bytes": size,
    }


def read_provider_intelligence_history(file_name: str = PROVIDER_INTELLIGENCE_HISTORY_FILE) -> dict[str, Any]:
    try:
        path = _provider_history_path(file_name)
        if path.exists() and path.is_file():
            size = path.stat().st_size
            if size > PROVIDER_INTELLIGENCE_MAX_READ_BYTES:
                return _read_large_provider_history_tail(file_name, size=size)
        raw = storage.read_json(file_name, {})
    except Exception:
        return {"version": 1, "observations": [], "warnings": ["PROVIDER_INTELLIGENCE_HISTORY_READ_FAILED"]}
    if not isinstance(raw, dict):
        return {"version": 1, "observations": [], "warnings": ["PROVIDER_INTELLIGENCE_HISTORY_CORRUPT"]}
    observations = raw.get("observations")
    if not isinstance(observations, list):
        return {"version": 1, "observations": [], "warnings": ["PROVIDER_INTELLIGENCE_HISTORY_CORRUPT"]}
    bounded = [row for row in observations if isinstance(row, dict)][-PROVIDER_INTELLIGENCE_MAX_OBSERVATIONS:]
    warnings = list(raw.get("warnings") or []) if isinstance(raw.get("warnings"), list) else []
    if len(bounded) < len(observations):
        warnings.append(f"PROVIDER_INTELLIGENCE_HISTORY_BOUNDED_READ:rows={len(bounded)}")
    return {**raw, "version": int(raw.get("version") or 1), "observations": bounded, "warnings": list(dict.fromkeys(warnings))}


def compact_provider_intelligence_history(
    history: dict[str, Any],
    *,
    keep_sessions: int = 30,
    max_observations: int = PROVIDER_INTELLIGENCE_MAX_OBSERVATIONS,
) -> dict[str, Any]:
    rows = history.get("observations") if isinstance(history, dict) else []
    observations = [row for row in rows if isinstance(row, dict)]
    dates = sorted({str(row.get("session_date") or "") for row in observations if row.get("session_date")})
    keep = set(dates[-max(1, keep_sessions):])
    compacted = [row for row in observations if str(row.get("session_date") or "") in keep]
    if len(compacted) > max(1, max_observations):
        compacted = compacted[-max(1, max_observations):]
    retained_dates = {str(row.get("session_date") or "") for row in compacted if row.get("session_date")}
    warnings = list(history.get("warnings") or []) if isinstance(history, dict) and isinstance(history.get("warnings"), list) else []
    if len(observations) > len(compacted):
        warnings.append(f"PROVIDER_INTELLIGENCE_HISTORY_COMPACTED:rows={len(compacted)}")
    return {
        "version": 1,
        "updated_at": _iso(None),
        "observations": compacted,
        "sessions_retained": len(retained_dates),
        "observation_count": len(compacted),
        "warnings": list(dict.fromkeys(warnings)),
    }


def write_provider_intelligence_history(
    history: dict[str, Any],
    *,
    file_name: str = PROVIDER_INTELLIGENCE_HISTORY_FILE,
    keep_sessions: int = 30,
) -> dict[str, Any]:
    compacted = compact_provider_intelligence_history(history, keep_sessions=keep_sessions)
    storage.write_json(file_name, compacted)
    return compacted


def record_provider_observations(
    observations: list[ProviderObservation],
    *,
    file_name: str = PROVIDER_INTELLIGENCE_HISTORY_FILE,
    keep_sessions: int = 30,
) -> dict[str, Any]:
    if not observations:
        return read_provider_intelligence_history(file_name)
    history = read_provider_intelligence_history(file_name)
    rows = history.get("observations") if isinstance(history.get("observations"), list) else []
    rows = rows + [provider_observation_to_dict(obs) for obs in observations]
    history = {**history, "observations": rows}
    return write_provider_intelligence_history(history, file_name=file_name, keep_sessions=keep_sessions)


def observations_from_history(history: dict[str, Any]) -> list[ProviderObservation]:
    rows = history.get("observations") if isinstance(history, dict) else []
    out: list[ProviderObservation] = []
    for row in rows if isinstance(rows, list) else []:
        obs = provider_observation_from_dict(row)
        if obs is not None:
            out.append(obs)
    return out


def _recent_session_dates(observations: list[ProviderObservation], rolling_sessions: int) -> set[str]:
    dates = sorted({obs.session_date for obs in observations if obs.session_date})
    return set(dates[-max(1, rolling_sessions):])


def build_provider_session_stats(observations: list[ProviderObservation]) -> list[ProviderSessionStats]:
    buckets: dict[tuple[str, str], list[ProviderObservation]] = {}
    for obs in observations:
        buckets.setdefault((obs.provider_name, obs.session_date), []).append(obs)
    out: list[ProviderSessionStats] = []
    for (provider, session_date), rows in sorted(buckets.items()):
        latencies = [float(obs.latency_ms) for obs in rows if obs.latency_ms is not None]
        stat = ProviderSessionStats(provider_name=provider, trading_date=session_date)
        for obs in rows:
            if obs.data_type == LTP:
                stat.ltp_requests += 1
                stat.ltp_success += int(obs.success)
                stat.ltp_missing += int(obs.missing)
                stat.ltp_stale += int(obs.stale)
            elif obs.data_type == CANDLE:
                stat.candle_requests += 1
                stat.candle_success += int(obs.success)
                stat.candle_missing += int(obs.missing)
                stat.candle_stale += int(obs.stale)
            elif obs.data_type == WEBSOCKET:
                stat.websocket_connected = stat.websocket_connected or obs.success
                stat.websocket_disconnects += int(not obs.success and not obs.missing)
                stat.websocket_stale_events += int(obs.monitor_stale_event or obs.stale)
            elif obs.data_type == MONITOR:
                stat.open_position_monitor_failures += int(obs.monitor_stale_event or obs.stale or obs.missing)
            elif obs.data_type == FINAL30:
                stat.final30_repair_events += int(obs.final30_repair_event)
            stat.backup_used_count += int(obs.backup_used)
            stat.auth_errors += int(obs.auth_error)
            stat.rate_limit_errors += int(obs.rate_limited)
            stat.entitlement_errors += int(obs.entitlement_error)
            stat.mapping_errors += int(obs.mapping_error)
        stat.avg_latency_ms = mean(latencies) if latencies else None
        stat.p95_latency_ms = sorted(latencies)[min(len(latencies) - 1, int(len(latencies) * 0.95))] if latencies else None
        total = stat.ltp_requests + stat.candle_requests + stat.websocket_disconnects + stat.open_position_monitor_failures
        successes = stat.ltp_success + stat.candle_success + int(stat.websocket_connected)
        stat.health_score = _round(successes / total if total else 0.0)
        stat.confidence = _round(min(1.0, total / 20.0))
        if stat.auth_errors:
            stat.degraded_reason = "PROVIDER_AUTH_ERROR"
        elif stat.rate_limit_errors:
            stat.degraded_reason = "PROVIDER_RATE_LIMITED"
        elif stat.open_position_monitor_failures:
            stat.degraded_reason = "MONITOR_STALE_EVENTS"
        out.append(stat)
    return out


def _score_provider_data_type(
    provider: str,
    data_type: str,
    rows: list[ProviderObservation],
    *,
    rolling_sessions: int,
    min_observations: int,
    min_sessions: int,
) -> ProviderIntelligenceScore:
    total = len(rows)
    sessions = {obs.session_date for obs in rows if obs.session_date}
    successes = sum(1 for obs in rows if obs.success)
    fresh = sum(1 for obs in rows if obs.fresh)
    missing = sum(1 for obs in rows if obs.missing)
    stale = sum(1 for obs in rows if obs.stale)
    errors = sum(
        1
        for obs in rows
        if (obs.error_code or obs.error_class)
        and not (obs.success and obs.fresh and not obs.external_blocker)
    )
    monitor_failures = sum(1 for obs in rows if obs.monitor_stale_event)
    latencies = [float(obs.latency_ms) for obs in rows if obs.latency_ms is not None]

    auth_errors = sum(1 for obs in rows if obs.auth_error)
    rate_limits = sum(1 for obs in rows if obs.rate_limited)
    entitlement_errors = sum(1 for obs in rows if obs.entitlement_error)
    mapping_errors = sum(1 for obs in rows if obs.mapping_error)
    network_errors = sum(1 for obs in rows if obs.network_error)
    current_session = _session_date()
    latest_success_at = _latest_timestamp(rows, lambda obs: obs.success and obs.fresh and not obs.external_blocker)
    latest_current_success_at = _latest_timestamp(
        rows,
        lambda obs: obs.session_date == current_session and obs.success and obs.fresh and not obs.external_blocker,
    )
    latest_current_failure_at = _latest_timestamp(
        rows,
        lambda obs: (
            obs.session_date == current_session
            and not (obs.success and obs.fresh and not obs.external_blocker)
            and (
                obs.missing
                or obs.stale
                or obs.external_blocker
                or obs.monitor_stale_event
                or bool(obs.error_code or obs.error_class)
            )
        ),
    )
    latest_recent_readiness_failure_at = _latest_timestamp(
        rows,
        lambda obs: (
            not (obs.success and obs.fresh and not obs.external_blocker)
            and (
                obs.missing
                or obs.stale
                or obs.external_blocker
                or obs.monitor_stale_event
                or bool(obs.error_code or obs.error_class)
            )
            and _recent_session_timestamp(_parse_ts(obs.timestamp), max_age_days=1)
        ),
    )
    latest_auth_at = _latest_timestamp(rows, lambda obs: obs.auth_error)
    latest_rate_at = _latest_timestamp(rows, lambda obs: obs.rate_limited)
    latest_entitlement_at = _latest_timestamp(rows, lambda obs: obs.entitlement_error)
    latest_mapping_at = _latest_timestamp(rows, lambda obs: obs.mapping_error)
    latest_network_at = _latest_timestamp(rows, lambda obs: obs.network_error)
    latest_monitor_at = _latest_timestamp(rows, lambda obs: obs.monitor_stale_event)
    latest_incident_candidates = [
        latest_auth_at,
        latest_rate_at,
        latest_entitlement_at,
        latest_mapping_at,
        latest_network_at,
        latest_monitor_at,
    ]
    latest_incident_at = max([ts for ts in latest_incident_candidates if ts is not None], default=None)
    active_auth = bool(auth_errors and not _after_or_equal(latest_success_at, latest_auth_at))
    active_rate_limit = bool(rate_limits and not _after_or_equal(latest_success_at, latest_rate_at))
    active_entitlement = bool(entitlement_errors and not _after_or_equal(latest_success_at, latest_entitlement_at))
    active_mapping = bool(mapping_errors and not _after_or_equal(latest_success_at, latest_mapping_at))
    active_network = bool(network_errors and not _after_or_equal(latest_success_at, latest_network_at))
    active_monitor = bool(monitor_failures and not _after_or_equal(latest_success_at, latest_monitor_at))
    active_current_readiness_failure = bool(
        latest_current_failure_at and not _after_or_equal(latest_current_success_at, latest_current_failure_at)
    )
    active_recent_readiness_failure = bool(
        latest_recent_readiness_failure_at
        and not _after_or_equal(latest_success_at, latest_recent_readiness_failure_at)
    )
    active_current_readiness_failure = bool(
        active_current_readiness_failure or active_recent_readiness_failure
    )
    lifecycle = lifecycle_from_observations(
        [provider_observation_to_dict(obs) for obs in rows],
        provider=provider,
        data_type=data_type,
        now=_utc_now(),
    )

    success_rate = successes / total if total else 0.0
    freshness_rate = fresh / total if total else 0.0
    missing_rate = missing / total if total else 0.0
    stale_rate = stale / total if total else 0.0
    error_rate = errors / total if total else 0.0
    latency_score = 1.0 if not latencies else _clamp(1.0 - (mean(latencies) / 2000.0))
    monitor_safety_score = _clamp(1.0 - (monitor_failures / max(1, total)) * 2.0)

    if data_type == LTP:
        final_score = 0.40 * success_rate + 0.35 * freshness_rate + 0.15 * latency_score + 0.10 * monitor_safety_score
    elif data_type == CANDLE:
        final_score = 0.50 * success_rate + 0.30 * freshness_rate + 0.10 * latency_score + 0.10 * (1.0 - stale_rate)
    elif data_type in {WEBSOCKET, MONITOR}:
        final_score = 0.30 * success_rate + 0.25 * freshness_rate + 0.35 * monitor_safety_score + 0.10 * latency_score
    else:
        final_score = 0.45 * success_rate + 0.25 * freshness_rate + 0.15 * latency_score + 0.15 * monitor_safety_score
    long_term_score = final_score

    blockers: list[str] = []
    warnings: list[str] = []
    historical_incidents: list[str] = []
    recovered_blockers: list[str] = []
    if auth_errors:
        historical_incidents.append("PROVIDER_AUTH_ERROR")
        if active_auth:
            blockers.append("PROVIDER_AUTH_ERROR")
        else:
            recovered_blockers.append("PROVIDER_AUTH_ERROR")
    if entitlement_errors:
        historical_incidents.append("PROVIDER_ENTITLEMENT_ERROR")
        if active_entitlement:
            blockers.append("PROVIDER_ENTITLEMENT_ERROR")
        else:
            recovered_blockers.append("PROVIDER_ENTITLEMENT_ERROR")
    if rate_limits:
        historical_incidents.append("PROVIDER_RATE_LIMITED")
        if active_rate_limit:
            blockers.append("PROVIDER_RATE_LIMITED")
        else:
            recovered_blockers.append("PROVIDER_RATE_LIMITED")
    if mapping_errors:
        historical_incidents.append("PROVIDER_MAPPING_ERRORS")
        if active_mapping:
            warnings.append("PROVIDER_MAPPING_ERRORS")
        else:
            recovered_blockers.append("PROVIDER_MAPPING_ERRORS")
    if network_errors:
        historical_incidents.append("PROVIDER_NETWORK_ERRORS")
        if active_network:
            warnings.append("PROVIDER_NETWORK_ERRORS")
        else:
            recovered_blockers.append("PROVIDER_NETWORK_ERRORS")
    if monitor_failures:
        historical_incidents.append("MONITOR_STALE_EVENTS")
        if active_monitor:
            blockers.append("MONITOR_STALE_EVENTS")
        else:
            recovered_blockers.append("MONITOR_STALE_EVENTS")
    if active_current_readiness_failure and not blockers:
        blockers.append("CURRENT_READINESS_FAILED")

    severe_external = bool(active_auth or active_entitlement)
    current_blocked = bool(severe_external or active_rate_limit or active_current_readiness_failure)
    enough_evidence = bool(total >= min_observations and len(sessions) >= min_sessions)
    if severe_external:
        enough_evidence = True
        final_score = min(final_score, 0.10)
    elif active_rate_limit:
        final_score = min(final_score, 0.45)
    elif active_current_readiness_failure:
        final_score = min(final_score, 0.45)
    elif active_monitor and data_type in {WEBSOCKET, MONITOR}:
        final_score = min(final_score, 0.40)

    confidence = _clamp((min(1.0, total / max(1, min_observations)) + min(1.0, len(sessions) / max(1, min_sessions))) / 2.0)
    current_ready = bool(latest_current_success_at and not current_blocked)
    recovery_observed = bool(latest_incident_at and _after_or_equal(latest_success_at, latest_incident_at) and not current_blocked)
    low_score = bool(final_score < 0.55)
    low_score_is_historical_only = bool(low_score and (current_ready or recovery_observed) and not current_blocked)

    if severe_external:
        role = DISABLED
        action = "RUN_NSE_ZERODHA_AUTH" if provider == "zerodha" and active_auth else "FIX_PROVIDER_AUTH_OR_ENTITLEMENT"
        reason = blockers[0]
        operational_availability = OPERATIONAL_BLOCKED
        current_readiness_status = CURRENT_ACTIVE_BLOCKER
        recommendation_basis = CURRENT_BLOCKER
    elif not enough_evidence:
        role = OBSERVE_ONLY
        if current_ready:
            action = "BACKUP_READY_OBSERVE"
            reason = CURRENT_PREFLIGHT_READY
            operational_availability = OPERATIONAL_READY
            current_readiness_status = CURRENT_PREFLIGHT_READY
            recommendation_basis = LIVE_PREFLIGHT_READY
        elif recovery_observed:
            action = "PROVIDER_READY_OBSERVE"
            reason = RECOVERY_OBSERVED
            operational_availability = OPERATIONAL_RECOVERED
            current_readiness_status = RECOVERY_OBSERVED
            recommendation_basis = RECOVERY_OBSERVED
        else:
            action = "COLLECT_MORE_PROVIDER_EVIDENCE"
            reason = INSUFFICIENT_EVIDENCE
            operational_availability = OPERATIONAL_UNKNOWN
            current_readiness_status = INSUFFICIENT_EVIDENCE
            recommendation_basis = INSUFFICIENT_EVIDENCE
    elif active_rate_limit:
        role = DISABLED
        action = "WAIT_PROVIDER_COOLDOWN_OR_USE_BACKUP"
        reason = "PROVIDER_RATE_LIMITED"
        operational_availability = OPERATIONAL_DEGRADED
        current_readiness_status = CURRENT_ACTIVE_BLOCKER
        recommendation_basis = CURRENT_BLOCKER
    elif active_current_readiness_failure:
        role = DISABLED
        action = "USE_CURRENT_READY_PROVIDER"
        reason = CURRENT_READINESS_FAILED
        operational_availability = OPERATIONAL_DEGRADED
        current_readiness_status = CURRENT_READINESS_FAILED
        recommendation_basis = CURRENT_BLOCKER
    elif final_score >= 0.82:
        role = PRIMARY
        action = "KEEP_OR_PROMOTE_PROVIDER"
        reason = "PROVIDER_HEALTHY"
        operational_availability = OPERATIONAL_READY
        current_readiness_status = CURRENT_PREFLIGHT_READY if current_ready else OPERATIONAL_READY
        recommendation_basis = LIVE_PREFLIGHT_READY if current_ready else HISTORICAL_SCORE
    elif final_score >= 0.55:
        role = BACKUP
        action = "KEEP_AS_BACKUP"
        reason = "PROVIDER_PARTIAL"
        operational_availability = OPERATIONAL_RECOVERED if recovery_observed else OPERATIONAL_READY
        current_readiness_status = (
            CURRENT_PREFLIGHT_READY if current_ready else RECOVERY_OBSERVED if recovery_observed else OPERATIONAL_READY
        )
        recommendation_basis = LIVE_PREFLIGHT_READY if current_ready else RECOVERY_OBSERVED if recovery_observed else HISTORICAL_SCORE
    elif low_score_is_historical_only:
        role = BACKUP if enough_evidence else OBSERVE_ONLY
        action = "HISTORICAL_SCORE_LOW_BUT_CURRENT_READY" if current_ready else "PROVIDER_READY_OBSERVE"
        reason = "LOW_PROVIDER_SCORE_HISTORICAL_ONLY"
        operational_availability = OPERATIONAL_RECOVERED if recovery_observed or historical_incidents else OPERATIONAL_READY
        current_readiness_status = CURRENT_PREFLIGHT_READY if current_ready else RECOVERY_OBSERVED
        recommendation_basis = LIVE_PREFLIGHT_READY if current_ready else RECOVERY_OBSERVED
    else:
        role = DISABLED
        action = "DEMOTE_PROVIDER_AND_USE_BACKUP"
        reason = blockers[0] if blockers else "LOW_PROVIDER_SCORE"
        operational_availability = OPERATIONAL_DEGRADED if blockers else OPERATIONAL_UNKNOWN
        current_readiness_status = CURRENT_ACTIVE_BLOCKER if blockers else HISTORICAL_LOW_SCORE
        recommendation_basis = CURRENT_BLOCKER if blockers else HISTORICAL_SCORE

    current_active_blockers = list(dict.fromkeys(blockers))
    lifecycle_active_blockers = [
        state.blocker_code
        for state in lifecycle
        if state.status == "ACTIVE" and state.can_block_entries
    ]
    current_active_blockers = list(dict.fromkeys(current_active_blockers + lifecycle_active_blockers))
    disabled_due_to_current_blocker = bool(role == DISABLED and current_blocked)
    disabled_due_to_low_score_only = bool(role == DISABLED and reason == "LOW_PROVIDER_SCORE" and not current_blocked)
    usable_as_backup_now = bool(
        not disabled_due_to_current_blocker
        and operational_availability in {OPERATIONAL_READY, OPERATIONAL_RECOVERED}
        and (current_ready or recovery_observed or role in {PRIMARY, BACKUP})
    )
    usable_for_router_now = bool(
        usable_as_backup_now
        and (
            role in {PRIMARY, BACKUP}
            or current_readiness_status in {CURRENT_PREFLIGHT_READY, RECOVERY_OBSERVED}
        )
    )

    return ProviderIntelligenceScore(
        provider_name=provider,
        data_type=data_type,
        rolling_sessions=rolling_sessions,
        success_rate=_round(success_rate),
        freshness_rate=_round(freshness_rate),
        missing_rate=_round(missing_rate),
        stale_rate=_round(stale_rate),
        error_rate=_round(error_rate),
        latency_score=_round(latency_score),
        monitor_safety_score=_round(monitor_safety_score),
        final_score=_round(final_score),
        confidence=_round(confidence),
        recommended_role=role,
        recommended_action=action,
        reason=reason,
        blockers=list(dict.fromkeys(blockers)),
        warnings=list(dict.fromkeys(warnings)),
        historical_incidents=list(dict.fromkeys(historical_incidents)),
        recovered_blockers=list(dict.fromkeys(recovered_blockers)),
        latest_success_at=_iso(latest_success_at) if latest_success_at else None,
        latest_incident_at=_iso(latest_incident_at) if latest_incident_at else None,
        observation_count=total,
        session_count=len(sessions),
        enough_evidence=enough_evidence,
        operational_availability=operational_availability,
        long_term_score=_round(long_term_score),
        current_readiness_status=current_readiness_status,
        current_active_blockers=current_active_blockers,
        historical_blockers=list(dict.fromkeys(historical_incidents)),
        low_score_is_historical_only=low_score_is_historical_only,
        disabled_due_to_current_blocker=disabled_due_to_current_blocker,
        disabled_due_to_low_score_only=disabled_due_to_low_score_only,
        usable_as_backup_now=usable_as_backup_now,
        usable_for_router_now=usable_for_router_now,
        recommendation_basis=recommendation_basis,
        latest_current_success_at=_iso(latest_current_success_at) if latest_current_success_at else None,
        blocker_lifecycle=lifecycle_to_dicts(lifecycle),
    )


def build_provider_scores(
    observations: list[ProviderObservation],
    *,
    rolling_sessions: int = 5,
    min_observations: int = 20,
    min_sessions: int = 2,
    provider_names: list[str] | None = None,
) -> list[ProviderIntelligenceScore]:
    recent_dates = _recent_session_dates(observations, rolling_sessions)
    recent = [obs for obs in observations if not recent_dates or obs.session_date in recent_dates]
    providers = sorted({_provider(obs.provider_name) for obs in recent} | {_provider(p) for p in provider_names or []})
    scores: list[ProviderIntelligenceScore] = []
    for provider in providers:
        for data_type in DATA_TYPES:
            rows = [obs for obs in recent if obs.provider_name == provider and obs.data_type == data_type]
            scores.append(
                _score_provider_data_type(
                    provider,
                    data_type,
                    rows,
                    rolling_sessions=rolling_sessions,
                    min_observations=min_observations,
                    min_sessions=min_sessions,
                )
            )
    return scores


def _score_lookup(scores: list[ProviderIntelligenceScore]) -> dict[tuple[str, str], ProviderIntelligenceScore]:
    return {(score.data_type, score.provider_name): score for score in scores}


def _default_primary(provider_names: list[str]) -> str | None:
    names = [_provider(name) for name in provider_names if _provider(name) != "unknown"]
    return names[0] if names else None


def _default_backup(provider_names: list[str], primary: str | None) -> str | None:
    for name in [_provider(n) for n in provider_names]:
        if name and name != primary and name != "unknown":
            return name
    return None


def decide_provider_selection(
    scores: list[ProviderIntelligenceScore],
    data_type: str,
    *,
    provider_names: list[str] | None = None,
    configured_primary: str | None = None,
    configured_backup: str | None = None,
    promotion_sessions: int = 5,
) -> ProviderSelectionDecision:
    data_type = _upper(data_type, LTP)
    names = [_provider(name) for name in (provider_names or []) if _provider(name) != "unknown"]
    if not names:
        names = sorted({_provider(score.provider_name) for score in scores if score.provider_name != "unknown"})
    primary = _provider(configured_primary) if configured_primary else _default_primary(names)
    backup = _provider(configured_backup) if configured_backup else _default_backup(names, primary)
    lookup = _score_lookup(scores)
    primary_score = lookup.get((data_type, primary or ""))
    backup_score = lookup.get((data_type, backup or ""))
    relevant = [lookup.get((data_type, name)) for name in names]
    relevant = [score for score in relevant if score is not None]
    external = [
        f"{score.provider_name}:{blocker}"
        for score in relevant
        for blocker in score.current_active_blockers
        if blocker.startswith("PROVIDER_")
    ]
    current_active = [
        f"{score.provider_name}:{blocker}"
        for score in relevant
        for blocker in score.current_active_blockers
    ]
    usable_scores = [score for score in relevant if score.usable_for_router_now]
    enough_any = any(score.enough_evidence for score in relevant)

    def _blocked_action() -> str:
        if any("zerodha:PROVIDER_AUTH_ERROR" == item for item in external):
            return "RUN_NSE_ZERODHA_AUTH"
        if any("PROVIDER_AUTH_ERROR" in item or "PROVIDER_ENTITLEMENT_ERROR" in item for item in external):
            return "FIX_PROVIDER_AUTH_OR_ENTITLEMENT"
        if any("PROVIDER_RATE_LIMITED" in item for item in external):
            return "WAIT_PROVIDER_COOLDOWN_OR_USE_BACKUP"
        return DATA_PROVIDER_UNAVAILABLE

    def _best_usable() -> ProviderIntelligenceScore | None:
        if primary_score and primary_score.usable_for_router_now:
            return primary_score
        if backup_score and backup_score.usable_for_router_now:
            return backup_score
        if usable_scores:
            return sorted(usable_scores, key=lambda score: (score.recommended_role != PRIMARY, -score.final_score))[0]
        return None

    if not relevant:
        return ProviderSelectionDecision(
            data_type=data_type,
            primary_provider=primary,
            backup_provider=backup,
            selected_provider=primary,
            next_action="COLLECT_MORE_PROVIDER_EVIDENCE",
            recommendation_basis=INSUFFICIENT_EVIDENCE,
        )

    best_usable = _best_usable()
    if best_usable and not (primary_score and primary_score.usable_for_router_now and primary_score.recommended_role == PRIMARY):
        primary_degraded = bool(primary_score and not primary_score.usable_for_router_now)
        next_action = (
            "HISTORICAL_SCORE_LOW_BUT_CURRENT_READY"
            if best_usable.low_score_is_historical_only
            else "BACKUP_READY_OBSERVE"
            if best_usable.recommended_role == OBSERVE_ONLY
            else "USE_BACKUP_PROVIDER"
            if best_usable.provider_name != primary
            else "USE_CURRENT_READY_PROVIDER"
        )
        return ProviderSelectionDecision(
            data_type=data_type,
            primary_provider=primary,
            backup_provider=backup,
            selected_provider=best_usable.provider_name,
            failover_allowed=bool(best_usable.provider_name != primary),
            failover_reason=f"{primary}: {primary_score.reason if primary_score else 'NOT_READY'}" if best_usable.provider_name != primary else None,
            demotion_reason=primary_score.reason if primary_degraded and primary_score else None,
            promotion_reason=f"{best_usable.provider_name}: {best_usable.reason}" if best_usable.provider_name != primary else None,
            confidence=best_usable.confidence,
            enough_evidence=best_usable.enough_evidence,
            external_blockers=external,
            next_action=next_action,
            current_active_blockers=current_active,
            recommendation_basis=best_usable.recommendation_basis,
            operational_availability=best_usable.operational_availability,
            available_provider_count=len(usable_scores),
        )

    if not enough_any:
        return ProviderSelectionDecision(
            data_type=data_type,
            primary_provider=primary,
            backup_provider=backup,
            selected_provider=primary,
            confidence=max((score.confidence for score in relevant), default=0.0),
            enough_evidence=False,
            external_blockers=external,
            next_action=_blocked_action() if current_active and not usable_scores else "COLLECT_MORE_PROVIDER_EVIDENCE",
            safety_blockers=[DATA_PROVIDER_UNAVAILABLE] if current_active and not usable_scores else [],
            current_active_blockers=current_active,
            recommendation_basis=CURRENT_BLOCKER if current_active else INSUFFICIENT_EVIDENCE,
            operational_availability=OPERATIONAL_BLOCKED if current_active else OPERATIONAL_UNKNOWN,
            available_provider_count=len(usable_scores),
        )

    primary_degraded = bool(primary_score and primary_score.recommended_role in {DISABLED, BACKUP})
    backup_healthy = bool(backup_score and backup_score.usable_for_router_now and backup_score.recommended_role == PRIMARY)
    if primary_degraded and backup_healthy:
        return ProviderSelectionDecision(
            data_type=data_type,
            primary_provider=primary,
            backup_provider=backup,
            selected_provider=backup,
            failover_allowed=True,
            failover_reason=f"{primary}: {primary_score.reason if primary_score else 'DEGRADED'}",
            demotion_reason=primary_score.reason if primary_score else "PRIMARY_DEGRADED",
            promotion_reason=f"{backup}: {backup_score.reason}",
            confidence=min(primary_score.confidence if primary_score else 0.0, backup_score.confidence),
            enough_evidence=True,
            external_blockers=external,
            next_action="USE_BACKUP_PROVIDER",
            current_active_blockers=current_active,
            recommendation_basis=backup_score.recommendation_basis,
            operational_availability=backup_score.operational_availability,
            available_provider_count=len(usable_scores),
        )

    healthy_scores = [score for score in relevant if score.usable_for_router_now and score.recommended_role == PRIMARY]
    if not healthy_scores:
        next_action = _blocked_action() if current_active else "COLLECT_MORE_PROVIDER_EVIDENCE"
        return ProviderSelectionDecision(
            data_type=data_type,
            primary_provider=primary,
            backup_provider=backup,
            selected_provider=primary,
            confidence=max((score.confidence for score in relevant), default=0.0),
            enough_evidence=True,
            external_blockers=external,
            safety_blockers=[DATA_PROVIDER_UNAVAILABLE] if current_active else [],
            next_action=next_action,
            current_active_blockers=current_active,
            recommendation_basis=CURRENT_BLOCKER if current_active else HISTORICAL_SCORE,
            operational_availability=OPERATIONAL_BLOCKED if current_active else OPERATIONAL_UNKNOWN,
            available_provider_count=len(usable_scores),
        )

    selected = primary
    best = sorted(healthy_scores, key=lambda score: score.final_score, reverse=True)[0]
    promotion_reason = None
    if best.provider_name != primary and best.session_count >= promotion_sessions and best.final_score > (primary_score.final_score if primary_score else 0.0) + 0.08:
        selected = best.provider_name
        promotion_reason = f"{best.provider_name}: better_score_for_{best.session_count}_sessions"
    return ProviderSelectionDecision(
        data_type=data_type,
        primary_provider=primary,
        backup_provider=backup,
        selected_provider=selected,
        failover_allowed=False,
        promotion_reason=promotion_reason,
        confidence=primary_score.confidence if primary_score else best.confidence,
        enough_evidence=True,
        external_blockers=external,
        next_action="KEEP_CONFIGURED_PRIMARY" if selected == primary else "RECOMMEND_PROVIDER_PROMOTION",
        current_active_blockers=current_active,
        recommendation_basis=best.recommendation_basis,
        operational_availability=best.operational_availability,
        available_provider_count=len(usable_scores),
    )


def build_provider_intelligence_report(
    *,
    history: dict[str, Any] | None = None,
    observations: list[ProviderObservation] | None = None,
    provider_names: list[str] | None = None,
    configured_primary_by_data_type: dict[str, str] | None = None,
    configured_backup_by_data_type: dict[str, str] | None = None,
    rolling_sessions: int = 5,
    min_observations: int = 20,
    min_sessions: int = 2,
) -> ProviderIntelligenceReport:
    history = history if history is not None else read_provider_intelligence_history()
    rows = observations_from_history(history)
    if observations:
        rows.extend(observations)
    providers = sorted({_provider(obs.provider_name) for obs in rows} | {_provider(p) for p in provider_names or []})
    providers = [provider for provider in providers if provider and provider != "unknown"]
    scores = build_provider_scores(
        rows,
        rolling_sessions=rolling_sessions,
        min_observations=min_observations,
        min_sessions=min_sessions,
        provider_names=providers,
    )
    configured_primary_by_data_type = configured_primary_by_data_type or {}
    configured_backup_by_data_type = configured_backup_by_data_type or {}
    decisions: list[ProviderSelectionDecision] = []
    for data_type in DATA_TYPES:
        decisions.append(
            decide_provider_selection(
                scores,
                data_type,
                provider_names=providers,
                configured_primary=configured_primary_by_data_type.get(data_type),
                configured_backup=configured_backup_by_data_type.get(data_type),
            )
        )
    selected_primary = {decision.data_type: decision.selected_provider or "" for decision in decisions}
    selected_backup = {decision.data_type: decision.backup_provider or "" for decision in decisions}
    current_active_incidents = sorted({
        f"{score.provider_name}:{blocker}"
        for score in scores
        for blocker in score.current_active_blockers
    })
    current_active_blockers = sorted({
        blocker
        for score in scores
        for blocker in score.current_active_blockers
    })
    degraded = sorted({
        score.provider_name
        for score in scores
        if score.current_active_blockers
        or score.operational_availability in {OPERATIONAL_BLOCKED, OPERATIONAL_DEGRADED}
    })
    external = sorted({
        f"{score.provider_name}:{blocker}"
        for score in scores
        for blocker in score.current_active_blockers
        if blocker.startswith("PROVIDER_")
    })
    historical_incidents = sorted({
        f"{score.provider_name}:{incident}"
        for score in scores
        for incident in score.historical_incidents
    })
    recovered = sorted({
        f"{score.provider_name}:{incident}"
        for score in scores
        for incident in score.recovered_blockers
    })
    actions = list(dict.fromkeys(decision.next_action for decision in decisions if decision.next_action))
    enough_any = any(decision.enough_evidence for decision in decisions)
    recovered_any = bool(recovered) or any(score.operational_availability == OPERATIONAL_RECOVERED for score in scores)
    operational_by_provider: dict[str, dict[str, str]] = {}
    long_term_by_provider: dict[str, dict[str, float]] = {}
    for score in scores:
        operational_by_provider.setdefault(score.provider_name, {})[score.data_type] = score.operational_availability
        long_term_by_provider.setdefault(score.provider_name, {})[score.data_type] = score.long_term_score
    status = PROVIDER_INTELLIGENCE_OK if enough_any and not external else PROVIDER_INTELLIGENCE_OBSERVE
    if current_active_incidents or any(decision.safety_blockers for decision in decisions):
        status = PROVIDER_INTELLIGENCE_DEGRADED
    elif recovered_any:
        status = PROVIDER_INTELLIGENCE_RECOVERED
    warnings = []
    if not enough_any:
        warnings.append("INSUFFICIENT_PROVIDER_INTELLIGENCE_EVIDENCE")
    if history.get("warnings"):
        warnings.extend(str(item) for item in history.get("warnings") or [])
    report = ProviderIntelligenceReport(
        generated_at=_iso(None),
        trading_date=_session_date(),
        providers=providers,
        selected_primary_by_data_type=selected_primary,
        selected_backup_by_data_type=selected_backup,
        provider_scores=[asdict(score) for score in scores],
        degraded_providers=degraded,
        external_blockers=external,
        active_external_blockers=external,
        historical_incidents=historical_incidents,
        recovered_providers=recovered,
        recommended_operator_actions=actions or ["COLLECT_MORE_PROVIDER_EVIDENCE"],
        router_policy_update={
            "advisory_only": True,
            "provider_order_changes_allowed": any(decision.failover_allowed for decision in decisions),
            "selected_provider_by_data_type": selected_primary,
        },
        advisory_only=True,
        warnings=list(dict.fromkeys(warnings)),
        selection_decisions=[asdict(decision) for decision in decisions],
        provider_intelligence_status=status,
        current_active_incidents=current_active_incidents,
        current_active_blockers=current_active_blockers,
        operational_availability_by_provider=operational_by_provider,
        long_term_score_by_provider=long_term_by_provider,
        recommendation_basis=next((decision.recommendation_basis for decision in decisions if decision.recommendation_basis), INSUFFICIENT_EVIDENCE),
    )
    report.invariant_warnings = validate_provider_intelligence_invariants(report)
    return report


def report_to_dict(report: ProviderIntelligenceReport) -> dict[str, Any]:
    return asdict(report)


def provider_intelligence_summary(report: ProviderIntelligenceReport | dict[str, Any]) -> dict[str, Any]:
    raw = report_to_dict(report) if isinstance(report, ProviderIntelligenceReport) else report
    decisions = raw.get("selection_decisions") if isinstance(raw.get("selection_decisions"), list) else []
    by_type = {
        str(row.get("data_type")): row
        for row in decisions
        if isinstance(row, dict) and row.get("data_type")
    }
    scores = raw.get("provider_scores") if isinstance(raw.get("provider_scores"), list) else []
    active_incidents = raw.get("current_active_incidents") or []
    operational_values = [
        str(score.get("operational_availability"))
        for score in scores
        if isinstance(score, dict) and score.get("operational_availability")
    ]
    if any(value == OPERATIONAL_BLOCKED for value in operational_values):
        operational_availability = OPERATIONAL_BLOCKED
    elif any(value == OPERATIONAL_DEGRADED for value in operational_values):
        operational_availability = OPERATIONAL_DEGRADED
    elif any(value == OPERATIONAL_RECOVERED for value in operational_values):
        operational_availability = OPERATIONAL_RECOVERED
    elif any(value == OPERATIONAL_READY for value in operational_values):
        operational_availability = OPERATIONAL_READY
    else:
        operational_availability = OPERATIONAL_UNKNOWN
    low_score_historical_only = any(
        bool(score.get("low_score_is_historical_only"))
        for score in scores
        if isinstance(score, dict)
    )
    blocker_lifecycle = [
        row
        for score in scores
        if isinstance(score, dict)
        for row in (score.get("blocker_lifecycle") or [])
        if isinstance(row, dict)
    ]
    usable_as_backup_now = any(
        bool(score.get("usable_as_backup_now"))
        for score in scores
        if isinstance(score, dict)
    )
    usable_for_router_now = any(
        bool(score.get("usable_for_router_now"))
        for score in scores
        if isinstance(score, dict)
    )
    return {
        "provider_intelligence_status": raw.get("provider_intelligence_status", PROVIDER_INTELLIGENCE_OBSERVE),
        "advisory_only": True,
        "selected_ltp_provider": (by_type.get(LTP) or {}).get("selected_provider"),
        "selected_candle_provider": (by_type.get(CANDLE) or {}).get("selected_provider"),
        "selected_monitor_provider": (by_type.get(MONITOR) or by_type.get(WEBSOCKET) or {}).get("selected_provider"),
        "selected_final30_provider": (by_type.get(FINAL30) or {}).get("selected_provider"),
        "backup_provider_available": any((row.get("backup_provider") for row in decisions if isinstance(row, dict))),
        "backup_provider_used": any(bool(row.get("failover_allowed")) for row in decisions if isinstance(row, dict)),
        "provider_degraded_reason": ", ".join(raw.get("active_external_blockers") or []) or None,
        "current_active_incidents": active_incidents,
        "current_active_blockers": raw.get("current_active_blockers", []),
        "blocker_lifecycle": blocker_lifecycle,
        "blocker_lifecycle_statuses": sorted({str(row.get("status")) for row in blocker_lifecycle if row.get("status")}),
        "historical_incidents": raw.get("historical_incidents", []),
        "recovered_providers": raw.get("recovered_providers", []),
        "enough_evidence": any(bool(row.get("enough_evidence")) for row in decisions if isinstance(row, dict)),
        "recommended_operator_action": (raw.get("recommended_operator_actions") or ["COLLECT_MORE_PROVIDER_EVIDENCE"])[0],
        "recommendation_basis": raw.get("recommendation_basis", INSUFFICIENT_EVIDENCE),
        "operational_availability": operational_availability,
        "operational_availability_by_provider": raw.get("operational_availability_by_provider", {}),
        "long_term_score_by_provider": raw.get("long_term_score_by_provider", {}),
        "low_score_is_historical_only": low_score_historical_only,
        "usable_as_backup_now": usable_as_backup_now,
        "usable_for_router_now": usable_for_router_now,
        "selected_primary_by_data_type": raw.get("selected_primary_by_data_type", {}),
        "external_blockers": raw.get("external_blockers", []),
        "active_external_blockers": raw.get("active_external_blockers", []),
        "invariant_warnings": raw.get("invariant_warnings", []),
        "warnings": raw.get("warnings", []),
    }


def validate_provider_intelligence_invariants(report: ProviderIntelligenceReport | dict[str, Any]) -> list[str]:
    raw = report_to_dict(report) if isinstance(report, ProviderIntelligenceReport) else report
    if not isinstance(raw, dict):
        return ["INVALID_PROVIDER_INTELLIGENCE_REPORT"]
    warnings: list[str] = []
    summary = provider_intelligence_summary(raw)
    active_incidents = summary.get("current_active_incidents") or []
    degraded_reason = summary.get("provider_degraded_reason")
    recommended_action = summary.get("recommended_operator_action")
    if not active_incidents and not degraded_reason and recommended_action == DATA_PROVIDER_UNAVAILABLE:
        warnings.append("INVARIANT_EMPTY_ACTIVE_INCIDENTS_WITH_DATA_PROVIDER_UNAVAILABLE")

    scores = raw.get("provider_scores") if isinstance(raw.get("provider_scores"), list) else []
    for score in scores:
        if not isinstance(score, dict):
            continue
        current_ready = score.get("current_readiness_status") == CURRENT_PREFLIGHT_READY
        recovered_or_ready = score.get("operational_availability") in {OPERATIONAL_READY, OPERATIONAL_RECOVERED}
        disabled_low_only = bool(score.get("disabled_due_to_low_score_only")) or (
            score.get("recommended_role") == DISABLED and score.get("reason") == "LOW_PROVIDER_SCORE"
        )
        if (current_ready or recovered_or_ready) and disabled_low_only:
            warnings.append(
                "INVARIANT_CURRENT_READY_DISABLED_BY_LOW_PROVIDER_SCORE:"
                f"{score.get('provider_name')}:{score.get('data_type')}"
            )
        recovered = set(score.get("recovered_blockers") or [])
        active = set(score.get("current_active_blockers") or score.get("blockers") or [])
        if "PROVIDER_AUTH_ERROR" in recovered and "PROVIDER_AUTH_ERROR" in active:
            warnings.append(
                "INVARIANT_RECOVERED_AUTH_STILL_ACTIVE:"
                f"{score.get('provider_name')}:{score.get('data_type')}"
            )

    backup_available = bool(summary.get("backup_provider_available"))
    if backup_available and recommended_action == DATA_PROVIDER_UNAVAILABLE and not active_incidents:
        warnings.append("INVARIANT_BACKUP_AVAILABLE_UNAVAILABLE_WITHOUT_ACTIVE_BLOCKER")
    return list(dict.fromkeys(warnings))


def provider_intelligence_summary_from_storage(
    *,
    provider_names: list[str] | None = None,
    configured_primary_by_data_type: dict[str, str] | None = None,
    configured_backup_by_data_type: dict[str, str] | None = None,
    rolling_sessions: int = 5,
    min_observations: int = 20,
    min_sessions: int = 2,
) -> dict[str, Any]:
    report = build_provider_intelligence_report(
        provider_names=provider_names,
        configured_primary_by_data_type=configured_primary_by_data_type,
        configured_backup_by_data_type=configured_backup_by_data_type,
        rolling_sessions=rolling_sessions,
        min_observations=min_observations,
        min_sessions=min_sessions,
    )
    return provider_intelligence_summary(report)


def record_zerodha_preflight_recovery(
    report: dict[str, Any],
    *,
    keep_sessions: int = 30,
) -> dict[str, Any] | None:
    if not isinstance(report, dict):
        return None
    provider = "zerodha"
    symbol = str(report.get("sample_symbol") or "").upper().strip()
    profile_status = str(report.get("token_profile_status") or report.get("profile_check_status") or "").upper()
    status = str(report.get("status") or "").upper()
    ltp_ok = str(report.get("ltp_check_status") or report.get("ltp_status") or "").upper() == "OK"
    candle_ok = str(report.get("candle_check_status") or report.get("candle_status") or "").upper() == "OK"
    trade_event_evidence_ready = report.get("trade_event_evidence_ready") is True
    observations: list[ProviderObservation] = []
    if status == "ZERODHA_BACKUP_READY" and profile_status == "ZERODHA_PROFILE_OK" and ltp_ok and candle_ok:
        observations.extend([
            build_observation(
                provider_name=provider,
                data_type=FINAL30,
                symbol=symbol,
                success=True,
                fresh=True,
                error_class="ZERODHA_PROFILE_OK",
            ),
            build_observation(
                provider_name=provider,
                data_type=LTP,
                symbol=symbol,
                success=trade_event_evidence_ready,
                fresh=trade_event_evidence_ready,
                error_code=None if trade_event_evidence_ready else "LTP_EVENT_TIMESTAMP_AMBIGUOUS",
            ),
            build_observation(provider_name=provider, data_type=CANDLE, symbol=symbol, success=True, fresh=True),
        ])
    elif status in {"ZERODHA_AUTH_REQUIRED", "ZERODHA_AUTH_EXPIRED"} or profile_status in {"ZERODHA_AUTH_REQUIRED", "ZERODHA_REQUEST_TOKEN_INVALID", "ZERODHA_LOGIN_SESSION_EXPIRED"}:
        error_code = profile_status if profile_status and profile_status != "-" else status
        observations.extend([
            build_observation(
                provider_name=provider,
                data_type=LTP,
                symbol=symbol,
                success=False,
                fresh=False,
                missing=True,
                error_code=error_code,
            ),
            build_observation(
                provider_name=provider,
                data_type=CANDLE,
                symbol=symbol,
                success=False,
                fresh=False,
                missing=True,
                error_code=error_code,
            ),
        ])
    if not observations:
        return None
    return record_provider_observations(observations, keep_sessions=keep_sessions)


def record_zerodha_auth_required(
    *,
    symbol: str = "INFY",
    error_code: str = "ZERODHA_AUTH_REQUIRED",
    keep_sessions: int = 30,
) -> dict[str, Any]:
    observations = [
        build_observation(
            provider_name="zerodha",
            data_type=LTP,
            symbol=symbol,
            success=False,
            fresh=False,
            missing=True,
            error_code=error_code,
        ),
        build_observation(
            provider_name="zerodha",
            data_type=CANDLE,
            symbol=symbol,
            success=False,
            fresh=False,
            missing=True,
            error_code=error_code,
        ),
    ]
    return record_provider_observations(observations, keep_sessions=keep_sessions)


def build_observation(
    *,
    provider_name: str,
    data_type: str,
    symbol: str = "",
    success: bool = False,
    latency_ms: float | None = None,
    fresh: bool = False,
    stale: bool = False,
    missing: bool = False,
    error_code: str | None = None,
    error_class: str | None = None,
    used_as_selected_source: bool = False,
    backup_used: bool = False,
    disagreement_bps: float | None = None,
    monitor_stale_event: bool = False,
    final30_repair_event: bool = False,
    timestamp: datetime | None = None,
) -> ProviderObservation:
    ts = timestamp or _utc_now()
    flags = _classify_error(error_code, error_class)
    return ProviderObservation(
        provider_name=provider_name,
        data_type=data_type,
        symbol=symbol,
        timestamp=_iso(ts),
        success=bool(success),
        latency_ms=latency_ms,
        fresh=bool(fresh),
        stale=bool(stale),
        missing=bool(missing),
        error_code=error_code,
        error_class=error_class,
        used_as_selected_source=bool(used_as_selected_source),
        backup_used=bool(backup_used),
        disagreement_bps=disagreement_bps,
        monitor_stale_event=bool(monitor_stale_event),
        final30_repair_event=bool(final30_repair_event),
        session_date=_session_date(ts),
        **flags,
    )
