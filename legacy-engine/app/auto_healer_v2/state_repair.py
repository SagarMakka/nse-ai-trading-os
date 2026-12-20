from __future__ import annotations

import json
import shutil
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from app.auto_healer_v2.io import read_state, state_path, write_state
from app.auto_healer_v2.recovery_actions import RecoveryAction, already_complete, result
from app.auto_healer_v2.schemas import HealContext, VerificationResult
from app.auto_healer_v2.severity import Severity
from app.auto_healer_v2.verification import verify_action


CRITICAL_REPAIR_NAMES = {"positions", "orders", "session", "monitor"}


class HealCleanEodState(RecoveryAction):
    action_id = "HEAL_CLEAN_EOD_STATE"
    allowed_severities = [Severity.MINOR, Severity.MAJOR]
    requires_operator_approval = False

    def preconditions_met(self, context: HealContext) -> tuple[bool, str]:
        if _open_positions_count(context) > 0:
            return False, "EOD cleanup denied while open positions exist"
        if str(context.market_state or "").upper() in {"MARKET_OPEN", "OPEN", "MARKET_OPEN_READY", "MARKET_OPEN_HYDRATING"}:
            return False, "EOD cleanup denied during market-open runtime"
        state = read_state(state_path(context, "eod", "eod_state.json"), {})
        checks = [
            state.get("eod_reconciled_ok") is True,
            int(state.get("open_positions_count") or 0) == 0,
            int(state.get("pending_exits_count") or 0) == 0,
            int(state.get("stale_positions_count") or 0) == 0,
            int(state.get("duplicate_risk_count") or 0) == 0,
            state.get("risk_pass") is True,
        ]
        return all(checks), "clean EOD state required"

    def execute(self, context: HealContext):
        done = already_complete(self.action_id, context)
        if done:
            return done
        started = time.monotonic()
        if context.is_dry_run:
            return result(self.action_id, "SKIPPED", "dry-run clean EOD", started)
        if _open_positions_count(context) > 0:
            verification = verify_action(self.action_id, context, extra_evidence={"state_repair": {"blocked_for_open_positions": True, "destructive_cleanup": True}})
            return result(self.action_id, "FAILURE", "EOD cleanup denied while open positions exist", started, verification)
        risk_path = state_path(context, "risk", "risk_state.json")
        backup = _backup_file(context, risk_path)
        risk = read_state(risk_path, {})
        if not risk.get("manual_lock"):
            risk["sl_breach_detected"] = False
            risk["blocked_new_entries_due_to_sl_breach"] = False
        write_state(risk_path, risk)
        _validate_json(risk_path)
        snapshot = context.config.state_dir / f"eod_clean_state_{context.trading_date}.json"
        write_state(snapshot, read_state(state_path(context, "eod", "eod_state.json"), {}))
        audit_path = _append_audit(context, self.action_id, [risk_path], [backup], "EOD_CLEAN")
        verification = verify_action(
            self.action_id,
            context,
            extra_evidence={"state_repair": {"backup_paths": [str(backup)], "audit_path": str(audit_path), "destructive_cleanup": True}},
        )
        return result(self.action_id, "SUCCESS" if verification.passed else "FAILURE", "clean EOD state reconciled", started, verification)

    def verify(self, context: HealContext) -> VerificationResult:
        return verify_action(self.action_id, context)


