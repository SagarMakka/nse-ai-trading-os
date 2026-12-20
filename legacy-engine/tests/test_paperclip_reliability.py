from pathlib import Path
from types import SimpleNamespace

from app import storage


def _tmp_data(monkeypatch, tmp_path):
    monkeypatch.setattr(storage, "DATA", tmp_path)
    storage.ensure()
    storage.write_json(
        "exchange_holidays.json",
        {
            "NSE_EQ": {"2026-05-28": "Bakri Id"},
            "NSE_FNO": {"2026-05-28": "Bakri Id"},
        },
    )
    storage.write_json("positions.json", [])


def _cfg(**overrides):
    base = dict(
        trading_mode="PAPER",
        allow_live_trading=False,
        dhan_live_order_enabled=False,
        dhan_client_id="client",
        dhan_access_token="header.payload.signature",
        dhan_exchange_segment="NSE_EQ",
        dhan_product_type="INTRADAY",
        data_provider="DHAN",
        symbols=["RELIANCE", "INFY"],
        live_approval_code="",
    )
    base.update(overrides)
    return SimpleNamespace(**base)


def test_runtime_health_ok_wrong_root_and_missing_routes():
    from app.preflight import runtime_health

    ok = runtime_health(
        fingerprint={"status": "OK", "served_module": "app.api_server:app", "route_count": 8},
        route_paths=[
            "/paperclip/runtime/fingerprint",
            "/paperclip/runtime/health",
            "/paperclip/startup-self-test",
            "/paperclip/self-heal/status",
            "/paperclip/issue-runner/status",
            "/paperclip/agents/health",
            "/paperclip/agents/decision-board",
            "/paperclip/preflight",
            "/paperclip/data/status",
            "/paperclip/data/warmup",
            "/paperclip/live-readiness",
            "/paperclip/war-room/paper-auto-approval/status",
        ],
        project_root_actual="/root/nse-trading-engine",
    )
    assert ok["runtime_status"] == "RUNTIME_OK"

    wrong = runtime_health(project_root_actual="/opt/paperclipai")
    assert wrong["runtime_status"] == "WRONG_PROJECT_ROOT"
    assert "BLOCKED_WRONG_PROJECT_ROOT" in wrong["blockers"]

    missing = runtime_health(
        fingerprint={"status": "OK", "served_module": "app.api_server:app"},
        route_paths=["/paperclip/runtime/fingerprint"],
        project_root_actual="/root/nse-trading-engine",
    )
    assert missing["runtime_status"] == "ROUTE_MISSING"
    assert "/paperclip/preflight" in missing["missing_routes"]


