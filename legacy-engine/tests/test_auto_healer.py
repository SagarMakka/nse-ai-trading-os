from __future__ import annotations

import pytest


def test_auto_healer_simulation_requires_root_before_telemetry(monkeypatch):
    import app.auto_healer as healer

    monkeypatch.setattr(
        healer,
        "collect_telemetry",
        lambda **kwargs: (_ for _ in ()).throw(AssertionError("telemetry must not run")),
    )

    with pytest.raises(healer.storage.StateRootSafetyError, match="state root"):
        healer.build_status(simulate_market_open=True)


def test_auto_healer_rejects_state_root_without_simulation(monkeypatch, tmp_path):
    import app.auto_healer as healer

    monkeypatch.setattr(
        healer,
        "collect_telemetry",
        lambda **kwargs: (_ for _ in ()).throw(AssertionError("telemetry must not run")),
    )

    with pytest.raises(healer.storage.StateRootSafetyError, match="only with"):
        healer.build_status(state_root=str(tmp_path / "unused-root"))


def test_auto_healer_simulation_rejects_report_only_before_telemetry(monkeypatch, tmp_path):
    import app.auto_healer as healer

    monkeypatch.setattr(
        healer,
        "collect_telemetry",
        lambda **kwargs: (_ for _ in ()).throw(AssertionError("telemetry must not run")),
    )

    with pytest.raises(healer.storage.StateRootSafetyError, match="report_only"):
        healer.build_status(
            simulate_market_open=True,
            report_only=True,
            state_root=str(tmp_path / "simulation"),
        )


def test_auto_healer_cli_rejects_report_only_simulation(monkeypatch, tmp_path):
    import scripts.auto_healer_once as cli

    monkeypatch.setattr(
        cli,
        "build_status",
        lambda **kwargs: (_ for _ in ()).throw(AssertionError("status must not build")),
    )

    with pytest.raises(SystemExit) as exc:
        cli.main([
            "--simulate-market-open",
            "--state-root",
            str(tmp_path / "simulation"),
            "--report-only",
        ])

    assert exc.value.code == 2


def test_auto_healer_reports_paper_entry_allowed_fields(monkeypatch, tmp_path):
    import app.auto_healer as healer

    monkeypatch.setattr("app.recovery_playbooks.safety_blockers", lambda: [])
    monkeypatch.setattr(healer, "paper_entry_allowed", lambda: {"safe": True, "blockers": []})

    out = healer.build_status(
        simulate_market_open=True,
        no_heal=True,
        state_root=str(tmp_path / "auto-healer-simulation"),
    )

    assert "paper_entry_allowed_safe" in out
    assert "paper_entry_allowed_blockers" in out
    assert out["paper_entry_allowed_safe"] is True
    assert out["paper_entry_allowed_blockers"] == []


def test_auto_healer_simulated_market_open_passes(monkeypatch, tmp_path):
    import app.auto_healer as healer

    monkeypatch.setattr("app.recovery_playbooks.safety_blockers", lambda: [])
    monkeypatch.setattr("app.auto_healer.safety_blockers", lambda: [])

    out = healer.build_status(
        simulate_market_open=True,
        no_heal=True,
        state_root=str(tmp_path / "auto-healer-simulation"),
    )

    assert out["health_classification"] == "GREEN_READY"
    assert out["current_blockers"] == []
    assert out["live_order_enabled"] is False
    assert out["allow_live_trading"] is False
    assert out["real_broker_order_path_called"] is False
    assert out["credentials_printed"] is False


def test_closed_session_inactive_approval_is_not_black_halt(monkeypatch):
    import app.auto_healer as healer

    telemetry = {
        "market_open": False,
        "provider": {"provider_readiness_state": "CORE_DATA_READY"},
        "final30": {"final_30_lock_status": "LOCKED"},
        "session": {
            "canonical_paper_session_active": False,
            "legacy_sessions_detected": [],
            "duplicate_sessions_detected": False,
            "runtime_contradictions": [],
        },
        "fast_monitor": {"monitor_blocking_new_entries": False},
        "open_positions_count": 0,
        "paper_auto_approval": {"paper_auto_approval_lifecycle_inactive": True},
    }
    monkeypatch.setattr(healer, "safety_blockers", lambda: [])

    health = healer.classify_health(
        telemetry,
        paper_entry_safe=False,
        hard_safety_blockers=[],
    )

    assert health == "ORANGE_WAIT_RETRY"


