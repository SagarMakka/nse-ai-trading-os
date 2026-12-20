"""Fail-closed point-in-time NIFTY futures contract selection primitives.

This module deliberately contains no market-data acquisition. A historical
contract map must be supplied by an authoritative dated source before a
near/next selection can be used.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from pathlib import Path


class FuturesMappingError(ValueError):
    """Raised when a futures mapping is incomplete or ambiguous."""


@dataclass(frozen=True)
class FuturesContract:
    nse_token: str
    dhan_security_id: str
    symbol: str
    instrument: str
    expiry_date: date
    available_from: date
    available_to: date | None = None


def validate_contracts(contracts: list[FuturesContract]) -> tuple[FuturesContract, ...]:
    """Validate identity uniqueness and return a deterministic ordering."""
    if not contracts:
        raise FuturesMappingError("EMPTY_HISTORICAL_CONTRACT_MAP")
    identity_seen: set[tuple[str, str, date]] = set()
    token_seen: set[str] = set()
    dhan_seen: set[str] = set()
    for contract in contracts:
        if contract.symbol != "NIFTY" or contract.instrument != "FUTIDX":
            raise FuturesMappingError("NON_NIFTY_FUTIDX_CONTRACT")
        if not contract.nse_token or not contract.dhan_security_id:
            raise FuturesMappingError("MISSING_CONTRACT_IDENTIFIER")
        if contract.available_from > contract.expiry_date:
            raise FuturesMappingError("AVAILABILITY_AFTER_EXPIRY")
        if contract.available_to is not None and contract.available_to < contract.available_from:
            raise FuturesMappingError("INVALID_AVAILABILITY_RANGE")
        identity = (contract.symbol, contract.instrument, contract.expiry_date)
        if identity in identity_seen:
            raise FuturesMappingError("DUPLICATE_CONTRACT_IDENTITY")
        if contract.nse_token in token_seen:
            raise FuturesMappingError("DUPLICATE_NSE_TOKEN")
        if contract.dhan_security_id in dhan_seen:
            raise FuturesMappingError("DUPLICATE_DHAN_SECURITY_ID")
        identity_seen.add(identity)
        token_seen.add(contract.nse_token)
        dhan_seen.add(contract.dhan_security_id)
    return tuple(sorted(contracts, key=lambda c: (c.expiry_date, c.nse_token)))


def _active_on(contract: FuturesContract, trade_date: date) -> bool:
    return (
        contract.available_from <= trade_date
        and (contract.available_to is None or trade_date <= contract.available_to)
        and trade_date <= contract.expiry_date
    )


def select_near_next(
    contracts: list[FuturesContract] | tuple[FuturesContract, ...],
    trade_date: date,
    *,
    development_max_date: date,
) -> tuple[FuturesContract, FuturesContract]:
    """Select nearest and next unexpired contracts using only date metadata."""
    if trade_date > development_max_date:
        raise FuturesMappingError("POST_CUTOFF_DATE")
    ordered = validate_contracts(list(contracts))
    active = [c for c in ordered if _active_on(c, trade_date)]
    if len(active) < 2:
        raise FuturesMappingError("INSUFFICIENT_ACTIVE_CONTRACTS")
    return active[0], active[1]


def validate_expected_expiries(
    expected_expiries: list[date],
    contracts: list[FuturesContract],
) -> tuple[tuple[date, ...], tuple[date, ...]]:
    """Return missing and ambiguous expiry dates; callers must fail closed."""
    by_expiry: dict[date, list[FuturesContract]] = {}
    for contract in contracts:
        by_expiry.setdefault(contract.expiry_date, []).append(contract)
    missing = tuple(sorted(expiry for expiry in expected_expiries if expiry not in by_expiry))
    ambiguous = tuple(sorted(expiry for expiry in expected_expiries if len(by_expiry.get(expiry, [])) != 1 and expiry not in missing))
    return missing, ambiguous


def reject_sealed_path(path: Path, sealed_root: Path) -> None:
    """Reject any mapping artifact or source path inside the sealed tree."""
    candidate = path.resolve()
    root = sealed_root.resolve()
    if candidate == root or root in candidate.parents:
        raise FuturesMappingError("SEALED_PATH_FORBIDDEN")

