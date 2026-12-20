from __future__ import annotations

import json
import os
import tempfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from app.runtime_truth_graph import (
    GREEN_READY_PAPER_ENTRY_ALLOWED,
    BLOCKED_PROVIDER_FAILED,
    BLOCKED_FINAL30_TRADE_DATA_INSUFFICIENT,
    BLOCKED_FAST_MONITOR_STALE,
    BLOCKED_RUNTIME_CONTRADICTION,
    CLOSED_SESSION_NO_NEW_ENTRIES,
    YELLOW_NO_VALID_SETUP,
    UNKNOWN_NEEDS_OPERATOR_REVIEW,
    RuntimeTruthGraph,
    collect_truth_graph,
)

IST = ZoneInfo("Asia/Kolkata")
ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
CHECKPOINT_FILE = "runtime_checkpoint.json"


class CheckpointStage(str, Enum):
    PAPER_SAFETY_DONE = "PAPER_SAFETY_DONE"
    ENVIRONMENT_READY = "ENVIRONMENT_READY"
    DHAN_AUTH_DONE = "DHAN_AUTH_DONE"
    PROVIDER_READY_DONE = "PROVIDER_READY_DONE"
    ADAPTIVE_UNIVERSE_READY = "ADAPTIVE_UNIVERSE_READY"
    FINAL30_LOCKED_DONE = "FINAL30_LOCKED_DONE"
    FINAL30_TRADE_DATA_READY_DONE = "FINAL30_TRADE_DATA_READY_DONE"
    PAPER_SESSION_READY = "PAPER_SESSION_READY"
    FAST_MONITOR_READY = "FAST_MONITOR_READY"
    AUTO_APPROVAL_READY = "AUTO_APPROVAL_READY"
    EOD_NO_NEW_ENTRIES_DONE = "EOD_NO_NEW_ENTRIES_DONE"
    EOD_FORCE_SQUAREOFF_DONE = "EOD_FORCE_SQUAREOFF_DONE"
    SESSION_CLOSED_CLEAN_DONE = "SESSION_CLOSED_CLEAN_DONE"


class StageStatus(str, Enum):
    NOT_STARTED = "NOT_STARTED"
    IN_PROGRESS = "IN_PROGRESS"
    PASSED = "PASSED"
    FAILED = "FAILED"
    SKIPPED = "SKIPPED"
    STALE = "STALE"
    BLOCKED = "BLOCKED"


@dataclass
class StageEntry:
    stage_name: str = ""
    status: str = StageStatus.NOT_STARTED.value
    started_at: str | None = None
    completed_at: str | None = None
    trading_date: str | None = None
    source: str = ""
    reason: str | None = None
    blockers: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    evidence_summary: str | None = None
    next_safe_action: str | None = None


@dataclass
class CheckpointState:
    trading_date: str = ""
    updated_at: str = ""
    stages: dict[str, StageEntry] = field(default_factory=dict)

    def get_stage(self, stage: CheckpointStage) -> StageEntry:
        return self.stages.get(stage.value, StageEntry(stage_name=stage.value))

    def set_stage(self, stage: CheckpointStage, entry: StageEntry) -> None:
        self.stages[stage.value] = entry


ALL_STAGES = [
    CheckpointStage.PAPER_SAFETY_DONE,
    CheckpointStage.ENVIRONMENT_READY,
    CheckpointStage.DHAN_AUTH_DONE,
    CheckpointStage.PROVIDER_READY_DONE,
    CheckpointStage.ADAPTIVE_UNIVERSE_READY,
    CheckpointStage.FINAL30_LOCKED_DONE,
    CheckpointStage.FINAL30_TRADE_DATA_READY_DONE,
    CheckpointStage.PAPER_SESSION_READY,
    CheckpointStage.FAST_MONITOR_READY,
    CheckpointStage.AUTO_APPROVAL_READY,
    CheckpointStage.EOD_NO_NEW_ENTRIES_DONE,
    CheckpointStage.EOD_FORCE_SQUAREOFF_DONE,
    CheckpointStage.SESSION_CLOSED_CLEAN_DONE,
]

