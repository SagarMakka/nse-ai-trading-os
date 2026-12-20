from __future__ import annotations

import json
import os
import time as time_module
from datetime import datetime, time, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.paper_architecture import common
from app.paper_architecture.common import ArchitectureError, EvidenceClass
from app.paper_architecture.completion_coordinator import CompletionCoordinator, derive_completion_phase
from app.paper_architecture.evidence_pipeline import build_claim_manifest, register_evidence
from app.paper_architecture.phase6_calendar import start_window, validate_market_date
from app.paper_architecture.phase6_evidence_collector import build_runtime_session_evidence, collect_supervised_session_report
from app.paper_architecture.phase6_gate import REQUIRED_START_FACTS, evaluate_start_gate
from app.paper_architecture.phase6_permit import build_supervised_permit
from app.paper_architecture.phase6_provider_readiness import normalize_provider_readiness, validate_live_readiness_evidence
from app.paper_architecture.phase6_session_classifier import (
    classify_supervised_session,
    counted_session_summary,
    validate_supervised_session_index,
)
from app.paper_architecture.phase6_supervision import (
    CONFIRMATION,
    EMERGENCY_READY,
    authorization_text,
    create_supervision_record,
    validate_supervision_record,
)
from app.paper_architecture.pilot_controller import PilotController, PilotState
from app.paper_architecture.pilot_evidence_collector import collect_pilot_session_report
from app.paper_architecture.pilot_evidence import (
    classify_pilot_session,
    pilot_summary,
    validate_pilot_session_index,
)
from app.paper_architecture.pilot_permit import (
    PILOT_CONTACT,
    PILOT_DECISION,
    PILOT_RISK,
    build_pilot_permit,
    validate_pilot_start_window,
)
from app.paper_architecture.production_certificate import (
    FINAL_REQUIREMENTS,
    evaluate_final_backup_admission,
    evaluate_final_certification,
    evaluate_production_release_admission,
)
from app.paper_architecture.production_release import (
    FINAL_COMMIT_SUBJECT,
    create_production_release,
    next_production_tag,
    production_release_plan,
)
from app.paper_architecture.readiness_audit import (
    CLAIMS,
    SOURCE_FREEZE_CANONICAL_CLAIMS,
    SOURCE_FREEZE_TEST_CLAIMS,
    VERIFIED_REQUIRED,
    build_default_readiness_manifest,
    evaluate_readiness_manifest,
)
from app.paper_architecture.recovery_drills import (
    DRILLS,
    REQUIRED_OPERATIONAL_DRILLS,
    aggregate_operational_recovery,
    validate_operational_recovery_summary,
)
from app.paper_architecture.source_freeze import (
    _source_freeze_tag_plan,
    build_source_freeze,
    import_safe_release_evidence,
    import_safe_release_raw_evidence,
    next_candidate_tags,
    validate_source_freeze,
)


def test_safe_release_evidence_imports_real_style_artifacts(monkeypatch, tmp_path: Path) -> None:
    import app.paper_architecture.source_freeze as module

    campaign = tmp_path / "campaign"
    campaign.mkdir()
    monkeypatch.setattr(module, "CAMPAIGN_ROOT", campaign)
    report = tmp_path / "certification.txt"
    report.write_text(
        "broad_result=PASS; exit=0; 7665 passed; failed=0; errors=0; skipped=0; xfail=0\n"
        "broad_command=env PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=. pytest -q tests\n"
        + "\n".join(f"exclusion_{i}=tests/test_{i}.py" for i in range(1, 12)),
        encoding="utf-8",
    )
    # Replace the authoritative set for this isolated real-style fixture.
    exclusions = frozenset(f"tests/test_{i}.py" for i in range(1, 12))
    monkeypatch.setattr(module, "SAFE_RELEASE_EXCLUSIONS", exclusions)
    expected_head = "a" * 40
    monkeypatch.setattr(module, "git_identity", lambda repository=module.REPOSITORY: {"head": expected_head, "tags_at_head": []})
    monkeypatch.setattr(module, "runtime_source_digest", lambda: "b" * 64)
    monkeypatch.setattr(module.subprocess, "check_output", lambda *args, **kwargs: expected_head)
    log = tmp_path / "suite.log"
    log.write_text("7665 passed, 0 failed, 0 errors, 0 skipped, 0 xfail\n", encoding="utf-8")
    binding = tmp_path / "binding.txt"
    binding.write_text("R21_8_2_COMMIT=" + expected_head + "\nSAFE_RELEASE_PASSED=7665\n", encoding="utf-8")
    output = campaign / "reports" / "safe.json"
    result = import_safe_release_evidence(report_path=report, log_path=log, binding_path=binding, output_path=output)
    assert result["suite_type"] == "SAFE_RELEASE_REGRESSION_SUITE"
    assert result["passed"] == 7665 and result["exit_code"] == 0
    assert set(result["exclusions"]) == exclusions
    assert output.is_file()
    assert module._safe_release_regression_evidence_blockers(result, expected_head=expected_head, expected_digest=result["runtime_source_digest"]) == []


def test_safe_release_import_rejects_missing_input(monkeypatch, tmp_path: Path) -> None:
    import app.paper_architecture.source_freeze as module

    monkeypatch.setattr(module, "CAMPAIGN_ROOT", tmp_path / "campaign")
    with pytest.raises(ArchitectureError, match="SAFE_RELEASE_INPUT_UNAVAILABLE"):
        import_safe_release_evidence(
            report_path=tmp_path / "missing-report",
            log_path=tmp_path / "missing-log",
            binding_path=tmp_path / "missing-binding",
            output_path=tmp_path / "campaign" / "safe.json",
        )


def test_safe_release_raw_import_parses_real_artifacts(monkeypatch, tmp_path: Path) -> None:
    import app.paper_architecture.source_freeze as module
    campaign = tmp_path / "campaign"; campaign.mkdir()
    monkeypatch.setattr(module, "CAMPAIGN_ROOT", campaign)
    exclusions = sorted(module.SAFE_RELEASE_EXCLUSIONS)
    command = tmp_path / "command"; command.write_text("env PYTHONDONTWRITEBYTECODE=1 pytest -q tests " + " ".join(f"--ignore={x}" for x in exclusions))
    log = tmp_path / "log"; log.write_text("7667 passed, 152 warnings in 1.0s (0:00:01)\n")
    exit_file = tmp_path / "exit"; exit_file.write_text("0\n")
    excl = tmp_path / "exclusions"; excl.write_text("\n".join(exclusions) + "\n")
    monkeypatch.setattr(module, "git_identity", lambda repository=module.REPOSITORY: {"head": "a" * 40, "tags_at_head": []})
    monkeypatch.setattr(module, "runtime_source_digest", lambda: "b" * 64)
    result = import_safe_release_raw_evidence(command_path=command, log_path=log, exit_path=exit_file, exclusions_path=excl, output_path=campaign / "safe.json")
    assert result["passed"] == 7667
    assert module._safe_release_regression_evidence_blockers(result, expected_head="a" * 40, expected_digest="b" * 64) == []
    log.write_text("7667 passed, 1 failed in 1.0s\n")
    with pytest.raises(ArchitectureError, match="SAFE_RELEASE_RAW_SUMMARY"):
        import_safe_release_raw_evidence(command_path=command, log_path=log, exit_path=exit_file, exclusions_path=excl, output_path=campaign / "bad.json")
from app.paper_architecture.validation_queue import (
    build_validation_run_evidence,
    default_items,
    initialize_queue,
    mark_interrupted_validations_failed,
    run_next_market_independent,
    validate_queue,
    validate_queue_source_binding,
)


DIGEST = "a" * 64
TARGET_DATE = "2026-07-22"
SUPERVISION_TIME = datetime(2026, 7, 22, 5, 0, tzinfo=timezone.utc)


def _start_facts(**overrides):
    facts = {key: True for key in REQUIRED_START_FACTS}
    facts.update(overrides)
    return facts


def _supervision_record() -> dict:
    return {
        "schema_version": 1,
        "recorded_at_utc": SUPERVISION_TIME.isoformat(),
        "target_session_date": TARGET_DATE,
        "operator_authorization": authorization_text(1),
        "operator_confirmation": CONFIRMATION,
        "emergency_stop_ready": EMERGENCY_READY,
        "candidate_digest": DIGEST,
        "controller_id": "controller-1",
    }


def _session_evidence(**overrides) -> dict:
    payload = {
        "session_id": "session-1",
        "session_date_ist": TARGET_DATE,
        "session_mode": "SUPERVISED",
        "runtime_source_digest": DIGEST,
        "startup_status": "STARTED",
        "shutdown_status": "CLEAN",
        "reconciliation_verdict": "READY_CANONICAL_ACTIVE",
        "issue_codes": [],
        "paper_only": True,
        "live_order_path_called": False,
        "canonical_healthy": True,
        "projection_healthy": True,
        "monitor_owner_verified": True,
        "operator_supervision_verified": True,
        "market_calendar_valid": True,
        "runtime_during_valid_market_session": True,
        "runtime_identity_bound": True,
        "cycle_identity_bound": True,
        "cycle_evidence_complete": True,
        "cycles_run": 10,
        "healthy_data_cycles": 10,
        "orders_count": 0,
        "entries_count": 0,
        "exits_count": 0,
        "natural_no_trade": True,
        "order_position_exit_pnl_audit_complete": False,
        "pnl_idempotent": True,
        "no_duplicate_economic_events": True,
        "entry_exit_event_provenance_valid": True,
        "eod_completed": True,
        "daily_accounting_reconciled": True,
        "dhan_primary_data_observed": True,
        "zerodha_fallback_observed": True,
        "natural_paper_exit_observed": False,
        "natural_exit_reasons": [],
    }
    payload.update(overrides)
    return payload


def _readiness_source_freeze_payload() -> dict:
    return {
        "status": "SOURCE_FROZEN",
        "paper_only": True,
        "allow_live_trading": False,
        "live_order_enabled": False,
        "real_broker_execution_disabled_required": True,
        "full_pytest": {"exit_code": 0, "summary": "1 passed"},
        "reconciliation": {
            "primary_verdict": "READY_CANONICAL_ACTIVE",
            "issue_codes": [],
            "position_counts": {"OPEN": 0, "EXIT_PENDING": 0, "TOTAL_ORDERS": 0},
            "pnl": {"result": "MATCH"},
            "transition_idempotency": {"result": "MATCH"},
            "execution_store": {
                "sqlite_authority": "CANONICAL",
                "canonical_sqlite": {
                    "state": "ACTIVE_CANONICAL_SQLITE",
                    "active": True,
                    "integrity_check": "ok",
                    "silent_json_fallback": False,
                    "schema_version": 1,
                    "supported_schema_version": 1,
                    "generation": "generation-1",
                    "activation_manifest": "manifest-1",
                    "marker_status": "ACTIVE",
                    "marker": {
                        "status": "ACTIVE",
                        "generation": "generation-1",
                        "manifest_id": "manifest-1",
                        "json_authority": "PROJECTION_ONLY",
                        "no_json_fallback": True,
                    },
                    "projection_health": {"status": "OK"},
                    "operation_identity": {"status": "OK"},
                },
            },
        },
    }


def _provider_results(*, use_zerodha: bool = False, ready_count: int = 20, minimum: int = 20, include_symbols: bool = True):
    symbols = [f"SYM{index:02d}" for index in range(30)] if include_symbols else []
    return {
        "core": {
            "returncode": 2 if use_zerodha else 0,
            "payload": {"status": "NO_DATA" if use_zerodha else "CORE_DATA_READY", "usable_for_strategy": not use_zerodha},
        },
        "dhan": {
            "returncode": 2 if use_zerodha else 0,
            "payload": {
                "provider_readiness_state": "PROVIDER_NOT_READY" if use_zerodha else "CORE_DATA_READY",
                "diagnostic_status": "BLOCKED_PROVIDER_DATA" if use_zerodha else "DHAN_LTP_READY",
                "trading_ready": not use_zerodha,
                "live_probe_success": not use_zerodha,
                "event_evidence_status": "DHAN_EVENT_TIME_NOT_READY" if use_zerodha else "DHAN_EVENT_TIME_READY",
                "event_ready_symbol_count": 0 if use_zerodha else 6,
                "fresh_ltp_count": 0 if use_zerodha else 6,
                "cooldown_active": False,
            },
        },
        "zerodha": {
            "returncode": 0,
            "payload": {
                "status": "ZERODHA_BACKUP_READY",
                "trade_event_evidence_ready": True,
                "trade_event_evidence_status": "PROVIDER_EVENT_TIME_READY",
                "ltp_event_timestamp_ambiguous": False,
                "trade_authorizing_ready": True,
            },
        },
        "final30": {
            "returncode": 0,
            "payload": {
                "validation_status": "PASS",
                "market_date": TARGET_DATE,
                "final30": {
                    "date": TARGET_DATE,
                    "final_30_count": 30,
                    "final_30_symbols": symbols,
                    "final30_trade_data_status": "FINAL30_TRADE_DATA_READY",
                    "trade_data_ready_count": ready_count,
                    "min_trade_ready_final30": minimum,
                },
            },
        },
    }


def _router_ready_payload() -> dict:
    symbols = [f"SYM{index:02d}" for index in range(30)]
    return {
        "data_router_status": "ROUTER_READY",
        "fresh_ltp_count": 30,
        "missing_ltp_count": 0,
        "stale_ltp_count": 0,
        "fresh_candle_count": 30,
        "missing_candle_count": 0,
        "stale_candle_count": 0,
        "provider_disagreement_count": 0,
        "selected_ltp_sources": {symbol: "dhan" for symbol in symbols},
        "selected_candle_sources": {symbol: "zerodha" for symbol in symbols},
    }


def test_atomic_json_is_private_and_refuses_escape(tmp_path: Path) -> None:
    root = tmp_path / "campaign"
    root.mkdir(mode=0o700)
    target = root / "state.json"
    common.atomic_json(target, {"ok": True}, root=root)
    assert json.loads(target.read_text()) == {"ok": True}
    assert target.stat().st_mode & 0o777 == 0o600
    with pytest.raises(ArchitectureError, match="outside campaign root"):
        common.atomic_json(tmp_path / "outside.json", {}, root=root)


def test_external_path_refuses_symlink_parent(tmp_path: Path) -> None:
    root = tmp_path / "campaign"
    root.mkdir()
    target = tmp_path / "target"
    target.mkdir()
    (root / "link").symlink_to(target, target_is_directory=True)
    with pytest.raises(ArchitectureError):
        common.require_external_path(root / "link/evidence.json", root=root)
    inside = root / "inside"
    inside.mkdir()
    (root / "internal-link").symlink_to(inside, target_is_directory=True)
    with pytest.raises(ArchitectureError, match="symlink"):
        common.require_external_path(root / "internal-link/evidence.json", root=root)


def test_readiness_evidence_reference_rejects_symlink(monkeypatch, tmp_path: Path) -> None:
    import app.paper_architecture.readiness_audit as audit

    evidence = tmp_path / "evidence.json"
    evidence.write_text("{}\n")
    symlink = tmp_path / "evidence-link.json"
    symlink.symlink_to(evidence)
    monkeypatch.setattr(audit, "CAMPAIGN_ROOT", tmp_path)

    ok, blockers = audit._verify_reference({
        "path": str(symlink),
        "sha256": common.sha256_file(evidence),
    })

    assert ok is False
    assert "EVIDENCE_PATH_UNSAFE" in blockers


def test_phase6_gate_is_fail_closed() -> None:
    assert evaluate_start_gate(_start_facts())["state"] == "READY_TO_START"
    blocked = evaluate_start_gate(_start_facts(provider_ready=False))
    assert blocked["state"] == "PROVIDER_NOT_READY"
    assert blocked["blockers"] == ["PROVIDER_READY"]
    assert evaluate_start_gate(_start_facts(market_open=False))["ready"] is False
    assert evaluate_start_gate(_start_facts(deadline_future=False))["ready"] is False


def test_supervision_rejects_future_date_and_outside_window() -> None:
    with pytest.raises(ArchitectureError, match="NOT_CURRENT"):
        create_supervision_record(
            target_date="2026-07-23",
            candidate_digest=DIGEST,
            controller_id="controller-1",
            session_number=1,
            authorization=authorization_text(1),
            confirmation=CONFIRMATION,
            emergency_stop_ready=EMERGENCY_READY,
            now=SUPERVISION_TIME,
        )
    with pytest.raises(ArchitectureError, match="OUTSIDE_MONITORING_WINDOW"):
        create_supervision_record(
            target_date=TARGET_DATE,
            candidate_digest=DIGEST,
            controller_id="controller-1",
            session_number=1,
            authorization=authorization_text(1),
            confirmation=CONFIRMATION,
            emergency_stop_ready=EMERGENCY_READY,
            now=datetime(2026, 7, 22, 0, 0, tzinfo=timezone.utc),
        )


