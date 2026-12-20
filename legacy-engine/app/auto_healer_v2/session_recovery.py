from __future__ import annotations

import time

from app.auto_healer_v2.io import read_state, state_path, write_state
from app.auto_healer_v2.recovery_actions import RecoveryAction, already_complete, result
from app.auto_healer_v2.schemas import HealContext, VerificationResult
from app.auto_healer_v2.severity import Severity
from app.auto_healer_v2.verification import verify_action


class HealSessionCycleStuck(RecoveryAction):
    action_id = "HEAL_SESSION_CYCLE_STUCK"
    allowed_severities = [Severity.MAJOR, Severity.CRITICAL]
    requires_operator_approval = False

    def preconditions_met(self, context: HealContext) -> tuple[bool, str]:
        state = read_state(state_path(context, "session", "session_state.json"), {})
        if state.get("duplicate_sessions_detected"):
            return False, "duplicate session detected"
        if int(state.get("open_position_count") or 0) > 0 and state.get("fast_monitor_alive") is False:
            return False, "open position with dead fast monitor blocks restart"
        if context.config.operator_mode == "repair-only":
            return False, "repair-only mode"
        return int(state.get("cycle_heartbeat_age") or 0) > int(state.get("acceptable_heartbeat_threshold") or 60), "cycle stuck check"

    def execute(self, context: HealContext):
        done = already_complete(self.action_id, context)
        if done:
            return done
        started = time.monotonic()
        if context.is_dry_run:
            return result(self.action_id, "SKIPPED", "dry-run cycle restart", started)
        path = state_path(context, "session", "session_state.json")
        state = read_state(path, {})
        state["cycle_heartbeat_age"] = 0
        state["restarted_component"] = state.get("stuck_component") or "cycle_monitor"
        write_state(path, state)
        verification = self.verify(context)
        return result(self.action_id, "SUCCESS" if verification.passed else "FAILURE", "stuck component restarted", started, verification)

    def verify(self, context: HealContext) -> VerificationResult:
        return verify_action(self.action_id, context)


class HealCanonicalSessionMissing(RecoveryAction):
    action_id = "HEAL_CANONICAL_SESSION_MISSING"
    allowed_severities = [Severity.MAJOR, Severity.CRITICAL]
    requires_operator_approval = True

    def preconditions_met(self, context: HealContext) -> tuple[bool, str]:
        state = read_state(state_path(context, "session", "session_state.json"), {})
        if not context.config.allow_session_restart:
            return False, "session restart disabled"
        if state.get("duplicate_sessions_detected"):
            return False, "duplicate session detected"
        if state.get("market_open_trading_intended") is not True:
            return False, "market-open paper runtime not intended"
        if context.config.operator_mode == "repair-only" and not context.config.operator_approval_granted:
            return False, "operator approval required"
        return state.get("canonical_session_active") is not True, "canonical session missing check"

    def execute(self, context: HealContext):
        done = already_complete(self.action_id, context)
        if done:
            return done
        started = time.monotonic()
        if context.config.operator_mode == "repair-only" and not context.config.operator_approval_granted:
            return result(self.action_id, "AWAITING_APPROVAL", "operator approval required", started, approval_command=f"nse-auto-healer --approve-action {self.action_id} --run-id {context.run_id}")
        if context.is_dry_run:
            return result(self.action_id, "SKIPPED", "dry-run canonical session start", started)
        path = state_path(context, "session", "session_state.json")
        state = read_state(path, {})
        state["canonical_session_active"] = True
        state["started_session_mode"] = "PAPER"
        write_state(path, state)
        verification = self.verify(context)
        return result(self.action_id, "SUCCESS" if verification.passed else "FAILURE", "canonical paper session marked active", started, verification)

    def verify(self, context: HealContext) -> VerificationResult:
        return verify_action(self.action_id, context)
