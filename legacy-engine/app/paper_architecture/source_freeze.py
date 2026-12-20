from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

from .common import (
    ArchitectureError,
    CAMPAIGN_ROOT,
    PAPER_SAFETY,
    REPOSITORY_ROOT,
    atomic_json,
    iso_utc,
    parse_timestamp,
    require_external_path,
    require_paper_safety,
    runtime_source_digest,
    sha256_file,
)


REPOSITORY = REPOSITORY_ROOT
CANONICAL_FULL_PYTEST_COMMAND = [
    "/root/nse-trading-engine/venv/bin/python",
    "-m",
    "pytest",
    "-q",
]
SAFE_RELEASE_REGRESSION_SCHEMA = "safe-release-regression-suite.v1"
SAFE_RELEASE_REGRESSION_SUITE = "SAFE_RELEASE_REGRESSION_SUITE"
SAFE_RELEASE_EXCLUSIONS = frozenset(
    {
        "tests/test_nse67_operations.py",
        "tests/test_nse68_daily_start.py",
        "tests/test_phase4_batch_a_source_safety.py",
        "tests/test_phase4_batch_b_source_safety.py",
        "tests/test_phase4_batch_c_source_safety.py",
        "tests/test_phase4_batch_d_source_safety.py",
        "tests/test_phase5_source_safety.py",
        "tests/test_provider_intelligence_storage.py",
        "tests/test_zerodha_auth_permanent_flow.py",
        "tests/test_zerodha_guided_auth.py",
        "tests/test_zerodha_token_setup.py",
    }
)
CANDIDATE_TAG_PATTERN = re.compile(r"^paper-burn-in-candidate-r([1-9][0-9]*)$")
PREPARED_TAG_PATTERN = re.compile(r"^supervised-paper-burn-in-prepared-r([1-9][0-9]*)$")


def import_safe_release_evidence(
    *,
    report_path: Path,
    log_path: Path,
    binding_path: Path,
    output_path: Path,
    repository: Path = REPOSITORY,
) -> dict[str, Any]:
    """Import independently preserved, human-readable certification proof.

    This is deliberately strict: all result fields and exclusions are parsed
    from the real certification report, while commit/digest binding comes
    from the current repository and the immutable commit-bound report.
    Inputs are copied into the private campaign root so normal validation can
    hash and contain them without trusting external paths.
    """
    paths = [Path(report_path), Path(log_path), Path(binding_path)]
    raw: list[str] = []
    for path in paths:
        if not path.is_file() or path.is_symlink():
            raise ArchitectureError("SAFE_RELEASE_INPUT_UNAVAILABLE")
        raw.append(path.read_text(encoding="utf-8", errors="strict"))
    report, log, binding = raw
    if "broad_result=PASS;" not in report:
        raise ArchitectureError("SAFE_RELEASE_INPUT_RESULT_INVALID")

    result_match = re.search(
        r"broad_result=PASS; exit=(\d+); (\d+) passed; failed=(\d+); errors=(\d+); skipped=(\d+); xfail=(\d+)",
        report,
    )
    if not result_match:
        raise ArchitectureError("SAFE_RELEASE_INPUT_RESULT_MISSING")
    exit_code, passed, failed, errors, skipped, xfail = (int(v) for v in result_match.groups())
    binding_passed = re.search(r"SAFE_RELEASE_PASSED=(\d+)", binding)
    if not binding_passed or int(binding_passed.group(1)) != passed:
        raise ArchitectureError("SAFE_RELEASE_INPUT_RESULT_INVALID")
    command_match = re.search(r"^broad_command=(.+)$", report, re.MULTILINE)
    head_match = re.search(r"R21_8_[0-9]+_COMMIT=([0-9a-f]{40})", binding)
    if not head_match:
        raise ArchitectureError("SAFE_RELEASE_INPUT_COMMIT_MISSING")
    expected_head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repository, text=True, timeout=15).strip()
    if head_match.group(1) != expected_head:
        raise ArchitectureError("SAFE_RELEASE_INPUT_COMMIT_MISMATCH")
    if str(passed) not in log or "passed" not in log:
        raise ArchitectureError("SAFE_RELEASE_INPUT_LOG_RESULT_MISSING")

    exclusion_pairs = re.findall(r"^exclusion_\d+=(.+)$", report, re.MULTILINE)
    if len(exclusion_pairs) != len(SAFE_RELEASE_EXCLUSIONS) or set(exclusion_pairs) != SAFE_RELEASE_EXCLUSIONS:
        raise ArchitectureError("SAFE_RELEASE_INPUT_EXCLUSIONS_INVALID")
    digest = runtime_source_digest()
    destination = CAMPAIGN_ROOT / "reports" / "safe-release-import"
    destination.mkdir(parents=True, exist_ok=True, mode=0o700)
    evidence_sources: list[dict[str, str]] = []
    for source in paths:
        target = destination / source.name
        shutil.copyfile(source, target)
        target.chmod(0o600)
        evidence_sources.append({"path": str(target), "sha256": sha256_file(target)})
    payload = {
        "schema_version": SAFE_RELEASE_REGRESSION_SCHEMA,
        "suite_type": SAFE_RELEASE_REGRESSION_SUITE,
        "suite_name": SAFE_RELEASE_REGRESSION_SUITE,
        "result": "PASS",
        "passed": passed,
        "failed": failed,
        "errors": errors,
        "skipped": skipped,
        "xfail": xfail,
        "exit_code": exit_code,
        "exclusions": sorted(exclusion_pairs),
        "FULL_REPOSITORY_SUITE_SAFE": "NO",
        "SAFE_RELEASE_REGRESSION_SUITE_SAFE": "YES",
        "source_head": expected_head,
        "runtime_source_digest": digest,
        "source_unchanged": True,
        "command": command_match.group(1).strip() if command_match else "UNAVAILABLE_IN_PRESERVED_ARTIFACT",
        "evidence_sources": evidence_sources,
        "evidence_import": "SUPPORTED_REAL_ARTIFACT_IMPORT",
    }
    atomic_json(output_path, payload, root=CAMPAIGN_ROOT)
    return payload


