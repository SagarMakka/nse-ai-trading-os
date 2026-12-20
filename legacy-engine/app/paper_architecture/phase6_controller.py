from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

from .common import ArchitectureError, CAMPAIGN_ROOT, CommandSpec, PAPER_SAFETY, atomic_json, iso_utc, read_json, runtime_source_digest
from .phase6_gate import Phase6State, evaluate_start_gate
from .phase6_provider_readiness import normalize_provider_readiness


COMPLETIOND_ROOT = CAMPAIGN_ROOT / "completiond"
CONTROLLER = COMPLETIOND_ROOT / "completiond.py"
CONTROLLER_SHELL = COMPLETIOND_ROOT / "completiond.sh"
PYTHON = Path("/root/nse-trading-engine/venv/bin/python")


class Phase6Controller:
    def __init__(self, root: Path = CAMPAIGN_ROOT / "phase6") -> None:
        self.root = root
        self.state_path = root / "state.json"

    def status(self) -> dict[str, Any]:
        return read_json(self.state_path, {"schema_version": 1, "status": Phase6State.AUTH_REQUIRED.value}, root=CAMPAIGN_ROOT)

    def transition(self, status: Phase6State, **facts: Any) -> dict[str, Any]:
        prior = self.status()
        payload = {
            **prior,
            "schema_version": 1,
            "status": status.value,
            "runtime_source_digest": runtime_source_digest(),
            "updated_at_utc": iso_utc(),
            **PAPER_SAFETY,
            **facts,
        }
        atomic_json(self.state_path, payload, root=CAMPAIGN_ROOT)
        return payload

    def evaluate(self, facts: dict[str, Any]) -> dict[str, Any]:
        decision = evaluate_start_gate(facts)
        self.transition(Phase6State(decision["state"]), blockers=decision["blockers"], ready=decision["ready"])
        return decision

    def provider_decision(self, results: dict[str, Any], target_date: str) -> dict[str, Any]:
        decision = normalize_provider_readiness(results, target_date)
        status = Phase6State.FINAL30_VALIDATION if decision["selected_provider"] and not decision["final30_ready"] else (
            Phase6State.READY_TO_START if decision["ready"] else Phase6State.PROVIDER_NOT_READY
        )
        self.transition(status, provider_readiness=decision)
        return decision

    @staticmethod
    def supervised_execution_plan(target_date: str) -> list[CommandSpec]:
        return [
            CommandSpec(
                command=(str(PYTHON), str(CONTROLLER), "--root", str(COMPLETIOND_ROOT), "arm", "--date", target_date),
                timeout_seconds=30,
                operator_required=True,
                auth_required=True,
                market_required=True,
                mutates_runtime_state=True,
            ),
            CommandSpec(
                command=("/bin/bash", str(CONTROLLER_SHELL), "--install"),
                timeout_seconds=90,
                operator_required=True,
                auth_required=True,
                market_required=True,
                mutates_runtime_state=True,
            ),
            CommandSpec(
                command=("/bin/bash", str(CONTROLLER_SHELL), "--ensure-tmux"),
                timeout_seconds=90,
                operator_required=True,
                auth_required=True,
                market_required=True,
                mutates_runtime_state=True,
            ),
        ]

    @staticmethod
    def automated_observation_plan(target_date: str) -> list[CommandSpec]:
        return [
            CommandSpec(
                command=(str(PYTHON), "/root/nse-trading-engine/scripts/dhan_ltp_once.py", "--dry-run"),
                timeout_seconds=60,
                market_required=False,
                mutates_runtime_state=False,
            ),
            CommandSpec(
                command=("/root/nse-trading-engine/nse-market-open-validation", "--paper", "--audit-only"),
                timeout_seconds=180,
                market_required=True,
                mutates_runtime_state=False,
            ),
        ]

    @staticmethod
    def market_readiness_plan() -> list[CommandSpec]:
        """Bounded operator plan; declaring it performs no provider action."""
        return [
            CommandSpec(
                command=(str(PYTHON), "/root/nse-trading-engine/scripts/dhan_data_once.py", "--execute", "--force"),
                timeout_seconds=180,
                operator_required=True,
                auth_required=True,
                market_required=True,
                mutates_runtime_state=True,
            ),
            CommandSpec(
                command=(str(PYTHON), "/root/nse-trading-engine/scripts/dhan_ltp_once.py", "--execute", "--force"),
                timeout_seconds=180,
                operator_required=True,
                auth_required=True,
                market_required=True,
                mutates_runtime_state=True,
            ),
            CommandSpec(
                command=(str(PYTHON), "/root/nse-trading-engine/scripts/zerodha_preflight.py", "--json"),
                timeout_seconds=180,
                operator_required=True,
                auth_required=True,
                market_required=True,
                mutates_runtime_state=True,
            ),
            CommandSpec(
                command=(
                    "/root/nse-trading-engine/nse-market-open-validation",
                    "--paper",
                    "--hydrate-and-validate",
                    "--json",
                ),
                timeout_seconds=300,
                operator_required=True,
                auth_required=True,
                market_required=True,
                mutates_runtime_state=True,
            ),
        ]

    @staticmethod
    def execute_plan(plan: list[CommandSpec], *, operator_authorized: bool) -> list[dict[str, Any]]:
        if not operator_authorized:
            raise ArchitectureError("OPERATOR_EXECUTION_AUTHORIZATION_REQUIRED")
        results: list[dict[str, Any]] = []
        for spec in plan:
            completed = subprocess.run(
                list(spec.command),
                cwd="/root/nse-trading-engine",
                text=True,
                capture_output=True,
                timeout=spec.timeout_seconds,
                check=False,
            )
            results.append({"command": list(spec.command), "returncode": completed.returncode})
            if completed.returncode != 0:
                break
        return results


def retry_package(target_date: str, *, reason: str, prior_gate_id: str) -> dict[str, Any]:
    return {
        "schema_version": 1,
        "target_session_date": target_date,
        "prior_gate_id": prior_gate_id,
        "reason": reason,
        "new_permit_required": True,
        "prior_permit_reusable": False,
        "runtime_source_digest": runtime_source_digest(),
        **PAPER_SAFETY,
    }
