from __future__ import annotations

from typing import Any


INCOMPLETE_DATA_REASON = "CANDIDATE_INCOMPLETE_DATA"


def normalize_candidate(candidate: Any) -> dict[str, Any] | None:
    if isinstance(candidate, dict):
        symbol = str(candidate.get("symbol") or candidate.get("trading_symbol") or "").upper().replace("-EQ", "").strip()
        if not symbol:
            return None
        out = dict(candidate)
        out["symbol"] = symbol
        out.setdefault("candidate_normalization_applied", True)
        return out
    if isinstance(candidate, str):
        symbol = candidate.upper().replace("-EQ", "").strip()
        if symbol:
            return {"symbol": symbol, "candidate_normalization_applied": True}
    return None


def normalize_candidates(candidates: Any) -> list[dict[str, Any]]:
    if candidates is None:
        return []
    if isinstance(candidates, dict):
        for key in ("candidates", "selected_candidates", "symbols"):
            values = candidates.get(key)
            if isinstance(values, list):
                candidates = values
                break
        else:
            candidates = [candidates]
    if not isinstance(candidates, (list, tuple, set)):
        return []
    rows: list[dict[str, Any]] = []
    for candidate in candidates:
        row = normalize_candidate(candidate)
        if row:
            rows.append(row)
    return rows


def candidate_symbol(candidate: Any) -> str | None:
    row = normalize_candidate(candidate)
    return str(row.get("symbol")) if row else None


def incomplete_candidate_reason(candidate: dict[str, Any], required_fields: tuple[str, ...] = ("entry_price", "stop_loss", "target")) -> str | None:
    missing = [field for field in required_fields if candidate.get(field) in {None, ""}]
    return INCOMPLETE_DATA_REASON if missing else None
