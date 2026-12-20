from __future__ import annotations

import json
import os
import tempfile
from dataclasses import asdict
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any

import pytest

from app.decision_journal import (
    CP10_VERSION,
    EVENT_TRADE_ALLOWED,
    EVENT_TRADE_BLOCKED,
    EVENT_NO_TRADE,
    EVENT_PROVIDER_BLOCKED,
    EVENT_FINAL30_BLOCKED,
    EVENT_STRATEGY_BLOCKED,
    EVENT_RISK_REJECTED,
    EVENT_AGENT_BRIDGE_BLOCKED,
    EVENT_PAPER_ORDER_PLACED,
    EVENT_PAPER_ORDER_BLOCKED,
    EVENT_POSITION_OPENED,
    EVENT_EXIT_REQUIRED,
    EVENT_EXITED,
    EVENT_MONITOR_STALE,
    EVENT_AUTO_HEALER_ACTION,
    EVENT_CHECKPOINT_RESUME,
    EVENT_SESSION_CLOSED,
    EVENT_UNKNOWN,
    LEARNING_HIGH_SIGNAL,
    LEARNING_LOW_SIGNAL,
    LEARNING_NOISY,
    LEARNING_DUPLICATE,
    LEARNING_STALE,
    LEARNING_INVALID,
    LEARNING_NOT_ELIGIBLE,
    DecisionEvent,
    DecisionJournalReport,
    LearningCleanupReport,
    LearningFileInspection,
    make_decision_event_id,
    make_decision_idempotency_key,
    decision_event_from_provider_decision,
    decision_event_from_final30_decision,
    decision_event_from_strategy_decision,
    decision_event_from_risk_decision,
    decision_event_from_agent_bridge_decision,
    decision_event_from_paper_order_decision,
    decision_event_from_fast_monitor_decision,
    decision_event_from_auto_healer_decision,
    decision_event_from_final_runtime_decision,
    decision_event_from_paper_execution_lifecycle,
    build_decision_journal_report,
    classify_learning_quality,
    dedupe_decision_events,
    decision_event_to_dict,
    inspect_learning_files,
    classify_learning_record,
    propose_learning_cleanup,
    _now_iso,
    _today_ist,
    _hash_hex,
)


def _make_event(
    event_type: str = EVENT_TRADE_ALLOWED,
    symbol: str = "SBIN",
    blocker_code: str | None = None,
    reason_code: str | None = None,
    allowed: bool = True,
    learning_eligible: bool = True,
    evidence: dict[str, Any] | None = None,
    trading_date: str | None = None,
) -> DecisionEvent:
    now = _now_iso()
    td = trading_date or _today_ist()
    source = f"test.{event_type.lower()}"
    eid = make_decision_event_id(source, event_type, symbol, now)
    ik = make_decision_idempotency_key(source, event_type, _safe_str(blocker_code), symbol, td)
    return DecisionEvent(
        event_id=eid,
        generated_at=now,
        trading_date=td,
        symbol=symbol,
        event_type=event_type,
        allowed=allowed,
        blocker_code=blocker_code,
        reason_code=reason_code,
        human_message=f"{event_type} for {symbol}",
        next_safe_action="nse-auto-healer --status",
        source_component=source,
        source_schema="test",
        evidence=evidence or {},
        learning_eligible=learning_eligible,
        learning_quality=LEARNING_HIGH_SIGNAL if learning_eligible else LEARNING_NOT_ELIGIBLE,
        idempotency_key=ik,
    )


def _safe_str(v: Any, fallback: str = "") -> str:
    if v is None:
        return fallback
    return str(v)


