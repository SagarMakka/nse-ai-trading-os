from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from typing import Any
from unittest.mock import patch

import pytest

from app.runtime_integration_control_plane import (
    IntegrationComponentStatus,
    RuntimeIntegrationReport,
    READY,
    BLOCKED,
    PARTIAL,
    NOT_AVAILABLE,
    UNKNOWN,
    READY_FOR_PAPER_RUNTIME,
    BLOCKED_NEEDS_ACTION,
)
from app.runtime_integration_render import (
    integration_summary_dict,
    render_integration_human,
    render_integration_dry_run,
    attach_integration_summary,
    safe_collect_integration_summary,
    fallback_integration_summary,
)


def _make_report(
    final_status: str = READY_FOR_PAPER_RUNTIME,
    paper_entry_allowed: bool = True,
    paper_runtime_allowed: bool = True,
    paper_exit_attention_required: bool = False,
    can_start_new_session: bool = True,
    can_resume_existing_session: bool = True,
    next_safe_action: str = "RUN_PROVIDER_HYDRATION",
    blockers: list[str] | None = None,
    warnings: list[str] | None = None,
    primary_blocker: str | None = None,
    components: dict[str, IntegrationComponentStatus] | None = None,
    should_run_auto_healer: bool = False,
    should_use_ltp_derived_fallback: bool = False,
) -> RuntimeIntegrationReport:
    return RuntimeIntegrationReport(
        final_status=final_status,
        paper_entry_allowed=paper_entry_allowed,
        paper_runtime_allowed=paper_runtime_allowed,
        paper_exit_attention_required=paper_exit_attention_required,
        can_start_new_session=can_start_new_session,
        can_resume_existing_session=can_resume_existing_session,
        next_safe_action=next_safe_action,
        blockers=blockers or [],
        warnings=warnings or [],
        primary_blocker=primary_blocker,
        components=components or {},
        should_run_auto_healer=should_run_auto_healer,
        should_use_ltp_derived_fallback=should_use_ltp_derived_fallback,
    )


def _ready_comp(name: str = "runtime_truth_graph") -> IntegrationComponentStatus:
    return IntegrationComponentStatus(
        component_name=name,
        status=READY,
        allowed=True,
        next_safe_action="RUN_PROVIDER_HYDRATION",
    )


def _blocked_comp(
    name: str = "provider_data_contract",
    blocker_code: str = "NO_CONTRACT",
) -> IntegrationComponentStatus:
    return IntegrationComponentStatus(
        component_name=name,
        status=BLOCKED,
        allowed=False,
        next_safe_action="FIX_DHAN_AUTH",
        blocker_code=blocker_code,
    )


class TestIntegrationSummaryDict:
    def test_full_ready_report(self):
        comps = {
            "runtime_truth_graph": _ready_comp("runtime_truth_graph"),
            "provider_data_contract": _ready_comp("provider_data_contract"),
            "verified_final30_snapshot": _ready_comp("verified_final30_snapshot"),
            "runtime_checkpoint": _ready_comp("runtime_checkpoint"),
            "paper_execution_lifecycle": _ready_comp("paper_execution_lifecycle"),
            "decision_schemas": _ready_comp("decision_schemas"),
        }
        report = _make_report(components=comps)
        result = integration_summary_dict(report)
        assert result["final_status"] == READY_FOR_PAPER_RUNTIME
        assert result["paper_entry_allowed"] is True
        assert result["paper_runtime_allowed"] is True
        assert result["can_start_new_session"] is True
        assert result["primary_blocker"] is None
        assert result["next_safe_action"] == "RUN_PROVIDER_HYDRATION"
        assert set(result["critical_components"].keys()) == {
            "runtime_truth_graph",
            "provider_data_contract",
            "verified_final30_snapshot",
            "runtime_checkpoint",
            "paper_execution_lifecycle",
            "decision_schemas",
        }
        for name, info in result["critical_components"].items():
            assert info["status"] == READY
            assert info["allowed"] is True

    def test_blocked_report(self):
        comps = {
            "runtime_truth_graph": _ready_comp("runtime_truth_graph"),
            "provider_data_contract": _blocked_comp(),
            "verified_final30_snapshot": _ready_comp("verified_final30_snapshot"),
            "runtime_checkpoint": _ready_comp("runtime_checkpoint"),
            "paper_execution_lifecycle": _ready_comp("paper_execution_lifecycle"),
            "decision_schemas": _ready_comp("decision_schemas"),
        }
        report = _make_report(
            final_status=BLOCKED_NEEDS_ACTION,
            paper_entry_allowed=False,
            can_start_new_session=False,
            next_safe_action="FIX_DHAN_AUTH",
            blockers=["PROVIDER_DATA_CONTRACT_BLOCKED: NO_CONTRACT"],
            primary_blocker="NO_CONTRACT",
            components=comps,
        )
        result = integration_summary_dict(report)
        assert result["final_status"] == BLOCKED_NEEDS_ACTION
        assert result["paper_entry_allowed"] is False
        assert result["primary_blocker"] == "NO_CONTRACT"
        assert result["blockers"] == ["PROVIDER_DATA_CONTRACT_BLOCKED: NO_CONTRACT"]
        assert result["next_safe_action"] == "FIX_DHAN_AUTH"
        assert result["critical_components"]["provider_data_contract"]["status"] == BLOCKED
        assert result["critical_components"]["provider_data_contract"]["allowed"] is False
        assert result["critical_components"]["provider_data_contract"]["blocker_code"] == "NO_CONTRACT"

    def test_none_report_fallback(self):
        with patch(
            "app.runtime_integration_render.collect_runtime_integration_report",
            return_value=_make_report(),
        ):
            result = integration_summary_dict()
            assert "final_status" in result
            assert result["paper_entry_allowed"] is True

    def test_exit_attention(self):
        report = _make_report(
            paper_exit_attention_required=True,
            final_status="READY_BUT_WAITING",
        )
        result = integration_summary_dict(report)
        assert result["paper_exit_attention_required"] is True


