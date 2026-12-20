from __future__ import annotations

from datetime import datetime
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from app.morning_truth_state import MorningTruthState
from scripts import morning_start_now as startup


def _ready_truth() -> MorningTruthState:
    return MorningTruthState(
        market_phase="MARKET_OPEN_READY",
        provider_state={"provider_status": "OK", "provider_readiness_state": "CORE_DATA_READY", "cooldown_active": False},
        final30_state={
            "date": datetime.now(ZoneInfo("Asia/Kolkata")).date().isoformat(),
            "final_30_lock_status": "LOCKED", "final_30_count": 30,
            "final_30_health": "OK", "runtime_scan_symbols_count": 30,
            "fresh_ltp_count": 30, "missing_ltp_count": 0,
            "fresh_candle_count": 30, "stale_ltp_count": 0,
        },
        paper_entry_gate={"safe": True, "blockers": []},
    )


def _mock_bound_lifecycle_start(monkeypatch) -> None:
    monkeypatch.setattr("app.runtime_lifecycle_coordinator._tmux_pane_pid", lambda *_args, **_kwargs: 4242)
    monkeypatch.setattr(
        "app.runtime_lifecycle_coordinator.process_identity",
        lambda pid: {
            "pid": pid,
            "alive": True,
            "identity": "test-process-identity",
            "process_start_time": "123",
            "executable": "/usr/bin/python",
            "command": "nse-paper-session --interval-seconds 60",
        },
    )


def test_phase7_missing_blocks():
    allowed, reasons = startup.enforce_startup_gates({"truth": _ready_truth().to_dict(), "healer_results": []})
    assert allowed is False
    assert "PHASE7_MISSING_OR_UNSAFE" in reasons