REQUIRED_UPSTREAM_STAGES: dict[CheckpointStage, tuple[CheckpointStage, ...]] = {
    CheckpointStage.ADAPTIVE_UNIVERSE_READY: (CheckpointStage.PROVIDER_READY_DONE,),
    CheckpointStage.FINAL30_LOCKED_DONE: (CheckpointStage.ADAPTIVE_UNIVERSE_READY,),
    CheckpointStage.FINAL30_TRADE_DATA_READY_DONE: (CheckpointStage.FINAL30_LOCKED_DONE,),
    CheckpointStage.PAPER_SESSION_READY: (CheckpointStage.FINAL30_TRADE_DATA_READY_DONE,),
    CheckpointStage.AUTO_APPROVAL_READY: (CheckpointStage.PAPER_SESSION_READY,),
}

DEPENDENCY_OK_STATUSES = {StageStatus.PASSED.value, StageStatus.SKIPPED.value}


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _today_ist() -> str:
    return _now_utc().astimezone(IST).date().isoformat()


def _now_iso() -> str:
    return _now_utc().isoformat()


def _as_int(value: Any, default: int = 0) -> int:
    try:
        if value in {None, ""}:
            return default
        return int(value)
    except Exception:
        return default


def _evidence_summary(graph: RuntimeTruthGraph) -> str:
    parts: list[str] = []
    parts.append(f"verdict={graph.verdict}")
    parts.append(f"provider={graph.provider.provider_readiness_state}")
    parts.append(f"final30_lock={graph.final30.lock_status}")
    parts.append(f"final30_trade={graph.final30.trade_data_status or 'unknown'}")
    parts.append(f"session={graph.session.tmux_session_state}")
    parts.append(f"monitor={graph.monitor.fast_monitor_status}")
    parts.append(f"open_positions={graph.monitor.open_positions_count}")
    parts.append(f"session_closed={graph.eod.session_closed_clean}")
    parts.append(f"trading_mode={graph.safety.trading_mode}")
    return "|".join(parts)