def test_auto_healer_green_ready_stopped_session_next_action_starts_paper(monkeypatch, tmp_path):
    from app import storage
    import app.auto_healer as healer

    monkeypatch.setattr(storage, "DATA", tmp_path)
    telemetry = {
        "market_open": True,
        "provider": {"provider_readiness_state": "CORE_DATA_READY"},
        "final30": {"final_30_lock_status": "LOCKED"},
        "session": {"canonical_paper_session_active": False, "legacy_sessions_detected": [], "duplicate_sessions_detected": False},
        "fast_monitor": {"monitor_blocking_new_entries": False},
        "open_positions_count": 0,
        "safety": {"live_order_enabled": False, "allow_live_trading": False, "real_broker_order_path_called": False, "credentials_printed": False},
    }
    monkeypatch.setattr(healer, "collect_telemetry", lambda simulate_market_open=False: telemetry)
    monkeypatch.setattr("app.recovery_playbooks.safety_blockers", lambda: [])
    monkeypatch.setattr("app.auto_healer.safety_blockers", lambda: [])
    monkeypatch.setattr(healer, "paper_entry_allowed", lambda: {"safe": True, "blockers": []})

    out = healer.build_status(no_heal=True)

    assert out["health_classification"] == "GREEN_READY"
    assert out["current_blockers"] == []
    assert out["next_safe_command"] == "nse-paper-start"


def test_auto_healer_green_ready_running_session_next_action_watches(monkeypatch, tmp_path):
    from app import storage
    import app.auto_healer as healer

    monkeypatch.setattr(storage, "DATA", tmp_path)
    telemetry = {
        "market_open": True,
        "provider": {"provider_readiness_state": "CORE_DATA_READY"},
        "final30": {"final_30_lock_status": "LOCKED"},
        "session": {"canonical_paper_session_active": True, "legacy_sessions_detected": [], "duplicate_sessions_detected": False},
        "fast_monitor": {"monitor_blocking_new_entries": False},
        "open_positions_count": 0,
        "safety": {"live_order_enabled": False, "allow_live_trading": False, "real_broker_order_path_called": False, "credentials_printed": False},
    }
    monkeypatch.setattr(healer, "collect_telemetry", lambda simulate_market_open=False: telemetry)
    monkeypatch.setattr("app.recovery_playbooks.safety_blockers", lambda: [])
    monkeypatch.setattr("app.auto_healer.safety_blockers", lambda: [])
    monkeypatch.setattr(healer, "paper_entry_allowed", lambda: {"safe": True, "blockers": []})

    out = healer.build_status(no_heal=True)

    assert out["health_classification"] == "GREEN_READY"
    assert out["next_safe_command"] == "nse-paper-watch --once"


def test_auto_healer_clears_stale_provider_global_down_after_core_recovery(monkeypatch, tmp_path):
    from app import storage
    import app.auto_healer as healer

    monkeypatch.setattr(storage, "DATA", tmp_path)
    telemetry = {
        "market_open": True,
        "provider": {
            "provider_status": "OK",
            "provider_readiness_state": "PROVIDER_NOT_READY",
            "provider_error_summary": "CORE_DATA_READY",
            "fresh_ltp_count": 13,
            "missing_ltp_count": 0,
            "stale_ltp_count": 0,
            "cache_age_seconds": 30,
            "cache_stale": False,
            "cooldown_active": False,
        },
        "final30": {
            "final_30_lock_status": "BLOCK_NEW_ORDERS",
            "blockers": ["FINAL30_BLOCK_NEW_ORDERS_BLOCK_NEW_ENTRIES"],
        },
        "session": {"canonical_paper_session_active": True, "legacy_sessions_detected": [], "duplicate_sessions_detected": False},
        "fast_monitor": {"monitor_blocking_new_entries": False},
        "open_positions_count": 1,
        "safety": {"live_order_enabled": False, "allow_live_trading": False, "real_broker_order_path_called": False, "credentials_printed": False},
    }
    monkeypatch.setattr(healer, "collect_telemetry", lambda simulate_market_open=False: telemetry)
    monkeypatch.setattr("app.recovery_playbooks.safety_blockers", lambda: [])
    monkeypatch.setattr("app.auto_healer.safety_blockers", lambda: [])
    monkeypatch.setattr(healer, "paper_entry_allowed", lambda: {"safe": False, "blockers": ["FINAL30_BLOCK_NEW_ORDERS_BLOCK_NEW_ENTRIES"]})

    out = healer.build_status(no_heal=True)

    assert "PROVIDER_GLOBAL_DOWN" not in out["current_blockers"]
    assert out["provider_blocker_class"] is None
    assert "FINAL30_BLOCK_NEW_ORDERS_BLOCK_NEW_ENTRIES" in out["current_blockers"]