def test_supervision_record_is_exact_and_current() -> None:
    record = create_supervision_record(
        target_date=TARGET_DATE,
        candidate_digest=DIGEST,
        controller_id="controller-1",
        session_number=1,
        authorization=authorization_text(1),
        confirmation=CONFIRMATION,
        emergency_stop_ready=EMERGENCY_READY,
        now=SUPERVISION_TIME,
    )
    assert validate_supervision_record(
        record,
        target_date=TARGET_DATE,
        candidate_digest=DIGEST,
        controller_id="controller-1",
        session_number=1,
    )["ok"] is True


def test_calendar_uses_repository_authority(monkeypatch) -> None:
    monkeypatch.setattr(
        "app.exchange_calendar.calendar_status",
        lambda _segment, _now: {
            "calendar_status": "MARKET_OPEN",
            "date_ist": TARGET_DATE,
            "market_holiday": False,
        },
    )
    result = validate_market_date(TARGET_DATE, now=SUPERVISION_TIME)
    assert result["ok"] is True
    window = start_window(TARGET_DATE, now=SUPERVISION_TIME)
    assert window["within_safe_start_window"] is True


def test_provider_readiness_accepts_dhan_primary_with_actual_final30() -> None:
    result = normalize_provider_readiness(_provider_results(), TARGET_DATE)
    assert result["ready"] is True
    assert result["selected_provider"] == "DHAN"
    assert result["final30_unique_count"] == 30


def test_provider_readiness_accepts_core_ltp_label_without_final30_implication() -> None:
    payload = _provider_results()
    payload["dhan"]["payload"]["diagnostic_status"] = "CORE_LTP_READY"

    result = normalize_provider_readiness(payload, TARGET_DATE)

    assert result["dhan_event_ready"] is True
    assert result["ready"] is True
    assert result["selected_provider"] == "DHAN"


def test_zerodha_down_does_not_block_when_dhan_final30_ready() -> None:
    payload = _provider_results()
    payload["dhan"]["payload"]["diagnostic_status"] = "CORE_LTP_READY"
    payload["zerodha"] = {
        "returncode": 2,
        "payload": {
            "status": "ZERODHA_PROVIDER_DOWN",
            "trade_event_evidence_ready": False,
            "trade_event_evidence_status": "EVENT_TIME_MISSING_NOT_TRADE_AUTHORIZING",
            "trade_authorizing_ready": False,
            "provider_status": "ZERODHA_RATE_LIMITED",
        },
    }

    result = normalize_provider_readiness(payload, TARGET_DATE)

    assert result["ready"] is True
    assert result["selected_provider"] == "DHAN"
    assert result["zerodha_ready"] is False
    assert "NO_APPROVED_PROVIDER_EVENT_EVIDENCE" not in result["blockers"]


def test_provider_readiness_accepts_final30_data_when_prestart_entry_gate_blocks() -> None:
    payload = _provider_results()
    payload["final30"] = {
        "returncode": 1,
        "payload": {
            "validation_status": "FAIL",
            "market_date": TARGET_DATE,
            "provider_status": "OK",
            "provider_trading_ready": True,
            "paper_entry_allowed": {
                "paper_entry_allowed": False,
                "blockers": [
                    "SESSION_NOT_RUNNING",
                    "MONITOR_OWNER_NOT_ACTIVE",
                    "RUNTIME_SCHEMA_REQUIRED_KEY_MISSING:paper_transaction_journal.json:transaction_id",
                ],
                "paper_transaction_blocker": "PAPER_TRANSACTION_RECOVERY_REQUIRED",
                "runtime_schema_blockers": [
                    "RUNTIME_SCHEMA_REQUIRED_KEY_MISSING:paper_transaction_journal.json:transaction_id",
                ],
            },
            "final30": {
                "date": TARGET_DATE,
                "final_30_count": 30,
                "final_30_symbols": [f"SYM{index:02d}" for index in range(30)],
                "final30_trade_data_status": "FINAL30_TRADE_DATA_READY",
                "trade_data_ready_count": 30,
                "min_trade_ready_final30": 20,
            },
        },
    }

    result = normalize_provider_readiness(payload, TARGET_DATE)

    assert result["ready"] is True
    assert result["final30_ready"] is True
    assert result["final30_command_returncode"] == 1
    assert result["final30_prestart_entry_blockers_ignored"] is True


def test_provider_readiness_accepts_event_time_valid_zerodha_fallback() -> None:
    result = normalize_provider_readiness(_provider_results(use_zerodha=True), TARGET_DATE)
    assert result["ready"] is True
    assert result["selected_provider"] == "ZERODHA"


def test_provider_readiness_keeps_dhan_candle_zero_blocked_with_exact_blocker() -> None:
    payload = _provider_results(use_zerodha=True)
    payload["core"]["payload"] = {
        "status": "CORE_LTP_ONLY",
        "reason": "CORE_LTP_ONLY",
        "provider_status": "OK",
        "provider_block_reason": "DHAN_CANDLE_PROVIDER_ERROR",
        "ltp_count": 6,
        "candle_count": 0,
        "usable_for_strategy": False,
    }
    payload["zerodha"]["payload"]["status"] = "ZERODHA_PROVIDER_PARTIAL"
    payload["zerodha"]["payload"]["trade_event_evidence_ready"] = False
    payload["zerodha"]["payload"]["trade_authorizing_ready"] = False
    payload["final30"]["returncode"] = 2
    payload["final30"]["payload"]["validation_status"] = "FAIL"
    payload["final30"]["payload"]["final30"]["final30_trade_data_status"] = "FINAL30_NOT_TRADE_READY"
    payload["final30"]["payload"]["final30"]["trade_data_ready_count"] = 0
    payload["final30"]["payload"]["final30"]["exact_blocker"] = "PROGRESSIVE_MIN_VALIDATED_SYMBOLS_NOT_MET"

    result = normalize_provider_readiness(payload, TARGET_DATE)

    assert result["ready"] is False
    assert "DHAN_CANDLE_PROVIDER_ERROR" in result["blockers"]
    assert "FINAL30_NOT_READY" in result["blockers"]


def test_provider_readiness_accepts_dhan_event_with_zerodha_current_day_candles() -> None:
    payload = _provider_results()
    payload["core"] = {
        "returncode": 2,
        "payload": {
            "status": "CORE_LTP_ONLY",
            "provider_status": "OK",
            "provider_block_reason": "DHAN_CANDLE_PROVIDER_ERROR",
            "usable_for_strategy": False,
        },
    }
    payload["final30"]["payload"]["market_data_router"] = _router_ready_payload()

    result = normalize_provider_readiness(payload, TARGET_DATE)

    assert result["ready"] is True
    assert result["selected_provider"] == "DHAN_LTP_ZERODHA_CANDLES"
    assert result["selected_ltp_provider"] == "DHAN"
    assert result["selected_candle_provider"] == "ZERODHA"


def test_provider_readiness_rejects_zerodha_candles_without_dhan_event_evidence() -> None:
    payload = _provider_results(use_zerodha=True)
    payload["zerodha"]["payload"]["trade_event_evidence_ready"] = False
    payload["zerodha"]["payload"]["trade_event_evidence_status"] = "EVENT_TIME_MISSING_NOT_TRADE_AUTHORIZING"
    payload["zerodha"]["payload"]["trade_authorizing_ready"] = False
    payload["dhan"]["payload"].update(
        {
            "diagnostic_status": "BLOCKED_PROVIDER_DATA",
            "live_probe_success": False,
            "event_evidence_status": "DHAN_EVENT_TIME_NOT_READY",
            "event_ready_symbol_count": 0,
            "fresh_ltp_count": 6,
        }
    )
    payload["final30"]["payload"]["market_data_router"] = _router_ready_payload()

    result = normalize_provider_readiness(payload, TARGET_DATE)

    assert result["ready"] is False
    assert result["selected_provider"] is None
    assert result["mixed_provider_rejection_reason"] == "MIXED_PROVIDER_REJECTED_DHAN_EVENT_EVIDENCE_MISSING"
    assert "MIXED_PROVIDER_REJECTED_DHAN_EVENT_EVIDENCE_MISSING" in result["blockers"]


def test_provider_readiness_does_not_select_dhan_without_core_cache() -> None:
    payload = _provider_results()
    payload["core"] = {
        "returncode": 1,
        "payload": {"status": "NO_DATA", "usable_for_strategy": False},
    }
    result = normalize_provider_readiness(payload, TARGET_DATE)
    assert result["dhan_ready"] is True
    assert result["zerodha_ready"] is True
    assert result["selected_provider"] == "ZERODHA"
    assert result["ready"] is True


def test_provider_readiness_rejects_declared_count_without_identities() -> None:
    result = normalize_provider_readiness(_provider_results(include_symbols=False), TARGET_DATE)
    assert result["ready"] is False
    assert "FINAL30_NOT_READY" in result["blockers"]


def test_provider_readiness_enforces_configured_minimum() -> None:
    result = normalize_provider_readiness(_provider_results(ready_count=19, minimum=20), TARGET_DATE)
    assert result["ready"] is False


def test_provider_readiness_rejects_ambiguous_backup_event_time() -> None:
    payload = _provider_results(use_zerodha=True)
    payload["zerodha"]["payload"]["ltp_event_timestamp_ambiguous"] = True
    result = normalize_provider_readiness(payload, TARGET_DATE)
    assert result["ready"] is False
    assert result["selected_provider"] is None


def test_live_readiness_evidence_requires_fresh_unconsumed_bound_proof() -> None:
    now = datetime(2026, 7, 22, 5, 5, tzinfo=timezone.utc)
    payload = {
        "status": "READY",
        "target_session_date": TARGET_DATE,
        "runtime_source_digest": DIGEST,
        "permit_consumed": False,
        "runtime_started": False,
        "provider_readiness": {"ready": True},
        "market_data_plane_readiness": {"ready": True},
        "reconciliation_ready": True,
        "strategy_data_eligible": True,
        "created_at_utc": "2026-07-22T05:00:00Z",
    }
    assert validate_live_readiness_evidence(
        payload, target_date=TARGET_DATE, expected_digest=DIGEST, now=now
    )["ok"] is True
    stale = validate_live_readiness_evidence(
        {**payload, "created_at_utc": "2026-07-22T04:40:00Z"},
        target_date=TARGET_DATE,
        expected_digest=DIGEST,
        now=now,
    )
    assert "LIVE_READINESS_STALE" in stale["blockers"]
    consumed = validate_live_readiness_evidence(
        {**payload, "permit_consumed": True},
        target_date=TARGET_DATE,
        expected_digest=DIGEST,
        now=now,
    )
    assert "LIVE_READINESS_PERMIT_ALREADY_CONSUMED" in consumed["blockers"]
    stopped_plane = validate_live_readiness_evidence(
        {**payload, "market_data_plane_readiness": {"ready": False}},
        target_date=TARGET_DATE,
        expected_digest=DIGEST,
        now=now,
    )
    assert "LIVE_READINESS_MARKET_DATA_PLANE_NOT_READY" in stopped_plane["blockers"]


def test_supervised_permit_requires_all_gates() -> None:
    permit = build_supervised_permit(
        target_date=TARGET_DATE,
        session_number=1,
        controller_id="controller-1",
        candidate_digest=DIGEST,
        supervision_record=_supervision_record(),
        start_facts=_start_facts(),
        issued_at=SUPERVISION_TIME,
    )
    assert permit["permit_type"] == "SUPERVISED"
    assert permit["expected_runtime_source_digest"] == DIGEST
    with pytest.raises(ArchitectureError, match="PHASE6_START_GATE_BLOCKED"):
        build_supervised_permit(
            target_date=TARGET_DATE,
            session_number=1,
            controller_id="controller-1",
            candidate_digest=DIGEST,
            supervision_record=_supervision_record(),
            start_facts=_start_facts(provider_ready=False),
            issued_at=SUPERVISION_TIME,
        )
    with pytest.raises(ArchitectureError, match="MARKET_NOT_OPEN"):
        build_supervised_permit(
            target_date=TARGET_DATE,
            session_number=1,
            controller_id="controller-1",
            candidate_digest=DIGEST,
            supervision_record={**_supervision_record(), "recorded_at_utc": "2026-07-22T03:44:00Z"},
            start_facts=_start_facts(),
            issued_at=datetime(2026, 7, 22, 3, 44, tzinfo=timezone.utc),
        )


def test_supervised_permit_rejects_stale_supervision_and_expired_cutoff() -> None:
    stale = _supervision_record()
    stale["recorded_at_utc"] = "2026-07-22T04:00:00Z"
    with pytest.raises(ArchitectureError, match="NOT_FRESH"):
        build_supervised_permit(
            target_date=TARGET_DATE,
            session_number=1,
            controller_id="controller-1",
            candidate_digest=DIGEST,
            supervision_record=stale,
            start_facts=_start_facts(),
            issued_at=SUPERVISION_TIME,
        )
    current = _supervision_record()
    current["recorded_at_utc"] = "2026-07-22T08:59:00Z"
    with pytest.raises(ArchitectureError, match="CUTOFF"):
        build_supervised_permit(
            target_date=TARGET_DATE,
            session_number=1,
            controller_id="controller-1",
            candidate_digest=DIGEST,
            supervision_record=current,
            start_facts=_start_facts(),
            issued_at=datetime(2026, 7, 22, 9, 1, tzinfo=timezone.utc),
        )


def test_session_classifier_counts_healthy_natural_no_trade() -> None:
    result = classify_supervised_session(_session_evidence(), expected_digest=DIGEST)
    assert result["counted"] is True
    assert result["natural_no_trade"] is True


def test_session_classifier_rejects_no_data_majority() -> None:
    result = classify_supervised_session(
        _session_evidence(healthy_data_cycles=4, cycles_run=10), expected_digest=DIGEST
    )
    assert result["counted"] is False
    assert "MAJORITY_CYCLES_NOT_DATA_HEALTHY" in result["blockers"]


def test_session_classifier_rejects_incomplete_cycle_history() -> None:
    result = classify_supervised_session(
        _session_evidence(cycle_evidence_complete=False), expected_digest=DIGEST
    )
    assert result["counted"] is False
    assert "SESSION_CYCLE_EVIDENCE_INCOMPLETE" in result["blockers"]


def test_session_classifier_rejects_unbound_runtime_or_cycle_identity() -> None:
    runtime = classify_supervised_session(
        _session_evidence(runtime_identity_bound=False), expected_digest=DIGEST
    )
    cycles = classify_supervised_session(
        _session_evidence(cycle_identity_bound=False), expected_digest=DIGEST
    )
    assert "SESSION_RUNTIME_IDENTITY_UNBOUND" in runtime["blockers"]
    assert "SESSION_CYCLE_IDENTITY_UNBOUND" in cycles["blockers"]


def test_runtime_session_evidence_uses_attested_start_digest() -> None:
    evidence = build_runtime_session_evidence(
        start_result={
            "launched": True,
            "paper_only": True,
            "real_broker_order_path_called": False,
            "runtime_source_digest": "b" * 64,
            "lease_bound": True,
            "lease": {"generation": 1, "process_identity": "pid:1"},
        },
        reconciliation={},
        state={"final_report": {
            "final_verdict": "PAPER_SESSION_STOPPED_OPERATOR",
            "cycles_run": 1,
            "current_session_orders_placed": 0,
            "paper_exits": 0,
            "errors": [],
        }},
        cycles=[],
        target_date=TARGET_DATE,
        expected_digest=DIGEST,
        session_id="session-digest-mismatch",
    )

    assert evidence["runtime_source_digest"] == "b" * 64
    assert "SESSION_SOURCE_DIGEST_MISMATCH" in classify_supervised_session(
        {**evidence, "session_mode": "SUPERVISED", "operator_supervision_verified": True},
        expected_digest=DIGEST,
    )["blockers"]


def test_runtime_session_evidence_does_not_mislabel_backup_cycles_as_dhan(monkeypatch) -> None:
    import app.paper_architecture.phase6_evidence_collector as collector

    monkeypatch.setattr(collector, "validate_market_date", lambda *_args, **_kwargs: {"ok": True})
    base = {
        "timestamp": "2026-07-22T05:05:00Z",
        "provider_readiness_state": "PROVIDER_READY",
        "provider_entry_blocked": False,
        "final30_trade_data_status": "FINAL30_TRADE_DATA_READY",
        "trade_data_ready_count": 20,
        "min_trade_ready_final30": 20,
    }
    evidence = build_runtime_session_evidence(
        start_result={"runtime_source_digest": DIGEST},
        reconciliation={},
        state={"final_report": {
            "final_verdict": "PAPER_SESSION_EOD_RECONCILED",
            "cycles_run": 1,
            "current_session_orders_placed": 0,
            "paper_exits": 0,
            "errors": [],
        }},
        cycles=[base],
        target_date=TARGET_DATE,
        expected_digest=DIGEST,
        session_id="provider-attribution",
    )
    assert evidence["healthy_data_cycles"] == 1
    assert evidence["dhan_primary_data_observed"] is False

    primary = build_runtime_session_evidence(
        start_result={"runtime_source_digest": DIGEST},
        reconciliation={},
        state={"final_report": {
            "final_verdict": "PAPER_SESSION_EOD_RECONCILED",
            "cycles_run": 1,
            "current_session_orders_placed": 0,
            "paper_exits": 0,
            "errors": [],
        }},
        cycles=[{**base, "provider_readiness_state": "CORE_DATA_READY"}],
        target_date=TARGET_DATE,
        expected_digest=DIGEST,
        session_id="provider-attribution-primary",
    )
    assert primary["dhan_primary_data_observed"] is True


