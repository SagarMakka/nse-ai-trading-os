from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace

from app import storage
from app.paper_auto_approval_state import (
    NEUTRALIZED_STALE_SESSION,
    STALE_AUTO_APPROVAL_NEUTRALIZER_COMMAND,
    STOPPED_SESSION_INACTIVE,
)
from app.paper_runtime_lifecycle import STOPPED_CLEAN, canonical_paper_runtime_lifecycle
from app.stale_auto_approval_neutralizer import neutralize_stale_auto_approval

NOW = datetime(2026, 7, 9, 5, 0, tzinfo=timezone.utc)


def test_neutralizer_cli_defaults_to_dry_run(monkeypatch, capsys):
    from scripts import neutralize_stale_auto_approval as cli

    calls = []
    monkeypatch.setattr(
        cli,
        "neutralize_stale_auto_approval",
        lambda **kwargs: calls.append(kwargs) or {
            "status": "DRY_RUN",
            "STALE_AUTO_APPROVAL_NEUTRALIZED": False,
        },
    )

    assert cli.main(["--paper"]) == 0
    assert calls == [{"reason": "AUTO_APPROVAL_WITHOUT_SESSION", "dry_run": True}]


def test_neutralizer_cli_requires_explicit_apply(monkeypatch, capsys):
    from scripts import neutralize_stale_auto_approval as cli

    calls = []
    monkeypatch.setattr(
        cli,
        "neutralize_stale_auto_approval",
        lambda **kwargs: calls.append(kwargs) or {
            "status": "OK",
            "STALE_AUTO_APPROVAL_NEUTRALIZED": True,
        },
    )

    assert cli.main(["--paper", "--apply"]) == 0
    assert calls == [{"reason": "AUTO_APPROVAL_WITHOUT_SESSION", "dry_run": False}]


def _cfg(**overrides):
    cfg = {
        "trading_mode": "PAPER",
        "allow_live_trading": False,
        "dhan_live_order_enabled": False,
        "paper_auto_approval": True,
    }
    cfg.update(overrides)
    return SimpleNamespace(**cfg)


def _seed(monkeypatch, tmp_path, *, positions=None, orders=None, auto=None, session=None, journal=None) -> None:
    monkeypatch.setattr(storage, "DATA", tmp_path)
    storage.write_json("mode_state.json", {"TRADING_MODE": "PAPER"})
    storage.write_json(
        "war_room_paper_auto_approval.json",
        auto or {"enabled": True, "status": "RUNNING", "date": "2026-07-09", "reason": "test"},
    )
    storage.write_json(
        "paper_session_state.json",
        session or {"status": "PAPER_SESSION_ORDER_PLACED", "updated_at": NOW.isoformat(), "cycle": 17},
    )
    storage.write_json("positions.json", positions if positions is not None else [])
    storage.write_json(
        "orders.json",
        orders if orders is not None else [{"order_id": "PAPER-1", "status": "ORDER_PLACED", "symbol": "INFY"}],
    )
    storage.write_json("trade_journal.json", journal if journal is not None else [{"order_id": "PAPER-1"}])


def _run(**kwargs):
    return neutralize_stale_auto_approval(
        cfg=kwargs.pop("cfg", _cfg()),
        now=NOW,
        session_process_active=kwargs.pop("session_process_active", False),
        session_tmux_active=kwargs.pop("session_tmux_active", False),
        active_broker_order_process_count=kwargs.pop("active_broker_order_process_count", 0),
        **kwargs,
    )


def test_neutralizer_refuses_if_open_positions_present(monkeypatch, tmp_path):
    _seed(monkeypatch, tmp_path, positions=[{"symbol": "INFY", "status": "OPEN", "mode": "PAPER"}])
    before = storage.read_json("war_room_paper_auto_approval.json", {})

    out = _run()

    assert out["status"] == "BLOCKED"
    assert out["reason"] == "OPEN_POSITIONS_PRESENT"
    assert out["next_safe_action"] == "nse-paper-watch --once"
    assert storage.read_json("war_room_paper_auto_approval.json", {}) == before


def test_neutralizer_refuses_if_pending_exits_exist(monkeypatch, tmp_path):
    _seed(monkeypatch, tmp_path, orders=[{"order_id": "EXIT-1", "status": "EXIT_PENDING", "side": "SELL"}])

    out = _run()

    assert out["status"] == "BLOCKED"
    assert out["reason"] == "PENDING_EXITS_PRESENT"
    assert out["next_safe_action"] == "CHECK_PAPER_EXIT_LIFECYCLE"


def test_neutralizer_refuses_if_live_flags_unsafe(monkeypatch, tmp_path):
    _seed(monkeypatch, tmp_path)

    out = _run(cfg=_cfg(allow_live_trading=True))

    assert out["status"] == "BLOCKED"
    assert out["reason"] == "LIVE_NOT_ALLOWED_FALSE"
    assert out["next_safe_action"] != STALE_AUTO_APPROVAL_NEUTRALIZER_COMMAND


