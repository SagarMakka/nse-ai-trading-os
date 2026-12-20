from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")

LIVE = "LIVE"
CURRENT_SNAPSHOT = "CURRENT_SNAPSHOT"
SNAPSHOT_ONLY = "SNAPSHOT_ONLY"
HISTORICAL = "HISTORICAL"
STALE = "STALE"
UNKNOWN = "UNKNOWN"

CURRENT = "CURRENT"
STALE_SAME_DAY = "STALE_SAME_DAY"
PREVIOUS_SESSION = "PREVIOUS_SESSION"
FUTURE_DATED = "FUTURE_DATED"
UNKNOWN_DATE = "UNKNOWN_DATE"
INVALID = "INVALID"

CURRENT_TRADING_DAY_TRUTH = "CURRENT_TRADING_DAY_TRUTH"
CURRENT_SESSION_EVIDENCE = "CURRENT_SESSION_EVIDENCE"
CURRENT_ACTIVE_BLOCKER = "CURRENT_ACTIVE_BLOCKER"
RECOVERED_BLOCKER = "RECOVERED_BLOCKER"
HISTORICAL_DIAGNOSTIC = "HISTORICAL_DIAGNOSTIC"
SNAPSHOT_ONLY_REPORTING = "SNAPSHOT_ONLY_REPORTING"
LIVE_READINESS = "LIVE_READINESS"
STALE_CACHE_DIAGNOSTIC_ONLY = "STALE_CACHE_DIAGNOSTIC_ONLY"
PERSISTENT_LEARNING_MEMORY = "PERSISTENT_LEARNING_MEMORY"
EXPIRED_LEARNING_STATE = "EXPIRED_LEARNING_STATE"


@dataclass(frozen=True)
class StaleStateContract:
    current_trading_date_ist: str
    file_trading_date: str | None = None
    file_updated_at: str | None = None
    file_age_seconds: int | None = None
    source_mode: str = UNKNOWN
    freshness_class: str = UNKNOWN_DATE
    can_block_today: bool = False
    can_greenlight_today: bool = False
    diagnostic_only: bool = True
    stale_reason: str | None = None
    recovery_required: bool = False
    next_safe_action: str = "INSPECT_HISTORICAL_STATE"
    current_vs_historical: str = HISTORICAL_DIAGNOSTIC

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def current_trading_date_ist(now: datetime | None = None) -> str:
    return (now or now_utc()).astimezone(IST).date().isoformat()


def parse_datetime(raw: Any) -> datetime | None:
    if raw in {None, ""}:
        return None
    if isinstance(raw, datetime):
        return raw.astimezone(timezone.utc) if raw.tzinfo else raw.replace(tzinfo=IST).astimezone(timezone.utc)
    if isinstance(raw, (int, float)):
        try:
            value = float(raw)
            if value > 10_000_000_000:
                value /= 1000.0
            return datetime.fromtimestamp(value, tz=timezone.utc)
        except Exception:
            return None
    text = str(raw).strip()
    if not text:
        return None
    if text.isdigit():
        return parse_datetime(float(text))
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=IST)
        return parsed.astimezone(timezone.utc)
    except Exception:
        return None


def age_seconds(ts: datetime | None, *, now: datetime | None = None) -> int | None:
    if ts is None:
        return None
    return max(0, int(((now or now_utc()).astimezone(timezone.utc) - ts.astimezone(timezone.utc)).total_seconds()))


def extract_trading_date(payload: Any) -> str | None:
    if not isinstance(payload, dict):
        return None
    for key in (
        "date",
        "trading_date",
        "session_date",
        "state_trading_date",
        "current_trading_date_ist",
        "final_30_lock_date",
    ):
        raw = payload.get(key)
        if isinstance(raw, str) and len(raw) >= 10 and raw[:4].isdigit():
            return raw[:10]
    for key in ("updated_at", "timestamp", "generated_at", "locked_at", "created_at", "last_updated"):
        ts = parse_datetime(payload.get(key))
        if ts:
            return ts.astimezone(IST).date().isoformat()
    return None


def extract_updated_at(payload: Any, *, path: Path | None = None) -> datetime | None:
    if isinstance(payload, dict):
        for key in ("updated_at", "timestamp", "generated_at", "locked_at", "created_at", "last_updated"):
            ts = parse_datetime(payload.get(key))
            if ts:
                return ts
    if path is not None:
        try:
            if path.exists() and path.is_file():
                return datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc)
        except Exception:
            return None
    return None


def _date_class(file_date: str | None, current_date: str) -> str:
    if not file_date:
        return UNKNOWN_DATE
    if len(file_date) < 10 or not file_date[:4].isdigit():
        return INVALID
    if file_date == current_date:
        return CURRENT
    if file_date > current_date:
        return FUTURE_DATED
    return PREVIOUS_SESSION