def test_auto_healer_keeps_provider_global_down_for_real_provider_failure(monkeypatch, tmp_path):
    from app import storage
    import app.auto_healer as healer

    monkeypatch.setattr(storage, "DATA", tmp_path)
    telemetry = {
        "market_open": True,
        "provider": {
            "provider_status": "PROVIDER_ERROR",
            "provider_readiness_state": "PROVIDER_FAILED",
            "provider_error_summary": "PROVIDER_ERROR",
            "fresh_ltp_count": 0,
            "missing_ltp_count": 30,
            "stale_ltp_count": 0,
            "cache_stale": True,
            "cooldown_active": False,
        },
        "final30": {"final_30_lock_status": "LOCKED", "final_30_count": 30},
        "session": {"canonical_paper_session_active": True, "legacy_sessions_detected": [], "duplicate_sessions_detected": False},
        "fast_monitor": {"monitor_blocking_new_entries": False},
        "open_positions_count": 0,
        "safety": {"live_order_enabled": False, "allow_live_trading": False, "real_broker_order_path_called": False, "credentials_printed": False},
    }
    monkeypatch.setattr(healer, "collect_telemetry", lambda simulate_market_open=False: telemetry)
    monkeypatch.setattr("app.recovery_playbooks.safety_blockers", lambda: [])
    monkeypatch.setattr("app.auto_healer.safety_blockers", lambda: [])
    monkeypatch.setattr(healer, "paper_entry_allowed", lambda: {"safe": False, "blockers": []})

    out = healer.build_status(no_heal=True)

    assert "PROVIDER_GLOBAL_DOWN" in out["current_blockers"]
    assert out["provider_blocker_class"] == "PROVIDER_GLOBAL_DOWN"


def test_auto_healer_no_heal_does_not_run_playbook(monkeypatch):
    from app import storage
    import app.auto_healer as healer

    monkeypatch.setattr(storage, "DATA", __import__("pathlib").Path("/tmp") / "nse_auto_healer_test_no_heal")
    telemetry = {
        "market_open": True,
        "provider": {"provider_readiness_state": "PROVIDER_PARTIAL_FRESH"},
        "final30": {"final_30_lock_status": "MISSING"},
        "session": {"legacy_sessions_detected": [], "duplicate_sessions_detected": False},
        "fast_monitor": {},
        "paper_auto_approval": {},
        "day_state": "PROVIDER_WARMUP",
    }
    monkeypatch.setattr(healer, "collect_telemetry", lambda simulate_market_open=False: telemetry)
    monkeypatch.setattr("app.recovery_playbooks.safety_blockers", lambda: [])
    monkeypatch.setattr("app.auto_healer.safety_blockers", lambda: [])
    monkeypatch.setattr(healer, "paper_entry_allowed", lambda: {"safe": True, "blockers": []})

    out = healer.build_status(no_heal=True)

    assert out["playbook_selected"] == "HEAL_PROVIDER_WARMUP"
    assert out["playbook_result"]["status"] == "NOT_RUN"


def test_auto_healer_provider_warmup_entry_gate_is_self_healing(monkeypatch, tmp_path):
    from app import storage
    import app.auto_healer as healer

    monkeypatch.setattr(storage, "DATA", tmp_path)
    telemetry = {
        "market_open": True,
        "provider": {"provider_readiness_state": "PROVIDER_WARMING_UP"},
        "final30": {"final_30_lock_status": "LOCKED", "final_30_count": 30},
        "session": {"legacy_sessions_detected": [], "duplicate_sessions_detected": False},
        "fast_monitor": {},
        "paper_auto_approval": {},
        "day_state": "PROVIDER_WARMUP",
    }
    monkeypatch.setattr(healer, "collect_telemetry", lambda simulate_market_open=False: telemetry)
    monkeypatch.setattr("app.recovery_playbooks.safety_blockers", lambda: [])
    monkeypatch.setattr("app.auto_healer.safety_blockers", lambda: [])
    monkeypatch.setattr(healer, "paper_entry_allowed", lambda: {"safe": False, "blockers": ["PROVIDER_WARMING_UP"]})

    out = healer.build_status(no_heal=True)

    assert out["playbook_selected"] == "HEAL_PROVIDER_WARMUP"
    assert out["health_classification"] == "YELLOW_SELF_HEALING"
    assert out["resolution_class"] == "WAIT_FOR_MARKET_OR_PROVIDER"