def import_safe_release_raw_evidence(
    *, command_path: Path, log_path: Path, exit_path: Path, exclusions_path: Path,
    output_path: Path, repository: Path = REPOSITORY,
) -> dict[str, Any]:
    """Build canonical SAFE_RELEASE evidence directly from raw artifacts."""
    inputs = [Path(command_path), Path(log_path), Path(exit_path), Path(exclusions_path)]
    for path in inputs:
        if not path.is_file() or path.is_symlink():
            raise ArchitectureError("SAFE_RELEASE_RAW_INPUT_UNAVAILABLE")
    command_text = inputs[0].read_text(encoding="utf-8").strip()
    log_text = inputs[1].read_text(encoding="utf-8", errors="strict")
    exit_text = inputs[2].read_text(encoding="utf-8").strip()
    exclusions = inputs[3].read_text(encoding="utf-8").splitlines()
    try:
        import shlex
        tokens = shlex.split(command_text)
    except ValueError as exc:
        raise ArchitectureError("SAFE_RELEASE_RAW_COMMAND_INVALID") from exc
    try:
        exit_code = int(exit_text)
    except ValueError as exc:
        raise ArchitectureError("SAFE_RELEASE_RAW_EXIT_INVALID") from exc
    if exit_text != str(exit_code) or exit_code != 0:
        raise ArchitectureError("SAFE_RELEASE_RAW_EXIT_NONZERO")
    pytest_index = next((i for i, token in enumerate(tokens) if token.endswith("pytest")), -1)
    ignores = [token.split("=", 1)[1] for token in tokens if token.startswith("--ignore=")]
    if pytest_index < 0 or "tests" not in tokens[pytest_index + 1 :]:
        raise ArchitectureError("SAFE_RELEASE_RAW_COMMAND_SCOPE_INVALID")
    if len(ignores) != len(set(ignores)) or set(ignores) != SAFE_RELEASE_EXCLUSIONS:
        raise ArchitectureError("SAFE_RELEASE_RAW_EXCLUSIONS_INVALID")
    if len(exclusions) != len(SAFE_RELEASE_EXCLUSIONS) or len(set(exclusions)) != len(exclusions) or set(exclusions) != SAFE_RELEASE_EXCLUSIONS:
        raise ArchitectureError("SAFE_RELEASE_RAW_EXCLUSIONS_INVALID")
    summary_re = re.compile(r"^\s*(?P<passed>\d+) passed(?:,\s*(?P<failed>\d+) failed)?(?:,\s*(?P<errors>\d+) errors?)?(?:,\s*(?P<skipped>\d+) skipped)?(?:,\s*(?P<xfail>\d+) xfails?)?(?:,\s*\d+ warnings?)?\s+in\s+.+$", re.MULTILINE)
    summaries = list(summary_re.finditer(log_text))
    if len(summaries) != 1:
        raise ArchitectureError("SAFE_RELEASE_RAW_SUMMARY_AMBIGUOUS")
    match = summaries[0]
    values = {key: int(match.group(key) or 0) for key in ("passed", "failed", "errors", "skipped", "xfail")}
    if values["passed"] <= 0 or any(values[key] != 0 for key in ("failed", "errors", "skipped", "xfail")):
        raise ArchitectureError("SAFE_RELEASE_RAW_SUMMARY_NOT_PASS")
    identity = git_identity(repository)
    digest = runtime_source_digest()
    destination = CAMPAIGN_ROOT / "reports" / "safe-release-raw-import"
    destination.mkdir(parents=True, exist_ok=True, mode=0o700)
    sources: list[dict[str, str]] = []
    for source in inputs:
        target = destination / source.name
        shutil.copyfile(source, target)
        target.chmod(0o600)
        sources.append({"path": str(target), "sha256": sha256_file(target)})
    payload = {"schema_version": SAFE_RELEASE_REGRESSION_SCHEMA, "suite_type": SAFE_RELEASE_REGRESSION_SUITE, "suite_name": SAFE_RELEASE_REGRESSION_SUITE, "result": "PASS", **values, "exit_code": 0, "exclusions": sorted(SAFE_RELEASE_EXCLUSIONS), "FULL_REPOSITORY_SUITE_SAFE": "NO", "SAFE_RELEASE_REGRESSION_SUITE_SAFE": "YES", "source_head": identity["head"], "runtime_source_digest": digest, "source_unchanged": True, "evidence_sources": sources, "evidence_import": "SUPPORTED_RAW_ARTIFACT_IMPORT", "imported_at_utc": iso_utc()}
    blockers = _safe_release_regression_evidence_blockers(payload, expected_head=identity["head"], expected_digest=digest)
    if blockers:
        raise ArchitectureError("SAFE_RELEASE_RAW_OUTPUT_INVALID:" + ",".join(blockers))
    atomic_json(output_path, payload, root=CAMPAIGN_ROOT)
    return payload


