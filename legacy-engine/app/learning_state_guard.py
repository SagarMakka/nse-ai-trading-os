from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")

SESSION = "session"
TRADING_DATE = "trading_date"
PERSISTENT = "persistent"

ACTIVE_LEARNING_STATE = "ACTIVE_LEARNING_STATE"
EXPIRED_LEARNING_STATE = "EXPIRED_LEARNING_STATE"
PERSISTENT_LEARNING_MEMORY = "PERSISTENT_LEARNING_MEMORY"
ADVISORY_LEARNING_MEMORY = "ADVISORY_LEARNING_MEMORY"

DEFAULT_SESSION_TTL_SECONDS = 6 * 60 * 60
DEFAULT_TRADING_DATE_TTL_SECONDS = 24 * 60 * 60


@dataclass(frozen=True)
class LearningStateContract:
    symbol: str = ""
    state_type: str = "cooldown"
    scope: str = TRADING_DATE
    status: str = EXPIRED_LEARNING_STATE
    reason: str | None = None
    created_at: str | None = None
    last_seen_at: str | None = None
    expires_at: str | None = None
    age_seconds: int | None = None
    can_block_today: bool = False
    advisory_only: bool = True
    stale_reason: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _parse_dt(raw: Any) -> datetime | None:
    if raw in {None, ""}:
        return None
    if isinstance(raw, datetime):
        return raw.astimezone(timezone.utc) if raw.tzinfo else raw.replace(tzinfo=IST).astimezone(timezone.utc)
    try:
        parsed = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=IST)
        return parsed.astimezone(timezone.utc)
    except Exception:
        return None


def _iso(ts: datetime | None) -> str | None:
    return ts.astimezone(timezone.utc).isoformat() if ts else None


def _today_ist(now: datetime) -> str:
    return now.astimezone(IST).date().isoformat()


def classify_learning_state(row: dict[str, Any], *, now: datetime | None = None, state_type: str = "cooldown") -> LearningStateContract:
    now_dt = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    symbol = str(row.get("symbol") or row.get("strategy") or "").upper().strip()
    scope = str(row.get("scope") or row.get(f"{state_type}_scope") or "").lower().strip()
    if scope not in {SESSION, TRADING_DATE, PERSISTENT}:
        scope = PERSISTENT if row.get("persistent") else TRADING_DATE
    reason = str(row.get("reason") or row.get(f"{state_type}_reason") or row.get("primary_reason") or "") or None
    created = _parse_dt(row.get("created_at") or row.get("date") or row.get("trading_date"))
    last_seen = _parse_dt(row.get("last_seen_at") or row.get("updated_at") or row.get("date") or row.get("trading_date")) or created
    expires = _parse_dt(row.get("expires_at") or row.get(f"{state_type}_expires_at"))
    if expires is None and scope == SESSION and last_seen:
        expires = last_seen + timedelta(seconds=DEFAULT_SESSION_TTL_SECONDS)
    elif expires is None and scope == TRADING_DATE and last_seen:
        expires = last_seen + timedelta(seconds=DEFAULT_TRADING_DATE_TTL_SECONDS)

    age = int((now_dt - last_seen).total_seconds()) if last_seen else None
    same_trading_date = bool(last_seen and last_seen.astimezone(IST).date().isoformat() == _today_ist(now_dt))
    expired = False
    stale_reason = None
    if scope == PERSISTENT:
        status = PERSISTENT_LEARNING_MEMORY
        can_block = bool(row.get("hard_blocking") and row.get("current_evidence"))
        advisory = not can_block
    else:
        if expires and now_dt > expires:
            expired = True
            stale_reason = "LEARNING_STATE_EXPIRED"
        if scope == TRADING_DATE and not same_trading_date:
            expired = True
            stale_reason = "LEARNING_STATE_PREVIOUS_TRADING_DATE"
        status = EXPIRED_LEARNING_STATE if expired else ACTIVE_LEARNING_STATE
        can_block = bool(status == ACTIVE_LEARNING_STATE and row.get("hard_blocking"))
        advisory = not can_block

    return LearningStateContract(
        symbol=symbol,
        state_type=state_type,
        scope=scope,
        status=status,
        reason=reason,
        created_at=_iso(created),
        last_seen_at=_iso(last_seen),
        expires_at=_iso(expires),
        age_seconds=max(0, age) if age is not None else None,
        can_block_today=can_block,
        advisory_only=advisory,
        stale_reason=stale_reason,
    )


def summarize_learning_pairs(rows: list[dict[str, Any]], *, now: datetime | None = None) -> dict[str, Any]:
    cooldowns: list[LearningStateContract] = []
    lockouts: list[LearningStateContract] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        if row.get("active_cooldown"):
            cooldowns.append(classify_learning_state(row, now=now, state_type="cooldown"))
        if row.get("active_lockout"):
            lockouts.append(classify_learning_state(row, now=now, state_type="lockout"))
    active_cooldowns = [item for item in cooldowns if item.status == ACTIVE_LEARNING_STATE]
    active_lockouts = [item for item in lockouts if item.status == ACTIVE_LEARNING_STATE]
    expired = [item for item in cooldowns + lockouts if item.status == EXPIRED_LEARNING_STATE]
    persistent = [item for item in cooldowns + lockouts if item.status == PERSISTENT_LEARNING_MEMORY]
    return {
        "active_cooldowns": len(active_cooldowns),
        "active_lockouts": len(active_lockouts),
        "expired_learning_state_count": len(expired),
        "persistent_learning_memory_count": len(persistent),
        "can_block_today_count": sum(1 for item in active_cooldowns + active_lockouts + persistent if item.can_block_today),
        "cooldowns": [item.to_dict() for item in cooldowns[:50]],
        "lockouts": [item.to_dict() for item in lockouts[:50]],
        "scope_contract": "session/trading_date/persistent",
    }
