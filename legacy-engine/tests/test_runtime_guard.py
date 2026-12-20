from __future__ import annotations

from types import SimpleNamespace

from app import storage
import app.runtime_guard as guard


class Proc(SimpleNamespace):
    returncode: int
    stdout: str
    stderr: str


def _cfg(**overrides):
    base = {
        "trading_mode": "PAPER",
        "allow_live_trading": False,
        "dhan_live_order_enabled": False,
    }
    base.update(overrides)
    return SimpleNamespace(**base)


def _setup(monkeypatch, tmp_path):
    monkeypatch.setattr(storage, "DATA", tmp_path)
    storage.ensure()
    monkeypatch.setattr(guard, "load_config", lambda: _cfg())
    monkeypatch.setattr(guard, "open_paper_positions", lambda: [])
    storage.write_json("orders.json", [])
    storage.write_json("positions.json", [])
    from datetime import datetime
    from zoneinfo import ZoneInfo
    today = datetime.now(ZoneInfo("Asia/Kolkata")).date().isoformat()
    storage.write_json("final_30_today.json", {"date": today, "status": "FINAL30_LOCKED", "final_30_lock_status": "LOCKED"})


def test_legacy_tradingengine_tmux_without_positions_is_safely_killed(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)
    calls = []

    def fake_run(cmd, timeout=5):
        calls.append(cmd)
        if cmd[:3] == ["tmux", "list-sessions", "-F"]:
            return Proc(returncode=0, stdout="tradingengine\nnse-paper-session\n", stderr="")
        if cmd[:3] == ["tmux", "list-panes", "-t"]:
            return Proc(returncode=0, stdout="/root/nse-trading-engine python 111\n", stderr="")
        if cmd[:3] == ["tmux", "capture-pane", "-pt"]:
            return Proc(returncode=0, stdout="scripts/paper_session_loop.py --paper\n", stderr="")
        if cmd[:2] == ["ps", "-eo"]:
            return Proc(returncode=0, stdout="", stderr="")
        if cmd[:3] == ["tmux", "kill-session", "-t"]:
            return Proc(returncode=0, stdout="", stderr="")
        if cmd[:3] == ["tmux", "has-session", "-t"]:
            return Proc(returncode=1, stdout="", stderr="")
        return Proc(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(guard, "run_cmd", fake_run)

    out = guard.cleanup_legacy_runtime()

    assert out["cleanup_result"] == "SUCCESS"
    assert out["cleanup_action"] == "TERMINATE_LEGACY_RUNTIME_ONLY"
    assert out["legacy_sessions_found"] == ["tradingengine"]
    assert ["tmux", "kill-session", "-t", "tradingengine"] in calls
    assert out["safety"]["open_positions_count"] == 0
    assert out["safety"]["live_order_enabled"] is False
    assert out["safety"]["allow_live_trading"] is False


def test_legacy_session_with_open_position_is_not_killed(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)
    monkeypatch.setattr(guard, "open_paper_positions", lambda: [{"symbol": "RELIANCE", "status": "OPEN", "mode": "PAPER"}])
    calls = []

    def fake_run(cmd, timeout=5):
        calls.append(cmd)
        if cmd[:3] == ["tmux", "list-sessions", "-F"]:
            return Proc(returncode=0, stdout="tradingengine\n", stderr="")
        if cmd[:3] == ["tmux", "list-panes", "-t"]:
            return Proc(returncode=0, stdout="/root/nse-trading-engine bash 111\n", stderr="")
        if cmd[:3] == ["tmux", "capture-pane", "-pt"]:
            return Proc(returncode=0, stdout="scripts/paper_session_loop.py --paper\n", stderr="")
        if cmd[:2] == ["ps", "-eo"]:
            return Proc(returncode=0, stdout="", stderr="")
        return Proc(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(guard, "run_cmd", fake_run)

    out = guard.cleanup_legacy_runtime()

    assert out["cleanup_result"] == "RED_ESCALATE"
    assert out["new_entries_allowed"] is False
    assert "OPEN_PAPER_POSITIONS_PRESENT" in out["blockers"]
    assert not any(call[:3] == ["tmux", "kill-session", "-t"] for call in calls)


def test_active_paper_order_blocks_legacy_cleanup(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)
    storage.write_json("orders.json", [{"mode": "PAPER", "status": "PENDING", "symbol": "INFY"}])
    monkeypatch.setattr(guard, "run_cmd", lambda cmd, timeout=5: Proc(returncode=0, stdout="tradingengine\n" if cmd[:3] == ["tmux", "list-sessions", "-F"] else "/root/nse-trading-engine scripts/paper_session_loop.py\n", stderr=""))

    out = guard.cleanup_legacy_runtime()

    assert out["cleanup_result"] == "RED_ESCALATE"
    assert "ACTIVE_PAPER_ORDERS_PRESENT" in out["blockers"]


def test_check_paper_safety_safe(monkeypatch, tmp_path):
    monkeypatch.setattr(storage, "DATA", tmp_path)
    storage.ensure()
    storage.write_json("positions.json", [])
    storage.write_json("orders.json", [])
    from datetime import datetime
    from zoneinfo import ZoneInfo
    today = datetime.now(ZoneInfo("Asia/Kolkata")).date().isoformat()
    storage.write_json("final_30_today.json", {"date": today, "status": "FINAL30_LOCKED", "final_30_lock_status": "LOCKED"})

    out = guard.check_paper_safety(_cfg())

    assert out["safe"] is True
    assert out["blockers"] == []


def test_check_paper_safety_detects_live_config():
    out = guard.check_paper_safety(_cfg(trading_mode="LIVE", allow_live_trading=True, dhan_live_order_enabled=True))

    assert out["safe"] is False
    assert any("LIVE_NOT_ALLOWED" in b or "LIVE_ORDER_ENABLED" in b or "ALLOW_LIVE_TRADING" in b for b in out["blockers"])


def test_check_paper_safety_detects_unsafe_in_positions(monkeypatch, tmp_path):
    monkeypatch.setattr(storage, "DATA", tmp_path)
    storage.ensure()
    storage.write_json("positions.json", [{"symbol": "SBIN", "status": "OPEN", "real_broker_order_path_called": True}])
    storage.write_json("orders.json", [])
    from datetime import datetime
    from zoneinfo import ZoneInfo
    today = datetime.now(ZoneInfo("Asia/Kolkata")).date().isoformat()
    storage.write_json("final_30_today.json", {"date": today, "status": "FINAL30_LOCKED", "final_30_lock_status": "LOCKED"})

    out = guard.check_paper_safety(_cfg())

    assert out["safe"] is False
    assert "REAL_BROKER_ORDER_PATH_CALLED_TRUE" in out["blockers"]


def test_runtime_cleanup_safety_blocks_unsafe_flags_in_positions(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)
    storage.write_json("positions.json", [{"symbol": "HDFC", "status": "OPEN", "credentials_printed": True}])

    out = guard.runtime_cleanup_safety()

    assert out["safety_result"] == "UNSAFE_TO_CLEAN_LEGACY_RUNTIME"
    assert "CREDENTIALS_PRINTED_IN_POSITIONS_OR_ORDERS" in out["blockers"]


def test_runtime_contradiction_detects_legacy_with_active_canonical():
    out = guard.runtime_contradictions(
        {
            "session": {
                "legacy_sessions_detected": ["tradingengine"],
                "duplicate_sessions_detected": False,
                "canonical_paper_session_active": True,
                "paper_session_status": "PAPER_SESSION_RUNNING",
            },
            "open_positions_count": 0,
        }
    )

    assert any("CONTRADICTION_LEGACY_SESSION_WITH_CANONICAL" in c for c in out)


def test_runtime_contradiction_detects_active_without_tmux():
    out = guard.runtime_contradictions(
        {
            "session": {
                "legacy_sessions_detected": [],
                "duplicate_sessions_detected": False,
                "canonical_paper_session_active": False,
                "paper_session_status": "PAPER_ORDER_READY",
            },
            "open_positions_count": 0,
        }
    )

    assert any("CONTRADICTION_SESSION_ACTIVE_WITHOUT_TMUX" in c for c in out)


def test_runtime_contradiction_detects_positions_open_with_zero_count():
    out = guard.runtime_contradictions(
        {
            "session": {
                "legacy_sessions_detected": [],
                "duplicate_sessions_detected": False,
                "canonical_paper_session_active": True,
                "paper_session_status": "PAPER_SESSION_RUNNING",
            },
            "open_positions_count": 0,
            "day_state": "POSITION_OPEN",
        }
    )

    assert any("CONTRADICTION_POSITIONS_OPEN_WITH_ZERO_COUNT" in c for c in out)


def test_runtime_contradiction_empty_for_healthy_state():
    out = guard.runtime_contradictions(
        {
            "session": {
                "legacy_sessions_detected": [],
                "duplicate_sessions_detected": False,
                "canonical_paper_session_active": True,
                "paper_session_status": "PAPER_SESSION_READY",
            },
            "open_positions_count": 3,
        }
    )

    assert out == []


def test_tradingengine_api_server_tmux_is_not_legacy_conflict(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)

    def fake_run(cmd, timeout=5):
        if cmd[:3] == ["tmux", "list-sessions", "-F"]:
            return Proc(returncode=0, stdout="tradingengine\nnse-paper-session\n", stderr="")
        if cmd[:3] == ["tmux", "list-panes", "-t"]:
            name = cmd[3]
            if name == "tradingengine":
                return Proc(returncode=0, stdout="/root/nse-trading-engine python3 111\n", stderr="")
            return Proc(returncode=0, stdout="/root/nse-trading-engine python3 222\n", stderr="")
        if cmd[:3] == ["tmux", "capture-pane", "-pt"]:
            name = cmd[3]
            if name == "tradingengine":
                return Proc(returncode=0, stdout="python3 -m uvicorn app.api_server:app --host 127.0.0.1 --port 8080\n", stderr="")
            return Proc(returncode=0, stdout="scripts/paper_session_loop.py --paper --interval-seconds 60\n", stderr="")
        if cmd[:2] == ["ps", "-eo"]:
            return Proc(returncode=0, stdout="222 scripts/paper_session_loop.py --paper --interval-seconds 60\n", stderr="")
        if cmd[:3] == ["tmux", "has-session", "-t"]:
            return Proc(returncode=0, stdout="", stderr="")
        return Proc(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(guard, "run_cmd", fake_run)

    conflicts = guard.runtime_conflicts()

    assert conflicts["api_runtime_sessions"] == ["tradingengine"]
    assert conflicts["legacy_sessions_found"] == []
    assert conflicts["conflict_detected"] is False


def test_tradingengine_uvicorn_process_tree_is_api_runtime_not_legacy(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)

    def fake_run(cmd, timeout=5):
        if cmd[:3] == ["tmux", "list-sessions", "-F"]:
            return Proc(returncode=0, stdout="tradingengine\n", stderr="")
        if cmd[:3] == ["tmux", "list-panes", "-t"]:
            return Proc(returncode=0, stdout="/root/nse-trading-engine uvicorn 111\n", stderr="")
        if cmd[:3] == ["tmux", "capture-pane", "-pt"]:
            return Proc(returncode=0, stdout="server running\n", stderr="")
        if cmd[:2] == ["ps", "-eo"]:
            return Proc(
                returncode=0,
                stdout=(
                    "111 1 /bin/bash\n"
                    "222 111 python3 -m uvicorn app.api_server:app --host 127.0.0.1 --port 8080\n"
                ),
                stderr="",
            )
        if cmd[:3] == ["tmux", "has-session", "-t"]:
            return Proc(returncode=1, stdout="", stderr="")
        return Proc(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(guard, "run_cmd", fake_run)

    conflicts = guard.runtime_conflicts()

    assert conflicts["api_runtime_sessions"] == ["tradingengine"]
    assert conflicts["legacy_sessions_found"] == []
    assert conflicts["conflict_detected"] is False


def test_duplicate_blocker_counts_only_multiple_paper_session_loop_processes(monkeypatch):
    import app.paper_session_control as control

    def fake_run(cmd, timeout=5):
        if cmd[:2] == ["ps", "-eo"]:
            return Proc(
                returncode=0,
                stdout=(
                    "111 python3 -m uvicorn app.api_server:app --host 127.0.0.1 --port 8080\n"
                    "222 scripts/paper_session_loop.py --paper --interval-seconds 60\n"
                ),
                stderr="",
            )
        if cmd[:3] == ["tmux", "list-sessions", "-F"]:
            return Proc(returncode=0, stdout="tradingengine\nnse-paper-session\n", stderr="")
        if cmd[:3] == ["tmux", "list-panes", "-t"]:
            return Proc(returncode=0, stdout="/root/nse-trading-engine python3 111\n", stderr="")
        if cmd[:3] == ["tmux", "capture-pane", "-pt"]:
            return Proc(returncode=0, stdout="python3 -m uvicorn app.api_server:app --host 127.0.0.1 --port 8080\n", stderr="")
        if cmd[:3] == ["tmux", "has-session", "-t"]:
            return Proc(returncode=0, stdout="", stderr="")
        return Proc(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(control, "run_cmd", fake_run)

    out = control.duplicate_session_blocker()

    assert out["paper_session_process_count"] == 1
    assert out["duplicate_session_blocked"] is False


def test_paper_session_control_tradingengine_uvicorn_process_tree_not_legacy(monkeypatch):
    import app.paper_session_control as control

    def fake_run(cmd, timeout=5):
        if cmd[:3] == ["tmux", "list-sessions", "-F"]:
            return Proc(returncode=0, stdout="tradingengine\n", stderr="")
        if cmd[:3] == ["tmux", "list-panes", "-t"]:
            return Proc(returncode=0, stdout="/root/nse-trading-engine uvicorn 111\n", stderr="")
        if cmd[:3] == ["tmux", "capture-pane", "-pt"]:
            return Proc(returncode=0, stdout="server running\n", stderr="")
        if cmd[:2] == ["ps", "-eo"]:
            return Proc(
                returncode=0,
                stdout=(
                    "111 1 /bin/bash\n"
                    "222 111 python3 -m uvicorn app.api_server:app --host 127.0.0.1 --port 8080\n"
                ),
                stderr="",
            )
        if cmd[:3] == ["tmux", "has-session", "-t"]:
            return Proc(returncode=1, stdout="", stderr="")
        return Proc(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(control, "run_cmd", fake_run)

    assert control.legacy_paper_sessions() == []


def test_duplicate_blocker_blocks_two_paper_session_loop_processes(monkeypatch):
    import app.paper_session_control as control

    def fake_run(cmd, timeout=5):
        if cmd[:2] == ["ps", "-eo"]:
            return Proc(
                returncode=0,
                stdout=(
                    "222 scripts/paper_session_loop.py --paper --interval-seconds 60\n"
                    "333 scripts/paper_session_loop.py --paper --interval-seconds 60\n"
                ),
                stderr="",
            )
        if cmd[:3] == ["tmux", "list-sessions", "-F"]:
            return Proc(returncode=0, stdout="nse-paper-session\n", stderr="")
        if cmd[:3] == ["tmux", "list-panes", "-t"]:
            return Proc(returncode=0, stdout="/root/nse-trading-engine python3 222\n", stderr="")
        if cmd[:3] == ["tmux", "capture-pane", "-pt"]:
            return Proc(returncode=0, stdout="scripts/paper_session_loop.py --paper --interval-seconds 60\n", stderr="")
        if cmd[:3] == ["tmux", "has-session", "-t"]:
            return Proc(returncode=0, stdout="", stderr="")
        return Proc(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(control, "run_cmd", fake_run)

    out = control.duplicate_session_blocker()

    assert out["paper_session_process_count"] == 2
    assert out["duplicate_session_blocked"] is True
    assert out["reason"] == "DUPLICATE_PAPER_SESSION_LOOP_PROCESSES"