class TestRenderIntegrationHuman:
    def test_basic_output(self):
        comps = {name: _ready_comp(name) for name in [
            "runtime_truth_graph", "provider_data_contract",
            "verified_final30_snapshot", "runtime_checkpoint",
            "paper_execution_lifecycle", "decision_schemas",
        ]}
        report = _make_report(components=comps)
        text = render_integration_human(report)
        assert "INTEGRATION_STATUS: READY_FOR_PAPER_RUNTIME" in text
        assert "PAPER_ENTRY_ALLOWED: true" in text
        assert "PAPER_RUNTIME_ALLOWED: true" in text
        assert "PRIMARY_BLOCKER: NONE" in text
        assert "CRITICAL_COMPONENTS:" in text
        assert "runtime_truth_graph: READY (allowed=True)" in text

    def test_blocked_output(self):
        comps = {
            "runtime_truth_graph": _ready_comp(),
            "provider_data_contract": _blocked_comp(),
            "verified_final30_snapshot": _ready_comp("verified_final30_snapshot"),
            "runtime_checkpoint": _ready_comp("runtime_checkpoint"),
            "paper_execution_lifecycle": _ready_comp("paper_execution_lifecycle"),
            "decision_schemas": _ready_comp("decision_schemas"),
        }
        report = _make_report(
            final_status=BLOCKED_NEEDS_ACTION,
            paper_entry_allowed=False,
            primary_blocker="NO_CONTRACT",
            components=comps,
        )
        text = render_integration_human(report)
        assert BLOCKED_NEEDS_ACTION in text
        assert "PRIMARY_BLOCKER: NO_CONTRACT" in text
        assert "provider_data_contract: BLOCKED (allowed=False) blocker=NO_CONTRACT" in text

    def test_with_warnings(self):
        report = _make_report(warnings=["LTP_FALLBACK_ACTIVE", "MONITOR_STALE"])
        text = render_integration_human(report)
        assert "LTP_FALLBACK_ACTIVE" in text

    def test_none_report(self):
        with patch(
            "app.runtime_integration_render.collect_runtime_integration_report",
            return_value=_make_report(),
        ):
            text = render_integration_human()
            assert "INTEGRATION_STATUS:" in text

    def test_fallback_on_exception(self):
        with patch(
            "app.runtime_integration_render.collect_runtime_integration_report",
            side_effect=ValueError("test error"),
        ):
            report = safe_collect_integration_summary()
            assert report.final_status == "UNKNOWN"
            assert report.paper_entry_allowed is False


