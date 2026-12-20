#!/usr/bin/env python3
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shlex
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

REPOSITORY = Path(__file__).resolve().parents[1]
if str(REPOSITORY) not in sys.path:
    sys.path.insert(0, str(REPOSITORY))

from app import storage

from app.paper_architecture.common import (
    ARCHITECTURE_VERDICT,
    ArchitectureError,
    CAMPAIGN_ROOT,
    IST,
    PAPER_SAFETY,
    atomic_json,
    atomic_text,
    ensure_private_directory,
    iso_utc,
    parse_timestamp,
    read_json,
    runtime_source_digest,
    require_external_path,
    sha256_file,
    EvidenceClass,
    evidence_reference,
)
from app.paper_architecture.completion_coordinator import CompletionCoordinator
from app.paper_architecture.final_backup import create_final_backup, final_backup_plan
from app.paper_architecture.final_manifest import derive_final_certification_evidence
from app.paper_architecture.phase6_controller import COMPLETIOND_ROOT, CONTROLLER, Phase6Controller
from app.paper_architecture.phase6_calendar import start_window, validate_market_date
from app.paper_architecture.phase6_evidence_collector import collect_supervised_session_report
from app.paper_architecture.phase6_post_session import build_post_session_report
from app.paper_architecture.phase6_provider_readiness import (
    normalize_market_data_plane_readiness,
    validate_live_readiness_evidence,
    validate_reconciliation_evidence,
)
from app.paper_architecture.phase6_session_classifier import summary_from_classifications
from app.paper_architecture.phase6_session_classifier import validate_supervised_session_index
from app.paper_architecture.phase6_supervision import create_supervision_record
from app.paper_architecture.pilot_controller import PilotController, PilotState
from app.paper_architecture.pilot_evidence_collector import collect_pilot_session_report
from app.paper_architecture.pilot_evidence import pilot_summary_from_classifications, validate_pilot_session_index
from app.paper_architecture.pilot_permit import build_pilot_permit, validate_pilot_start_window
from app.paper_architecture.production_certificate import (
    evaluate_final_backup_admission,
    evaluate_final_certification,
    evaluate_production_release_admission,
    render_production_certificate,
    write_production_certificate,
)
from app.paper_architecture.production_release import create_production_release, production_release_plan
from app.paper_architecture.readiness_audit import audit_manifest_file, build_default_readiness_manifest
from app.paper_architecture.readiness_certificate import write_readiness_certificate
from app.paper_architecture.recovery_drills import (
    DRILLS,
    aggregate_operational_recovery,
    drill_plan,
    recovery_architecture_status,
    record_operational_drill_evidence,
    run_test_drill,
    validate_operational_recovery_summary,
)
from app.paper_architecture.validation_queue import QUEUE_PATH, initialize_queue, run_next_market_independent
from app.paper_architecture.source_freeze import (
    import_safe_release_evidence,
    import_safe_release_raw_evidence,
    build_source_freeze,
    create_next_source_freeze,
    next_candidate_tags,
    validate_source_freeze,
)


PYTHON = REPOSITORY / "venv/bin/python"
PHASE6_ROOT = CAMPAIGN_ROOT / "phase6"
PILOT_ROOT = CAMPAIGN_ROOT / "unattended-pilot"
READINESS_MANIFEST = CAMPAIGN_ROOT / "readiness-evidence-manifest.json"
READINESS_AUDIT = CAMPAIGN_ROOT / "reports/readiness-audit.json"
FINAL_EVIDENCE = CAMPAIGN_ROOT / "final-certification-evidence.json"
SOURCE_FREEZE = CAMPAIGN_ROOT / "source-freeze.json"
FINAL_CERTIFICATE = CAMPAIGN_ROOT / "certificates/PAPER_RUNTIME_PRODUCTION_CERTIFICATE.md"
COMPLETIOND_PACKAGE_FILES = (
    "bootstrap-state.py",
    "completiond-bootstrap.sh",
    "completiond.py",
    "completiond.service",
    "completiond.sh",
    "completiond.timer",
    "emergency-stop.sh",
    "operator-auth-status.schema.json",
    "post-session-reconcile.sh",
    "session-runner.sh",
    "view-status.sh",
)


def emit(payload: Any) -> None:
    print(json.dumps(payload, indent=2, sort_keys=True, default=str))


def require_execute(args: argparse.Namespace) -> None:
    if not getattr(args, "execute", False):
        raise ArchitectureError("EXPLICIT_EXECUTE_FLAG_REQUIRED")


def completiond_state() -> dict[str, Any]:
    return read_json(COMPLETIOND_ROOT / "controller-state.json", {}, root=CAMPAIGN_ROOT)


def auth_status(target_date: str) -> dict[str, Any]:
    path = COMPLETIOND_ROOT / "auth" / f"{target_date}.json"
    payload = read_json(path, {}, root=CAMPAIGN_ROOT)
    config = read_json(COMPLETIOND_ROOT / "controller-config.json", {}, root=CAMPAIGN_ROOT)
    allowed_keys = {
        "schema_version",
        "prepared_at_utc",
        "target_session_date",
        "dhan_auth_status",
        "zerodha_auth_status",
        "secrets_shared",
        "candidate_digest",
        "controller_id",
    }
    blockers: list[str] = []
    if not isinstance(payload, dict) or not payload:
        blockers.append("AUTH_PREPARATION_RECORD_MISSING")
        payload = {}
    elif set(payload) - allowed_keys:
        blockers.append("AUTH_PREPARATION_RECORD_FIELDS_INVALID")
    expected = {
        "schema_version": 1,
        "target_session_date": target_date,
        "dhan_auth_status": "READY",
        "zerodha_auth_status": "READY",
        "secrets_shared": False,
        "candidate_digest": runtime_source_digest(),
        "controller_id": config.get("controller_id") if isinstance(config, dict) else None,
    }
    for key, value in expected.items():
        if payload.get(key) != value:
            blockers.append(f"AUTH_{key.upper()}_MISMATCH")
    prepared = parse_timestamp(payload.get("prepared_at_utc"))
    if prepared is None or prepared.astimezone(IST).date().isoformat() != target_date:
        blockers.append("AUTH_PREPARATION_TIMESTAMP_DATE_MISMATCH")
    return {
        "target_session_date": target_date,
        "record_present": bool(payload),
        "dhan_auth_status": payload.get("dhan_auth_status") if isinstance(payload, dict) else None,
        "zerodha_auth_status": payload.get("zerodha_auth_status") if isinstance(payload, dict) else None,
        "secrets_shared": False if isinstance(payload, dict) and payload.get("secrets_shared") is False else None,
        "prepared": not blockers,
        "blockers": sorted(set(blockers)),
        "provider_readiness_verified": False,
    }


def daily_auth_prepare(args: argparse.Namespace) -> dict[str, Any]:
    command = [
        str(PYTHON),
        str(COMPLETIOND_ROOT / "completiond.py"),
        "--root",
        str(COMPLETIOND_ROOT),
        "record-auth",
        "--date",
        args.date,
        "--dhan",
        args.dhan_status,
        "--zerodha",
        args.zerodha_status,
        "--secrets-shared",
        args.secrets_shared,
    ]
    if not args.execute:
        return {
            "status": "AUTH_PREPARATION_PLAN",
            "command": command,
            "persists_secret_values": False,
            "provider_readiness_verified": False,
            "paper_only": True,
        }
    freeze_status = validate_source_freeze(read_json(SOURCE_FREEZE, {}, root=CAMPAIGN_ROOT))
    if not freeze_status["ok"]:
        raise ArchitectureError("DAILY_AUTH_SOURCE_NOT_FROZEN:" + ",".join(freeze_status["blockers"]))
    calendar = validate_market_date(args.date)
    if not calendar["ok"]:
        raise ArchitectureError("DAILY_AUTH_DATE_INVALID:" + ",".join(calendar["blockers"]))
    active = completiond_state().get("status") in {
        "SESSION_STARTING",
        "SESSION_ACTIVE",
        "SESSION_STOPPING",
        "POST_SESSION_RECONCILIATION",
    }
    if active:
        raise ArchitectureError("DAILY_AUTH_RECORD_REFUSED_DURING_ACTIVE_SESSION")
    completed = subprocess.run(
        command,
        cwd=REPOSITORY,
        text=True,
        capture_output=True,
        timeout=30,
        check=False,
    )
    if completed.returncode != 0:
        raise ArchitectureError("DAILY_AUTH_METADATA_RECORD_FAILED")
    status = auth_status(args.date)
    if status["prepared"] is not True:
        raise ArchitectureError("DAILY_AUTH_METADATA_VERIFICATION_FAILED:" + ",".join(status["blockers"]))
    return {"status": "AUTH_PREPARATION_RECORDED", "auth": status, "paper_only": True}


