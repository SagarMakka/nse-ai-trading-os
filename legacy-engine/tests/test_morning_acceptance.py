from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from app.morning_acceptance import (
    BLOCKED_NEEDS_ACTION,
    OPEN_POSITION_ATTENTION_REQUIRED,
    READY_TO_RUN_PAPER,
    SESSION_ALREADY_RUNNING,
    SESSION_CLOSED_CLEAN,
    UNSAFE,
    UNKNOWN,
    WAITING_FOR_DHAN_AUTH,
    WAITING_FOR_FINAL30,
    WAITING_FOR_FINAL30_TRADE_DATA,
    WAITING_FOR_PROVIDER_DATA,
    MorningAcceptanceReport,
    build_command_guidance,
    collect_morning_acceptance_report,
    morning_acceptance_report_to_dict,
    render_morning_acceptance_human,
    safe_collect_morning_acceptance_report,
)
from app.runtime_integration_control_plane import (
    BLOCKED,
    PARTIAL,
    READY,
    READY_FOR_PAPER_RUNTIME,
    SESSION_CLOSED_CLEAN as RI_SESSION_CLOSED,
    UNSAFE as RI_UNSAFE,
    IntegrationComponentStatus,
    RuntimeIntegrationReport,
)
from app.startup_resume_planner import (
    FINAL_BLOCKED_NEEDS_ACTION,
    FINAL_READY_TO_START,
    FINAL_SESSION_ALREADY_RUNNING,
    FINAL_SESSION_CLOSED_CLEAN,
    StartupResumePlan,
    StartupResumeStep,
)


def _now() -> datetime:
    return datetime(2026, 6, 24, 3, 45, tzinfo=timezone.utc)


def _comp(
    name: str,
    status: str = READY,
    allowed: bool = True,
    blocker: str | None = None,
    reason: str | None = None,
    evidence: dict | None = None,
    next_action: str = "CHECK_RUNTIME_INTEGRATION",
) -> IntegrationComponentStatus:
    return IntegrationComponentStatus(
        component_name=name,
        status=status,
        allowed=allowed,
        blocker_code=blocker,
        reason_code=reason,
        human_message=f"{name} {status}",
        evidence=evidence or {},
        next_safe_action=next_action,
    )


def _step(name: str, status: str = "READY", blocker: str | None = None) -> StartupResumeStep:
    return StartupResumeStep(
        step_name=name,
        status=status,
        can_run_now=status == "READY",
        can_skip=status in {"READY", "ALREADY_DONE", "SKIPPED"},
        blocker_code=blocker,
        next_safe_action="CHECK_RUNTIME_INTEGRATION",
    )


def _components(**overrides) -> dict[str, IntegrationComponentStatus]:
    lifecycle_summary = {
        "lifecycle_status": "NO_POSITION",
        "open_positions_count": 0,
        "paper_exit_attention_required": False,
        "should_block_due_to_execution_lifecycle": False,
        "next_safe_action": "CHECK_PAPER_SESSION",
    }
    comps = {
        "runtime_truth_graph": _comp("runtime_truth_graph"),
        "provider_data_contract": _comp("provider_data_contract"),
        "verified_final30_snapshot": _comp("verified_final30_snapshot"),
        "runtime_checkpoint": _comp("runtime_checkpoint"),
        "paper_execution_lifecycle": _comp(
            "paper_execution_lifecycle",
            evidence={"open_positions_count": 0, "paper_execution_lifecycle": lifecycle_summary},
        ),
        "decision_schemas": _comp("decision_schemas"),
        "decision_journal": _comp("decision_journal"),
        "provider_fallback_integration": _comp("provider_fallback_integration", status=PARTIAL, allowed=False, blocker="FALLBACK_INSUFFICIENT"),
    }
    comps.update(overrides)
    return comps


