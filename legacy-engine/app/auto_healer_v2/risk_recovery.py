from __future__ import annotations

import time
from datetime import datetime, timedelta

from app.auto_healer_v2.io import read_state, state_path, write_state
from app.auto_healer_v2.recovery_actions import RecoveryAction, already_complete, result
from app.auto_healer_v2.schemas import HealContext, VerificationResult
from app.auto_healer_v2.severity import Severity
from app.auto_healer_v2.verification import verify_action


class HealFalsePositiveSlBreach(RecoveryAction):
    action_id = "HEAL_FALSE_POSITIVE_SL_BREACH"
    allowed_severities = [Severity.MINOR, Severity.MAJOR]
    requires_operator_approval = False

    def preconditions_met(self, context: HealContext) -> tuple[bool, str]:
        state = read_state(state_path(context, "risk", "risk_state.json"), {})
        tol = float(state.get("sl_breach_tolerance_pct") or 0.02)
        planned = float(state.get("planned_max_loss_rs") or 0)
        return (
            state.get("sl_breach_detected") is True
            and float(state.get("sl_breach_amount_rs") or 0) <= planned * tol
            and float(state.get("actual_session_loss_rs") or 0) <= planned * (1 + tol)
            and state.get("price_direction_confirms_sl_breach") is False
            and state.get("breach_confirmed_by_live_price") is False
            and context.config.allow_risk_lock_clear
        ), "false-positive SL breach clear check"

    def forbidden_conditions_present(self, context: HealContext) -> tuple[bool, str]:
        forbidden, reason = super().forbidden_conditions_present(context)
        if forbidden:
            return forbidden, reason
        ok, reason = self.preconditions_met(context)
        return (not ok), reason

    def execute(self, context: HealContext):
        done = already_complete(self.action_id, context)
        if done:
            return done
        started = time.monotonic()
        if context.is_dry_run:
            return result(self.action_id, "SKIPPED", "dry-run false SL clear", started)
        path = state_path(context, "risk", "risk_state.json")
        state = read_state(path, {})
        record = {
            "incident_type": "FALSE_POSITIVE",
            "original_breach_amount": state.get("sl_breach_amount_rs"),
            "original_session_loss": state.get("actual_session_loss_rs"),
            "cleared_at": datetime.now().isoformat(),
            "cleared_by": "AUTO_HEALER_V2",
        }
        state.setdefault("breach_audit", []).append(record)
        state["sl_breach_detected"] = False
        state["blocked_new_entries_due_to_sl_breach"] = False
        state["previous_session_risk"] = False
        write_state(path, state)
        verification = self.verify(context)
        return result(self.action_id, "SUCCESS" if verification.passed else "FAILURE", "false positive SL lock cleared", started, verification)

    def verify(self, context: HealContext) -> VerificationResult:
        return verify_action(self.action_id, context)

    def rollback(self, context: HealContext) -> None:
        path = state_path(context, "risk", "risk_state.json")
        state = read_state(path, {})
        state["sl_breach_detected"] = True
        state["blocked_new_entries_due_to_sl_breach"] = True
        write_state(path, state)


class HealConfirmedSlBreach(RecoveryAction):
    action_id = "HEAL_CONFIRMED_SL_BREACH"
    allowed_severities = [Severity.CRITICAL, Severity.SAFETY_CRITICAL]
    requires_operator_approval = False

    def preconditions_met(self, context: HealContext) -> tuple[bool, str]:
        state = read_state(state_path(context, "risk", "risk_state.json"), {})
        tol = float(state.get("sl_breach_tolerance_pct") or 0.02)
        planned = float(state.get("planned_max_loss_rs") or 0)
        return state.get("breach_confirmed_by_live_price") is True or float(state.get("actual_session_loss_rs") or 0) > planned * (1 + tol), "confirmed breach check"

    def execute(self, context: HealContext):
        done = already_complete(self.action_id, context)
        if done:
            return done
        started = time.monotonic()
        if context.is_dry_run:
            return result(self.action_id, "SKIPPED", "dry-run confirmed SL handling", started)
        path = state_path(context, "risk", "risk_state.json")
        state = read_state(path, {})
        state["entries_blocked"] = True
        state["block_reason"] = "CONFIRMED_SL_BREACH"
        state["strategy_cooldown_active"] = True
        state["cooldown_expires_at"] = (datetime.now() + timedelta(minutes=context.config.cooldown_duration_minutes)).isoformat()
        state["cooldown_reason"] = "CONFIRMED_SL_BREACH"
        write_state(path, state)
        report = context.config.reports_root / context.trading_date / "confirmed_sl_breach_replay.md"
        report.parent.mkdir(parents=True, exist_ok=True)
        report.write_text("# Confirmed SL Breach Replay\n")
        verification = self.verify(context)
        return result(self.action_id, "SUCCESS" if verification.passed else "FAILURE", "confirmed SL breach blocked and cooled down", started, verification)

    def verify(self, context: HealContext) -> VerificationResult:
        return verify_action(self.action_id, context)