class CheckpointStore:
    def __init__(self, data_dir: str | Path | None = None) -> None:
        self.data_dir = Path(data_dir) if data_dir else DATA
        self._checkpoint_path = self.data_dir / CHECKPOINT_FILE

    def _checkpoint_path_for(self, data_dir: Path) -> Path:
        return data_dir / CHECKPOINT_FILE

    def read(self) -> CheckpointState:
        try:
            path = self._checkpoint_path
            if not path.exists() or not path.is_file():
                return self._empty_state()
            raw = path.read_text()
            if not raw or not raw.strip():
                return self._empty_state()
            data = json.loads(raw)
            if not isinstance(data, dict):
                return self._empty_state()
            return self._from_dict(data)
        except (json.JSONDecodeError, ValueError, OSError, Exception):
            return self._empty_state()

    def write(self, state: CheckpointState) -> None:
        state.updated_at = _now_iso()
        self.data_dir.mkdir(parents=True, exist_ok=True)
        path = self._checkpoint_path
        payload = json.dumps(self._to_dict(state), indent=2, default=str)
        json.loads(payload)
        fd, tmp_name = tempfile.mkstemp(
            prefix=f".{path.name}.", suffix=".tmp", dir=str(self.data_dir)
        )
        tmp_path = Path(tmp_name)
        try:
            with os.fdopen(fd, "w") as handle:
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_path, path)
            try:
                dir_fd = os.open(str(self.data_dir), os.O_DIRECTORY)
                try:
                    os.fsync(dir_fd)
                finally:
                    os.close(dir_fd)
            except Exception:
                pass
        finally:
            if tmp_path.exists():
                try:
                    tmp_path.unlink()
                except Exception:
                    pass

    def _empty_state(self) -> CheckpointState:
        stages: dict[str, StageEntry] = {}
        for stage in ALL_STAGES:
            stages[stage.value] = StageEntry(stage_name=stage.value)
        return CheckpointState(trading_date=_today_ist(), stages=stages)

    def _from_dict(self, data: dict[str, Any]) -> CheckpointState:
        trading_date = str(data.get("trading_date") or _today_ist())
        updated_at = str(data.get("updated_at") or "")
        raw_stages = data.get("stages") if isinstance(data.get("stages"), dict) else {}
        stages: dict[str, StageEntry] = {}
        for stage in ALL_STAGES:
            raw = raw_stages.get(stage.value) if isinstance(raw_stages.get(stage.value), dict) else {}
            stages[stage.value] = StageEntry(
                stage_name=str(raw.get("stage_name") or stage.value),
                status=str(raw.get("status") or StageStatus.NOT_STARTED.value),
                started_at=raw.get("started_at"),
                completed_at=raw.get("completed_at"),
                trading_date=str(raw.get("trading_date") or trading_date),
                source=str(raw.get("source") or ""),
                reason=raw.get("reason"),
                blockers=list(raw.get("blockers") or []),
                warnings=list(raw.get("warnings") or []),
                evidence_summary=raw.get("evidence_summary"),
                next_safe_action=raw.get("next_safe_action"),
            )
        return CheckpointState(trading_date=trading_date, updated_at=updated_at, stages=stages)

    def _to_dict(self, state: CheckpointState) -> dict[str, Any]:
        stages: dict[str, dict[str, Any]] = {}
        for stage in ALL_STAGES:
            entry = state.stages.get(stage.value, StageEntry(stage_name=stage.value))
            stages[stage.value] = {
                "stage_name": entry.stage_name,
                "status": entry.status,
                "started_at": entry.started_at,
                "completed_at": entry.completed_at,
                "trading_date": entry.trading_date or state.trading_date,
                "source": entry.source,
                "reason": entry.reason,
                "blockers": entry.blockers,
                "warnings": entry.warnings,
                "evidence_summary": entry.evidence_summary,
                "next_safe_action": entry.next_safe_action,
            }
        return {
            "trading_date": state.trading_date,
            "updated_at": state.updated_at,
            "stages": stages,
        }