def test_neutralizer_refuses_if_real_broker_order_path_called(monkeypatch, tmp_path):
    _seed(
        monkeypatch,
        tmp_path,
        orders=[{"order_id": "PAPER-1", "status": "ORDER_PLACED", "real_broker_order_path_called": True}],
    )

    out = _run()

    assert out["status"] == "BLOCKED"
    assert out["reason"] == "REAL_BROKER_ORDER_PATH_CALLED_TRUE"
    assert out["next_safe_action"] != STALE_AUTO_APPROVAL_NEUTRALIZER_COMMAND


def test_neutralizer_refuses_if_active_paper_session_process_exists(monkeypatch, tmp_path):
    _seed(monkeypatch, tmp_path)

    out = _run(session_process_active=True)

    assert out["status"] == "BLOCKED"
    assert out["reason"] == "ACTIVE_PAPER_SESSION_PROCESS"
    assert out["next_safe_action"] == "nse-paper-watch --once"


def test_neutralizer_refuses_if_active_broker_order_process_exists(monkeypatch, tmp_path):
    _seed(monkeypatch, tmp_path)

    out = _run(active_broker_order_process_count=1)

    assert out["status"] == "BLOCKED"
    assert out["reason"] == "ACTIVE_BROKER_OR_ORDER_PROCESS"
    assert out["next_safe_action"] == "nse-paper-watch --once"


def test_neutralizer_succeeds_and_preserves_order_history(monkeypatch, tmp_path):
    order_history = [{"order_id": "PAPER-1", "status": "ORDER_PLACED", "symbol": "INFY"}]
    _seed(monkeypatch, tmp_path, orders=order_history)

    out = _run(reason="AUTO_APPROVAL_WITHOUT_SESSION")

    assert out["status"] == "OK"
    assert out["STALE_AUTO_APPROVAL_NEUTRALIZED"] is True
    assert out["open_positions_count"] == 0
    assert out["real_broker_order_path_called"] is False
    assert out["next_safe_action"] == "nse-start"

    auto = storage.read_json("war_room_paper_auto_approval.json", {})
    assert auto["enabled"] is False
    assert auto["status"] == NEUTRALIZED_STALE_SESSION
    assert auto["paper_auto_approval_policy"] == STOPPED_SESSION_INACTIVE
    assert auto["neutralization_audit"][-1]["previous_auto_status"] == "RUNNING"

    session = storage.read_json("paper_session_state.json", {})
    assert session["status"] == "STOPPED_CLEAN"
    assert session["lifecycle_status"] == "HISTORICAL_DIAGNOSTIC"
    assert session["historical_diagnostic_status"] == "PAPER_SESSION_ORDER_PLACED"
    assert storage.read_json("orders.json", []) == order_history
    assert storage.read_json("audit_log.json", [])[-1]["event"] == "STALE_AUTO_APPROVAL_NEUTRALIZED"


def test_after_neutralization_lifecycle_no_longer_blocks_on_auto_approval(monkeypatch, tmp_path):
    _seed(monkeypatch, tmp_path)
    _run()

    lifecycle = canonical_paper_runtime_lifecycle(
        paper_session_state=storage.read_json("paper_session_state.json", {}),
        auto_approval_state=storage.read_json("war_room_paper_auto_approval.json", {}),
        orders=storage.read_json("orders.json", []),
        positions=storage.read_json("positions.json", []),
        session_process_active=False,
        session_tmux_active=False,
        market_open=True,
        now=NOW,
    )

    assert lifecycle["lifecycle_status"] == STOPPED_CLEAN
    assert "AUTO_APPROVAL_WITHOUT_SESSION" not in lifecycle["blockers"]
    assert lifecycle["can_start_session"] is True
    assert "ORDER_STATE_HISTORICAL_DIAGNOSTIC" in lifecycle["warnings"]


def test_paper_watch_reports_exact_neutralizer_command():
    import scripts.paper_watch as watch

    text = watch.format_live_monitor(
        {
            "current": {"timestamp": "2026-07-09T05:00:00+00:00", "latest_cycle": 16},
            "positions": {"open_positions_count": 0},
            "trades": {},
            "candidate": {},
            "scanner": {"provider_readiness_state": "CORE_DATA_READY", "final_30_lock_status": "LOCKED"},
            "safety": {
                "trading_mode": "PAPER",
                "paper_auto_approval": "AUTO_APPROVAL_WITHOUT_SESSION_BLOCKER",
                "live_not_allowed": True,
                "live_order_enabled": False,
                "allow_live_trading": False,
                "real_broker_order_path_called": False,
                "credentials_printed": False,
            },
            "runtime": {
                "tmux_session": "inactive",
                "next_safe_command": "STOP_STALE_AUTO_APPROVAL_SESSION_INACTIVE",
                "paper_lifecycle_status": "AUTO_APPROVAL_CONTRADICTION",
                "paper_lifecycle_latest_order_state": "PENDING_OR_PLACED",
                "paper_lifecycle_blockers": ["AUTO_APPROVAL_WITHOUT_SESSION"],
            },
            "paper_entry_allowed_safe": False,
            "paper_entry_allowed_blockers": ["AUTO_APPROVAL_WITHOUT_SESSION"],
            "paper_entry_gate_report": {"blockers": ["AUTO_APPROVAL_WITHOUT_SESSION"], "runtime_contradictions": []},
            "auto_healer": {},
        }
    )

    assert f"NEXT_ACTION: {STALE_AUTO_APPROVAL_NEUTRALIZER_COMMAND}" in text


