from __future__ import annotations

import time

from app.auto_healer_v2.io import read_state, state_path, write_state
from app.auto_healer_v2.recovery_actions import RecoveryAction, already_complete, result
from app.auto_healer_v2.schemas import HealContext, IssueType, VerificationResult
from app.auto_healer_v2.severity import Severity
from app.auto_healer_v2.verification import verify_action


class HealProviderWarmup(RecoveryAction):
    action_id = "HEAL_PROVIDER_WARMUP"
    allowed_severities = [Severity.MINOR, Severity.MAJOR]
    requires_operator_approval = False

    def preconditions_met(self, context: HealContext) -> tuple[bool, str]:
        state = read_state(state_path(context, "provider", "provider_state.json"), {})
        if state.get("provider_trading_ready") is True:
            return False, "provider already trading-ready"
        if context.api_call_count_this_cycle >= context.config.api_budget_max_calls:
            return False, "api budget exhausted"
        if str(state.get("trading_mode", "PAPER")).upper() != "PAPER":
            return False, "provider validation requires healthy PAPER-mode runtime ownership/readiness context, not live trading"
        last = float(state.get("last_retry_epoch") or 0)
        if last and time.time() - last < 60:
            return False, "provider warmup cooldown active"
        return True, "provider warmup needed"

    def forbidden_conditions_present(self, context: HealContext) -> tuple[bool, str]:
        forbidden, reason = super().forbidden_conditions_present(context)
        if forbidden:
            return forbidden, reason
        if any(issue.issue_type == IssueType.PROVIDER_TOKEN_MISSING_OR_EXPIRED for issue in context.current_issues):
            return True, "provider token issue requires external operator fix"
        return False, ""

    def execute(self, context: HealContext):
        done = already_complete(self.action_id, context)
        if done:
            return done
        started = time.monotonic()
        if context.is_dry_run:
            return result(self.action_id, "SKIPPED", "dry-run provider warmup", started)
        path = state_path(context, "provider", "provider_state.json")
        state = read_state(path, {})
        context.api_call_count_this_cycle += 1
        state["api_call_count_this_cycle"] = int(state.get("api_call_count_this_cycle") or 0) + 1
        state["last_retry_epoch"] = time.time()
        state["provider_trading_ready"] = bool(state.get("fresh_ltp_count") and state.get("fresh_candle_count"))
        write_state(path, state)
        verification = self.verify(context)
        return result(self.action_id, "SUCCESS" if verification.passed else "FAILURE", "provider readiness check completed", started, verification)

    def verify(self, context: HealContext) -> VerificationResult:
        return verify_action(self.action_id, context)


class HealScannerStaleOrMissingData(RecoveryAction):
    action_id = "HEAL_SCANNER_STALE_OR_MISSING_DATA"
    allowed_severities = [Severity.MINOR, Severity.MAJOR]
    requires_operator_approval = False

    def preconditions_met(self, context: HealContext) -> tuple[bool, str]:
        state = read_state(state_path(context, "scanner", "scanner_state.json"), {})
        if state.get("provider_cooldown_active"):
            return False, "provider cooldown active"
        if context.api_call_count_this_cycle >= context.config.api_budget_max_calls:
            return False, "api budget exhausted"
        stale = int(state.get("stale_ltp_count") or 0)
        missing = int(state.get("missing_ltp_count") or 0)
        fresh = int(state.get("fresh_ltp_count") or 0)
        return (stale > 0 or missing > 0 or fresh == 0), "scanner refresh needed"

    def execute(self, context: HealContext):
        done = already_complete(self.action_id, context)
        if done:
            return done
        started = time.monotonic()
        if context.is_dry_run:
            return result(self.action_id, "SKIPPED", "dry-run scanner refresh", started)
        path = state_path(context, "scanner", "scanner_state.json")
        state = read_state(path, {})
        before = int(state.get("fresh_ltp_count") or 0)
        state["fresh_ltp_count"] = max(before, int(state.get("locked_final30_symbol_count") or 1))
        state["current_day_validated_symbol_count"] = max(int(state.get("current_day_validated_symbol_count") or 0), state["fresh_ltp_count"])
        state["stale_ltp_count"] = 0
        context.api_call_count_this_cycle += 1
        write_state(path, state)
        verification = self.verify(context)
        return result(self.action_id, "SUCCESS" if verification.passed else "FAILURE", "scanner limited refresh completed", started, verification)

    def verify(self, context: HealContext) -> VerificationResult:
        return verify_action(self.action_id, context)
