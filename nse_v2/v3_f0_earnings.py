"""Deterministic, non-economic V3-F0 earnings-event audit primitives."""

from __future__ import annotations

import hashlib
import json
import re
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Iterable, Mapping

V3_STATUS = "DATA_FEASIBILITY_ONLY"
SEALED_START = "2026-07-10"
SEALED_END = "2026-10-08"
SAMPLE_COUNT = 50


def _canonical(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def sample_event_id(record: Mapping[str, object]) -> str:
    """Use exchange sequence identity, never price or later outcomes."""
    exchange_time = record.get("exchdisstime")
    if exchange_time in (None, "", "-"):
        exchange_time = record.get("an_dt")
    required = (record.get("seq_id"), record.get("symbol"), exchange_time)
    if any(value in (None, "") for value in required):
        raise ValueError("SAMPLE_RECORD_IDENTITY_INCOMPLETE")
    return "NSE:" + ":".join(str(value) for value in required)


def select_sample(records: Iterable[Mapping[str, object]], quotas: Mapping[int, int], seed: str) -> list[dict]:
    """Select a frozen sample by year and hash order, with no economic fields."""
    candidates = []
    for record in records:
        description = str(record.get("desc") or "")
        text = str(record.get("attchmntText") or "")
        if "clarification" in description.lower() or "revised" in description.lower():
            continue
        if "financial results" not in description.lower() and not (
            description == "Outcome of Board Meeting" and "financial results" in text.lower()
        ):
            continue
        identifier = sample_event_id(record)
        effective_time = record.get("exchdisstime")
        if effective_time in (None, "", "-"):
            effective_time = record.get("an_dt")
        year_match = re.search(r"(20\d{2})", str(effective_time))
        if year_match is None:
            continue
        year = int(year_match.group(1))
        if year not in quotas:
            continue
        ranked = hashlib.sha256(f"{seed}|{identifier}".encode()).hexdigest()
        candidates.append({
            "sample_id": identifier,
            "rank": ranked,
            "year": year,
            "symbol": record.get("symbol"),
            "company": record.get("sm_name"),
            "isin": record.get("sm_isin"),
            "announcement_type": description,
            "exchange_received_time": record.get("an_dt"),
            "exchange_dissemination_time": record.get("exchdisstime") if record.get("exchdisstime") not in (None, "", "-") else "UNVERIFIED",
            "attachment_url": record.get("attchmntFile"),
            "attachment_size": record.get("attFileSize"),
            "original_or_revision": record.get("old_new") or "UNVERIFIED",
            "quarter_end": "UNVERIFIED",
            "consolidated_or_standalone": "UNVERIFIED",
            "audited_status": "UNVERIFIED",
        })
    result = []
    for year, quota in sorted(quotas.items()):
        group = sorted((row for row in candidates if row["year"] == year), key=lambda row: row["rank"])
        if len(group) < quota:
            raise ValueError(f"INSUFFICIENT_SAMPLE_CANDIDATES_{year}")
        result.extend(group[:quota])
    if len(result) != SAMPLE_COUNT:
        raise ValueError("SAMPLE_COUNT_MUST_BE_50")
    return sorted(result, key=lambda row: (row["year"], row["sample_id"]))


def sample_hash(sample: Iterable[Mapping[str, object]]) -> str:
    identity = [{"sample_id": row["sample_id"], "year": row["year"], "rank": row["rank"]} for row in sample]
    return hashlib.sha256(_canonical(identity).encode()).hexdigest()


def information_available_at(exchange_dissemination: datetime, local_receipt: datetime) -> datetime:
    return max(exchange_dissemination, local_receipt)


def event_bucket(local_time: time) -> str:
    if local_time < time(8, 45):
        return "PREV_CLOSE_TO_0845"
    if local_time < time(9, 15):
        return "0845_TO_0915"
    if local_time < time(15, 30):
        return "INTRADAY"
    return "POST_CLOSE"


def session_date_for_event(event_date: date, holidays: set[date]) -> date:
    """Map a filing date to the next known regular session without prices."""
    candidate = event_date
    while candidate.weekday() >= 5 or candidate in holidays:
        candidate += timedelta(days=1)
    return candidate


def decision_session_for_event(
    event_at: datetime,
    regular_sessions: Iterable[date],
    cutoff: time = time(8, 45),
) -> date:
    """Return the first regular session whose cutoff is strictly after T."""
    for session in sorted(set(regular_sessions)):
        cutoff_at = datetime.combine(session, cutoff, tzinfo=event_at.tzinfo)
        if cutoff_at > event_at:
            return session
    raise ValueError("NO_FUTURE_REGULAR_SESSION_FOR_EVENT")


def event_session_bucket(
    event_at: datetime,
    decision_session: date,
    prior_session: date | None,
    cutoff: time = time(8, 45),
    second_cutoff: time = time(9, 15),
    continuous_close: time = time(15, 30),
) -> str:
    """Bucket a filing against its decision session, without price data."""
    if decision_session != event_at.date() and prior_session is not None:
        prior_close = datetime.combine(prior_session, continuous_close, tzinfo=event_at.tzinfo)
        decision_cutoff = datetime.combine(decision_session, cutoff, tzinfo=event_at.tzinfo)
        if prior_close < event_at <= decision_cutoff:
            return "PRIOR_REGULAR_CLOSE_TO_0845"
    first = datetime.combine(decision_session, cutoff, tzinfo=event_at.tzinfo)
    second = datetime.combine(decision_session, second_cutoff, tzinfo=event_at.tzinfo)
    close = datetime.combine(decision_session, continuous_close, tzinfo=event_at.tzinfo)
    if first < event_at < second:
        return "0845_TO_0915"
    if second <= event_at < close:
        return "INTRADAY_AFTER_0915"
    return "OTHER"


def eligible_before_0845(local_time: time) -> bool:
    return local_time <= time(8, 45)


def dedupe_nse_bse(events: Iterable[Mapping[str, object]]) -> list[dict]:
    """Prefer NSE when the same ISIN/time/event is represented twice."""
    chosen: dict[tuple, dict] = {}
    for event in events:
        key = (event.get("isin"), event.get("available_at"), event.get("announcement_type"))
        existing = chosen.get(key)
        if existing is None or str(event.get("exchange", "")).upper() == "NSE":
            chosen[key] = dict(event)
    return sorted(chosen.values(), key=lambda row: str(row.get("sample_id", "")))


def revision_order(events: Iterable[Mapping[str, object]]) -> list[dict]:
    """Order filings causally; never let a later revision replace the original."""
    return sorted(events, key=lambda row: (row["available_at"], row.get("sample_id", "")))


def reject_sealed_path(path: str | Path) -> None:
    normalized = str(path).replace("\\", "/").lower()
    if "/sealed/" in f"{normalized}/" or normalized.endswith("/sealed"):
        raise ValueError("V3_SEALED_PATH_REJECTED")


def matched_control_design() -> dict:
    return {
        "feasible": True,
        "matching_keys": ["same_stock_or_liquidity_bucket", "opening_gap", "first_30m_relative_return", "opening_relative_volume"],
        "control": "non_earnings_day",
        "returns_calculated": False,
    }


__all__ = [
    "SAMPLE_COUNT", "V3_STATUS", "dedupe_nse_bse", "decision_session_for_event",
    "eligible_before_0845", "event_bucket", "event_session_bucket",
    "information_available_at", "matched_control_design", "reject_sealed_path", "revision_order",
    "sample_event_id", "sample_hash", "select_sample", "session_date_for_event",
]
