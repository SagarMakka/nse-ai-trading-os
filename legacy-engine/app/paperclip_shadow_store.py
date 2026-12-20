from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any

from app.storage import assert_state_write_allowed, resolve_state_path

SHADOW_DIR_REL = "data/paperclip_shadow"
PROTOCOL_DIR_REL = "data/paperclip_protocol"

_SHADOW_ARTIFACT_NAMES = {
    "fact_packet": "latest_fact_packet.json",
    "votes": "latest_shadow_votes.json",
    "verdict": "latest_shadow_verdict.json",
    "report": "latest_shadow_report.json",
}

_PROTOCOL_ARTIFACT_NAMES = {
    "signed_verdict": "latest_signed_shadow_verdict.json",
    "validation_result": "latest_validation_result.json",
}


def _shadow_dir(project_root: Path | None = None, *, create: bool = False) -> Path:
    shadow = resolve_state_path(SHADOW_DIR_REL, project_root=project_root)
    if create:
        assert_state_write_allowed(shadow)
        shadow.mkdir(parents=True, exist_ok=True)
    return shadow


def _protocol_dir(project_root: Path | None = None, *, create: bool = False) -> Path:
    proto = resolve_state_path(PROTOCOL_DIR_REL, project_root=project_root)
    if create:
        assert_state_write_allowed(proto)
        proto.mkdir(parents=True, exist_ok=True)
    return proto


def _write_json(dest: Path, data: Any) -> None:
    assert_state_write_allowed(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=str(dest.parent), suffix=".tmp")
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(data, handle, indent=2, sort_keys=True, ensure_ascii=False, default=str)
            handle.flush()
            os.fsync(handle.fileno())
        tmp.replace(dest)
    except BaseException:
        if tmp.exists():
            tmp.unlink()
        raise


def write_artifact(
    artifact_type: str,
    data: Any,
    project_root: Path | None = None,
) -> Path:
    shadow = _shadow_dir(project_root, create=True)
    filename = _SHADOW_ARTIFACT_NAMES.get(artifact_type)
    if filename is None:
        raise ValueError(f"Unknown artifact type: {artifact_type}. Valid: {list(_SHADOW_ARTIFACT_NAMES)}")
    dest = shadow / filename
    _write_json(dest, data)
    return dest


def write_protocol_artifact(
    artifact_type: str,
    data: Any,
    project_root: Path | None = None,
) -> Path:
    proto = _protocol_dir(project_root, create=True)
    filename = _PROTOCOL_ARTIFACT_NAMES.get(artifact_type)
    if filename is None:
        raise ValueError(f"Unknown protocol artifact type: {artifact_type}. Valid: {list(_PROTOCOL_ARTIFACT_NAMES)}")
    dest = proto / filename
    _write_json(dest, data)
    return dest


def read_artifact(
    artifact_type: str,
    project_root: Path | None = None,
) -> Any | None:
    shadow = _shadow_dir(project_root, create=False)
    filename = _SHADOW_ARTIFACT_NAMES.get(artifact_type)
    if filename is None:
        raise ValueError(f"Unknown artifact type: {artifact_type}")
    path = shadow / filename
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def read_protocol_artifact(
    artifact_type: str,
    project_root: Path | None = None,
) -> Any | None:
    proto = _protocol_dir(project_root, create=False)
    filename = _PROTOCOL_ARTIFACT_NAMES.get(artifact_type)
    if filename is None:
        raise ValueError(f"Unknown protocol artifact type: {artifact_type}")
    path = proto / filename
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def latest_fact_packet(project_root: Path | None = None) -> Any | None:
    return read_artifact("fact_packet", project_root)


def latest_votes(project_root: Path | None = None) -> Any | None:
    return read_artifact("votes", project_root)


def latest_verdict(project_root: Path | None = None) -> Any | None:
    return read_artifact("verdict", project_root)


def latest_report(project_root: Path | None = None) -> Any | None:
    return read_artifact("report", project_root)


def latest_signed_verdict(project_root: Path | None = None) -> Any | None:
    return read_protocol_artifact("signed_verdict", project_root)


def latest_validation_result(project_root: Path | None = None) -> Any | None:
    return read_protocol_artifact("validation_result", project_root)


def write_fact_packet(packet: dict[str, Any], project_root: Path | None = None) -> Path:
    return write_artifact("fact_packet", packet, project_root)


def write_votes(votes: list[dict[str, Any]], project_root: Path | None = None) -> Path:
    return write_artifact("votes", votes, project_root)


def write_verdict(verdict: dict[str, Any], project_root: Path | None = None) -> Path:
    return write_artifact("verdict", verdict, project_root)


def write_report(report: dict[str, Any], project_root: Path | None = None) -> Path:
    return write_artifact("report", report, project_root)


def write_signed_verdict(signed: dict[str, Any], project_root: Path | None = None) -> Path:
    return write_protocol_artifact("signed_verdict", signed, project_root)


def write_validation_result(result: dict[str, Any], project_root: Path | None = None) -> Path:
    return write_protocol_artifact("validation_result", result, project_root)
