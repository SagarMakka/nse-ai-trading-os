"""Run on nse-vps: stop only S2 automation and record closure evidence.

No market-data calls, economic calculations, credentials, sealed files, or
production writes. Invoke by piping this source to `ssh nse-vps python3 -`.
"""
import hashlib
import json
import sqlite3
import subprocess
from datetime import datetime, timezone
from pathlib import Path

UNITS = (
    "nse-v2-s2-shadow-session.timer",
    "nse-v2-s2-shadow-session.service",
    "nse-v2-s2-shadow-preflight.timer",
    "nse-v2-s2-shadow-preflight.service",
)
ROOT = Path("/var/lib/nse-v2-s2-shadow")
NS = ROOT / "prospective/s2/6b0c89cc186ac29ba31a06b414c985b2e921b3e8d75afcb49820c376b10270b5"


def command(args):
    result = subprocess.run(args, capture_output=True, text=True, check=False)
    return {"argv": args, "returncode": result.returncode, "stdout": result.stdout.strip(), "stderr": result.stderr.strip()}


def unit_state(name):
    result = command(["systemctl", "show", name, "-p", "Id", "-p", "ActiveState", "-p", "SubState", "-p", "UnitFileState", "-p", "MainPID", "-p", "NRestarts", "-p", "ActiveEnterTimestamp"])
    if result["returncode"]:
        raise RuntimeError(result)
    return dict(line.split("=", 1) for line in result["stdout"].splitlines() if "=" in line)


def production_snapshot():
    unit = unit_state("nse-v2.service")
    definition = command(["systemctl", "cat", "nse-v2.service"])
    if definition["returncode"]:
        raise RuntimeError(definition)
    pid = int(unit["MainPID"])
    process = Path(f"/proc/{pid}/cmdline").read_bytes().replace(b"\x00", b" ").decode()
    con = sqlite3.connect("file:/var/lib/nse-v2/engine.sqlite?mode=ro", uri=True)
    ledger = {}
    try:
        con.execute("BEGIN")
        for table in ("paper_controls", "proposals", "orders", "fills", "protective_plans"):
            rows = con.execute(f'SELECT * FROM "{table}" ORDER BY 1').fetchall()
            raw = json.dumps(rows, sort_keys=True, separators=(",", ":"), default=str).encode()
            ledger[table] = {"rows": len(rows), "sha256": hashlib.sha256(raw).hexdigest()}
    finally:
        con.close()
    return {"unit": unit, "unit_definition_sha256": hashlib.sha256(definition["stdout"].encode()).hexdigest(), "process_command": process, "ledger": ledger}


def inventory():
    return [{"path": str(p), "bytes": p.stat().st_size, "sha256": hashlib.sha256(p.read_bytes()).hexdigest()} for p in sorted(NS.rglob("*")) if p.is_file()]


def main():
    if not NS.is_dir():
        raise RuntimeError("Expected isolated S2 namespace absent")
    before = production_snapshot()
    prior_units = {name: unit_state(name) for name in UNITS}
    prior_files = inventory()
    changes = [command(["systemctl", "disable", "--now", *UNITS])]
    if changes[0]["returncode"]:
        raise RuntimeError(changes[0])
    after_units = {name: unit_state(name) for name in UNITS}
    after = production_snapshot()
    after_files = inventory()
    expected_static = {"disabled", "static"}
    assert all(value["ActiveState"] == "inactive" and value["UnitFileState"] in expected_static for value in after_units.values()), after_units
    assert before == after, "Production state changed; investigate before certification"
    assert prior_files == after_files, "Prospective evidence changed during deactivation"
    session_files = [row for row in prior_files if Path(row["path"]).relative_to(NS).parts[0] in {"raw", "signals", "cp3", "fills", "daily"}]
    warmup_files = [row for row in prior_files if "warmup" in Path(row["path"]).name.lower()]
    assert not session_files and not warmup_files, "Existing session evidence requires explicit inspection"
    payload = {
        "recorded_at_utc": datetime.now(timezone.utc).isoformat(),
        "host": "nse-vps", "units_before": prior_units, "units_after": after_units,
        "commands": changes, "production_before": before, "production_after": after,
        "production_non_interference": "PASS", "engineering_evidence": prior_files,
        "warmup_sessions_valid": 0, "prospective_economic_sessions": 0,
        "prospective_completed_trades": 0, "prospective_unique_issuers": 0,
        "s2_shadow_runtime_status": "ARCHIVED_NOT_AUTHORIZED_AFTER_DEVELOPMENT_FAILURE",
        "production_mode": "OBSERVE", "edge_proven": False, "paper_auto_ready": False,
        "auto_entry_hard_blocked": True, "real_order_path_disabled": True,
        "sealed_unseal_count": 0, "sealed_economic_content_accessed": False,
    }
    destination = ROOT / "route-b-terminal-closure-2026-10-13.json"
    # Exclusive creation preserves the first deactivation record on reruns.
    with destination.open("x", encoding="utf-8") as handle:
        json.dump(payload, handle, sort_keys=True, indent=2)
        handle.write("\n")
    print(json.dumps(payload, sort_keys=True, indent=2))


if __name__ == "__main__":
    main()
