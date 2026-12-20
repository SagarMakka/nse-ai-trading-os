"""Pure, result-independent CP5 G3-F1 protocol guards.

This module contains only mapping identities and point-in-time/path guards. It
does not load market data, access Dhan credentials, train models, or access
the sealed holdout.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Iterable


NIFTY_MAPPING = {
    "name": "NIFTY 50",
    "security_id": "13",
    "exchange_segment": "IDX_I",
    "instrument": "INDEX",
    "version": "cp5-g3-f1-nifty-index-identity-v1",
}

INDIA_VIX_MAPPING = {
    "name": "INDIA VIX",
    "security_id": "21",
    "exchange_segment": "IDX_I",
    "instrument": "INDEX",
    "version": "cp5-g3-f1-india-vix-index-identity-v1",
}

DEVELOPMENT_START = date(2021, 10, 11)
DEVELOPMENT_CUTOFF = date(2026, 7, 9)
SEALED_ROOT_NAME = "holdout_v1"


def completed_bar_available_at(timestamp: datetime, interval_minutes: int = 5) -> datetime:
    """Return the earliest decision time for a start-labelled completed bar."""
    if interval_minutes <= 0:
        raise ValueError("interval_minutes must be positive")
    return timestamp + timedelta(minutes=interval_minutes)


def enforce_pre_cutoff(value: date | datetime | str, cutoff: date = DEVELOPMENT_CUTOFF) -> date:
    """Parse and reject any date after the frozen development cutoff."""
    parsed = value.date() if isinstance(value, datetime) else value
    if isinstance(parsed, str):
        parsed = date.fromisoformat(parsed)
    if not isinstance(parsed, date):
        raise TypeError("value must be a date, datetime, or ISO date string")
    if parsed > cutoff:
        raise ValueError(f"post-cutoff date rejected: {parsed.isoformat()}")
    return parsed


def trailing_zscore(values: Iterable[float], window: int) -> list[float | None]:
    """Compute a trailing z-score using observations available at each index.

    The current observation is included in the window; no later observation is
    read. A zero-variance or incomplete window is represented by ``None``.
    """
    values = [float(value) for value in values]
    if window <= 1:
        raise ValueError("window must be greater than one")
    result: list[float | None] = []
    for index in range(len(values)):
        sample = values[max(0, index - window + 1): index + 1]
        if len(sample) < window:
            result.append(None)
            continue
        mean = sum(sample) / window
        variance = sum((value - mean) ** 2 for value in sample) / window
        result.append(None if variance == 0.0 else (values[index] - mean) / variance ** 0.5)
    return result


def reject_sealed_path(path: str | Path, sealed_root: str | Path) -> None:
    """Fail closed when a development operation targets the sealed namespace."""
    candidate = Path(path).resolve()
    root = Path(sealed_root).resolve()
    try:
        candidate.relative_to(root)
    except ValueError:
        return
    raise ValueError(f"sealed path rejected: {candidate}")
