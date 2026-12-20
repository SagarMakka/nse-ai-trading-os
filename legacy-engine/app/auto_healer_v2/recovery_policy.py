from __future__ import annotations

from enum import Enum

from app.auto_healer_v2.io import read_state, state_path
from app.auto_healer_v2.schemas import HealContext, PolicyDecision
from app.auto_healer_v2.severity import HealingMode


class ActionCategory(str, Enum):
    PROVIDER_VALIDATION = "PROVIDER_VALIDATION"
    FINAL30_RECOVERY = "FINAL30_RECOVERY"
    SESSION_MUTATION = "SESSION_MUTATION"
    RISK_MUTATION = "RISK_MUTATION"
    STATE_REPAIR_WRITE = "STATE_REPAIR_WRITE"
    FORBIDDEN_EXTERNAL = "FORBIDDEN_EXTERNAL"


FLAG_BY_ACTION = {
    "HEAL_PROVIDER_WARMUP": "allow_provider_validation",
    "HEAL_FINAL30_CURRENT_DAY_LOCK": "allow_final30_recovery",
    "HEAL_SCANNER_STALE_OR_MISSING_DATA": "allow_provider_validation",
    "HEAL_SESSION_CYCLE_STUCK": "allow_session_restart",
    "HEAL_CANONICAL_SESSION_MISSING": "allow_session_restart",
    "HEAL_FALSE_POSITIVE_SL_BREACH": "allow_risk_lock_clear",
    "HEAL_CONFIRMED_SL_BREACH": "allow_strategy_cooldown",
    "HEAL_CLEAN_EOD_STATE": "allow_state_repair",
    "HEAL_STATE_FILE_CORRUPT": "allow_state_repair",
}

FORBIDDEN_ALWAYS = {"SOURCE_PATCH", "DHAN_TOKEN_UPDATE", "BROKER_CALL"}

ACTION_CATEGORY = {
    "SOURCE_PATCH": ActionCategory.FORBIDDEN_EXTERNAL,
    "DHAN_TOKEN_UPDATE": ActionCategory.FORBIDDEN_EXTERNAL,
    "BROKER_CALL": ActionCategory.FORBIDDEN_EXTERNAL,
    "HEAL_PROVIDER_WARMUP": ActionCategory.PROVIDER_VALIDATION,
    "HEAL_PROVIDER_REFRESH": ActionCategory.PROVIDER_VALIDATION,
    "HEAL_FINAL30_CURRENT_DAY_LOCK": ActionCategory.FINAL30_RECOVERY,
    "HEAL_SCANNER_STALE_OR_MISSING_DATA": ActionCategory.PROVIDER_VALIDATION,
    "HEAL_SESSION_CYCLE_STUCK": ActionCategory.SESSION_MUTATION,
    "HEAL_CANONICAL_SESSION_MISSING": ActionCategory.SESSION_MUTATION,
    "HEAL_FALSE_POSITIVE_SL_BREACH": ActionCategory.RISK_MUTATION,
    "HEAL_CONFIRMED_SL_BREACH": ActionCategory.RISK_MUTATION,
    "HEAL_CLEAN_EOD_STATE": ActionCategory.STATE_REPAIR_WRITE,
    "HEAL_STATE_FILE_CORRUPT": ActionCategory.STATE_REPAIR_WRITE,
}


class RecoveryPolicy:
    def is_allowed(self, action_id: str, context: HealContext, mode: HealingMode) -> PolicyDecision:
        if action_id in FORBIDDEN_ALWAYS:
            return PolicyDecision(False, mode, f"{action_id} is unconditionally forbidden")
        category = ACTION_CATEGORY.get(action_id)
        if mode == HealingMode.OBSERVE_ONLY:
            return PolicyDecision(False, mode, "observe-only mode")
        if mode == HealingMode.BLOCK_AND_ESCALATE:
            if category == ActionCategory.STATE_REPAIR_WRITE:
                return PolicyDecision(False, mode, "state repair writes denied in block-and-escalate mode")
            return PolicyDecision(False, mode, "block-and-escalate mode")
        flag = FLAG_BY_ACTION.get(action_id)
        if flag and not bool(getattr(context.config, flag)):
            return PolicyDecision(False, mode, f"{flag} disabled")
        if category == ActionCategory.STATE_REPAIR_WRITE:
            ok, reason = _state_repair_write_preconditions(action_id, context)
            if not ok:
                return PolicyDecision(False, mode, reason)
        if action_id == "HEAL_CANONICAL_SESSION_MISSING" and context.config.operator_mode == "repair-only" and not context.config.operator_approval_granted:
            return PolicyDecision(False, HealingMode.OPERATOR_APPROVAL_REQUIRED, "operator approval required", f"nse-auto-healer --approve-action {action_id} --run-id {context.run_id}")
        return PolicyDecision(True, mode, "allowed")


def _state_repair_write_preconditions(action_id: str, context: HealContext) -> tuple[bool, str]:
    safety = read_state(state_path(context, "safety", "safety_state.json"), {})
    if str(safety.get("trading_mode", "PAPER")).upper() != "PAPER":
        return False, "state repair requires PAPER mode"
    if bool(safety.get("live_order_enabled")) or bool(safety.get("allow_live_trading")):
        return False, "state repair denied while live flags are unsafe"
    if bool(safety.get("real_broker_order_path_called")):
        return False, "state repair denied after broker order route was called"
    open_positions = _open_positions_count(context)
    if open_positions > 0:
        return False, "state repair writes denied while open positions exist"
    if action_id == "HEAL_CLEAN_EOD_STATE" and str(context.market_state or "").upper() in {"MARKET_OPEN", "OPEN", "MARKET_OPEN_READY", "MARKET_OPEN_HYDRATING"}:
        return False, "EOD cleanup denied during market-open runtime"
    return True, "state repair write preconditions passed"


def _open_positions_count(context: HealContext) -> int:
    positions = read_state(state_path(context, "positions", "positions.json"), [])
    if isinstance(positions, list):
        return sum(1 for row in positions if isinstance(row, dict) and str(row.get("status", "")).upper() == "OPEN")
    if isinstance(positions, dict):
        return int(positions.get("open_positions_count") or positions.get("open_position_count") or 0)
    return 0
