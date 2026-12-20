"""Fail-closed extraction primitives for the preregistered E1 EPS contract.

These helpers deliberately refuse positional or vendor-normalized substitutions.
They are suitable for provenance testing only; they do not calculate returns or
any economic metric.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Iterable, Mapping


@dataclass(frozen=True)
class EpsFact:
    value: Any
    concept: str
    context_id: str
    period_start: str
    period_end: str
    unit: str
    consolidated: bool
    diluted: bool
    quarterly: bool
    available_at: str
    source_hash: str


def extract_xbrl_current_quarter(
    facts: Iterable[Mapping[str, Any]],
    *,
    period_end: str,
    as_of: str,
) -> EpsFact | None:
    """Return one explicit qualifying fact, otherwise refuse extraction."""

    candidates = []
    cutoff = datetime.fromisoformat(as_of)
    for raw in facts:
        try:
            fact = EpsFact(**raw)
            available = datetime.fromisoformat(fact.available_at)
        except (KeyError, TypeError, ValueError):
            continue
        concept = fact.concept.lower()
        if (
            fact.period_end == period_end
            and fact.consolidated
            and fact.diluted
            and fact.quarterly
            and available <= cutoff
            and "eps" in concept
            and "basic" not in concept
        ):
            candidates.append(fact)
    if len(candidates) != 1:
        return None
    return candidates[0]


def classify_pdf_eps_text(text: str) -> str:
    """Classify only explicit text evidence; never infer a table by position."""

    lowered = " ".join(text.lower().split())
    has_diluted = "diluted" in lowered and ("earnings per share" in lowered or "eps" in lowered)
    has_consolidated = "consolidated" in lowered
    has_quarter = any(token in lowered for token in ("three months ended", "quarter ended", "quarterly"))
    has_cumulative = any(token in lowered for token in ("six months ended", "nine months ended", "twelve months ended", "year ended"))
    has_standalone = "standalone" in lowered
    has_basic = "basic" in lowered
    if has_consolidated and has_diluted and has_quarter and not has_cumulative:
        return "DIRECT_EXPLICIT_PASS"
    if has_cumulative and has_diluted and not has_quarter:
        return "CUMULATIVE_ONLY"
    if has_standalone and not has_consolidated:
        return "STANDALONE_ONLY"
    if has_basic and not has_diluted:
        return "BASIC_ONLY"
    if not lowered:
        return "DOCUMENT_UNREADABLE"
    return "AMBIGUOUS"


def select_original_as_of(records: Iterable[Mapping[str, Any]], *, as_of: str) -> Mapping[str, Any] | None:
    """Select the original state available at ``as_of``; revisions never replace it."""

    cutoff = datetime.fromisoformat(as_of)
    eligible = []
    for record in records:
        try:
            available = datetime.fromisoformat(str(record["available_at"]))
        except (KeyError, TypeError, ValueError):
            continue
        if available <= cutoff and str(record.get("status", "ORIGINAL")).upper() == "ORIGINAL":
            eligible.append((available, record))
    if not eligible:
        return None
    eligible.sort(key=lambda item: item[0])
    return eligible[-1][1]


def formula_inputs_complete(values: Mapping[str, Any]) -> bool:
    """Validate presence of q through q-12 values without computing the proxy."""

    return all(key in values and values[key] is not None for key in ["q"] + [f"q-{n}" for n in range(1, 13)])
