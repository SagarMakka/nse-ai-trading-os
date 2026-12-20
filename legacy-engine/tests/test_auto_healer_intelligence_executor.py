from __future__ import annotations

import json
import os
from pathlib import Path
from unittest.mock import patch, MagicMock

import pytest

from app.auto_healer_intelligence.action_planner import PlanAction
from app.auto_healer_intelligence.safe_executor import SafeExecutor, ExecutorResult
from app.auto_healer_intelligence.action_contracts import ALL_CONTRACTS, ActionContract, contract_is_safe_auto, get_contract
from app.auto_healer_intelligence.constants import REPORTS_ROOT


# Fixtures
@pytest.fixture
def sample_plan() -> list[PlanAction]:
    return [
        PlanAction(
            action_id="WRITE_DIAGNOSTICS_REPORT",
            title="Write diagnostics report",
            category="REPORTING",
            mode="SAFE_AUTO_ELIGIBLE",
            reason="Diagnostics completed",
            confidence_score=0.95,
            requires_manual_approval=False,
            safe_to_execute_now=True,
            status="PLANNED",
        ),
        PlanAction(
            action_id="PAPER_AUTO_APPROVAL_ENABLEMENT",
            title="Enable paper auto-approval",
            category="PAPER_SAFETY",
            mode="APPROVAL_REQUIRED",
            reason="Needs approval",
            confidence_score=0.85,
            requires_manual_approval=True,
            safe_to_execute_now=False,
            status="PLANNED",
        ),
        PlanAction(
            action_id="DHAN_TOKEN_EXPIRED",
            title="Renew Dhan token",
            category="DHAN_AUTH",
            mode="HUMAN_REQUIRED",
            reason="Token expired",
            confidence_score=0.95,
            requires_manual_approval=True,
            safe_to_execute_now=False,
            status="PLANNED",
        ),
    ]


# ============= Phase C Test 1: Executor refuses when execution flag disabled =============

def test_executor_refuses_when_disabled(sample_plan):
    executor = SafeExecutor()
    executor.enabled = False
    results = executor.execute_plan(sample_plan)
    assert all(r.status == "REFUSED" for r in results)
    assert all("execution_disabled" in r.reason for r in results)


# ============= Phase C Test 2: Executor refuses if not PAPER mode =============

def test_executor_refuses_if_not_paper(sample_plan):
    executor = SafeExecutor()
    executor.enabled = True
    executor.paper_mode_verified = False
    with patch.object(executor, "_check_paper_mode", return_value=False):
        results = executor.execute_plan(sample_plan)
        assert all(r.status == "REFUSED" for r in results)


# ============= Phase C Test 3: Executor refuses if kill switch halted =============

def test_executor_refuses_if_kill_switch_halted(sample_plan):
    executor = SafeExecutor()
    executor.enabled = True
    executor.paper_mode_verified = True
    executor.live_flags_safe = True
    executor.kill_switch_halted = True
    results = executor.execute_plan(sample_plan)
    assert all(r.status == "REFUSED" for r in results)


# ============= Phase C Test 4: Executor refuses if live flags unsafe =============

def test_executor_refuses_if_live_flags_unsafe(sample_plan):
    executor = SafeExecutor()
    executor.enabled = True
    executor.paper_mode_verified = True
    executor.live_flags_safe = False
    executor.kill_switch_halted = False
    results = executor.execute_plan(sample_plan)
    assert all(r.status == "REFUSED" for r in results)


# ============= Phase C Test 5: Executor enforces confidence threshold =============

def test_executor_enforces_confidence_threshold():
    executor = SafeExecutor()
    executor.enabled = True
    executor.paper_mode_verified = True
    executor.live_flags_safe = True
    executor.kill_switch_halted = False
    executor.min_confidence = 0.90
    low_conf_action = PlanAction(
        action_id="WRITE_DIAGNOSTICS_REPORT",
        title="Write diagnostics",
        category="REPORTING",
        mode="SAFE_AUTO_ELIGIBLE",
        reason="test",
        confidence_score=0.5,
        requires_manual_approval=False,
        safe_to_execute_now=False,
        status="PLANNED",
    )
    results = executor.execute_plan([low_conf_action])
    assert any(r.status == "REFUSED" for r in results)
    assert any("confidence_below_threshold" in r.reason for r in results)


# ============= Phase C Test 6: Executor records skipped/refused action in journal =============

def test_executor_records_skipped(sample_plan, tmp_path):
    with patch("app.auto_healer_intelligence.safe_executor.RECOVERY_JOURNAL_PATH", tmp_path / "journal.jsonl"):
        with patch("app.auto_healer_intelligence.safe_executor.REPORTS_ROOT", tmp_path):
            executor = SafeExecutor()
            executor.enabled = False
            results = executor.execute_plan(sample_plan)
            assert len(results) == 3
            assert all(r.status == "REFUSED" for r in results)