def next_candidate_tags(existing_tags: list[str]) -> tuple[str, str]:
    revisions: list[int] = []
    for value in existing_tags:
        for pattern in (CANDIDATE_TAG_PATTERN, PREPARED_TAG_PATTERN):
            match = pattern.fullmatch(str(value).strip())
            if match:
                revisions.append(int(match.group(1)))
    revision = max(revisions, default=0) + 1
    return (
        f"paper-burn-in-candidate-r{revision}",
        f"supervised-paper-burn-in-prepared-r{revision}",
    )


def _source_freeze_tag_plan(tags_at_head: list[str], existing_tags: list[str]) -> dict[str, Any]:
    """Plan an immutable pair and recover one-sided tag creation safely."""
    at_head = set(tags_at_head)
    existing = set(existing_tags)
    candidate_revisions = {
        int(match.group(1))
        for tag in at_head
        if (match := CANDIDATE_TAG_PATTERN.fullmatch(tag))
    }
    prepared_revisions = {
        int(match.group(1))
        for tag in at_head
        if (match := PREPARED_TAG_PATTERN.fullmatch(tag))
    }
    paired = candidate_revisions & prepared_revisions
    if paired:
        revision = max(paired)
        return {
            "candidate_tag": f"paper-burn-in-candidate-r{revision}",
            "prepared_tag": f"supervised-paper-burn-in-prepared-r{revision}",
            "create_tags": [],
        }
    for revision in sorted(candidate_revisions | prepared_revisions, reverse=True):
        candidate_tag = f"paper-burn-in-candidate-r{revision}"
        prepared_tag = f"supervised-paper-burn-in-prepared-r{revision}"
        if candidate_tag in at_head and prepared_tag not in existing:
            return {
                "candidate_tag": candidate_tag,
                "prepared_tag": prepared_tag,
                "create_tags": [prepared_tag],
            }
        if prepared_tag in at_head and candidate_tag not in existing:
            return {
                "candidate_tag": candidate_tag,
                "prepared_tag": prepared_tag,
                "create_tags": [candidate_tag],
            }
    candidate_tag, prepared_tag = next_candidate_tags(list(existing))
    return {
        "candidate_tag": candidate_tag,
        "prepared_tag": prepared_tag,
        "create_tags": [candidate_tag, prepared_tag],
    }


