from __future__ import annotations

import fcntl
import hashlib
import os
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .common import (
    ArchitectureError,
    CAMPAIGN_ROOT,
    atomic_json,
    ensure_private_directory,
    iso_utc,
    read_json,
    runtime_source_digest,
    sha256_file,
)


QUEUE_PATH = CAMPAIGN_ROOT / "deferred-validation-queue.json"
LOCK_PATH = CAMPAIGN_ROOT / "validation-queue/.queue.lock"
WORKSPACE_EXCLUSIONS = frozenset({"docs/PERMANENT_BROWSER_ACCESS.md"})
WORKSPACE_EXCLUDED_PREFIXES = ("data/", "logs/")


@dataclass(frozen=True)
class ValidationItem:
    item_id: str
    command: tuple[str, ...]
    prerequisites: tuple[str, ...]
    expected_result: str
    timeout_seconds: int
    evidence_path: str
    state_on_pass: str
    state_on_fail: str
    operator_required: bool
    auth_required: bool
    market_required: bool
    auto_execute: bool

    def as_dict(self) -> dict[str, Any]:
        return {
            "item_id": self.item_id,
            "command": list(self.command),
            "prerequisites": list(self.prerequisites),
            "expected_result": self.expected_result,
            "timeout_seconds": self.timeout_seconds,
            "evidence_path": self.evidence_path,
            "state_on_pass": self.state_on_pass,
            "state_on_fail": self.state_on_fail,
            "operator_required": self.operator_required,
            "auth_required": self.auth_required,
            "market_required": self.market_required,
            "auto_execute": self.auto_execute,
            "status": "PENDING",
            "attempts": 0,
        }