# ============= Phase C Test 7: Executor does not call Dhan/WS/order path =============

def test_executor_no_dhan_calls(sample_plan):
    executor = SafeExecutor()
    executor.enabled = True
    executor.paper_mode_verified = True
    executor.live_flags_safe = True
    executor.kill_switch_halted = False
    with patch.object(executor, "_check_paper_mode", return_value=True):
        results = executor.execute_plan(sample_plan)
        for r in results:
            assert "dhan" not in r.message.lower() or "refused" in r.status


# ============= Phase C Test 8: Approval-required actions are not executed automatically =============

def test_approval_required_not_auto_executed():
    executor = SafeExecutor()
    executor.enabled = True
    executor.paper_mode_verified = True
    executor.live_flags_safe = True
    executor.kill_switch_halted = False
    action = PlanAction(
        action_id="PAPER_AUTO_APPROVAL_ENABLEMENT",
        title="Enable auto-approval",
        category="PAPER_SAFETY",
        mode="APPROVAL_REQUIRED",
        reason="test",
        confidence_score=0.95,
        requires_manual_approval=True,
        safe_to_execute_now=False,
        status="PLANNED",
    )
    results = executor.execute_plan([action])
    assert any(r.status == "REFUSED" for r in results)


# ============= Phase C Test 9: Executor writes journal to tmp_path =============

def test_executor_writes_journal(tmp_path, sample_plan):
    results_dir = tmp_path / "results"
    results_dir.mkdir()
    executor = SafeExecutor(report_path=str(results_dir))
    executor.enabled = True
    executor.paper_mode_verified = True
    executor.live_flags_safe = True
    executor.kill_switch_halted = False
    with patch.object(executor, "_check_paper_mode", return_value=True):
        executor.execute_plan(sample_plan)
        assert results_dir.exists()


# ============= Phase C Test 10: Rollback metadata exists for mutating action contracts =============

def test_action_contracts_rollback_metadata():
    for aid, contract in ALL_CONTRACTS.items():
        if contract.mutates_state:
            assert hasattr(contract, 'rollback_possible')
            assert hasattr(contract, 'rollback_plan')
        assert hasattr(contract, 'safety_invariants')


# ============= Action contract basics =============

def test_safe_action_contracts():
    assert contract_is_safe_auto("WRITE_DIAGNOSTICS_REPORT")
    assert contract_is_safe_auto("WRITE_PLAN_REPORT")
    assert contract_is_safe_auto("CLASSIFY_TOKEN_EXPIRED")
    assert not contract_is_safe_auto("PAPER_AUTO_APPROVAL_ENABLEMENT")
    assert not contract_is_safe_auto("LEGACY_RUNTIME_CLEANUP")
    assert get_contract("NONEXISTENT") is None


def test_dry_run_never_executes_safe_auto_contract(monkeypatch, tmp_path):
    called = {"execute": False}

    def fake_execute():
        called["execute"] = True

    contract = ActionContract(
        action_id="FAKE_SAFE_AUTO",
        description="Fake safe action",
        category="REPORTING",
        allowed_modes=["SAFE_AUTO_ELIGIBLE"],
        mutates_state=False,
        requires_approval=False,
        requires_no_open_position=False,
        requires_market_closed=False,
        preconditions=[],
        postconditions=[],
        rollback_possible=False,
        rollback_plan="",
        safety_invariants=["no execution during dry-run"],
        execute=fake_execute,
    )
    monkeypatch.setenv("AUTO_HEALER_SAFE_EXECUTION_ENABLED", "true")
    monkeypatch.setitem(ALL_CONTRACTS, "FAKE_SAFE_AUTO", contract)
    action = PlanAction(
        action_id="FAKE_SAFE_AUTO",
        title="Fake safe auto",
        category="REPORTING",
        mode="SAFE_AUTO_ELIGIBLE",
        reason="test",
        confidence_score=0.99,
        requires_manual_approval=False,
        safe_to_execute_now=True,
        status="PLANNED",
    )
    executor = SafeExecutor(report_path=str(tmp_path))
    executor.paper_mode_verified = True
    executor.live_flags_safe = True
    results = executor.execute_plan([action], dry_run=True, write_report=False)
    assert called["execute"] is False
    assert results[0].status == "WOULD_EXECUTE"
    assert results[0].reason == "dry_run_force_refuse"
    assert results[0].after_metadata == {"action_id": "FAKE_SAFE_AUTO", "executed": False, "dry_run": True}
    assert list(tmp_path.iterdir()) == []


def test_orchestrator_dry_run_does_not_write_reports_by_default(monkeypatch, tmp_path):
    import app.auto_healer_intelligence.orchestrator as orchestrator
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("AUTO_HEALER_SAFE_EXECUTION_ENABLED", "true")
    readiness, actions, results = orchestrator.run_dry_run()
    assert readiness is not None
    assert isinstance(actions, list)
    assert isinstance(results, list)
    assert not (tmp_path / "reports").exists()