def test_cycle_evidence_reader_fails_closed_on_malformed_history(monkeypatch, tmp_path: Path) -> None:
    import app.paper_architecture.phase6_evidence_collector as collector

    path = tmp_path / "paper_session_cycles.jsonl"
    monkeypatch.setattr(collector, "ALLOWED_PRODUCTION_EVIDENCE", {path.resolve()})
    path.write_text('{"timestamp":"2026-07-22T05:01:00Z"}\n{broken\n')
    with pytest.raises(ArchitectureError, match="SESSION_CYCLE_JSON_INVALID"):
        collector._read_cycle_rows(path, started_at_utc="2026-07-22T05:00:00Z")

    path.write_text('{"timestamp":"not-a-time"}\n')
    with pytest.raises(ArchitectureError, match="SESSION_CYCLE_TIMESTAMP_INVALID"):
        collector._read_cycle_rows(path, started_at_utc="2026-07-22T05:00:00Z")


def test_runtime_evidence_readers_reject_symlink_inputs(monkeypatch, tmp_path: Path) -> None:
    import app.paper_architecture.phase6_evidence_collector as collector

    target = tmp_path / "target.json"
    target.write_text("{}\n")
    link = tmp_path / "paper_session_state.json"
    link.symlink_to(target)
    monkeypatch.setattr(collector, "ALLOWED_PRODUCTION_EVIDENCE", {link.absolute()})

    with pytest.raises(ArchitectureError, match="SESSION_EVIDENCE_PATH_SYMLINK_REFUSED"):
        collector._read_regular_json(link, maximum_bytes=1024)


def test_phase6_summary_requires_full_operational_coverage() -> None:
    rows = []
    for index in range(5):
        day = f"2026-07-{22 + index:02d}"
        rows.append(
            _session_evidence(
                session_id=f"session-{index}",
                session_date_ist=day,
                natural_no_trade=index == 0,
                orders_count=0 if index == 0 else 1,
                entries_count=0 if index == 0 else 1,
                exits_count=0 if index == 0 else 1,
                order_position_exit_pnl_audit_complete=index != 0,
                natural_paper_exit_observed=index == 1,
                natural_exit_reasons=["TARGET"] if index == 1 else [],
                zerodha_fallback_observed=index == 1,
                eod_completed=index == 4,
            )
        )
    summary = counted_session_summary(rows, expected_digest=DIGEST)
    assert summary["phase6_evidence_complete"] is True
    assert summary["natural_entry_present"] is True
    assert summary["natural_exit_present"] is True


def test_phase6_summary_does_not_treat_eod_only_exit_as_natural() -> None:
    rows = [
        _session_evidence(
            session_id=f"session-{index}",
            session_date_ist=f"2026-08-{index + 3:02d}",
            natural_no_trade=index == 0,
            orders_count=0 if index == 0 else 1,
            entries_count=0 if index == 0 else 1,
            exits_count=0 if index == 0 else 1,
            order_position_exit_pnl_audit_complete=index != 0,
            natural_paper_exit_observed=False,
            natural_exit_reasons=[],
            zerodha_fallback_observed=index == 1,
            eod_completed=index == 4,
        )
        for index in range(5)
    ]

    summary = counted_session_summary(rows, expected_digest=DIGEST)

    assert summary["natural_entry_present"] is True
    assert summary["natural_exit_present"] is False
    assert summary["phase6_evidence_complete"] is False


def test_pilot_permit_is_same_day_and_evidence_bound() -> None:
    permit = build_pilot_permit(
        target_date=TARGET_DATE,
        session_number=1,
        controller_id="pilot-controller",
        candidate_digest=DIGEST,
        readiness_verdict="READY_FOR_LIMITED_UNATTENDED_PAPER_PILOT",
        operator_decision=PILOT_DECISION,
        authorization="OPERATOR_AUTHORIZATION: RUN_LIMITED_UNATTENDED_PAPER_PILOT_SESSION_1",
        risk_acknowledgement=PILOT_RISK,
        emergency_contact=PILOT_CONTACT,
        readiness_evidence_sha256="b" * 64,
        live_readiness_evidence_sha256="c" * 64,
        issued_at=SUPERVISION_TIME,
    )
    assert permit["permit_type"] == "LIMITED_UNATTENDED_PILOT"
    assert permit["readiness_evidence_sha256"] == "b" * 64
    assert permit["live_readiness_evidence_sha256"] == "c" * 64


def test_pilot_permit_naive_issue_time_is_timezone_deterministic(monkeypatch) -> None:
    monkeypatch.setenv("TZ", "America/New_York")
    time_module.tzset()
    try:
        permit = build_pilot_permit(
            target_date=TARGET_DATE,
            session_number=1,
            controller_id="pilot-controller",
            candidate_digest=DIGEST,
            readiness_verdict="READY_FOR_LIMITED_UNATTENDED_PAPER_PILOT",
            operator_decision=PILOT_DECISION,
            authorization="OPERATOR_AUTHORIZATION: RUN_LIMITED_UNATTENDED_PAPER_PILOT_SESSION_1",
            risk_acknowledgement=PILOT_RISK,
            emergency_contact=PILOT_CONTACT,
            readiness_evidence_sha256="b" * 64,
            live_readiness_evidence_sha256="c" * 64,
            issued_at=datetime(2026, 7, 22, 5, 0),
        )
    finally:
        monkeypatch.undo()
        time_module.tzset()
    assert permit["issued_at_utc"] == "2026-07-22T05:00:00Z"


def test_pilot_start_window_rechecks_latest_start_cutoff() -> None:
    permit = build_pilot_permit(
        target_date=TARGET_DATE,
        session_number=1,
        controller_id="pilot-controller",
        candidate_digest=DIGEST,
        readiness_verdict="READY_FOR_LIMITED_UNATTENDED_PAPER_PILOT",
        operator_decision=PILOT_DECISION,
        authorization="OPERATOR_AUTHORIZATION: RUN_LIMITED_UNATTENDED_PAPER_PILOT_SESSION_1",
        risk_acknowledgement=PILOT_RISK,
        emergency_contact=PILOT_CONTACT,
        readiness_evidence_sha256="b" * 64,
        live_readiness_evidence_sha256="c" * 64,
        issued_at=SUPERVISION_TIME,
    )
    assert validate_pilot_start_window(
        permit, now=datetime(2026, 7, 22, 8, 59, tzinfo=timezone.utc)
    )["ok"] is True
    expired = validate_pilot_start_window(
        permit, now=datetime(2026, 7, 22, 9, 0, tzinfo=timezone.utc)
    )
    assert "PILOT_SAFE_START_CUTOFF_EXPIRED" in expired["blockers"]


def test_pilot_permit_and_start_window_reject_preopen_start() -> None:
    preopen = datetime(2026, 7, 22, 3, 0, tzinfo=timezone.utc)
    with pytest.raises(ArchitectureError, match="PILOT_MARKET_NOT_OPEN"):
        build_pilot_permit(
            target_date=TARGET_DATE,
            session_number=1,
            controller_id="pilot-controller",
            candidate_digest=DIGEST,
            readiness_verdict="READY_FOR_LIMITED_UNATTENDED_PAPER_PILOT",
            operator_decision=PILOT_DECISION,
            authorization="OPERATOR_AUTHORIZATION: RUN_LIMITED_UNATTENDED_PAPER_PILOT_SESSION_1",
            risk_acknowledgement=PILOT_RISK,
            emergency_contact=PILOT_CONTACT,
            readiness_evidence_sha256="b" * 64,
            live_readiness_evidence_sha256="c" * 64,
            issued_at=preopen,
        )

    permit = build_pilot_permit(
        target_date=TARGET_DATE,
        session_number=1,
        controller_id="pilot-controller",
        candidate_digest=DIGEST,
        readiness_verdict="READY_FOR_LIMITED_UNATTENDED_PAPER_PILOT",
        operator_decision=PILOT_DECISION,
        authorization="OPERATOR_AUTHORIZATION: RUN_LIMITED_UNATTENDED_PAPER_PILOT_SESSION_1",
        risk_acknowledgement=PILOT_RISK,
        emergency_contact=PILOT_CONTACT,
        readiness_evidence_sha256="b" * 64,
        live_readiness_evidence_sha256="c" * 64,
        issued_at=SUPERVISION_TIME,
    )
    result = validate_pilot_start_window(permit, now=preopen)
    assert result["ok"] is False
    assert "PILOT_MARKET_NOT_OPEN" in result["blockers"]


def test_pilot_classifier_rejects_operator_intervention() -> None:
    evidence = _session_evidence(
        session_mode="LIMITED_UNATTENDED_PILOT",
        pilot_authorization_verified=True,
        hard_deadline_enforced=True,
        emergency_stop_available=True,
        provider_ready=True,
        daily_reconciliation_clean=True,
        no_safety_fallback=True,
        no_state_ambiguity=True,
        routine_operator_interventions=1,
    )
    result = classify_pilot_session(evidence, expected_digest=DIGEST)
    assert result["counted"] is False
    assert "ROUTINE_OPERATOR_INTERVENTION_OCCURRED" in result["blockers"]


def test_pilot_intervention_reader_rejects_symlink(monkeypatch, tmp_path: Path) -> None:
    import app.paper_architecture.pilot_evidence_collector as collector

    campaign = tmp_path / "campaign"
    session_root = campaign / "unattended-pilot/sessions/2026-07-22/permit-1"
    session_root.mkdir(parents=True)
    target = session_root / "interventions-target.jsonl"
    target.write_text("")
    link = session_root / "interventions.jsonl"
    link.symlink_to(target)
    monkeypatch.setattr(collector, "CAMPAIGN_ROOT", campaign)

    with pytest.raises(ArchitectureError, match="symlink path refused"):
        collector._interventions(link, session_root)


def test_session_classifiers_fail_closed_on_malformed_numeric_evidence() -> None:
    supervised = _session_evidence(entries_count="unknown")
    supervised_result = classify_supervised_session(supervised, expected_digest=DIGEST)
    assert supervised_result["counted"] is False
    assert "ENTRIES_COUNT_INVALID" in supervised_result["blockers"]

    pilot = _session_evidence(
        session_mode="LIMITED_UNATTENDED_PILOT",
        pilot_authorization_verified=True,
        hard_deadline_enforced=True,
        emergency_stop_available=True,
        provider_ready=True,
        daily_reconciliation_clean=True,
        no_safety_fallback=True,
        no_state_ambiguity=True,
        routine_operator_interventions="unknown",
    )
    pilot_result = classify_pilot_session(pilot, expected_digest=DIGEST)
    assert pilot_result["counted"] is False
    assert "ROUTINE_OPERATOR_INTERVENTION_EVIDENCE_INVALID" in pilot_result["blockers"]


def test_pilot_classifier_rejects_majority_no_data_cycles() -> None:
    evidence = _session_evidence(
        session_mode="LIMITED_UNATTENDED_PILOT",
        pilot_authorization_verified=True,
        hard_deadline_enforced=True,
        emergency_stop_available=True,
        provider_ready=True,
        daily_reconciliation_clean=True,
        no_safety_fallback=True,
        no_state_ambiguity=True,
        routine_operator_interventions=0,
        cycles_run=10,
        healthy_data_cycles=1,
    )

    result = classify_pilot_session(evidence, expected_digest=DIGEST)

    assert result["counted"] is False
    assert "MAJORITY_CYCLES_NOT_DATA_HEALTHY" in result["blockers"]


def test_pilot_collector_rejects_live_readiness_digest_mismatch(monkeypatch, tmp_path: Path) -> None:
    import app.paper_architecture.pilot_evidence_collector as collector

    campaign = tmp_path / "campaign"
    session_root = campaign / "unattended-pilot/sessions/2026-07-22/permit-1"
    session_root.mkdir(parents=True)
    monkeypatch.setattr(collector, "CAMPAIGN_ROOT", campaign)
    monkeypatch.setattr(collector, "_read_regular_json", lambda *_args, **_kwargs: {})
    monkeypatch.setattr(collector, "_read_cycle_rows", lambda *_args, **_kwargs: [{}])
    monkeypatch.setattr(collector, "_interventions", lambda *_args, **_kwargs: [])
    monkeypatch.setattr(
        collector,
        "build_runtime_session_evidence",
        lambda **_kwargs: _session_evidence(session_mode="LIMITED_UNATTENDED_PILOT"),
    )
    monkeypatch.setattr(
        collector,
        "reconciliation_facts",
        lambda _payload: {
            "reconciliation_verdict": "READY_CANONICAL_ACTIVE",
            "issue_codes": [],
            "canonical_healthy": True,
            "projection_healthy": True,
        },
    )
    readiness = campaign / "reports/readiness-audit.json"
    live_readiness = campaign / "daily-readiness/2026-07-22/summary.json"
    reconciliation = campaign / "reports/reconciliation.json"
    permit = campaign / "unattended-pilot/permits/2026-07-22/session-1.json"
    for parent in {readiness.parent, live_readiness.parent, reconciliation.parent, permit.parent}:
        parent.mkdir(parents=True, exist_ok=True)
    readiness.write_text(json.dumps({"verdict": "READY_FOR_LIMITED_UNATTENDED_PAPER_PILOT"}))
    live_readiness.write_text(json.dumps({
        "status": "READY",
        "target_session_date": TARGET_DATE,
        "runtime_source_digest": DIGEST,
        "permit_consumed": False,
        "runtime_started": False,
        "provider_readiness": {"ready": True},
        "market_data_plane_readiness": {"ready": True},
        "reconciliation_ready": True,
        "created_at_utc": "2026-07-22T04:59:00Z",
        "strategy_data_eligible": True,
    }))
    reconciliation.write_text("{}")
    permit.write_text(json.dumps({
        "permit_type": "LIMITED_UNATTENDED_PILOT",
        "authorization": "OPERATOR_AUTHORIZATION: RUN_LIMITED_UNATTENDED_PAPER_PILOT_SESSION_1",
        "operator_decision": PILOT_DECISION,
        "pilot_risk_acknowledgement": PILOT_RISK,
        "pilot_emergency_contact": PILOT_CONTACT,
        "session_date_ist": TARGET_DATE,
        "controller_id": "pilot-controller",
        "expected_runtime_source_digest": DIGEST,
        "readiness_evidence_sha256": common.sha256_file(readiness),
        "live_readiness_evidence_sha256": "0" * 64,
        "hard_deadline_utc": "2026-07-22T09:50:00Z",
    }))
    (session_root / "interventions.jsonl").write_text("")
    (session_root / "start-result.json").write_text(json.dumps({
        "hard_deadline_utc": "2026-07-22T09:50:00Z",
        "deadline_watchdog_armed": True,
        "emergency_stop_path": str(campaign / "completiond/emergency-stop.sh"),
        "live_readiness_path": str(live_readiness),
    }))

    report = collect_pilot_session_report(
        session_root=session_root,
        target_date=TARGET_DATE,
        expected_digest=DIGEST,
        controller_id="pilot-controller",
        session_number=1,
        session_id="permit-1",
        started_at_utc="2026-07-22T05:00:00Z",
        reconciliation_path=reconciliation,
        permit_path=permit,
        readiness_path=readiness,
    )

    assert report["classification"]["counted"] is False
    assert "PILOT_AUTHORIZATION_VERIFIED" in report["classification"]["blockers"]


def test_pilot_summary_requires_three_distinct_dates() -> None:
    rows = []
    for index in range(3):
        rows.append(
            _session_evidence(
                session_id=f"pilot-{index}",
                session_date_ist=f"2026-08-{3 + index:02d}",
                session_mode="LIMITED_UNATTENDED_PILOT",
                pilot_authorization_verified=True,
                hard_deadline_enforced=True,
                emergency_stop_available=True,
                provider_ready=True,
                daily_reconciliation_clean=True,
                no_safety_fallback=True,
                no_state_ambiguity=True,
                routine_operator_interventions=0,
            )
        )
    assert pilot_summary(rows, expected_digest=DIGEST)["pilot_complete"] is True