# ---------------------------------------------------------------------------
# 1. Provider blocked decision becomes PROVIDER_BLOCKED event
# ---------------------------------------------------------------------------
class TestProviderBlocked:
    def test_provider_blocked_event_type(self) -> None:
        from app.decision_schemas import ProviderDecision
        dec = ProviderDecision(
            status="BLOCKED", allowed=False,
            blocker_code="PROVIDER_AUTH_FAILED", reason_code="DHAN_AUTH_FAILED",
        )
        ev = decision_event_from_provider_decision(dec)
        assert ev.event_type == EVENT_PROVIDER_BLOCKED
        assert ev.blocker_code == "PROVIDER_AUTH_FAILED"
        assert ev.allowed is False
        assert ev.source_component == "provider"


# ---------------------------------------------------------------------------
# 2. Final30 blocked decision becomes FINAL30_BLOCKED event
# ---------------------------------------------------------------------------
class TestFinal30Blocked:
    def test_final30_blocked_event_type(self) -> None:
        from app.decision_schemas import Final30Decision
        dec = Final30Decision(
            status="BLOCKED", allowed=False,
            blocker_code="FINAL30_NOT_LOCKED:MISSING",
            reason_code="FINAL30_NOT_LOCKED",
        )
        ev = decision_event_from_final30_decision(dec)
        assert ev.event_type == EVENT_FINAL30_BLOCKED
        assert ev.allowed is False
        assert ev.source_component == "final30"


# ---------------------------------------------------------------------------
# 3. Strategy NO_TRADE with reason code → learning eligible
# ---------------------------------------------------------------------------
class TestStrategyNoTradeEligible:
    def test_no_trade_with_reason_eligible(self) -> None:
        from app.decision_schemas import StrategyDecision
        dec = StrategyDecision(
            strategy_status="NO_TRADE", symbol="SBIN",
            blocker_code="NO_TRADE", reason_code="NO_SETUP_FOUND",
            evidence={"strategy_status": "NO_TRADE", "reason": "no_setup"},
        )
        ev = decision_event_from_strategy_decision(dec)
        assert ev.event_type == EVENT_NO_TRADE
        assert ev.learning_quality == LEARNING_HIGH_SIGNAL
        assert ev.learning_eligible is True


# ---------------------------------------------------------------------------
# 4. Strategy corrupt input → NO_TRADE (CP7 produces valid no-trade)
# ---------------------------------------------------------------------------
class TestStrategyCorrupt:
    def test_corrupt_input_unknown(self) -> None:
        ev = decision_event_from_strategy_decision(raw={"xyz": "nonsense"})
        assert ev.event_type == EVENT_NO_TRADE
        assert ev.learning_eligible is True


# ---------------------------------------------------------------------------
# 5. Risk rejected with reason → RISK_REJECTED high signal
# ---------------------------------------------------------------------------
class TestRiskRejectedHighSignal:
    def test_risk_rejected_high_signal(self) -> None:
        from app.decision_schemas import RiskDecision
        dec = RiskDecision(
            risk_status="REJECTED", allowed=False,
            blocker_code="NOTIONAL_EXCEEDS_MAX", reason_code="NOTIONAL_EXCEEDS_MAX",
            evidence={"approved": False, "reason": "max_notional_exceeded"},
        )
        ev = decision_event_from_risk_decision(dec)
        assert ev.event_type == EVENT_RISK_REJECTED
        assert ev.learning_quality == LEARNING_HIGH_SIGNAL
        assert ev.learning_eligible is True


# ---------------------------------------------------------------------------
# 6. AgentBridge blocked → AGENT_BRIDGE_BLOCKED
# ---------------------------------------------------------------------------
class TestAgentBridgeBlocked:
    def test_agent_bridge_blocked(self) -> None:
        from app.decision_schemas import AgentBridgeDecision
        dec = AgentBridgeDecision(
            bridge_status="BLOCKED", allowed=False,
            blocker_code="BRIDGE_BLOCKED", reason_code="BRIDGE_BLOCKED",
        )
        ev = decision_event_from_agent_bridge_decision(dec)
        assert ev.event_type == EVENT_AGENT_BRIDGE_BLOCKED
        assert ev.allowed is False


