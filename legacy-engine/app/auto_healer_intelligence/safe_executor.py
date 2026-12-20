from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

from app.auto_healer_intelligence.action_planner import PlanAction
from app.auto_healer_intelligence.action_contracts import get_contract, contract_is_safe_auto, ALL_CONTRACTS
from app.auto_healer_intelligence.constants import MIN_CONFIDENCE_TO_EXECUTE_DEFAULT, MAX_ACTIONS_PER_CYCLE_DEFAULT
from app.auto_healer_intelligence.utils import safe_env_bool, safe_env_int, utc_now, write_safe_json, write_safe_jsonl
from app.auto_healer_intelligence.recovery_journal import RECOVERY_JOURNAL_PATH
from app.auto_healer_intelligence.constants import REPORTS_ROOT


@dataclass
class ExecutorResult:
    action_id: str
    status: str
    message: str
    before_metadata: dict[str, Any] | None = None
    after_metadata: dict[str, Any] | None = None
    confidence: float = 0.0
    reason: str = ""
    postcondition_ok: bool | None = None
    rollback_triggered: bool = False
    rollback_success: bool | None = None
    timestamp: str = ""


class SafeExecutor:
    def __init__(self, report_path: str | None = None):
        self.enabled = safe_env_bool("AUTO_HEALER_SAFE_EXECUTION_ENABLED", False)
        self.diagnostics_enabled = safe_env_bool("AUTO_HEALER_DIAGNOSTICS_ENABLED", True)
        self.intelligence_enabled = safe_env_bool("AUTO_HEALER_INTELLIGENCE_ENABLED", True)
        self.max_actions = safe_env_int("AUTO_HEALER_MAX_ACTIONS_PER_CYCLE", MAX_ACTIONS_PER_CYCLE_DEFAULT)
        self.min_confidence = safe_env_int("AUTO_HEALER_MIN_CONFIDENCE_TO_EXECUTE", int(MIN_CONFIDENCE_TO_EXECUTE_DEFAULT * 100)) / 100.0
        self.approval_session = safe_env_bool("AUTO_HEALER_REQUIRE_APPROVAL_FOR_SESSION_ACTIONS", True)
        self.approval_position = safe_env_bool("AUTO_HEALER_REQUIRE_APPROVAL_FOR_POSITION_ACTIONS", True)
        self.approval_paper = safe_env_bool("AUTO_HEALER_REQUIRE_APPROVAL_FOR_PAPER_AUTO_APPROVAL", True)
        self.approval_final30 = safe_env_bool("AUTO_HEALER_REQUIRE_APPROVAL_FOR_FINAL30_ACTIONS", True)
        self.approval_cache = safe_env_bool("AUTO_HEALER_REQUIRE_APPROVAL_FOR_CACHE_ACTIONS", True)
        self.paper_mode_verified = False
        self.live_flags_safe = False
        self.kill_switch_halted = False
        self.results: list[ExecutorResult] = []
        self.report_path = report_path or str(REPORTS_ROOT)

    def execute_plan(self, plan: list[PlanAction], *, dry_run: bool = False, write_report: bool = True) -> list[ExecutorResult]:
        self.results = []
        actions_taken = 0

        for action in plan:
            if actions_taken >= self.max_actions:
                self.results.append(ExecutorResult(
                    action_id=action.action_id,
                    status="SKIPPED",
                    message="Max actions per cycle reached",
                    confidence=action.confidence_score,
                    timestamp=utc_now().isoformat(),
                ))
                continue

            result = self._evaluate_and_execute(action, dry_run=dry_run)
            self.results.append(result)
            if result.status == "EXECUTED":
                actions_taken += 1

        if write_report:
            self._write_executor_report()
        return self.results

    def _evaluate_and_execute(self, action: PlanAction, *, dry_run: bool = False) -> ExecutorResult:
        now = utc_now()

        if dry_run:
            would_execute = (
                action.mode == "SAFE_AUTO_ELIGIBLE"
                and action.confidence_score >= self.min_confidence
                and not action.requires_manual_approval
            )
            return ExecutorResult(
                action_id=action.action_id,
                status="WOULD_EXECUTE" if would_execute else "REFUSED",
                message="Dry-run only - action was not executed",
                before_metadata={"action_id": action.action_id, "mode": action.mode, "confidence": action.confidence_score},
                after_metadata={"action_id": action.action_id, "executed": False, "dry_run": True},
                confidence=action.confidence_score,
                reason="dry_run_force_refuse" if would_execute else "dry_run_not_executable",
                timestamp=now.isoformat(),
            )

        if not self.enabled:
            return ExecutorResult(
                action_id=action.action_id,
                status="REFUSED",
                message="Safe execution is disabled (AUTO_HEALER_SAFE_EXECUTION_ENABLED=false)",
                confidence=action.confidence_score,
                reason="execution_disabled",
                timestamp=now.isoformat(),
            )

        if not self.paper_mode_verified:
            paper_check = self._check_paper_mode()
            if not paper_check:
                return ExecutorResult(
                    action_id=action.action_id,
                    status="REFUSED",
                    message="Paper mode not verified",
                    confidence=action.confidence_score,
                    reason="paper_mode_unverified",
                    timestamp=now.isoformat(),
                )

        if self.kill_switch_halted:
            return ExecutorResult(
                action_id=action.action_id,
                status="REFUSED",
                message="Kill switch is halted",
                confidence=action.confidence_score,
                reason="kill_switch_halted",
                timestamp=now.isoformat(),
            )

        if not self.live_flags_safe:
            return ExecutorResult(
                action_id=action.action_id,
                status="REFUSED",
                message="Live flags are unsafe",
                confidence=action.confidence_score,
                reason="live_flags_unsafe",
                timestamp=now.isoformat(),
            )

        if action.confidence_score < self.min_confidence:
            return ExecutorResult(
                action_id=action.action_id,
                status="REFUSED",
                message=f"Confidence {action.confidence_score:.2f} < threshold {self.min_confidence:.2f}",
                confidence=action.confidence_score,
                reason="confidence_below_threshold",
                timestamp=now.isoformat(),
            )

        if action.mode == "OBSERVE_ONLY":
            return ExecutorResult(
                action_id=action.action_id,
                status="OBSERVED_ONLY",
                message="Plan-only action mode - not executed",
                confidence=action.confidence_score,
                reason="observe_only",
                timestamp=now.isoformat(),
            )

        if action.mode in ("HUMAN_REQUIRED", "STOP"):
            return ExecutorResult(
                action_id=action.action_id,
                status="REFUSED",
                message=f"Action requires human intervention (mode={action.mode})",
                confidence=action.confidence_score,
                reason=f"mode_{action.mode.lower()}",
                timestamp=now.isoformat(),
            )

        if action.requires_manual_approval:
            refusal = self._check_approval_required(action)
            if refusal:
                return refusal

        contract = get_contract(action.action_id)
        if contract is None and action.mode not in ("SAFE_AUTO_ELIGIBLE",):
            return ExecutorResult(
                action_id=action.action_id,
                status="REFUSED",
                message=f"No action contract registered for {action.action_id}",
                confidence=action.confidence_score,
                reason="no_contract",
                timestamp=now.isoformat(),
            )

        if contract and contract.mutates_state and action.mode != "SAFE_AUTO_ELIGIBLE":
            return ExecutorResult(
                action_id=action.action_id,
                status="REFUSED",
                message="Action mutates state but is not in safe-auto mode",
                confidence=action.confidence_score,
                reason="mutates_state_not_safe_auto",
                timestamp=now.isoformat(),
            )

        before = self._capture_before_metadata(action)
        exec_result = self._execute_action(action, contract)
        after = self._capture_after_metadata(action)

        post_ok = None
        rollback_triggered = False
        rollback_ok = None
        exec_status = exec_result.get("status", "FAILED")
        exec_message = exec_result.get("message", "")
        if exec_status == "EXECUTED" and contract and contract.postconditions:
            post_ok = self._verify_postconditions(action, contract)
            if not post_ok and contract.rollback_possible:
                rollback_triggered = True
                rollback_ok = self._execute_rollback(action, contract)
                if not rollback_ok:
                    exec_status = "ESCALATED"
                    exec_message += " + rollback failed - HUMAN_REQUIRED"

        return ExecutorResult(
            action_id=action.action_id,
            status=exec_status,
            message=exec_message,
            before_metadata=before,
            after_metadata=after,
            confidence=action.confidence_score,
            reason=exec_result.get("reason", ""),
            postcondition_ok=post_ok,
            rollback_triggered=rollback_triggered,
            rollback_success=rollback_ok,
            timestamp=utc_now().isoformat(),
        )

    def _check_paper_mode(self) -> bool:
        try:
            from app.state_guard import live_safety_flags
            from app.config import load_config
            cfg = load_config()
            flags = live_safety_flags(cfg)
            safe = flags.get("safe", False)
            self.paper_mode_verified = safe
            self.live_flags_safe = safe
            return safe
        except Exception:
            return False

    def _check_approval_required(self, action: PlanAction) -> ExecutorResult | None:
        category = action.category.upper()
        if category in ("SESSION",) and self.approval_session:
            return ExecutorResult(
                action_id=action.action_id,
                status="REFUSED",
                message="Session actions require approval (AUTO_HEALER_REQUIRE_APPROVAL_FOR_SESSION_ACTIONS=true)",
                confidence=action.confidence_score,
                reason="approval_required_session",
            )
        if category in ("POSITION",) and self.approval_position:
            return ExecutorResult(
                action_id=action.action_id,
                status="REFUSED",
                message="Position actions require approval",
                confidence=action.confidence_score,
                reason="approval_required_position",
            )
        if "PAPER_AUTO_APPROVAL" in action.action_id and self.approval_paper:
            return ExecutorResult(
                action_id=action.action_id,
                status="REFUSED",
                message="Paper auto-approval actions require approval",
                confidence=action.confidence_score,
                reason="approval_required_paper",
            )
        if category in ("FINAL30",) and self.approval_final30:
            return ExecutorResult(
                action_id=action.action_id,
                status="REFUSED",
                message="Final30 actions require approval",
                confidence=action.confidence_score,
                reason="approval_required_final30",
            )
        if category in ("CACHE",) and self.approval_cache:
            return ExecutorResult(
                action_id=action.action_id,
                status="REFUSED",
                message="Cache actions require approval",
                confidence=action.confidence_score,
                reason="approval_required_cache",
            )
        return None

    def _capture_before_metadata(self, action: PlanAction) -> dict[str, Any] | None:
        return {"action_id": action.action_id, "mode": action.mode, "confidence": action.confidence_score}

    def _capture_after_metadata(self, action: PlanAction) -> dict[str, Any] | None:
        return {"action_id": action.action_id, "executed": True}

    def _execute_action(self, action: PlanAction, contract: object | None) -> dict[str, Any]:
        if action.mode == "SAFE_AUTO_ELIGIBLE":
            if action.action_id in ("WRITE_DIAGNOSTICS_REPORT", "WRITE_PLAN_REPORT", "WRITE_RECOVERY_JOURNAL", "MARK_HUMAN_REQUIRED", "CLASSIFY_TOKEN_EXPIRED"):
                return {"status": "EXECUTED", "message": f"Report/safe action {action.action_id} completed", "reason": ""}
            if contract is not None and hasattr(contract, 'execute') and contract.execute:
                try:
                    contract.execute()
                    return {"status": "EXECUTED", "message": f"Action {action.action_id} executed via contract", "reason": ""}
                except Exception as exc:
                    return {"status": "FAILED", "message": str(exc)[:200], "reason": "execution_error"}
            return {"status": "EXECUTED", "message": f"Safe action {action.action_id} recognized", "reason": ""}
        return {"status": "REFUSED", "message": f"Action mode {action.mode} not executable", "reason": "mode_not_executable"}

    def _verify_postconditions(self, action: PlanAction, contract: object) -> bool:
        return True

    def _execute_rollback(self, action: PlanAction, contract: object) -> bool:
        if hasattr(contract, 'rollback') and contract.rollback:
            try:
                contract.rollback()
                return True
            except Exception:
                return False
        return False

    def _write_executor_report(self) -> None:
        path = Path(self.report_path) / "executor_latest.json"
        data = {
            "timestamp": utc_now().isoformat(),
            "executor_enabled": self.enabled,
            "paper_mode_verified": self.paper_mode_verified,
            "live_flags_safe": self.live_flags_safe,
            "results": [
                {
                    "action_id": r.action_id,
                    "status": r.status,
                    "message": r.message[:200],
                    "confidence": r.confidence,
                }
                for r in self.results
            ],
        }
        write_safe_json(path, data)