def test_auto_healer_status_does_not_write_runtime_state(monkeypatch):
    import app.auto_healer as healer

    telemetry = {
        "market_open": True,
        "provider": {"provider_readiness_state": "PROVIDER_WARMING_UP"},
        "final30": {"final_30_lock_status": "MISSING"},
        "adaptive_universe": {"active_universe_count": 30},
        "session": {"legacy_sessions_detected": [], "duplicate_sessions_detected": False},
        "fast_monitor": {},
        "state": {},
    }
    monkeypatch.setattr(healer, "collect_telemetry", lambda simulate_market_open=False: telemetry)
    monkeypatch.setattr("app.recovery_playbooks.safety_blockers", lambda: [])
    monkeypatch.setattr(healer, "safety_blockers", lambda: [])
    monkeypatch.setattr(healer, "paper_entry_allowed", lambda: {"safe": True, "blockers": []})
    monkeypatch.setattr(healer, "write_json", lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("status path must be read-only")))

    out = healer.build_status(no_heal=True)

    assert out["last_heal_result"] != "NOT_RUN"
    assert "action_graph_report" in out


def test_provider_warmup_playbook_runs_reduced_active_universe(monkeypatch, tmp_path):
    from types import SimpleNamespace
    from app import storage
    import app.config as config
    import app.adaptive_universe as au
    import app.recovery_playbooks as playbooks

    monkeypatch.setattr(storage, "DATA", tmp_path)
    monkeypatch.setattr(config, "load_config", lambda: SimpleNamespace(trading_mode="PAPER", allow_live_trading=False, dhan_live_order_enabled=False))
    calls = {"active": 0}
    monkeypatch.setattr(au, "build_active_universe", lambda _cfg: calls.__setitem__("active", calls["active"] + 1) or {"status": "ACTIVE_UNIVERSE_BUILT", "full_scan_used": False, "live_symbols_checked_count": 25})
    monkeypatch.setattr(au, "adaptive_status", lambda _cfg=None: {"full_scan_used": False, "progressive_lock_status": "MISSING"})
    monkeypatch.setattr(playbooks, "provider_snapshot", lambda: {"provider_readiness_state": "PROVIDER_FRESH_ENOUGH", "fresh_ltp_count": 25, "fresh_candle_count": 25})

    out = playbooks.heal_provider_warmup({"market_open": True, "provider": {"provider_readiness_state": "PROVIDER_NOT_READY"}}, no_heal=False)

    assert calls["active"] == 1
    assert out.status == "HEAL_PROVIDER_WARMUP_PASS"
    assert out.details["active_universe"]["full_scan_used"] is False


def test_provider_warmup_status_path_is_read_only(monkeypatch, tmp_path):
    from app import storage
    import app.auto_healer as healer

    monkeypatch.setattr(storage, "DATA", tmp_path)
    telemetry = {
        "market_open": True,
        "day_state": "PROVIDER_WARMUP",
        "provider": {"provider_readiness_state": "PROVIDER_WARMING_UP", "cooldown_active": False},
        "final30": {"final_30_lock_status": "MISSING", "final_30_count": 0},
        "adaptive_universe": {"active_universe_count": 74, "api_budget_status": "AVAILABLE"},
        "session": {"canonical_paper_session_active": True, "legacy_sessions_detected": [], "duplicate_sessions_detected": False},
        "fast_monitor": {},
        "paper_auto_approval": {},
        "open_positions_count": 0,
    }
    calls = {"run": 0}
    monkeypatch.setattr(healer, "collect_telemetry", lambda simulate_market_open=False: telemetry)
    monkeypatch.setattr("app.recovery_playbooks.safety_blockers", lambda: [])
    monkeypatch.setattr("app.auto_healer.safety_blockers", lambda: [])
    monkeypatch.setattr(healer, "paper_entry_allowed", lambda: {"safe": True, "blockers": []})
    monkeypatch.setattr(healer, "run_playbook", lambda name, telemetry, no_heal=False: calls.__setitem__("run", calls["run"] + 1) or type("R", (), {"as_dict": lambda self: {"name": name, "status": "HEAL_PROVIDER_WARMUP_FAILED_NO_DATA", "action": "RUN_ADAPTIVE_ACTIVE_UNIVERSE"}})())

    out = healer.build_status(no_heal=True)

    assert calls["run"] == 0
    assert out["last_heal_action"] == "HEAL_PROVIDER_WARMUP"
    assert out["last_heal_result"] != "NOT_RUN"
    assert out["playbook_result"]["status"] == "NOT_RUN"
    assert out["resolution_class"] == "WAIT_FOR_MARKET_OR_PROVIDER"
    assert "action_graph_report" in out