def supervised_prepare(args: argparse.Namespace) -> dict[str, Any]:
    digest = runtime_source_digest()
    freeze = read_json(SOURCE_FREEZE, {}, root=CAMPAIGN_ROOT)
    freeze_status = validate_source_freeze(freeze) if freeze else {"ok": False, "blockers": ["SOURCE_FREEZE_MISSING"]}
    if freeze and freeze.get("candidate_tag") != args.candidate_tag:
        freeze_status = {
            "ok": False,
            "blockers": sorted(set(list(freeze_status.get("blockers") or []) + ["CANDIDATE_TAG_MISMATCH"])),
        }
    if args.execute and not freeze_status["ok"]:
        raise ArchitectureError("SUPERVISED_PREPARE_SOURCE_NOT_FROZEN:" + ",".join(freeze_status["blockers"]))
    calendar = validate_market_date(args.date, require_current_date=False)
    if args.execute and not calendar["ok"]:
        raise ArchitectureError("SUPERVISED_PREPARE_INVALID_MARKET_DATE:" + ",".join(calendar["blockers"]))
    gate_root = CAMPAIGN_ROOT / "gates" / f"supervised-{args.date}-{digest[:12]}"
    payload = {
        "schema_version": 1,
        "created_at_utc": iso_utc(),
        "target_session_date": args.date,
        "session_number": args.session_number,
        "candidate_tag": args.candidate_tag,
        "runtime_source_digest": digest,
        "source_freeze": freeze_status,
        "market_calendar": calendar,
        "auth": auth_status(args.date),
        "supervision_required": True,
        "provider_readiness_required_at_market_time": True,
        "permit_created": False,
        "permit_consumed": False,
        "runtime_started": False,
        **PAPER_SAFETY,
    }
    if not args.execute:
        return {"status": "EXECUTION_NOT_REQUESTED", "gate_path": str(gate_root / "gate.json"), **payload}
    ensure_private_directory(gate_root)
    atomic_json(gate_root / "gate.json", payload, root=CAMPAIGN_ROOT)
    return {"status": "WAITING_FOR_SUPERVISION", "gate_path": str(gate_root / "gate.json"), **payload}


def _record_completiond_supervision(args: argparse.Namespace) -> dict[str, Any]:
    config = read_json(COMPLETIOND_ROOT / "controller-config.json", {}, root=CAMPAIGN_ROOT)
    record_path = COMPLETIOND_ROOT / "supervision" / f"{args.date}.json"
    record = create_supervision_record(
        target_date=args.date,
        candidate_digest=str(config.get("runtime_source_digest") or ""),
        controller_id=str(config.get("controller_id") or ""),
        session_number=args.session_number,
        authorization=args.authorization,
        confirmation=args.confirmation,
        emergency_stop_ready=args.emergency_stop_ready,
        output_path=record_path,
    )
    return {"record_path": str(record_path), "recorded_at_utc": record["recorded_at_utc"]}


def _current_market_data_plane_start_gate() -> dict[str, Any]:
    """Recheck live plane ownership immediately before supervision/permit work."""
    from app.canonical_market_data_plane import load_active_plane_status

    status = load_active_plane_status()
    blockers: list[str] = []
    if status.get("active") is not True:
        blockers.append("MARKET_DATA_PLANE_NOT_ACTIVE")
    if status.get("heartbeat_fresh") is not True:
        blockers.append("MARKET_DATA_PLANE_HEARTBEAT_NOT_FRESH")
    if status.get("market_data_plane_state") not in {"MARKET_DATA_READY", "MARKET_DATA_PLANE_RUNNING", "DEGRADED"}:
        blockers.append("MARKET_DATA_PLANE_STATE_NOT_READY")
    owner = status.get("owner_process")
    if not isinstance(owner, dict) or owner.get("alive") is not True or owner.get("command_matches_market_data_worker") is not True:
        blockers.append("MARKET_DATA_PLANE_OWNER_INVALID")
    return {"ok": not blockers, "blockers": blockers, "status": status}


def _current_domain_readiness_gate(target_date: str) -> dict[str, Any]:
    evidence = _read_daily_readiness_domain_evidence(target_date)
    plane = evidence.get("market_data_plane") or {}
    provider = normalize_market_data_plane_readiness(
        plane,
        evidence.get("market_data_plane_owner"),
        evidence.get("final30"),
        target_date=target_date,
    )
    blockers = list(provider.get("blockers") or [])
    if plane.get("ready") is not True and not blockers:
        blockers.append("MARKET_DATA_PLANE_NOT_READY")
    from app.strategy_candle_data import strategy_candle_progress

    final30 = evidence.get("final30") or {}
    progress = strategy_candle_progress(
        final30.get("symbols") or final30.get("final_30_symbols") or [],
        interval=evidence.get("strategy_interval") or "5minute",
        minimum_symbols=max(1, int(final30.get("min_trade_ready_final30") or 1)),
    )
    if progress.get("strategy_data_eligible") is not True:
        blockers.append("STRATEGY_DATA_NOT_ELIGIBLE")
    return {"ok": not blockers and provider.get("ready") is True and plane.get("ready") is True, "blockers": blockers, "provider_readiness": provider}


def supervised_start(args: argparse.Namespace) -> dict[str, Any]:
    if args.command == "daily-start":
        if args.confirm_present_and_monitoring is not True:
            raise ArchitectureError("DAILY_START_OPERATOR_PRESENCE_CONFIRMATION_REQUIRED")
        if args.confirm_emergency_stop_ready is not True:
            raise ArchitectureError("DAILY_START_EMERGENCY_STOP_CONFIRMATION_REQUIRED")
        args.authorization = f"OPERATOR_AUTHORIZATION: RUN_SUPERVISED_PAPER_SESSION_{args.session_number}"
        args.confirmation = "OPERATOR_CONFIRMATION: PRESENT_AND_MONITORING"
        args.emergency_stop_ready = "OPERATOR_EMERGENCY_STOP_READY: YES"
        readiness = read_json(CAMPAIGN_ROOT / "daily-readiness" / args.date / "summary.json", {}, root=CAMPAIGN_ROOT)
        readiness_gate = validate_live_readiness_evidence(
            readiness,
            target_date=args.date,
            expected_digest=runtime_source_digest(),
        )
        if not readiness_gate["ok"]:
            raise ArchitectureError(
                "DAILY_READINESS_REQUIRED_FOR_CURRENT_SOURCE_AND_DATE:"
                + ",".join(readiness_gate["blockers"])
            )
        readiness_root = CAMPAIGN_ROOT / "daily-readiness" / args.date
        reconciliation_path = Path(str(readiness.get("reconciliation_report_path") or ""))
        if not reconciliation_path.is_absolute():
            reconciliation_path = readiness_root / reconciliation_path
        if (
            reconciliation_path.resolve().parent != readiness_root.resolve()
            or not reconciliation_path.name.startswith("reconciliation")
            or not reconciliation_path.is_file()
            or readiness.get("reconciliation_report_sha256") != sha256_file(reconciliation_path)
        ):
            raise ArchitectureError("DAILY_START_RECONCILIATION_EVIDENCE_CHANGED")
        reconciliation_evidence = read_json(reconciliation_path, {}, root=CAMPAIGN_ROOT)
        from app.canonical_execution_store import execution_dependency_identity

        reconciliation_gate = validate_reconciliation_evidence(
            reconciliation_evidence,
            target_date=args.date,
            expected_digest=runtime_source_digest(),
            current_execution_identity=execution_dependency_identity(),
        )
        if not reconciliation_gate["ok"]:
            raise ArchitectureError(
                "DAILY_START_RECONCILIATION_EVIDENCE_INVALID:"
                + ",".join(reconciliation_gate["blockers"])
            )
        plane_gate = _current_market_data_plane_start_gate()
        if not plane_gate["ok"]:
            raise ArchitectureError("DAILY_START_MARKET_DATA_PLANE_GATE_BLOCKED:" + ",".join(plane_gate["blockers"]))
        domain_gate = _current_domain_readiness_gate(args.date)
        if not domain_gate["ok"]:
            raise ArchitectureError("DAILY_START_DOMAIN_EVIDENCE_STALE_OR_BLOCKED:" + ",".join(domain_gate["blockers"]))
    freeze_status = validate_source_freeze(read_json(SOURCE_FREEZE, {}, root=CAMPAIGN_ROOT))
    if not freeze_status["ok"]:
        raise ArchitectureError("SUPERVISED_START_SOURCE_NOT_FROZEN:" + ",".join(freeze_status["blockers"]))
    plan = [spec.as_dict() for spec in Phase6Controller.supervised_execution_plan(args.date)]
    if not args.execute:
        return {"status": "EXECUTION_NOT_REQUESTED", "plan": plan, "paper_only": True}
    supervision = _record_completiond_supervision(args)
    results = Phase6Controller.execute_plan(Phase6Controller.supervised_execution_plan(args.date), operator_authorized=True)
    if len(results) != len(plan) or any(row.get("returncode") != 0 for row in results):
        raise ArchitectureError("CANONICAL_COMPLETIOND_START_DELEGATION_FAILED")
    return {"status": "START_DELEGATED_TO_CANONICAL_COMPLETIOND", "supervision": supervision, "results": results, "paper_only": True}


def supervised_stop(args: argparse.Namespace) -> dict[str, Any]:
    command = ["/bin/bash", str(COMPLETIOND_ROOT / "emergency-stop.sh")]
    if not args.execute:
        return {"status": "EXECUTION_NOT_REQUESTED", "command": command, "paper_only": True}
    completed = subprocess.run(command, cwd=REPOSITORY, text=True, capture_output=True, timeout=90, check=False)
    return {
        "status": "STOP_DELEGATED" if completed.returncode == 0 else "FAILED",
        "returncode": completed.returncode,
        "paper_only": True,
    }


def supervised_report(args: argparse.Namespace) -> dict[str, Any]:
    reports = sorted((COMPLETIOND_ROOT / "sessions").glob("*/post-session-summary.json"))
    index = read_json(PHASE6_ROOT / "session-index.json", {"sessions": [], "summary": {}}, root=CAMPAIGN_ROOT)
    return {"status": "REPORT_INDEX", "reports": [str(path) for path in reports], "count": len(reports), "session_index": index}