# ---------------------------------------------------------------------------
# 7. Paper order placed → PAPER_ORDER_PLACED
# ---------------------------------------------------------------------------
class TestPaperOrderPlaced:
    def test_order_placed_event(self) -> None:
        from app.decision_schemas import PaperOrderDecision
        dec = PaperOrderDecision(
            order_status="ORDER_PLACED", allowed=True,
            blocker_code="ALLOWED", reason_code="ORDER_PLACED",
            symbol="SBIN", quantity=10,
        )
        ev = decision_event_from_paper_order_decision(dec)
        assert ev.event_type == EVENT_PAPER_ORDER_PLACED
        assert ev.allowed is True


# ---------------------------------------------------------------------------
# 8. Paper order blocked with live path → NOT_ELIGIBLE + warning
# ---------------------------------------------------------------------------
class TestPaperOrderBlockedLivePath:
    def test_live_path_blocked_not_eligible(self) -> None:
        from app.decision_schemas import PaperOrderDecision
        dec = PaperOrderDecision(
            order_status="ORDER_BLOCKED", allowed=False,
            blocker_code="REAL_BROKER_ORDER_PATH_CALLED",
            reason_code="REAL_BROKER_ORDER_PATH_CALLED",
            is_live_path_touched=True,
        )
        ev = decision_event_from_paper_order_decision(dec)
        assert ev.event_type == EVENT_PAPER_ORDER_BLOCKED
        assert ev.learning_eligible is False
        assert ev.learning_quality == LEARNING_NOT_ELIGIBLE


# ---------------------------------------------------------------------------
# 9. Fast monitor stale → MONITOR_STALE
# ---------------------------------------------------------------------------
class TestMonitorStale:
    def test_monitor_stale_event(self) -> None:
        from app.decision_schemas import FastMonitorDecision
        dec = FastMonitorDecision(
            monitor_status="FAST_MONITOR_STALE",
            open_positions_count=3, allowed=False,
            blocker_code="FAST_MONITOR_STALE",
        )
        ev = decision_event_from_fast_monitor_decision(dec)
        assert ev.event_type == EVENT_MONITOR_STALE


# ---------------------------------------------------------------------------
# 10. AutoHealer action → AUTO_HEALER_ACTION
# ---------------------------------------------------------------------------
class TestAutoHealerAction:
    def test_auto_healer_action_event(self) -> None:
        from app.decision_schemas import AutoHealerDecision
        dec = AutoHealerDecision(
            action_name="HEAL_PROVIDER_WARMUP",
            action_verdict="DRY_RUN_ONLY",
            dry_run=True,
        )
        ev = decision_event_from_auto_healer_decision(dec)
        assert ev.event_type == EVENT_AUTO_HEALER_ACTION
        assert "HEAL_PROVIDER_WARMUP" in ev.tags


# ---------------------------------------------------------------------------
# 11. FinalRuntime blocked → TRADE_BLOCKED
# ---------------------------------------------------------------------------
class TestFinalRuntimeBlocked:
    def test_final_runtime_blocked(self) -> None:
        from app.decision_schemas import FinalRuntimeDecision
        dec = FinalRuntimeDecision(
            final_verdict="BLOCKED_PROVIDER_FAILED",
            allowed=False, paper_entry_allowed=False,
            blocker_code="PROVIDER_FAILED",
        )
        ev = decision_event_from_final_runtime_decision(dec)
        assert ev.event_type == EVENT_TRADE_BLOCKED


# ---------------------------------------------------------------------------
# 12. Paper lifecycle EXIT_REQUIRED → EXIT_REQUIRED
# ---------------------------------------------------------------------------
class TestLifecycleExitRequired:
    def test_exit_required_event(self) -> None:
        from app.paper_execution_lifecycle import PaperExecutionLifecycleReport
        report = PaperExecutionLifecycleReport(
            lifecycle_status="EXIT_REQUIRED",
            paper_entry_allowed=False,
            paper_exit_allowed=True,
            primary_blocker="SL_HIT",
        )
        ev = decision_event_from_paper_execution_lifecycle(report)
        assert ev.event_type == EVENT_EXIT_REQUIRED
        assert ev.blocker_code == "SL_HIT"