def _full_pytest_evidence_blockers(
    evidence: Any,
    *,
    expected_head: str,
    expected_digest: str,
) -> list[str]:
    if not isinstance(evidence, dict):
        return ["FULL_PYTEST_EVIDENCE_MISSING"]
    blockers: list[str] = []
    if evidence.get("command") != CANONICAL_FULL_PYTEST_COMMAND:
        blockers.append("FULL_PYTEST_COMMAND_NOT_CANONICAL")
    if evidence.get("exit_code") != 0:
        blockers.append("FULL_PYTEST_EXIT_NONZERO")
    summary = str(evidence.get("summary") or "").strip()
    if not summary or "passed" not in summary.lower():
        blockers.append("FULL_PYTEST_SUMMARY_INVALID")
    if evidence.get("source_head") != expected_head:
        blockers.append("FULL_PYTEST_SOURCE_HEAD_MISMATCH")
    if evidence.get("runtime_source_digest") != expected_digest:
        blockers.append("FULL_PYTEST_SOURCE_DIGEST_MISMATCH")
    if evidence.get("source_unchanged") is not True:
        blockers.append("FULL_PYTEST_SOURCE_CHANGED_DURING_RUN")
    if parse_timestamp(evidence.get("finished_at_utc")) is None:
        blockers.append("FULL_PYTEST_FINISH_TIME_INVALID")
    raw_log_path = str(evidence.get("log_path") or "")
    expected_log_digest = str(evidence.get("log_sha256") or "")
    try:
        log_path = require_external_path(Path(raw_log_path), root=CAMPAIGN_ROOT)
        if not log_path.is_file() or log_path.is_symlink():
            raise ArchitectureError("FULL_PYTEST_LOG_UNSAFE")
        if len(expected_log_digest) != 64 or sha256_file(log_path) != expected_log_digest:
            blockers.append("FULL_PYTEST_LOG_DIGEST_MISMATCH")
        else:
            with log_path.open("rb") as handle:
                handle.seek(max(0, log_path.stat().st_size - 16_384))
                tail = handle.read(16_384).decode("utf-8", errors="replace")
            if summary not in tail:
                blockers.append("FULL_PYTEST_SUMMARY_NOT_IN_LOG")
    except (ArchitectureError, OSError, ValueError):
        blockers.append("FULL_PYTEST_LOG_UNAVAILABLE")
    return sorted(set(blockers))


def _strict_int(value: Any) -> bool:
    return type(value) is int


def _safe_release_source_proof_blockers(evidence: dict[str, Any]) -> list[str]:
    sources = evidence.get("evidence_sources")
    if not isinstance(sources, list) or not sources:
        return ["SAFE_RELEASE_EVIDENCE_SOURCE_PROOF_MISSING"]
    blockers: list[str] = []
    seen: set[str] = set()
    for index, source in enumerate(sources):
        if not isinstance(source, dict):
            blockers.append(f"SAFE_RELEASE_EVIDENCE_SOURCE_INVALID:{index}")
            continue
        raw_path = str(source.get("path") or "")
        expected_sha = str(source.get("sha256") or "")
        if not raw_path or len(expected_sha) != 64:
            blockers.append(f"SAFE_RELEASE_EVIDENCE_SOURCE_INVALID:{index}")
            continue
        if raw_path in seen:
            blockers.append(f"SAFE_RELEASE_EVIDENCE_SOURCE_DUPLICATE:{raw_path}")
            continue
        seen.add(raw_path)
        try:
            path = require_external_path(Path(raw_path), root=CAMPAIGN_ROOT)
            if not path.is_file() or path.is_symlink():
                raise ArchitectureError("SAFE_RELEASE_EVIDENCE_SOURCE_UNSAFE")
            if sha256_file(path) != expected_sha:
                blockers.append(f"SAFE_RELEASE_EVIDENCE_SOURCE_HASH_MISMATCH:{raw_path}")
        except (ArchitectureError, OSError, ValueError):
            blockers.append(f"SAFE_RELEASE_EVIDENCE_SOURCE_UNAVAILABLE:{raw_path or 'UNKNOWN'}")
    return blockers