def evaluate_state_payload(
    payload: Any,
    *,
    file_name: str = "",
    path: Path | None = None,
    now: datetime | None = None,
    source_mode_hint: str | None = None,
    max_current_age_seconds: int | None = None,
    persistent_risk: bool = False,
    can_block_if_current: bool = True,
    can_greenlight_if_current: bool = True,
    snapshot_only: bool = False,
    next_safe_action_current: str = "EVALUATE_CURRENT_STATE",
    next_safe_action_stale: str = "INSPECT_HISTORICAL_STATE",
) -> StaleStateContract:
    now_dt = now or now_utc()
    current_date = current_trading_date_ist(now_dt)
    file_date = extract_trading_date(payload)
    updated = extract_updated_at(payload, path=path)
    file_age = age_seconds(updated, now=now_dt)
    freshness = _date_class(file_date, current_date)
    if freshness == CURRENT and max_current_age_seconds is not None and file_age is not None and file_age > max_current_age_seconds:
        freshness = STALE_SAME_DAY

    if snapshot_only:
        source_mode = SNAPSHOT_ONLY
    elif freshness == CURRENT:
        source_mode = source_mode_hint or CURRENT_SNAPSHOT
    elif freshness in {PREVIOUS_SESSION, STALE_SAME_DAY}:
        source_mode = STALE
    elif freshness == FUTURE_DATED:
        source_mode = HISTORICAL
    else:
        source_mode = UNKNOWN

    if freshness == CURRENT and not snapshot_only:
        can_block = bool(can_block_if_current)
        can_green = bool(can_greenlight_if_current)
        diagnostic_only = False
        stale_reason = None
        currentness = CURRENT_TRADING_DAY_TRUTH if can_green else CURRENT_SESSION_EVIDENCE
        next_action = next_safe_action_current
    elif freshness == STALE_SAME_DAY:
        can_block = bool(persistent_risk)
        can_green = False
        diagnostic_only = not persistent_risk
        stale_reason = f"STALE_SAME_DAY:{file_name}:age_seconds={file_age}"
        currentness = CURRENT_ACTIVE_BLOCKER if persistent_risk else STALE_CACHE_DIAGNOSTIC_ONLY
        next_action = "RESOLVE_PERSISTENT_RISK" if persistent_risk else next_safe_action_stale
    elif freshness == PREVIOUS_SESSION:
        can_block = bool(persistent_risk)
        can_green = False
        diagnostic_only = not persistent_risk
        stale_reason = f"PREVIOUS_SESSION:{file_name}:{file_date}"
        currentness = CURRENT_ACTIVE_BLOCKER if persistent_risk else HISTORICAL_DIAGNOSTIC
        next_action = "RESOLVE_PERSISTENT_RISK" if persistent_risk else next_safe_action_stale
    elif freshness == FUTURE_DATED:
        can_block = bool(persistent_risk)
        can_green = False
        diagnostic_only = not persistent_risk
        stale_reason = f"FUTURE_DATED:{file_name}:{file_date}"
        currentness = CURRENT_ACTIVE_BLOCKER if persistent_risk else HISTORICAL_DIAGNOSTIC
        next_action = "RESOLVE_PERSISTENT_RISK" if persistent_risk else "INSPECT_CLOCK_OR_FILE_DATE"
    else:
        can_block = bool(persistent_risk)
        can_green = False
        diagnostic_only = not persistent_risk
        stale_reason = f"{freshness}:{file_name}"
        currentness = CURRENT_ACTIVE_BLOCKER if persistent_risk else HISTORICAL_DIAGNOSTIC
        next_action = "RESOLVE_PERSISTENT_RISK" if persistent_risk else next_safe_action_stale

    if snapshot_only:
        can_green = False
        diagnostic_only = True
        currentness = SNAPSHOT_ONLY_REPORTING
        if stale_reason is None:
            stale_reason = "SNAPSHOT_ONLY_REPORTING"

    return StaleStateContract(
        current_trading_date_ist=current_date,
        file_trading_date=file_date,
        file_updated_at=updated.isoformat() if updated else None,
        file_age_seconds=file_age,
        source_mode=source_mode,
        freshness_class=freshness,
        can_block_today=can_block,
        can_greenlight_today=can_green,
        diagnostic_only=diagnostic_only,
        stale_reason=stale_reason,
        recovery_required=bool(can_block and persistent_risk),
        next_safe_action=next_action,
        current_vs_historical=currentness,
    )


def evaluate_state_file(
    file_name: str,
    payload: Any,
    *,
    data_dir: Path | None = None,
    now: datetime | None = None,
    persistent_risk: bool = False,
    max_current_age_seconds: int | None = None,
    snapshot_only: bool = False,
) -> StaleStateContract:
    path = (data_dir / file_name) if data_dir is not None else None
    return evaluate_state_payload(
        payload,
        file_name=file_name,
        path=path,
        now=now,
        persistent_risk=persistent_risk,
        max_current_age_seconds=max_current_age_seconds,
        snapshot_only=snapshot_only,
    )
