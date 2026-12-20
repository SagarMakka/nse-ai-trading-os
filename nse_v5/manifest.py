from __future__ import annotations

import hashlib
import json
import os
import platform
import sys
from datetime import datetime, timezone
from pathlib import Path

from . import NORMALIZATION_VERSION, PARSER_VERSION, PROGRAM_ID, SCHEMA_VERSION
from .schema import canonical_json


def runtime_identity() -> dict:
    return {"python": sys.version.split()[0], "platform": platform.platform(),
            "program_id": PROGRAM_ID, "schema_version": SCHEMA_VERSION,
            "parser_version": PARSER_VERSION, "normalization_version": NORMALIZATION_VERSION}


def release_identity() -> str:
    return os.environ.get("NSE_V5_RELEASE_ID") or os.environ.get("NSE_V5_CODE_COMMIT", "UNSET")


def session_manifest(*, session_id: str, session_date: str, universe_hash: str,
                     code_commit: str, data_source: str, requested_packet_code: int) -> dict:
    result = {"session_id": session_id, "session_date": session_date,
              "universe_hash": universe_hash, "code_commit": code_commit,
              "release_id": release_identity(),
              "data_source": data_source, "requested_packet_code": requested_packet_code,
              "runtime": runtime_identity(), "safety": {"alpha_unlock": False,
              "real_order_path_disabled": True, "sealed_data_accessed": False}}
    result["manifest_sha256"] = hashlib.sha256(canonical_json(result).encode()).hexdigest()
    return result

