from __future__ import annotations

import re
from typing import Any

from app.paperclip_manifest import CANONICAL_PAPERCLIP_AGENTS

CANONICAL_OFFICIAL = "CANONICAL_OFFICIAL"
CANONICAL_ALIAS = "CANONICAL_ALIAS"
DUPLICATE_CANONICAL = "DUPLICATE_CANONICAL"
DB_ONLY_HISTORICAL = "DB_ONLY_HISTORICAL"
ADVISORY_ONLY = "ADVISORY_ONLY"
PHASE4_ADVISORY = ADVISORY_ONLY
DISPLAY_ONLY = "DISPLAY_ONLY"
DISABLED_FOR_TRADING = "DISABLED_FOR_TRADING"
RUNTIME_EXECUTED_CORE = "RUNTIME_EXECUTED_CORE"
UNMAPPED = "UNMAPPED"
UNKNOWN = "UNKNOWN"


def normalize_agent_name(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", name.strip().lower())


_CANONICAL_NAMES_NORMALIZED: dict[str, str] = {}
_CANONICAL_OFFICIAL_NORMALIZED: set[str] = set()
_CANONICAL_ALIAS_NORMALIZED: set[str] = set()
for _a in CANONICAL_PAPERCLIP_AGENTS:
    _norm = normalize_agent_name(_a["canonical_name"])
    _CANONICAL_NAMES_NORMALIZED[_norm] = _a["canonical_name"]
    _CANONICAL_OFFICIAL_NORMALIZED.add(_norm)
    for _alias in _a["aliases"]:
        _alias_norm = normalize_agent_name(_alias)
        _CANONICAL_NAMES_NORMALIZED[_alias_norm] = _a["canonical_name"]
        if _alias_norm not in _CANONICAL_OFFICIAL_NORMALIZED:
            _CANONICAL_ALIAS_NORMALIZED.add(_alias_norm)
_CANONICAL_ALIAS_NORMALIZED.difference_update(_CANONICAL_OFFICIAL_NORMALIZED)

_AUTHORITATIVE_NAMES: set[str] = {
    a["canonical_name"] for a in CANONICAL_PAPERCLIP_AGENTS
    if a["runtime_status"] == "AUTHORITATIVE"
}
_ADVISORY_NAMES: set[str] = {
    a["canonical_name"] for a in CANONICAL_PAPERCLIP_AGENTS
    if a["runtime_status"] == "ADVISORY_ONLY"
}
_DISABLED_NAMES: set[str] = {
    a["canonical_name"] for a in CANONICAL_PAPERCLIP_AGENTS
    if a["runtime_status"] == "DISABLED_FOR_TRADING"
}
_REGISTRY_ONLY_NAMES: set[str] = {
    a["canonical_name"] for a in CANONICAL_PAPERCLIP_AGENTS
    if a["runtime_status"] == "REGISTRY_ONLY"
}

# These identities have direct runtime call-path evidence. Being AUTHORITATIVE in
# the manifest alone is deliberately insufficient to claim runtime execution.
RUNTIME_EXECUTED_CORE_NAMES: frozenset[str] = frozenset({
    "Chief Trading Officer",
    "Strategy Arbiter Agent",
    "Risk Sovereign Agent",
    "Capital Allocation Agent",
    "Compliance & Kill Switch Agent",
    "Strategy Intelligence Engine",
})

CANONICAL_CODE_COUNT = len(CANONICAL_PAPERCLIP_AGENTS)
AUTHORITATIVE_COUNT = len(_AUTHORITATIVE_NAMES)
ADVISORY_COUNT = len(_ADVISORY_NAMES)
DISABLED_COUNT = len(_DISABLED_NAMES)
REGISTRY_ONLY_COUNT = len(_REGISTRY_ONLY_NAMES)


def _match_canonical(name: str) -> str | None:
    norm = normalize_agent_name(name)
    canonical = _CANONICAL_NAMES_NORMALIZED.get(norm)
    return canonical


def classify_paperclip_agents(records: list[dict]) -> dict[str, Any]:
    seen: set[str] = set()
    classifications: list[dict[str, Any]] = []
    for record in records:
        name = str(record.get("agent_name") or record.get("name") or record.get("title") or "")
        status = str(record.get("status") or record.get("activation_type") or record.get("agent_status") or "").upper()
        normalized = normalize_agent_name(name)
        canonical = _match_canonical(name)

        if not normalized:
            cls = UNKNOWN
        elif canonical and canonical in seen:
            cls = DUPLICATE_CANONICAL
        elif canonical and normalized in _CANONICAL_ALIAS_NORMALIZED:
            cls = CANONICAL_ALIAS
        elif canonical and canonical in _DISABLED_NAMES:
            cls = DISABLED_FOR_TRADING
        elif canonical and canonical in _ADVISORY_NAMES:
            cls = ADVISORY_ONLY
        elif canonical and canonical in RUNTIME_EXECUTED_CORE_NAMES:
            cls = RUNTIME_EXECUTED_CORE
        elif canonical:
            cls = CANONICAL_OFFICIAL
        elif "DISPLAY" in status:
            cls = DISPLAY_ONLY
        elif "DISABLED" in status:
            cls = DISABLED_FOR_TRADING
        elif any(marker in status for marker in ("ARCHIVED", "DEPRECATED", "HISTORICAL", "INACTIVE")):
            cls = DB_ONLY_HISTORICAL
        else:
            cls = UNMAPPED

        if canonical:
            seen.add(canonical)

        classifications.append({
            "original_name": name,
            "normalized": normalized,
            "canonical_match": canonical,
            "classification": cls,
        })

    unique_canonical_matched = {c["canonical_match"] for c in classifications if c["canonical_match"]}
    return {
        "classifications": classifications,
        "unique_canonical_matched": sorted(unique_canonical_matched),
    }


def summarize_agent_truth(records: list[dict]) -> dict[str, Any]:
    result = classify_paperclip_agents(records)
    return _summary_from_classifications(result["classifications"])


def _summary_from_classifications(classifications: list[dict[str, Any]]) -> dict[str, Any]:
    classes = [c["classification"] for c in classifications]
    canonical_matched = [c["canonical_match"] for c in classifications if c["canonical_match"]]

    total = len(classes)
    counts = {
        "total_records": total,
        "canonical_official_count": classes.count(CANONICAL_OFFICIAL),
        "canonical_alias_count": classes.count(CANONICAL_ALIAS),
        "duplicate_count": classes.count(DUPLICATE_CANONICAL),
        "historical_count": classes.count(DB_ONLY_HISTORICAL),
        "advisory_count": classes.count(ADVISORY_ONLY),
        "display_only_count": classes.count(DISPLAY_ONLY),
        "disabled_for_trading_count": classes.count(DISABLED_FOR_TRADING),
        "unmapped_count": classes.count(UNMAPPED),
        "unknown_count": classes.count(UNKNOWN),
        "runtime_executed_core_count": classes.count(RUNTIME_EXECUTED_CORE),
    }

    canonical_record_count = len(set(canonical_matched))
    unverified = [c["original_name"] for c in classifications if not c["canonical_match"]]

    return {
        **counts,
        "canonical_matched_from_manifest": canonical_record_count,
        "unmatched_names": unverified,
        "why_ui_count_differs_from_code_count": (
            f"The old Paperclip UI at port 13100 shows approximately 41 agent-like records. "
            f"The canonical code manifest has {CANONICAL_CODE_COUNT} entries derived from "
            f"existing code definitions (DEFAULT_AGENT_REGISTRY, AGENT_LAYER_BY_NAME, and "
            f"additional code references). A persistent UI registry may contain historical, duplicate, "
            f"display-only, advisory-only, and unmapped records. This static run did not measure that mix."
        ),
        "old_ui_db_count_meaning": (
            "The ~41 agent count in the old Paperclip UI is the total number of agent-like records "
            "shown by the old Paperclip UI. Persistent UI records may include canonical, historical, "
            "duplicate, display-only, advisory-only, or previously created records, but the actual "
            "PostgreSQL records were not classified in this static run. The count does NOT establish "
            "runtime trading capability."
        ),
        "canonical_code_count_meaning": (
            f"The canonical manifest defines {CANONICAL_CODE_COUNT} agent identities derived from "
            f"code, docs, and tests. Of these, {AUTHORITATIVE_COUNT} are classified as "
            f"AUTHORITATIVE (engine-side governance identities), {REGISTRY_ONLY_COUNT} as REGISTRY_ONLY "
            f"(defined but not runtime-executed), and {DISABLED_COUNT} as DISABLED_FOR_TRADING. "
            f"The remaining are ADVISORY_ONLY components."
        ),
        "runtime_execution_meaning": (
            "Runtime-executed agents are an explicit subset with static call-path evidence showing they "
            "participate in the paper trading candidate lifecycle, risk/compliance review, "
            "or strategy selection at runtime. Classification as RUNTIME_EXECUTED_CORE is based "
            "on code evidence only, not Paperclip UI registry status."
        ),
        "safety_interpretation": (
            "No agent in the canonical manifest has can_touch_order_path=True. "
            "All paper orders remain gated by PAPER safety invariants. "
            "The old Paperclip UI DB must NOT be treated as execution authority. "
            "The canonical manifest is the engine-side truth. "
            "Runtime paper order execution is controlled by agent_bridge, risk_engine, "
            "and paper_broker not by Paperclip UI DB records."
        ),
    }