def test_pilot_session_index_rejects_report_tampering(tmp_path: Path) -> None:
    sessions = []
    evidence_rows = []
    for index in range(3):
        day = f"2026-07-{22 + index:02d}"
        session_id = f"pilot-{index}"
        evidence = {
            **_session_evidence(
                session_id=session_id,
                session_date_ist=day,
                session_mode="LIMITED_UNATTENDED_PILOT",
                operator_supervision_verified=False,
            ),
            "pilot_authorization_verified": True,
            "hard_deadline_enforced": True,
            "emergency_stop_available": True,
            "provider_ready": True,
            "daily_reconciliation_clean": True,
            "no_safety_fallback": True,
            "no_state_ambiguity": True,
            "routine_operator_interventions": 0,
        }
        evidence_rows.append(evidence)
        classification = classify_pilot_session(evidence, expected_digest=DIGEST)
        report = tmp_path / "unattended-pilot" / "sessions" / day / session_id / "post-session-summary.json"
        report.parent.mkdir(parents=True)
        report.write_text(json.dumps({
            "session_id": session_id,
            "session_date_ist": day,
            "runtime_source_digest": DIGEST,
            "classification": classification,
            "paper_only": True,
        }))
        sessions.append({
            "session_id": session_id,
            "session_date_ist": day,
            "runtime_source_digest": DIGEST,
            "classification": classification,
            "report_path": str(report),
            "report_sha256": common.sha256_file(report),
        })
    index_payload = {
        "runtime_source_digest": DIGEST,
        "sessions": sessions,
        "summary": pilot_summary(evidence_rows, expected_digest=DIGEST),
    }
    assert validate_pilot_session_index(index_payload, expected_digest=DIGEST, root=tmp_path)["ok"] is True
    Path(sessions[0]["report_path"]).write_text("{}\n")
    result = validate_pilot_session_index(index_payload, expected_digest=DIGEST, root=tmp_path)
    assert result["ok"] is False
    assert any(value.startswith("PILOT_REPORT_BINDING_INVALID") for value in result["blockers"])


def test_pilot_execution_plan_never_reuses_supervised_plan(monkeypatch, tmp_path: Path) -> None:
    import app.paper_architecture.pilot_controller as module

    root = tmp_path / "campaign"
    root.mkdir()
    monkeypatch.setattr(module, "CAMPAIGN_ROOT", root)
    monkeypatch.setattr(module, "runtime_source_digest", lambda: DIGEST)
    controller = PilotController(root=root / "pilot")
    controller.transition(PilotState.READY)
    permit = root / "permits/pilot.json"
    plan = controller.execution_plan(permit)
    assert plan[0]["command"][2] == "pilot-start"
    assert "supervised" not in " ".join(plan[0]["command"])


def test_pilot_collector_requires_bound_evidence_and_counts_clean_session(monkeypatch, tmp_path: Path) -> None:
    import app.paper_architecture.phase6_evidence_collector as runtime_collector
    import app.paper_architecture.pilot_evidence_collector as collector

    campaign = tmp_path / "campaign"
    session_root = campaign / "unattended-pilot/sessions/2026-07-22/permit-1"
    session_root.mkdir(parents=True)
    monkeypatch.setattr(collector, "CAMPAIGN_ROOT", campaign)
    monkeypatch.setattr(runtime_collector, "CAMPAIGN_ROOT", campaign)
    monkeypatch.setattr(runtime_collector, "validate_market_date", lambda *_args, **_kwargs: {"ok": True})
    state_path = tmp_path / "paper_session_state.json"
    cycles_path = tmp_path / "paper_session_cycles.jsonl"
    monkeypatch.setattr(runtime_collector, "ALLOWED_PRODUCTION_EVIDENCE", {state_path.resolve(), cycles_path.resolve()})
    monkeypatch.setattr(collector, "_read_regular_json", runtime_collector._read_regular_json)
    monkeypatch.setattr(collector, "_read_cycle_rows", runtime_collector._read_cycle_rows)
    readiness = campaign / "reports/readiness-audit.json"
    live_readiness = campaign / "daily-readiness/2026-07-22/summary.json"
    readiness.parent.mkdir(parents=True)
    readiness.write_text(json.dumps({"verdict": "READY_FOR_LIMITED_UNATTENDED_PAPER_PILOT"}))
    live_readiness.parent.mkdir(parents=True)
    live_readiness.write_text(json.dumps({
        "status": "READY",
        "target_session_date": TARGET_DATE,
        "runtime_source_digest": DIGEST,
        "permit_consumed": False,
        "runtime_started": False,
        "provider_readiness": {"ready": True},
        "market_data_plane_readiness": {"ready": True},
        "reconciliation_ready": True,
        "created_at_utc": "2026-07-22T04:59:00Z",
        "strategy_data_eligible": True,
    }))
    permit = campaign / "unattended-pilot/permits/2026-07-22/session-1.json"
    permit.parent.mkdir(parents=True)
    permit_payload = {
        "permit_id": "permit-1",
        "permit_type": "LIMITED_UNATTENDED_PILOT",
        "authorization": "OPERATOR_AUTHORIZATION: RUN_LIMITED_UNATTENDED_PAPER_PILOT_SESSION_1",
        "operator_decision": PILOT_DECISION,
        "pilot_risk_acknowledgement": PILOT_RISK,
        "pilot_emergency_contact": PILOT_CONTACT,
        "session_date_ist": TARGET_DATE,
        "controller_id": "pilot-controller",
        "expected_runtime_source_digest": DIGEST,
        "readiness_evidence_sha256": common.sha256_file(readiness),
        "live_readiness_evidence_sha256": common.sha256_file(live_readiness),
        "hard_deadline_utc": "2026-07-22T09:50:00Z",
    }
    permit.write_text(json.dumps(permit_payload))
    emergency_stop = campaign / "completiond/emergency-stop.sh"
    emergency_stop.parent.mkdir(parents=True)
    emergency_stop.write_text("#!/usr/bin/env bash\nexit 0\n")
    emergency_stop.chmod(0o700)
    (session_root / "interventions.jsonl").write_text("")
    (session_root / "start-result.json").write_text(json.dumps({
        "launched": True,
        "paper_only": True,
        "real_broker_order_path_called": False,
        "runtime_source_digest": DIGEST,
        "permit_id": "permit-1",
        "session_number": 1,
        "target_session_date": TARGET_DATE,
        "controller_id": "pilot-controller",
        "lease_bound": True,
        "lease": {
            "generation": 4,
            "session_id": "runtime-session-4",
            "process_identity": "pid:4",
        },
        "burn_in_permit": {
            "ok": True,
            "status": "BURN_IN_PERMIT_ACCEPTED",
            "permit": {"permit_id": "permit-1", "runtime_source_digest": DIGEST},
        },
        "hard_deadline_utc": permit_payload["hard_deadline_utc"],
        "deadline_watchdog_armed": True,
        "emergency_stop_path": str(emergency_stop),
        "permit_path": str(permit),
        "readiness_path": str(readiness),
        "live_readiness_path": str(live_readiness),
    }))
    reconciliation = campaign / "reports/pilot-reconciliation.json"
    reconciliation.write_text(json.dumps({
        "primary_verdict": "READY_CANONICAL_ACTIVE",
        "ready": True,
        "issues": [],
        "order_position": {"result": "MATCH"},
        "pnl": {"result": "MATCH"},
        "transition_idempotency": {"result": "MATCH"},
        "audit_journal": {"result": "MATCH"},
        "timestamp_date": {"result": "MATCH"},
        "execution_store": {"canonical_sqlite": {"projection_health": {"status": "OK"}}},
    }))
    state_path.write_text(json.dumps({
        "runtime_generation": 4,
        "runtime_session_id": "runtime-session-4",
        "process_identity": "pid:4",
        "final_report": {
            "final_verdict": "PAPER_SESSION_EOD_RECONCILED",
            "cycles_run": 1,
            "current_session_orders_placed": 0,
            "paper_exits": 0,
            "errors": [],
        },
    }))
    cycles_path.write_text(json.dumps({
        "timestamp": "2026-07-22T05:05:00Z",
        "runtime_generation": 4,
        "runtime_session_id": "runtime-session-4",
        "process_identity": "pid:4",
        "provider_readiness_state": "CORE_DATA_READY",
        "provider_entry_blocked": False,
        "final30_trade_data_status": "FINAL30_TRADE_DATA_READY",
        "trade_data_ready_count": 20,
        "min_trade_ready_final30": 20,
        "silent_json_fallback": False,
        "provider_disagreement": False,
    }) + "\n")

    report = collect_pilot_session_report(
        session_root=session_root,
        target_date=TARGET_DATE,
        expected_digest=DIGEST,
        controller_id="pilot-controller",
        session_number=1,
        session_id="permit-1",
        started_at_utc="2026-07-22T05:00:00Z",
        reconciliation_path=reconciliation,
        permit_path=permit,
        readiness_path=readiness,
        state_path=state_path,
        cycles_path=cycles_path,
    )
    assert report["classification"]["counted"] is True

    wrong_identity = collect_pilot_session_report(
        session_root=session_root,
        target_date=TARGET_DATE,
        expected_digest=DIGEST,
        controller_id="pilot-controller",
        session_number=1,
        session_id="different-permit",
        started_at_utc="2026-07-22T05:00:00Z",
        reconciliation_path=reconciliation,
        permit_path=permit,
        readiness_path=readiness,
        state_path=state_path,
        cycles_path=cycles_path,
    )
    assert wrong_identity["classification"]["counted"] is False
    assert "PILOT_AUTHORIZATION_VERIFIED" in wrong_identity["classification"]["blockers"]

    start_result_path = session_root / "start-result.json"
    start_result = json.loads(start_result_path.read_text())
    start_result.pop("burn_in_permit")
    start_result_path.write_text(json.dumps(start_result))
    missing_consumption = collect_pilot_session_report(
        session_root=session_root,
        target_date=TARGET_DATE,
        expected_digest=DIGEST,
        controller_id="pilot-controller",
        session_number=1,
        session_id="permit-1",
        started_at_utc="2026-07-22T05:00:00Z",
        reconciliation_path=reconciliation,
        permit_path=permit,
        readiness_path=readiness,
        state_path=state_path,
        cycles_path=cycles_path,
    )
    assert missing_consumption["classification"]["counted"] is False
    assert "PILOT_AUTHORIZATION_VERIFIED" in missing_consumption["classification"]["blockers"]


def test_recovery_catalog_paths_and_safety_are_complete() -> None:
    assert REQUIRED_OPERATIONAL_DRILLS <= set(DRILLS)
    assert all(spec.production_safe or spec.temporary_only for spec in DRILLS.values())
    assert all(Path(path).is_file() for spec in DRILLS.values() for path in spec.test_nodes)


def test_operational_recovery_aggregate_requires_bound_evidence(monkeypatch, tmp_path: Path) -> None:
    import app.paper_architecture.recovery_drills as recovery

    monkeypatch.setattr(recovery, "CAMPAIGN_ROOT", tmp_path)
    monkeypatch.setattr(recovery, "runtime_source_digest", lambda: DIGEST)
    rows = []
    for drill_id in REQUIRED_OPERATIONAL_DRILLS:
        path = tmp_path / f"{drill_id}.json"
        path.write_text(json.dumps({
            "drill_id": drill_id,
            "result": DRILLS[drill_id].expected_result,
            "cleanup_complete": True,
            "reconciliation_clean": True,
            "paper_only": True,
            "production_economic_state_unchanged": True,
            "real_broker_order_path_called": False,
            "runtime_source_digest": DIGEST,
        }))
        rows.append({
            "drill_id": drill_id,
            "passed": True,
            "classification": "OPERATIONALLY_VERIFIED",
            "source_evidence": {
                "path": str(path),
                "sha256": common.sha256_file(path),
                "classification": "OPERATIONALLY_VERIFIED",
            },
        })
    aggregate = aggregate_operational_recovery(rows)
    assert aggregate["required_drills_complete"] is True
    assert validate_operational_recovery_summary(aggregate)["ok"] is True
    first_source = Path(rows[0]["source_evidence"]["path"])
    first_source.write_text("{}\n")
    assert validate_operational_recovery_summary(aggregate)["ok"] is False
    assert aggregate_operational_recovery(rows[:-1])["required_drills_complete"] is False
    assert aggregate_operational_recovery([
        {"drill_id": drill_id, "passed": True, "classification": "OPERATIONALLY_VERIFIED"}
        for drill_id in REQUIRED_OPERATIONAL_DRILLS
    ])["required_drills_complete"] is False


def _manifest_reference(path: Path, classification: str) -> dict:
    return {
        "path": str(path),
        "sha256": common.sha256_file(path),
        "classification": classification,
    }


def _write_phase6_index(root: Path) -> Path:
    evidence_rows = []
    index_rows = []
    for index in range(5):
        day = f"2026-07-{22 + index:02d}"
        evidence = _session_evidence(
            session_id=f"session-{index}",
            session_date_ist=day,
            natural_no_trade=index == 0,
            orders_count=0 if index == 0 else 1,
            entries_count=0 if index == 0 else 1,
            exits_count=0 if index == 0 else 1,
            order_position_exit_pnl_audit_complete=index != 0,
            natural_paper_exit_observed=index == 1,
            natural_exit_reasons=["TARGET"] if index == 1 else [],
            zerodha_fallback_observed=index == 1,
            eod_completed=index == 4,
        )
        evidence_rows.append(evidence)
        classification = classify_supervised_session(evidence, expected_digest=DIGEST)
        report = root / "completiond" / "sessions" / day / "post-session-summary.json"
        report.parent.mkdir(parents=True, exist_ok=True)
        report.write_text(json.dumps({
            "session_id": f"session-{index}",
            "session_date_ist": day,
            "runtime_source_digest": DIGEST,
            "classification": classification,
            "paper_only": True,
        }))
        index_rows.append({
            "session_id": f"session-{index}",
            "session_date_ist": day,
            "runtime_source_digest": DIGEST,
            "classification": classification,
            "report_path": str(report),
            "report_sha256": common.sha256_file(report),
        })
    path = root / "supervised.json"
    path.write_text(json.dumps({
        "schema_version": 1,
        "runtime_source_digest": DIGEST,
        "sessions": index_rows,
        "summary": counted_session_summary(evidence_rows, expected_digest=DIGEST),
    }))
    return path


def _write_recovery_summary(root: Path) -> Path:
    evidence = {}
    for drill_id in sorted(REQUIRED_OPERATIONAL_DRILLS):
        path = root / "restore-drills" / drill_id / "source.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({
            "drill_id": drill_id,
            "result": DRILLS[drill_id].expected_result,
            "cleanup_complete": True,
            "reconciliation_clean": True,
            "paper_only": True,
            "production_economic_state_unchanged": True,
            "real_broker_order_path_called": False,
            "runtime_source_digest": DIGEST,
        }))
        evidence[drill_id] = {
            "path": str(path),
            "sha256": common.sha256_file(path),
            "classification": "OPERATIONALLY_VERIFIED",
        }
    summary = root / "recovery.json"
    summary.write_text(json.dumps({
        "required_drills_complete": True,
        "classification": "OPERATIONALLY_VERIFIED",
        "missing_drills": [],
        "verified_drills": sorted(REQUIRED_OPERATIONAL_DRILLS),
        "verified_evidence": evidence,
    }))
    return summary


def test_supervised_session_index_rejects_report_tampering(tmp_path: Path) -> None:
    index_path = _write_phase6_index(tmp_path)
    index = json.loads(index_path.read_text())
    assert validate_supervised_session_index(index, expected_digest=DIGEST, root=tmp_path)["ok"] is True
    report = Path(index["sessions"][0]["report_path"])
    report.write_text("{}\n")
    result = validate_supervised_session_index(index, expected_digest=DIGEST, root=tmp_path)
    assert result["ok"] is False
    assert any(value.startswith("PHASE6_REPORT_BINDING_INVALID") for value in result["blockers"])


def test_readiness_audit_derives_operational_counts_from_evidence(monkeypatch, tmp_path: Path) -> None:
    import app.paper_architecture.readiness_audit as module

    monkeypatch.setattr(module, "CAMPAIGN_ROOT", tmp_path)
    monkeypatch.setattr(
        "app.paper_architecture.source_freeze.validate_source_freeze",
        lambda _payload: {"ok": True, "blockers": []},
    )
    monkeypatch.setattr("app.paper_architecture.recovery_drills.runtime_source_digest", lambda: DIGEST)
    generic = tmp_path / "generic.json"
    generic.write_text("{}\n")
    full_pytest = tmp_path / "full-pytest.json"
    full_pytest.write_text(json.dumps({"exit_code": 0, "summary": "1 passed"}))
    reconciliation = tmp_path / "reconciliation.json"
    reconciliation.write_text(json.dumps({"primary_verdict": "READY_CANONICAL_ACTIVE", "issue_codes": [], "position_counts": {"OPEN": 0, "EXIT_PENDING": 0}}))
    safety = tmp_path / "safety.json"
    safety.write_text(json.dumps({"paper_only": True, "allow_live_trading": False, "live_order_enabled": False, "real_broker_execution_disabled_required": True}))
    findings = tmp_path / "findings.json"
    findings.write_text(json.dumps({"remaining_findings": [], "blockers": []}))
    source_freeze = tmp_path / "source-freeze.json"
    source_freeze.write_text(json.dumps(_readiness_source_freeze_payload()))
    supervised = _write_phase6_index(tmp_path)
    recovery = _write_recovery_summary(tmp_path)
    claims = {}
    for claim, operational in CLAIMS.items():
        evidence_path = (
            supervised if claim in {"supervised_session_evidence", "provider_evidence"}
            else recovery if claim in {"recovery_drill_evidence", "backup_provenance"}
            else source_freeze if claim in (
                SOURCE_FREEZE_CANONICAL_CLAIMS
                | SOURCE_FREEZE_TEST_CLAIMS
                | {"full_pytest", "reconciliation", "paper_only_safety", "git_source_digest", "immutable_tags"}
            )
            else findings if claim == "unresolved_findings"
            else generic
        )
        classification = "OPERATIONALLY_VERIFIED" if operational else "VERIFIED" if claim in VERIFIED_REQUIRED else "TEST_VERIFIED_ONLY"
        claims[claim] = {"status": "PASS", "classification": classification, "evidence": _manifest_reference(evidence_path, classification)}
    result = evaluate_readiness_manifest({"claims": claims})
    assert result["verdict"] == "READY_FOR_LIMITED_UNATTENDED_PAPER_PILOT"
    claims["supervised_session_evidence"]["count"] = 99
    supervised.write_text(json.dumps({"summary": {"counted_sessions": 0, "distinct_dates": [], "phase6_evidence_complete": False}}))
    claims["supervised_session_evidence"]["evidence"] = _manifest_reference(supervised, "OPERATIONALLY_VERIFIED")
    assert evaluate_readiness_manifest({"claims": claims})["verdict"] == "BLOCKED"