def supervised_finalize(args: argparse.Namespace) -> dict[str, Any]:
    if not args.execute:
        return {
            "status": "EXECUTION_NOT_REQUESTED",
            "session_root": args.session_root,
            "production_state_mutated": False,
            "paper_only": True,
        }
    report = collect_supervised_session_report(
        session_root=Path(args.session_root),
        target_date=args.date,
        expected_digest=args.expected_digest,
        controller_id=args.controller_id,
        session_number=args.session_number,
        session_id=args.session_id,
        started_at_utc=args.started_at_utc,
        reconciliation_path=Path(args.reconciliation),
        supervision_path=Path(args.supervision),
    )
    index_path = PHASE6_ROOT / "session-index.json"
    index = read_json(index_path, {"schema_version": 1, "sessions": []}, root=CAMPAIGN_ROOT)
    if not isinstance(index, dict) or not isinstance(index.get("sessions"), list):
        raise ArchitectureError("PHASE6_SESSION_INDEX_INVALID")
    if any(row.get("session_id") == args.session_id for row in index["sessions"] if isinstance(row, dict)):
        raise ArchitectureError("PHASE6_SESSION_ALREADY_CLASSIFIED")
    classification = report["classification"]
    index["sessions"].append(
        {
            "session_id": args.session_id,
            "session_date_ist": args.date,
            "runtime_source_digest": args.expected_digest,
            "classification": classification,
            "report_path": str(Path(args.session_root).resolve() / "post-session-summary.json"),
            "report_sha256": sha256_file(Path(args.session_root).resolve() / "post-session-summary.json"),
        }
    )
    current_classified = [
        row for row in index["sessions"]
        if isinstance(row, dict)
        and row.get("runtime_source_digest") == args.expected_digest
        and isinstance(row.get("classification"), dict)
    ]
    summary = summary_from_classifications([row["classification"] for row in current_classified])
    index["runtime_source_digest"] = args.expected_digest
    index["summary"] = summary
    index["updated_at_utc"] = iso_utc()
    atomic_json(index_path, index, root=CAMPAIGN_ROOT)
    return {"status": classification["status"], "classification": classification, "summary": summary, "paper_only": True}


def recovery_run(args: argparse.Namespace) -> dict[str, Any]:
    if not args.execute:
        return {"status": "RECOVERY_PLAN", "plan": drill_plan(args.drill_id)}
    output = CAMPAIGN_ROOT / "restore-drills" / args.drill_id / "test-result.json"
    temporary = CAMPAIGN_ROOT / "restore-drills" / args.drill_id / "temporary-state"
    return run_test_drill(args.drill_id, temporary_root=temporary, output_path=output)


def recovery_run_all(args: argparse.Namespace) -> dict[str, Any]:
    if not args.execute:
        return {"status": "RECOVERY_TEST_PLAN_READY", **recovery_architecture_status()}
    paths = sorted({node for spec in DRILLS.values() for node in spec.test_nodes})
    missing = [path for path in paths if not (REPOSITORY / path).is_file()]
    if missing:
        raise ArchitectureError("RECOVERY_TEST_PATH_MISSING:" + ",".join(missing))
    evidence_root = CAMPAIGN_ROOT / "validation-queue/recovery"
    ensure_private_directory(evidence_root)
    log_path = evidence_root / "command.log"
    with log_path.open("w", encoding="utf-8") as log:
        os.chmod(log_path, 0o600)
        completed = subprocess.run(
            [str(PYTHON), "-m", "pytest", "-q", *paths],
            cwd=REPOSITORY,
            stdout=log,
            stderr=subprocess.STDOUT,
            timeout=3600,
            check=False,
        )
    result = {"status": "PASSED" if completed.returncode == 0 else "FAILED", "returncode": completed.returncode, "test_paths": paths, "classification": "TEST_VERIFIED_ONLY"}
    atomic_json(evidence_root / "result.json", result, root=CAMPAIGN_ROOT)
    return result


def recovery_summarize(args: argparse.Namespace) -> dict[str, Any]:
    reports: list[dict[str, Any]] = []
    for path in sorted((CAMPAIGN_ROOT / "restore-drills").glob("*/operational-result.json")):
        row = read_json(path, {}, root=CAMPAIGN_ROOT)
        if isinstance(row, dict):
            reports.append(row)
    output = CAMPAIGN_ROOT / "reports/operational-recovery-summary.json"
    return aggregate_operational_recovery(reports, output_path=output if args.execute else None)


def recovery_record(args: argparse.Namespace) -> dict[str, Any]:
    evidence_path = Path(args.evidence)
    evidence = read_json(evidence_path, {}, root=CAMPAIGN_ROOT)
    if not isinstance(evidence, dict):
        raise ArchitectureError("OPERATIONAL_RECOVERY_EVIDENCE_INVALID")
    evidence["source_evidence"] = evidence_reference(
        evidence_path,
        classification=EvidenceClass.OPERATIONALLY_VERIFIED,
        root=CAMPAIGN_ROOT,
    )
    output = CAMPAIGN_ROOT / "restore-drills" / args.drill_id / "operational-result.json"
    if not args.execute:
        return {"status": "EXECUTION_NOT_REQUESTED", "drill_id": args.drill_id, "output": str(output)}
    return record_operational_drill_evidence(args.drill_id, evidence, output_path=output)


def readiness_audit(args: argparse.Namespace) -> dict[str, Any]:
    manifest_path = Path(args.manifest)
    if args.build_default or manifest_path.absolute() == READINESS_MANIFEST.absolute():
        build_default_readiness_manifest(output_path=manifest_path)
    result = audit_manifest_file(manifest_path)
    atomic_json(READINESS_AUDIT, result, root=CAMPAIGN_ROOT)
    if args.certificate:
        write_readiness_certificate(result, Path(args.certificate))
    return result


def pilot_prepare(args: argparse.Namespace) -> dict[str, Any]:
    readiness = read_json(READINESS_AUDIT, {}, root=CAMPAIGN_ROOT)
    freeze = read_json(SOURCE_FREEZE, {}, root=CAMPAIGN_ROOT)
    freeze_status = validate_source_freeze(freeze)
    if not freeze_status["ok"]:
        raise ArchitectureError("PILOT_SOURCE_FREEZE_INVALID:" + ",".join(freeze_status["blockers"]))
    if not READINESS_AUDIT.is_file():
        raise ArchitectureError("PILOT_READINESS_AUDIT_MISSING")
    readiness_digest = sha256_file(READINESS_AUDIT)
    live_readiness_path = CAMPAIGN_ROOT / "daily-readiness" / args.date / "summary.json"
    live_readiness = read_json(live_readiness_path, {}, root=CAMPAIGN_ROOT)
    live_readiness_gate = validate_live_readiness_evidence(
        live_readiness,
        target_date=args.date,
        expected_digest=runtime_source_digest(),
    )
    live_ready = live_readiness_gate["ok"]
    calendar = validate_market_date(args.date)
    if not args.execute:
        return {
            "status": "EXECUTION_NOT_REQUESTED",
            "target_session_date": args.date,
            "session_number": args.session_number,
            "readiness_verdict": readiness.get("verdict"),
            "source_freeze": freeze_status,
            "live_readiness_ready": live_ready,
            "live_readiness_blockers": live_readiness_gate["blockers"],
            "market_calendar": calendar,
            "permit_created": False,
            "paper_only": True,
        }
    if not live_ready:
        raise ArchitectureError("PILOT_CURRENT_DATE_LIVE_READINESS_REQUIRED")
    if not calendar["ok"]:
        raise ArchitectureError("PILOT_MARKET_DATE_INVALID:" + ",".join(calendar["blockers"]))
    controller = PilotController()
    prepared = controller.prepare(
        readiness_verdict=str(readiness.get("verdict") or ""),
        authorized=args.operator_decision == "OPERATOR_DECISION: PROCEED_LIMITED_UNATTENDED_PAPER_PILOT",
        expected_digest=str(freeze.get("runtime_source_digest") or ""),
    )
    if prepared.get("status") != "READY":
        raise ArchitectureError(f"PILOT_CONTROLLER_NOT_READY:{prepared.get('status')}")
    permit = build_pilot_permit(
        target_date=args.date,
        session_number=args.session_number,
        controller_id="nse-paper-pilot-controller-v1",
        candidate_digest=runtime_source_digest(),
        readiness_verdict=str(readiness.get("verdict") or ""),
        operator_decision=args.operator_decision,
        authorization=args.authorization,
        risk_acknowledgement=args.risk_acknowledgement,
        emergency_contact=args.emergency_contact,
        readiness_evidence_sha256=readiness_digest,
        live_readiness_evidence_sha256=sha256_file(live_readiness_path),
    )
    permit_root = PILOT_ROOT / "permits" / args.date
    ensure_private_directory(permit_root)
    path = permit_root / f"session-{args.session_number}.json"
    if path.exists() or path.is_symlink():
        raise ArchitectureError("PILOT_DATE_SESSION_PERMIT_ALREADY_EXISTS")
    atomic_json(path, permit, root=CAMPAIGN_ROOT)
    return {"status": "PILOT_PERMIT_PREPARED_UNCONSUMED", "permit_path": str(path), "permit_id": permit["permit_id"]}