def test_issue_runner_reliability_classifications(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    from app.preflight import issue_runner_status, record_manual_codex_resolution

    storage.write_json("paperclip_issue_runner.json", {"status": "NO_LIVE_EXECUTION_PATH", "retry_count": 1})
    no_path = issue_runner_status()
    assert no_path["status"] == "NO_LIVE_EXECUTION_PATH"
    assert no_path["should_retry"] is False
    assert no_path["is_blocking_trading"] is False

    manual = record_manual_codex_resolution()
    assert manual["status"] == "CODEX_MANUAL_RESOLUTION"
    assert manual["manual_resolution_recorded"] is True
    assert manual["should_retry"] is False

    storage.write_json("paperclip_issue_runner.json", {"status": "RUNNER_FAILED", "retry_count": 3, "recovery_count": 3, "last_error_type": "NO_LIVE_EXECUTION_PATH"})
    loop = issue_runner_status()
    assert loop["status"] == "RECOVERY_LOOP_DETECTED"
    assert loop["manual_resume_required"] is True

    storage.write_json("paperclip_issue_runner.json", {"status": "PAUSED_RATE_LIMIT", "last_error_type": "RUNNER_RATE_LIMITED"})
    limited = issue_runner_status()
    assert limited["status"] == "RUNNER_RATE_LIMITED"
    assert limited["should_retry"] is False

    storage.write_json("paperclip_issue_runner.json", {"status": "done", "recovery_status": "STALE_RECOVERY_CARD", "recovery_count": 1})
    stale = issue_runner_status()
    assert stale["status"] == "STALE_RECOVERY_CARD"
    assert stale["is_blocking_trading"] is False


def test_agent_health_market_closed_not_error():
    from app.preflight import agent_health_matrix

    health = agent_health_matrix(
        {
            "blockers": ["EXCHANGE_HOLIDAY"],
            "paperclip_runtime_status": "RUNTIME_OK",
            "provider_status": "MARKET_CLOSED",
            "calendar_status": "EXCHANGE_HOLIDAY",
            "risk_status": "PASS",
            "issue_runner_status": "CODEX_MANUAL_RESOLUTION",
        }
    )
    statuses = {row["status"] for row in health["agents"]}
    assert "MARKET_CLOSED_BLOCKED" in statuses
    assert "ERROR" not in statuses


def test_preflight_separates_paperclip_trading_and_live_blockers(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import app.preflight as pf
    import app.dhan_market_data as dhan

    monkeypatch.setattr(pf, "load_config", lambda: _cfg())
    monkeypatch.setattr(pf, "calendar_status", lambda _segment="NSE_EQ": {"calendar_status": "EXCHANGE_HOLIDAY", "market_session_status": "EXCHANGE_HOLIDAY", "market_open": False})
    monkeypatch.setattr(dhan, "calendar_status", lambda _segment="NSE_EQ": {"calendar_status": "EXCHANGE_HOLIDAY", "market_session_status": "EXCHANGE_HOLIDAY", "market_open": False})
    storage.write_json("paperclip_issue_runner.json", {"status": "CODEX_MANUAL_RESOLUTION", "manual_resolution_recorded": True, "codex_resolution_verified": True})
    out = pf.preflight_matrix()
    assert out["final_preflight_status"] == "PAPER_MARKET_CLOSED_SAFE"
    assert "EXCHANGE_HOLIDAY" in out["trading_blockers"]
    assert "MANUAL_CODEX_RESOLUTION" in out["non_critical_warnings"]
    assert out["live_readiness_status"] == "LIVE_BLOCKED"


def test_paperclip_endpoints_accept_empty_bodies(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import app.api_server as api_server
    import app.preflight as pf

    monkeypatch.setattr(pf, "load_config", lambda: _cfg())
    supervisor = api_server.paperclip_war_room_supervisor_stop()
    assert supervisor["ok"] is True
    assert supervisor["supervisor"]["running"] is False
    halt = api_server.paperclip_war_room_emergency_halt()
    assert halt["ok"] is True
    assert halt["emergency_halt"] is True
    vote = api_server.paperclip_war_room_agent_vote()
    assert vote["decision"] == "NO_TRADE"
    decision = api_server.paperclip_war_room_final_decision()
    assert decision["decision"] == "NO_TRADE"


def test_emergency_halt_trips_authoritative_kill_switch(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import app.api_server as api_server
    from app import kill_switch, storage

    kill_switch.resume()
    storage.write_json(
        "war_room_paper_auto_approval.json",
        {"enabled": True, "status": "RUNNING", "date": "2026-07-14", "session_id": "S1", "session_generation": 1},
    )

    halt = api_server.paperclip_war_room_emergency_halt(api_server.HaltBody(reason="TEST_EMERGENCY"))
    approval = storage.read_json("war_room_paper_auto_approval.json", {})
    strict = kill_switch.strict_entry_status()

    assert halt["ok"] is True
    assert strict["ok"] is False
    assert strict["status"] == "KILL_SWITCH_HALTED"
    assert approval["enabled"] is False
    assert approval["reason"] == "emergency_halt"


def test_startup_self_test_market_closed_safe(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import app.preflight as pf

    monkeypatch.setattr(pf, "load_config", lambda: _cfg())
    monkeypatch.setattr(pf, "EXPECTED_PROJECT_ROOT", Path.cwd().resolve())
    real_path_exists = Path.exists
    monkeypatch.setattr(
        Path,
        "exists",
        lambda path: True if path == Path("venv/bin/python") else real_path_exists(path),
    )
    monkeypatch.setattr(
        pf,
        "calendar_status",
        lambda _segment="NSE_EQ": {
            "calendar_status": "OUTSIDE_SESSION",
            "market_session_status": "MARKET_CLOSED",
            "market_open": False,
        },
    )
    storage.write_json("daily_state.json", {"date": "2000-01-01", "trades": 9, "realized_pnl": -9999, "halted": True})
    storage.write_json(
        "dhan_provider_state.json",
        {"last_dhan_request_at": "2026-05-29T03:00:00+00:00", "request_count_current_day": 7},
    )
    out = pf.startup_self_test(
        route_paths=[
            "/paperclip/runtime/fingerprint",
            "/paperclip/runtime/health",
            "/paperclip/startup-self-test",
            "/paperclip/self-heal/status",
            "/paperclip/issue-runner/status",
            "/paperclip/agents/health",
            "/paperclip/agents/decision-board",
            "/paperclip/preflight",
            "/paperclip/data/status",
            "/paperclip/data/warmup",
            "/paperclip/live-readiness",
            "/paperclip/war-room/paper-auto-approval/status",
        ],
        fingerprint={"status": "OK", "served_module": "app.api_server:app"},
    )
    assert out["startup_status"] in {"STARTUP_OK", "STARTUP_MARKET_CLOSED_SAFE"}
    assert out["daily_state_reset_ok"] is True
    assert out["daily_state_date"] != "2000-01-01"
    assert out["dhan_calls_attempted"] is False
    assert out["dhan_provider_guard"]["request_count_current_day"] == 7
    assert out["live_not_allowed"] is True
    assert out["live_order_enabled"] is False
    assert out["allow_live_trading"] is False