def _safe_release_regression_evidence_blockers(
    evidence: Any,
    *,
    expected_head: str,
    expected_digest: str,
) -> list[str]:
    if not isinstance(evidence, dict):
        return ["SAFE_RELEASE_EVIDENCE_MISSING"]
    blockers: list[str] = []
    if evidence.get("schema_version") != SAFE_RELEASE_REGRESSION_SCHEMA:
        blockers.append("SAFE_RELEASE_SCHEMA_UNSUPPORTED")
    if evidence.get("suite_type") != SAFE_RELEASE_REGRESSION_SUITE:
        blockers.append("SAFE_RELEASE_SUITE_TYPE_INVALID")
    if evidence.get("suite_name") != SAFE_RELEASE_REGRESSION_SUITE:
        blockers.append("SAFE_RELEASE_SUITE_NAME_INVALID")
    if evidence.get("result") != "PASS":
        blockers.append("SAFE_RELEASE_RESULT_NOT_PASS")
    passed = evidence.get("passed")
    if not _strict_int(passed) or passed <= 0:
        blockers.append("SAFE_RELEASE_PASSED_INVALID")
    for field, code in (
        ("exit_code", "SAFE_RELEASE_EXIT_NONZERO"),
        ("failed", "SAFE_RELEASE_FAILED_NONZERO"),
        ("errors", "SAFE_RELEASE_ERRORS_NONZERO"),
        ("skipped", "SAFE_RELEASE_SKIPPED_NONZERO"),
        ("xfail", "SAFE_RELEASE_XFAIL_NONZERO"),
    ):
        value = evidence.get(field)
        if not _strict_int(value) or value != 0:
            blockers.append(code)
    exclusions = evidence.get("exclusions")
    if not isinstance(exclusions, list) or not all(isinstance(item, str) for item in exclusions):
        blockers.append("SAFE_RELEASE_EXCLUSIONS_INVALID")
    else:
        exclusion_set = set(exclusions)
        if len(exclusions) != len(exclusion_set):
            blockers.append("SAFE_RELEASE_EXCLUSIONS_DUPLICATE")
        missing = sorted(SAFE_RELEASE_EXCLUSIONS - exclusion_set)
        extra = sorted(exclusion_set - SAFE_RELEASE_EXCLUSIONS)
        if missing:
            blockers.append("SAFE_RELEASE_EXCLUSIONS_MISSING:" + ",".join(missing))
        if extra:
            blockers.append("SAFE_RELEASE_EXCLUSIONS_EXTRA:" + ",".join(extra))
    if evidence.get("FULL_REPOSITORY_SUITE_SAFE") != "NO":
        blockers.append("FULL_REPOSITORY_SUITE_SAFETY_CLAIM_INVALID")
    if evidence.get("SAFE_RELEASE_REGRESSION_SUITE_SAFE") != "YES":
        blockers.append("SAFE_RELEASE_SUITE_SAFETY_CLAIM_INVALID")
    if evidence.get("source_head") != expected_head:
        blockers.append("SAFE_RELEASE_SOURCE_HEAD_MISMATCH")
    if evidence.get("runtime_source_digest") != expected_digest:
        blockers.append("SAFE_RELEASE_SOURCE_DIGEST_MISMATCH")
    if evidence.get("source_unchanged") is not True:
        blockers.append("SAFE_RELEASE_SOURCE_CHANGED_DURING_RUN")
    if "finished_at_utc" in evidence and parse_timestamp(evidence.get("finished_at_utc")) is None:
        blockers.append("SAFE_RELEASE_FINISH_TIME_INVALID")
    blockers.extend(_safe_release_source_proof_blockers(evidence))
    return sorted(set(blockers))


