from __future__ import annotations

import time
from abc import ABC, abstractmethod
from datetime import datetime

from app.auto_healer_v2.schemas import ActionResult, EscalationRecord, HealContext, VerificationResult
from app.auto_healer_v2.severity import Severity


class RecoveryAction(ABC):
    action_id: str
    allowed_severities: list[Severity]
    requires_operator_approval: bool
    is_forbidden: bool = False

    def __init__(self, timeout_seconds: int):
        self.timeout_seconds = timeout_seconds

    @abstractmethod
    def preconditions_met(self, context: HealContext) -> tuple[bool, str]:
        raise NotImplementedError

    def forbidden_conditions_present(self, context: HealContext) -> tuple[bool, str]:
        safety = _safety_state(context)
        if safety.get("trading_mode", "PAPER") != "PAPER":
            return True, "trading_mode is not PAPER"
        if bool(safety.get("live_order_enabled")) or bool(safety.get("allow_live_trading")):
            return True, "live trading flags are unsafe"
        if bool(safety.get("real_broker_order_path_called")):
            return True, "broker order path was called"
        return False, ""

    @abstractmethod
    def execute(self, context: HealContext) -> ActionResult:
        raise NotImplementedError

    @abstractmethod
    def verify(self, context: HealContext) -> VerificationResult:
        raise NotImplementedError

    def rollback(self, context: HealContext) -> None:
        return None

    def escalate(self, context: HealContext, failure_reason: str) -> EscalationRecord:
        return EscalationRecord(self.action_id, failure_reason, Severity.MAJOR, None, datetime.now())

    def _already_complete(self) -> ActionResult | None:
        return None


def already_complete(action_id: str, context: HealContext) -> ActionResult | None:
    if action_id in context.completed_actions:
        return ActionResult(action_id, "ALREADY_COMPLETE", "action already completed this cycle", datetime.now(), 0.0, None)
    return None


def result(action_id: str, status: str, message: str, started: float, verification: VerificationResult | None = None, approval_command: str | None = None) -> ActionResult:
    return ActionResult(action_id, status, message, datetime.now(), round(time.monotonic() - started, 4), verification, approval_command)


def _safety_state(context: HealContext) -> dict:
    path = context.state_files.get("safety")
    if not path or not path.exists():
        return {"trading_mode": "PAPER", "live_order_enabled": False, "allow_live_trading": False, "real_broker_order_path_called": False}
    import json

    try:
        return json.loads(path.read_text())
    except Exception:
        return {}
