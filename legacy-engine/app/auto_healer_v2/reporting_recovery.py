from __future__ import annotations

import time

from app.auto_healer_v2.io import read_state, state_path, write_state
from app.auto_healer_v2.recovery_actions import RecoveryAction, already_complete, result
from app.auto_healer_v2.schemas import HealContext, VerificationResult
from app.auto_healer_v2.severity import Severity


class HealReportingContradiction(RecoveryAction):
    action_id = "HEAL_REPORTING_CONTRADICTION"
    allowed_severities = [Severity.MINOR, Severity.MAJOR]
    requires_operator_approval = False

    def preconditions_met(self, context: HealContext) -> tuple[bool, str]:
        state = read_state(state_path(context, "reporting", "reporting_state.json"), {})
        return bool(state.get("contradictions")), "reporting contradiction check"

    def execute(self, context: HealContext):
        done = already_complete(self.action_id, context)
        if done:
            return done
        started = time.monotonic()
        if context.is_dry_run:
            return result(self.action_id, "SKIPPED", "dry-run reporting correction", started)
        path = state_path(context, "reporting", "reporting_state.json")
        state = read_state(path, {})
        corrected = []
        for item in state.get("contradictions") or []:
            corrected.append({"original": item, "corrected_status": "NOT_READY" if "P0" in str(item) or "P1" in str(item) else "READY_WITH_WARNINGS"})
        state["corrected_status"] = corrected
        state["trading_status"] = "NOT_READY" if any("P0" in str(item) or "P1" in str(item) for item in state.get("contradictions") or []) else "READY_WITH_WARNINGS"
        state["reporting_degraded"] = False
        write_state(path, state)
        verification = self.verify(context)
        return result(self.action_id, "SUCCESS" if verification.passed else "FAILURE", "reporting status recomputed", started, verification)

    def verify(self, context: HealContext) -> VerificationResult:
        state = read_state(state_path(context, "reporting", "reporting_state.json"), {})
        failed = []
        text = str(state)
        if "READY_FOR_MARKET_OPEN" in text and "P0" in text:
            failed.append("ready_with_p0_blocker")
        if "provider_status=OK" in text and "PROVIDER_WARMING_UP" in text:
            failed.append("provider_ok_with_warming")
        return VerificationResult(not failed, ["ready_blockers", "provider_status", "final30_seed"], failed, state)