def default_items() -> list[ValidationItem]:
    python = "/root/nse-trading-engine/venv/bin/python"
    root = "/root/nse-trading-engine-backups/final-autonomous-completion/validation-queue"
    return [
        ValidationItem("final_source_safety_matrix", (python, "-m", "pytest", "-q", "tests/test_phase4_batch_a_source_safety.py", "tests/test_phase4_batch_b_source_safety.py", "tests/test_phase4_batch_c_source_safety.py", "tests/test_phase4_batch_d_source_safety.py"), ("ARCHITECTURE_COMMITTED",), "exit 0", 900, f"{root}/source-safety", "SOURCE_SAFETY_VERIFIED", "VALIDATION_FAILED", False, False, False, True),
        ValidationItem("final_serial_full_pytest", (python, "-m", "pytest", "-q"), ("SOURCE_SAFETY_VERIFIED",), "exit 0", 4200, f"{root}/full-pytest", "FULL_PYTEST_VERIFIED", "VALIDATION_FAILED", False, False, False, True),
        ValidationItem("offline_replay_matrix", (python, "-m", "pytest", "-q", "tests/test_final_offline_market_replay.py"), ("FULL_PYTEST_VERIFIED",), "exit 0", 1200, f"{root}/offline-replay", "OFFLINE_REPLAY_VERIFIED", "VALIDATION_FAILED", False, False, False, True),
        ValidationItem("recovery_drills", (python, "/root/nse-trading-engine/scripts/paper_architecture_cli.py", "recovery-run-all", "--test-only", "--execute"), ("FULL_PYTEST_VERIFIED",), "all drills pass", 3600, f"{root}/recovery", "RECOVERY_TEST_EVIDENCE_VERIFIED", "VALIDATION_FAILED", False, False, False, True),
        ValidationItem(
            "final_reconciliation",
            (
                python,
                "/root/nse-trading-engine/scripts/paper_architecture_cli.py",
                "reconcile",
                "--output",
                f"{root}/final-reconciliation/reconciliation.json",
                "--execute",
            ),
            ("FULL_PYTEST_VERIFIED",),
            "READY_CANONICAL_ACTIVE with zero issue codes and flat economic state",
            300,
            f"{root}/final-reconciliation",
            "FINAL_RECONCILIATION_VERIFIED",
            "VALIDATION_FAILED",
            False,
            False,
            False,
            True,
        ),
        ValidationItem(
            "final_source_freeze",
            (
                python,
                "/root/nse-trading-engine/scripts/paper_architecture_cli.py",
                "source-freeze-next",
                "--full-pytest-evidence",
                f"{root}/full-pytest/exit.json",
                "--reconciliation",
                f"{root}/final-reconciliation/reconciliation.json",
                "--execute",
            ),
            (
                "FULL_PYTEST_VERIFIED",
                "OFFLINE_REPLAY_VERIFIED",
                "RECOVERY_TEST_EVIDENCE_VERIFIED",
                "FINAL_RECONCILIATION_VERIFIED",
            ),
            "SOURCE_FROZEN with next paired immutable candidate/prepared tags",
            180,
            f"{root}/source-freeze",
            "SOURCE_FROZEN",
            "VALIDATION_FAILED",
            False,
            False,
            False,
            True,
        ),
        ValidationItem(
            "startup_smoke",
            (
                python,
                "/root/nse-trading-engine/scripts/canonical_active_startup_smoke.py",
                "--timeout-seconds",
                "45",
                "--report-path",
                f"{root}/startup-smoke/reconciliation.json",
            ),
            ("SOURCE_FROZEN", "OPERATOR_AUTHORIZATION"),
            "CANONICAL_ACTIVE_STARTUP_SMOKE_PASSED with exit 0",
            60,
            f"{root}/startup-smoke",
            "STARTUP_SMOKE_VERIFIED",
            "OPERATOR_GATE",
            True,
            False,
            False,
            False,
        ),
        ValidationItem("live_dhan_readiness", (python, "/root/nse-trading-engine/scripts/dhan_ltp_once.py", "--execute", "--force"), ("SOURCE_FROZEN", "PRIVATE_AUTH_READY", "MARKET_OPEN"), "fresh current-session event data", 180, f"{root}/dhan-readiness", "DHAN_READY", "BLOCKED_PROVIDER", True, True, True, False),
        ValidationItem("zerodha_readiness", (python, "/root/nse-trading-engine/scripts/zerodha_preflight.py", "--json"), ("SOURCE_FROZEN", "PRIVATE_AUTH_READY", "MARKET_OPEN"), "current-session event evidence", 180, f"{root}/zerodha-readiness", "ZERODHA_READY", "BLOCKED_PROVIDER", True, True, True, False),
        ValidationItem("final30_validation", ("/root/nse-trading-engine/nse-market-open-validation", "--paper", "--audit-only", "--no-auto-approval"), ("PROVIDER_READY", "MARKET_OPEN"), "exactly 30 current-day unique symbols", 300, f"{root}/final30", "FINAL30_READY", "BLOCKED_FINAL30", True, True, True, False),
        ValidationItem("supervised_sessions", (python, "/root/nse-trading-engine/scripts/paper_architecture_cli.py", "supervised-status"), ("AUTH_READY", "OPERATOR_PRESENT", "MARKET_OPEN"), "five counted distinct sessions", 600, f"{root}/supervised", "SUPERVISED_EVIDENCE_VERIFIED", "OPERATOR_GATE", True, True, True, False),
        ValidationItem("readiness_audit", (python, "/root/nse-trading-engine/scripts/paper_architecture_cli.py", "readiness-audit"), ("SUPERVISED_EVIDENCE_VERIFIED", "RECOVERY_OPERATIONAL_VERIFIED"), "READY_FOR_LIMITED_UNATTENDED_PAPER_PILOT", 300, f"{root}/readiness", "READINESS_VERIFIED", "READINESS_BLOCKED", False, False, False, False),
        ValidationItem("unattended_pilot", (python, "/root/nse-trading-engine/scripts/paper_architecture_cli.py", "pilot-status"), ("READINESS_VERIFIED", "PILOT_AUTHORIZATION"), "three counted distinct sessions", 600, f"{root}/pilot", "PILOT_VERIFIED", "OPERATOR_GATE", True, True, True, False),
        ValidationItem("final_certification", (python, "/root/nse-trading-engine/scripts/paper_architecture_cli.py", "final-certify", "--execute"), ("PILOT_VERIFIED",), "PROJECT_COMPLETE_PAPER_ONLY", 600, f"{root}/final-certification", "PROJECT_COMPLETE_PAPER_ONLY", "CERTIFICATION_BLOCKED", True, False, False, False),
    ]


