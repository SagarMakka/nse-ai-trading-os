from __future__ import annotations

from typing import Any

from app.paper_session_control import (
    CANONICAL_PAPER_SESSION,
    MARKET_OPEN_SUPERVISOR_SESSION,
    canonical_paper_session_active,
    duplicate_session_blocker,
    market_open_supervisor_active,
    market_open_supervisor_state,
)
from app.runtime_guard import legacy_tmux_session_names, runtime_contradictions
from app.storage import read_json


def session_snapshot() -> dict[str, Any]:
    state = read_json("paper_session_state.json", {}) or {}
    duplicate = duplicate_session_blocker()
    supervisor = market_open_supervisor_state()
    legacy = legacy_tmux_session_names()
    out = {
        "canonical_paper_session": CANONICAL_PAPER_SESSION,
        "canonical_paper_session_active": canonical_paper_session_active(),
        "legacy_sessions_detected": legacy,
        "duplicate_sessions_detected": bool(duplicate.get("duplicate_session_blocked")) or bool(legacy and canonical_paper_session_active()),
        "duplicate_session_reason": duplicate.get("reason"),
        "paper_session_status": state.get("status"),
        "paper_session_pid": state.get("pid"),
        "cycle_heartbeat_at": state.get("updated_at") or ((state.get("last_cycle") or {}).get("timestamp") if isinstance(state.get("last_cycle"), dict) else None),
        "market_open_supervisor_session": MARKET_OPEN_SUPERVISOR_SESSION,
        "market_open_supervisor_active": market_open_supervisor_active(),
        "market_open_supervisor_phase": supervisor.get("phase"),
        "market_open_supervisor_status": supervisor.get("status"),
    }
    contradictions = runtime_contradictions({"session": out})
    out["runtime_contradictions"] = contradictions
    out["runtime_consistency"] = "YELLOW_CONTRADICTION" if contradictions else "OK"
    return out