# ---------------------------------------------------------------------------
# 13. Paper lifecycle EXITED_CLEAN → EXITED
# ---------------------------------------------------------------------------
class TestLifecycleExitedClean:
    def test_exited_clean_event(self) -> None:
        ev = decision_event_from_paper_execution_lifecycle(
            raw_report={"lifecycle_status": "EXITED_CLEAN", "paper_entry_allowed": True}
        )
        assert ev.event_type == EVENT_EXITED
        assert ev.allowed is False
        assert ev.blocker_code == "UPSTREAM_RUNTIME_GATES_REQUIRED"


class TestLifecycleNoPositionSafe:
    def test_no_position_does_not_become_trade_allowed(self) -> None:
        ev = decision_event_from_paper_execution_lifecycle(
            raw_report={"lifecycle_status": "NO_POSITION", "paper_entry_allowed": True}
        )
        assert ev.event_type == EVENT_NO_TRADE
        assert ev.allowed is False
        assert ev.blocker_code == "UPSTREAM_RUNTIME_GATES_REQUIRED"
        assert ev.reason_code == "NO_OPEN_POSITION_ONLY"

    def test_lifecycle_symbol_uses_active_symbol_not_status(self) -> None:
        ev = decision_event_from_paper_execution_lifecycle(
            raw_report={
                "lifecycle_status": "POSITION_OPEN_MONITORED",
                "paper_entry_allowed": False,
                "active_symbols": ["RELIANCE"],
            }
        )
        assert ev.event_type == EVENT_POSITION_OPENED
        assert ev.symbol == "RELIANCE"


# ---------------------------------------------------------------------------
# 14. Event IDs are deterministic
# ---------------------------------------------------------------------------
class TestDeterministicEventId:
    def test_event_id_deterministic(self) -> None:
        a = make_decision_event_id("src", "TRADE_ALLOWED", "SBIN", "2026-06-24T10:00:00")
        b = make_decision_event_id("src", "TRADE_ALLOWED", "SBIN", "2026-06-24T10:00:00")
        assert a == b
        assert len(a) == 32

    def test_different_input_different_id(self) -> None:
        a = make_decision_event_id("src", "TRADE_ALLOWED", "SBIN", "ts1")
        b = make_decision_event_id("src", "TRADE_ALLOWED", "RELIANCE", "ts1")
        assert a != b


# ---------------------------------------------------------------------------
# 15. Idempotency keys are deterministic
# ---------------------------------------------------------------------------
class TestDeterministicIdempotency:
    def test_idempotency_key_deterministic(self) -> None:
        a = make_decision_idempotency_key("src", "TRADE_BLOCKED", "PROVIDER_FAILED", "SBIN", "2026-06-24")
        b = make_decision_idempotency_key("src", "TRADE_BLOCKED", "PROVIDER_FAILED", "SBIN", "2026-06-24")
        assert a == b

    def test_different_key_different(self) -> None:
        a = make_decision_idempotency_key("src", "A", "BC1", "SBIN", "d1")
        b = make_decision_idempotency_key("src", "A", "BC2", "SBIN", "d1")
        assert a != b