def pilot_start(args: argparse.Namespace) -> dict[str, Any]:
    permit = read_json(Path(args.permit), {}, root=CAMPAIGN_ROOT)
    if not args.execute:
        return {"status": "EXECUTION_NOT_REQUESTED", "permit_id": permit.get("permit_id"), "canonical_lifecycle": True, "paper_only": True}
    freeze_status = validate_source_freeze(read_json(SOURCE_FREEZE, {}, root=CAMPAIGN_ROOT))
    if not freeze_status["ok"]:
        raise ArchitectureError("PILOT_SOURCE_FREEZE_INVALID:" + ",".join(freeze_status["blockers"]))
    if not READINESS_AUDIT.is_file() or permit.get("readiness_evidence_sha256") != sha256_file(READINESS_AUDIT):
        raise ArchitectureError("PILOT_READINESS_EVIDENCE_CHANGED")
    live_readiness_path = CAMPAIGN_ROOT / "daily-readiness" / str(permit.get("session_date_ist")) / "summary.json"
    live_readiness = read_json(live_readiness_path, {}, root=CAMPAIGN_ROOT)
    live_readiness_gate = validate_live_readiness_evidence(
        live_readiness,
        target_date=str(permit.get("session_date_ist") or ""),
        expected_digest=runtime_source_digest(),
    )
    if not live_readiness_gate["ok"] or permit.get("live_readiness_evidence_sha256") != sha256_file(live_readiness_path):
        raise ArchitectureError("PILOT_LIVE_READINESS_EVIDENCE_CHANGED")
    start_window_gate = validate_pilot_start_window(permit)
    if not start_window_gate["ok"]:
        raise ArchitectureError("PILOT_START_WINDOW_BLOCKED:" + ",".join(start_window_gate["blockers"]))
    from app.burn_in_controller import validate_burn_in_start_permit
    from app.runtime_lifecycle_coordinator import start_paper_session

    preflight = validate_burn_in_start_permit(permit, consume=False)
    if not preflight.get("ok"):
        return {"status": "PILOT_PERMIT_REJECTED", "preflight": preflight}
    deadline = datetime.fromisoformat(str(permit["hard_deadline_utc"]).replace("Z", "+00:00"))
    deadline_epoch = int(deadline.timestamp())
    session_root = PILOT_ROOT / "sessions" / str(permit["session_date_ist"]) / str(permit["permit_id"])
    log_path = session_root / "paper-session.log"
    ensure_private_directory(session_root)
    interventions_path = session_root / "interventions.jsonl"
    if interventions_path.exists() or (session_root / "start-result.json").exists():
        raise ArchitectureError("PILOT_SESSION_ARTIFACT_ALREADY_EXISTS")
    runner = COMPLETIOND_ROOT / "session-runner.sh"
    emergency_stop = COMPLETIOND_ROOT / "emergency-stop.sh"
    try:
        runner_contract = runner.read_text(encoding="utf-8")
    except OSError as exc:
        raise ArchitectureError("PILOT_SESSION_RUNNER_UNAVAILABLE") from exc
    if runner.is_symlink() or "/usr/bin/timeout" not in runner_contract or "--kill-after" not in runner_contract:
        raise ArchitectureError("PILOT_DEADLINE_WATCHDOG_CONTRACT_INVALID")
    if not emergency_stop.is_file() or emergency_stop.is_symlink():
        raise ArchitectureError("PILOT_EMERGENCY_STOP_UNAVAILABLE")
    atomic_text(interventions_path, "", root=CAMPAIGN_ROOT)
    command = shlex.join(
        [
            "/bin/bash",
            str(COMPLETIOND_ROOT / "session-runner.sh"),
            "--runtime-loop",
            str(permit["session_date_ist"]),
            str(deadline_epoch),
            str(log_path),
        ]
    )
    result = start_paper_session(
        reason="LIMITED_UNATTENDED_PAPER_PILOT",
        command=command,
        dry_run=False,
        activate_approval=True,
        burn_in_permit=permit,
    )
    launched = result.get("status") == "PAPER_SESSION_START_REQUESTED" and result.get("launched") is True
    started_at = iso_utc()
    start_evidence = {
        **result,
        "launched": launched,
        "lease_bound": bool((result.get("lease") or {}).get("generation") and (result.get("lease") or {}).get("process_identity")),
        "paper_only": True,
        "allow_live_trading": False,
        "live_order_enabled": False,
        "real_broker_order_path_called": False,
        "runtime_source_digest": runtime_source_digest(),
        "permit_id": permit["permit_id"],
        "session_number": int(str(permit["authorization"]).rsplit("_", 1)[-1]),
        "target_session_date": permit["session_date_ist"],
        "controller_id": permit["controller_id"],
        "session_started_at_utc": started_at,
        "hard_deadline_utc": permit["hard_deadline_utc"],
        "deadline_watchdog_armed": True,
        "emergency_stop_path": str(emergency_stop),
        "permit_path": str(Path(args.permit).resolve()),
        "readiness_path": str(READINESS_AUDIT),
        "live_readiness_path": str(live_readiness_path),
    }
    atomic_json(session_root / "start-result.json", start_evidence, root=CAMPAIGN_ROOT)
    controller = PilotController()
    controller.transition(
        PilotState.ACTIVE if launched else PilotState.BLOCKED,
        session_root=str(session_root),
        permit_path=str(Path(args.permit).resolve()),
        readiness_path=str(READINESS_AUDIT),
        live_readiness_path=str(live_readiness_path),
        target_session_date=permit["session_date_ist"],
        session_number=int(str(permit["authorization"]).rsplit("_", 1)[-1]),
        session_id=permit["permit_id"],
        controller_id=permit["controller_id"],
        session_started_at_utc=started_at,
        hard_deadline_utc=permit["hard_deadline_utc"],
        permit_consumed=bool(launched or (result.get("burn_in_permit") or {}).get("consumed_at_utc")),
    )
    return {"status": result.get("status"), "canonical_result": result, "session_root": str(session_root), "paper_only": True}


def pilot_stop(args: argparse.Namespace) -> dict[str, Any]:
    intervention_warning = None
    if args.execute:
        state = PilotController().status()
        session_root_value = str(state.get("session_root") or "")
        if state.get("status") == "ACTIVE" and session_root_value:
            try:
                intervention_path = require_external_path(Path(session_root_value) / "interventions.jsonl", root=CAMPAIGN_ROOT)
                descriptor = os.open(intervention_path, os.O_WRONLY | os.O_APPEND | getattr(os, "O_NOFOLLOW", 0))
                try:
                    os.write(descriptor, (json.dumps({"timestamp_utc": iso_utc(), "type": "OPERATOR_EMERGENCY_STOP"}, sort_keys=True) + "\n").encode())
                    os.fsync(descriptor)
                finally:
                    os.close(descriptor)
            except (OSError, ArchitectureError) as exc:
                intervention_warning = f"PILOT_INTERVENTION_EVIDENCE_WRITE_FAILED:{type(exc).__name__}"
    result = supervised_stop(args)
    if intervention_warning:
        result["evidence_warning"] = intervention_warning
    return result


def pilot_finalize(args: argparse.Namespace) -> dict[str, Any]:
    if not args.execute:
        return {"status": "EXECUTION_NOT_REQUESTED", "paper_only": True, "production_state_mutated": False}
    report = collect_pilot_session_report(
        session_root=Path(args.session_root),
        target_date=args.date,
        expected_digest=args.expected_digest,
        controller_id=args.controller_id,
        session_number=args.session_number,
        session_id=args.session_id,
        started_at_utc=args.started_at_utc,
        reconciliation_path=Path(args.reconciliation),
        permit_path=Path(args.permit),
        readiness_path=Path(args.readiness),
    )
    index_path = PILOT_ROOT / "session-index.json"
    index = read_json(index_path, {"schema_version": 1, "sessions": []}, root=CAMPAIGN_ROOT)
    if not isinstance(index, dict) or not isinstance(index.get("sessions"), list):
        raise ArchitectureError("PILOT_SESSION_INDEX_INVALID")
    if any(row.get("session_id") == args.session_id for row in index["sessions"] if isinstance(row, dict)):
        raise ArchitectureError("PILOT_SESSION_ALREADY_CLASSIFIED")
    classification = report["classification"]
    index["sessions"].append({
        "session_id": args.session_id,
        "session_date_ist": args.date,
        "runtime_source_digest": args.expected_digest,
        "classification": classification,
        "report_path": str(Path(args.session_root).resolve() / "post-session-summary.json"),
        "report_sha256": sha256_file(Path(args.session_root).resolve() / "post-session-summary.json"),
    })
    current_classified = [
        row for row in index["sessions"]
        if isinstance(row, dict)
        and row.get("runtime_source_digest") == args.expected_digest
        and isinstance(row.get("classification"), dict)
    ]
    summary = pilot_summary_from_classifications([row["classification"] for row in current_classified])
    index["runtime_source_digest"] = args.expected_digest
    index.update({"summary": summary, "updated_at_utc": iso_utc()})
    atomic_json(index_path, index, root=CAMPAIGN_ROOT)
    PilotController().transition(
        PilotState.COMPLETE if summary["pilot_complete"] else PilotState.SESSION_COUNTED if classification["counted"] else PilotState.SESSION_NOT_COUNTED,
        pilot_summary=summary,
        last_classification=classification,
        permit_consumed=True,
    )
    return {"status": classification["status"], "classification": classification, "summary": summary, "paper_only": True}


