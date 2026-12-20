"""
Phase 4.6B — pure convenience wrapper around the existing Phase 5A
payload builder.

DO NOT:
- Import Phase 4 modules
- Import runtime/provider/broker/risk/storage/config/email/script
- Read or write files
- Access env
- Mutate input
- Compute Phase 4 sections
"""

from copy import deepcopy
from typing import Any

from app.phase5.phase4_payload_validator import build_phase4_advisory_payload


def normalize_composer_sections(
    sections: list | tuple | dict,
) -> list[dict]:
    if isinstance(sections, dict):
        result: list[dict] = []
        for key, sec in sections.items():
            sec_copy = deepcopy(sec) if isinstance(sec, dict) else sec
            if isinstance(sec_copy, dict) and "section_name" not in sec_copy:
                sec_copy["section_name"] = str(key)
            result.append(sec_copy)
        return result

    if isinstance(sections, (list, tuple)):
        return [deepcopy(s) if isinstance(s, dict) else s for s in sections]

    return list(deepcopy(sections)) if isinstance(sections, (list, tuple)) else []


def compose_advisory_payload(
    sections: list | tuple | dict | None = None,
    *,
    source: str = "injected",
    metadata: dict | None = None,
) -> dict:
    raw_sections = deepcopy(sections) if sections is not None else None

    normalized = normalize_composer_sections(raw_sections) if raw_sections is not None else []

    for sec in normalized:
        if isinstance(sec, dict):
            sec["advisory_only"] = True
            sec["execution_action"] = "NONE"

    payload = build_phase4_advisory_payload(normalized, source=source)

    payload["advisory_only"] = True
    payload["execution_action"] = "NONE"

    if metadata is not None:
        payload["metadata"] = deepcopy(metadata)

    return payload