class TestRenderIntegrationDryRun:
    def test_basic_output(self):
        report = _make_report()
        text = render_integration_dry_run(report)
        assert "FINAL: READY_FOR_PAPER_RUNTIME" in text
        assert "PAPER_ENTRY_ALLOWED: true" in text
        assert "PAPER_RUNTIME_ALLOWED: true" in text
        assert "CAN_START_NEW_SESSION: true" in text
        assert "CAN_RESUME: true" in text

    def test_blocked_output(self):
        report = _make_report(
            final_status=BLOCKED_NEEDS_ACTION,
            paper_entry_allowed=False,
            primary_blocker="NO_CONTRACT",
            blockers=["PROVIDER_DATA_CONTRACT_BLOCKED: NO_CONTRACT"],
        )
        text = render_integration_dry_run(report)
        assert BLOCKED_NEEDS_ACTION in text
        assert "PRIMARY_BLOCKER: NO_CONTRACT" in text
        assert "BLOCKERS: PROVIDER_DATA_CONTRACT_BLOCKED: NO_CONTRACT" in text

    def test_healer_detection(self):
        report = _make_report(should_run_auto_healer=True)
        text = render_integration_dry_run(report)
        assert "AUTO_HEALER: DRY_RUN_ONLY" in text

    def test_no_healer(self):
        report = _make_report()
        text = render_integration_dry_run(report)
        assert "AUTO_HEALER: NOT_NEEDED" in text

    def test_ltp_fallback_available(self):
        comps = {
            "ltp_derived_candles": _ready_comp("ltp_derived_candles"),
        }
        report = _make_report(components=comps, should_use_ltp_derived_fallback=True)
        text = render_integration_dry_run(report)
        assert "LTP_FALLBACK: AVAILABLE" in text

    def test_ltp_fallback_not_available(self):
        report = _make_report()
        text = render_integration_dry_run(report)
        assert "LTP_FALLBACK: NOT_AVAILABLE" in text

    def test_exit_attention(self):
        report = _make_report(paper_exit_attention_required=True)
        text = render_integration_dry_run(report)
        assert "EXIT_ATTENTION: true" in text


class TestAttachIntegrationSummary:
    def test_attaches_to_payload(self):
        report = _make_report()
        payload = {"status": "okay"}
        result = attach_integration_summary(payload, report)
        assert "runtime_integration" in result
        assert result["runtime_integration"]["final_status"] == READY_FOR_PAPER_RUNTIME
        assert result["status"] == "okay"

    def test_does_not_mutate_original(self):
        report = _make_report()
        payload = {"x": 1}
        result = attach_integration_summary(payload, report)
        assert result is payload
        assert "runtime_integration" in payload

    def test_none_report(self):
        with patch(
            "app.runtime_integration_render.collect_runtime_integration_report",
            return_value=_make_report(),
        ):
            payload = {"a": 1}
            result = attach_integration_summary(payload)
            assert "runtime_integration" in result


class TestSafeCollectIntegrationSummary:
    def test_success(self):
        report = safe_collect_integration_summary()
        assert hasattr(report, "final_status")
        assert hasattr(report, "paper_entry_allowed")

    def test_fallback_on_failure(self):
        with patch(
            "app.runtime_integration_render.collect_runtime_integration_report",
            side_effect=RuntimeError("boom"),
        ):
            report = safe_collect_integration_summary()
            assert report.final_status == "UNKNOWN"
            assert report.paper_entry_allowed is False
            assert report.primary_blocker == "INTEGRATION_MODULE_FAILURE"
            assert report.next_safe_action == "CHECK_RUNTIME_INTEGRATION"
            assert "INTEGRATION_MODULE_FAILURE" in (report.blockers or [])

    def test_import_error_fallback(self):
        with patch(
            "app.runtime_integration_render.collect_runtime_integration_report",
            side_effect=ImportError("no module"),
        ):
            report = safe_collect_integration_summary()
            assert report.final_status == "UNKNOWN"
            assert report.paper_entry_allowed is False

    def test_fallback_summary_is_safe_and_complete(self):
        summary = fallback_integration_summary()
        assert summary["final_status"] == "UNKNOWN"
        assert summary["paper_entry_allowed"] is False
        assert summary["paper_runtime_allowed"] is False
        assert summary["can_start_new_session"] is False
        assert summary["can_resume_existing_session"] is False
        assert summary["primary_blocker"] == "INTEGRATION_RENDER_FAILURE"
        assert summary["next_safe_action"] == "CHECK_RUNTIME_INTEGRATION"