def _read_daily_readiness_domain_evidence(target_date: str) -> dict[str, Any]:
    """Read domain-owned evidence without collecting, repairing, or starting it."""
    from types import SimpleNamespace

    from app.canonical_market_data_plane import InstrumentIdentityRegistry, load_active_plane_status
    from app.config import load_config
    from app.final30_hydration import final30_trade_data_preflight
    from app.universe_discovery import final_30_lock_status
    from scripts.nse_market_data_plane import cmd_status

    try:
        plane_owner = load_active_plane_status()
        plane = cmd_status(SimpleNamespace(health=True, symbols=""))
    except Exception as exc:
        plane_owner = {"active": False, "heartbeat_fresh": False, "read_error": type(exc).__name__}
        plane = {
            "ready": False,
            "readiness_state": "MARKET_DATA_PLANE_EVIDENCE_UNAVAILABLE",
            "trading_date": target_date,
            "blockers": ["MARKET_DATA_PLANE_EVIDENCE_UNAVAILABLE"],
        }
    cfg = None
    try:
        lock = final_30_lock_status(target_date)
        registry = InstrumentIdentityRegistry.load_current()
        cfg = load_config()
        mappings = registry.get("mappings") if isinstance(registry.get("mappings"), dict) else {}
        security_map = {
            str(symbol).upper(): str(row.get("dhan_security_id"))
            for symbol, row in mappings.items()
            if isinstance(row, dict) and row.get("dhan_security_id") not in {None, ""}
        }
        final30 = final30_trade_data_preflight(
            symbols=lock.get("final_30_symbols") or lock.get("symbols") or [],
            cfg=cfg,
            security_map=security_map,
            allow_security_lookup=False,
        )
        final30 = {**lock, **final30}
    except Exception as exc:
        lock = {"date": target_date, "final_30_lock_status": "UNKNOWN", "symbols": []}
        final30 = {
            **lock,
            "final30_trade_data_status": "FINAL30_EVIDENCE_UNAVAILABLE",
            "exact_blocker": "FINAL30_EVIDENCE_UNAVAILABLE",
            "read_error": type(exc).__name__,
        }
    return {
        "market_data_plane": plane,
        "market_data_plane_owner": plane_owner,
        "final30": final30,
        "strategy_interval": getattr(cfg, "candle_interval", None) or "5minute",
    }


def _latest_reconciliation_report(root: Path) -> Path:
    candidates = [
        path
        for path in root.glob("reconciliation*.json")
        if path.is_file() and not path.is_symlink()
    ]
    return max(candidates, key=lambda path: path.stat().st_mtime_ns) if candidates else root / "reconciliation.json"


def daily_readiness(args: argparse.Namespace) -> dict[str, Any]:
    if not args.execute:
        return _daily_readiness_read(args)
    try:
        with storage.read_only_state_context():
            report = _daily_readiness_read(args)
    except storage.StateReadLockTimeout as exc:
        report = {
            "status": "BLOCKED",
            "primary_blocker": "EVIDENCE_LOCK_TIMEOUT",
            "error": str(exc),
            "runtime_started": False,
            "permit_consumed": False,
            "target_session_date": args.date,
            "paper_only": True,
        }
    root = CAMPAIGN_ROOT / "daily-readiness" / args.date
    atomic_json(root / "summary.json", report, root=CAMPAIGN_ROOT)
    return report


def _daily_readiness_read(args: argparse.Namespace) -> dict[str, Any]:
    root = CAMPAIGN_ROOT / "daily-readiness" / args.date
    reconciliation_path = _latest_reconciliation_report(root)
    if not args.execute:
        return {
            "status": "READINESS_READ_PLAN",
            "reads": [
                "canonical market-data plane health and owner status",
                "current-date Final30 lock and bounded trade-data preflight",
                "fresh date/source-bound reconciliation evidence",
                "source freeze, calendar, and daily auth metadata",
            ],
            "does_not_run": ["provider calls", "hydration", "discovery", "plane startup", "reconciliation"],
            "reconciliation_evidence_path": str(reconciliation_path),
            "runtime_started": False,
        }
    freeze_status = validate_source_freeze(read_json(SOURCE_FREEZE, {}, root=CAMPAIGN_ROOT))
    if not freeze_status["ok"]:
        raise ArchitectureError(
            "DAILY_READINESS_SOURCE_NOT_FROZEN:" + ",".join(freeze_status["blockers"])
        )
    calendar = validate_market_date(args.date)
    if not calendar["ok"]:
        raise ArchitectureError("DAILY_READINESS_MARKET_DATE_INVALID:" + ",".join(calendar["blockers"]))
    window = start_window(args.date)
    if not window["within_safe_start_window"]:
        raise ArchitectureError("DAILY_READINESS_OUTSIDE_SAFE_START_WINDOW")
    auth = auth_status(args.date)
    if auth["prepared"] is not True:
        raise ArchitectureError("DAILY_READINESS_AUTH_NOT_PREPARED:" + ",".join(auth["blockers"]))
    domain_evidence = _read_daily_readiness_domain_evidence(args.date)
    market_data_plane = domain_evidence.get("market_data_plane") or {}
    final30 = domain_evidence.get("final30") or {}
    provider = normalize_market_data_plane_readiness(
        market_data_plane,
        domain_evidence.get("market_data_plane_owner"),
        final30,
        target_date=args.date,
    )
    reconciliation = read_json(reconciliation_path, {}, root=CAMPAIGN_ROOT)
    from app.canonical_execution_store import execution_dependency_identity

    current_execution_identity = execution_dependency_identity()
    reconciliation_check = validate_reconciliation_evidence(
        reconciliation,
        target_date=args.date,
        expected_digest=runtime_source_digest(),
        current_execution_identity=current_execution_identity,
    )
    reconciliation_ready = reconciliation_check["ok"]
    from app.strategy_candle_data import strategy_candle_progress

    strategy_interval = domain_evidence.get("strategy_interval") or "5minute"
    strategy_symbols = final30.get("symbols") or final30.get("final_30_symbols") or []
    strategy_progress = strategy_candle_progress(
        strategy_symbols,
        interval=strategy_interval,
        minimum_symbols=max(1, int(final30.get("min_trade_ready_final30") or 1)),
    )
    data_eligible = strategy_progress["strategy_data_eligible"]
    market_data_plane_blockers = market_data_plane.get("blockers") if isinstance(market_data_plane.get("blockers"), list) else []
    market_data_plane_ready = market_data_plane.get("ready") is True
    ready = provider["ready"] and reconciliation_ready and market_data_plane_ready and data_eligible is True
    report = {
        "status": "READY" if ready else "BLOCKED",
        "results": [],
        "evidence_sources": {
            "provider_event_and_plane": "canonical_market_data_plane",
            "final30_and_trade_data": "universe_discovery+final30_trade_data_preflight",
            "execution_integrity": str(reconciliation_path),
        },
        "provider_readiness": provider,
        "market_data_plane_readiness": market_data_plane,
        "market_data_plane_state": market_data_plane.get("market_data_plane_state"),
        "primary_blocker": (
            provider["blockers"][0]
            if provider.get("blockers")
            else reconciliation_check["blockers"][0]
            if reconciliation_check.get("blockers")
            else market_data_plane_blockers[0]
            if market_data_plane_blockers
            else "STRATEGY_DATA_NOT_ELIGIBLE"
            if data_eligible is not True
            else market_data_plane.get("readiness_state")
        ),
        "reconciliation_ready": reconciliation_ready,
        "reconciliation_evidence": reconciliation_check,
        "reconciliation_report_path": str(reconciliation_path),
        "reconciliation_report_sha256": sha256_file(reconciliation_path) if reconciliation_path.is_file() else None,
        "current_phase": (
            "STRATEGY_DATA_ELIGIBLE"
            if data_eligible
            else "WAITING_FOR_CURRENT_SESSION_DATA"
            if market_data_plane_ready
            else "PREMARKET_PREPARATION_BLOCKED"
        ),
        "strategy_data_eligible": data_eligible,
        "final30_trade_data_ready": final30.get("final30_trade_data_status") == "FINAL30_TRADE_DATA_READY",
        "strategy_candle_progress": strategy_progress,
        "execution_dependency_identity": current_execution_identity,
        "runtime_started": False,
        "permit_consumed": False,
        "target_session_date": args.date,
        "runtime_source_digest": runtime_source_digest(),
        "created_at_utc": iso_utc(),
        "paper_only": True,
    }
    return report


def reconcile(args: argparse.Namespace) -> dict[str, Any]:
    target_date = args.date if isinstance(args.date, str) else today_ist()
    default_output = CAMPAIGN_ROOT / "daily-readiness" / target_date / "reconciliation.json"
    if args.output:
        output = Path(args.output)
    elif default_output.exists():
        timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        output = default_output.with_name(f"reconciliation-{timestamp}.json")
    else:
        output = default_output
    try:
        output.resolve().relative_to(CAMPAIGN_ROOT.resolve())
    except ValueError as exc:
        raise ArchitectureError("RECONCILIATION_REPORT_MUST_BE_OUTSIDE_PRODUCTION_STATE") from exc
    command = [str(PYTHON), "scripts/reconcile_execution_state_readiness.py", "--report-path", str(output)]
    if not args.execute:
        return {"status": "RECONCILIATION_PLAN", "command": command}
    completed = subprocess.run(command, cwd=REPOSITORY, text=True, capture_output=True, timeout=180, check=False)
    evidence_bound = False
    try:
        output.resolve().relative_to(CAMPAIGN_ROOT.resolve())
    except ValueError:
        pass
    else:
        report = read_json(output, {}, root=CAMPAIGN_ROOT)
        if isinstance(report, dict) and report:
            report["phase6_evidence"] = {
                "target_session_date": target_date,
                "runtime_source_digest": runtime_source_digest(),
                "created_at_utc": iso_utc(),
                "producer": "nse-paper-reconcile",
            }
            atomic_json(output, report, root=CAMPAIGN_ROOT)
            evidence_bound = True
    return {
        "status": "PASSED" if completed.returncode == 0 else "FAILED",
        "returncode": completed.returncode,
        "report_path": str(output),
        "phase6_evidence_bound": evidence_bound,
    }