def _source_freeze_test_evidence_blockers(
    *,
    full_pytest: Any,
    safe_release_regression_suite: Any,
    expected_head: str,
    expected_digest: str,
) -> tuple[str, list[str]]:
    has_legacy = isinstance(full_pytest, dict) and bool(full_pytest)
    has_safe = isinstance(safe_release_regression_suite, dict) and bool(safe_release_regression_suite)
    if has_legacy and has_safe:
        return "AMBIGUOUS_TEST_EVIDENCE", ["SOURCE_FREEZE_TEST_EVIDENCE_AMBIGUOUS"]
    if has_safe:
        return SAFE_RELEASE_REGRESSION_SUITE, _safe_release_regression_evidence_blockers(
            safe_release_regression_suite,
            expected_head=expected_head,
            expected_digest=expected_digest,
        )
    return "FULL_PYTEST", _full_pytest_evidence_blockers(
        full_pytest,
        expected_head=expected_head,
        expected_digest=expected_digest,
    )


def git_identity(repository: Path = REPOSITORY) -> dict[str, Any]:
    head = subprocess.check_output(
        ["git", "rev-parse", "HEAD"], cwd=repository, text=True, timeout=15
    ).strip()
    tags = subprocess.check_output(
        ["git", "tag", "--points-at", "HEAD"], cwd=repository, text=True, timeout=15
    ).splitlines()
    return {"head": head, "tags_at_head": sorted(tag for tag in tags if tag)}


def _reconciliation_blockers(reconciliation: Any) -> list[str]:
    if not isinstance(reconciliation, dict):
        return ["RECONCILIATION_EVIDENCE_MISSING"]
    blockers: list[str] = []
    if reconciliation.get("primary_verdict") != "READY_CANONICAL_ACTIVE":
        blockers.append("RECONCILIATION_NOT_READY_CANONICAL_ACTIVE")
    issues = reconciliation.get("issue_codes") if "issue_codes" in reconciliation else reconciliation.get("issues")
    if issues not in ([], ()):
        blockers.append("RECONCILIATION_ISSUES_PRESENT")
    position_counts = reconciliation.get("position_counts")
    position_counts = position_counts if isinstance(position_counts, dict) else {}
    for key in ("OPEN", "EXIT_PENDING"):
        if position_counts.get(key) != 0:
            blockers.append(f"UNEXPECTED_{key}_POSITIONS")
    if position_counts.get("TOTAL_ORDERS") != 0:
        blockers.append("UNEXPECTED_ORDERS")
    return blockers


def _source_freeze_worktree_blockers(repository: Path = REPOSITORY) -> list[str]:
    completed = subprocess.run(
        ["git", "status", "--porcelain=v1", "--untracked-files=all"],
        cwd=repository,
        text=True,
        capture_output=True,
        timeout=30,
        check=False,
    )
    if completed.returncode != 0:
        return ["SOURCE_FREEZE_WORKTREE_STATUS_UNAVAILABLE"]
    allowed_exact = {"docs/PERMANENT_BROWSER_ACCESS.md"}
    blockers: list[str] = []
    for line in completed.stdout.splitlines():
        path = line[3:].strip() if len(line) >= 4 else ""
        if path in allowed_exact or path.startswith(("data/", "logs/")):
            continue
        blockers.append(f"SOURCE_FREEZE_WORKTREE_PATH:{path or 'UNKNOWN'}")
    return sorted(set(blockers))