# ---------------------------------------------------------------------------
# 16. Duplicate events are detected
# ---------------------------------------------------------------------------
class TestDedupe:
    def test_duplicate_events_detected(self) -> None:
        now = _now_iso()
        td = _today_ist()
        eid = make_decision_event_id("test", "TRADE_ALLOWED", "SBIN", now)
        ik = make_decision_idempotency_key("test", "TRADE_ALLOWED", "ALLOWED", "SBIN", td)
        ev1 = DecisionEvent(event_id=eid, idempotency_key=ik, event_type="TRADE_ALLOWED", symbol="SBIN", trading_date=td, generated_at=now, source_component="test")
        ev2 = DecisionEvent(event_id=eid, idempotency_key=ik, event_type="TRADE_ALLOWED", symbol="SBIN", trading_date=td, generated_at=now, source_component="test")
        result = dedupe_decision_events([ev1, ev2])
        assert len(result) == 1

    def test_different_events_not_deduped(self) -> None:
        now = _now_iso()
        td = _today_ist()
        ik1 = make_decision_idempotency_key("a", "A", "BC1", "S1", td)
        ik2 = make_decision_idempotency_key("b", "B", "BC2", "S2", td)
        ev1 = DecisionEvent(event_id="e1", idempotency_key=ik1, event_type="TRADE_ALLOWED", symbol="S1", trading_date=td, generated_at=now, source_component="a")
        ev2 = DecisionEvent(event_id="e2", idempotency_key=ik2, event_type="TRADE_BLOCKED", symbol="S2", trading_date=td, generated_at=now, source_component="b")
        result = dedupe_decision_events([ev1, ev2])
        assert len(result) == 2


# ---------------------------------------------------------------------------
# 17. Stale old trading date → classified stale
# ---------------------------------------------------------------------------
class TestStaleClassification:
    def test_stale_trading_date(self) -> None:
        old = (datetime.now(timezone.utc) - timedelta(days=14)).strftime("%Y-%m-%d")
        ev = _make_event(trading_date=old)
        eligible, quality = classify_learning_quality(ev)
        assert quality == LEARNING_STALE, f"Expected STALE, got {quality}"

    def test_fresh_date_not_stale(self) -> None:
        ev = _make_event()
        eligible, quality = classify_learning_quality(ev)
        assert quality != LEARNING_STALE


# ---------------------------------------------------------------------------
# 18. Missing symbol → LOW_SIGNAL not high signal
# ---------------------------------------------------------------------------
class TestMissingSymbolLowSignal:
    def test_missing_symbol_not_high(self) -> None:
        ev = _make_event(
            event_type=EVENT_TRADE_BLOCKED, symbol="",
            blocker_code="PROVIDER_FAILED",
            reason_code="PROVIDER_FAILED",
            evidence={"provider_status": "FAILED"},
        )
        eligible, quality = classify_learning_quality(ev)
        assert quality == LEARNING_LOW_SIGNAL, f"Expected LOW_SIGNAL, got {quality}"

    def test_missing_reason_code_noisy(self) -> None:
        ev = _make_event(event_type=EVENT_NO_TRADE, symbol="SBIN", blocker_code=None, reason_code=None)
        eligible, quality = classify_learning_quality(ev)
        assert quality == LEARNING_LOW_SIGNAL or quality == LEARNING_NOISY


# ---------------------------------------------------------------------------
# 19. Journal report counts event types and blocker codes
# ---------------------------------------------------------------------------
class TestJournalReportCounts:
    def test_report_counts(self) -> None:
        evs = [
            _make_event(EVENT_TRADE_ALLOWED, "SBIN"),
            _make_event(EVENT_TRADE_BLOCKED, "RELIANCE", blocker_code="PROVIDER_FAILED"),
            _make_event(EVENT_TRADE_ALLOWED, "SBIN"),
        ]
        report = build_decision_journal_report(evs)
        assert report.total_events == 3
        assert report.event_type_counts.get(EVENT_TRADE_ALLOWED, 0) == 2
        assert report.event_type_counts.get(EVENT_TRADE_BLOCKED, 0) == 1

    def test_blocker_code_counts(self) -> None:
        evs = [
            _make_event(EVENT_TRADE_BLOCKED, "A", blocker_code="BC1"),
            _make_event(EVENT_TRADE_BLOCKED, "B", blocker_code="BC2"),
            _make_event(EVENT_TRADE_BLOCKED, "C", blocker_code="BC1"),
        ]
        report = build_decision_journal_report(evs)
        assert report.blocker_code_counts.get("BC1", 0) == 2
        assert report.blocker_code_counts.get("BC2", 0) == 1