def initialize_queue(path: Path = QUEUE_PATH) -> dict[str, Any]:
    campaign_root = path.parent
    lock_path = campaign_root / "validation-queue/.queue.lock"
    ensure_private_directory(lock_path.parent, root=campaign_root)
    descriptor = os.open(
        lock_path,
        os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0),
        0o600,
    )
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError as exc:
        os.close(descriptor)
        raise ArchitectureError("VALIDATION_QUEUE_ALREADY_RUNNING") from exc
    try:
        source_head = _git_head()
        source_digest = runtime_source_digest()
        tree_digest = validation_tree_digest()
        workspace_issues = _qualification_workspace_issues()
        if not source_head or not source_digest or not tree_digest:
            raise ArchitectureError("VALIDATION_QUEUE_SOURCE_BINDING_UNAVAILABLE")
        if workspace_issues:
            raise ArchitectureError("VALIDATION_QUEUE_WORKSPACE_DIRTY")
        terminal_archive = _preserve_validationd_terminal(campaign_root)
        payload = {
            "schema_version": 3,
            "created_at_utc": iso_utc(),
            "updated_at_utc": iso_utc(),
            "status": "PENDING",
            "source_head": source_head,
            "runtime_source_digest": source_digest,
            "validation_tree_digest": tree_digest,
            "prior_validation_terminal_archive": (
                str(terminal_archive) if terminal_archive is not None else None
            ),
            "items": [item.as_dict() for item in default_items()],
        }
        validate_queue(payload)
        atomic_json(path, payload, root=campaign_root)
        _clear_preserved_validationd_terminal(campaign_root, terminal_archive)
        atomic_json(
            campaign_root / "validation-queue/validationd-state.json",
            {
                "schema_version": 1,
                "status": "QUEUE_REINITIALIZED",
                "source_head": source_head,
                "runtime_source_digest": source_digest,
                "validation_tree_digest": tree_digest,
                "terminal_archive": (
                    str(terminal_archive) if terminal_archive is not None else None
                ),
                "updated_at_utc": iso_utc(),
                "market_action_performed": False,
                "provider_action_performed": False,
                "runtime_started": False,
                "paper_only": True,
            },
            root=campaign_root,
        )
        return payload
    finally:
        fcntl.flock(descriptor, fcntl.LOCK_UN)
        os.close(descriptor)


def _preserve_validationd_terminal(campaign_root: Path) -> Path | None:
    terminal = campaign_root / "validation-queue/validationd-terminal.json"
    if not terminal.exists():
        return None
    if terminal.is_symlink() or not terminal.is_file():
        raise ArchitectureError("VALIDATION_TERMINAL_PATH_INVALID")
    payload = read_json(terminal, None, root=campaign_root)
    if not isinstance(payload, dict):
        raise ArchitectureError("VALIDATION_TERMINAL_EVIDENCE_INVALID")
    archive_root = campaign_root / "validation-queue/archive"
    ensure_private_directory(archive_root, root=campaign_root)
    stamp = iso_utc().replace(":", "").replace("-", "").replace(".", "")
    archive = archive_root / f"validationd-terminal-{stamp}.json"
    atomic_json(
        archive,
        {
            "schema_version": 1,
            "archived_at_utc": iso_utc(),
            "source_path": str(terminal),
            "terminal": payload,
        },
        root=campaign_root,
    )
    return archive