def final_status() -> dict[str, Any]:
    existing = read_json(FINAL_EVIDENCE, {}, root=CAMPAIGN_ROOT)
    evidence = derive_final_certification_evidence(existing if isinstance(existing, dict) else {})
    return evaluate_final_certification(evidence)


def _record_final_backup(evidence: dict[str, Any], backup: dict[str, Any]) -> dict[str, Any]:
    evidence["verified_git_bundle"] = {
        "status": "VERIFIED",
        "evidence_sha256": backup["git_bundle_sha256"],
        "evidence_path": str(Path(backup["backup_root"]) / "repository.bundle"),
        "backup_root": backup["backup_root"],
    }
    evidence["canonical_sqlite_backup"] = {
        "status": "VERIFIED",
        "evidence_sha256": backup["sqlite_backup_sha256"],
        "evidence_path": str(Path(backup["backup_root"]) / "execution_lifecycle.sqlite"),
        "backup_root": backup["backup_root"],
    }
    atomic_json(FINAL_EVIDENCE, evidence, root=CAMPAIGN_ROOT)
    return evidence


def final_backup(args: argparse.Namespace) -> dict[str, Any]:
    existing = read_json(FINAL_EVIDENCE, {}, root=CAMPAIGN_ROOT)
    evidence = derive_final_certification_evidence(existing if isinstance(existing, dict) else {})
    admission = evaluate_final_backup_admission(evidence)
    if not args.execute:
        return {
            "status": "EXECUTION_NOT_REQUESTED",
            "backup_admission": admission,
            "plan": final_backup_plan(),
            "release_plan": production_release_plan(),
            "paper_only": True,
        }
    if not admission["eligible"]:
        return {"status": ARCHITECTURE_VERDICT, "backup_admission": admission, "paper_only": True}
    backups_ready = all(
        isinstance(evidence.get(key), dict) and evidence[key].get("status") == "VERIFIED"
        for key in ("verified_git_bundle", "canonical_sqlite_backup")
    )
    if backups_ready:
        return {
            "status": "EXISTING_FINAL_BACKUP_REUSED",
            "backup_root": evidence["canonical_sqlite_backup"].get("backup_root"),
            "paper_only": True,
        }
    certificate_text = render_production_certificate({
        "verdict": "PROJECT_COMPLETE_PAPER_ONLY",
        "missing_requirements": [],
    })
    backup = create_final_backup(
        evidence=evidence,
        destination_parent=Path("/root/nse-trading-engine-backups"),
        production_certificate_text=certificate_text,
    )
    _record_final_backup(evidence, backup)
    return {"status": backup["status"], "backup": backup, "paper_only": True}


def final_certify(args: argparse.Namespace) -> dict[str, Any]:
    existing = read_json(FINAL_EVIDENCE, {}, root=CAMPAIGN_ROOT)
    evidence = derive_final_certification_evidence(existing if isinstance(existing, dict) else {})
    admission = evaluate_final_backup_admission(evidence)
    existing_certification = evaluate_final_certification(evidence)
    if not args.execute:
        return {
            "status": "EXECUTION_NOT_REQUESTED",
            "backup_admission": admission,
            "certification": existing_certification,
            "release_plan": production_release_plan(),
            "paper_only": True,
        }
    if not admission["eligible"]:
        return {"status": ARCHITECTURE_VERDICT, "backup_admission": admission, "paper_only": True}
    if existing_certification["verdict"] == "PROJECT_COMPLETE_PAPER_ONLY":
        return {
            "status": "PROJECT_COMPLETE_PAPER_ONLY",
            "certificate": str(FINAL_CERTIFICATE),
            "repository_certificate": str(REPOSITORY / "docs/PAPER_RUNTIME_PRODUCTION_CERTIFICATE.md"),
            "paper_only": True,
        }
    certificate_text = render_production_certificate({
        "verdict": "PROJECT_COMPLETE_PAPER_ONLY",
        "missing_requirements": [],
    })
    backup: dict[str, Any]
    backups_ready = all(
        isinstance(evidence.get(key), dict) and evidence[key].get("status") == "VERIFIED"
        for key in ("verified_git_bundle", "canonical_sqlite_backup")
    )
    if backups_ready:
        backup = {
            "status": "EXISTING_FINAL_BACKUP_REUSED",
            "backup_root": evidence["canonical_sqlite_backup"].get("backup_root"),
        }
    else:
        backup = create_final_backup(
            evidence=evidence,
            destination_parent=Path("/root/nse-trading-engine-backups"),
            production_certificate_text=certificate_text,
        )
        _record_final_backup(evidence, backup)
    release_admission = evaluate_production_release_admission(evidence)
    if not release_admission["eligible"]:
        raise ArchitectureError(
            "FINAL_PRODUCTION_RELEASE_PREREQUISITES_MISSING:"
            + ",".join(release_admission["missing_requirements"])
        )
    release = create_production_release(
        certificate_text=certificate_text,
        expected_digest=str(evidence.get("runtime_source_digest") or ""),
    )
    evidence = derive_final_certification_evidence(evidence)
    result = evaluate_final_certification(evidence)
    if result["verdict"] != "PROJECT_COMPLETE_PAPER_ONLY":
        raise ArchitectureError("FINAL_CERTIFICATION_REMAINED_INELIGIBLE_AFTER_BACKUP")
    write_production_certificate(result, FINAL_CERTIFICATE)
    return {
        "status": result["verdict"],
        "certificate": str(FINAL_CERTIFICATE),
        "repository_certificate": str(REPOSITORY / "docs/PAPER_RUNTIME_PRODUCTION_CERTIFICATE.md"),
        "backup": backup,
        "release": release,
        "paper_only": True,
    }


def _bind_completiond_to_source_freeze(result: dict[str, Any]) -> dict[str, Any]:
    if result.get("status") != "SOURCE_FROZEN":
        raise ArchitectureError("SOURCE_FREEZE_ADMISSION_FAILED")
    candidate_tag = str(result.get("candidate_tag") or "")
    prepared_tag = str(result.get("prepared_tag") or "")
    if not candidate_tag or not prepared_tag:
        raise ArchitectureError("SOURCE_FREEZE_TAG_IDENTITY_MISSING")
    package_digest = hashlib.sha256()
    for relative in COMPLETIOND_PACKAGE_FILES:
        path = COMPLETIOND_ROOT / relative
        if not path.is_file():
            raise ArchitectureError(f"COMPLETIOND_PACKAGE_FILE_MISSING:{relative}")
        package_digest.update(relative.encode("utf-8") + b"\0")
        package_digest.update(sha256_file(path).encode("ascii") + b"\0")
    package_value = package_digest.hexdigest()
    config_path = COMPLETIOND_ROOT / "controller-config.json"
    config = read_json(config_path, {}, root=CAMPAIGN_ROOT)
    if not isinstance(config, dict):
        raise ArchitectureError("COMPLETIOND_CONFIG_INVALID")
    prior_digest = config.get("runtime_source_digest")
    config.update(
        {
            "candidate_tag": candidate_tag,
            "prepared_tag": prepared_tag,
            "expected_head": result["git"]["head"],
            "runtime_source_digest": result["runtime_source_digest"],
            "controller_package_digest": package_value,
            "source_freeze_status": f"FROZEN_{candidate_tag}",
        }
    )
    if prior_digest != result["runtime_source_digest"]:
        config["next_supervised_session_number"] = 1
    atomic_json(config_path, config, root=CAMPAIGN_ROOT)
    atomic_json(
        COMPLETIOND_ROOT / "controller-state.json",
        {
            "schema_version": 1,
            "status": "AUTH_REQUIRED",
            "reason": "NEW_SOURCE_FREEZE_REQUIRES_DATE_SPECIFIC_AUTH_AND_SUPERVISION",
            "armed": False,
            "permit_consumed": False,
            "runtime_source_digest": result["runtime_source_digest"],
            "controller_package_digest": package_value,
            "updated_at_utc": iso_utc(),
            **PAPER_SAFETY,
        },
        root=CAMPAIGN_ROOT,
    )
    result["completiond_config_updated"] = True
    result["controller_package_digest"] = package_value
    return result


def source_freeze(args: argparse.Namespace) -> dict[str, Any]:
    full_pytest = read_json(Path(args.full_pytest_evidence), {}, root=CAMPAIGN_ROOT) if args.full_pytest_evidence else {}
    safe_release = (
        read_json(Path(args.safe_release_regression_suite_evidence), {}, root=CAMPAIGN_ROOT)
        if args.safe_release_regression_suite_evidence
        else {}
    )
    reconciliation = read_json(Path(args.reconciliation), {}, root=CAMPAIGN_ROOT)
    result = build_source_freeze(
        candidate_tag=args.candidate_tag,
        prepared_tag=args.prepared_tag,
        full_pytest=full_pytest if isinstance(full_pytest, dict) else {},
        safe_release_regression_suite=safe_release if isinstance(safe_release, dict) else {},
        reconciliation=reconciliation if isinstance(reconciliation, dict) else {},
        output_path=SOURCE_FREEZE if args.execute else None,
    )
    return _bind_completiond_to_source_freeze(result) if args.execute else result


