from __future__ import annotations

from pathlib import Path
from typing import Any

from .common import (
    ArchitectureError,
    CAMPAIGN_ROOT,
    EvidenceClass,
    atomic_json,
    evidence_reference,
    iso_utc,
    read_json,
)


EVIDENCE_INDEX = CAMPAIGN_ROOT / "evidence-index.json"


def register_evidence(
    evidence_id: str,
    path: Path,
    *,
    classification: EvidenceClass,
    status: str,
    metadata: dict[str, Any] | None = None,
    index_path: Path = EVIDENCE_INDEX,
) -> dict[str, Any]:
    normalized_id = str(evidence_id or "").strip()
    if not normalized_id or any(value in normalized_id for value in ("/", "\\", "..")):
        raise ArchitectureError("EVIDENCE_ID_INVALID")
    if status not in {"PASS", "FAIL", "PENDING", "BLOCKED"}:
        raise ArchitectureError("EVIDENCE_STATUS_INVALID")
    reference = evidence_reference(path, classification=classification, root=CAMPAIGN_ROOT)
    index = read_json(index_path, {"schema_version": 1, "evidence": {}}, root=CAMPAIGN_ROOT)
    if not isinstance(index, dict) or not isinstance(index.get("evidence"), dict):
        raise ArchitectureError("EVIDENCE_INDEX_INVALID")
    row = {
        "evidence_id": normalized_id,
        "status": status,
        "classification": classification.value,
        "reference": reference,
        "metadata": metadata or {},
        "registered_at_utc": iso_utc(),
    }
    index["evidence"][normalized_id] = row
    index["updated_at_utc"] = iso_utc()
    atomic_json(index_path, index, root=CAMPAIGN_ROOT)
    return row


def build_claim_manifest(
    mapping: dict[str, str],
    *,
    output_path: Path,
    index_path: Path = EVIDENCE_INDEX,
) -> dict[str, Any]:
    index = read_json(index_path, {}, root=CAMPAIGN_ROOT)
    rows = index.get("evidence") if isinstance(index, dict) else None
    rows = rows if isinstance(rows, dict) else {}
    claims: dict[str, Any] = {}
    for claim, evidence_id in sorted(mapping.items()):
        row = rows.get(evidence_id)
        if not isinstance(row, dict):
            claims[claim] = {
                "status": "NOT_VERIFIED",
                "classification": EvidenceClass.NOT_VERIFIED.value,
                "evidence": None,
            }
            continue
        claims[claim] = {
            "status": row.get("status"),
            "classification": row.get("classification"),
            "evidence": row.get("reference"),
            **(row.get("metadata") if isinstance(row.get("metadata"), dict) else {}),
        }
    manifest = {
        "schema_version": 1,
        "created_at_utc": iso_utc(),
        "claims": claims,
    }
    atomic_json(output_path, manifest, root=CAMPAIGN_ROOT)
    return manifest