def test_readiness_audit_fails_closed_on_malformed_operational_counts(monkeypatch, tmp_path: Path) -> None:
    import app.paper_architecture.readiness_audit as module

    monkeypatch.setattr(module, "CAMPAIGN_ROOT", tmp_path)
    supervised = tmp_path / "supervised.json"
    supervised.write_text(json.dumps({"summary": {
        "counted_sessions": "not-an-integer",
        "distinct_dates": ["2026-07-22"],
        "phase6_evidence_complete": True,
        "dhan_primary_evidence_present": True,
        "zerodha_fallback_evidence_present": True,
    }}))
    row = {
        "status": "PASS",
        "classification": "OPERATIONALLY_VERIFIED",
        "evidence": _manifest_reference(supervised, "OPERATIONALLY_VERIFIED"),
    }
    result = evaluate_readiness_manifest({"claims": {
        "supervised_session_evidence": row,
        "provider_evidence": row,
    }})
    assert result["verdict"] == "BLOCKED"
    assert result["supervised_count"] == 0
    assert "supervised_session_minimum" in result["blockers"]


def test_default_readiness_manifest_uses_only_known_campaign_artifacts(monkeypatch, tmp_path: Path) -> None:
    import app.paper_architecture.readiness_audit as module

    monkeypatch.setattr(module, "CAMPAIGN_ROOT", tmp_path)
    monkeypatch.setattr(module, "SOURCE_FREEZE_PATH", tmp_path / "source-freeze.json")
    monkeypatch.setattr(module, "PHASE6_INDEX_PATH", tmp_path / "phase6/session-index.json")
    monkeypatch.setattr(module, "RECOVERY_SUMMARY_PATH", tmp_path / "reports/operational-recovery-summary.json")
    monkeypatch.setattr(module, "CAMPAIGN_STATE_PATH", tmp_path / "state.json")
    output = tmp_path / "readiness-evidence-manifest.json"

    manifest = build_default_readiness_manifest(output_path=output)

    assert manifest["source"] == "DETERMINISTIC_KNOWN_CAMPAIGN_ARTIFACTS"
    assert set(manifest["claims"]) == set(CLAIMS)
    assert all(row["status"] == "NOT_VERIFIED" for row in manifest["claims"].values())
    assert evaluate_readiness_manifest(manifest)["verdict"] == "BLOCKED"


def test_readiness_test_claim_cannot_be_promoted_by_arbitrary_json(monkeypatch, tmp_path: Path) -> None:
    import app.paper_architecture.readiness_audit as module

    monkeypatch.setattr(module, "CAMPAIGN_ROOT", tmp_path)
    forged = tmp_path / "forged.json"
    forged.write_text(json.dumps({"status": "PASS", "transition_owner": True}))
    result = evaluate_readiness_manifest({
        "claims": {
            "transition_owner": {
                "status": "PASS",
                "classification": "TEST_VERIFIED_ONLY",
                "evidence": _manifest_reference(forged, "TEST_VERIFIED_ONLY"),
            }
        }
    })
    assert result["claims"]["transition_owner"]["verified"] is False
    assert "SOURCE_FREEZE_EVIDENCE_REQUIRED" in result["claims"]["transition_owner"]["blockers"]


def test_readiness_audit_residual_risk_is_inconclusive_not_verified(monkeypatch, tmp_path: Path) -> None:
    import app.paper_architecture.readiness_audit as module

    monkeypatch.setattr(module, "CAMPAIGN_ROOT", tmp_path)
    monkeypatch.setattr(
        "app.paper_architecture.source_freeze.validate_source_freeze",
        lambda _payload: {"ok": True, "blockers": []},
    )
    monkeypatch.setattr("app.paper_architecture.recovery_drills.runtime_source_digest", lambda: DIGEST)
    generic = tmp_path / "generic.json"
    generic.write_text("{}\n")
    source = tmp_path / "source.json"
    source.write_text(json.dumps(_readiness_source_freeze_payload()))
    supervised = _write_phase6_index(tmp_path)
    recovery = _write_recovery_summary(tmp_path)
    reconciliation = tmp_path / "reconciliation.json"
    reconciliation.write_text(json.dumps({"primary_verdict": "READY_CANONICAL_ACTIVE", "issue_codes": [], "position_counts": {"OPEN": 0, "EXIT_PENDING": 0}}))
    safety = tmp_path / "safety.json"
    safety.write_text(json.dumps({"paper_only": True, "allow_live_trading": False, "live_order_enabled": False, "real_broker_execution_disabled_required": True}))
    findings = tmp_path / "findings.json"
    findings.write_text(json.dumps({"remaining_findings": [], "blockers": []}))
    full = tmp_path / "full.json"
    full.write_text(json.dumps({"exit_code": 0, "summary": "1 passed"}))
    claims = {}
    for claim, operational in CLAIMS.items():
        path = (
            supervised if claim in {"supervised_session_evidence", "provider_evidence"}
            else recovery if claim in {"recovery_drill_evidence", "backup_provenance"}
            else source if claim in (
                SOURCE_FREEZE_CANONICAL_CLAIMS
                | SOURCE_FREEZE_TEST_CLAIMS
                | {"full_pytest", "reconciliation", "paper_only_safety", "git_source_digest", "immutable_tags"}
            )
            else findings if claim == "unresolved_findings"
            else generic
        )
        classification = "OPERATIONALLY_VERIFIED" if operational else "VERIFIED" if claim in VERIFIED_REQUIRED else "TEST_VERIFIED_ONLY"
        claims[claim] = {"status": "PASS", "classification": classification, "evidence": _manifest_reference(path, classification)}
    claims["idempotency"]["classification"] = "RESIDUAL_RISK"
    result = evaluate_readiness_manifest({"claims": claims})
    assert result["verdict"] == "INCONCLUSIVE"
    assert result["claims"]["idempotency"]["verified"] is False
    assert "idempotency" in result["residual_risks"]


def test_final_certification_has_no_backup_circularity() -> None:
    evidence = {
        requirement: {"status": "VERIFIED", "evidence_sha256": "c" * 64}
        for requirement in FINAL_REQUIREMENTS
        if requirement not in {"verified_git_bundle", "canonical_sqlite_backup", "production_release"}
    }
    evidence.update({"paper_only": True, "real_broker_execution_disabled": True})
    assert evaluate_final_backup_admission(evidence)["eligible"] is True
    assert evaluate_final_certification(evidence)["verdict"] == "ARCHITECTURE_COMPLETE_PENDING_OPERATIONAL_VALIDATION"
    for requirement in ("verified_git_bundle", "canonical_sqlite_backup"):
        evidence[requirement] = {"status": "VERIFIED", "evidence_sha256": "d" * 64}
    assert evaluate_production_release_admission(evidence)["eligible"] is True
    assert evaluate_final_certification(evidence)["verdict"] == "ARCHITECTURE_COMPLETE_PENDING_OPERATIONAL_VALIDATION"
    evidence["production_release"] = {"status": "VERIFIED", "evidence_sha256": "e" * 64}
    assert evaluate_final_certification(evidence)["verdict"] == "PROJECT_COMPLETE_PAPER_ONLY"


def test_next_production_tag_is_immutable_revision() -> None:
    assert next_production_tag([]) == "nse-paper-runtime-production-grade-v1"
    assert next_production_tag([
        "nse-paper-runtime-production-grade-v1",
        "nse-paper-runtime-production-grade-v3",
        "unrelated",
    ]) == "nse-paper-runtime-production-grade-v4"
    assert production_release_plan()["staged_files"] == [
        "docs/PAPER_RUNTIME_PRODUCTION_CERTIFICATE.md",
        "docs/PAPER_RUNTIME_READINESS_CERTIFICATE.md",
    ]


def test_production_release_recovers_after_commit_and_tag_before_evidence_write(
    monkeypatch,
    tmp_path: Path,
) -> None:
    import app.paper_architecture.production_release as release

    repository = tmp_path / "repository"
    campaign = tmp_path / "campaign"
    (repository / "docs").mkdir(parents=True)
    (campaign / "certificates").mkdir(parents=True)
    readiness = repository / "docs/PAPER_RUNTIME_READINESS_CERTIFICATE.md"
    readiness.write_text("Verdict: `READY_FOR_LIMITED_UNATTENDED_PAPER_PILOT`\n")
    production = repository / "docs/PAPER_RUNTIME_PRODUCTION_CERTIFICATE.md"
    certificate_text = "Verdict: `PROJECT_COMPLETE_PAPER_ONLY`\nPAPER ONLY\n"
    production.write_text(certificate_text)
    output = campaign / "certificates/final-production-release.json"
    git_calls: list[tuple[str, ...]] = []

    def fake_git(arguments, *, repository=repository):
        values = tuple(arguments)
        git_calls.append(values)
        if values in {
            ("diff", "--name-only"),
            ("diff", "--cached", "--name-only"),
            ("ls-files", "--others", "--exclude-standard"),
        }:
            return ""
        if values == ("rev-parse", "HEAD"):
            return "head-1"
        if values == ("log", "-1", "--format=%s"):
            return FINAL_COMMIT_SUBJECT
        if values == ("tag", "--points-at", "HEAD"):
            return "nse-paper-runtime-production-grade-v1"
        if values == ("rev-list", "-n", "1", "nse-paper-runtime-production-grade-v1"):
            return "head-1"
        raise AssertionError(values)

    monkeypatch.setattr(release, "CAMPAIGN_ROOT", campaign)
    monkeypatch.setattr(release, "runtime_source_digest", lambda: DIGEST)
    monkeypatch.setattr(release, "_git_output", fake_git)
    monkeypatch.setattr(
        release.subprocess,
        "run",
        lambda *args, **kwargs: pytest.fail(f"recovery must not mutate Git: {args}"),
    )

    result = create_production_release(
        certificate_text=certificate_text,
        expected_digest=DIGEST,
        output_path=output,
        repository=repository,
    )

    assert result["status"] == "PRODUCTION_RELEASE_VERIFIED"
    assert result["production_tag"] == "nse-paper-runtime-production-grade-v1"
    assert result["head"] == "head-1"
    assert json.loads(output.read_text())["production_tag"] == "nse-paper-runtime-production-grade-v1"


def test_final_backup_document_and_prior_backup_root_reject_symlinks(
    monkeypatch,
    tmp_path: Path,
) -> None:
    import app.paper_architecture.final_backup as backup
    import app.paper_architecture.final_manifest as manifest

    repository = tmp_path / "repository"
    backups = tmp_path / "backups"
    (repository / "docs").mkdir(parents=True)
    backups.mkdir()
    document = repository / "docs/runbook.md"
    document.write_text("PAPER ONLY\n")
    document_link = repository / "docs/runbook-link.md"
    document_link.symlink_to(document)
    backup_root = backups / "nse-paper-production-grade-real"
    backup_root.mkdir()
    backup_link = backups / "nse-paper-production-grade-link"
    backup_link.symlink_to(backup_root, target_is_directory=True)
    monkeypatch.setattr(backup, "REPOSITORY_ROOT", repository)
    monkeypatch.setattr(manifest, "BACKUPS_ROOT", backups)

    with pytest.raises(ArchitectureError, match="FINAL_BACKUP_DOCUMENT_SYMLINK_REFUSED"):
        backup._validated_repository_document(document_link)
    assert manifest._resolve_prior_backup_root(backup_link) is None


def test_readiness_certificate_publishes_only_to_exact_repository_path(monkeypatch, tmp_path: Path) -> None:
    import app.paper_architecture.readiness_certificate as certificate

    repository = tmp_path / "repository"
    campaign = tmp_path / "campaign"
    (repository / "docs").mkdir(parents=True)
    campaign.mkdir()
    monkeypatch.setattr(certificate, "REPOSITORY_ROOT", repository)
    monkeypatch.setattr(certificate, "CAMPAIGN_ROOT", campaign)
    audit = {"verdict": "BLOCKED", "claims": {}, "blockers": ["EVIDENCE_PENDING"]}
    output = repository / "docs/PAPER_RUNTIME_READINESS_CERTIFICATE.md"

    certificate.write_readiness_certificate(audit, output)

    assert "Verdict: `BLOCKED`" in output.read_text()
    with pytest.raises(ArchitectureError, match="READINESS_CERTIFICATE_OUTPUT_NOT_APPROVED"):
        certificate.write_readiness_certificate(audit, repository / "docs/unapproved.md")


@pytest.mark.parametrize(
    ("facts", "phase"),
    [
        ({}, "VALIDATION_IN_PROGRESS"),
        ({"architecture_complete": True, "full_validation_complete": True}, "BLOCKED"),
        ({"architecture_complete": True, "full_validation_complete": True, "source_frozen": True}, "AUTH_REQUIRED"),
        ({"architecture_complete": True, "full_validation_complete": True, "source_frozen": True, "auth_prepared": True}, "SUPERVISED_BURN_IN"),
    ],
)
def test_completion_coordinator_fail_closed_order(facts: dict, phase: str) -> None:
    assert derive_completion_phase(facts)["phase"] == phase


def test_completion_coordinator_reaches_project_complete_only_with_all_evidence() -> None:
    facts = {
        "architecture_complete": True,
        "full_validation_complete": True,
        "source_frozen": True,
        "auth_prepared": True,
        "supervised_evidence_complete": True,
        "recovery_operational_complete": True,
        "readiness_verdict": "READY_FOR_LIMITED_UNATTENDED_PAPER_PILOT",
        "pilot_evidence_complete": True,
        "final_verdict": "PROJECT_COMPLETE_PAPER_ONLY",
    }
    assert derive_completion_phase(facts)["phase"] == "PROJECT_COMPLETE"


def test_validation_queue_never_auto_executes_operator_auth_or_market_items() -> None:
    items = default_items()
    payload = {"items": [item.as_dict() for item in items]}
    validate_queue(payload)
    assert all(
        not item.auto_execute
        for item in items
        if item.operator_required or item.auth_required or item.market_required
    )
    assert all(item.command[0].startswith("/") for item in items)
    smoke = next(item for item in items if item.item_id == "startup_smoke")
    assert smoke.command[1].endswith("/scripts/canonical_active_startup_smoke.py")
    assert "--report-path" in smoke.command
    assert "--help" not in smoke.command
    by_id = {item.item_id: item for item in items}
    reconciliation = by_id["final_reconciliation"]
    freeze = by_id["final_source_freeze"]
    assert reconciliation.auto_execute is True
    assert freeze.auto_execute is True
    assert freeze.command[1].endswith("/scripts/paper_architecture_cli.py")
    assert freeze.command[2] == "source-freeze-next"
    assert {
        "FULL_PYTEST_VERIFIED",
        "OFFLINE_REPLAY_VERIFIED",
        "RECOVERY_TEST_EVIDENCE_VERIFIED",
        "FINAL_RECONCILIATION_VERIFIED",
    } <= set(freeze.prerequisites)
    assert by_id["startup_smoke"].prerequisites == ("SOURCE_FROZEN", "OPERATOR_AUTHORIZATION")


def test_validation_queue_is_bound_to_one_architecture_source(monkeypatch, tmp_path: Path) -> None:
    import app.paper_architecture.validation_queue as module

    head = "1" * 40
    monkeypatch.setattr(module, "CAMPAIGN_ROOT", tmp_path)
    monkeypatch.setattr(module, "_git_head", lambda: head)
    monkeypatch.setattr(module, "runtime_source_digest", lambda: DIGEST)
    monkeypatch.setattr(module, "validation_tree_digest", lambda: "c" * 64)
    monkeypatch.setattr(module, "_qualification_workspace_issues", lambda: [])
    queue_path = tmp_path / "deferred-validation-queue.json"

    queue = initialize_queue(queue_path)

    assert queue["schema_version"] == 3
    assert queue["source_head"] == head
    assert queue["runtime_source_digest"] == DIGEST
    assert queue["validation_tree_digest"] == "c" * 64
    assert validate_queue_source_binding(
        queue,
        current_head=head,
        current_digest=DIGEST,
        current_validation_tree_digest="c" * 64,
        workspace_issues=[],
    )["ok"] is True