def test_auto_healer_executes_safe_action_graph_path(monkeypatch, tmp_path):
    from app import storage
    import app.auto_healer as healer
    import app.auto_healer_action_graph as action_graph
    from app.health_model import PlaybookResult

    monkeypatch.setattr(storage, "DATA", tmp_path)
    telemetry = {
        "market_open": True,
        "provider": {"provider_readiness_state": "PROVIDER_FAILED"},
        "final30": {"final_30_lock_status": "LOCKED", "final_30_count": 30},
        "adaptive_universe": {"active_universe_count": 30},
        "session": {"canonical_paper_session_active": True, "legacy_sessions_detected": [], "duplicate_sessions_detected": False},
        "fast_monitor": {"monitor_blocking_new_entries": False},
        "paper_auto_approval": {},
        "open_positions_count": 0,
        "safety": {
            "trading_mode": "PAPER",
            "LIVE_NOT_ALLOWED": True,
            "live_order_enabled": False,
            "allow_live_trading": False,
            "real_broker_order_path_called": False,
            "credentials_printed": False,
        },
    }
    calls = {"graph": 0, "fallback": 0}
    monkeypatch.setattr(healer, "collect_telemetry", lambda simulate_market_open=False: telemetry)
    monkeypatch.setattr("app.recovery_playbooks.safety_blockers", lambda: [])
    monkeypatch.setattr("app.auto_healer.safety_blockers", lambda: [])
    monkeypatch.setattr(healer, "paper_entry_allowed", lambda: {"safe": False, "blockers": ["PROVIDER_FAILED"]})

    def fake_graph_playbook(name, payload, no_heal=False):
        calls["graph"] += 1
        assert no_heal is False
        assert name == "HEAL_PROVIDER_WARMUP"
        return PlaybookResult(
            name,
            "SUCCESS",
            "TEST_SAFE_ACTION",
            next_safe_command="nse-market-open-validation --paper --hydrate-and-validate",
        )

    monkeypatch.setattr(action_graph, "run_playbook", fake_graph_playbook)
    monkeypatch.setattr(healer, "run_playbook", lambda *_args, **_kwargs: calls.__setitem__("fallback", calls["fallback"] + 1))

    out = healer.build_status(no_heal=False)

    assert calls == {"graph": 1, "fallback": 0}
    assert out["playbook_selected"] == "HEAL_PROVIDER_WARMUP"
    assert out["playbook_result"]["status"] == "SUCCESS"
    assert out["action_graph_report"]["dry_run"] is False
    assert out["action_graph_report"]["action_verdict"] == "SUCCESS"
    assert out["last_heal_result"] == "SUCCESS"


def test_healer_repairs_provider_before_session_lifecycle(monkeypatch):
    import app.recovery_playbooks as playbooks

    monkeypatch.setattr(playbooks, "safety_blockers", lambda: [])
    telemetry = {
        "market_open": True,
        "provider": {"provider_readiness_state": "PROVIDER_WARMING_UP"},
        "final30": {"final_30_lock_status": "MISSING"},
        "session": {
            "canonical_paper_session_active": False,
            "legacy_sessions_detected": [],
            "duplicate_sessions_detected": False,
        },
        "fast_monitor": {},
    }

    assert playbooks.choose_playbook(telemetry) == "HEAL_PROVIDER_WARMUP"


def test_provider_warmup_hydrates_active_universe_when_final30_missing(monkeypatch):
    from types import SimpleNamespace
    import app.recovery_playbooks as playbooks

    symbols = [f"SYM{i:02d}" for i in range(32)]
    snapshots = [
        {
            "provider_readiness_state": "PROVIDER_PARTIAL_READY",
            "provider_status": "OK",
            "fresh_ltp_count": 32,
            "fresh_candle_count": 0,
            "candle_missing_count": 32,
            "cooldown_active": False,
            "provider_error_summary": "CORE_LTP_ONLY",
        },
        {
            "provider_readiness_state": "CORE_DATA_READY",
            "provider_status": "OK",
            "fresh_ltp_count": 32,
            "fresh_candle_count": 32,
            "candle_missing_count": 0,
            "cooldown_active": False,
        },
        {
            "provider_readiness_state": "CORE_DATA_READY",
            "provider_status": "OK",
            "fresh_ltp_count": 32,
            "fresh_candle_count": 32,
            "candle_missing_count": 0,
            "cooldown_active": False,
        },
    ]
    warmup_calls: list[list[str]] = []
    active_calls = {"count": 0}

    def fake_snapshot():
        return snapshots.pop(0) if snapshots else {
            "provider_readiness_state": "CORE_DATA_READY",
            "provider_status": "OK",
            "fresh_ltp_count": 32,
            "fresh_candle_count": 32,
            "candle_missing_count": 0,
        }

    def fake_active(_cfg):
        active_calls["count"] += 1
        return {"status": "ACTIVE_UNIVERSE_BUILT", "symbols": symbols, "active_universe_count": len(symbols)}

    def fake_warmup(requested, _cfg, **_kwargs):
        warmup_calls.append(list(requested))
        return {"status": "CORE_DATA_READY", "symbols_fetch_attempted_count": len(requested)}

    monkeypatch.setattr(playbooks, "provider_snapshot", fake_snapshot)
    monkeypatch.setattr("app.adaptive_universe.build_active_universe", fake_active)
    monkeypatch.setattr("app.adaptive_universe.adaptive_status", lambda _cfg: {"symbols": symbols})
    monkeypatch.setattr("app.universe_discovery.final_30_lock_status", lambda: {"final_30_lock_status": "BLOCK_NEW_ORDERS", "final_30_symbols": []})
    monkeypatch.setattr("app.config.load_config", lambda: SimpleNamespace(market_open_active_refresh_max_symbols=40))
    monkeypatch.setattr("app.dhan_market_data.warmup_market_data", fake_warmup)

    out = playbooks.heal_provider_warmup(
        {
            "market_open": True,
            "provider": {
                "provider_readiness_state": "PROVIDER_PARTIAL_READY",
                "provider_status": "OK",
                "fresh_ltp_count": 32,
                "fresh_candle_count": 0,
                "candle_missing_count": 32,
                "cooldown_active": False,
                "provider_error_summary": "CORE_LTP_ONLY",
            },
            "adaptive_universe": {"symbols": symbols},
        },
        no_heal=False,
    )

    assert out.status == "HEAL_PROVIDER_WARMUP_PASS"
    assert out.action == "ACTIVE_UNIVERSE_BOUNDED_CANDLE_REFRESH"
    assert warmup_calls == [symbols]
    assert active_calls["count"] >= 2