def test_phase1_missing_dependency_never_invokes_pip(monkeypatch, tmp_path):
    (tmp_path / "venv/bin").mkdir(parents=True)
    (tmp_path / "venv/bin/python").write_text("#!/bin/sh\n")
    (tmp_path / "requirements.txt").write_text("missing-package==1.0.0\n")

    calls: list[list[str]] = []

    def fake_run(args, **_kwargs):
        calls.append(list(args))
        return {"returncode": 0}

    def fake_import(name):
        if name == "missing_package":
            raise ImportError(name)
        return __import__(name)

    monkeypatch.setattr(startup, "ROOT", tmp_path)
    monkeypatch.setattr(startup, "EXPECTED_ROOT", tmp_path)
    monkeypatch.setattr(startup, "fix_pythonpath", lambda: SimpleNamespace(status="OK"))
    monkeypatch.setattr(startup.importlib, "import_module", fake_import)
    monkeypatch.setattr(startup, "_run", fake_run)
    monkeypatch.setattr("shutil.which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr("app.exchange_calendar.calendar_status", lambda *_args, **_kwargs: {"calendar_status": "OK"})

    out = startup.phase1_environment_check(dry_run=False)

    assert out["results"]["environment_state"] == "MISSING_DEPENDENCY_MANUAL"
    assert out["blocker"] is True
    assert out["results"]["dependency_repair"] is None
    assert not any("pip" in part for call in calls for part in call)


def test_healer_failed_blocker_error_and_unknown_block():
    for status in ("FAILED", "BLOCKER", "ERROR", "UNKNOWN"):
        allowed, reasons = startup.enforce_startup_gates({
            "truth": _ready_truth().to_dict(),
            "phase7": {"safe": True, "blockers": []},
            "healer_results": [{"status": status}],
        })
        assert allowed is False
        assert any(status in reason for reason in reasons)


def test_all_safe_allows_may_start_path():
    allowed, reasons = startup.enforce_startup_gates({
        "truth": _ready_truth().to_dict(),
        "phase7": {"safe": True, "blockers": []},
        "healer_results": [{"status": "VERIFIED", "verified": True}],
    })
    assert allowed is True
    assert reasons == []


def test_phase10_missing_final_gate_never_starts(monkeypatch):
    monkeypatch.setattr("app.paper_session_control.start_tmux_session", lambda *a, **kw: (_ for _ in ()).throw(AssertionError("must not start")))
    assert startup.phase10_start_paper_session(_ready_truth())["started"] is False


def test_phase10_starts_session_and_activates_approval(monkeypatch):
    calls = {"start": 0, "approval": 0}
    _mock_bound_lifecycle_start(monkeypatch)
    monkeypatch.setattr("app.paper_session_control.canonical_paper_session_active", lambda: False)
    monkeypatch.setattr("app.paper_session_control.duplicate_session_blocker", lambda: {"duplicate_session_blocked": False})
    monkeypatch.setattr(
        "app.paper_session_control.start_tmux_session",
        lambda *a, **kw: calls.__setitem__("start", calls["start"] + 1) or SimpleNamespace(returncode=0, stderr=""),
    )
    monkeypatch.setattr(startup, "_load_config_reloaded", lambda: SimpleNamespace())

    def activate(_cfg, **kwargs):
        calls["approval"] += 1
        assert kwargs["startup_gate"] is True
        return {"activated": True, "reason": "STARTUP_GATE_APPROVAL_ACTIVATED"}

    monkeypatch.setattr("app.paper_auto_approval_state.ensure_current_day_paper_auto_approval", activate)

    out = startup.phase10_start_paper_session(_ready_truth(), gate_decision=(True, []))

    assert out["started"] is True
    assert out["approval_ready"] is True
    assert calls == {"start": 1, "approval": 1}


def test_phase10_running_session_activates_suspended_approval(monkeypatch):
    monkeypatch.setattr("app.paper_session_control.canonical_paper_session_active", lambda: True)
    monkeypatch.setattr(
        "app.paper_session_control.start_tmux_session",
        lambda *a, **kw: (_ for _ in ()).throw(AssertionError("must not restart")),
    )
    monkeypatch.setattr(startup, "_load_config_reloaded", lambda: SimpleNamespace())
    monkeypatch.setattr(
        "app.paper_auto_approval_state.ensure_current_day_paper_auto_approval",
        lambda _cfg, **kw: {"activated": True, "reason": "CLOSED_SESSION_APPROVAL_REACTIVATED"},
    )

    out = startup.phase10_start_paper_session(_ready_truth(), gate_decision=(True, []))

    assert out["already_running"] is True
    assert out["approval_activated"] is True


def test_phase10_does_not_start_when_provider_gate_is_blocked(monkeypatch):
    truth = _ready_truth()
    truth.provider_state = {"provider_status": "ERROR", "provider_readiness_state": "PROVIDER_NOT_READY"}
    gate = startup.phase7_validation_gate(truth)
    monkeypatch.setattr(
        "app.paper_session_control.start_tmux_session",
        lambda *a, **kw: (_ for _ in ()).throw(AssertionError("must not start")),
    )

    out = startup.phase10_start_paper_session(truth, gate_decision=(gate["safe"], gate["blockers"]))

    assert out["started"] is False
    assert "PROVIDER_NOT_READY" in out["blockers"]


def test_phase10_does_not_restart_unsafe_owner_with_open_positions(monkeypatch):
    truth = _ready_truth()
    truth.open_positions_count = 1
    monkeypatch.setattr("app.paper_session_control.canonical_paper_session_active", lambda: False)
    monkeypatch.setattr(
        "app.paper_session_control.start_tmux_session",
        lambda *a, **kw: (_ for _ in ()).throw(AssertionError("must not restart")),
    )

    out = startup.phase10_start_paper_session(truth, gate_decision=(True, []))

    assert out["started"] is False
    assert out["reason"] == "OPEN_POSITIONS_WITHOUT_CANONICAL_SESSION_OWNER"


def _active_runtime_facts():
    return {
        "market_open": True,
        "session_active": True,
        "paper_session_state": "RUNNING",
        "paper_auto_approval": "RUNNING_DATE_SCOPED",
        "provider_readiness_state": "CORE_DATA_READY",
        "final_30_lock_status": "LOCKED",
        "final_30_count": 30,
        "runtime_scan_symbols_count": 30,
        "open_positions_count": 0,
        "paper_entry_allowed": True,
        "paper_entry_blockers": [],
        "safety": {
            "LIVE_NOT_ALLOWED": True,
            "live_order_enabled": False,
            "allow_live_trading": False,
            "real_broker_order_path_called": False,
            "credentials_printed": False,
        },
    }


def test_start_now_returns_active_runtime_only_after_post_start_rebuild(monkeypatch):
    truth = _ready_truth()
    truth.market_calendar_status = {"market_open": True}
    monkeypatch.setattr(startup, "phase0_hard_safety_boot", lambda: {
        "safe": True,
        "dhan_credentials_present": True,
        "safety": _active_runtime_facts()["safety"] | {"trading_mode": "PAPER"},
    })
    monkeypatch.setattr(startup, "phase1_environment_check", lambda **kw: {
        "blocker": False,
        "results": {"calendar": {"market_open": True}, "provider_diagnose_wrapper": {"installed": True}},
    })
    monkeypatch.setattr(startup, "phase2_previous_day_cleanup", lambda **kw: {"archives": []})
    monkeypatch.setattr(startup, "phase3_credential_collection", lambda **kw: {"reason": "ALREADY_PRESENT"})
    monkeypatch.setattr(startup, "phase4_api_check", lambda **kw: {})
    monkeypatch.setattr(startup, "phase5_final30_check", lambda: {"locked": True, "count": 30})
    monkeypatch.setattr(startup, "phase6_provider_hydration", lambda *a, **kw: {"hydrated": False})
    monkeypatch.setattr(startup, "build_morning_truth", lambda **kw: truth)
    monkeypatch.setattr(startup, "phase7_validation_gate", lambda _truth: {"safe": True, "blockers": []})
    monkeypatch.setattr(startup, "phase8_active_auto_healer", lambda **kw: [{"status": "NOT_APPLICABLE", "verified": True}])
    monkeypatch.setattr(startup, "phase10_start_paper_session", lambda *a, **kw: {"started": True, "approval_ready": True})
    monkeypatch.setattr(startup, "rebuild_active_runtime_facts", _active_runtime_facts)
    monkeypatch.setattr(startup, "credential_hygiene_warning", lambda: {"count": 0, "warning": None, "blocking": False})

    out = startup.run_start_now(skip_token=True)

    assert out["final_verdict"] == "GREEN_READY_PAPER_RUNTIME_ACTIVE"
    assert out["runtime_facts"]["runtime_scan_symbols_count"] == 30
    assert "Session: RUNNING" in out["dashboard"]
    assert "Approval: RUNNING_DATE_SCOPED" in out["dashboard"]
    assert "NEXT_ACTION: nse-paper-tail --human" in out["dashboard"]


def test_active_runtime_verdict_requires_core_data_final30_and_live_safety():
    facts = _active_runtime_facts()
    assert startup.active_paper_runtime_ready(facts) is True

    for key, unsafe in (
        ("provider_readiness_state", "PROVIDER_FRESH_ENOUGH"),
        ("runtime_scan_symbols_count", 31),
        ("paper_entry_allowed", False),
        ("session_active", False),
    ):
        changed = {**facts, key: unsafe}
        assert startup.active_paper_runtime_ready(changed) is False

    changed = {**facts, "safety": {**facts["safety"], "live_order_enabled": True}}
    assert startup.active_paper_runtime_ready(changed) is False


def test_final30_hydration_uses_all_30(monkeypatch):
    symbols = [f"SYM{i:02d}" for i in range(30)]
    seen = {}
    monkeypatch.setattr("app.config.load_config", lambda: SimpleNamespace())
    monkeypatch.setattr("app.dhan_market_data.warmup_market_data", lambda got, cfg, **kwargs: seen.update(symbols=got, kwargs=kwargs) or {"status": "OK"})
    result = startup.phase6_provider_hydration({"symbols": symbols, "provider_ok": False})
    assert result["hydrated"] is True
    assert seen["symbols"] == symbols
    assert seen["kwargs"]["max_symbols"] == 30


def test_start_now_phase6_final30_repair_returns_post_readiness(monkeypatch):
    marker = {
        "verified_final30_snapshot": {"snapshot_status": "SNAPSHOT_TRADE_DATA_READY"},
        "runtime_integration": {"final_status": "READY_FOR_PAPER_RUNTIME"},
    }
    monkeypatch.setattr(startup, "_load_config_reloaded", lambda: SimpleNamespace())
    monkeypatch.setattr(startup, "_post_repair_readiness_snapshot", lambda: marker)
    monkeypatch.setattr(
        "app.final30_hydration.hydrate_or_replace_final30",
        lambda _cfg, no_heal=False: {
            "status": "FINAL30_TRADE_DATA_READY",
            "action": "FINAL30_BOUNDED_LTP_REFRESH",
            "refresh_attempted_count": 30,
            "full_scan_used": False,
        },
    )

    out = startup.phase6_provider_hydration({"trade_data_exact_blocker": "NO_DATA_READY_CANDIDATES"})

    assert out["hydrated"] is True
    assert out["action"] == "FINAL30_BOUNDED_LTP_REFRESH"
    assert out["post_repair_readiness"] == marker


def test_start_now_recomputes_final30_after_phase6_ltp_repair(monkeypatch):
    stale = {
        "locked": True,
        "count": 30,
        "lock_status": "LOCKED",
        "date": datetime.now(ZoneInfo("Asia/Kolkata")).date().isoformat(),
        "final_30_health": "OK",
        "runtime_scan_symbols_count": 30,
        "symbols": [f"SYM{i:02d}" for i in range(30)],
        "provider_status": "NO_DATA",
        "provider_readiness": "PROVIDER_FAILED",
        "fresh_ltp_count": 0,
        "missing_ltp_count": 30,
        "stale_ltp_count": 30,
        "fresh_candle_count": 30,
        "candle_missing_count": 0,
        "stale_candle_count": 0,
        "provider_ok": False,
        "final30_trade_data_status": "FINAL30_NOT_TRADE_READY",
        "trade_data_ready_count": 0,
        "min_trade_ready_final30": 20,
        "trade_data_exact_blocker": "NO_DATA_READY_CANDIDATES",
        "next_data_action": "RUN_FINAL30_HYDRATION_OR_REPLACEMENT",
    }
    repaired = {
        **stale,
        "provider_status": "OK",
        "provider_readiness": "CORE_DATA_READY",
        "fresh_ltp_count": 30,
        "missing_ltp_count": 0,
        "stale_ltp_count": 0,
        "provider_ok": True,
        "final30_trade_data_status": "FINAL30_TRADE_DATA_READY",
        "trade_data_ready_count": 30,
        "trade_data_exact_blocker": None,
        "next_data_action": "EVALUATE_DATA_READY_SYMBOLS",
    }
    phase5_rows = iter([stale, repaired, repaired])

    monkeypatch.setattr(startup, "phase0_hard_safety_boot", lambda: {"safe": True, "dhan_credentials_present": True, "safety": {"trading_mode": "PAPER", "LIVE_NOT_ALLOWED": True}})
    monkeypatch.setattr(startup, "phase1_environment_check", lambda **kw: {"blocker": False, "results": {"calendar": {"market_open": True}, "provider_diagnose_wrapper": {"installed": True}}})
    monkeypatch.setattr(startup, "market_phase_from_calendar", lambda _calendar: "MARKET_OPEN_HYDRATING")
    monkeypatch.setattr(startup, "phase2_previous_day_cleanup", lambda **kw: {"archives": []})
    monkeypatch.setattr(startup, "phase3_credential_collection", lambda skip_token=False: {"validated": True, "reason": "OK"})
    monkeypatch.setattr(startup, "phase4_api_check", lambda **kw: {"status": "OK"})
    monkeypatch.setattr(startup, "phase5_final30_check", lambda: next(phase5_rows))
    monkeypatch.setattr(
        startup,
        "phase6_provider_hydration",
        lambda _phase5, dry_run=False: {
            "hydrated": True,
            "action": "FINAL30_BOUNDED_LTP_REFRESH",
            "final30_hydration": {"status": "FINAL30_TRADE_DATA_READY", "full_scan_used": False},
        },
    )

    def fake_build_truth(skip_token=False, dry_run=False, precomputed=None):
        assert precomputed["phase5"]["final30_trade_data_status"] == "FINAL30_TRADE_DATA_READY"
        truth = _ready_truth()
        truth.market_phase = "MARKET_OPEN_READY"
        return truth

    monkeypatch.setattr(startup, "build_morning_truth", fake_build_truth)
    monkeypatch.setattr(startup, "phase7_validation_gate", lambda _truth: {"safe": True, "blockers": []})
    monkeypatch.setattr(startup, "phase9_market_phase", lambda *_args: "MARKET_OPEN_READY")
    monkeypatch.setattr(startup, "transition", lambda _current, _event: "MARKET_OPEN_READY")
    monkeypatch.setattr(startup, "phase8_active_auto_healer", lambda dry_run=False: [])
    monkeypatch.setattr(startup, "phase10_start_paper_session", lambda *_args, **_kwargs: {"started": False, "reason": "TEST_NO_RUNTIME_START"})

    result = startup.run_start_now(dry_run=False, skip_token=True)

    assert result["phase_results"]["phase5_after_phase6"]["final30_trade_data_status"] == "FINAL30_TRADE_DATA_READY"
    assert result["phase_results"]["phase10"]["reason"] == "TEST_NO_RUNTIME_START"


def test_build_truth_with_precomputed_does_not_repeat_phases(monkeypatch):
    phase_results = {
        "phase0": {"safety": {"trading_mode": "PAPER", "LIVE_NOT_ALLOWED": True}},
        "phase1": {"results": {"calendar": {"market_open": False}}},
        "phase4": {}, "phase5": {},
    }
    for name in ("phase0_hard_safety_boot", "phase1_environment_check", "phase2_previous_day_cleanup", "phase3_credential_collection", "phase4_api_check", "phase5_final30_check", "phase6_provider_hydration"):
        monkeypatch.setattr(startup, name, lambda *a, _name=name, **kw: (_ for _ in ()).throw(AssertionError(_name)))
    assert isinstance(startup.build_morning_truth(precomputed=phase_results), MorningTruthState)


def test_dashboard_contains_one_next_safe_command():
    dashboard = startup.format_final_dashboard(_ready_truth())
    dashboard = f"{dashboard}\n\nNON_BLOCKING_WARNINGS:\nCREDENTIAL_HYGIENE_WARNING: 2 env backup files detected outside secure backup directory"
    assert dashboard.count("NEXT_ACTION:") == 1


def test_holiday_returns_before_mutating_phases(monkeypatch):
    monkeypatch.setattr(startup, "phase0_hard_safety_boot", lambda: {"safe": True, "safety": {"trading_mode": "PAPER", "LIVE_NOT_ALLOWED": True}})
    monkeypatch.setattr(startup, "phase1_environment_check", lambda **kw: {"blocker": False, "results": {"calendar": {"market_holiday": True}}})
    monkeypatch.setattr(startup, "credential_hygiene_warning", lambda: {"count": 0, "warning": None, "blocking": False})
    for name in ("phase2_previous_day_cleanup", "phase3_credential_collection", "phase4_api_check", "phase5_final30_check", "phase6_provider_hydration", "phase8_active_auto_healer", "phase10_start_paper_session"):
        monkeypatch.setattr(startup, name, lambda *a, _name=name, **kw: (_ for _ in ()).throw(AssertionError(_name)))

    result = startup.run_start_now()

    assert result["final_verdict"] == "GREEN_SESSION_CLOSED_POST_MARKET"
    assert result["phase_results"]["phase10"]["started"] is False
