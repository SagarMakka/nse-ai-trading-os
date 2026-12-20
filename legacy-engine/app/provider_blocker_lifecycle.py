from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from typing import Any

ACTIVE = "ACTIVE"
RECOVERED = "RECOVERED"
HISTORICAL = "HISTORICAL"
EXPIRED = "EXPIRED"
DIAGNOSTIC_ONLY = "DIAGNOSTIC_ONLY"

PROVIDER_AUTH_ERROR = "PROVIDER_AUTH_ERROR"
PROVIDER_RATE_LIMITED = "PROVIDER_RATE_LIMITED"
PROVIDER_ENTITLEMENT_ERROR = "PROVIDER_ENTITLEMENT_ERROR"
PROVIDER_MAPPING_ERRORS = "PROVIDER_MAPPING_ERRORS"
PROVIDER_NETWORK_ERRORS = "PROVIDER_NETWORK_ERRORS"
PROVIDER_NOT_READY = "PROVIDER_NOT_READY"
PROVIDER_GLOBAL_DOWN = "PROVIDER_GLOBAL_DOWN"

DEFAULT_TTL_SECONDS = 30 * 60
AUTH_TTL_SECONDS = 24 * 60 * 60
RATE_LIMIT_TTL_SECONDS = 15 * 60
MAPPING_TTL_SECONDS = 6 * 60 * 60


@dataclass(frozen=True)
class BlockerState:
    provider: str
    data_type: str
    blocker_code: str
    status: str
    first_seen_at: str | None = None
    last_seen_at: str | None = None
    trading_date: str | None = None
    evidence_source: str = "provider_intelligence_history"
    recovery_evidence: str | None = None
    ttl_seconds: int = DEFAULT_TTL_SECONDS
    can_block_entries: bool = False
    can_block_exit_monitor: bool = False
    can_demote_provider: bool = False
    can_disable_provider: bool = False
    stale_reason: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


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


def _iso(ts: datetime | None) -> str | None:
    return ts.astimezone(timezone.utc).isoformat() if ts else None


def _code_from_observation(row: Any) -> str | None:
    if not isinstance(row, dict):
        return None
    text = f"{row.get('error_code') or ''} {row.get('error_class') or ''}".upper()
    if row.get("auth_error") or any(term in text for term in ("AUTH", "UNAUTHORIZED", "TOKEN", "FORBIDDEN")):
        return PROVIDER_AUTH_ERROR
    if row.get("entitlement_error") or any(term in text for term in ("ENTITLEMENT", "SUBSCRIPTION", "PERMISSION")):
        return PROVIDER_ENTITLEMENT_ERROR
    if row.get("rate_limited") or any(term in text for term in ("RATE", "THROTTLE", "LIMIT", "429", "COOLDOWN")):
        return PROVIDER_RATE_LIMITED
    if row.get("mapping_error") or any(term in text for term in ("MAPPING", "SECURITY_ID", "INSTRUMENT")):
        return PROVIDER_MAPPING_ERRORS
    if row.get("network_error") or any(term in text for term in ("NETWORK", "TIMEOUT", "DNS", "CONNECTION")):
        return PROVIDER_NETWORK_ERRORS
    if row.get("missing") or row.get("stale") or (row.get("success") is False and not row.get("fresh")):
        return PROVIDER_NOT_READY
    return None


def ttl_for_blocker(blocker_code: str) -> int:
    if blocker_code in {PROVIDER_AUTH_ERROR, PROVIDER_ENTITLEMENT_ERROR}:
        return AUTH_TTL_SECONDS
    if blocker_code == PROVIDER_RATE_LIMITED:
        return RATE_LIMIT_TTL_SECONDS
    if blocker_code == PROVIDER_MAPPING_ERRORS:
        return MAPPING_TTL_SECONDS
    return DEFAULT_TTL_SECONDS