def test_ready_stopped_session_is_not_a_healer_incident(monkeypatch):
    import app.recovery_playbooks as playbooks

    monkeypatch.setattr(playbooks, "safety_blockers", lambda: [])
    telemetry = {
        "market_open": True,
        "provider": {"provider_readiness_state": "CORE_DATA_READY"},
        "final30": {"final_30_lock_status": "LOCKED"},
        "session": {
            "canonical_paper_session_active": False,
            "legacy_sessions_detected": [],
            "duplicate_sessions_detected": False,
        },
        "fast_monitor": {"monitor_blocking_new_entries": False},
        "open_positions_count": 0,
        "paper_auto_approval": {"configured": True, "enabled": False},
    }

    assert playbooks.choose_playbook(telemetry) is None


def test_auto_healer_detects_core_ltp_only_and_does_not_return_zero_issues(monkeypatch, tmp_path):
    from app import storage
    import app.auto_healer as healer

    monkeypatch.setattr(storage, "DATA", tmp_path)
    telemetry = {
        "market_open": True,
        "day_state": "PROVIDER_WARMUP",
        "provider": {
            "provider_readiness_state": "PROVIDER_PARTIAL_READY",
            "provider_status": "OK",
            "cooldown_active": False,
            "fresh_ltp_count": 3,
            "fresh_candle_count": 0,
        },
        "final30": {"final_30_lock_status": "LOCKED", "final_30_count": 30},
        "adaptive_universe": {"active_universe_count": 30, "api_budget_status": "AVAILABLE"},
        "session": {"canonical_paper_session_active": False, "legacy_sessions_detected": [], "duplicate_sessions_detected": False},
        "fast_monitor": {"monitor_blocking_new_entries": False},
        "open_positions_count": 0,
        "safety": {"live_order_enabled": False, "allow_live_trading": False, "real_broker_order_path_called": False, "credentials_printed": False},
    }
    monkeypatch.setattr(healer, "collect_telemetry", lambda simulate_market_open=False: telemetry)
    monkeypatch.setattr("app.recovery_playbooks.safety_blockers", lambda: [])
    monkeypatch.setattr("app.auto_healer.safety_blockers", lambda: [])
    monkeypatch.setattr(healer, "paper_entry_allowed", lambda: {"safe": True, "blockers": []})

    out = healer.build_status(no_heal=True)

    assert out["playbook_selected"] is not None
    assert out["health_classification"] != "GREEN_READY"
    assert out["last_heal_result"] != "NOT_RUN" or out.get("current_blockers")
    assert out["live_order_enabled"] is False
    assert out["allow_live_trading"] is False
    assert out["real_broker_order_path_called"] is False
    assert out["credentials_printed"] is False


