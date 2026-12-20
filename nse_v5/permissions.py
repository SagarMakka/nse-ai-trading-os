"""Least-privilege filesystem policy for the V5 data-only pipeline."""

from __future__ import annotations

import os
from pathlib import Path

try:
    import grp
    import pwd
except ImportError:  # Windows development host; native enforcement is Linux-only.
    grp = None
    pwd = None


SERVICE_USER = "nse"
SERVICE_GROUP = "nse"
SERVICE_UMASK = 0o007


def enforce_service_identity() -> None:
    """Prevent root-launched maintenance from creating unreadable V5 files.

    Production systemd units already run as ``nse``.  This guard covers an
    authorized root maintenance invocation by dropping it to the same
    service identity before any output path is created.  It is a filesystem
    policy guard only; it does not touch strategy or order code.
    """
    if os.name != "posix":
        return
    os.umask(SERVICE_UMASK)
    if os.geteuid() != 0:
        return
    if pwd is None or grp is None:
        raise RuntimeError("POSIX service identity modules are unavailable")
    user = pwd.getpwnam(SERVICE_USER)
    group = grp.getgrnam(SERVICE_GROUP)
    os.initgroups(SERVICE_USER, group.gr_gid)
    os.setgid(group.gr_gid)
    os.setuid(user.pw_uid)


def apply_directory_policy(path: Path) -> None:
    """Apply setgid/shared-service permissions to an existing directory."""
    if os.name != "posix":
        return
    path.chmod(0o2770)


def policy_summary() -> dict[str, object]:
    return {
        "owner": SERVICE_USER,
        "group": SERVICE_GROUP,
        "directory_mode": "2770",
        "file_mode": "0660",
        "umask": "0007",
        "root_maintenance": "drop_to_nse_before_output_creation",
    }