def evaluate_checkpoint_stage(
    stage: CheckpointStage,
    graph: RuntimeTruthGraph,
) -> StageEntry:
    today = _today_ist()
    entry = StageEntry(stage_name=stage.value, trading_date=today)
    entry.source = "runtime_truth_graph"
    entry.completed_at = _now_iso()

    if stage == CheckpointStage.PAPER_SAFETY_DONE:
        safety = graph.safety
        all_safe = (
            safety.trading_mode == "PAPER"
            and safety.LIVE_NOT_ALLOWED is True
            and not safety.live_order_enabled
            and not safety.allow_live_trading
            and not safety.real_broker_order_path_called
            and not safety.credentials_printed
        )
        if all_safe:
            entry.status = StageStatus.PASSED.value
            entry.reason = "all_paper_safety_flags_verified"
            entry.evidence_summary = _evidence_summary(graph)
        else:
            entry.status = StageStatus.FAILED.value
            blockers: list[str] = []
            if safety.trading_mode != "PAPER":
                blockers.append("TRADING_MODE_NOT_PAPER")
            if safety.LIVE_NOT_ALLOWED is False:
                blockers.append("LIVE_NOT_ALLOWED_FALSE")
            if safety.live_order_enabled:
                blockers.append("LIVE_ORDER_ENABLED")
            if safety.allow_live_trading:
                blockers.append("ALLOW_LIVE_TRADING")
            if safety.real_broker_order_path_called:
                blockers.append("REAL_BROKER_ORDER_PATH_CALLED")
            if safety.credentials_printed:
                blockers.append("CREDENTIALS_PRINTED")
            entry.blockers = blockers
            entry.reason = "unsafe_live_flags"

    elif stage == CheckpointStage.ENVIRONMENT_READY:
        if graph.provider.provider_status != "unknown":
            entry.status = StageStatus.PASSED.value
            entry.reason = "environment_and_config_accessible"
        else:
            entry.status = StageStatus.FAILED.value
            entry.reason = "config_or_data_inaccessible"
            entry.blockers = ["ENVIRONMENT_NOT_READY"]

    elif stage == CheckpointStage.DHAN_AUTH_DONE:
        if graph.provider.provider_readiness_state != "PROVIDER_AUTH_FAILED":
            entry.status = StageStatus.PASSED.value
            entry.reason = "dhan_auth_ok"
        else:
            entry.status = StageStatus.FAILED.value
            entry.reason = "dhan_auth_failed"
            entry.blockers = ["DHAN_AUTH_FAILED"]

    elif stage == CheckpointStage.PROVIDER_READY_DONE:
        ready_states = {"CORE_DATA_READY", "PROVIDER_READY", "PROVIDER_FRESH_ENOUGH", "PROVIDER_PARTIAL_READY"}
        pstate = graph.provider.provider_readiness_state
        if pstate in ready_states:
            entry.status = StageStatus.PASSED.value
            entry.reason = f"provider_state={pstate}"
        elif "FAILED" in pstate or "AUTH" in pstate:
            entry.status = StageStatus.FAILED.value
            entry.reason = f"provider_state={pstate}"
            entry.blockers = [pstate]
        else:
            entry.status = StageStatus.IN_PROGRESS.value
            entry.reason = f"provider_state={pstate}"

    elif stage == CheckpointStage.ADAPTIVE_UNIVERSE_READY:
        if graph.final30.count >= 20 and graph.final30.source != "unknown":
            entry.status = StageStatus.PASSED.value
            entry.reason = f"adaptive_universe_ready_count={graph.final30.count}"
        elif graph.final30.lock_status == "MISSING":
            entry.status = StageStatus.FAILED.value
            entry.reason = "final30_symbols_missing"
            entry.blockers = ["ADAPTIVE_UNIVERSE_MISSING"]
        else:
            entry.status = StageStatus.IN_PROGRESS.value
            entry.reason = f"count={graph.final30.count}"

    elif stage == CheckpointStage.FINAL30_LOCKED_DONE:
        if graph.final30.lock_status == "LOCKED":
            entry.status = StageStatus.PASSED.value
            entry.reason = f"final30_locked_count={graph.final30.count}"
        elif graph.final30.lock_status == "STALE":
            entry.status = StageStatus.STALE.value
            entry.reason = "final30_lock_data_stale"
            entry.blockers = ["FINAL30_LOCK_STALE"]
        else:
            entry.status = StageStatus.FAILED.value
            entry.reason = f"final30_lock_status={graph.final30.lock_status}"
            entry.blockers = [f"FINAL30_{graph.final30.lock_status}"]

    elif stage == CheckpointStage.FINAL30_TRADE_DATA_READY_DONE:
        if graph.final30.lock_status != "LOCKED":
            entry.status = StageStatus.SKIPPED.value
            entry.reason = "final30_not_locked"
        elif graph.final30.trade_data_status == "FINAL30_TRADE_DATA_READY":
            entry.status = StageStatus.PASSED.value
            entry.reason = f"trade_data_ready_count={graph.final30.trade_data_ready_count}/{graph.final30.min_trade_ready_final30}"
        else:
            entry.status = StageStatus.FAILED.value
            entry.reason = f"trade_data_status={graph.final30.trade_data_status or 'unknown'}"
            entry.blockers = [graph.final30.blocker] if graph.final30.blocker else ["FINAL30_TRADE_DATA_INSUFFICIENT"]
            entry.warnings = [f"ready={graph.final30.trade_data_ready_count}/{graph.final30.min_trade_ready_final30}"]

    elif stage == CheckpointStage.PAPER_SESSION_READY:
        if graph.eod.session_closed_clean:
            entry.status = StageStatus.SKIPPED.value
            entry.reason = "session_closed_clean_skip_session_start"
        elif graph.session.tmux_session_state == "active":
            entry.status = StageStatus.PASSED.value
            entry.reason = "paper_session_active"
        else:
            entry.status = StageStatus.IN_PROGRESS.value
            entry.reason = f"session_state={graph.session.tmux_session_state};paper_session_needs_start"
            entry.blockers = []

    elif stage == CheckpointStage.FAST_MONITOR_READY:
        if graph.monitor.open_positions_count == 0:
            entry.status = StageStatus.SKIPPED.value
            entry.reason = "no_open_positions_monitor_not_needed"
        elif graph.monitor.fast_monitor_status in ("FAST_MONITOR_READY", "NO_OPEN_POSITIONS"):
            entry.status = StageStatus.PASSED.value
            entry.reason = f"monitor_status={graph.monitor.fast_monitor_status}"
        elif graph.monitor.monitor_blocking_new_entries:
            entry.status = StageStatus.FAILED.value
            entry.reason = f"monitor_blocking:{graph.monitor.monitor_block_reason}"
            entry.blockers = [graph.monitor.monitor_block_reason or "FAST_MONITOR_STALE"]
        else:
            entry.status = StageStatus.IN_PROGRESS.value
            entry.reason = f"monitor_status={graph.monitor.fast_monitor_status}"

    elif stage == CheckpointStage.AUTO_APPROVAL_READY:
        if graph.eod.session_closed_clean:
            entry.status = StageStatus.SKIPPED.value
            entry.reason = "session_closed_clean_skip_approval"
        elif graph.session.tmux_session_state == "active":
            if graph.risk.paper_entry_allowed is True:
                entry.status = StageStatus.PASSED.value
                entry.reason = "paper_entry_gate_allows_auto_approval"
            elif graph.risk.paper_entry_allowed is False:
                entry.status = StageStatus.FAILED.value
                entry.reason = "paper_entry_gate_blocks_auto_approval"
                entry.blockers = graph.risk.safety_blockers or ["PAPER_ENTRY_GATE_BLOCKED"]
            else:
                entry.status = StageStatus.IN_PROGRESS.value
                entry.reason = "auto_approval_evidence_unavailable"
        else:
            entry.status = StageStatus.SKIPPED.value
            entry.reason = "session_not_active_approval_not_needed_yet"

    elif stage == CheckpointStage.EOD_NO_NEW_ENTRIES_DONE:
        if graph.eod.session_closed_clean or graph.verdict == CLOSED_SESSION_NO_NEW_ENTRIES:
            entry.status = StageStatus.PASSED.value
            entry.reason = "no_new_entries_eod_active"
        elif graph.final30.lock_status != "LOCKED":
            entry.status = StageStatus.SKIPPED.value
            entry.reason = "final30_not_locked"
        else:
            entry.status = StageStatus.NOT_STARTED.value
            entry.reason = "market_still_open_or_no_eod"

    elif stage == CheckpointStage.EOD_FORCE_SQUAREOFF_DONE:
        if graph.eod.session_closed_clean or graph.verdict == CLOSED_SESSION_NO_NEW_ENTRIES:
            if graph.eod.closed_positions_count > 0 or graph.monitor.open_positions_count == 0:
                entry.status = StageStatus.PASSED.value
                entry.reason = f"force_squareoff_done_positions_closed={graph.eod.closed_positions_count}"
            elif graph.eod.eod_force_close_status:
                entry.status = StageStatus.IN_PROGRESS.value
                entry.reason = f"force_squareoff_status={graph.eod.eod_force_close_status}"
            else:
                entry.status = StageStatus.IN_PROGRESS.value
                entry.reason = "force_squareoff_pending"
        else:
            entry.status = StageStatus.NOT_STARTED.value
            entry.reason = "session_not_closed"

    elif stage == CheckpointStage.SESSION_CLOSED_CLEAN_DONE:
        if graph.eod.session_closed_clean:
            entry.status = StageStatus.PASSED.value
            entry.reason = "session_closed_clean"
        elif graph.verdict == CLOSED_SESSION_NO_NEW_ENTRIES:
            entry.status = StageStatus.IN_PROGRESS.value
            entry.reason = "session_close_in_progress"
        else:
            entry.status = StageStatus.NOT_STARTED.value
            entry.reason = "session_still_active"

    entry.evidence_summary = _evidence_summary(graph)
    if entry.status in (StageStatus.FAILED.value, StageStatus.IN_PROGRESS.value):
        entry.next_safe_action = _next_safe_action_for_failed_stage(stage, graph)
    elif graph.eod.session_closed_clean or graph.verdict == CLOSED_SESSION_NO_NEW_ENTRIES:
        entry.next_safe_action = "NO_NEW_ENTRIES_SESSION_CLOSED"
    else:
        entry.next_safe_action = "NO_ACTION_REQUIRED"
    return entry