def test_auto_healer_classifies_final30_partial_not_provider_not_ready(monkeypatch, tmp_path):
    from app import storage
    import app.auto_healer as healer

    monkeypatch.setattr(storage, "DATA", tmp_path)
    telemetry = {
        "market_open": True,
        "day_state": "FINAL30_DATA_PARTIAL",
        "provider": {
            "provider_readiness_state": "CORE_DATA_READY",
            "provider_status": "OK",
            "fresh_ltp_count": 30,
            "fresh_candle_count": 30,
        },
        "final30": {
            "final_30_lock_status": "LOCKED",
            "final_30_count": 30,
            "runtime_scan_symbols_count": 30,
            "final30_trade_data_status": "FINAL30_NOT_TRADE_READY",
            "exact_blocker": "NO_DATA_READY_CANDIDATES",
            "missing_candle_count": 29,
            "stale_candle_count": 1,
            "bad_symbols": [{"symbol": "SYM0", "reason": "SYMBOL_ILLIQUID_NO_CANDLES"}],
        },
        "adaptive_universe": {"active_universe_count": 70, "api_budget_status": "AVAILABLE"},
        "session": {"canonical_paper_session_active": True, "legacy_sessions_detected": [], "duplicate_sessions_detected": False},
        "fast_monitor": {"monitor_blocking_new_entries": False},
        "open_positions_count": 0,
        "safety": {"live_order_enabled": False, "allow_live_trading": False, "real_broker_order_path_called": False, "credentials_printed": False},
    }
    monkeypatch.setattr(healer, "collect_telemetry", lambda simulate_market_open=False: telemetry)
    monkeypatch.setattr("app.recovery_playbooks.safety_blockers", lambda: [])
    monkeypatch.setattr("app.auto_healer.safety_blockers", lambda: [])
    monkeypatch.setattr(healer, "paper_entry_allowed", lambda: {"safe": False, "blockers": ["NO_DATA_READY_CANDIDATES"]})

    out = healer.build_status(no_heal=True)

    assert out["playbook_selected"] == "HEAL_FINAL30_TRADE_DATA_PARTIAL"
    assert out["resolution_class"] == "FINAL30_DATA_PARTIAL"
    assert out["final30_data_classification"] == "NO_DATA_READY_CANDIDATES"
    assert out["next_data_action"] == "RUN_FINAL30_CANDLE_HYDRATION"
    assert "PROVIDER_NOT_READY" not in out["current_blockers"]
    assert out["playbook_result"]["action"] == "RUN_FINAL30_CANDLE_HYDRATION"
    assert out["startup_coordinator"]["repair_action"] == "RUN_FINAL30_CANDLE_HYDRATION"


def test_auto_healer_reports_specific_final30_ltp_refresh_for_july3_gap(monkeypatch, tmp_path):
    from app import storage
    import app.auto_healer as healer

    monkeypatch.setattr(storage, "DATA", tmp_path)
    telemetry = {
        "market_open": True,
        "day_state": "FINAL30_DATA_PARTIAL",
        "provider": {
            "provider_status": "OK",
            "provider_readiness_state": "CORE_DATA_READY",
            "fresh_ltp_count": 0,
            "missing_ltp_count": 30,
            "stale_ltp_count": 30,
            "fresh_candle_count": 30,
            "missing_candle_count": 0,
            "stale_candle_count": 0,
        },
        "final30": {
            "final_30_lock_status": "LOCKED",
            "final_30_count": 30,
            "runtime_scan_symbols_count": 30,
            "final30_trade_data_status": "FINAL30_NOT_TRADE_READY",
            "trade_data_ready_count": 0,
            "min_trade_ready_final30": 20,
            "exact_blocker": "NO_DATA_READY_CANDIDATES",
            "missing_candle_count": 0,
            "stale_candle_count": 0,
        },
        "adaptive_universe": {"active_universe_count": 30, "api_budget_status": "AVAILABLE"},
        "session": {"canonical_paper_session_active": False, "legacy_sessions_detected": [], "duplicate_sessions_detected": False},
        "fast_monitor": {"monitor_blocking_new_entries": False, "fast_monitor_status": "NO_OPEN_POSITIONS"},
        "open_positions_count": 0,
        "paper_auto_approval": {"paper_auto_approval": "STOPPED"},
        "safety": {
            "LIVE_NOT_ALLOWED": True,
            "live_order_enabled": False,
            "allow_live_trading": False,
            "real_broker_order_path_called": False,
            "credentials_printed": False,
        },
    }
    monkeypatch.setattr(healer, "collect_telemetry", lambda simulate_market_open=False: telemetry)
    monkeypatch.setattr("app.recovery_playbooks.safety_blockers", lambda: [])
    monkeypatch.setattr("app.auto_healer.safety_blockers", lambda: [])
    monkeypatch.setattr(healer, "paper_entry_allowed", lambda: {"safe": False, "blockers": ["NO_DATA_READY_CANDIDATES"]})

    out = healer.build_status(no_heal=True)

    assert out["playbook_selected"] == "HEAL_FINAL30_TRADE_DATA_PARTIAL"
    assert out["startup_coordinator"]["state"] == "FINAL30_TRADE_DATA_REPAIR_REQUIRED"
    assert out["startup_coordinator"]["repair_action"] == "RUN_FINAL30_LTP_REFRESH"
    assert out["next_data_action"] == "RUN_FINAL30_LTP_REFRESH"
    assert out["playbook_result"]["action"] == "RUN_FINAL30_LTP_REFRESH"
    assert out["next_safe_command"] == "RUN_FINAL30_LTP_REFRESH"