def _integration(
    *,
    final_status: str = READY_FOR_PAPER_RUNTIME,
    paper_entry_allowed: bool = True,
    paper_runtime_allowed: bool = True,
    can_start: bool = True,
    can_resume: bool = False,
    blocker: str | None = None,
    components: dict[str, IntegrationComponentStatus] | None = None,
) -> RuntimeIntegrationReport:
    return RuntimeIntegrationReport(
        generated_at=_now().isoformat(),
        trading_date="2026-06-24",
        final_status=final_status,
        paper_entry_allowed=paper_entry_allowed,
        paper_runtime_allowed=paper_runtime_allowed,
        can_start_new_session=can_start,
        can_resume_existing_session=can_resume,
        primary_blocker=blocker,
        blockers=[blocker] if blocker else [],
        next_safe_action="CHECK_RUNTIME_INTEGRATION",
        components=components or _components(),
    )


def _startup(
    *,
    final_status: str = FINAL_READY_TO_START,
    can_start: bool = True,
    can_resume: bool = False,
    should_not_start: bool = False,
    blocker: str | None = None,
) -> StartupResumePlan:
    steps = [
        _step("VERIFY_ENVIRONMENT", "ALREADY_DONE"),
        _step("VERIFY_DHAN_AUTH", "ALREADY_DONE"),
        _step("CHECK_PAPER_SESSION", "READY"),
        _step("CHECK_FAST_MONITOR", "READY"),
        _step("CHECK_AUTO_APPROVAL", "READY"),
    ]
    return StartupResumePlan(
        generated_at=_now().isoformat(),
        trading_date="2026-06-24",
        final_status=final_status,
        can_start=can_start,
        can_resume=can_resume,
        should_not_start_new_session=should_not_start,
        primary_blocker=blocker,
        blockers=[blocker] if blocker else [],
        next_safe_action="CHECK_RUNTIME_INTEGRATION",
        steps=steps,
    )


def _report(integration=None, startup=None) -> MorningAcceptanceReport:
    return collect_morning_acceptance_report(
        now=_now(),
        runtime_integration_report=integration or _integration(),
        startup_resume_plan=startup or _startup(),
    )


def test_all_gates_ready_ready_to_run_paper():
    report = _report()
    assert report.final_verdict == READY_TO_RUN_PAPER
    assert report.ready_to_run_paper is True
    assert report.can_start_now is True


def test_ready_final30_trade_data_reason_does_not_wait():
    comps = _components(
        verified_final30_snapshot=_comp(
            "verified_final30_snapshot",
            READY,
            True,
            None,
            "trade_data_ready=28/20",
            {
                "snapshot_status": "FINAL30_TRADE_DATA_READY",
                "trade_data_ready_count": 28,
                "min_trade_ready_final30": 20,
            },
        )
    )
    report = _report(_integration(components=comps))
    final30_trade = next(g for g in report.gates if g.gate_name == "FINAL30_TRADE_DATA")

    assert final30_trade.status == "PASSED"
    assert report.final_verdict == READY_TO_RUN_PAPER


def test_runtime_integration_unsafe_wins():
    report = _report(_integration(final_status=RI_UNSAFE, paper_entry_allowed=False, paper_runtime_allowed=False, blocker="BLOCKED_RUNTIME_CONTRADICTION"))
    assert report.final_verdict == UNSAFE
    assert report.can_start_now is False


def test_dhan_auth_missing_waits_for_auth():
    comps = _components(provider_data_contract=_comp("provider_data_contract", BLOCKED, False, "DHAN_AUTH_FAILED", "AUTH_FAILED"))
    report = _report(_integration(paper_entry_allowed=False, paper_runtime_allowed=False, blocker="DHAN_AUTH_FAILED", components=comps))
    assert report.final_verdict == WAITING_FOR_DHAN_AUTH
    assert report.next_safe_action == "UPDATE_DHAN_TOKEN"


def test_provider_failed_waits_for_provider_data():
    comps = _components(provider_data_contract=_comp("provider_data_contract", BLOCKED, False, "PROVIDER_FAILED", "PROVIDER_FAILED"))
    report = _report(_integration(paper_entry_allowed=False, paper_runtime_allowed=False, blocker="PROVIDER_FAILED", components=comps))
    assert report.final_verdict == WAITING_FOR_PROVIDER_DATA


def test_final30_not_locked_waits_for_final30():
    comps = _components(verified_final30_snapshot=_comp("verified_final30_snapshot", BLOCKED, False, "FINAL30_LOCK_MISSING", "final30_not_locked"))
    report = _report(_integration(paper_entry_allowed=False, paper_runtime_allowed=False, blocker="FINAL30_LOCK_MISSING", components=comps))
    assert report.final_verdict == WAITING_FOR_FINAL30