def _dependency_blocker_for_stage(
    stage: CheckpointStage,
    merged_statuses: dict[str, str],
) -> tuple[str, str] | None:
    for upstream in REQUIRED_UPSTREAM_STAGES.get(stage, ()):
        upstream_status = merged_statuses.get(upstream.value)
        if upstream_status not in DEPENDENCY_OK_STATUSES:
            return upstream.value, upstream_status or StageStatus.NOT_STARTED.value
    return None


def compute_resume_plan(
    graph: RuntimeTruthGraph | None = None,
    checkpoint: CheckpointState | None = None,
    *,
    check_only: bool = False,
) -> dict[str, Any]:
    if graph is None:
        graph = collect_truth_graph()
    state = checkpoint or CheckpointState()

    completed_stages: list[str] = []
    failed_stage: str | None = None
    failed_reason: str | None = None
    next_stage_to_run: str | None = None
    can_resume = True
    cannot_resume_reasons: list[str] = []
    stages_detail: list[dict[str, Any]] = []

    today = _today_ist()
    today_changed = state.trading_date and state.trading_date != today
    if today_changed:
        for stage in ALL_STAGES:
            entry = state.get_stage(stage)
            if entry.status in (StageStatus.PASSED.value, StageStatus.FAILED.value):
                pass

    safety = graph.safety
    if safety.LIVE_NOT_ALLOWED is False:
        cannot_resume_reasons.append("LIVE_NOT_ALLOWED_FALSE")
    if safety.trading_mode != "PAPER":
        cannot_resume_reasons.append("TRADING_MODE_NOT_PAPER")
    if safety.live_order_enabled:
        cannot_resume_reasons.append("LIVE_ORDER_ENABLED")
    if safety.allow_live_trading:
        cannot_resume_reasons.append("ALLOW_LIVE_TRADING")
    if safety.real_broker_order_path_called:
        cannot_resume_reasons.append("REAL_BROKER_ORDER_PATH_CALLED")
    if safety.credentials_printed:
        cannot_resume_reasons.append("CREDENTIALS_PRINTED")
    if cannot_resume_reasons:
        can_resume = False

    if graph.monitor.open_positions_count > 0 and graph.eod.session_closed_clean:
        if "OPEN_POSITIONS_WITH_CLOSED_SESSION" not in cannot_resume_reasons:
            cannot_resume_reasons.append("OPEN_POSITIONS_WITH_CLOSED_SESSION")
        can_resume = False

    if graph.eod.session_closed_clean or graph.verdict == CLOSED_SESSION_NO_NEW_ENTRIES:
        if "SESSION_CLOSED_CLEAN" not in cannot_resume_reasons:
            cannot_resume_reasons.append("SESSION_CLOSED_CLEAN")
        can_resume = False

    if graph.verdict == BLOCKED_RUNTIME_CONTRADICTION:
        if "RUNTIME_CONTRADICTION_BLOCKS_RESUME" not in cannot_resume_reasons:
            cannot_resume_reasons.append("RUNTIME_CONTRADICTION_BLOCKS_RESUME")
        can_resume = False

    for stage in ALL_STAGES:
        current_entry = evaluate_checkpoint_stage(stage, graph)
        stored_entry = state.get_stage(stage)

        today_changed_entry = today_changed and stored_entry.trading_date and stored_entry.trading_date != today
        if today_changed_entry and stored_entry.status == StageStatus.PASSED.value:
            merged_status = StageStatus.STALE.value
            merged_reason = "trading_date_changed"
        elif current_entry.status == StageStatus.PASSED.value:
            merged_status = StageStatus.PASSED.value
            merged_reason = current_entry.reason
        elif current_entry.status == StageStatus.FAILED.value:
            merged_status = StageStatus.FAILED.value
            merged_reason = current_entry.reason
        elif current_entry.status == StageStatus.SKIPPED.value:
            merged_status = StageStatus.SKIPPED.value
            merged_reason = current_entry.reason
        elif current_entry.status == StageStatus.IN_PROGRESS.value:
            merged_status = StageStatus.IN_PROGRESS.value
            merged_reason = current_entry.reason
        elif current_entry.status == StageStatus.NOT_STARTED.value:
            merged_status = StageStatus.NOT_STARTED.value
            merged_reason = current_entry.reason
        elif today_changed_entry:
            merged_status = StageStatus.STALE.value
            merged_reason = "trading_date_changed"
        else:
            merged_status = stored_entry.status
            merged_reason = stored_entry.reason

        dependency_blocker = _dependency_blocker_for_stage(
            stage,
            {d["stage_name"]: d["status"] for d in stages_detail},
        )
        if merged_status == StageStatus.PASSED.value and dependency_blocker:
            upstream_name, upstream_status = dependency_blocker
            merged_status = StageStatus.BLOCKED.value
            merged_reason = f"blocked_by_upstream_stage={upstream_name}:{upstream_status}"
            current_entry.blockers = [f"UPSTREAM_STAGE_NOT_READY:{upstream_name}:{upstream_status}"]
            current_entry.next_safe_action = _next_safe_action_for_stage(upstream_name, graph)

        detail = {
            "stage_name": stage.value,
            "status": merged_status,
            "reason": merged_reason,
            "blockers": current_entry.blockers,
            "warnings": current_entry.warnings,
            "completed_at": current_entry.completed_at,
            "trading_date": current_entry.trading_date,
            "source": current_entry.source,
            "evidence_summary": current_entry.evidence_summary,
            "next_safe_action": current_entry.next_safe_action,
        }
        stages_detail.append(detail)

        if merged_status == StageStatus.PASSED.value:
            completed_stages.append(stage.value)
        elif merged_status == StageStatus.FAILED.value and failed_stage is None:
            failed_stage = stage.value
            failed_reason = merged_reason
            if not check_only:
                next_stage_to_run = stage.value
        elif merged_status == StageStatus.IN_PROGRESS.value and next_stage_to_run is None:
            next_stage_to_run = stage.value

    if next_stage_to_run is None and failed_stage is None:
        completed = all(
            s["status"] in (StageStatus.PASSED.value, StageStatus.SKIPPED.value)
            for s in stages_detail
        )
        if completed:
            next_stage_to_run = "ALL_STAGES_COMPLETE"

    if next_stage_to_run is None:
        for stage in ALL_STAGES:
            entry = state.get_stage(stage)
            if entry.status == StageStatus.NOT_STARTED.value:
                next_stage_to_run = stage.value
                break

    next_safe_action = _next_safe_action_for_stage(next_stage_to_run, graph) if next_stage_to_run else "nse-auto-healer --status"
    if graph.eod.session_closed_clean or graph.verdict == CLOSED_SESSION_NO_NEW_ENTRIES:
        next_safe_action = "NO_NEW_ENTRIES_SESSION_CLOSED"
    if cannot_resume_reasons:
        if graph.eod.session_closed_clean or graph.verdict == CLOSED_SESSION_NO_NEW_ENTRIES:
            next_safe_action = "NO_NEW_ENTRIES_SESSION_CLOSED"
        else:
            next_safe_action = "HALT_RESUME_BLOCKED"

    reset_blockers: list[str] = []
    if graph.monitor.open_positions_count > 0:
        reset_blockers.append("OPEN_POSITIONS_PRESENT")
    if safety.LIVE_NOT_ALLOWED is False or safety.live_order_enabled or safety.allow_live_trading:
        reset_blockers.append("PAPER_SAFETY_UNSAFE")
    if graph.eod.session_closed_clean or graph.verdict == CLOSED_SESSION_NO_NEW_ENTRIES:
        reset_blockers.append("SESSION_CLOSED_CLEAN")

    return {
        "trading_date": today,
        "checkpoint_trading_date": state.trading_date,
        "today_changed": today_changed,
        "completed_stages": completed_stages,
        "failed_stage": failed_stage,
        "failed_reason": failed_reason,
        "next_stage_to_run": next_stage_to_run,
        "can_resume": can_resume,
        "cannot_resume_reasons": cannot_resume_reasons,
        "reset_allowed": not reset_blockers,
        "reset_blockers": reset_blockers,
        "next_safe_action": next_safe_action,
        "stages_detail": stages_detail,
    }