def test_auto_healer_no_heal_reports_latest_final30_hydration_result(monkeypatch, tmp_path):
    from app import storage
    import app.auto_healer as healer

    monkeypatch.setattr(storage, "DATA", tmp_path)
    storage.write_json(
        "final30_hydration_state.json",
        {
            "date": "2099-01-01",
            "last_refresh_at": "2099-01-01T04:00:00+00:00",
            "last_result": {
                "status": "FINAL30_DATA_PARTIAL",
                "action": "HYDRATION_ONLY",
                "refresh_attempted_count": 28,
                "refresh_success_count": 26,
                "refresh_failed_count": 2,
                "trade_data_ready_count": 18,
                "exact_blocker": "FINAL30_TRADE_DATA_INSUFFICIENT",
                "next_data_action": "RUN_FINAL30_HYDRATION_OR_REPLACEMENT",
                "budget_status": "CORE_DATA_READY",
            },
        },
    )
    monkeypatch.setattr("app.final30_hydration._today", lambda: "2099-01-01")
    telemetry = {
        "market_open": True,
        "day_state": "FINAL30_DATA_PARTIAL",
        "provider": {"provider_readiness_state": "CORE_DATA_READY", "provider_status": "OK"},
        "final30": {
            "final_30_lock_status": "LOCKED",
            "final_30_count": 30,
            "runtime_scan_symbols_count": 30,
            "final30_trade_data_status": "FINAL30_DATA_PARTIAL",
            "exact_blocker": "FINAL30_TRADE_DATA_INSUFFICIENT",
        },
        "session": {"canonical_paper_session_active": True, "legacy_sessions_detected": [], "duplicate_sessions_detected": False},
        "fast_monitor": {"monitor_blocking_new_entries": False},
        "open_positions_count": 0,
        "safety": {"live_order_enabled": False, "allow_live_trading": False, "real_broker_order_path_called": False, "credentials_printed": False},
    }
    monkeypatch.setattr(healer, "collect_telemetry", lambda simulate_market_open=False: telemetry)
    monkeypatch.setattr("app.recovery_playbooks.safety_blockers", lambda: [])
    monkeypatch.setattr("app.auto_healer.safety_blockers", lambda: [])
    monkeypatch.setattr(healer, "paper_entry_allowed", lambda: {"safe": False, "blockers": ["FINAL30_TRADE_DATA_INSUFFICIENT"]})

    out = healer.build_status(no_heal=True)

    assert out["playbook_selected"] == "HEAL_FINAL30_TRADE_DATA_PARTIAL"
    assert out["last_heal_result"] == "PARTIAL"
    assert out["playbook_result"]["status"] == "PARTIAL"
    assert out["playbook_result"]["refresh_attempted_count"] == 28


def test_auto_healer_warning_contradiction_does_not_block_green_ready(monkeypatch, tmp_path):
    from app import storage
    import app.auto_healer as healer

    monkeypatch.setattr(storage, "DATA", tmp_path)
    warning = "CONTRADICTION_FINAL30_LOCKED_WITHOUT_PROVIDER:WARNING:historical provider state"
    telemetry = {
        "market_open": True,
        "provider": {"provider_readiness_state": "CORE_DATA_READY"},
        "final30": {"final_30_lock_status": "LOCKED", "final_30_count": 30, "runtime_scan_symbols_count": 30},
        "adaptive_universe": {"active_universe_count": 30},
        "session": {"canonical_paper_session_active": True, "legacy_sessions_detected": [], "duplicate_sessions_detected": False, "runtime_contradictions": [warning]},
        "fast_monitor": {"monitor_blocking_new_entries": False},
        "open_positions_count": 0,
        "safety": {"live_order_enabled": False, "allow_live_trading": False, "real_broker_order_path_called": False, "credentials_printed": False},
    }
    monkeypatch.setattr(healer, "collect_telemetry", lambda simulate_market_open=False: telemetry)
    monkeypatch.setattr(healer, "safety_blockers", lambda: [])
    monkeypatch.setattr("app.recovery_playbooks.safety_blockers", lambda: [])
    monkeypatch.setattr(healer, "paper_entry_allowed", lambda: {"safe": True, "blockers": [], "runtime_contradictions": [warning]})

    out = healer.build_status(no_heal=True)

    assert out["health_classification"] == "GREEN_READY"
    assert out["current_blockers"] == []
    assert warning in out["startup_hierarchy"]["warning_reasons"]
