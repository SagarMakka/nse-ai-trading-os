from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from nse_v5.storage import AppendOnlyJSONL


def main() -> int:
    root = Path(os.environ.get("NSE_V5_ROOT", "/var/lib/nse-v5"))
    audit = AppendOnlyJSONL(root / "runtime" / "scheduler_audit.jsonl")
    audit.append({"kind": "POSTCLOSE_RELOAD_ATTEMPT", "utc_ns": time.time_ns(), "economic": False, "sealed_data_accessed": False})
    completed = subprocess.run(["systemctl", "restart", "nse-v5-master.service"], check=False)
    if completed.returncode == 0:
        audit.append({"kind": "POSTCLOSE_RELOAD_SUCCESS", "utc_ns": time.time_ns(), "economic": False, "sealed_data_accessed": False})
    else:
        audit.append({"kind": "POSTCLOSE_RELOAD_FAILURE", "utc_ns": time.time_ns(), "returncode": completed.returncode, "known_good_configuration_retained": True, "retry_policy": "systemd_on_failure_60s_bounded", "economic": False, "sealed_data_accessed": False})
    return completed.returncode


if __name__ == "__main__":
    raise SystemExit(main())