def source_freeze_next(args: argparse.Namespace) -> dict[str, Any]:
    full_pytest = read_json(Path(args.full_pytest_evidence), {}, root=CAMPAIGN_ROOT) if args.full_pytest_evidence else {}
    safe_release = (
        read_json(Path(args.safe_release_regression_suite_evidence), {}, root=CAMPAIGN_ROOT)
        if args.safe_release_regression_suite_evidence
        else {}
    )
    reconciliation = read_json(Path(args.reconciliation), {}, root=CAMPAIGN_ROOT)
    if not args.execute:
        tags = subprocess.check_output(["git", "tag", "--list"], cwd=REPOSITORY, text=True, timeout=30).splitlines()
        candidate_tag, prepared_tag = next_candidate_tags(tags)
        return {
            "status": "NEXT_SOURCE_FREEZE_PLAN",
            "candidate_tag": candidate_tag,
            "prepared_tag": prepared_tag,
            "full_pytest_evidence": args.full_pytest_evidence,
            "safe_release_regression_suite_evidence": args.safe_release_regression_suite_evidence,
            "reconciliation": args.reconciliation,
            "paper_only": True,
        }
    result = create_next_source_freeze(
        full_pytest=full_pytest if isinstance(full_pytest, dict) else {},
        safe_release_regression_suite=safe_release if isinstance(safe_release, dict) else {},
        reconciliation=reconciliation if isinstance(reconciliation, dict) else {},
        output_path=SOURCE_FREEZE,
    )
    return _bind_completiond_to_source_freeze(result)


def safe_release_evidence_import(args: argparse.Namespace) -> dict[str, Any]:
    return import_safe_release_evidence(
        report_path=Path(args.report),
        log_path=Path(args.log),
        binding_path=Path(args.binding),
        output_path=Path(args.output),
    )


def safe_release_evidence_import_raw(args: argparse.Namespace) -> dict[str, Any]:
    return import_safe_release_raw_evidence(
        command_path=Path(args.command_artifact), log_path=Path(args.log_artifact),
        exit_path=Path(args.exit_artifact), exclusions_path=Path(args.exclusions_artifact),
        output_path=Path(args.output),
    )


def completion_tick(args: argparse.Namespace) -> dict[str, Any]:
    facts = read_json(Path(args.facts), {}, root=CAMPAIGN_ROOT)
    if not isinstance(facts, dict):
        raise ArchitectureError("COMPLETION_FACTS_INVALID")
    if not args.execute:
        from app.paper_architecture.completion_coordinator import derive_completion_phase

        return {"status": "EXECUTION_NOT_REQUESTED", **derive_completion_phase(facts)}
    return CompletionCoordinator().tick(facts)


def build_completion_facts() -> dict[str, Any]:
    program = read_json(CAMPAIGN_ROOT / "state.json", {}, root=CAMPAIGN_ROOT)
    queue = read_json(QUEUE_PATH, {}, root=CAMPAIGN_ROOT)
    queue_rows = queue.get("items") if isinstance(queue, dict) and isinstance(queue.get("items"), list) else []
    statuses = {str(row.get("item_id")): str(row.get("status")) for row in queue_rows if isinstance(row, dict)}
    freeze = read_json(SOURCE_FREEZE, {}, root=CAMPAIGN_ROOT)
    freeze_status = validate_source_freeze(freeze) if freeze else {"ok": False, "blockers": ["SOURCE_FREEZE_MISSING"]}
    phase6 = read_json(PHASE6_ROOT / "session-index.json", {}, root=CAMPAIGN_ROOT)
    frozen_digest = str(freeze.get("runtime_source_digest") or "")
    phase6_validation = validate_supervised_session_index(
        phase6,
        expected_digest=frozen_digest,
        root=CAMPAIGN_ROOT,
    )
    phase6_summary = phase6_validation.get("summary") if isinstance(phase6_validation.get("summary"), dict) else {}
    recovery = read_json(CAMPAIGN_ROOT / "reports/operational-recovery-summary.json", {}, root=CAMPAIGN_ROOT)
    recovery_validation = validate_operational_recovery_summary(recovery, root=CAMPAIGN_ROOT)
    readiness = read_json(READINESS_AUDIT, {}, root=CAMPAIGN_ROOT)
    pilot = read_json(PILOT_ROOT / "session-index.json", {}, root=CAMPAIGN_ROOT)
    pilot_validation = validate_pilot_session_index(
        pilot,
        expected_digest=frozen_digest,
        root=CAMPAIGN_ROOT,
    )
    pilot_summary = pilot_validation.get("summary") if isinstance(pilot_validation.get("summary"), dict) else {}
    final = final_status()
    current_date = datetime.now(timezone.utc).astimezone(IST).date().isoformat()
    auth = auth_status(current_date)
    architecture_complete = isinstance(program, dict) and program.get("program_status") in {
        "ARCHITECTURE_COMPLETE_PENDING_OPERATIONAL_VALIDATION",
        "VALIDATION_IN_PROGRESS",
        "OPERATIONAL_EVIDENCE_PENDING",
        "PROJECT_COMPLETE_PAPER_ONLY",
    }
    validation_complete = all(
        statuses.get(item) == "PASSED"
        for item in (
            "final_serial_full_pytest",
            "final_source_safety_matrix",
            "offline_replay_matrix",
            "recovery_drills",
            "final_reconciliation",
            "final_source_freeze",
        )
    )
    blockers: list[str] = []
    if validation_complete and freeze and not freeze_status["ok"]:
        blockers.extend(freeze_status["blockers"])
    return {
        "architecture_complete": architecture_complete,
        "full_validation_complete": validation_complete,
        "source_frozen": freeze_status["ok"],
        "auth_prepared": auth.get("dhan_auth_status") == "READY" and auth.get("zerodha_auth_status") in {"READY", "NOT_REQUIRED"},
        "supervised_evidence_complete": phase6_validation["ok"] and phase6_summary.get("phase6_evidence_complete") is True,
        "recovery_operational_complete": recovery_validation["ok"],
        "readiness_verdict": readiness.get("verdict"),
        "pilot_evidence_complete": pilot_validation["ok"] and pilot_summary.get("pilot_complete") is True,
        "final_verdict": final.get("verdict"),
        "blockers": sorted(set(blockers)),
    }