def classify_blocker_lifecycle(
    *,
    provider: str,
    data_type: str,
    blocker_code: str,
    first_seen_at: datetime | None,
    last_seen_at: datetime | None,
    latest_success_at: datetime | None,
    trading_date: str | None = None,
    now: datetime | None = None,
    evidence_source: str = "provider_intelligence_history",
    ttl_seconds: int | None = None,
    symbol_specific: bool = False,
) -> BlockerState:
    now_dt = now or datetime.now(timezone.utc)
    ttl = int(ttl_seconds if ttl_seconds is not None else ttl_for_blocker(blocker_code))
    recovered = bool(latest_success_at and last_seen_at and latest_success_at >= last_seen_at)
    expired = bool(last_seen_at and (now_dt - last_seen_at).total_seconds() > ttl)
    if symbol_specific:
        status = DIAGNOSTIC_ONLY if not recovered else RECOVERED
    elif recovered:
        status = RECOVERED
    elif expired:
        status = EXPIRED
    elif last_seen_at is not None:
        status = ACTIVE
    else:
        status = HISTORICAL

    hard = blocker_code in {PROVIDER_AUTH_ERROR, PROVIDER_ENTITLEMENT_ERROR, PROVIDER_RATE_LIMITED, PROVIDER_GLOBAL_DOWN}
    can_block_entries = bool(status == ACTIVE and hard)
    return BlockerState(
        provider=str(provider or "unknown").lower(),
        data_type=str(data_type or "UNKNOWN").upper(),
        blocker_code=blocker_code,
        status=status,
        first_seen_at=_iso(first_seen_at),
        last_seen_at=_iso(last_seen_at),
        trading_date=trading_date,
        evidence_source=evidence_source,
        recovery_evidence=_iso(latest_success_at) if recovered else None,
        ttl_seconds=ttl,
        can_block_entries=can_block_entries,
        can_block_exit_monitor=bool(status == ACTIVE and blocker_code in {PROVIDER_AUTH_ERROR, PROVIDER_RATE_LIMITED, PROVIDER_GLOBAL_DOWN}),
        can_demote_provider=bool(status == ACTIVE and hard),
        can_disable_provider=bool(status == ACTIVE and blocker_code in {PROVIDER_AUTH_ERROR, PROVIDER_ENTITLEMENT_ERROR}),
        stale_reason=None if status == ACTIVE else f"{blocker_code}_{status}",
    )


def lifecycle_from_observations(
    observations: list[dict[str, Any]],
    *,
    provider: str,
    data_type: str,
    now: datetime | None = None,
) -> list[BlockerState]:
    provider_key = str(provider or "").lower()
    data_type_key = str(data_type or "").upper()
    relevant = [
        row for row in observations
        if isinstance(row, dict)
        and str(row.get("provider_name") or "").lower() == provider_key
        and str(row.get("data_type") or "").upper() == data_type_key
    ]
    latest_success = max(
        (_parse_ts(row.get("timestamp")) for row in relevant if row.get("success") and row.get("fresh") and not row.get("external_blocker")),
        default=None,
    )
    by_code: dict[str, list[dict[str, Any]]] = {}
    for row in relevant:
        code = _code_from_observation(row)
        if code:
            by_code.setdefault(code, []).append(row)
    out: list[BlockerState] = []
    for code, rows in sorted(by_code.items()):
        timestamps = [_parse_ts(row.get("timestamp")) for row in rows]
        timestamps = [ts for ts in timestamps if ts is not None]
        first_seen = min(timestamps) if timestamps else None
        last_seen = max(timestamps) if timestamps else None
        latest_row = max(rows, key=lambda row: _parse_ts(row.get("timestamp")) or datetime.min.replace(tzinfo=timezone.utc))
        symbol_specific = bool(code == PROVIDER_MAPPING_ERRORS and latest_row.get("symbol"))
        out.append(
            classify_blocker_lifecycle(
                provider=provider_key,
                data_type=data_type_key,
                blocker_code=code,
                first_seen_at=first_seen,
                last_seen_at=last_seen,
                latest_success_at=latest_success,
                trading_date=str(latest_row.get("session_date") or "") or None,
                now=now,
                symbol_specific=symbol_specific,
            )
        )
    return out


def lifecycle_to_dicts(states: list[BlockerState]) -> list[dict[str, Any]]:
    return [state.to_dict() for state in states]