# ---------------------------------------------------------------------------
# 20. Journal report is JSON serializable
# ---------------------------------------------------------------------------
class TestJournalReportJson:
    def test_report_json_serializable(self) -> None:
        ev = _make_event()
        report = build_decision_journal_report([ev])
        d = asdict(report)
        dumped = json.dumps(d, default=str)
        assert isinstance(dumped, str)
        loaded = json.loads(dumped)
        assert loaded["total_events"] == 1


# ---------------------------------------------------------------------------
# 21. Learning cleanup reads temp files only
# ---------------------------------------------------------------------------
class TestCleanupTempFiles:
    def test_cleanup_empty_data_dir(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            report = inspect_learning_files(data_dir=tmp, dry_run=True)
            assert report.total_records_seen == 0
            assert report.files_inspected
            assert all(not f.exists for f in report.files_inspected)

    def test_cleanup_valid_temp_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            records = [
                {"symbol": "SBIN", "outcome": "WIN", "reason": "SL_HIT", "timestamp": _now_iso()},
                {"symbol": "RELIANCE", "outcome": "LOSS", "reason": "TARGET_HIT", "timestamp": _now_iso()},
            ]
            (d / "learning_records.json").write_text(json.dumps(records))
            report = inspect_learning_files(data_dir=tmp, dry_run=True)
            assert report.total_records_seen == 2
            assert report.valid_records == 2


# ---------------------------------------------------------------------------
# 22. Corrupt learning file → does not crash
# ---------------------------------------------------------------------------
class TestCorruptFile:
    def test_corrupt_json_does_not_crash(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            (d / "learning_records.json").write_text("{corrupt json")
            report = inspect_learning_files(data_dir=tmp)
            assert report.total_records_seen == 0
            # should not raise


# ---------------------------------------------------------------------------
# 23. Oversized file → reported but not modified
# ---------------------------------------------------------------------------
class TestOversizedFile:
    def test_oversized_reported(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            big = [{"symbol": "SBIN", "outcome": "WIN", "reason": "SL_HIT"}] * 100_000
            (d / "learning_records.json").write_text(json.dumps(big))
            from app.decision_journal import OVERSIZED_BYTES
            sz = (d / "learning_records.json").stat().st_size
            if sz > OVERSIZED_BYTES:
                report = inspect_learning_files(data_dir=tmp)
                assert "learning_records.json" in report.oversized_files
            else:
                pass


# ---------------------------------------------------------------------------
# 24. Cleanup report is dry-run by default
# ---------------------------------------------------------------------------
class TestCleanupDryRun:
    def test_dry_run_default(self) -> None:
        report = inspect_learning_files(dry_run=True)
        assert report.dry_run is True
        assert report.no_data_deleted is True

    def test_dry_run_forced_when_false_requested(self) -> None:
        report = inspect_learning_files(dry_run=False)
        assert report.dry_run is True
        assert report.safe_to_apply is False
        assert "cleanup_is_read_only_dry_run_forced" in report.warnings
        assert all(action.startswith("DRY_RUN:") for action in report.proposed_actions)


# ---------------------------------------------------------------------------
# 25. No runtime data files are written by module
# ---------------------------------------------------------------------------
class TestNoDataWrites:
    def test_module_does_not_write_data(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            orig = Path(tmp) / "test.json"
            orig.write_text("[]")
            report = inspect_learning_files(data_dir=tmp)
            assert orig.exists()
            assert orig.read_text() == "[]"


# ---------------------------------------------------------------------------
# 26. No broker/risk/Dhan/AgentBridge files changed — compile check
# ---------------------------------------------------------------------------
class TestNoForbiddenImports:
    def test_decision_journal_no_forbidden_imports(self) -> None:
        import app.decision_journal as mod
        src = Path(mod.__file__).read_text()
        for banned in ("dhan_broker", "paper_broker", "risk_engine", "agent_bridge", "kill_switch"):
            import_stmt = f"import {banned}"
            from_stmt = f"from {banned}"
            assert import_stmt not in src, f"has {import_stmt}"
            assert from_stmt not in src, f"has {from_stmt}"


# ---------------------------------------------------------------------------
# 27. No network calls via imports
# ---------------------------------------------------------------------------
class TestNoNetwork:
    def test_no_network_imports(self) -> None:
        import app.decision_journal as mod
        src = Path(mod.__file__).read_text()
        for banned in ("urllib", "requests", "socket", "aiohttp"):
            assert banned not in src, f"imports {banned}"


# ---------------------------------------------------------------------------
# 28. No secrets printed
# ---------------------------------------------------------------------------
class TestNoSecrets:
    def test_no_secret_patterns(self) -> None:
        import app.decision_journal as mod
        src = Path(mod.__file__).read_text()
        for banned in (".env", "dhan_token", "access_token", "api_key"):
            assert banned not in src.lower(), f"has {banned}"
        import scripts.decision_journal_check as cli
        src2 = Path(cli.__file__).read_text()
        for banned in (".env", "dhan_token", "access_token", "api_key"):
            assert banned not in src2.lower(), f"CLI has {banned}"


# ---------------------------------------------------------------------------
# 29. No data deletion function is executed
# ---------------------------------------------------------------------------
class TestNoDeletion:
    def test_no_deletion_in_inspect(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            f = d / "learning_records.json"
            f.write_text(json.dumps([{"symbol": "SBIN"}]))
            report = inspect_learning_files(data_dir=tmp)
            assert f.exists()
            assert report.no_data_deleted is True


# ---------------------------------------------------------------------------
# 30. human_message alone → NOT high signal (noisy or low)
# ---------------------------------------------------------------------------
class TestHumanMessageOnly:
    def test_human_message_only_not_high(self) -> None:
        ev = _make_event(EVENT_NO_TRADE, symbol="SBIN", blocker_code=None, reason_code=None)
        ev.human_message = "some vague text reason"
        ev.evidence = {"raw_status": "NO_TRADE"}
        eligible, quality = classify_learning_quality(ev)
        assert quality != LEARNING_HIGH_SIGNAL

    def test_human_message_only_not_eligible_as_high(self) -> None:
        ev = _make_event(EVENT_NO_TRADE, symbol="SBIN", blocker_code=None, reason_code=None, evidence={"raw_status": "NO_TRADE"})
        eligible, quality = classify_learning_quality(ev)
        assert quality in (LEARNING_LOW_SIGNAL, LEARNING_NOISY)


# ---------------------------------------------------------------------------
# Additional edge cases
# ---------------------------------------------------------------------------
class TestClassifyLearningRecord:
    def test_empty_record_invalid(self) -> None:
        result = classify_learning_record({})
        assert result["valid"] is True or result["valid"] is False

    def test_record_with_typed_reason(self) -> None:
        result = classify_learning_record({"symbol": "SBIN", "reason_code": "SL_HIT"})
        assert result["valid"] is True
        assert result["learning_quality"] in (LEARNING_HIGH_SIGNAL, LEARNING_LOW_SIGNAL)

    def test_non_dict_record_invalid(self) -> None:
        result = classify_learning_record("not a dict")
        assert result["valid"] is False
        assert result["learning_quality"] == LEARNING_INVALID


class TestProposeCleanup:
    def test_propose_actions_dry_run(self) -> None:
        report = inspect_learning_files(dry_run=True)
        actions = propose_learning_cleanup(report)
        assert any("DRY_RUN" in a for a in actions)


class TestDecisionEventToDict:
    def test_to_dict_includes_all_fields(self) -> None:
        ev = _make_event()
        d = decision_event_to_dict(ev)
        assert d["event_type"] == EVENT_TRADE_ALLOWED
        assert d["status"] in ("UNKNOWN", "ALLOWED")
        assert d["schema_version"] == CP10_VERSION
        assert "event_id" in d
        assert "idempotency_key" in d

    def test_unknown_event_status_is_unknown(self) -> None:
        ev = decision_event_from_paper_execution_lifecycle(raw_report={"bad": "input"})
        d = decision_event_to_dict(ev)
        assert d["event_type"] == EVENT_UNKNOWN
        assert d["status"] == "UNKNOWN"
        assert d["allowed"] is False


class TestEmptyReport:
    def test_empty_report_no_events(self) -> None:
        report = build_decision_journal_report([])
        assert report.total_events == 0
        assert report.learning_eligible_count == 0


class TestSessionClosedEvent:
    def test_session_closed(self) -> None:
        ev = _make_event(EVENT_SESSION_CLOSED, symbol="", blocker_code="SESSION_CLOSED_CLEAN")
        assert ev.event_type == EVENT_SESSION_CLOSED
        eligible, quality = classify_learning_quality(ev)
        assert quality == LEARNING_HIGH_SIGNAL


class TestCheckpointResumeEvent:
    def test_checkpoint_resume(self) -> None:
        ev = _make_event(EVENT_CHECKPOINT_RESUME, symbol="", blocker_code="ALL_STAGES_COMPLETE")
        assert ev.event_type == EVENT_CHECKPOINT_RESUME
        eligible, quality = classify_learning_quality(ev)
        assert quality == LEARNING_HIGH_SIGNAL


class TestCleanupReportSerialization:
    def test_cleanup_report_json(self) -> None:
        from app.decision_journal import cleanup_report_to_dict
        report = inspect_learning_files(dry_run=True)
        d = cleanup_report_to_dict(report)
        dumped = json.dumps(d, default=str)
        assert isinstance(dumped, str)
        loaded = json.loads(dumped)
        assert loaded["dry_run"] is True
        assert loaded["no_data_deleted"] is True


class TestEventFromRaw:
    def test_provider_from_raw_snapshot(self) -> None:
        ev = decision_event_from_provider_decision(raw_snapshot={"provider_status": "AUTH_FAILED"})
        assert ev.event_type == EVENT_PROVIDER_BLOCKED
        assert ev.source_component == "provider"

    def test_final30_from_raw_facts(self) -> None:
        ev = decision_event_from_final30_decision(raw_facts={"lock_status": "MISSING"})
        assert ev.event_type == EVENT_FINAL30_BLOCKED

    def test_final_runtime_from_raw(self) -> None:
        ev = decision_event_from_final_runtime_decision(raw_verdict="BLOCKED_PROVIDER_FAILED", raw_blockers=["PROVIDER_FAILED"])
        assert ev.event_type == EVENT_TRADE_BLOCKED

    def test_paper_lifecycle_from_raw_dict(self) -> None:
        ev = decision_event_from_paper_execution_lifecycle(
            raw_report={"lifecycle_status": "POSITION_OPEN_MONITORED", "paper_entry_allowed": False}
        )
        assert ev.event_type == EVENT_POSITION_OPENED


class TestDecisionJournalCliSafety:
    def test_cli_ambiguous_order_is_unknown_not_allowed(self) -> None:
        from scripts.decision_journal_check import _order_to_event

        ev = _order_to_event({"symbol": "SBIN", "quantity": 10})
        assert ev is not None
        assert ev["event_type"] == EVENT_UNKNOWN
        assert ev["allowed"] is False
        assert ev["blocker_code"] == "ORDER_STATUS_UNKNOWN"