def create_next_source_freeze(
    *,
    full_pytest: dict[str, Any],
    safe_release_regression_suite: dict[str, Any] | None = None,
    reconciliation: dict[str, Any],
    output_path: Path,
    repository: Path = REPOSITORY,
) -> dict[str, Any]:
    """Create or recover the next paired immutable candidate tags after validation."""
    identity = git_identity(repository)
    digest = runtime_source_digest()
    blockers = _source_freeze_worktree_blockers(repository)
    _, pytest_blockers = _source_freeze_test_evidence_blockers(
        full_pytest=full_pytest,
        safe_release_regression_suite=safe_release_regression_suite,
        expected_head=identity["head"],
        expected_digest=digest,
    )
    blockers.extend(pytest_blockers)
    blockers.extend(_reconciliation_blockers(reconciliation))
    if blockers:
        raise ArchitectureError("NEXT_SOURCE_FREEZE_ADMISSION_BLOCKED:" + ",".join(sorted(set(blockers))))

    existing = subprocess.check_output(
        ["git", "tag", "--list"],
        cwd=repository,
        text=True,
        timeout=30,
    ).splitlines()
    tag_plan = _source_freeze_tag_plan(identity["tags_at_head"], existing)
    candidate_tag = str(tag_plan["candidate_tag"])
    prepared_tag = str(tag_plan["prepared_tag"])
    for tag in tag_plan["create_tags"]:
        subprocess.run(["git", "tag", str(tag)], cwd=repository, timeout=30, check=True)

    result = build_source_freeze(
        candidate_tag=candidate_tag,
        prepared_tag=prepared_tag,
        full_pytest=full_pytest,
        safe_release_regression_suite=safe_release_regression_suite,
        reconciliation=reconciliation,
        output_path=output_path,
    )
    if result.get("status") != "SOURCE_FROZEN":
        raise ArchitectureError("NEXT_SOURCE_FREEZE_VERIFICATION_FAILED")
    return result


def _tag_target(tag: str, repository: Path = REPOSITORY) -> str:
    if not str(tag or "").strip():
        return ""
    completed = subprocess.run(
        ["git", "rev-list", "-n", "1", str(tag)],
        cwd=repository,
        text=True,
        capture_output=True,
        timeout=15,
        check=False,
    )
    return completed.stdout.strip() if completed.returncode == 0 else ""


def _descendant_non_runtime_blockers(
    expected_head: str,
    actual_head: str,
    repository: Path = REPOSITORY,
) -> list[str]:
    """Permit only committed docs/tests descendants after a runtime freeze.

    The runtime digest remains the primary source invariant.  This ancestry
    check prevents an unrelated branch from being accepted merely because its
    currently tracked app/scripts bytes happen to hash identically.
    """
    ancestor = subprocess.run(
        ["git", "merge-base", "--is-ancestor", expected_head, actual_head],
        cwd=repository,
        text=True,
        capture_output=True,
        timeout=15,
        check=False,
    )
    if ancestor.returncode != 0:
        return ["SOURCE_HEAD_NOT_DESCENDANT_OF_QUALIFIED_HEAD"]
    changed = subprocess.run(
        ["git", "diff", "--name-only", f"{expected_head}..{actual_head}"],
        cwd=repository,
        text=True,
        capture_output=True,
        timeout=15,
        check=False,
    )
    if changed.returncode != 0:
        return ["SOURCE_DESCENDANT_DIFF_UNAVAILABLE"]
    blockers = []
    for raw in changed.stdout.splitlines():
        path = raw.strip()
        if path and not path.startswith(("docs/", "tests/")):
            blockers.append(f"SOURCE_DESCENDANT_RUNTIME_PATH_CHANGED:{path}")
    return sorted(set(blockers))


def build_source_freeze(
    *,
    candidate_tag: str,
    prepared_tag: str,
    full_pytest: dict[str, Any],
    safe_release_regression_suite: dict[str, Any] | None = None,
    reconciliation: dict[str, Any],
    output_path: Path | None = None,
) -> dict[str, Any]:
    identity = git_identity()
    digest = runtime_source_digest()
    blockers: list[str] = []
    if candidate_tag not in identity["tags_at_head"]:
        blockers.append("CANDIDATE_TAG_NOT_AT_HEAD")
    if prepared_tag not in identity["tags_at_head"]:
        blockers.append("PREPARED_TAG_NOT_AT_HEAD")
    test_evidence_type, pytest_blockers = _source_freeze_test_evidence_blockers(
        full_pytest=full_pytest,
        safe_release_regression_suite=safe_release_regression_suite,
        expected_head=identity["head"],
        expected_digest=digest,
    )
    if pytest_blockers:
        blockers.extend([f"{test_evidence_type}_EVIDENCE_UNBOUND", *pytest_blockers])
    blockers.extend(_reconciliation_blockers(reconciliation))
    payload = {
        "schema_version": 1,
        "status": "SOURCE_FROZEN" if not blockers else "SOURCE_FREEZE_BLOCKED",
        "created_at_utc": iso_utc(),
        "git": identity,
        "candidate_tag": candidate_tag,
        "prepared_tag": prepared_tag,
        "runtime_source_digest": digest,
        "test_evidence_type": test_evidence_type,
        "full_pytest": full_pytest,
        "safe_release_regression_suite": safe_release_regression_suite or {},
        "reconciliation": reconciliation,
        "blockers": sorted(set(blockers)),
        **PAPER_SAFETY,
    }
    if output_path is not None:
        atomic_json(output_path, payload, root=CAMPAIGN_ROOT)
    return payload


