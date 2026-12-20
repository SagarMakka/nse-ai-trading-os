"""Fail-closed coordinator for the frozen S2 prospective shadow namespace.

This coordinator owns manifests and isolation only. It has no broker-order
client, no development-ledger path, and no authority to enable production
paper entry. Live collection is deliberately a separate future operation from
the pre-market dry run.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
RUNTIME = ROOT / "config" / "v4_s2_prospective_shadow_runtime.json"
DEFAULT_NAMESPACE = ROOT / "prospective" / "s2" / "6b0c89cc186ac29ba31a06b414c985b2e921b3e8d75afcb49820c376b10270b5"
NAMESPACE = Path(os.environ.get("S2_PROSPECTIVE_NAMESPACE", str(DEFAULT_NAMESPACE)))
IST = "Asia/Kolkata"
DIRS = ("raw", "signals", "cp3", "fills", "daily", "manifests", "incidents", "runtime")
FROZEN_CALENDAR_HASH = "cda21a4fec94680b1b8056b2b3e1944674a8bfd3257267f55a06198701f89ab2"
OFFICIAL_HOLIDAYS_2026 = {
    date(2026, 1, 26), date(2026, 3, 3), date(2026, 3, 19), date(2026, 3, 26),
    date(2026, 3, 31), date(2026, 4, 1), date(2026, 4, 3), date(2026, 4, 14),
    date(2026, 5, 1), date(2026, 5, 28), date(2026, 6, 26), date(2026, 8, 26),
    date(2026, 9, 14), date(2026, 10, 2), date(2026, 10, 20), date(2026, 11, 10),
    date(2026, 11, 24), date(2026, 12, 25),
}
SPECIAL_SESSIONS_2026 = {date(2026, 2, 1)}


def canonical(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()


def sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def git(*args: str) -> str:
    return subprocess.check_output(["git", "-c", f"safe.directory={ROOT}", *args], cwd=ROOT, text=True).strip()


def load_json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise RuntimeError(f"JSON_OBJECT_REQUIRED:{path}")
    return value


def regular_day(value: date) -> bool:
    return value.weekday() < 5 and value not in OFFICIAL_HOLIDAYS_2026 and value not in SPECIAL_SESSIONS_2026


def verify_contract(*, require_clean: bool = False) -> dict[str, Any]:
    runtime = load_json(RUNTIME)
    strategy = ROOT / runtime["strategy_config"]
    candidate = ROOT / runtime["candidate_config"]
    protocol = ROOT / runtime["protocol_config"]
    universe = ROOT / runtime["universe_config"]
    runtime_code = ROOT / runtime["runtime_code_file"]
    required = (strategy, candidate, protocol, universe, runtime_code, ROOT / "nse_v2" / "v4_route_b_screen.py")
    if any(not path.is_file() for path in required):
        raise RuntimeError("PROTECTED_FILE_MISSING")
    if sha256_file(strategy) != runtime["strategy_config_hash"]:
        raise RuntimeError("STRATEGY_CONFIG_HASH_DRIFT")
    if sha256_file(protocol) != runtime["protocol_hash"]:
        raise RuntimeError("PROTOCOL_HASH_DRIFT")
    if sha256_file(runtime_code) != runtime["runtime_code_hash"]:
        raise RuntimeError("RUNTIME_CODE_HASH_DRIFT")
    candidate_data = load_json(candidate)
    if candidate_data.get("candidate_hash") != runtime["candidate_hash"]:
        raise RuntimeError("CANDIDATE_HASH_DRIFT")
    if candidate_data.get("s2_specification") != runtime["strategy_config"]:
        raise RuntimeError("CANDIDATE_SPEC_REFERENCE_DRIFT")
    universe_data = load_json(universe)
    if universe_data.get("cp5_universe_hash_final_accepted") != runtime["universe_hash"]:
        raise RuntimeError("UNIVERSE_HASH_DRIFT")
    if len(universe_data.get("final_records", [])) != 20:
        raise RuntimeError("FROZEN_UNIVERSE_SIZE_DRIFT")
    if "sealed" in str(ROOT).lower() or runtime["controls"]["real_order_api"] is not False:
        raise RuntimeError("SAFETY_PATH_OR_ORDER_CONTROL_FAILURE")
    if str(NAMESPACE).lower().startswith(str(ROOT / "sealed").lower()):
        raise RuntimeError("SEALED_NAMESPACE_FORBIDDEN")
    if runtime["controls"]["development_ledger_write"] is not False:
        raise RuntimeError("DEVELOPMENT_LEDGER_WRITE_ENABLED")
    if runtime["controls"]["auto_entry"] is not False or runtime["safety"]["auto_entry_hard_blocked"] is not True:
        raise RuntimeError("AUTO_ENTRY_NOT_HARD_BLOCKED")
    if runtime["safety"]["sealed_unseal_count"] != 0:
        raise RuntimeError("SEALED_FIREWALL_FAILURE")
    status = git("status", "--porcelain")
    if require_clean and status:
        raise RuntimeError("WORKTREE_NOT_CLEAN")
    return {
        "candidate_id": runtime["candidate_id"],
        "candidate_hash": runtime["candidate_hash"],
        "strategy_config_hash": sha256_file(strategy),
        "protocol_hash": sha256_file(protocol),
        "universe_hash": runtime["universe_hash"],
        "corpus_hash": runtime["corpus_hash"],
        "code_commit": git("rev-parse", "HEAD"),
        "calendar_hash": FROZEN_CALENDAR_HASH,
        "git_clean": True,
    }


def prepare_namespace() -> None:
    NAMESPACE.mkdir(parents=True, exist_ok=True)
    for name in DIRS:
        (NAMESPACE / name).mkdir(exist_ok=True)
    readme = NAMESPACE / "README.md"
    if not readme.exists():
        readme.write_text(
            "# S2 prospective shadow namespace\n\n"
            "This namespace is isolated from development and production ledgers.\n"
            "Only frozen shadow evidence may be written here.\n",
            encoding="utf-8",
        )


def manifest(day: date, identity: dict[str, Any]) -> dict[str, Any]:
    runtime = load_json(RUNTIME)
    return {
        "manifest_version": "v4-s2-shadow-session-v1",
        "session_date": day.isoformat(),
        "timezone": IST,
        "candidate_id": identity["candidate_id"],
        "candidate_hash": identity["candidate_hash"],
        "strategy_config_hash": identity["strategy_config_hash"],
        "protocol_hash": identity["protocol_hash"],
        "code_commit": identity["code_commit"],
        "universe_hash": identity["universe_hash"],
        "corpus_hash": identity["corpus_hash"],
        "calendar_hash": identity["calendar_hash"],
        "market_data_source": runtime["market_data"]["provider"],
        "process_version": runtime["runtime_version"],
        "python": sys.version.split()[0],
        "mode": "PROSPECTIVE_SHADOW",
        "read_only_market_data": True,
        "simulated_fills_only": True,
        "real_order_api": False,
        "auto_entry": False,
        "sealed_unseal_count": 0,
    }


def write_session_manifest(day: date, identity: dict[str, Any]) -> str:
    prepare_namespace()
    payload = manifest(day, identity)
    raw = canonical(payload)
    digest = sha256_bytes(raw)
    path = NAMESPACE / "manifests" / f"{day.isoformat()}.json"
    hash_path = path.with_suffix(".json.sha256")
    if path.exists() or hash_path.exists():
        existing = path.read_bytes()
        if existing != raw or hash_path.read_text(encoding="utf-8").strip() != digest:
            raise RuntimeError("IMMUTABLE_SESSION_MANIFEST_CONFLICT")
    else:
        path.write_bytes(raw)
        hash_path.write_text(digest + "\n", encoding="utf-8")
    return digest


def dry_run(day: date, *, amendment: bool = False) -> dict[str, Any]:
    identity = verify_contract(require_clean=True)
    if not regular_day(day):
        raise RuntimeError("TARGET_DATE_NOT_REGULAR_NSE_SESSION")
    prepare_namespace()
    try:
        digest = write_session_manifest(day, identity)
    except RuntimeError as exc:
        if not amendment or str(exc) != "IMMUTABLE_SESSION_MANIFEST_CONFLICT":
            raise
        prior = NAMESPACE / "manifests" / f"{day.isoformat()}.json"
        prior_hash = sha256_file(prior)
        amended = manifest(day, identity)
        amended["amendment_of_manifest_sha256"] = prior_hash
        amended["amendment_reason"] = "operational_namespace_path_hardening_before_first_session"
        raw = canonical(amended)
        digest = sha256_bytes(raw)
        amendment_number = 1
        while (NAMESPACE / "manifests" / f"{day.isoformat()}.amendment-{amendment_number:03d}.json").exists():
            amendment_number += 1
        path = NAMESPACE / "manifests" / f"{day.isoformat()}.amendment-{amendment_number:03d}.json"
        path.write_bytes(raw)
        path.with_suffix(path.suffix + ".sha256").write_text(digest + "\n", encoding="utf-8")
    # Import only read-only/runtime boundaries. The production DB path is not
    # opened and no broker client with order methods is imported.
    from nse_v2.adapters.dhan import DhanReadOnlyAdapter, DhanRealTransport
    from nse_v2.paper import PaperLedger, RiskEngine
    from nse_v2.v4_s2_shadow import verify_runtime_identity
    live_identity = verify_runtime_identity(ROOT, ROOT / "nse_v2" / "v4_s2_shadow.py")
    if any(name in dir(DhanReadOnlyAdapter) for name in ("place_order", "modify_order", "cancel_order")):
        raise RuntimeError("READ_ONLY_ADAPTER_ORDER_METHOD_FOUND")
    if any(name in dir(DhanRealTransport) for name in ("place_order", "modify_order", "cancel_order")):
        raise RuntimeError("READ_ONLY_TRANSPORT_ORDER_METHOD_FOUND")
    if "sklearn" in sys.modules:
        raise RuntimeError("UNEXPECTED_SKLEARN_RUNTIME_IMPORT")
    status = {
        "date": day.isoformat(),
        "session_valid": True,
        "runtime_health": "PASS",
        "market_data_health": "ADAPTER_LOAD_PASS_READ_ONLY_CONNECT_DEFERRED_TO_SESSION",
        "signals": 0,
        "cp3_allowed": 0,
        "cp3_rejected": 0,
        "shadow_trades": 0,
        "execution_incidents": [],
        "reconciliation": "NOT_STARTED",
        "session_manifest_hash": digest,
        "live_shadow_runtime_hash": live_identity["runtime_code_hash"],
        "safety": {
            "paper_ledger_imported": PaperLedger.__name__ == "PaperLedger",
            "cp3_imported": RiskEngine.__name__ == "RiskEngine",
            "real_order_firewall": "PASS",
            "auto_entry_hard_blocked": True,
            "sealed_unseal_count": 0,
        },
    }
    suffix = "-amendment-001" if amendment else ""
    out = NAMESPACE / "runtime" / f"premarket-dry-run-{day.isoformat()}{suffix}.json"
    out.write_bytes(canonical(status))
    out.with_suffix(out.suffix + ".sha256").write_text(sha256_file(out) + "\n", encoding="utf-8")
    return status


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--date", default=date.today().isoformat())
    parser.add_argument("--amendment", action="store_true")
    args = parser.parse_args()
    day = date.fromisoformat(args.date)
    try:
        result = dry_run(day, amendment=args.amendment) if args.dry_run else {"status": "ACTIVATION_COORDINATOR_READY", "date": day.isoformat()}
    except Exception as exc:
        print(json.dumps({"status": "BLOCKED", "reason": str(exc)}, sort_keys=True))
        return 2
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