def test_validation_queue_reinitialization_archives_terminal_failure(
    monkeypatch,
    tmp_path: Path,
) -> None:
    import app.paper_architecture.validation_queue as module

    monkeypatch.setattr(module, "_git_head", lambda: "1" * 40)
    monkeypatch.setattr(module, "runtime_source_digest", lambda: DIGEST)
    monkeypatch.setattr(module, "validation_tree_digest", lambda: "c" * 64)
    monkeypatch.setattr(module, "_qualification_workspace_issues", lambda: [])
    validation_root = tmp_path / "validation-queue"
    validation_root.mkdir()
    terminal = validation_root / "validationd-terminal.json"
    terminal.write_text(json.dumps({"status": "VALIDATION_FAILED"}) + "\n")

    queue = initialize_queue(tmp_path / "deferred-validation-queue.json")

    assert terminal.exists() is False
    archive = Path(queue["prior_validation_terminal_archive"])
    assert archive.is_file()
    assert json.loads(archive.read_text())["terminal"]["status"] == "VALIDATION_FAILED"
    state = json.loads((validation_root / "validationd-state.json").read_text())
    assert state["status"] == "QUEUE_REINITIALIZED"
    assert state["terminal_archive"] == str(archive)


def test_validation_queue_refuses_work_after_source_changes(monkeypatch, tmp_path: Path) -> None:
    import app.paper_architecture.validation_queue as module

    bound_head = "1" * 40
    queue_path = tmp_path / "deferred-validation-queue.json"
    lock_path = tmp_path / "validation-queue/.queue.lock"
    monkeypatch.setattr(module, "CAMPAIGN_ROOT", tmp_path)
    monkeypatch.setattr(module, "LOCK_PATH", lock_path)
    monkeypatch.setattr(module, "_git_head", lambda: "2" * 40)
    monkeypatch.setattr(module, "runtime_source_digest", lambda: "b" * 64)
    monkeypatch.setattr(module, "validation_tree_digest", lambda: DIGEST)
    monkeypatch.setattr(module, "_qualification_workspace_issues", lambda: [])
    monkeypatch.setattr(
        module.subprocess,
        "run",
        lambda *_args, **_kwargs: pytest.fail("validation command must not run"),
    )
    payload = {
        "schema_version": 3,
        "created_at_utc": "2026-07-22T00:00:00Z",
        "updated_at_utc": "2026-07-22T00:00:00Z",
        "status": "PENDING",
        "source_head": bound_head,
        "runtime_source_digest": DIGEST,
        "validation_tree_digest": DIGEST,
        "items": [default_items()[0].as_dict()],
    }
    queue_path.write_text(json.dumps(payload) + "\n")

    result = run_next_market_independent(
        queue_path=queue_path,
        completed_states={"ARCHITECTURE_COMMITTED"},
    )

    assert result == {
        "status": "FAILED",
        "reason": "VALIDATION_QUEUE_SOURCE_BINDING_MISMATCH",
        "blockers": [
            "VALIDATION_QUEUE_SOURCE_HEAD_MISMATCH",
            "VALIDATION_QUEUE_SOURCE_DIGEST_MISMATCH",
        ],
        "result_state": "SOURCE_INVALIDATED",
    }
    persisted = json.loads(queue_path.read_text())
    assert persisted["status"] == "SOURCE_INVALIDATED"
    assert persisted["items"][0]["status"] == "PENDING"


def test_validation_queue_reconciliation_rerun_removes_only_queue_owned_output(
    monkeypatch,
    tmp_path: Path,
) -> None:
    import app.paper_architecture.validation_queue as module

    head = "1" * 40
    queue_path = tmp_path / "deferred-validation-queue.json"
    lock_path = tmp_path / "validation-queue/.queue.lock"
    evidence_root = tmp_path / "validation-queue/final-reconciliation"
    output_path = evidence_root / "reconciliation.json"
    monkeypatch.setattr(module, "CAMPAIGN_ROOT", tmp_path)
    monkeypatch.setattr(module, "LOCK_PATH", lock_path)
    monkeypatch.setattr(module, "_git_head", lambda: head)
    monkeypatch.setattr(module, "runtime_source_digest", lambda: DIGEST)
    monkeypatch.setattr(module, "validation_tree_digest", lambda: "c" * 64)
    monkeypatch.setattr(module, "_qualification_workspace_issues", lambda: [])
    evidence_root.mkdir(parents=True)
    output_path.write_text("stale\n")

    item = default_items()[4].as_dict()
    item["evidence_path"] = str(evidence_root)
    item["command"] = [
        "/usr/bin/python3",
        "/root/nse-trading-engine/scripts/paper_architecture_cli.py",
        "reconcile",
        "--output",
        str(output_path),
        "--execute",
    ]
    payload = {
        "schema_version": 3,
        "created_at_utc": "2026-07-22T00:00:00Z",
        "updated_at_utc": "2026-07-22T00:00:00Z",
        "status": "PENDING",
        "source_head": head,
        "runtime_source_digest": DIGEST,
        "validation_tree_digest": "c" * 64,
        "items": [item],
    }
    queue_path.write_text(json.dumps(payload) + "\n")

    def fake_run(command, **_kwargs):
        assert command == item["command"]
        assert not output_path.exists()
        output_path.write_text(json.dumps({"primary_verdict": "READY_CANONICAL_ACTIVE"}) + "\n")
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(module.subprocess, "run", fake_run)

    result = run_next_market_independent(
        queue_path=queue_path,
        completed_states={"FULL_PYTEST_VERIFIED"},
    )

    assert result["status"] == "PASSED"
    assert result["result_state"] == "FINAL_RECONCILIATION_VERIFIED"
    assert json.loads(output_path.read_text())["primary_verdict"] == "READY_CANONICAL_ACTIVE"


def test_validation_queue_refuses_uncommitted_qualification_input_change() -> None:
    payload = {
        "schema_version": 3,
        "source_head": "1" * 40,
        "runtime_source_digest": DIGEST,
        "validation_tree_digest": "c" * 64,
        "items": [default_items()[0].as_dict()],
    }

    result = validate_queue_source_binding(
        payload,
        current_head="1" * 40,
        current_digest=DIGEST,
        current_validation_tree_digest="d" * 64,
        workspace_issues=["tests/test_contract.py"],
    )

    assert result["ok"] is False
    assert result["blockers"] == [
        "VALIDATION_QUEUE_TREE_DIGEST_MISMATCH",
        "VALIDATION_QUEUE_WORKSPACE_DIRTY",
    ]
    assert result["workspace_issues"] == ["tests/test_contract.py"]


def test_next_candidate_tags_use_one_new_immutable_revision() -> None:
    assert next_candidate_tags([]) == (
        "paper-burn-in-candidate-r1",
        "supervised-paper-burn-in-prepared-r1",
    )
    assert _source_freeze_tag_plan(
        ["paper-burn-in-candidate-r9"],
        ["paper-burn-in-candidate-r9"],
    ) == {
        "candidate_tag": "paper-burn-in-candidate-r9",
        "prepared_tag": "supervised-paper-burn-in-prepared-r9",
        "create_tags": ["supervised-paper-burn-in-prepared-r9"],
    }
    assert _source_freeze_tag_plan(
        ["paper-burn-in-candidate-r9"],
        ["paper-burn-in-candidate-r9", "supervised-paper-burn-in-prepared-r9"],
    ) == {
        "candidate_tag": "paper-burn-in-candidate-r10",
        "prepared_tag": "supervised-paper-burn-in-prepared-r10",
        "create_tags": [
            "paper-burn-in-candidate-r10",
            "supervised-paper-burn-in-prepared-r10",
        ],
    }


def test_source_freeze_accepts_native_empty_reconciliation_issues_key() -> None:
    from app.paper_architecture.source_freeze import _reconciliation_blockers

    assert _reconciliation_blockers({
        "primary_verdict": "READY_CANONICAL_ACTIVE",
        "issues": [],
        "position_counts": {"OPEN": 0, "EXIT_PENDING": 0, "TOTAL_ORDERS": 0},
    }) == []
    assert "RECONCILIATION_ISSUES_PRESENT" in _reconciliation_blockers({
        "primary_verdict": "READY_CANONICAL_ACTIVE",
        "position_counts": {"OPEN": 0, "EXIT_PENDING": 0, "TOTAL_ORDERS": 0},
    })
    assert next_candidate_tags([
        "paper-burn-in-candidate-r6",
        "supervised-paper-burn-in-prepared-r6",
        "paper-burn-in-candidate-r8",
        "unrelated",
    ]) == (
        "paper-burn-in-candidate-r9",
        "supervised-paper-burn-in-prepared-r9",
    )


def test_validation_queue_rejects_unsafe_auto_market_item() -> None:
    payload = {"items": [default_items()[0].as_dict()]}
    payload["items"][0].update({"market_required": True, "auto_execute": True})
    with pytest.raises(ArchitectureError, match="UNSAFE_AUTO"):
        validate_queue(payload)


def test_daily_readiness_blocks_before_any_provider_command_when_source_not_frozen(
    monkeypatch,
) -> None:
    import scripts.paper_architecture_cli as cli

    monkeypatch.setattr(cli, "read_json", lambda *_args, **_kwargs: {})
    monkeypatch.setattr(
        cli,
        "validate_source_freeze",
        lambda _payload: {"ok": False, "blockers": ["RUNTIME_SOURCE_DIGEST_CHANGED"]},
    )
    monkeypatch.setattr(
        cli.subprocess,
        "run",
        lambda *_args, **_kwargs: pytest.fail("provider command must not run"),
    )

    with pytest.raises(ArchitectureError, match="DAILY_READINESS_SOURCE_NOT_FROZEN"):
        cli.daily_readiness(SimpleNamespace(date=TARGET_DATE, execute=True))


def test_daily_readiness_plan_is_read_only_and_has_no_command_bus() -> None:
    import scripts.paper_architecture_cli as cli

    result = cli.daily_readiness(SimpleNamespace(date=TARGET_DATE, execute=False))
    assert result["status"] == "READINESS_READ_PLAN"
    assert result["does_not_run"] == ["provider calls", "hydration", "discovery", "plane startup", "reconciliation"]
    assert "commands" not in result


def test_latest_reconciliation_evidence_selects_newest_immutable_report(tmp_path) -> None:
    import scripts.paper_architecture_cli as cli

    root = tmp_path / "daily-readiness"
    root.mkdir()
    old = root / "reconciliation.json"
    new = root / "reconciliation-20260926T040000000000Z.json"
    old.write_text("{}")
    new.write_text("{}")
    old.touch()
    new.touch()

    assert cli._latest_reconciliation_report(root) == new


def test_reconciliation_evidence_freshness_blocks_stale_or_future_state() -> None:
    from app.paper_architecture.phase6_provider_readiness import validate_reconciliation_evidence

    observed = datetime(2026, 7, 22, 3, 15, tzinfo=timezone.utc)
    base = {
        "primary_verdict": "READY_CANONICAL_ACTIVE",
        "issue_codes": [],
        "execution_dependency_identity": {"authority": "CANONICAL_SQLITE", "generation": "g1", "manifest_id": "m1", "revision": 4},
        "phase6_evidence": {
            "target_session_date": TARGET_DATE,
            "runtime_source_digest": DIGEST,
            "created_at_utc": "2026-07-22T03:00:00Z",
        },
    }
    stale = validate_reconciliation_evidence(
        base, target_date=TARGET_DATE, expected_digest=DIGEST,
        current_execution_identity=base["execution_dependency_identity"], now=observed
    )
    assert stale["ok"] is False
    assert stale["blockers"] == ["RECONCILIATION_EVIDENCE_STALE"]

    base["phase6_evidence"]["created_at_utc"] = "2026-07-22T03:20:00Z"
    future = validate_reconciliation_evidence(
        base, target_date=TARGET_DATE, expected_digest=DIGEST,
        current_execution_identity=base["execution_dependency_identity"], now=observed
    )
    assert future["ok"] is False
    assert future["blockers"] == ["RECONCILIATION_TIMESTAMP_FUTURE"]


def test_daily_readiness_domain_read_reuses_published_identity_without_lookup(monkeypatch) -> None:
    from app import canonical_market_data_plane as plane_module
    from app import config as config_module
    from app import final30_hydration, universe_discovery
    from scripts import nse_market_data_plane
    from scripts import paper_architecture_cli as cli

    captured = {}
    monkeypatch.setattr(plane_module, "load_active_plane_status", lambda: {"active": True})
    monkeypatch.setattr(
        plane_module.InstrumentIdentityRegistry,
        "load_current",
        staticmethod(lambda: {"mappings": {"INFY": {"dhan_security_id": "1001"}}}),
    )
    monkeypatch.setattr(
        nse_market_data_plane,
        "cmd_status",
        lambda _args: {"ready": True, "trading_date": TARGET_DATE, "blockers": []},
    )
    monkeypatch.setattr(universe_discovery, "final_30_lock_status", lambda _date: {"date": TARGET_DATE, "symbols": ["INFY"]})
    monkeypatch.setattr(config_module, "load_config", lambda: object())

    def preflight(**kwargs):
        captured.update(kwargs)
        return {"final30_trade_data_status": "FINAL30_TRADE_DATA_READY"}

    monkeypatch.setattr(final30_hydration, "final30_trade_data_preflight", preflight)

    result = cli._read_daily_readiness_domain_evidence(TARGET_DATE)

    assert result["market_data_plane"]["ready"] is True
    assert captured["security_map"] == {"INFY": "1001"}
    assert captured["allow_security_lookup"] is False


def _daily_readiness_domain_payload(*, plane_ready=True):
    symbols = [f"NSE{i:02d}" for i in range(30)]
    return {
        "market_data_plane": {
            "ready": plane_ready,
            "trading_date": TARGET_DATE,
            "readiness_state": "READY_REDUNDANT" if plane_ready else "BLOCKED_MARKET_DATA_PLANE_NOT_RUNNING",
            "blockers": [] if plane_ready else ["BLOCKED_MARKET_DATA_PLANE_NOT_RUNNING"],
            "dhan_health_state": "HEALTHY",
            "zerodha_health_state": "HEALTHY",
            "canonical_fresh_ltp_count": 30,
            "provider_transport_healthy": True,
            "provider_divergence_count": 0,
        },
        "market_data_plane_owner": {
            "active": True,
            "heartbeat_fresh": True,
            "owner_process": {"alive": True, "command_matches_market_data_worker": True},
        },
        "final30": {
            "date": TARGET_DATE,
            "trading_date": TARGET_DATE,
            "final_30_lock_status": "LOCKED",
            "final_30_count": 30,
            "symbols": symbols,
            "final30_trade_data_status": "FINAL30_TRADE_DATA_READY",
            "trade_ready_count": 30,
            "min_trade_ready_final30": 20,
        },
    }


def _bound_reconciliation_payload(monkeypatch, cli, *, verdict="READY_CANONICAL_ACTIVE"):
    from app.paper_architecture.common import iso_utc

    payload = {
        "primary_verdict": verdict,
        "issue_codes": [],
        "execution_dependency_identity": {"authority": "CANONICAL_SQLITE", "generation": "g1", "manifest_id": "m1", "revision": 4},
        "phase6_evidence": {
            "target_session_date": TARGET_DATE,
            "runtime_source_digest": DIGEST,
            "created_at_utc": iso_utc(),
            "producer": "nse-paper-reconcile",
        },
    }
    monkeypatch.setattr(
        cli,
        "read_json",
        lambda path, default=None, **_kwargs: payload if str(path).endswith("reconciliation.json") else (default or {}),
    )
    return payload


def _patch_daily_readiness_preconditions(monkeypatch, cli, campaign):
    import app.canonical_execution_store as execution_store
    import app.strategy_candle_data as strategy_candles

    monkeypatch.setattr(cli, "CAMPAIGN_ROOT", campaign)
    monkeypatch.setattr(cli, "SOURCE_FREEZE", campaign / "source-freeze.json")
    monkeypatch.setattr(cli, "validate_source_freeze", lambda _payload: {"ok": True, "blockers": []})
    monkeypatch.setattr(cli, "validate_market_date", lambda _date: {"ok": True, "blockers": []})
    monkeypatch.setattr(cli, "start_window", lambda _date: {"within_safe_start_window": True})
    monkeypatch.setattr(cli, "auth_status", lambda _date: {"prepared": True, "blockers": []})
    monkeypatch.setattr(cli, "runtime_source_digest", lambda: DIGEST)
    monkeypatch.setattr(cli, "ensure_private_directory", lambda path: Path(path).mkdir(parents=True, exist_ok=True))
    identity = {"authority": "CANONICAL_SQLITE", "generation": "g1", "manifest_id": "m1", "revision": 4}
    monkeypatch.setattr(execution_store, "execution_dependency_identity", lambda *_args, **_kwargs: identity)
    monkeypatch.setattr(strategy_candles, "load_strategy_candle_cache", lambda symbols, **_kwargs: {})
    monkeypatch.setattr(strategy_candles, "strategy_candle_progress", lambda *args, **kwargs: {
        "strategy_data_eligible": True, "current_valid_candles": 5,
        "required_candles": 5, "trade_ready_symbols": 30,
        "minimum_trade_ready_symbols": 20, "interval": "5minute",
    })