def _next_safe_action_for_failed_stage(stage: CheckpointStage, graph: RuntimeTruthGraph) -> str:
    mapping: dict[CheckpointStage, str] = {
        CheckpointStage.PAPER_SAFETY_DONE: "FIX_PAPER_SAFETY_FLAGS",
        CheckpointStage.ENVIRONMENT_READY: "CHECK_ENVIRONMENT_SETUP",
        CheckpointStage.DHAN_AUTH_DONE: "FIX_DHAN_AUTH",
        CheckpointStage.PROVIDER_READY_DONE: "RUN_PROVIDER_HYDRATION",
        CheckpointStage.ADAPTIVE_UNIVERSE_READY: "BUILD_ADAPTIVE_UNIVERSE",
        CheckpointStage.FINAL30_LOCKED_DONE: "RUN_FINAL30_DISCOVERY",
        CheckpointStage.FINAL30_TRADE_DATA_READY_DONE: "RUN_FINAL30_HYDRATION_OR_REPLACEMENT",
        CheckpointStage.PAPER_SESSION_READY: "START_PAPER_SESSION",
        CheckpointStage.FAST_MONITOR_READY: "HEAL_FAST_MONITOR",
        CheckpointStage.AUTO_APPROVAL_READY: "ENABLE_AUTO_APPROVAL",
        CheckpointStage.EOD_NO_NEW_ENTRIES_DONE: "WAIT_FOR_EOD_NO_NEW_ENTRIES",
        CheckpointStage.EOD_FORCE_SQUAREOFF_DONE: "RUN_EOD_FORCE_SQUAREOFF",
        CheckpointStage.SESSION_CLOSED_CLEAN_DONE: "CLOSE_SESSION_CLEAN",
    }
    return mapping.get(stage, "nse-auto-healer --status")


def _next_safe_action_for_stage(stage_name: str | None, graph: RuntimeTruthGraph) -> str:
    if stage_name is None:
        return "nse-auto-healer --status"
    if stage_name == "ALL_STAGES_COMPLETE":
        if graph.verdict == GREEN_READY_PAPER_ENTRY_ALLOWED:
            return "nse-paper-check"
        if graph.verdict == CLOSED_SESSION_NO_NEW_ENTRIES or graph.eod.session_closed_clean:
            return "NO_NEW_ENTRIES_SESSION_CLOSED"
        return "nse-market-open-validation --paper --hydrate-and-validate"
    for stage in ALL_STAGES:
        if stage.value == stage_name:
            return _next_safe_action_for_failed_stage(stage, graph)
    return "nse-auto-healer --status"


def auto_healer_checkpoint_verdict(checkpoint_plan: dict[str, Any]) -> str | None:
    if not checkpoint_plan.get("can_resume"):
        return None
    failed = checkpoint_plan.get("failed_stage")
    if failed:
        return f"RESUME_AT_{failed}"
    if checkpoint_plan.get("next_stage_to_run") == "ALL_STAGES_COMPLETE":
        return "ALL_STAGES_COMPLETE"
    return None