def _clear_preserved_validationd_terminal(
    campaign_root: Path,
    archive: Path | None,
) -> None:
    if archive is None:
        return
    terminal = campaign_root / "validation-queue/validationd-terminal.json"
    terminal.unlink()
    parent = os.open(terminal.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(parent)
    finally:
        os.close(parent)


def validate_queue(payload: Any) -> None:
    if not isinstance(payload, dict) or not isinstance(payload.get("items"), list):
        raise ArchitectureError("VALIDATION_QUEUE_INVALID")
    seen: set[str] = set()
    for row in payload["items"]:
        if not isinstance(row, dict):
            raise ArchitectureError("VALIDATION_ITEM_INVALID")
        item_id = str(row.get("item_id") or "")
        if not item_id or item_id in seen:
            raise ArchitectureError("VALIDATION_ITEM_ID_INVALID")
        seen.add(item_id)
        command = row.get("command")
        if not isinstance(command, list) or not command or not str(command[0]).startswith("/"):
            raise ArchitectureError(f"VALIDATION_COMMAND_NOT_ABSOLUTE:{item_id}")
        timeout = row.get("timeout_seconds")
        if not isinstance(timeout, int) or timeout <= 0 or timeout > 7200:
            raise ArchitectureError(f"VALIDATION_TIMEOUT_INVALID:{item_id}")
        if row.get("auto_execute") is True and any(row.get(key) is True for key in ("operator_required", "auth_required", "market_required")):
            raise ArchitectureError(f"UNSAFE_AUTO_VALIDATION_ITEM:{item_id}")
    if int(payload.get("schema_version") or 0) >= 2:
        source_head = str(payload.get("source_head") or "")
        source_digest = str(payload.get("runtime_source_digest") or "")
        if len(source_head) != 40 or any(char not in "0123456789abcdef" for char in source_head.lower()):
            raise ArchitectureError("VALIDATION_QUEUE_SOURCE_HEAD_INVALID")
        if len(source_digest) != 64 or any(char not in "0123456789abcdef" for char in source_digest.lower()):
            raise ArchitectureError("VALIDATION_QUEUE_SOURCE_DIGEST_INVALID")
    if int(payload.get("schema_version") or 0) >= 3:
        tree_digest = str(payload.get("validation_tree_digest") or "")
        if len(tree_digest) != 64 or any(char not in "0123456789abcdef" for char in tree_digest.lower()):
            raise ArchitectureError("VALIDATION_QUEUE_TREE_DIGEST_INVALID")


def _git_paths(*args: str) -> list[str]:
    completed = subprocess.run(
        ["git", *args],
        cwd="/root/nse-trading-engine",
        text=True,
        capture_output=True,
        timeout=30,
        check=False,
    )
    if completed.returncode != 0:
        raise ArchitectureError("VALIDATION_GIT_PATH_QUERY_FAILED")
    return sorted({line.strip() for line in completed.stdout.splitlines() if line.strip()})


def _excluded_workspace_path(relative: str) -> bool:
    return relative in WORKSPACE_EXCLUSIONS or relative.startswith(WORKSPACE_EXCLUDED_PREFIXES)


def _qualification_workspace_issues() -> list[str]:
    changed = set(_git_paths("diff", "--name-only", "--"))
    changed.update(_git_paths("diff", "--cached", "--name-only", "--"))
    changed.update(_git_paths("ls-files", "--others", "--exclude-standard"))
    return sorted(path for path in changed if not _excluded_workspace_path(path))


def validation_tree_digest() -> str:
    digest = hashlib.sha256()
    repository = Path("/root/nse-trading-engine")
    tracked = _git_paths("ls-files")
    included = 0
    for relative in tracked:
        if _excluded_workspace_path(relative) or relative == ".env" or "/.env" in relative:
            continue
        path = repository / relative
        if path.is_symlink():
            raise ArchitectureError(f"VALIDATION_TREE_SYMLINK_REFUSED:{relative}")
        if not path.is_file():
            raise ArchitectureError(f"VALIDATION_TREE_FILE_MISSING:{relative}")
        digest.update(relative.encode("utf-8") + b"\0")
        digest.update(hashlib.sha256(path.read_bytes()).digest())
        included += 1
    if included == 0:
        raise ArchitectureError("VALIDATION_TREE_EMPTY")
    return digest.hexdigest()


def validate_queue_source_binding(
    payload: dict[str, Any],
    *,
    current_head: str | None = None,
    current_digest: str | None = None,
    current_validation_tree_digest: str | None = None,
    workspace_issues: list[str] | None = None,
) -> dict[str, Any]:
    expected_head = str(payload.get("source_head") or "")
    expected_digest = str(payload.get("runtime_source_digest") or "")
    expected_tree_digest = str(payload.get("validation_tree_digest") or "")
    actual_head = current_head if current_head is not None else _git_head()
    actual_digest = current_digest if current_digest is not None else runtime_source_digest()
    actual_tree_digest = (
        current_validation_tree_digest
        if current_validation_tree_digest is not None
        else validation_tree_digest()
    )
    actual_workspace_issues = (
        list(workspace_issues)
        if workspace_issues is not None
        else _qualification_workspace_issues()
    )
    blockers: list[str] = []
    if not expected_head or expected_head != actual_head:
        blockers.append("VALIDATION_QUEUE_SOURCE_HEAD_MISMATCH")
    if not expected_digest or expected_digest != actual_digest:
        blockers.append("VALIDATION_QUEUE_SOURCE_DIGEST_MISMATCH")
    if not expected_tree_digest or expected_tree_digest != actual_tree_digest:
        blockers.append("VALIDATION_QUEUE_TREE_DIGEST_MISMATCH")
    if actual_workspace_issues:
        blockers.append("VALIDATION_QUEUE_WORKSPACE_DIRTY")
    return {
        "ok": not blockers,
        "blockers": blockers,
        "expected_head": expected_head,
        "actual_head": actual_head,
        "expected_runtime_source_digest": expected_digest,
        "actual_runtime_source_digest": actual_digest,
        "expected_validation_tree_digest": expected_tree_digest,
        "actual_validation_tree_digest": actual_tree_digest,
        "workspace_issues": actual_workspace_issues,
    }


def _prerequisites_met(item: dict[str, Any], completed_states: set[str]) -> bool:
    return all(str(value) in completed_states for value in item.get("prerequisites", []))


def mark_interrupted_validations_failed(queue: dict[str, Any], *, now: str | None = None) -> list[str]:
    """Fail closed when a prior queue owner disappeared mid-command.

    The advisory lock is held for the complete child lifetime.  Therefore a
    RUNNING row observed by a newly acquired owner cannot still have a managed
    queue process behind it.
    """
    interrupted: list[str] = []
    finished = now or iso_utc()
    for row in queue.get("items", []):
        if isinstance(row, dict) and row.get("status") == "RUNNING":
            row["status"] = "FAILED"
            row["failure_reason"] = "VALIDATION_PROCESS_INTERRUPTED"
            row["finished_at_utc"] = finished
            row["result_state"] = row.get("state_on_fail") or "VALIDATION_FAILED"
            interrupted.append(str(row.get("item_id") or "UNKNOWN"))
    if interrupted:
        queue["updated_at_utc"] = finished
    return interrupted


def _git_head() -> str:
    return subprocess.check_output(
        ["git", "rev-parse", "HEAD"],
        cwd="/root/nse-trading-engine",
        text=True,
        timeout=15,
    ).strip()


def build_validation_run_evidence(
    *,
    command: list[str],
    log_path: Path,
    returncode: int,
    timed_out: bool,
    source_head_before: str,
    source_head_after: str,
    source_digest_before: str,
    source_digest_after: str,
    validation_tree_digest_before: str,
    validation_tree_digest_after: str,
    qualification_workspace_issues_after: list[str],
    finished_at_utc: str,
) -> dict[str, Any]:
    try:
        with log_path.open("rb") as handle:
            handle.seek(max(0, log_path.stat().st_size - 16_384))
            tail = handle.read(16_384).decode("utf-8", errors="replace")
    except OSError as exc:
        raise ArchitectureError("VALIDATION_LOG_UNAVAILABLE") from exc
    lines = [line.strip() for line in tail.splitlines() if line.strip()]
    summary = lines[-1] if lines else ""
    source_unchanged = (
        source_head_before == source_head_after
        and source_digest_before == source_digest_after
        and validation_tree_digest_before == validation_tree_digest_after
        and not qualification_workspace_issues_after
    )
    effective_returncode = returncode if source_unchanged else 125
    return {
        "command": command,
        "exit_code": effective_returncode,
        "process_exit_code": returncode,
        "timed_out": timed_out,
        "summary": summary,
        "source_head": source_head_after,
        "runtime_source_digest": source_digest_after,
        "source_head_before": source_head_before,
        "runtime_source_digest_before": source_digest_before,
        "validation_tree_digest": validation_tree_digest_after,
        "validation_tree_digest_before": validation_tree_digest_before,
        "qualification_workspace_issues_after": qualification_workspace_issues_after,
        "source_unchanged": source_unchanged,
        "log_path": str(log_path.resolve()),
        "log_sha256": sha256_file(log_path),
        "finished_at_utc": finished_at_utc,
    }


def _remove_stale_queue_owned_output(selected: dict[str, Any], evidence_root: Path) -> None:
    if selected.get("item_id") != "final_reconciliation":
        return
    command = list(selected.get("command") or [])
    try:
        output_arg = command[command.index("--output") + 1]
    except (ValueError, IndexError):
        raise ArchitectureError("VALIDATION_RECONCILIATION_OUTPUT_ARG_MISSING")
    output_path = Path(str(output_arg))
    try:
        output_path.resolve(strict=False).relative_to(evidence_root.resolve(strict=False))
    except ValueError as exc:
        raise ArchitectureError("VALIDATION_RECONCILIATION_OUTPUT_NOT_QUEUE_OWNED") from exc
    if output_path.exists() or output_path.is_symlink():
        if output_path.is_dir():
            raise ArchitectureError("VALIDATION_RECONCILIATION_OUTPUT_IS_DIRECTORY")
        output_path.unlink()


def run_next_market_independent(
    *,
    queue_path: Path = QUEUE_PATH,
    completed_states: set[str] | None = None,
) -> dict[str, Any]:
    completed_states = completed_states or set()
    ensure_private_directory(LOCK_PATH.parent, root=CAMPAIGN_ROOT)
    descriptor = os.open(LOCK_PATH, os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0), 0o600)
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError as exc:
        os.close(descriptor)
        raise ArchitectureError("VALIDATION_QUEUE_ALREADY_RUNNING") from exc
    try:
        queue = read_json(queue_path, {}, root=CAMPAIGN_ROOT)
        validate_queue(queue)
        interrupted = mark_interrupted_validations_failed(queue)
        if interrupted:
            atomic_json(queue_path, queue, root=CAMPAIGN_ROOT)
            return {
                "status": "FAILED",
                "reason": "INTERRUPTED_VALIDATION_DETECTED",
                "items": interrupted,
                "result_state": "VALIDATION_FAILED",
            }
        binding = validate_queue_source_binding(queue)
        if not binding["ok"]:
            queue["status"] = "SOURCE_INVALIDATED"
            queue["source_binding"] = binding
            queue["updated_at_utc"] = iso_utc()
            atomic_json(queue_path, queue, root=CAMPAIGN_ROOT)
            return {
                "status": "FAILED",
                "reason": "VALIDATION_QUEUE_SOURCE_BINDING_MISMATCH",
                "blockers": binding["blockers"],
                "result_state": "SOURCE_INVALIDATED",
            }
        selected = None
        for row in queue["items"]:
            if row.get("status") == "PENDING" and row.get("auto_execute") is True and _prerequisites_met(row, completed_states):
                selected = row
                break
        if selected is None:
            return {"status": "NO_ELIGIBLE_MARKET_INDEPENDENT_VALIDATION"}
        evidence_root = Path(selected["evidence_path"])
        ensure_private_directory(evidence_root, root=CAMPAIGN_ROOT)
        selected["status"] = "RUNNING"
        selected["attempts"] = int(selected.get("attempts") or 0) + 1
        selected["started_at_utc"] = iso_utc()
        source_head_before = _git_head()
        source_digest_before = runtime_source_digest()
        validation_tree_digest_before = validation_tree_digest()
        queue["updated_at_utc"] = iso_utc()
        atomic_json(queue_path, queue, root=CAMPAIGN_ROOT)
        log_path = evidence_root / "command.log"
        exit_path = evidence_root / "exit.json"
        _remove_stale_queue_owned_output(selected, evidence_root)
        with log_path.open("w", encoding="utf-8") as log:
            os.chmod(log_path, 0o600)
            try:
                completed = subprocess.run(
                    selected["command"],
                    cwd="/root/nse-trading-engine",
                    stdout=log,
                    stderr=subprocess.STDOUT,
                    timeout=int(selected["timeout_seconds"]),
                    check=False,
                )
                returncode = completed.returncode
                timed_out = False
            except subprocess.TimeoutExpired:
                returncode = 124
                timed_out = True
            log.flush()
            os.fsync(log.fileno())
        finished_at_utc = iso_utc()
        evidence = build_validation_run_evidence(
            command=list(selected["command"]),
            log_path=log_path,
            returncode=returncode,
            timed_out=timed_out,
            source_head_before=source_head_before,
            source_head_after=_git_head(),
            source_digest_before=source_digest_before,
            source_digest_after=runtime_source_digest(),
            validation_tree_digest_before=validation_tree_digest_before,
            validation_tree_digest_after=validation_tree_digest(),
            qualification_workspace_issues_after=_qualification_workspace_issues(),
            finished_at_utc=finished_at_utc,
        )
        effective_returncode = int(evidence["exit_code"])
        selected["status"] = "PASSED" if effective_returncode == 0 else "FAILED"
        selected["finished_at_utc"] = finished_at_utc
        selected["returncode"] = effective_returncode
        selected["timed_out"] = timed_out
        selected["result_state"] = selected["state_on_pass"] if effective_returncode == 0 else selected["state_on_fail"]
        atomic_json(exit_path, evidence, root=CAMPAIGN_ROOT)
        queue["updated_at_utc"] = iso_utc()
        atomic_json(queue_path, queue, root=CAMPAIGN_ROOT)
        return {"status": selected["status"], "item_id": selected["item_id"], "returncode": effective_returncode, "result_state": selected["result_state"]}
    finally:
        fcntl.flock(descriptor, fcntl.LOCK_UN)
        os.close(descriptor)