def test_daily_readiness_aggregates_existing_evidence_without_subprocess_or_repair(monkeypatch, tmp_path) -> None:
    import scripts.paper_architecture_cli as cli

    campaign = tmp_path / "campaign"
    _patch_daily_readiness_preconditions(monkeypatch, cli, campaign)
    _bound_reconciliation_payload(monkeypatch, cli)
    monkeypatch.setattr(cli, "_read_daily_readiness_domain_evidence", lambda _date: _daily_readiness_domain_payload())
    monkeypatch.setattr(cli.subprocess, "run", lambda *_args, **_kwargs: pytest.fail("readiness must not launch subprocesses"))

    out = cli.daily_readiness(SimpleNamespace(date=TARGET_DATE, execute=True))

    assert out["status"] == "READY"
    assert out["results"] == []
    assert out["provider_readiness"]["selected_provider"] == "CANONICAL_MARKET_DATA_PLANE"
    assert out["reconciliation_ready"] is True


def test_candidate_fixture_phase6_readiness_aggregation_and_publication_latency(monkeypatch, tmp_path):
    import time

    import scripts.paper_architecture_cli as cli

    campaign = tmp_path / "campaign"
    _patch_daily_readiness_preconditions(monkeypatch, cli, campaign)
    _bound_reconciliation_payload(monkeypatch, cli)
    monkeypatch.setattr(cli, "_read_daily_readiness_domain_evidence", lambda _date: _daily_readiness_domain_payload())
    monkeypatch.setattr(cli.subprocess, "run", lambda *_args, **_kwargs: pytest.fail("readiness launched subprocess"))

    samples = []
    for _ in range(30):
        started = time.perf_counter()
        cli.daily_readiness(SimpleNamespace(date=TARGET_DATE, execute=True))
        samples.append((time.perf_counter() - started) * 1000)
    ordered = sorted(samples)
    p50 = ordered[len(ordered) // 2]
    p95 = ordered[min(len(ordered) - 1, round((len(ordered) - 1) * 0.95))]
    maximum = max(ordered)
    print(
        "CANDIDATE_FIXTURE_RESULT "
        f"phase6_samples={len(samples)} final30_symbols=30 "
        f"aggregation_publication_p50_ms={p50:.3f} "
        f"aggregation_publication_p95_ms={p95:.3f} "
        f"aggregation_publication_max_ms={maximum:.3f} "
        "domain_evidence=fixture"
    )
    assert p95 < 250


@pytest.mark.parametrize(
    ("dhan", "zerodha", "plane_ready", "divergence", "expected"),
    [
        ("HEALTHY", "DEGRADED", True, 0, True),
        ("DEGRADED", "HEALTHY", True, 0, True),
        ("DEGRADED", "DEGRADED", False, 0, False),
        ("HEALTHY", "HEALTHY", True, 1, False),
    ],
)
def test_phase6_readiness_preserves_plane_provider_policy(
    dhan, zerodha, plane_ready, divergence, expected
):
    from app.paper_architecture.phase6_provider_readiness import normalize_market_data_plane_readiness

    evidence = _daily_readiness_domain_payload(plane_ready=plane_ready)
    plane = evidence["market_data_plane"]
    plane["dhan_health_state"] = dhan
    plane["zerodha_health_state"] = zerodha
    plane["provider_divergence_count"] = divergence

    result = normalize_market_data_plane_readiness(
        plane,
        evidence["market_data_plane_owner"],
        evidence["final30"],
        target_date=TARGET_DATE,
    )

    assert result["ready"] is expected
    assert result["selected_provider"] == (
        "CANONICAL_MARKET_DATA_PLANE" if plane_ready else None
    )


def test_daily_readiness_requires_fresh_date_digest_bound_reconciliation(monkeypatch, tmp_path) -> None:
    import scripts.paper_architecture_cli as cli

    campaign = tmp_path / "campaign"
    _patch_daily_readiness_preconditions(monkeypatch, cli, campaign)
    payload = _bound_reconciliation_payload(monkeypatch, cli)
    payload["phase6_evidence"]["runtime_source_digest"] = "f" * 64
    monkeypatch.setattr(cli, "_read_daily_readiness_domain_evidence", lambda _date: _daily_readiness_domain_payload())

    out = cli.daily_readiness(SimpleNamespace(date=TARGET_DATE, execute=True))

    assert out["status"] == "BLOCKED"
    assert out["reconciliation_ready"] is False
    assert "RECONCILIATION_SOURCE_DIGEST_MISMATCH" in out["reconciliation_evidence"]["blockers"]


def test_daily_readiness_cannot_use_provider_status_to_bypass_stopped_plane(monkeypatch, tmp_path) -> None:
    import scripts.paper_architecture_cli as cli

    campaign = tmp_path / "campaign"
    _patch_daily_readiness_preconditions(monkeypatch, cli, campaign)
    _bound_reconciliation_payload(monkeypatch, cli)
    evidence = _daily_readiness_domain_payload(plane_ready=False)
    evidence["market_data_plane"]["market_data_plane_state"] = "MARKET_DATA_PLANE_START_BLOCKED"
    monkeypatch.setattr(cli, "_read_daily_readiness_domain_evidence", lambda _date: evidence)

    out = cli.daily_readiness(SimpleNamespace(date=TARGET_DATE, execute=True))

    assert out["status"] == "BLOCKED"
    assert out["market_data_plane_readiness"]["ready"] is False
    assert "BLOCKED_MARKET_DATA_PLANE_NOT_RUNNING" in out["provider_readiness"]["blockers"]


def test_supervised_start_rechecks_final30_and_provider_evidence_at_action_time(monkeypatch) -> None:
    import scripts.paper_architecture_cli as cli
    monkeypatch.setattr("app.strategy_candle_data.strategy_candle_progress", lambda *a, **kw: {"strategy_data_eligible": True})

    evidence = _daily_readiness_domain_payload()
    monkeypatch.setattr(cli, "_read_daily_readiness_domain_evidence", lambda _date: evidence)
    valid = cli._current_domain_readiness_gate(TARGET_DATE)
    assert valid["ok"] is True

    evidence["market_data_plane"]["provider_divergence_count"] = 1
    blocked = cli._current_domain_readiness_gate(TARGET_DATE)
    assert blocked["ok"] is False
    assert "PROVIDER_DIVERGENCE" in blocked["blockers"]


def test_supervised_start_rechecks_market_data_plane_before_permit(monkeypatch) -> None:
    import scripts.paper_architecture_cli as cli

    monkeypatch.setattr(
        "app.canonical_market_data_plane.load_active_plane_status",
        lambda: {
            "active": False,
            "heartbeat_fresh": False,
            "market_data_plane_state": "PREMARKET_STOPPED",
            "owner_process": {"alive": False, "command_matches_market_data_worker": False},
        },
    )
    gate = cli._current_market_data_plane_start_gate()
    assert gate["ok"] is False
    assert "MARKET_DATA_PLANE_NOT_ACTIVE" in gate["blockers"]
    assert "MARKET_DATA_PLANE_OWNER_INVALID" in gate["blockers"]


def test_phase6_market_validation_plans_use_parseable_modes() -> None:
    import scripts.market_open_validation as validation
    from app.paper_architecture.phase6_controller import Phase6Controller

    parser = validation.build_parser()
    observation_command = Phase6Controller.automated_observation_plan(TARGET_DATE)[1].command
    readiness_command = Phase6Controller.market_readiness_plan()[3].command

    observation_args = parser.parse_args(list(observation_command)[1:])
    readiness_args = parser.parse_args(list(readiness_command)[1:])

    assert observation_args.audit_only is True
    assert readiness_args.hydrate_and_validate is True
    assert readiness_args.json is True


def test_daily_auth_prepare_delegates_only_non_secret_metadata() -> None:
    import scripts.paper_architecture_cli as cli

    result = cli.daily_auth_prepare(SimpleNamespace(
        date=TARGET_DATE,
        dhan_status="READY",
        zerodha_status="READY",
        secrets_shared="NO",
        execute=False,
    ))

    command = result["command"]
    assert result["status"] == "AUTH_PREPARATION_PLAN"
    assert "record-auth" in command
    assert "READY" in command
    assert "NO" in command
    assert not any("token" in value.lower() or "secret=" in value.lower() for value in command)


def test_daily_auth_status_validates_exact_non_secret_record(monkeypatch, tmp_path: Path) -> None:
    import scripts.paper_architecture_cli as cli

    campaign_root = tmp_path / "campaign"
    completiond_root = campaign_root / "completiond"
    auth_root = completiond_root / "auth"
    auth_root.mkdir(parents=True)
    (completiond_root / "controller-config.json").write_text(
        json.dumps({"controller_id": "controller-1"}),
        encoding="utf-8",
    )
    record = {
        "schema_version": 1,
        "prepared_at_utc": "2026-07-22T03:00:00Z",
        "target_session_date": TARGET_DATE,
        "dhan_auth_status": "READY",
        "zerodha_auth_status": "READY",
        "secrets_shared": False,
        "candidate_digest": DIGEST,
        "controller_id": "controller-1",
    }
    record_path = auth_root / f"{TARGET_DATE}.json"
    record_path.write_text(json.dumps(record), encoding="utf-8")
    monkeypatch.setattr(cli, "CAMPAIGN_ROOT", campaign_root)
    monkeypatch.setattr(cli, "COMPLETIOND_ROOT", completiond_root)
    monkeypatch.setattr(cli, "runtime_source_digest", lambda: DIGEST)

    ready = cli.auth_status(TARGET_DATE)
    assert ready["prepared"] is True
    assert ready["blockers"] == []
    assert ready["provider_readiness_verified"] is False

    record_path.write_text(json.dumps({**record, "access_token": "forbidden"}), encoding="utf-8")
    blocked = cli.auth_status(TARGET_DATE)
    assert blocked["prepared"] is False
    assert "AUTH_PREPARATION_RECORD_FIELDS_INVALID" in blocked["blockers"]


def test_validation_run_evidence_binds_log_and_source(tmp_path: Path) -> None:
    log = tmp_path / "pytest.log"
    log.write_text("................................................................\n12 passed in 3.00s\n")
    result = build_validation_run_evidence(
        command=["/root/nse-trading-engine/venv/bin/python", "-m", "pytest", "-q"],
        log_path=log,
        returncode=0,
        timed_out=False,
        source_head_before="head-1",
        source_head_after="head-1",
        source_digest_before=DIGEST,
        source_digest_after=DIGEST,
        validation_tree_digest_before="c" * 64,
        validation_tree_digest_after="c" * 64,
        qualification_workspace_issues_after=[],
        finished_at_utc="2026-07-22T00:00:00Z",
    )
    assert result["exit_code"] == 0
    assert result["summary"] == "12 passed in 3.00s"
    assert result["source_unchanged"] is True
    assert result["log_sha256"] == common.sha256_file(log)

    changed = build_validation_run_evidence(
        command=result["command"],
        log_path=log,
        returncode=0,
        timed_out=False,
        source_head_before="head-1",
        source_head_after="head-2",
        source_digest_before=DIGEST,
        source_digest_after="b" * 64,
        validation_tree_digest_before="c" * 64,
        validation_tree_digest_after="d" * 64,
        qualification_workspace_issues_after=["tests/test_contract.py"],
        finished_at_utc="2026-07-22T00:00:01Z",
    )
    assert changed["exit_code"] == 125
    assert changed["source_unchanged"] is False


def test_validation_queue_fails_closed_after_interrupted_running_item() -> None:
    payload = {"schema_version": 1, "items": [default_items()[0].as_dict()]}
    payload["items"][0].update({"status": "RUNNING", "started_at_utc": "2026-07-22T00:00:00Z"})
    interrupted = mark_interrupted_validations_failed(payload, now="2026-07-22T01:00:00Z")
    assert interrupted == ["final_source_safety_matrix"]
    assert payload["items"][0]["status"] == "FAILED"
    assert payload["items"][0]["failure_reason"] == "VALIDATION_PROCESS_INTERRUPTED"
    assert payload["items"][0]["result_state"] == "VALIDATION_FAILED"


def test_evidence_pipeline_hashes_and_builds_claims(monkeypatch, tmp_path: Path) -> None:
    import app.paper_architecture.evidence_pipeline as module

    monkeypatch.setattr(module, "CAMPAIGN_ROOT", tmp_path)
    source = tmp_path / "result.json"
    source.write_text('{"ok": true}\n')
    index = tmp_path / "index.json"
    row = register_evidence(
        "test-result",
        source,
        classification=EvidenceClass.TEST_VERIFIED_ONLY,
        status="PASS",
        index_path=index,
    )
    assert row["reference"]["sha256"] == common.sha256_file(source)
    manifest = build_claim_manifest({"full_pytest": "test-result"}, output_path=tmp_path / "manifest.json", index_path=index)
    assert manifest["claims"]["full_pytest"]["status"] == "PASS"


def test_source_freeze_requires_tags_tests_and_clean_reconciliation(monkeypatch, tmp_path: Path) -> None:
    import app.paper_architecture.source_freeze as module

    log = tmp_path / "full-pytest.log"
    log.write_text("1 passed in 1.00s\n")
    monkeypatch.setattr(module, "CAMPAIGN_ROOT", tmp_path)
    monkeypatch.setattr(module, "git_identity", lambda: {"head": "head-1", "tags_at_head": ["candidate", "prepared"]})
    monkeypatch.setattr(module, "runtime_source_digest", lambda: DIGEST)
    full_pytest = {
        "command": ["/root/nse-trading-engine/venv/bin/python", "-m", "pytest", "-q"],
        "exit_code": 0,
        "summary": "1 passed in 1.00s",
        "source_head": "head-1",
        "runtime_source_digest": DIGEST,
        "source_unchanged": True,
        "log_path": str(log),
        "log_sha256": common.sha256_file(log),
        "finished_at_utc": "2026-07-22T00:00:00Z",
    }
    freeze = build_source_freeze(
        candidate_tag="candidate",
        prepared_tag="prepared",
        full_pytest=full_pytest,
        reconciliation={
            "primary_verdict": "READY_CANONICAL_ACTIVE",
            "issue_codes": [],
            "position_counts": {"OPEN": 0, "EXIT_PENDING": 0, "TOTAL_ORDERS": 0},
        },
    )
    assert freeze["status"] == "SOURCE_FROZEN"
    assert validate_source_freeze(freeze)["ok"] is True
    monkeypatch.setattr(module, "runtime_source_digest", lambda: "e" * 64)
    assert "RUNTIME_SOURCE_DIGEST_CHANGED" in validate_source_freeze(freeze)["blockers"]


def _safe_release_evidence(module, tmp_path: Path, **overrides) -> dict:
    proof = tmp_path / "safe-suite-proof.txt"
    proof.write_text("SAFE_RELEASE_REGRESSION_SUITE=PASS\nSAFE_RELEASE_PASSED=7642\n")
    payload = {
        "schema_version": module.SAFE_RELEASE_REGRESSION_SCHEMA,
        "suite_type": module.SAFE_RELEASE_REGRESSION_SUITE,
        "suite_name": module.SAFE_RELEASE_REGRESSION_SUITE,
        "result": "PASS",
        "passed": 7642,
        "failed": 0,
        "errors": 0,
        "skipped": 0,
        "xfail": 0,
        "exit_code": 0,
        "exclusions": sorted(module.SAFE_RELEASE_EXCLUSIONS),
        "FULL_REPOSITORY_SUITE_SAFE": "NO",
        "SAFE_RELEASE_REGRESSION_SUITE_SAFE": "YES",
        "source_head": "head-1",
        "runtime_source_digest": DIGEST,
        "source_unchanged": True,
        "finished_at_utc": "2026-07-22T00:00:00Z",
        "evidence_sources": [{"path": str(proof), "sha256": common.sha256_file(proof)}],
    }
    payload.update(overrides)
    return payload


def _reconciliation_ready() -> dict:
    return {
        "primary_verdict": "READY_CANONICAL_ACTIVE",
        "issue_codes": [],
        "position_counts": {"OPEN": 0, "EXIT_PENDING": 0, "TOTAL_ORDERS": 0},
    }


def _build_safe_release_freeze(monkeypatch, tmp_path: Path, evidence: dict) -> dict:
    import app.paper_architecture.source_freeze as module

    monkeypatch.setattr(module, "CAMPAIGN_ROOT", tmp_path)
    monkeypatch.setattr(module, "git_identity", lambda: {"head": "head-1", "tags_at_head": ["candidate", "prepared"]})
    monkeypatch.setattr(module, "runtime_source_digest", lambda: DIGEST)
    return build_source_freeze(
        candidate_tag="candidate",
        prepared_tag="prepared",
        full_pytest={},
        safe_release_regression_suite=evidence,
        reconciliation=_reconciliation_ready(),
    )


def test_source_freeze_accepts_valid_safe_release_regression_suite(monkeypatch, tmp_path: Path) -> None:
    import app.paper_architecture.source_freeze as module

    evidence = _safe_release_evidence(module, tmp_path)
    freeze = _build_safe_release_freeze(monkeypatch, tmp_path, evidence)
    assert freeze["status"] == "SOURCE_FROZEN"
    assert freeze["test_evidence_type"] == "SAFE_RELEASE_REGRESSION_SUITE"
    assert freeze["full_pytest"] == {}
    assert validate_source_freeze(freeze)["ok"] is True


@pytest.mark.parametrize(
    ("mutate", "expected_blockers"),
    [
        (
            lambda module, evidence: evidence["exclusions"].pop(),
            {"SAFE_RELEASE_EXCLUSIONS_MISSING:tests/test_zerodha_token_setup.py"},
        ),
        (
            lambda module, evidence: evidence["exclusions"].append("tests/test_extra_unsafe.py"),
            {"SAFE_RELEASE_EXCLUSIONS_EXTRA:tests/test_extra_unsafe.py"},
        ),
        (
            lambda module, evidence: evidence["exclusions"].append(evidence["exclusions"][0]),
            {"SAFE_RELEASE_EXCLUSIONS_DUPLICATE"},
        ),
        (
            lambda module, evidence: evidence["exclusions"].__setitem__(0, "tests/test_nse67_operation.py"),
            {
                "SAFE_RELEASE_EXCLUSIONS_EXTRA:tests/test_nse67_operation.py",
                "SAFE_RELEASE_EXCLUSIONS_MISSING:tests/test_nse67_operations.py",
            },
        ),
        (
            lambda module, evidence: evidence.__setitem__("suite_name", "FULL_REPOSITORY_SUITE"),
            {"SAFE_RELEASE_SUITE_NAME_INVALID"},
        ),
        (lambda module, evidence: evidence.__setitem__("result", "FAIL"), {"SAFE_RELEASE_RESULT_NOT_PASS"}),
        (lambda module, evidence: evidence.__setitem__("exit_code", 1), {"SAFE_RELEASE_EXIT_NONZERO"}),
        (lambda module, evidence: evidence.__setitem__("failed", 1), {"SAFE_RELEASE_FAILED_NONZERO"}),
        (lambda module, evidence: evidence.__setitem__("errors", 1), {"SAFE_RELEASE_ERRORS_NONZERO"}),
        (lambda module, evidence: evidence.__setitem__("skipped", 1), {"SAFE_RELEASE_SKIPPED_NONZERO"}),
        (lambda module, evidence: evidence.__setitem__("xfail", 1), {"SAFE_RELEASE_XFAIL_NONZERO"}),
        (
            lambda module, evidence: evidence.__setitem__("FULL_REPOSITORY_SUITE_SAFE", "YES"),
            {"FULL_REPOSITORY_SUITE_SAFETY_CLAIM_INVALID"},
        ),
        (
            lambda module, evidence: evidence.__setitem__("SAFE_RELEASE_REGRESSION_SUITE_SAFE", "NO"),
            {"SAFE_RELEASE_SUITE_SAFETY_CLAIM_INVALID"},
        ),
        (lambda module, evidence: evidence.__setitem__("source_head", "other-head"), {"SAFE_RELEASE_SOURCE_HEAD_MISMATCH"}),
        (
            lambda module, evidence: evidence.__setitem__("runtime_source_digest", "b" * 64),
            {"SAFE_RELEASE_SOURCE_DIGEST_MISMATCH"},
        ),
        (lambda module, evidence: evidence.__setitem__("evidence_sources", []), {"SAFE_RELEASE_EVIDENCE_SOURCE_PROOF_MISSING"}),
        (lambda module, evidence: evidence.__setitem__("exit_code", True), {"SAFE_RELEASE_EXIT_NONZERO"}),
        (lambda module, evidence: evidence.__setitem__("failed", "0"), {"SAFE_RELEASE_FAILED_NONZERO"}),
    ],
)
def test_source_freeze_rejects_invalid_safe_release_regression_suite(
    monkeypatch,
    tmp_path: Path,
    mutate,
    expected_blockers: set[str],
) -> None:
    import app.paper_architecture.source_freeze as module

    evidence = _safe_release_evidence(module, tmp_path)
    mutate(module, evidence)
    freeze = _build_safe_release_freeze(monkeypatch, tmp_path, evidence)
    assert freeze["status"] == "SOURCE_FREEZE_BLOCKED"
    assert expected_blockers <= set(freeze["blockers"])


def test_source_freeze_rejects_malformed_safe_release_json_from_cli(monkeypatch, tmp_path: Path) -> None:
    import scripts.paper_architecture_cli as cli

    malformed = tmp_path / "safe.json"
    malformed.write_text("{not-json")
    reconciliation = tmp_path / "reconciliation.json"
    reconciliation.write_text(json.dumps(_reconciliation_ready()))
    monkeypatch.setattr(cli, "CAMPAIGN_ROOT", tmp_path)
    with pytest.raises(ArchitectureError):
        cli.source_freeze(
            SimpleNamespace(
                candidate_tag="candidate",
                prepared_tag="prepared",
                full_pytest_evidence=None,
                safe_release_regression_suite_evidence=str(malformed),
                reconciliation=str(reconciliation),
                execute=False,
            )
        )


def test_source_freeze_rejects_ambiguous_full_and_safe_release_evidence(monkeypatch, tmp_path: Path) -> None:
    import app.paper_architecture.source_freeze as module

    evidence = _safe_release_evidence(module, tmp_path)
    monkeypatch.setattr(module, "CAMPAIGN_ROOT", tmp_path)
    monkeypatch.setattr(module, "git_identity", lambda: {"head": "head-1", "tags_at_head": ["candidate", "prepared"]})
    monkeypatch.setattr(module, "runtime_source_digest", lambda: DIGEST)
    freeze = build_source_freeze(
        candidate_tag="candidate",
        prepared_tag="prepared",
        full_pytest={"summary": "full pytest passed"},
        safe_release_regression_suite=evidence,
        reconciliation=_reconciliation_ready(),
    )
    assert freeze["status"] == "SOURCE_FREEZE_BLOCKED"
    assert "SOURCE_FREEZE_TEST_EVIDENCE_AMBIGUOUS" in freeze["blockers"]


def test_safe_release_evidence_does_not_satisfy_reconciliation_gate(monkeypatch, tmp_path: Path) -> None:
    import app.paper_architecture.source_freeze as module

    evidence = _safe_release_evidence(module, tmp_path)
    monkeypatch.setattr(module, "CAMPAIGN_ROOT", tmp_path)
    monkeypatch.setattr(module, "git_identity", lambda: {"head": "head-1", "tags_at_head": ["candidate", "prepared"]})
    monkeypatch.setattr(module, "runtime_source_digest", lambda: DIGEST)
    freeze = build_source_freeze(
        candidate_tag="candidate",
        prepared_tag="prepared",
        full_pytest={},
        safe_release_regression_suite=evidence,
        reconciliation=None,
    )
    assert freeze["status"] == "SOURCE_FREEZE_BLOCKED"
    assert freeze["blockers"] == ["RECONCILIATION_EVIDENCE_MISSING"]


def test_safe_release_evidence_does_not_satisfy_invalid_reconciliation_gate(monkeypatch, tmp_path: Path) -> None:
    import app.paper_architecture.source_freeze as module

    evidence = _safe_release_evidence(module, tmp_path)
    monkeypatch.setattr(module, "CAMPAIGN_ROOT", tmp_path)
    monkeypatch.setattr(module, "git_identity", lambda: {"head": "head-1", "tags_at_head": ["candidate", "prepared"]})
    monkeypatch.setattr(module, "runtime_source_digest", lambda: DIGEST)
    freeze = build_source_freeze(
        candidate_tag="candidate",
        prepared_tag="prepared",
        full_pytest={},
        safe_release_regression_suite=evidence,
        reconciliation={},
    )
    assert freeze["status"] == "SOURCE_FREEZE_BLOCKED"
    assert freeze["blockers"] == [
        "RECONCILIATION_ISSUES_PRESENT",
        "RECONCILIATION_NOT_READY_CANONICAL_ACTIVE",
        "UNEXPECTED_EXIT_PENDING_POSITIONS",
        "UNEXPECTED_OPEN_POSITIONS",
        "UNEXPECTED_ORDERS",
    ]


def test_source_freeze_rejects_unbound_full_pytest_summary(monkeypatch) -> None:
    import app.paper_architecture.source_freeze as module

    monkeypatch.setattr(module, "git_identity", lambda: {"head": "head-1", "tags_at_head": ["candidate", "prepared"]})
    monkeypatch.setattr(module, "runtime_source_digest", lambda: DIGEST)
    freeze = build_source_freeze(
        candidate_tag="candidate",
        prepared_tag="prepared",
        full_pytest={"exit_code": 0, "summary": "9999 passed"},
        reconciliation={
            "primary_verdict": "READY_CANONICAL_ACTIVE",
            "issue_codes": [],
            "position_counts": {"OPEN": 0, "EXIT_PENDING": 0, "TOTAL_ORDERS": 0},
        },
    )
    assert freeze["status"] == "SOURCE_FREEZE_BLOCKED"
    assert "FULL_PYTEST_EVIDENCE_UNBOUND" in freeze["blockers"]


def test_source_freeze_allows_only_digest_stable_docs_or_tests_descendant(monkeypatch) -> None:
    import app.paper_architecture.source_freeze as module

    freeze = {
        "status": "SOURCE_FROZEN",
        "blockers": [],
        "git": {"head": "qualified-head", "tags_at_head": ["candidate", "prepared"]},
        "candidate_tag": "candidate",
        "prepared_tag": "prepared",
        "runtime_source_digest": DIGEST,
        "full_pytest": {},
        "reconciliation": {
            "primary_verdict": "READY_CANONICAL_ACTIVE",
            "issue_codes": [],
            "position_counts": {"OPEN": 0, "EXIT_PENDING": 0, "TOTAL_ORDERS": 0},
        },
        "paper_only": True,
        "allow_live_trading": False,
        "live_order_enabled": False,
        "real_broker_execution_disabled_required": True,
    }
    monkeypatch.setattr(module, "git_identity", lambda: {"head": "docs-head", "tags_at_head": ["production-tag"]})
    monkeypatch.setattr(module, "runtime_source_digest", lambda: DIGEST)
    monkeypatch.setattr(module, "_full_pytest_evidence_blockers", lambda *_args, **_kwargs: [])
    monkeypatch.setattr(module, "_tag_target", lambda _tag: "qualified-head")
    monkeypatch.setattr(module, "_descendant_non_runtime_blockers", lambda *_args: [])
    assert validate_source_freeze(freeze)["ok"] is True

    monkeypatch.setattr(
        module,
        "_descendant_non_runtime_blockers",
        lambda *_args: ["SOURCE_DESCENDANT_RUNTIME_PATH_CHANGED:app/example.py"],
    )
    result = validate_source_freeze(freeze)
    assert result["ok"] is False
    assert "SOURCE_DESCENDANT_RUNTIME_PATH_CHANGED:app/example.py" in result["blockers"]


def test_evidence_collector_counts_only_strict_current_session(monkeypatch, tmp_path: Path) -> None:
    import app.paper_architecture.phase6_evidence_collector as collector
    import app.paper_architecture.phase6_post_session as post

    campaign = tmp_path / "campaign"
    session_root = campaign / "completiond/sessions/2026-07-22"
    session_root.mkdir(parents=True)
    monkeypatch.setattr(collector, "CAMPAIGN_ROOT", campaign)
    monkeypatch.setattr(post, "CAMPAIGN_ROOT", campaign)
    monkeypatch.setattr(collector, "validate_market_date", lambda *_args, **_kwargs: {"ok": True})
    start_result = {
        "launched": True,
        "paper_only": True,
        "real_broker_order_path_called": False,
        "runtime_source_digest": DIGEST,
        "lease_bound": True,
        "lease": {
            "generation": 7,
            "session_id": "runtime-session-7",
            "process_identity": "pid:7",
        },
        "permit_id": "session-1",
        "session_number": 1,
        "target_session_date": TARGET_DATE,
    }
    permit = {
        "permit_id": "session-1",
        "authorization": authorization_text(1),
        "operator_confirmation": CONFIRMATION,
        "emergency_stop_ready": EMERGENCY_READY,
        "session_date_ist": TARGET_DATE,
        "controller_id": "controller-1",
        "expected_runtime_source_digest": DIGEST,
    }
    start_result["burn_in_permit"] = {
        "ok": True,
        "status": "BURN_IN_PERMIT_ACCEPTED",
        "permit": {"permit_id": "session-1", "runtime_source_digest": DIGEST},
    }
    (session_root / "start-result.json").write_text(json.dumps(start_result))
    (session_root / "permit.json").write_text(json.dumps(permit))
    reconciliation = {
        "primary_verdict": "READY_CANONICAL_ACTIVE",
        "ready": True,
        "issues": [],
        "order_position": {"result": "MATCH"},
        "pnl": {"result": "MATCH"},
        "transition_idempotency": {"result": "MATCH"},
        "audit_journal": {"result": "MATCH"},
        "timestamp_date": {"result": "MATCH"},
        "execution_store": {"canonical_sqlite": {"projection_health": {"status": "OK"}}},
    }
    reconciliation_path = campaign / "reconciliation.json"
    reconciliation_path.write_text(json.dumps(reconciliation))
    supervision_path = campaign / "supervision.json"
    supervision_path.write_text(json.dumps(_supervision_record()))
    state_path = tmp_path / "paper_session_state.json"
    state_path.write_text(json.dumps({
        "runtime_generation": 7,
        "runtime_session_id": "runtime-session-7",
        "process_identity": "pid:7",
        "final_report": {"final_verdict": "PAPER_SESSION_EOD_RECONCILED", "cycles_run": 1, "current_session_orders_placed": 0, "paper_exits": 0, "errors": []},
    }))
    cycles_path = tmp_path / "paper_session_cycles.jsonl"
    cycles_path.write_text(json.dumps({
        "timestamp": "2026-07-22T05:05:00Z",
        "runtime_generation": 7,
        "runtime_session_id": "runtime-session-7",
        "process_identity": "pid:7",
        "provider_readiness_state": "CORE_DATA_READY",
        "provider_entry_blocked": False,
        "final30_trade_data_status": "FINAL30_TRADE_DATA_READY",
        "trade_data_ready_count": 20,
        "min_trade_ready_final30": 20,
        "exit_quote_sources": ["dhan"],
    }) + "\n")
    monkeypatch.setattr(collector, "ALLOWED_PRODUCTION_EVIDENCE", {state_path.resolve(), cycles_path.resolve()})
    report = collect_supervised_session_report(
        session_root=session_root,
        target_date=TARGET_DATE,
        expected_digest=DIGEST,
        controller_id="controller-1",
        session_number=1,
        session_id="session-1",
        started_at_utc="2026-07-22T05:00:00Z",
        reconciliation_path=reconciliation_path,
        supervision_path=supervision_path,
        state_path=state_path,
        cycles_path=cycles_path,
    )
    assert report["classification"]["counted"] is True
    assert (session_root / "post-session-summary.json").is_file()

    wrong_identity = collect_supervised_session_report(
        session_root=session_root,
        target_date=TARGET_DATE,
        expected_digest=DIGEST,
        controller_id="controller-1",
        session_number=1,
        session_id="different-session",
        started_at_utc="2026-07-22T05:00:00Z",
        reconciliation_path=reconciliation_path,
        supervision_path=supervision_path,
        state_path=state_path,
        cycles_path=cycles_path,
    )
    assert wrong_identity["classification"]["counted"] is False
    assert "OPERATOR_SUPERVISION_UNVERIFIED" in wrong_identity["classification"]["blockers"]


def test_no_launch_completion_transition_writes_only_external_state(monkeypatch, tmp_path: Path) -> None:
    import app.paper_architecture.completion_coordinator as module

    monkeypatch.setattr(module, "CAMPAIGN_ROOT", tmp_path)
    monkeypatch.setattr(module, "runtime_source_digest", lambda: DIGEST)
    controller = CompletionCoordinator(root=tmp_path / "completiond")
    result = controller.tick({"architecture_complete": True, "full_validation_complete": False})
    assert result["status"] == "VALIDATION_IN_PROGRESS"
    assert result["market_action_performed"] is False
    assert not (tmp_path / "data").exists()


def test_supervised_stop_surfaces_canonical_stop_failure(monkeypatch, tmp_path: Path) -> None:
    import scripts.paper_architecture_cli as cli

    monkeypatch.setattr(cli, "COMPLETIOND_ROOT", tmp_path)
    monkeypatch.setattr(
        cli.subprocess,
        "run",
        lambda *_args, **_kwargs: SimpleNamespace(returncode=7, stdout="", stderr="failed"),
    )
    result = cli.supervised_stop(SimpleNamespace(execute=True))
    assert result == {"status": "FAILED", "returncode": 7, "paper_only": True}