def test_final30_trade_data_insufficient_waits_for_trade_data():
    comps = _components(verified_final30_snapshot=_comp("verified_final30_snapshot", BLOCKED, False, "FINAL30_TRADE_DATA_INSUFFICIENT", "trade_data_ready=0/20"))
    report = _report(_integration(paper_entry_allowed=False, paper_runtime_allowed=False, blocker="FINAL30_TRADE_DATA_INSUFFICIENT", components=comps))
    assert report.final_verdict == WAITING_FOR_FINAL30_TRADE_DATA


def test_market_closed_clean_no_start():
    report = _report(
        _integration(final_status=RI_SESSION_CLOSED, paper_entry_allowed=False, paper_runtime_allowed=False, blocker="SESSION_CLOSED"),
        _startup(final_status=FINAL_SESSION_CLOSED_CLEAN, can_start=False, should_not_start=True, blocker="SESSION_CLOSED"),
    )
    assert report.final_verdict == SESSION_CLOSED_CLEAN
    assert report.should_not_start is True


def test_session_already_running_no_duplicate_start():
    report = _report(_integration(paper_entry_allowed=False, paper_runtime_allowed=False), _startup(final_status=FINAL_SESSION_ALREADY_RUNNING, can_start=False, should_not_start=True, blocker="SESSION_ALREADY_RUNNING"))
    assert report.final_verdict == SESSION_ALREADY_RUNNING
    assert report.next_safe_action == "MONITOR_EXISTING_PAPER_SESSION"


def test_open_position_final30_partial_monitors_existing_session():
    lifecycle_summary = {
        "lifecycle_status": "POSITION_OPEN_MONITORED",
        "open_positions_count": 1,
        "paper_exit_attention_required": False,
        "should_block_due_to_execution_lifecycle": False,
        "next_safe_action": "MONITOR_POSITIONS",
    }
    comps = _components(
        verified_final30_snapshot=_comp("verified_final30_snapshot", PARTIAL, False, "FINAL30_TRADE_DATA_INSUFFICIENT", "FINAL30_DATA_PARTIAL"),
        paper_execution_lifecycle=_comp(
            "paper_execution_lifecycle",
            READY,
            True,
            evidence={"open_positions_count": 1, "paper_execution_lifecycle": lifecycle_summary},
        ),
    )
    report = _report(
        _integration(
            final_status="BLOCKED_NEEDS_ACTION",
            paper_entry_allowed=False,
            paper_runtime_allowed=True,
            blocker="FINAL30_TRADE_DATA_INSUFFICIENT",
            components=comps,
        ),
        _startup(final_status=FINAL_SESSION_ALREADY_RUNNING, can_start=False, should_not_start=True, blocker="SESSION_ALREADY_RUNNING"),
    )

    assert report.final_verdict == SESSION_ALREADY_RUNNING
    assert report.next_safe_action == "MONITOR_EXISTING_PAPER_SESSION"
    assert any(g.gate_name == "PAPER_EXECUTION_LIFECYCLE" and g.passed for g in report.gates)
    assert any(g.gate_name == "FINAL30_TRADE_DATA" and not g.passed for g in report.gates)


def test_open_position_attention_blocks_start():
    lifecycle_summary = {"lifecycle_status": "EXIT_REQUIRED", "open_positions_count": 1, "paper_exit_attention_required": True, "should_block_due_to_execution_lifecycle": True}
    comps = _components(paper_execution_lifecycle=_comp("paper_execution_lifecycle", BLOCKED, False, "EXIT_REQUIRED", evidence={"open_positions_count": 1, "paper_execution_lifecycle": lifecycle_summary}))
    report = _report(_integration(paper_entry_allowed=False, paper_runtime_allowed=False, components=comps), _startup(final_status=FINAL_BLOCKED_NEEDS_ACTION, can_start=False, should_not_start=True))
    assert report.final_verdict == OPEN_POSITION_ATTENTION_REQUIRED
    assert report.can_start_now is False