def test_operator_doctor_reports_exact_neutralizer_command():
    import scripts.operator_doctor as doctor

    out = doctor._doctor_next_safe_command(
        "UNKNOWN",
        {"next_safe_command": "nse-market-open-validation --paper --hydrate-and-validate"},
        {"blockers": ["AUTO_APPROVAL_WITHOUT_SESSION"], "paper_auto_approval_state": "AUTO_APPROVAL_WITHOUT_SESSION_BLOCKER"},
    )

    assert out == STALE_AUTO_APPROVAL_NEUTRALIZER_COMMAND


def test_market_open_validation_reports_exact_neutralizer_command():
    import scripts.market_open_validation as validation

    report = {
        "validation_status": "FAIL",
        "new_entries_block_reasons": ["AUTO_APPROVAL_WITHOUT_SESSION"],
    }
    auto_policy = {"paper_auto_approval_blocker": "AUTO_APPROVAL_WITHOUT_SESSION", "can_place_paper_order": False}

    assert validation._select_next_safe_command(report, auto_policy) == STALE_AUTO_APPROVAL_NEUTRALIZER_COMMAND
    assert validation._auto_approval_next_safe_command(auto_policy) == STALE_AUTO_APPROVAL_NEUTRALIZER_COMMAND


def test_startup_coordinator_reports_command_and_allows_after_neutralization(monkeypatch, tmp_path):
    from app.startup_coordinator import StartupEvidence, StartupState, decide_startup_state

    blocked = decide_startup_state(
        StartupEvidence(
            market_open=True,
            provider_readiness_state="CORE_DATA_READY",
            final30_lock_status="LOCKED",
            final30_freshness_class="CURRENT",
            final30_can_greenlight_today=True,
            final30_count=30,
            trade_data_ready_count=30,
            threshold=20,
            paper_auto_approval_state="AUTO_APPROVAL_WITHOUT_SESSION_BLOCKER",
            paper_lifecycle_blockers=["AUTO_APPROVAL_WITHOUT_SESSION"],
            paper_lifecycle_next_safe_action=STALE_AUTO_APPROVAL_NEUTRALIZER_COMMAND,
            open_positions=0,
            trade_data_status="FINAL30_TRADE_DATA_READY",
            trade_data_blocker=None,
        )
    )
    assert blocked.primary_blocker == "AUTO_APPROVAL_WITHOUT_SESSION"
    assert blocked.next_action == STALE_AUTO_APPROVAL_NEUTRALIZER_COMMAND

    _seed(monkeypatch, tmp_path)
    _run()
    ready = decide_startup_state(
        StartupEvidence(
            market_open=True,
            provider_readiness_state="CORE_DATA_READY",
            final30_lock_status="LOCKED",
            final30_freshness_class="CURRENT",
            final30_can_greenlight_today=True,
            final30_count=30,
            trade_data_ready_count=30,
            threshold=20,
            paper_session_state="STOPPED_CLEAN",
            paper_auto_approval_state=STOPPED_SESSION_INACTIVE,
            paper_lifecycle_status="STOPPED_CLEAN",
            paper_lifecycle_blockers=[],
            open_positions=0,
            trade_data_status="FINAL30_TRADE_DATA_READY",
            trade_data_blocker=None,
        )
    )
    assert ready.state == StartupState.PAPER_SESSION_START_ALLOWED
    assert ready.primary_blocker == "SESSION_NOT_RUNNING"


def test_runtime_integration_control_plane_reports_exact_command():
    from app.runtime_integration_control_plane import (
        BLOCKED,
        IntegrationComponentStatus,
        compute_master_next_safe_action,
    )

    command = compute_master_next_safe_action(
        {
            "runtime_truth_graph": IntegrationComponentStatus(
                component_name="runtime_truth_graph",
                status=BLOCKED,
                allowed=False,
                blocker_code="AUTO_APPROVAL_WITHOUT_SESSION",
                next_safe_action=STALE_AUTO_APPROVAL_NEUTRALIZER_COMMAND,
            )
        }
    )

    assert command == STALE_AUTO_APPROVAL_NEUTRALIZER_COMMAND
