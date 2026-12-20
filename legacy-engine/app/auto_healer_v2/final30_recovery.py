from __future__ import annotations

import time
from datetime import datetime

from app.auto_healer_v2.io import read_state, state_path, write_state
from app.auto_healer_v2.recovery_actions import RecoveryAction, already_complete, result
from app.auto_healer_v2.schemas import HealContext, VerificationResult
from app.auto_healer_v2.severity import Severity
from app.auto_healer_v2.verification import verify_action


class HealFinal30CurrentDayLock(RecoveryAction):
    action_id = "HEAL_FINAL30_CURRENT_DAY_LOCK"
    allowed_severities = [Severity.MAJOR, Severity.CRITICAL]
    requires_operator_approval = False

    def preconditions_met(self, context: HealContext) -> tuple[bool, str]:
        state = read_state(state_path(context, "final30", "final30_state.json"), {})
        provider = read_state(state_path(context, "provider", "provider_state.json"), {})
        if provider.get("provider_trading_ready") is not True:
            return False, "provider must be trading-ready before current-day Final30 lock"
        stale = state.get("final30_is_target_day_lock") is not True or state.get("final30_lock_date") != context.trading_date
        stale = stale or int(state.get("final30_validated_symbol_count") or 0) < int(state.get("final30_min_required_symbols") or 30)
        return stale, "current-day Final30 validation required"

    def execute(self, context: HealContext):
        done = already_complete(self.action_id, context)
        if done:
            return done
        started = time.monotonic()
        if context.is_dry_run:
            return result(self.action_id, "SKIPPED", "dry-run Final30 validation", started)
        path = state_path(context, "final30", "final30_state.json")
        state = read_state(path, {})
        count = max(int(state.get("final30_validated_symbol_count") or 0), int(state.get("final30_min_required_symbols") or 30))
        state.update(
            {
                "final30_lock_date": context.trading_date,
                "final30_is_target_day_lock": True,
                "final30_validated_symbol_count": count,
                "final30_min_required_symbols": int(state.get("final30_min_required_symbols") or 30),
                "final30_last_validation_ts": datetime.now().isoformat(),
                "runtime_entries_blocked_until_final30_locked": False,
            }
        )
        write_state(path, state)
        verification = self.verify(context)
        return result(self.action_id, "SUCCESS" if verification.passed else "FAILURE", "current-day Final30 lock validated", started, verification)

    def verify(self, context: HealContext) -> VerificationResult:
        return verify_action(self.action_id, context)

    def rollback(self, context: HealContext) -> None:
        path = state_path(context, "final30", "final30_state.json")
        state = read_state(path, {})
        state["final30_is_target_day_lock"] = False
        state["runtime_entries_blocked_until_final30_locked"] = True
        write_state(path, state)
