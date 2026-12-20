"""Deterministic structural helpers for the CP5 G3-F2 NSE cross-check.

The parser uses named columns for both legacy NSE F&O Bhavcopy and UDiFF
Common Bhavcopy files.  It deliberately retains only structural metadata for
the audit caller; no model, target, or economic calculation is performed.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable


PRE_CUTOFF = "2026-07-09"
ORIGINAL_SAMPLE_DATE = "2024-06-17"
REPLACEMENT_SAMPLE_DATE = "2024-06-18"
SAMPLE_DATE_CORRECTION_RULE = "FIRST_SUBSEQUENT_REGULAR_FO_TRADING_DAY"

LEGACY_MAP = {
    "trade_date": "TIMESTAMP",
    "instrument_type": "INSTRUMENT",
    "symbol": "SYMBOL",
    "expiry_date": "EXPIRY_DT",
    "strike_price": "STRIKE_PR",
    "option_type": "OPTION_TYP",
    "open": "OPEN",
    "high": "HIGH",
    "low": "LOW",
    "close": "CLOSE",
    "settlement_price": "SETTLE_PR",
    "contracts_traded_or_volume": "CONTRACTS",
    "open_interest": "OPEN_INT",
    "change_in_oi": "CHG_IN_OI",
    "underlying_value": None,
}

UDIFF_MAP = {
    "trade_date": "TradDt",
    "instrument_type": "FinInstrmTp",
    "symbol": "TckrSymb",
    "expiry_date": "XpryDt",
    "strike_price": "StrkPric",
    "option_type": "OptnTp",
    "open": "OpnPric",
    "high": "HghPric",
    "low": "LwPric",
    "close": "ClsPric",
    "settlement_price": "SttlmPric",
    "contracts_traded_or_volume": "TtlTradgVol",
    "open_interest": "OpnIntrst",
    "change_in_oi": "ChngInOpnIntrst",
    "underlying_value": "UndrlygPric",
}


def canonical_json(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False).encode()


def sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _clean(value: Any) -> str:
    return "" if value is None else str(value).strip()


def _normalise_date(value: Any) -> str:
    raw = _clean(value)
    for fmt in ("%d-%b-%Y", "%Y-%m-%d", "%d-%m-%Y"):
        try:
            return datetime.strptime(raw.upper(), fmt).date().isoformat()
        except ValueError:
            continue
    return raw


def _schema(header: Iterable[str]) -> tuple[str, dict[str, str | None]]:
    names = {_clean(item) for item in header}
    if "INSTRUMENT" in names and "SYMBOL" in names and "OPTION_TYP" in names:
        return "LEGACY_BHAVCOPY", LEGACY_MAP
    if "FinInstrmTp" in names and "TckrSymb" in names and "OptnTp" in names:
        return "UDIFF", UDIFF_MAP
    raise ValueError("unsupported NSE F&O schema")


def _canonical_row(row: dict[str, str], mapping: dict[str, str | None]) -> dict[str, str]:
    return {key: _clean(row.get(column)) if column else "" for key, column in mapping.items()}


def read_official_archive(path: Path, expected_date: str) -> dict[str, Any]:
    """Validate one official archive and return canonical structural rows."""

    if not path.is_file() or path.stat().st_size == 0:
        raise ValueError(f"missing or empty archive: {path}")
    with zipfile.ZipFile(path) as archive:
        broken = archive.testzip()
        if broken is not None:
            raise ValueError(f"corrupt archive member: {broken}")
        csv_names = [name for name in archive.namelist() if name.lower().endswith(".csv")]
        if len(csv_names) != 1:
            raise ValueError("expected exactly one CSV member")
        member = csv_names[0]
        text = archive.read(member).decode("utf-8-sig")
    reader = csv.DictReader(io.StringIO(text))
    schema, mapping = _schema(reader.fieldnames or [])
    rows = [_canonical_row(row, mapping) for row in reader if any(_clean(v) for v in row.values())]
    dates = {_normalise_date(row["trade_date"]) for row in rows}
    if dates != {_normalise_date(expected_date)}:
        raise ValueError(f"trade date mismatch: expected {expected_date}, found {sorted(dates)}")
    option_rows = [
        row
        for row in rows
        if row["symbol"] == "NIFTY"
        and row["option_type"] in {"CE", "PE"}
        and row["instrument_type"] in {"OPTIDX", "IDO"}
    ]
    return {
        "date": expected_date,
        "source_filename": path.name,
        "source_format": schema,
        "file_size_bytes": path.stat().st_size,
        "sha256": sha256_file(path),
        "zip_integrity": "PASS",
        "trade_date_validated": True,
        "zip_member": member,
        "total_rows": len(rows),
        "nifty_option_rows": len(option_rows),
        "nifty_option_expiries": sorted({row["expiry_date"] for row in option_rows}),
        "canonical_rows": option_rows,
    }


def load_structural_probe(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def probe_summary(probes: Iterable[dict[str, Any]]) -> dict[str, int]:
    items = [item for probe in probes for item in probe.get("items", [])]
    return {
        "attempted": len(items),
        "successful": sum(item.get("status") == 200 and item.get("rows", 0) > 0 for item in items),
        "rate_limited": sum(item.get("status") == 429 for item in items),
        "auth_refreshes": sum(bool(item.get("refreshed")) for item in items),
    }


def structural_membership(official_rows: Iterable[dict[str, str]], probe: dict[str, Any]) -> dict[str, Any]:
    """Compare Dhan returned strike/type membership without inventing expiry."""

    keys = {(row["strike_price"], "CALL" if row["option_type"] == "CE" else "PUT") for row in official_rows}
    strikes = {str(value) for value in probe.get("distinct_strikes", [])}
    expected = {(value, probe["type"]) for value in strikes}
    missing = sorted(expected - keys)
    return {
        "all_returned_strikes_exist": bool(expected) and not missing,
        "missing_strike_type_keys": missing,
        "expiry_identity": "AMBIGUOUS_OR_UNRESOLVED",
    }


def identity_hash(canonical_identity: dict[str, Any]) -> str:
    return sha256_bytes(canonical_json(canonical_identity))
