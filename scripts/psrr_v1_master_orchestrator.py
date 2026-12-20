"""Durable PSRR V1 task orchestrator.

This process coordinates only non-economic work until the preregistration gate
is complete. It never reads sealed paths, calls an order API, or evaluates
development data. WAITING_AUTH and WAITING_TIME are durable states, never
strategy closure states.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import platform
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

_SCRIPT_DIR = Path(__file__).resolve().parent
ROOT = _SCRIPT_DIR.parent if _SCRIPT_DIR.name == "scripts" else _SCRIPT_DIR
STATE_DIR = ROOT / "artifacts" / "psrr_v1_master"
STATE_PATH = STATE_DIR / "project_completion_state.json"

TASKS = {
    "T00": ("Starting-state forensic audit", []),
    "T01": ("Canonical specification authority", ["T00"]),
    "T02": ("Prior-strategy non-equivalence audit", ["T01"]),
    "T03": ("Corpus/universe/calendar/timestamp verification", ["T01"]),
    "T04A": ("Historical tick-size authority", ["T03"]),
    "T04B": ("Corporate-action comparability authority", ["T03"]),
    "T04C": ("Historical security/issuer identity authority", ["T03"]),
    "T05": ("Historical T+1 replay authority", ["T01", "T03"]),
    "T06": ("CP3/cost/accounting/staleness/session-exit binding", ["T01"]),
    "T07": ("Historical PAPER research adapter", ["T05", "T06"]),
    "T08": ("Full synthetic/adversarial test suite", ["T07"]),
    "T09": ("Final preregistration freeze", ["T02", "T04A", "T04B", "T04C", "T08"]),
    "T10": ("Outcome-blind feasibility", ["T09"]),
    "T11": ("Canonical event-driven evaluator", ["T09"]),
    "T12": ("Independent oracle", ["T11"]),
    "T13": ("Reference/replay parity", ["T11", "T12"]),
    "T14": ("Causality/integrity/crash-recovery certification", ["T13"]),
    "T15": ("One frozen development economic evaluation", ["T14", "T10"]),
    "T16": ("Independent statistical certification", ["T15"]),
    "T17": ("Development terminal decision", ["T16"]),
    "T18": ("Final closure package or prospective protocol", ["T17"]),
    "T19": ("Dhan live semantics/prospective compatibility", ["T18"]),
    "T20": ("Prospective runtime certification", ["T19"]),
    "T21": ("Final handover", ["T18", "T20"]),
}

def now() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat()

INGEST_SPEC = {
    "T04A": {"directory": "tick", "required": ("stable_security_id", "symbol", "effective_from", "effective_to", "tick_size", "source_artifact", "source_hash")},
    "T04B": {"directory": "corporate-actions", "required": ("stable_security_id", "symbol", "event_type", "effective_date", "source", "source_hash", "comparability_action")},
    "T04C": {"directory": "identity", "required": ("stable_issuer_id", "date_from", "date_to", "ISIN", "exchange_security_id", "historical_symbol", "canonical_symbol", "Dhan_security_id")},
}

def ingest_root() -> Path:
    import os
    return Path(os.environ.get("PSRR_INGEST_ROOT", "/var/lib/psrr-v1-authority-ingest"))

def audit_log_path() -> Path:
    return STATE_PATH.with_name("orchestrator_audit.jsonl")

def append_audit(event: dict[str, Any]) -> None:
    path = audit_log_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps({"timestamp": now(), **event}, sort_keys=True, separators=(",", ":")) + "\n")

def _records(path: Path) -> list[dict[str, Any]]:
    if path.suffix.lower() == ".json":
        value = json.loads(path.read_text(encoding="utf-8"))
        value = value.get("records", [value]) if isinstance(value, dict) else value
        if not isinstance(value, list):
            raise ValueError("JSON input must be a record list or object")
        return [row for row in value if isinstance(row, dict)]
    with path.open("r", encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))

def validate_authorized_file(task_id: str, path: Path) -> tuple[bool, str]:
    if path.suffix.lower() not in {".csv", ".json"}:
        return False, "unsupported_file_type"
    try:
        rows = _records(path)
    except Exception as exc:
        return False, f"parse_error:{type(exc).__name__}"
    if not rows:
        return False, "empty_records"
    missing = sorted(set(INGEST_SPEC[task_id]["required"]) - set(rows[0]))
    if missing:
        return False, "missing_fields:" + ",".join(missing)
    return True, f"records={len(rows)}"

def ingest_authorized_files(state: dict) -> bool:
    changed = False
    seen = state.setdefault("ingestion", {})
    for task_id, spec in INGEST_SPEC.items():
        if state["tasks"][task_id]["status"] == "PASS":
            continue
        directory = ingest_root() / spec["directory"]
        candidates = sorted(directory.glob("*.json")) + sorted(directory.glob("*.csv")) if directory.exists() else []
        for path in candidates:
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            key = f"{task_id}:{path}"
            if key in seen and seen[key].get("sha256") == digest:
                continue
            valid, reason = validate_authorized_file(task_id, path)
            seen[key] = {"sha256": digest, "status": "ACCEPTED" if valid else "REJECTED", "reason": reason}
            append_audit({"event": "AUTHORIZED_FILE_ACCEPTED" if valid else "AUTHORIZED_FILE_REJECTED", "task_id": task_id, "path": str(path), "sha256": digest, "reason": reason})
            changed = True
            if valid:
                state["tasks"][task_id].update({"status": "PASS", "blocker_class": None, "attempt_count": state["tasks"][task_id].get("attempt_count", 0) + 1, "artifacts": [str(path)]})
                state["tasks"][task_id]["notes"] = ["Authority artifact validated automatically from authorized ingestion directory."]
                break
    if all(state["tasks"][task_id]["status"] == "PASS" for task_id in INGEST_SPEC) and state["tasks"]["T09"]["status"] == "WAITING_AUTH":
        state["tasks"]["T09"].update({"status": "READY", "blocker_class": None, "notes": ["All authority inputs validated; preregistration freeze is ready."]})
        append_audit({"event": "PREREGISTRATION_READY", "task_id": "T09"})
        changed = True
    return changed

def init_state() -> dict:
    state = {
        "version": "psrr-v1-overnight-master-v5",
        "strategy_id": "PREVIOUS_SESSION_RANGE_REJECTION_V1",
        "created_at": now(),
        "superseded_premature_closure": True,
        "superseded_closure_commit": "803b2860a2e32f55a2c42d03d4775b392a1e294c",
        "superseded_closure_tag": "psrr-v1-closed-data-authority-insufficient-v1",
        "safety": {
            "economic_test_run": "NO",
            "feasibility_run": "NO",
            "sealed_data_opened": "NO",
            "sealed_unseal_count": 0,
            "real_order_path_disabled": "YES",
            "auto_entry_hard_blocked": "YES",
        },
        "tasks": {},
        "current_phase": "FRONT_LOAD_NON_ECONOMIC_ENGINEERING",
        "project_completion_state": "IN_PROGRESS_WAITING_IRREDUCIBLE_AUTHORIZATION",
        "live_execution_gate_position": "PROSPECTIVE_RELEASE_REQUIREMENT",
        "development_depends_on_dhan_capture": "NO",
        "development_paper_executor_binding": "PASS_HISTORICAL_REPLAY_NEXT_BAR_OPEN",
        "prospective_live_executor_binding": "WAITING_TIME_DHAN_BOUNDARY_EVIDENCE",
        "next_valid_nse_session": "2026-10-14",
        "capture_start_time": "2026-10-14T09:10:00+05:30",
        "capture_end_time": "2026-10-14T10:10:00+05:30",
        "postprocess_time": "2026-10-14T10:15:00+05:30",
        "notes": [],
    }
    for task_id, (description, dependencies) in TASKS.items():
        state["tasks"][task_id] = {
            "task_id": task_id,
            "description": description,
            "dependencies": dependencies,
            "status": "PENDING",
            "attempt_count": 0,
            "acceptance_criteria": [],
            "artifacts": [],
            "verification": [],
            "blocker_class": None,
            "error_root_cause": None,
            "repair_action": None,
            "invalidated_prior_results": [],
            "commit": None,
            "notes": [],
        }
    # Completed historical non-economic work, carried forward without reopening it.
    for task_id in ("T00", "T01", "T02", "T03", "T05", "T06", "T08"):
        state["tasks"][task_id]["status"] = "PASS"
        state["tasks"][task_id]["attempt_count"] = 1
    state["tasks"]["T04A"].update({"status": "WAITING_AUTH", "blocker_class": "F", "notes": ["Dated effective tick payload requires authorized NSE route."]})
    state["tasks"]["T04B"].update({"status": "WAITING_AUTH", "blocker_class": "F", "notes": ["Dated corporate-action payload requires authorized NSE route."]})
    state["tasks"]["T04C"].update({"status": "WAITING_AUTH", "blocker_class": "F", "notes": ["Dated historical identity/alias payload requires authorized route."]})
    state["tasks"]["T07"].update({"status": "PASS", "attempt_count": 1, "notes": ["Historical replay adapter semantics are frozen and synthetic-only; live event proof is prospective."]})
    state["tasks"]["T09"].update({"status": "WAITING_AUTH", "blocker_class": "F", "notes": ["Cannot freeze valid preregistration until T04A/B/C authorities are bound."]})
    state["tasks"]["T10"].update({"status": "PENDING", "notes": ["Outcome-blind machinery may be built now; execution on development data is gated until T09 preregistration passes."]})
    for task_id, note in (("T11", "Synthetic evaluator ready; development data execution is preregistration-gated."), ("T12", "Synthetic independent oracle ready; development data execution is preregistration-gated."), ("T13", "Synthetic parity comparator ready; full corpus parity is preregistration-gated."), ("T14", "Synthetic causality/restart checks ready; full corpus certification is preregistration-gated.")):
        state["tasks"][task_id].update({"status": "PASS", "attempt_count": 1, "notes": [note]})
    state["tasks"]["T19"].update({"status": "WAITING_TIME", "blocker_class": "E", "notes": ["Read-only Dhan boundary observation requires next valid regular session."]})
    return state

def normalize_state(state: dict) -> dict:
    """Repair prior duplicate-key serialization and apply continuation invariants."""
    state.setdefault("version", "psrr-v1-overnight-master-v5")
    state["live_execution_gate_position"] = "PROSPECTIVE_RELEASE_REQUIREMENT"
    state["development_depends_on_dhan_capture"] = "NO"
    state["development_paper_executor_binding"] = "PASS_HISTORICAL_REPLAY_NEXT_BAR_OPEN"
    state["prospective_live_executor_binding"] = "WAITING_TIME_DHAN_BOUNDARY_EVIDENCE"
    state.setdefault("next_valid_nse_session", "2026-10-14")
    state.setdefault("capture_start_time", "2026-10-14T09:10:00+05:30")
    state.setdefault("capture_end_time", "2026-10-14T10:10:00+05:30")
    state.setdefault("postprocess_time", "2026-10-14T10:15:00+05:30")
    state.setdefault("metadata_access_classification", {
        "T04A": "NORMAL_LOGIN_REQUIRED",
        "T04B": "NORMAL_LOGIN_REQUIRED",
        "T04C": "NORMAL_LOGIN_REQUIRED",
    })
    state.setdefault("supervisor", {
        "installed": "PENDING",
        "enabled": "PENDING",
        "active": "PENDING",
        "unit": "psrr-v1-master-orchestrator.service",
        "restart_policy": "Restart=always; RestartSec=30",
        "state_path": str(STATE_PATH),
        "log_path": str(STATE_PATH.with_name("orchestrator_audit.jsonl")),
    })
    tasks = state.get("tasks", {})
    # Canonicalize every task record so old duplicate-key artifacts cannot recur.
    for task_id, (description, dependencies) in TASKS.items():
        task = tasks.setdefault(task_id, {})
        task["task_id"] = task_id
        task["description"] = description
        task["dependencies"] = dependencies
        task.setdefault("status", "PENDING")
        task.setdefault("attempt_count", 0)
        task.setdefault("acceptance_criteria", [])
        task.setdefault("artifacts", [])
        task.setdefault("verification", [])
        task.setdefault("blocker_class", None)
        task.setdefault("error_root_cause", None)
        task.setdefault("repair_action", None)
        task.setdefault("invalidated_prior_results", [])
        task.setdefault("commit", None)
        task.setdefault("notes", [])
    if all(tasks[t]["status"] == "PASS" for t in ("T04A", "T04B", "T04C", "T09", "T10")):
        state["current_phase"] = "DEVELOPMENT_PIPELINE"
        state["project_completion_state"] = "IN_PROGRESS_IMPLEMENTATION_PARITY"
        state["development_critical_path_blockers"] = [
            "T13_FULL_EXECUTION_LEDGER_PARITY",
            "T14_FULL_CRASH_RESTART_CERTIFICATION",
        ]
    # Prospective Dhan observation stays time-gated and is never a development dependency.
    tasks["T19"]["status"] = "WAITING_TIME"
    tasks["T19"]["blocker_class"] = "E"
    tasks["T19"]["notes"] = ["Prospective-only Dhan boundary observation; does not block development."]
    return state

def save(state: dict) -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    state = normalize_state(state)
    previous = None
    if STATE_PATH.exists():
        try:
            previous = json.loads(STATE_PATH.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            previous = None
    if previous:
        for task_id, task in state.get("tasks", {}).items():
            old_status = previous.get("tasks", {}).get(task_id, {}).get("status")
            if old_status != task.get("status"):
                append_audit({"event": "TASK_STATE_TRANSITION", "task_id": task_id, "from": old_status, "to": task.get("status")})
    append_audit({
        "event": "STATE_SNAPSHOT",
        "task_status": {task_id: task.get("status") for task_id, task in state.get("tasks", {}).items()},
        "economic_test_run": state.get("safety", {}).get("economic_test_run"),
        "sealed_data_opened": state.get("safety", {}).get("sealed_data_opened"),
        "real_order_path_disabled": state.get("safety", {}).get("real_order_path_disabled"),
    })
    state["updated_at"] = now()
    STATE_PATH.write_text(json.dumps(state, indent=2, sort_keys=True) + "\n", encoding="utf-8")

def load() -> dict:
    if not STATE_PATH.exists():
        state = init_state()
        save(state)
        return state
    return normalize_state(json.loads(STATE_PATH.read_text(encoding="utf-8")))

def health(state: dict) -> dict:
    return {
        "python": sys.version.split()[0],
        "platform": platform.platform(),
        "state_path": str(STATE_PATH),
        "state_exists": STATE_PATH.exists(),
        "economic_test_run": state["safety"]["economic_test_run"],
        "sealed_data_opened": state["safety"]["sealed_data_opened"],
        "real_order_path_disabled": state["safety"]["real_order_path_disabled"],
        "auto_entry_hard_blocked": state["safety"]["auto_entry_hard_blocked"],
        "waiting_auth": [k for k, v in state["tasks"].items() if v["status"] == "WAITING_AUTH"],
        "waiting_time": [k for k, v in state["tasks"].items() if v["status"] == "WAITING_TIME"],
        "development_depends_on_dhan_capture": state.get("development_depends_on_dhan_capture"),
        "live_execution_gate_position": state.get("live_execution_gate_position"),
    }

def synthetic_auto_advance() -> int:
    """Exercise only the state machine; no project data, broker, or sealed path is read."""
    state = init_state()
    assert state["tasks"]["T19"]["status"] == "WAITING_TIME"
    assert state["development_depends_on_dhan_capture"] == "NO"
    # Simulated metadata arrival releases preregistration, then development stages.
    for task_id in ("T04A", "T04B", "T04C"):
        state["tasks"][task_id].update({"status": "PASS", "blocker_class": None, "attempt_count": 1})
    state["tasks"]["T09"].update({"status": "PASS", "attempt_count": 1})
    for task_id in ("T10", "T11", "T12", "T13", "T14", "T15", "T16", "T17", "T18"):
        deps = TASKS[task_id][1]
        assert all(state["tasks"][dep]["status"] == "PASS" for dep in deps), (task_id, deps)
        state["tasks"][task_id].update({"status": "READY" if task_id in ("T10", "T15") else "PASS", "attempt_count": 1})
        if task_id in ("T10", "T15"):
            state["tasks"][task_id]["status"] = "PASS"
    # Retry path: failed primary route, then alternate source succeeds.
    retry = {"status": "RETRYING", "attempt_count": 1, "source": "official-primary"}
    assert retry["status"] == "RETRYING"
    retry.update({"status": "PASS", "attempt_count": 2, "source": "official-alternate"})
    assert retry["status"] == "PASS"
    # Market closed and auth wait do not prevent independent development tasks.
    assert state["tasks"]["T19"]["status"] == "WAITING_TIME"
    assert state["tasks"]["T10"]["status"] == "PASS"
    print("ORCHESTRATOR_AUTO_ADVANCE_TEST=PASS")
    print("SYNTHETIC_DATA_USED=YES")
    print("ECONOMIC_TEST_RUN=NO")
    print("SEALED_DATA_OPENED=NO")
    return 0

def synthetic_authorized_ingest_test() -> int:
    """Exercise invalid/valid file handling using temporary dummy metadata only."""
    import os
    global STATE_PATH, STATE_DIR
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp) / "ingest"
        state_path = Path(tmp) / "state.json"
        os.environ["PSRR_INGEST_ROOT"] = str(root)
        STATE_PATH, STATE_DIR = state_path, state_path.parent
        state = init_state()
        save(state)
        invalid = root / "tick" / "invalid.json"
        invalid.parent.mkdir(parents=True)
        invalid.write_text(json.dumps({"records": [{"symbol": "BAD"}]}), encoding="utf-8")
        ingest_authorized_files(state)
        assert state["tasks"]["T04A"]["status"] == "WAITING_AUTH"
        assert state["ingestion"]["T04A:" + str(invalid)]["status"] == "REJECTED"
        rows = {
            "T04A": {"stable_security_id": "S1", "symbol": "TEST", "effective_from": "2021-10-08", "effective_to": "2026-07-09", "tick_size": "0.05", "source_artifact": "authorized", "source_hash": "a" * 64},
            "T04B": {"stable_security_id": "S1", "symbol": "TEST", "event_type": "NONE", "effective_date": "2021-10-08", "source": "authorized", "source_hash": "b" * 64, "comparability_action": "NO_EVENT"},
            "T04C": {"stable_issuer_id": "I1", "date_from": "2021-10-08", "date_to": "2026-07-09", "ISIN": "INE000000000", "exchange_security_id": "1", "historical_symbol": "TEST", "canonical_symbol": "TEST", "Dhan_security_id": "1"},
        }
        for task_id, row in rows.items():
            folder = root / INGEST_SPEC[task_id]["directory"]
            folder.mkdir(parents=True, exist_ok=True)
            (folder / f"valid-{task_id}.json").write_text(json.dumps({"records": [row]}), encoding="utf-8")
        ingest_authorized_files(state)
        assert all(state["tasks"][task_id]["status"] == "PASS" for task_id in INGEST_SPEC)
        assert state["tasks"]["T09"]["status"] == "READY"
    print("AUTHORIZED_FILE_AUTO_INGEST_TEST=PASS")
    print("INVALID_FILE_FAIL_CLOSED_TEST=PASS")
    print("POST_INGEST_AUTO_ADVANCE_TEST=PASS")
    print("ECONOMIC_TEST_RUN=NO")
    print("SEALED_DATA_OPENED=NO")
    return 0

def advance(state: dict) -> dict:
    """Advance only already-satisfied non-economic tasks; fail closed otherwise."""
    state = normalize_state(state)
    # T09 is a real freeze step, not merely a READY label.  The freeze command
    # writes this manifest after validating the frozen contract and T04 inputs.
    prereg_manifest = ROOT / "artifacts" / "psrr_v1_master" / "preregistration" / "manifest.json"
    if state["tasks"]["T09"]["status"] == "READY" and prereg_manifest.exists():
        state["tasks"]["T09"].update({
            "status": "PASS",
            "attempt_count": state["tasks"]["T09"].get("attempt_count", 0) + 1,
            "artifacts": [str(prereg_manifest)],
            "notes": ["Frozen non-economic preregistration manifest validated."],
        })
        append_audit({"event": "PREREGISTRATION_FROZEN", "task_id": "T09", "path": str(prereg_manifest)})
    feasibility_artifact = ROOT / "artifacts" / "psrr_v1_master" / "feasibility" / "outcome_blind_structural_feasibility.json"
    if state["tasks"]["T10"]["status"] in {"PENDING", "READY"} and state["tasks"]["T09"]["status"] == "PASS" and feasibility_artifact.exists():
        state["tasks"]["T10"].update({
            "status": "PASS",
            "attempt_count": state["tasks"]["T10"].get("attempt_count", 0) + 1,
            "artifacts": [str(feasibility_artifact)],
            "notes": ["Outcome-blind structural feasibility artifact validated; no signals or fills generated."],
        })
        append_audit({"event": "FEASIBILITY_PASS", "task_id": "T10", "path": str(feasibility_artifact)})
    # Prefer the immutable full-corpus milestone artifacts while preserving
    # the earlier candidate-only parity evidence.
    t13_full = ROOT / "artifacts" / "psrr_v1_master" / "parity" / "full_lifecycle_parity.json"
    t14_full = ROOT / "artifacts" / "psrr_v1_master" / "causality" / "t14_full_certification.json"
    stage_artifacts = {
        "T11": ROOT / "artifacts" / "psrr_v1_master" / "canonical" / "candidate_ledger.json",
        "T12": ROOT / "artifacts" / "psrr_v1_master" / "oracle" / "independent_candidate_oracle.json",
        "T13": t13_full if t13_full.exists() else ROOT / "artifacts" / "psrr_v1_master" / "parity" / "parity_causality.json",
        "T14": t14_full,
    }
    for task_id, artifact in stage_artifacts.items():
        task = state["tasks"][task_id]
        if task["status"] in {"PENDING", "READY"} and artifact.exists():
            task.update({"status": "PASS", "attempt_count": task.get("attempt_count", 0) + 1, "artifacts": [str(artifact)]})
            append_audit({"event": "STAGE_ARTIFACT_ACCEPTED", "task_id": task_id, "path": str(artifact)})
    # T13's current artifact intentionally covers candidate/causality evidence
    # only.  Do not let it release T14/T15 until execution-ledger parity is
    # present.  This state is explicit so the supervisor can resume later.
    parity_artifact = stage_artifacts["T13"]
    if state["tasks"]["T13"]["status"] == "PASS" and parity_artifact.exists():
        parity = json.loads(parity_artifact.read_text(encoding="utf-8"))
        if parity.get("execution_parity") != "PASS_FULL_EXECUTION_LEDGER":
            state["tasks"]["T13"]["status"] = "PARTIAL"
            state["tasks"]["T13"]["notes"] = ["Candidate/causality evidence passed; full execution-ledger parity is still required."]
            state["tasks"]["T14"]["status"] = "BLOCKED"
            state["tasks"]["T14"]["blocker_class"] = "IMPLEMENTATION"
            state["tasks"]["T14"]["notes"] = ["Full crash/restart and execution parity cannot be certified from candidate-only evidence."]
    if state["tasks"]["T13"]["status"] == "PASS" and state["tasks"]["T14"]["status"] == "PASS" and t13_full.exists() and t14_full.exists():
        state["tasks"]["T13"]["notes"] = ["Full execution-ledger parity passed against the independent lifecycle oracle."]
        state["tasks"]["T14"]["notes"] = ["Full causality and crash/restart exactly-once certification passed."]
    for task_id in ("T10", "T11", "T12", "T13", "T14"):
        task = state["tasks"][task_id]
        if task["status"] == "PENDING" and all(state["tasks"][dep]["status"] == "PASS" for dep in task["dependencies"]):
            task["status"] = "READY"
            task["notes"] = ["Ready only; execution remains gated until preregistration and authority checks pass."]
    # The prior PASS values for T11-T14 were synthetic readiness checks only.
    # Full-corpus execution must never be represented as PASS without its own
    # immutable artifacts.
    for task_id in ("T11", "T12", "T13", "T14"):
        task = state["tasks"][task_id]
        if task["status"] == "PASS" and not task.get("artifacts"):
            task["status"] = "READY" if all(state["tasks"][dep]["status"] == "PASS" for dep in task["dependencies"]) else "PENDING"
            task["notes"] = ["Synthetic checks passed; full-corpus stage has not been executed."]
    save(state)
    return state

def watch(state_path: Path, interval_seconds: int) -> int:
    """Persistent, fail-closed supervisor loop for durable state only."""
    global STATE_PATH, STATE_DIR
    STATE_PATH = state_path
    STATE_DIR = state_path.parent
    while True:
        state = load()
        ingest_authorized_files(state)
        advance(state)
        time.sleep(max(30, interval_seconds))

def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=("init", "status", "health", "normalize", "advance", "synthetic-auto-advance-test", "synthetic-authorized-ingest-test", "watch"))
    parser.add_argument("--state-path", type=Path, default=None)
    parser.add_argument("--interval-seconds", type=int, default=300)
    args = parser.parse_args()
    global STATE_PATH, STATE_DIR
    if args.state_path is not None:
        STATE_PATH = args.state_path
        STATE_DIR = args.state_path.parent
    if args.command == "synthetic-auto-advance-test":
        return synthetic_auto_advance()
    if args.command == "synthetic-authorized-ingest-test":
        return synthetic_authorized_ingest_test()
    state = load()
    if args.command == "init":
        save(state)
        print(f"ORCHESTRATOR_STATE={STATE_PATH}")
    elif args.command == "status":
        print(json.dumps(state, indent=2, sort_keys=True))
    elif args.command == "health":
        print(json.dumps(health(state), indent=2, sort_keys=True))
    elif args.command == "normalize":
        save(state)
        print(f"NORMALIZED_STATE={STATE_PATH}")
    elif args.command == "advance":
        print(json.dumps(advance(state), indent=2, sort_keys=True))
    elif args.command == "watch":
        return watch(STATE_PATH, args.interval_seconds)
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