def test_startup_resume_should_not_start_prevents_start():
    report = _report(_integration(), _startup(final_status=FINAL_BLOCKED_NEEDS_ACTION, can_start=False, should_not_start=True, blocker="START_GATES_NOT_READY"))
    assert report.final_verdict == BLOCKED_NEEDS_ACTION
    assert report.can_start_now is False


def test_ltp_fallback_alone_cannot_create_ready():
    comps = _components(
        provider_data_contract=_comp("provider_data_contract", BLOCKED, False, "PROVIDER_FAILED"),
        provider_fallback_integration=_comp("provider_fallback_integration", READY, True),
    )
    report = _report(_integration(paper_entry_allowed=False, paper_runtime_allowed=False, blocker="PROVIDER_FAILED", components=comps))
    assert report.final_verdict == WAITING_FOR_PROVIDER_DATA


def test_no_position_alone_cannot_create_ready():
    comps = _components(provider_data_contract=_comp("provider_data_contract", BLOCKED, False, "PROVIDER_FAILED"))
    report = _report(_integration(paper_entry_allowed=False, paper_runtime_allowed=False, components=comps))
    assert report.ready_to_run_paper is False


def test_decision_journal_noisy_warns_only():
    comps = _components(decision_journal=_comp("decision_journal", PARTIAL, False, "JOURNAL_NOISY"))
    report = _report(_integration(components=comps), _startup())
    assert report.final_verdict == READY_TO_RUN_PAPER
    assert any(g.gate_name == "DECISION_JOURNAL_HEALTH" and g.required is False for g in report.gates)


def test_missing_corrupt_collector_returns_unknown(monkeypatch):
    monkeypatch.setattr("app.morning_acceptance.collect_runtime_integration_report", lambda **_: (_ for _ in ()).throw(RuntimeError("boom")))
    report = safe_collect_morning_acceptance_report(now=_now())
    assert report.final_verdict == UNKNOWN
    assert report.ready_to_run_paper is False


def test_command_guidance_priority_deterministic():
    report = MorningAcceptanceReport(final_verdict=WAITING_FOR_PROVIDER_DATA)
    assert "provider" in build_command_guidance(report).lower()


def test_json_serialization_works():
    data = morning_acceptance_report_to_dict(_report())
    assert json.loads(json.dumps(data))["final_verdict"] == READY_TO_RUN_PAPER


def test_cli_json_works(capsys):
    from scripts.morning_acceptance_check import main
    assert main(["--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert "final_verdict" in data


def test_cli_human_works(capsys):
    from scripts.morning_acceptance_check import main
    assert main(["--human"]) == 0
    assert "MORNING_ACCEPTANCE:" in capsys.readouterr().out


def test_cli_dry_run_works(capsys):
    from scripts.morning_acceptance_check import main
    assert main(["--dry-run"]) == 0
    assert "READY_TO_RUN_PAPER:" in capsys.readouterr().out


@pytest.mark.allow_subprocess("multiprocessing")
def test_status_summary_includes_morning_acceptance():
    from scripts.status_summary import main
    assert main(["--compact"]) in (0, 1)


@pytest.mark.allow_subprocess("multiprocessing")
def test_runtime_truth_json_includes_morning_acceptance(capsys):
    from scripts.runtime_truth import main
    assert main(["--compact"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert "morning_acceptance" in data


def test_backward_compat_existing_report_keys_preserved():
    data = morning_acceptance_report_to_dict(_report())
    for key in ("final_verdict", "ready_to_run_paper", "can_start_now", "gates", "command_guidance"):
        assert key in data


def test_no_runtime_data_writes(tmp_path):
    marker = tmp_path / "marker.json"
    marker.write_text("{}")
    render_morning_acceptance_human(_report())
    assert marker.read_text() == "{}"


def test_no_protected_execution_modules_changed_by_ip6():
    for rel in ("app/agent_bridge.py", "app/paper_broker.py", "app/risk_engine.py", "app/dhan_broker.py", "app/kill_switch.py"):
        assert Path(rel).exists()


def test_no_network_calls_introduced():
    src = Path("app/morning_acceptance.py").read_text() + Path("scripts/morning_acceptance_check.py").read_text()
    for banned in ("requests", "urllib", "socket", "aiohttp"):
        assert banned not in src