def completion_refresh(args: argparse.Namespace) -> dict[str, Any]:
    facts = build_completion_facts()
    if not args.execute:
        from app.paper_architecture.completion_coordinator import derive_completion_phase

        return {"status": "EXECUTION_NOT_REQUESTED", "facts": facts, **derive_completion_phase(facts)}
    return CompletionCoordinator().tick(facts)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="PAPER-only completion architecture command facade")
    commands = parser.add_subparsers(dest="command", required=True)
    prepare = commands.add_parser("supervised-prepare")
    prepare.add_argument("--date", required=True)
    prepare.add_argument("--session-number", type=int, default=1)
    prepare.add_argument("--candidate-tag", required=True)
    prepare.add_argument("--execute", action="store_true")
    start = commands.add_parser("supervised-start")
    start.add_argument("--date", required=True)
    start.add_argument("--session-number", type=int, default=1)
    start.add_argument("--authorization", required=True)
    start.add_argument("--confirmation", required=True)
    start.add_argument("--emergency-stop-ready", required=True)
    start.add_argument("--execute", action="store_true")
    commands.add_parser("supervised-status")
    stop = commands.add_parser("supervised-stop")
    stop.add_argument("--execute", action="store_true")
    commands.add_parser("supervised-report")
    finalize = commands.add_parser("supervised-finalize")
    finalize.add_argument("--session-root", required=True)
    finalize.add_argument("--date", required=True)
    finalize.add_argument("--session-number", type=int, required=True)
    finalize.add_argument("--session-id", required=True)
    finalize.add_argument("--started-at-utc", required=True)
    finalize.add_argument("--expected-digest", required=True)
    finalize.add_argument("--controller-id", required=True)
    finalize.add_argument("--reconciliation", required=True)
    finalize.add_argument("--supervision", required=True)
    finalize.add_argument("--execute", action="store_true")
    recovery = commands.add_parser("recovery-drill")
    recovery.add_argument("drill_id", choices=sorted(DRILLS))
    recovery.add_argument("--execute", action="store_true")
    commands.add_parser("recovery-status")
    commands.add_parser("recovery-report")
    recovery_all = commands.add_parser("recovery-run-all")
    recovery_all.add_argument("--test-only", action="store_true")
    recovery_all.add_argument("--execute", action="store_true")
    recovery_summary = commands.add_parser("recovery-summarize")
    recovery_summary.add_argument("--execute", action="store_true")
    recovery_record_parser = commands.add_parser("recovery-record")
    recovery_record_parser.add_argument("--drill-id", required=True, choices=sorted(DRILLS))
    recovery_record_parser.add_argument("--evidence", required=True)
    recovery_record_parser.add_argument("--execute", action="store_true")
    audit = commands.add_parser("readiness-audit")
    audit.add_argument("--manifest", default=str(READINESS_MANIFEST))
    audit.add_argument("--build-default", action="store_true")
    audit.add_argument(
        "--certificate",
        default=str(REPOSITORY / "docs/PAPER_RUNTIME_READINESS_CERTIFICATE.md"),
    )
    commands.add_parser("readiness-report")
    pilot_prepare_parser = commands.add_parser("pilot-prepare")
    pilot_prepare_parser.add_argument("--date", required=True)
    pilot_prepare_parser.add_argument("--session-number", type=int, required=True)
    pilot_prepare_parser.add_argument("--operator-decision", required=True)
    pilot_prepare_parser.add_argument("--authorization", required=True)
    pilot_prepare_parser.add_argument("--risk-acknowledgement", required=True)
    pilot_prepare_parser.add_argument("--emergency-contact", required=True)
    pilot_prepare_parser.add_argument("--execute", action="store_true")
    pilot_start_parser = commands.add_parser("pilot-start")
    pilot_start_parser.add_argument("--permit", required=True)
    pilot_start_parser.add_argument("--execute", action="store_true")
    pilot_finalize_parser = commands.add_parser("pilot-finalize")
    pilot_finalize_parser.add_argument("--session-root", required=True)
    pilot_finalize_parser.add_argument("--date", required=True)
    pilot_finalize_parser.add_argument("--session-number", type=int, required=True)
    pilot_finalize_parser.add_argument("--session-id", required=True)
    pilot_finalize_parser.add_argument("--started-at-utc", required=True)
    pilot_finalize_parser.add_argument("--expected-digest", required=True)
    pilot_finalize_parser.add_argument("--controller-id", required=True)
    pilot_finalize_parser.add_argument("--reconciliation", required=True)
    pilot_finalize_parser.add_argument("--permit", required=True)
    pilot_finalize_parser.add_argument("--readiness", required=True)
    pilot_finalize_parser.add_argument("--execute", action="store_true")
    commands.add_parser("pilot-status")
    pilot_stop_parser = commands.add_parser("pilot-stop")
    pilot_stop_parser.add_argument("--execute", action="store_true")
    commands.add_parser("pilot-report")
    commands.add_parser("final-status")
    final_certify_parser = commands.add_parser("final-certify")
    final_certify_parser.add_argument("--execute", action="store_true")
    final_backup_parser = commands.add_parser("final-backup")
    final_backup_parser.add_argument("--execute", action="store_true")
    today_ist = datetime.now(timezone.utc).astimezone(IST).date().isoformat()
    daily_auth_prepare_parser = commands.add_parser("daily-auth-prepare")
    daily_auth_prepare_parser.add_argument("--date", default=today_ist)
    daily_auth_prepare_parser.add_argument("--dhan-status", required=True, choices=["READY", "BLOCKED"])
    daily_auth_prepare_parser.add_argument(
        "--zerodha-status",
        required=True,
        choices=["READY", "BLOCKED", "NOT_REQUIRED"],
    )
    daily_auth_prepare_parser.add_argument("--secrets-shared", required=True, choices=["NO"])
    daily_auth_prepare_parser.add_argument("--execute", action="store_true")
    commands.add_parser("daily-auth-status").add_argument("--date", default=today_ist)
    daily_ready = commands.add_parser("daily-readiness")
    daily_ready.add_argument("--date", default=today_ist)
    daily_ready.add_argument("--execute", action="store_true")
    daily_start = commands.add_parser("daily-start", parents=[])
    daily_start.add_argument("--date", default=today_ist)
    daily_start.add_argument("--session-number", type=int, default=1)
    daily_start.add_argument("--confirm-present-and-monitoring", action="store_true")
    daily_start.add_argument("--confirm-emergency-stop-ready", action="store_true")
    daily_start.add_argument("--execute", action="store_true")
    commands.add_parser("daily-report")
    reconcile_parser = commands.add_parser("reconcile")
    reconcile_parser.add_argument("--date", default=today_ist)
    reconcile_parser.add_argument("--output")
    reconcile_parser.add_argument("--execute", action="store_true")
    commands.add_parser("controller-status")
    freeze = commands.add_parser("source-freeze")
    freeze.add_argument("--candidate-tag", required=True)
    freeze.add_argument("--prepared-tag", required=True)
    freeze.add_argument("--full-pytest-evidence")
    freeze.add_argument("--safe-release-regression-suite-evidence")
    freeze.add_argument("--reconciliation", required=True)
    freeze.add_argument("--execute", action="store_true")
    next_freeze = commands.add_parser("source-freeze-next")
    next_freeze.add_argument("--full-pytest-evidence")
    next_freeze.add_argument("--safe-release-regression-suite-evidence")
    next_freeze.add_argument("--reconciliation", required=True)
    next_freeze.add_argument("--execute", action="store_true")
    evidence_import = commands.add_parser("safe-release-evidence-import")
    evidence_import.add_argument("--report", required=True)
    evidence_import.add_argument("--log", required=True)
    evidence_import.add_argument("--binding", required=True)
    evidence_import.add_argument("--output", required=True)
    raw_import = commands.add_parser("safe-release-evidence-import-raw")
    raw_import.add_argument("--command-artifact", required=True)
    raw_import.add_argument("--log-artifact", required=True)
    raw_import.add_argument("--exit-artifact", required=True)
    raw_import.add_argument("--exclusions-artifact", required=True)
    raw_import.add_argument("--output", required=True)
    tick = commands.add_parser("completion-tick")
    tick.add_argument("--facts", required=True)
    tick.add_argument("--execute", action="store_true")
    commands.add_parser("completion-status")
    refresh = commands.add_parser("completion-refresh")
    refresh.add_argument("--execute", action="store_true")
    queue_init = commands.add_parser("validation-init")
    queue_init.add_argument("--force", action="store_true")
    queue_run = commands.add_parser("validation-run-next")
    queue_run.add_argument("--completed-state", action="append", default=[])
    commands.add_parser("validation-status")
    return parser


def dispatch(args: argparse.Namespace) -> Any:
    if args.command == "supervised-prepare":
        return supervised_prepare(args)
    if args.command in {"supervised-start", "daily-start"}:
        return supervised_start(args)
    if args.command in {"supervised-status", "controller-status"}:
        return {"phase6": Phase6Controller().status(), "completiond": completiond_state()}
    if args.command == "supervised-stop":
        return supervised_stop(args)
    if args.command in {"supervised-report", "daily-report"}:
        return supervised_report(args)
    if args.command == "supervised-finalize":
        return supervised_finalize(args)
    if args.command == "recovery-drill":
        return recovery_run(args)
    if args.command == "recovery-status":
        return recovery_architecture_status()
    if args.command == "recovery-report":
        return {"reports": [str(path) for path in sorted((CAMPAIGN_ROOT / "restore-drills").glob("*/test-result.json"))]}
    if args.command == "recovery-run-all":
        return recovery_run_all(args)
    if args.command == "recovery-summarize":
        return recovery_summarize(args)
    if args.command == "recovery-record":
        return recovery_record(args)
    if args.command == "readiness-audit":
        return readiness_audit(args)
    if args.command == "readiness-report":
        return read_json(READINESS_AUDIT, {"status": "NOT_RUN"}, root=CAMPAIGN_ROOT)
    if args.command == "pilot-prepare":
        return pilot_prepare(args)
    if args.command == "pilot-start":
        return pilot_start(args)
    if args.command == "pilot-finalize":
        return pilot_finalize(args)
    if args.command == "pilot-status":
        return PilotController().status()
    if args.command == "pilot-stop":
        return pilot_stop(args)
    if args.command == "pilot-report":
        return {"reports": [str(path) for path in sorted(PILOT_ROOT.glob("sessions/*/*/post-session-summary.json"))]}
    if args.command == "final-status":
        return final_status()
    if args.command == "final-certify":
        return final_certify(args)
    if args.command == "final-backup":
        return final_backup(args)
    if args.command == "daily-auth-prepare":
        return daily_auth_prepare(args)
    if args.command == "daily-auth-status":
        return auth_status(args.date)
    if args.command == "daily-readiness":
        return daily_readiness(args)
    if args.command == "reconcile":
        return reconcile(args)
    if args.command == "validation-init":
        if QUEUE_PATH.exists() and not args.force:
            return {"status": "QUEUE_ALREADY_EXISTS", "path": str(QUEUE_PATH)}
        return initialize_queue()
    if args.command == "validation-run-next":
        return run_next_market_independent(completed_states=set(args.completed_state))
    if args.command == "validation-status":
        return read_json(QUEUE_PATH, {"status": "NOT_INITIALIZED"}, root=CAMPAIGN_ROOT)
    if args.command == "source-freeze":
        return source_freeze(args)
    if args.command == "source-freeze-next":
        return source_freeze_next(args)
    if args.command == "safe-release-evidence-import":
        return safe_release_evidence_import(args)
    if args.command == "safe-release-evidence-import-raw":
        return safe_release_evidence_import_raw(args)
    if args.command == "completion-tick":
        return completion_tick(args)
    if args.command == "completion-status":
        return CompletionCoordinator().status()
    if args.command == "completion-refresh":
        return completion_refresh(args)
    raise ArchitectureError(f"UNKNOWN_COMMAND:{args.command}")


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        result = dispatch(args)
    except (ArchitectureError, OSError, subprocess.SubprocessError, ValueError) as exc:
        emit({"status": "BLOCKED", "reason": str(exc), "paper_only": True})
        return 1
    emit(result)
    if isinstance(result, dict) and (
        result.get("status") in {"FAILED", "BLOCKED", "PILOT_PERMIT_REJECTED", ARCHITECTURE_VERDICT}
        or result.get("verdict") in {"BLOCKED", "INCONCLUSIVE"}
    ):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
