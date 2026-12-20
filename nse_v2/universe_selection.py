"""Deterministic, pre-cutoff objective universe selection primitives."""

from __future__ import annotations

from collections import Counter
from typing import Any


def deterministic_rank(candidates: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Return eligible candidates ordered by liquidity, then symbol."""
    return sorted(
        (candidate for candidate in candidates if candidate["history_eligible"] and candidate["liquidity_eligible"] and candidate["instrument_eligible"]),
        key=lambda candidate: (-float(candidate["liquidity_metric"]), str(candidate["symbol"])),
    )


def select_with_sector_cap(candidates: list[dict[str, Any]], target_size: int, sector_cap: int) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Select ranked candidates subject to a hard broad-sector cap."""
    ranked = deterministic_rank(candidates)
    selected: list[dict[str, Any]] = []
    excluded: list[dict[str, Any]] = []
    counts: Counter[str] = Counter()
    for candidate in ranked:
        if len(selected) >= target_size:
            excluded.append({**candidate, "exclusion_reason": "TARGET_SIZE_REACHED"})
        elif counts[candidate["sector"]] >= sector_cap:
            excluded.append({**candidate, "exclusion_reason": "SECTOR_CAP"})
        else:
            selected.append({**candidate, "final_selected": True})
            counts[candidate["sector"]] += 1
    return selected, excluded


def replace_failed_intraday(selected: list[dict[str, Any]], excluded: list[dict[str, Any]], failed_symbols: set[str], sector_cap: int) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Replace failed final candidates using the frozen ranked exclusion order."""
    retained = [candidate for candidate in selected if candidate["symbol"] not in failed_symbols]
    replacements = [candidate for candidate in selected if candidate["symbol"] in failed_symbols]
    counts: Counter[str] = Counter(candidate["sector"] for candidate in retained)
    for candidate in excluded:
        if counts[candidate["sector"]] >= sector_cap:
            continue
        retained.append({**candidate, "final_selected": True, "replacement_for": replacements.pop(0)["symbol"] if replacements else None})
        counts[candidate["sector"]] += 1
        if not replacements:
            break
    return retained, replacements