def validate_source_freeze(freeze: Any) -> dict[str, Any]:
    if not isinstance(freeze, dict):
        return {"ok": False, "blockers": ["SOURCE_FREEZE_MISSING"]}
    blockers: list[str] = []
    identity = git_identity()
    expected_git = freeze.get("git") if isinstance(freeze.get("git"), dict) else {}
    if freeze.get("status") != "SOURCE_FROZEN":
        blockers.append("SOURCE_NOT_FROZEN")
    try:
        require_paper_safety(freeze)
    except ArchitectureError as exc:
        blockers.append(str(exc))
    if freeze.get("blockers") not in ([], ()):
        blockers.append("SOURCE_FREEZE_RECORDED_BLOCKERS")
    full_pytest = freeze.get("full_pytest") if isinstance(freeze.get("full_pytest"), dict) else {}
    safe_release_regression_suite = (
        freeze.get("safe_release_regression_suite")
        if isinstance(freeze.get("safe_release_regression_suite"), dict)
        else {}
    )
    test_evidence_type, pytest_blockers = _source_freeze_test_evidence_blockers(
        full_pytest=full_pytest,
        safe_release_regression_suite=safe_release_regression_suite,
        expected_head=str(expected_git.get("head") or ""),
        expected_digest=str(freeze.get("runtime_source_digest") or ""),
    )
    if pytest_blockers:
        blockers.extend([f"SOURCE_FREEZE_{test_evidence_type}_UNVERIFIED", *pytest_blockers])
    reconciliation = freeze.get("reconciliation") if isinstance(freeze.get("reconciliation"), dict) else {}
    if reconciliation.get("primary_verdict") != "READY_CANONICAL_ACTIVE":
        blockers.append("SOURCE_FREEZE_RECONCILIATION_NOT_READY")
    issues = reconciliation.get("issue_codes") if "issue_codes" in reconciliation else reconciliation.get("issues")
    if issues not in ([], ()):
        blockers.append("SOURCE_FREEZE_RECONCILIATION_ISSUES")
    counts = reconciliation.get("position_counts") if isinstance(reconciliation.get("position_counts"), dict) else {}
    for key in ("OPEN", "EXIT_PENDING", "TOTAL_ORDERS"):
        if counts.get(key) != 0:
            blockers.append(f"SOURCE_FREEZE_UNEXPECTED_{key}")
    expected_head = str(expected_git.get("head") or "")
    actual_head = str(identity.get("head") or "")
    if expected_head == actual_head:
        if freeze.get("candidate_tag") not in identity["tags_at_head"]:
            blockers.append("CANDIDATE_TAG_MOVED_OR_MISSING")
        if freeze.get("prepared_tag") not in identity["tags_at_head"]:
            blockers.append("PREPARED_TAG_MOVED_OR_MISSING")
    else:
        blockers.extend(_descendant_non_runtime_blockers(expected_head, actual_head))
        if _tag_target(str(freeze.get("candidate_tag") or "")) != expected_head:
            blockers.append("CANDIDATE_TAG_MOVED_OR_MISSING")
        if _tag_target(str(freeze.get("prepared_tag") or "")) != expected_head:
            blockers.append("PREPARED_TAG_MOVED_OR_MISSING")
    actual_digest = runtime_source_digest()
    if freeze.get("runtime_source_digest") != actual_digest:
        blockers.append("RUNTIME_SOURCE_DIGEST_CHANGED")
    return {
        "ok": not blockers,
        "blockers": sorted(set(blockers)),
        "actual_head": identity["head"],
        "actual_runtime_source_digest": actual_digest,
    }


def require_valid_source_freeze(freeze: Any) -> None:
    result = validate_source_freeze(freeze)
    if not result["ok"]:
        raise ArchitectureError("SOURCE_FREEZE_INVALID:" + ",".join(result["blockers"]))
