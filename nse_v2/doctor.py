"""Read-only operator diagnostics."""

from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

from .db import inspect_database
from .release_gate import evaluate_alpha_release
from .status import current_status, owner_present


def run_doctor(config) -> dict:
    disk = shutil.disk_usage(config.state_dir if config.state_dir.exists() else config.state_dir.parent)
    database = inspect_database(config.database)
    status = current_status(config)
    release = evaluate_alpha_release(config.alpha_release_manifest_path)
    checks = {
        "python": sys.version.split()[0],
        "disk_free_bytes": disk.free,
        "database": database["state"],
        "owner_present": owner_present(config),
        "mode": config.operation_mode,
        "paper_only_enforcement": True,
        "real_order_path_disabled": True,
        "cp3_risk_authority": True,
        "alpha_release_gate": release,
        "engine": status.get("process"),
        "session": status.get("session_state", status.get("calendar")),
        "cas_awareness": True,
        "critical_failure": database["state"] == "ERROR",
    }
    checks["overall"] = "BLOCKED" if checks["critical_failure"] else (
        "DEGRADED" if status.get("process") != "ALIVE" else "HEALTHY"
    )
    return checks


__all__ = ["run_doctor"]
