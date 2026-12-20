"""Fail-closed alpha release authorization.

This module is intentionally independent of the model and paper ledger.  A
release manifest is the only authority that can ever turn autonomous entries
on, and malformed/missing/false manifests always deny entry.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any


REQUIRED_FIELDS = (
    "research_generation", "hypothesis_hash", "corpus_hash",
    "feature_dataset_hash", "model_hash", "policy_hash", "code_commit",
    "development_result_hash", "sealed_authorization_hash", "sealed_result_hash",
    "edge_proven",
)


def _valid_hash(value: Any) -> bool:
    return isinstance(value, str) and len(value) >= 16 and value == value.strip() and "\n" not in value


def evaluate_alpha_release(path: Path) -> dict[str, Any]:
    """Return a stable, non-throwing release decision for runtime use."""
    base = {"valid": False, "entry_allowed": False, "path": str(path),
            "reason": "NO_VALID_ALPHA_RELEASE"}
    try:
        if path.is_symlink() or not path.is_file():
            return base
        payload = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(payload, dict) or any(field not in payload for field in REQUIRED_FIELDS):
            return {**base, "reason": "MALFORMED_ALPHA_RELEASE"}
        if not payload.get("edge_proven"):
            return {**base, "reason": "EDGE_NOT_PROVEN"}
        if not all(_valid_hash(payload[field]) for field in REQUIRED_FIELDS if field != "edge_proven"):
            return {**base, "reason": "MALFORMED_ALPHA_RELEASE"}
        if payload.get("sealed_unseal_count") != 1:
            return {**base, "reason": "SEALED_RELEASE_NOT_AUTHORIZED"}
        return {**base, "valid": True, "entry_allowed": True, "reason": "VALID_ALPHA_RELEASE",
                "research_generation": payload["research_generation"]}
    except (OSError, UnicodeError, json.JSONDecodeError, TypeError):
        return {**base, "reason": "MALFORMED_ALPHA_RELEASE"}


__all__ = ["REQUIRED_FIELDS", "evaluate_alpha_release"]
