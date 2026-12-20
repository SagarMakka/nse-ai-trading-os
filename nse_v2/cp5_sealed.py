"""Fail-closed access controls for the CP5 sealed holdout."""

from __future__ import annotations

import fnmatch
import json
import os
from datetime import date, datetime
from pathlib import Path


RESEARCH_ROOT = Path(r"C:\NSE2-CP5")
SEALED_ROOT = RESEARCH_ROOT / "sealed" / "holdout_v1"
SEALED_ROOT_V2 = RESEARCH_ROOT / "sealed" / "holdout_v2"
DEVELOPMENT_MAX_DATE = date(2026, 7, 9)
UNSEAL_STATE = SEALED_ROOT / "locks" / "unseal_state.json"
STRUCTURAL_SUBDIRECTORIES = frozenset({"manifests", "structural_qc", "locks"})


class SealedAccessError(PermissionError):
    """Raised when development code attempts to cross the holdout seal."""


def _resolved(path: Path | str) -> Path:
    return Path(path).expanduser().resolve(strict=False)


def _sealed_roots(sealed_root: Path | str) -> tuple[Path, ...]:
    configured = _resolved(sealed_root)
    if configured == _resolved(SEALED_ROOT):
        return (_resolved(SEALED_ROOT), _resolved(SEALED_ROOT_V2))
    return (configured,)


def _matching_sealed_root(path: Path | str, sealed_root: Path | str) -> Path | None:
    candidate = _resolved(path)
    for root in _sealed_roots(sealed_root):
        try:
            if os.path.commonpath((str(candidate), str(root))) == str(root):
                return root
        except ValueError:
            continue
    return None


def is_sealed_path(path: Path | str, sealed_root: Path | str = SEALED_ROOT) -> bool:
    return _matching_sealed_root(path, sealed_root) is not None


def assert_development_path(path: Path | str, sealed_root: Path | str = SEALED_ROOT) -> Path:
    candidate = _resolved(path)
    if is_sealed_path(candidate, sealed_root):
        raise SealedAccessError(f"development access to sealed path is blocked: {candidate}")
    return candidate


def assert_development_dates(values) -> None:
    """Reject any development row/date after the frozen cutoff."""
    for value in values:
        if isinstance(value, datetime):
            observed = value.date()
        elif isinstance(value, date):
            observed = value
        else:
            observed = date.fromisoformat(str(value)[:10])
        if observed > DEVELOPMENT_MAX_DATE:
            raise ValueError(f"development date exceeds frozen cutoff: {observed.isoformat()}")


def development_files(root: Path | str, pattern: str = "*", sealed_root: Path | str = SEALED_ROOT) -> list[Path]:
    """Discover development files while pruning the sealed subtree."""
    root_path = assert_development_path(root, sealed_root)
    if not root_path.exists():
        return []
    found: list[Path] = []
    for current, directories, filenames in os.walk(root_path):
        current_path = Path(current)
        directories[:] = [name for name in directories if not is_sealed_path(current_path / name, sealed_root)]
        found.extend(current_path / name for name in filenames if fnmatch.fnmatch(name, pattern))
    return sorted(found)


def assert_structural_metadata_path(path: Path | str, sealed_root: Path | str = SEALED_ROOT) -> Path:
    """Allow only the explicitly permitted sealed structural subtrees."""
    candidate = _resolved(path)
    matched_root = _matching_sealed_root(candidate, sealed_root)
    if matched_root is None:
        return candidate
    relative = candidate.relative_to(matched_root)
    if not relative.parts or relative.parts[0] not in STRUCTURAL_SUBDIRECTORIES:
        raise SealedAccessError(f"sealed economic content is not structural metadata: {candidate}")
    return candidate


def _unseal_authorized(state_path: Path) -> bool:
    if not state_path.exists():
        return False
    try:
        state = json.loads(state_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return (
        state.get("state") == "UNSEALED_ONCE"
        and state.get("economic_access") == "AUTHORIZED"
        and state.get("unseal_count") == 1
    )


def assert_economic_access(path: Path | str, state_path: Path | str = UNSEAL_STATE, sealed_root: Path | str = SEALED_ROOT) -> Path:
    """Block sealed economic content until an explicit one-shot state exists."""
    candidate = _resolved(path)
    if is_sealed_path(candidate, sealed_root) and not _unseal_authorized(_resolved(state_path)):
        raise SealedAccessError(f"sealed economic content is blocked before final unseal: {candidate}")
    return candidate


def read_structural_metadata(path: Path | str) -> dict:
    candidate = assert_structural_metadata_path(path)
    if not is_sealed_path(candidate):
        raise SealedAccessError("structural metadata reader requires a sealed metadata path")
    return json.loads(candidate.read_text(encoding="utf-8"))