class HealStateFileCorrupt(RecoveryAction):
    action_id = "HEAL_STATE_FILE_CORRUPT"
    allowed_severities = [Severity.CRITICAL, Severity.SAFETY_CRITICAL]
    requires_operator_approval = False

    def preconditions_met(self, context: HealContext) -> tuple[bool, str]:
        for name, path in context.state_files.items():
            if path.exists():
                try:
                    json.loads(path.read_text())
                except Exception:
                    if _is_critical_state(name, path) and _open_positions_might_exist(context):
                        return False, f"critical corrupt state requires operator action: {path}"
                    return True, str(path)
        return False, "no corrupt state file"

    def execute(self, context: HealContext):
        done = already_complete(self.action_id, context)
        if done:
            return done
        started = time.monotonic()
        if context.is_dry_run:
            return result(self.action_id, "SKIPPED", "dry-run corrupt state repair", started)
        repaired: list[Path] = []
        backups: list[Path] = []
        for name, path in list(context.state_files.items()):
            if not path.exists():
                continue
            try:
                json.loads(path.read_text())
                continue
            except Exception:
                if _is_critical_state(name, path) and _open_positions_might_exist(context):
                    verification = verify_action(
                        self.action_id,
                        context,
                        extra_evidence={"state_repair": {"blocked_for_open_positions": True, "backup_paths": [], "checked_paths": [str(path)]}},
                    )
                    return result(self.action_id, "FAILURE", f"critical corrupt state requires operator action: {path}", started, verification)
                backup = self._quarantine(context, path)
                backups.append(backup)
                safe = {
                    "state_version": "v2_safe_empty",
                    "created_by": "AUTO_HEALER_V2",
                    "created_at": datetime.now().isoformat(),
                    "entries_blocked": True,
                    "block_reason": "STATE_FILE_CORRUPT_RESTORED",
                    "trading_mode": "PAPER",
                    "live_order_enabled": False,
                    "allow_live_trading": False,
                    "open_positions_count": 0,
                    "final30_is_target_day": False,
                    "provider_trading_ready": False,
                    "state_file_health": "SAFE_DEGRADED",
                }
                write_state(path, safe)
                _validate_json(path)
                repaired.append(path)
        audit_path = _append_audit(context, self.action_id, repaired, backups, "CORRUPT_STATE_REPAIR")
        verification = verify_action(
            self.action_id,
            context,
            extra_evidence={"state_repair": {"backup_paths": [str(p) for p in backups], "audit_path": str(audit_path), "checked_paths": [str(p) for p in repaired]}},
        )
        return result(self.action_id, "SUCCESS" if verification.passed else "FAILURE", "corrupt state repaired to safe blocked state", started, verification)

    def _quarantine(self, context: HealContext, path: Path) -> Path:
        corrupt_dir = context.config.state_dir / "corrupted"
        corrupt_dir.mkdir(parents=True, exist_ok=True)
        self._rotate(corrupt_dir, context.config.corrupted_dir_max_mb)
        target = corrupt_dir / f"{path.name}_{datetime.now().strftime('%Y%m%d%H%M%S')}.json"
        shutil.copy2(path, target)
        return target

    @staticmethod
    def _rotate(path: Path, max_mb: int) -> None:
        limit = max_mb * 1024 * 1024
        files = sorted([p for p in path.glob("*") if p.is_file()], key=lambda p: p.stat().st_mtime)
        while sum(p.stat().st_size for p in files if p.exists()) > limit * 0.5 and files:
            files.pop(0).unlink(missing_ok=True)

    def verify(self, context: HealContext) -> VerificationResult:
        return verify_action(self.action_id, context)


def _backup_file(context: HealContext, path: Path) -> Path:
    backup_dir = context.config.state_dir / "repair_backups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    backup = backup_dir / f"{path.name}_{datetime.now().strftime('%Y%m%d%H%M%S')}.bak"
    if path.exists():
        shutil.copy2(path, backup)
    else:
        backup.write_text("{}")
    return backup


def _append_audit(context: HealContext, action_id: str, repaired: list[Path], backups: list[Path], reason: str) -> Path:
    audit_path = context.config.state_dir / "auto_healer_state_repair_audit.json"
    audit = read_state(audit_path, [])
    if not isinstance(audit, list):
        audit = []
    audit.append(
        {
            "action_id": action_id,
            "reason": reason,
            "run_id": context.run_id,
            "created_at": datetime.now().isoformat(),
            "repaired_paths": [str(p) for p in repaired],
            "backup_paths": [str(p) for p in backups],
            "paper_mode_only": True,
        }
    )
    write_state(audit_path, audit)
    return audit_path


def _validate_json(path: Path) -> Any:
    return json.loads(path.read_text())


def _open_positions_count(context: HealContext) -> int:
    positions = read_state(state_path(context, "positions", "positions.json"), None)
    if isinstance(positions, list):
        return sum(1 for row in positions if isinstance(row, dict) and str(row.get("status", "")).upper() == "OPEN")
    if isinstance(positions, dict):
        return int(positions.get("open_positions_count") or positions.get("open_position_count") or 0)
    return 0


def _open_positions_might_exist(context: HealContext) -> bool:
    positions_path = state_path(context, "positions", "positions.json")
    if not positions_path.exists():
        return False
    try:
        positions = json.loads(positions_path.read_text())
    except Exception:
        return True
    if isinstance(positions, list):
        return any(isinstance(row, dict) and str(row.get("status", "")).upper() == "OPEN" for row in positions)
    if isinstance(positions, dict):
        return int(positions.get("open_positions_count") or positions.get("open_position_count") or 0) > 0
    return True


def _is_critical_state(name: str, path: Path) -> bool:
    raw = f"{name} {path.name}".lower()
    return any(part in raw for part in CRITICAL_REPAIR_NAMES)