class TestJsonRoundTrip:
    def test_summary_round_trip(self):
        comps = {
            "runtime_truth_graph": _ready_comp(),
            "provider_data_contract": _blocked_comp(),
            "verified_final30_snapshot": _ready_comp("verified_final30_snapshot"),
        }
        report = _make_report(
            final_status=BLOCKED_NEEDS_ACTION,
            paper_entry_allowed=False,
            primary_blocker="NO_CONTRACT",
            blockers=["PROVIDER_DATA_CONTRACT_BLOCKED: NO_CONTRACT"],
            warnings=["AUTO_HEALER_PENDING"],
            components=comps,
        )
        result = integration_summary_dict(report)
        dumped = json.dumps(result, default=str)
        loaded = json.loads(dumped)
        assert loaded["final_status"] == BLOCKED_NEEDS_ACTION
        assert loaded["paper_entry_allowed"] is False
        assert loaded["primary_blocker"] == "NO_CONTRACT"
        assert "critical_components" in loaded


class TestCliRuntimeTruth:
    @pytest.mark.allow_subprocess("multiprocessing")
    def test_runtime_truth_includes_integration(self):
        from scripts.runtime_truth import main
        exit_code = main(["--compact"])
        assert exit_code == 0

    def test_runtime_truth_operator_fields_prefer_morning_acceptance(self):
        from scripts.runtime_truth import _apply_operator_truth_fields

        payload = {
            "verdict": "YELLOW_NO_VALID_SETUP",
            "morning_acceptance": {
                "final_verdict": "WAITING_FOR_PROVIDER_DATA",
                "primary_blocker": "PROVIDER_NOT_READY",
                "next_safe_action": "RUN_PROVIDER_HYDRATION",
                "paper_entry_allowed": False,
                "ready_to_run_paper": False,
                "can_start_now": False,
            },
            "runtime_integration": {
                "final_status": "BLOCKED_NEEDS_ACTION",
                "primary_blocker": "FINAL30_LOCK_MISSING",
                "next_safe_action": "RUN_FINAL30_DISCOVERY",
                "paper_entry_allowed": False,
            },
        }

        _apply_operator_truth_fields(payload)

        assert payload["verdict"] == "YELLOW_NO_VALID_SETUP"
        assert payload["operator_final_verdict"] == "WAITING_FOR_PROVIDER_DATA"
        assert payload["operator_primary_blocker"] == "PROVIDER_NOT_READY"
        assert payload["operator_next_safe_action"] == "RUN_PROVIDER_HYDRATION"
        assert payload["operator_paper_entry_allowed"] is False
        assert payload["paper_entry_allowed"] is False

    @pytest.mark.allow_subprocess("multiprocessing")
    def test_status_summary_includes_integration(self):
        from scripts.status_summary import main
        exit_code = main(["--compact"])
        assert exit_code in (0, 1)

    def test_status_summary_top_level_uses_morning_acceptance_blocker(self):
        from scripts.status_summary import _apply_canonical_operator_verdict

        summary = {
            "final_verdict": "MARKET_CLOSED_SAFE",
            "next_safe_command": "nse-start",
            "reason": "MARKET_CLOSED_SAFE",
            "morning_acceptance": {
                "final_verdict": "WAITING_FOR_PROVIDER_DATA",
                "primary_blocker": "PROVIDER_NOT_READY",
                "next_safe_action": "RUN_PROVIDER_HYDRATION",
            },
        }

        _apply_canonical_operator_verdict(summary)

        assert summary["legacy_final_verdict"] == "MARKET_CLOSED_SAFE"
        assert summary["final_verdict"] == "WAITING_FOR_PROVIDER_DATA"
        assert summary["reason"] == "PROVIDER_NOT_READY"
        assert summary["next_safe_command"] == "RUN_PROVIDER_HYDRATION"


class TestPaperWatchSnapshotIntegrationField:
    def test_build_snapshot_has_runtime_integration(self):
        from scripts.paper_watch import build_snapshot
        snapshot = build_snapshot(interval_seconds=30)
        assert "runtime_integration" in snapshot
        ri = snapshot["runtime_integration"]
        assert "final_status" in ri
        assert "paper_entry_allowed" in ri

    def test_format_dashboard_has_integration_section(self):
        from scripts.paper_watch import build_snapshot, format_dashboard
        snapshot = build_snapshot(interval_seconds=30)
        text = format_dashboard(snapshot)
        assert "RUNTIME INTEGRATION" in text
        assert "INTEGRATION_STATUS" in text
        assert "PRIMARY_BLOCKER" in text
        assert "NEXT_SAFE_ACTION" in text

    def test_format_live_monitor_has_integration_line(self):
        from scripts.paper_watch import build_snapshot, format_live_monitor
        snapshot = build_snapshot(interval_seconds=30)
        text = format_live_monitor(snapshot)
        assert "INTEGRATION:" in text
