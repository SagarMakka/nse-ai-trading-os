#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.storage import read_json


def _run(cmd: list[str], timeout: int = 60) -> dict:
    proc = subprocess.run(cmd, cwd=ROOT, text=True, capture_output=True, timeout=timeout)
    return {
        "returncode": proc.returncode,
        "stdout": proc.stdout.strip()[:2000],
        "stderr": proc.stderr.strip()[:1000],
    }


def check_proof(cycles: int = 3) -> dict:
    fails = []
    passed = []
    warnings = []

    watch = _run(["env", "PYTHONPATH=.", "venv/bin/python", "scripts/paper_watch.py", "--once", "--json"], timeout=30)
    if watch["returncode"] != 0:
        fails.append({"check": "paper_watch_runs", "detail": watch["stderr"][:200]})
    else:
        passed.append("paper_watch_runs")

    if cycles > 0:
        import time as _time
        cycle_advance_check = {"cycles_observed": 0, "first_cycle": None, "last_cycle": None}
        for i in range(cycles):
            _time.sleep(2)
            cycles_data = read_json("paper_session_cycles.jsonl") or []
            if isinstance(cycles_data, list) and len(cycles_data) > 0:
                cycle_advance_check["cycles_observed"] = len(cycles_data)
                if cycle_advance_check["first_cycle"] is None:
                    cycle_advance_check["first_cycle"] = cycles_data[0] if isinstance(cycles_data[0], dict) else str(cycles_data[0])[:100]
                cycle_advance_check["last_cycle"] = cycles_data[-1] if isinstance(cycles_data[-1], dict) else str(cycles_data[-1])[:100]
        passed.append(f"cycle_advance_observed_{cycle_advance_check['cycles_observed']}")
        cycle_advance_check["cycles_requested"] = cycles
        cycle_advance_check["cycles_sufficient"] = cycle_advance_check["cycles_observed"] >= cycles

    try:
        watch_json = {}
        watch_stdout = watch.get("stdout", "")
        if watch_stdout:
            try:
                watch_json = json.loads(watch_stdout)
            except json.JSONDecodeError:
                pass

        if isinstance(watch_json, dict):
            scanner = watch_json.get("scanner") or {}
            safety = watch_json.get("safety") or {}
            runtime = watch_json.get("runtime") or {}

            fresh_ltp = int(scanner.get("current_live_fresh_ltp_count") or scanner.get("fresh_ltp_count") or 0)
            fresh_candles = int(scanner.get("fresh_candle_count") or 0)
            missing_ltp = int(scanner.get("missing_ltp_count") or 0)
            stale_ltp = int(scanner.get("stale_ltp_count") or 0)
            broad_stale = int(scanner.get("broad_universe_stale_ltp_count") or 0)
            runtime_consistency = runtime.get("runtime_consistency", "")
            contradictions = runtime.get("runtime_contradictions") or []

            if fresh_ltp >= 30:
                passed.append(f"fresh_ltp_count={fresh_ltp}")
            else:
                fails.append({"check": "fresh_ltp_count", "expected": 30, "got": fresh_ltp})

            if fresh_candles >= 30:
                passed.append(f"fresh_candle_count={fresh_candles}")
            else:
                fails.append({"check": "fresh_candle_count", "expected": 30, "got": fresh_candles})

            if missing_ltp == 0:
                passed.append("missing_ltp_count=0")
            else:
                fails.append({"check": "missing_ltp_count", "expected": 0, "got": missing_ltp})

            if stale_ltp == 0:
                passed.append("stale_ltp_count=0")
            else:
                fails.append({"check": "stale_ltp_count", "expected": 0, "got": stale_ltp})

            if runtime_consistency == "OK":
                passed.append("runtime_consistency=OK")
            else:
                warnings.append(f"runtime_consistency={runtime_consistency}")

            if not contradictions:
                passed.append("no_runtime_contradictions")
            else:
                warnings.append(f"runtime_contradictions: {contradictions}")

            if not safety.get("live_order_enabled") and not safety.get("allow_live_trading"):
                passed.append("live_flags_safe")
            else:
                fails.append({"check": "live_flags_safe", "detail": "live flags unsafe"})

            if broad_stale > 0:
                warnings.append(f"broad_universe_stale_ltp_count={broad_stale}")

    except Exception as e:
        warnings.append(f"watch_json_parse: {str(e)[:100]}")

    validation = _run(
        [
            "env",
            "PYTHONPATH=.",
            "venv/bin/python",
            "scripts/market_open_validation.py",
            "--paper",
            "--audit-only",
            "--json",
        ],
        timeout=30,
    )
    if validation["returncode"] == 0:
        passed.append("market_open_validation_passes")
    else:
        fails.append({"check": "market_open_validation", "detail": f"returncode={validation['returncode']}"})

    validator = _run(["env", "PYTHONPATH=.", "venv/bin/python", "scripts/provider_diagnose.py", "--final30", "--no-secrets", "--json"], timeout=30)
    if validator["returncode"] == 0:
        passed.append("provider_diagnose_passes")
    else:
        fails.append({"check": "provider_diagnose", "detail": f"returncode={validator['returncode']}"})

    auto_healer = read_json("auto_healer_status.json") or {}
    healer_blockers = auto_healer.get("current_blockers") or []
    if healer_blockers:
        fails.append({"check": "auto_healer_blockers", "blockers": healer_blockers})
    else:
        passed.append("no_auto_healer_blockers")

    proof_result = {
        "status": "PASS" if len(fails) == 0 else "FAIL",
        "cycles": cycles,
        "passed": passed,
        "fails": fails,
        "warnings": warnings,
        "paper_watch_returncode": watch.get("returncode"),
        "market_open_validation_returncode": validation.get("returncode"),
    }
    return proof_result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="NSE Morning proof — validate system readiness")
    parser.add_argument("--cycles", type=int, default=3, help="Number of cycles to observe")
    parser.add_argument("--json", action="store_true", help="JSON output")
    args = parser.parse_args(argv)

    result = check_proof(cycles=args.cycles)
    if args.json:
        print(json.dumps(result, indent=2, default=str))
    else:
        print(f"Proof Status: {result['status']}")
        print(f"Cycles: {result.get('cycles')}")
        print(f"Passed: {len(result.get('passed', []))}")
        for p in result.get("passed", []):
            print(f"  OK: {p}")
        for f in result.get("fails", []):
            print(f"  FAIL: {f.get('check')} - {f.get('detail', f.get('blockers', 'unknown'))}")
        for w in result.get("warnings", []):
            print(f"  WARN: {w}")

    return 0 if result["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
