from __future__ import annotations

import argparse
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from app import storage


def _tmp_data(monkeypatch, tmp_path):
    monkeypatch.setattr(storage, "DATA", tmp_path / "data")
    storage.ensure()


def _args(**overrides):
    base = {
        "open_codex": False,
        "skip_token": True,
        "reset_stale_paper": False,
        "no_canary": True,
    }
    base.update(overrides)
    return argparse.Namespace(**base)


def _cfg(**overrides):
    base = dict(
        trading_mode="PAPER",
        allow_live_trading=False,
        dhan_live_order_enabled=False,
        paper_max_open_positions=10,
        max_open_positions=1,
        paper_max_trades_per_day=10,
        max_trades_per_day=3,
        nse_no_new_entries_after_ist="15:10",
    )
    base.update(overrides)
    return SimpleNamespace(**base)


def _ready_morning_acceptance():
    return {
        "final_verdict": "READY_TO_RUN_PAPER",
        "ready_to_run_paper": True,
        "can_start_now": True,
        "should_not_start": False,
        "primary_blocker": None,
        "next_safe_action": "READY_TO_RUN_PAPER",
    }


def test_daily_start_updates_env_without_printing_token(monkeypatch, tmp_path, capsys):
    import scripts.daily_start as daily

    monkeypatch.setattr(daily, "ROOT", tmp_path)
    (tmp_path / ".env").write_text("KEEP_ME=yes\nDHAN_CLIENT_ID=old\nDHAN_ACCESS_TOKEN=old-token\n")
    backup = daily.update_env_credentials("client-123", "super-secret-token")
    printed = capsys.readouterr().out
    env_text = (tmp_path / ".env").read_text()
    assert "KEEP_ME=yes" in env_text
    assert "DHAN_CLIENT_ID=client-123" in env_text
    assert "DHAN_ACCESS_TOKEN=super-secret-token" in env_text
    assert backup.exists()
    assert "super-secret-token" not in printed
    assert "client-123" not in printed


def test_daily_start_empty_token_or_client_aborts_before_env_change(monkeypatch, tmp_path):
    import scripts.daily_start as daily

    monkeypatch.setattr(daily, "ROOT", tmp_path)
    env_path = tmp_path / ".env"
    env_path.write_text("DHAN_CLIENT_ID=old\nDHAN_ACCESS_TOKEN=old-token\n")
    before = env_path.read_text()
    with pytest.raises(ValueError):
        daily.update_env_credentials("", "token")
    with pytest.raises(ValueError):
        daily.update_env_credentials("client", "")
    assert env_path.read_text() == before


def test_daily_start_existing_credentials_do_not_prompt(monkeypatch):
    import scripts.daily_start as daily

    monkeypatch.setattr(
        daily,
        "_load_config_reloaded",
        lambda: _cfg(dhan_client_id="client-123", dhan_access_token="header.payload.signature"),
    )
    monkeypatch.setattr(
        "builtins.input",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("must not prompt")),
    )
    monkeypatch.setattr(
        daily.getpass,
        "getpass",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("must not prompt")),
    )

    out = daily.collect_credentials()

    assert out["validated"] is True
    assert out["credential_updated"] is False
    assert out["reason"] == "ALREADY_PRESENT"


def test_daily_start_noninteractive_missing_credentials_is_actionable(monkeypatch, tmp_path):
    import scripts.daily_start as daily

    monkeypatch.setattr(daily, "confirm_root", lambda: None)
    monkeypatch.setattr(daily, "confirm_venv", lambda: None)
    monkeypatch.setattr(daily, "create_checkpoint", lambda: tmp_path / "backup.tar.gz")
    monkeypatch.setattr(
        daily,
        "collect_credentials",
        lambda: {
            "credential_updated": False,
            "validated": False,
            "reason": "DHAN_CREDENTIALS_REQUIRED",
            "credential_state": {"client_id_present": False, "token_present": False},
            "env_backup_path": None,
            "next_safe_command": "venv/bin/python -m app.dhan_credentials_cli",
        },
    )
    monkeypatch.setattr(
        daily,
        "force_paper_mode",
        lambda: (_ for _ in ()).throw(AssertionError("must not start runtime checks without credentials")),
    )

    out = daily.run_daily_start(_args(skip_token=False))

    assert out["final_verdict"] == "BLOCKED_WITH_CLEAR_REASON"
    assert out["blocker"] == "DHAN_CREDENTIALS_REQUIRED"
    assert out["next_safe_command"] == "venv/bin/python -m app.dhan_credentials_cli"


def test_daily_start_live_flags_blocked_and_paper_mode_forced(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import scripts.daily_start as daily

    monkeypatch.setattr(daily, "ROOT", tmp_path)
    monkeypatch.setattr(daily, "load_config", lambda: _cfg())
    monkeypatch.setattr(daily, "_run", lambda cmd, timeout=30: {"returncode": 0})
    out = daily.force_paper_mode()
    flags = daily.verify_live_flags()
    assert storage.read_json("mode_state.json", {})["TRADING_MODE"] == "PAPER"
    assert storage.read_json("war_room_paper_auto_approval.json", {})["enabled"] is False
    assert flags["safe"] is True
    assert out["returncode"] == 0


def test_daily_start_does_not_rebuild_canonical_daily_state_before_gate_block(monkeypatch, tmp_path):
    monkeypatch.setattr(storage, "DATA", tmp_path)
    (tmp_path / storage.CANONICAL_EXECUTION_ACTIVATION_MARKER).write_text(
        json.dumps({"status": "ACTIVE"}),
        encoding="utf-8",
    )
    import scripts.daily_start as daily

    calls = {"runtime": 0, "provider": 0, "permit": 0}
    monkeypatch.setattr(daily, "confirm_root", lambda: None)
    monkeypatch.setattr(daily, "confirm_venv", lambda: None)
    monkeypatch.setattr(daily, "create_checkpoint", lambda: tmp_path / "backup.tar.gz")
    monkeypatch.setattr(daily, "_run", lambda cmd, timeout=30: {"returncode": 0, "cmd": cmd})
    monkeypatch.setattr(
        daily,
        "verify_live_flags",
        lambda: {
            "trading_mode": "PAPER",
            "LIVE_NOT_ALLOWED": True,
            "live_order_enabled": True,
            "allow_live_trading": False,
            "safe": False,
        },
    )

    def forbidden_runtime(*_args, **_kwargs):
        calls["runtime"] += 1
        raise AssertionError("runtime/provider path must not run after gate block")

    monkeypatch.setattr(daily, "cleanup_legacy_runtime", forbidden_runtime)
    monkeypatch.setattr(daily, "launch_paper_session_if_safe", forbidden_runtime)
    monkeypatch.setattr(daily, "run_dhan_budget", forbidden_runtime)

    out = daily.run_daily_start(_args(skip_token=True))

    assert out["final_verdict"] == "BLOCKED_WITH_CLEAR_REASON"
    assert out["blocker"] == "LIVE_FLAGS_UNSAFE"
    assert out["live_flags"]["live_order_enabled"] is True
    assert storage.read_json("mode_state.json", {})["TRADING_MODE"] == "PAPER"
    assert storage.read_json("war_room_paper_auto_approval.json", {})["enabled"] is False
    assert not (tmp_path / "daily_state.json").exists()
    assert calls == {"runtime": 0, "provider": 0, "permit": 0}


def test_daily_rollover_writes_schema_valid_unlocked_final30(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import scripts.daily_start as daily
    from app.runtime_schema import runtime_schema_blockers

    out = daily.daily_session_rollover()
    final30 = storage.read_json("final_30_today.json", {})

    assert out["status"] == "ROLLED"
    assert final30["final_30_lock_status"] == "BLOCK_NEW_ORDERS"
    assert final30["final_30_count"] == 0
    assert final30["final_30_symbols"] == []
    assert not [
        blocker
        for blocker in runtime_schema_blockers(storage.DATA, today=final30["date"])
        if "final_30_today.json:final_30_lock_status" in blocker
    ]


def test_daily_rollover_repairs_already_rolled_final30_placeholder(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import scripts.daily_start as daily
    from app.runtime_schema import runtime_schema_blockers

    today = daily.datetime.now(daily.IST).date().isoformat()
    storage.write_json("daily_start_rollover_state.json", {"date": today})
    storage.write_json("final_30_today.json", {"date": today, "status": "ROLLED_OVER", "stale_previous_state_cleared": True})

    out = daily.daily_session_rollover()
    final30 = storage.read_json("final_30_today.json", {})

    assert out["status"] == "ALREADY_ROLLED"
    assert out["final30_placeholder_repaired"] is True
    assert final30["final_30_lock_status"] == "BLOCK_NEW_ORDERS"
    assert final30["final_30_count"] == 0
    assert not [
        blocker
        for blocker in runtime_schema_blockers(storage.DATA, today=today)
        if "final_30_today.json:final_30_lock_status" in blocker
    ]


def test_daily_start_preserves_closed_orders_and_blocks_stale_open_paper(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import scripts.daily_start as daily

    storage.write_json("positions.json", [
        {"mode": "PAPER", "status": "CLOSED", "symbol": "INFY", "opened_at": "2026-05-29T10:00:00+05:30"},
        {"mode": "PAPER", "status": "OPEN", "symbol": "RELIANCE", "order_id": "p1", "opened_at": "2026-05-29T10:00:00+05:30"},
    ])
    assert len(daily.stale_paper_positions()) == 1
    positions = storage.read_json("positions.json", [])
    assert any(p["status"] == "CLOSED" and p["symbol"] == "INFY" for p in positions)


def test_reset_stale_paper_affects_only_paper_state(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import scripts.daily_start as daily

    storage.write_json("positions.json", [
        {"mode": "PAPER", "status": "OPEN", "symbol": "SBIN", "order_id": "paper-1", "opened_at": "2026-05-29T10:00:00+05:30"},
        {"mode": "LIVE", "status": "OPEN", "symbol": "TCS", "order_id": "live-1", "opened_at": "2026-05-29T10:00:00+05:30"},
    ])
    out = daily.reset_stale_paper_positions()
    positions = storage.read_json("positions.json", [])
    paper = next(p for p in positions if p["order_id"] == "paper-1")
    live = next(p for p in positions if p["order_id"] == "live-1")
    assert paper["status"] == "STALE_CLEARED"
    assert paper["exit_reason"] == "STALE_CLEARED"
    assert paper["stale_clear_accounting"] == "NON_ECONOMIC_NO_FILL_NO_PNL"
    assert live["status"] == "OPEN"
    assert out["real_broker_touched"] is False


def test_daily_start_market_closed_path_does_not_call_dhan(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import scripts.daily_start as daily

    monkeypatch.setattr(daily, "confirm_root", lambda: None)
    monkeypatch.setattr(daily, "confirm_venv", lambda: None)
    monkeypatch.setattr(daily, "create_checkpoint", lambda: tmp_path / "backup.tar.gz")
    monkeypatch.setattr(daily, "force_paper_mode", lambda: {"returncode": 0})
    monkeypatch.setattr(daily, "verify_live_flags", lambda: {"trading_mode": "PAPER", "LIVE_NOT_ALLOWED": True, "live_order_enabled": False, "allow_live_trading": False, "safe": True})
    monkeypatch.setattr(daily, "cleanup_legacy_runtime", lambda: {"cleanup_result": "NO_LEGACY_RUNTIME_FOUND", "legacy_sessions_found": [], "legacy_processes_found": [], "safety_result": "SAFE_TO_CLEAN_LEGACY_RUNTIME"})
    monkeypatch.setattr(daily, "run_eod_reconcile", lambda: {"open_positions_count": 0})
    monkeypatch.setattr(daily, "stale_paper_positions", lambda: [])
    monkeypatch.setattr(daily, "restart_engine", lambda: {"returncode": 0})
    monkeypatch.setattr(daily, "run_local_checks", lambda: {"/positions": []})
    monkeypatch.setattr(daily, "run_dhan_budget", lambda: {"cooldown_until": None, "safe_to_call_dhan_now": True, "dhan_call_attempted": False})
    monkeypatch.setattr(daily, "run_canary_if_enabled", lambda enabled: {"final_verdict": "WAIT_FOR_MARKET_OPEN", "market_status": "WEEKEND_CLOSED", "dhan_request_attempted": False})
    monkeypatch.setattr(daily, "run_monday_validation_if_safe", lambda canary: {"next_action": "SKIPPED"})
    monkeypatch.setattr(daily, "run_status_summary", lambda: {"paper_auto_approval": "STOPPED", "final_verdict": "MARKET_CLOSED_SAFE", "paper_readiness": "MARKET_CLOSED_SAFE"})
    monkeypatch.setattr(daily, "daily_session_rollover", lambda: {"status": "ROLLED"})
    monkeypatch.setattr(daily, "arm_market_open_supervisor", lambda disabled=False: {"requested": True, "armed": True, "tmux_session": "nse-market-open-supervisor"})
    out = daily.run_daily_start(_args(no_canary=False))
    assert out["canary"]["dhan_request_attempted"] is False
    assert out["final_verdict"] == "WAIT_FOR_MARKET_OPEN"
    assert out["market_open_supervisor"]["armed"] is True


def test_daily_start_cooldown_path_does_not_call_dhan(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import scripts.daily_start as daily

    monkeypatch.setattr(daily, "confirm_root", lambda: None)
    monkeypatch.setattr(daily, "confirm_venv", lambda: None)
    monkeypatch.setattr(daily, "create_checkpoint", lambda: tmp_path / "backup.tar.gz")
    monkeypatch.setattr(daily, "force_paper_mode", lambda: {"returncode": 0})
    monkeypatch.setattr(daily, "verify_live_flags", lambda: {"trading_mode": "PAPER", "LIVE_NOT_ALLOWED": True, "live_order_enabled": False, "allow_live_trading": False, "safe": True})
    monkeypatch.setattr(daily, "cleanup_legacy_runtime", lambda: {"cleanup_result": "NO_LEGACY_RUNTIME_FOUND", "legacy_sessions_found": [], "legacy_processes_found": [], "safety_result": "SAFE_TO_CLEAN_LEGACY_RUNTIME"})
    monkeypatch.setattr(daily, "run_eod_reconcile", lambda: {"open_positions_count": 0})
    monkeypatch.setattr(daily, "stale_paper_positions", lambda: [])
    monkeypatch.setattr(daily, "restart_engine", lambda: {"returncode": 0})
    monkeypatch.setattr(daily, "run_local_checks", lambda: {"/positions": []})
    monkeypatch.setattr(daily, "run_dhan_budget", lambda: {"cooldown_until": "2099-01-01T00:00:00+00:00", "safe_to_call_dhan_now": False, "dhan_call_attempted": False})
    monkeypatch.setattr(daily, "run_canary_if_enabled", lambda enabled: {"final_verdict": "PROVIDER_COOLDOWN_ACTIVE", "dhan_request_attempted": False})
    monkeypatch.setattr(daily, "run_monday_validation_if_safe", lambda canary: {"next_action": "SKIPPED"})
    monkeypatch.setattr(daily, "run_status_summary", lambda: {"paper_auto_approval": "STOPPED", "final_verdict": "DATA_COOLDOWN"})
    monkeypatch.setattr(daily, "daily_session_rollover", lambda: {"status": "ROLLED"})
    monkeypatch.setattr(daily, "arm_market_open_supervisor", lambda disabled=False: {"requested": True, "armed": True})
    out = daily.run_daily_start(_args(no_canary=False))
    assert out["canary"]["dhan_request_attempted"] is False
    assert out["final_verdict"] == "PROVIDER_COOLDOWN_ACTIVE"


def test_arm_market_open_supervisor_uses_canonical_tmux(monkeypatch):
    import scripts.daily_start as daily

    calls = []
    monkeypatch.setattr(daily, "tmux_session_exists", lambda name: False)

    def fake_start(name, command, timeout=10):
        calls.append((name, command, timeout))
        return SimpleNamespace(returncode=0, stderr="")

    monkeypatch.setattr(daily, "start_tmux_session", fake_start)
    out = daily.arm_market_open_supervisor()

    assert out["armed"] is True
    assert calls[0][0] == "nse-market-open-supervisor"
    assert "scripts/market_open_supervisor.py --paper" in calls[0][1]


def test_arm_market_open_supervisor_is_idempotent(monkeypatch):
    import scripts.daily_start as daily

    monkeypatch.setattr(daily, "tmux_session_exists", lambda name: name == "nse-market-open-supervisor")
    monkeypatch.setattr(daily, "start_tmux_session", lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("must not spawn duplicate supervisor")))

    out = daily.arm_market_open_supervisor()

    assert out["armed"] is True
    assert out["already_running"] is True
    assert out["tmux_session"] == "nse-market-open-supervisor"


def test_market_open_supervisor_starts_paper_when_gates_pass(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import scripts.market_open_supervisor as supervisor

    calls = {"start": 0}
    monkeypatch.setattr(supervisor, "LOG_FILE", tmp_path / "market_open_supervisor_events.jsonl")
    monkeypatch.setattr(supervisor, "load_config", lambda: _cfg(paper_auto_approval=True, symbols=["RELIANCE"]))
    monkeypatch.setattr(supervisor, "calendar_status", lambda _segment="NSE_EQ": {"market_open": True, "calendar_status": "MARKET_OPEN"})
    monkeypatch.setattr(supervisor, "warmup_market_data", lambda *_args, **_kwargs: {"status": "CORE_DATA_READY"})
    monkeypatch.setattr(supervisor, "provider_readiness_state", lambda _cfg: {"provider_readiness_state": "PROVIDER_FRESH_ENOUGH"})
    monkeypatch.setattr(supervisor, "final_30_lock_status", lambda: {"final_30_lock_status": "LOCKED", "final_30_count": 30, "runtime_scan_symbols_count": 30})
    monkeypatch.setattr(
        supervisor,
        "_run_final30_trade_data_repair_if_needed",
        lambda _cfg, _lock, _provider: {"ready": True, "status": "FINAL30_TRADE_DATA_READY", "full_scan_used": False},
    )
    monkeypatch.setattr(supervisor, "canonical_paper_session_active", lambda: False)
    monkeypatch.setattr(supervisor, "duplicate_session_blocker", lambda: {"duplicate_session_blocked": False})
    monkeypatch.setattr(supervisor, "cleanup_legacy_runtime", lambda: {"cleanup_result": "NO_LEGACY_RUNTIME_FOUND"})
    monkeypatch.setattr(
        "app.runtime_lifecycle_coordinator.active_runtime_lease",
        lambda: {"active": True, "status": "LEASE_ACTIVE", "lease": {"generation": 12, "session_id": "PS-SUP"}},
    )

    def fake_start():
        calls["start"] += 1
        return {"status": "PAPER_SESSION_START_REQUESTED"}

    monkeypatch.setattr(supervisor, "start_paper_session", fake_start)
    out = supervisor.supervisor_once(_args(discovery_timeout_seconds=1, sleep_cap_seconds=0))

    assert out["phase"] == "PAPER_SESSION_RUNNING"
    assert calls["start"] == 1
    assert storage.read_json("war_room_paper_auto_approval.json", {})["enabled"] is True
    assert out["paper_auto_approval"]["policy"] == "AUTO_ENABLED_FOR_PAPER"


def test_market_open_supervisor_blocks_session_until_final30_trade_data_ready(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import scripts.market_open_supervisor as supervisor

    monkeypatch.setattr(supervisor, "LOG_FILE", tmp_path / "market_open_supervisor_events.jsonl")
    monkeypatch.setattr(supervisor, "load_config", lambda: _cfg(paper_auto_approval=True, symbols=["RELIANCE"]))
    monkeypatch.setattr(supervisor, "calendar_status", lambda _segment="NSE_EQ": {"market_open": True, "calendar_status": "MARKET_OPEN"})
    monkeypatch.setattr(supervisor, "warmup_market_data", lambda *_args, **_kwargs: {"status": "CORE_DATA_READY"})
    monkeypatch.setattr(supervisor, "provider_readiness_state", lambda _cfg: {"provider_readiness_state": "PROVIDER_FRESH_ENOUGH"})
    monkeypatch.setattr(
        supervisor,
        "final_30_lock_status",
        lambda: {
            "final_30_lock_status": "LOCKED",
            "final_30_count": 30,
            "runtime_scan_symbols_count": 30,
            "final_30_symbols": [f"SYM{i:02d}" for i in range(30)],
        },
    )
    monkeypatch.setattr(supervisor, "canonical_paper_session_active", lambda: False)
    monkeypatch.setattr(supervisor, "duplicate_session_blocker", lambda: {"duplicate_session_blocked": False})
    monkeypatch.setattr(supervisor, "cleanup_legacy_runtime", lambda: {"cleanup_result": "NO_LEGACY_RUNTIME_FOUND"})
    monkeypatch.setattr(
        supervisor,
        "_run_final30_trade_data_repair_if_needed",
        lambda _cfg, _lock, _provider: {
            "ready": False,
            "status": "NO_DATA_READY_CANDIDATES",
            "blocker": "NO_DATA_READY_CANDIDATES",
            "full_scan_used": False,
        },
    )
    monkeypatch.setattr(supervisor, "start_paper_session", lambda: (_ for _ in ()).throw(AssertionError("must not start until Final30 trade data is ready")))

    out = supervisor.supervisor_once(_args(discovery_timeout_seconds=1, sleep_cap_seconds=0))

    assert out["phase"] == "FINAL30_TRADE_DATA_NOT_READY"
    assert out["status"] == "BLOCKED_DUE_TO_FINAL30_TRADE_DATA"
    assert out["paper_session_restart"]["status"] == "PAPER_SESSION_NOT_STARTED_GATES_NOT_READY"
    assert out["final30_trade_data"]["full_scan_used"] is False
    assert storage.read_json("war_room_paper_auto_approval.json", {}) == {}


def test_market_open_supervisor_repairs_locked_final30_stale_ltp_and_rebuilds_truth(monkeypatch):
    import app.final30_hydration as hydration
    import scripts.market_open_supervisor as supervisor

    symbols = [f"SYM{i:02d}" for i in range(30)]
    marker = {
        "verified_final30_snapshot": {"snapshot_status": "FINAL30_TRADE_DATA_READY", "trade_data_ready_count": 30},
        "runtime_integration": {"final_status": "READY_FOR_PAPER_RUNTIME", "next_safe_action": "EVALUATE_DATA_READY_SYMBOLS"},
    }
    preflights = iter([
        {
            "final30_trade_data_status": "FINAL30_NOT_TRADE_READY",
            "exact_blocker": "NO_DATA_READY_CANDIDATES",
            "trade_data_ready_count": 0,
            "bad_symbols": [{"symbol": symbol, "reason": "STALE_LTP"} for symbol in symbols],
            "next_data_action": "RUN_FINAL30_HYDRATION_OR_REPLACEMENT",
        },
        {
            "final30_trade_data_status": "FINAL30_TRADE_DATA_READY",
            "exact_blocker": None,
            "trade_data_ready_count": 30,
            "bad_symbols": [],
            "next_data_action": "EVALUATE_DATA_READY_SYMBOLS",
        },
    ])
    calls = {"hydrate": 0}

    monkeypatch.setattr(hydration, "final30_trade_data_preflight", lambda _symbols, _cfg: next(preflights))
    monkeypatch.setattr(
        hydration,
        "hydrate_or_replace_final30",
        lambda _cfg, no_heal=False: calls.__setitem__("hydrate", calls["hydrate"] + 1) or {
            "status": "FINAL30_TRADE_DATA_READY",
            "action": "FINAL30_BOUNDED_LTP_REFRESH",
            "refresh_attempted_count": 30,
            "full_scan_used": False,
        },
    )
    monkeypatch.setattr(supervisor, "_post_repair_readiness_snapshot", lambda: marker)

    out = supervisor._run_final30_trade_data_repair_if_needed(
        _cfg(),
        {"final_30_lock_status": "LOCKED", "final_30_symbols": symbols},
        {"provider_readiness_state": "PROVIDER_FAILED", "provider_status": "NO_DATA"},
    )

    assert calls["hydrate"] == 1
    assert out["ready"] is True
    assert out["hydration_run"]["action"] == "FINAL30_BOUNDED_LTP_REFRESH"
    assert out["post_repair_readiness"] == marker
    assert out["symbols_checked_count"] == 30
    assert out["full_scan_used"] is False


def test_market_open_supervisor_repairs_ltp_only_candles_before_final30_fail(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import scripts.market_open_supervisor as supervisor

    symbols = [f"SYM{i:02d}" for i in range(35)]
    warmup_calls: list[dict[str, object]] = []
    provider_calls = {"count": 0}
    lock_calls = {"count": 0}

    monkeypatch.setattr(supervisor, "LOG_FILE", tmp_path / "market_open_supervisor_events.jsonl")
    monkeypatch.setattr(supervisor, "load_config", lambda: _cfg(symbols=["RELIANCE"], market_open_active_refresh_max_symbols=40))
    monkeypatch.setattr(supervisor, "calendar_status", lambda _segment="NSE_EQ": {"market_open": True, "calendar_status": "MARKET_OPEN"})
    monkeypatch.setattr(supervisor, "canonical_paper_session_active", lambda: False)
    monkeypatch.setattr(supervisor, "duplicate_session_blocker", lambda: {"duplicate_session_blocked": False})
    monkeypatch.setattr(supervisor, "cleanup_legacy_runtime", lambda: {"cleanup_result": "NO_LEGACY_RUNTIME_FOUND"})
    monkeypatch.setattr(supervisor, "start_paper_session", lambda: {"status": "PAPER_SESSION_START_REQUESTED"})
    monkeypatch.setattr(supervisor, "build_active_universe", lambda _cfg: {
        "active_universe_count": len(symbols),
        "live_symbols_checked_count": len(symbols),
        "avoided_full_scan_count": 3500 - len(symbols),
        "symbols": symbols,
        "api_budget": {"api_budget_status": "AVAILABLE"},
    })
    monkeypatch.setattr(supervisor, "adaptive_status", lambda _cfg: {"final30_status": "FINAL30_LOCKED"})

    def fake_warmup(requested, _cfg, **kwargs):
        warmup_calls.append({"symbols": list(requested), **kwargs})
        return {"status": "CORE_DATA_READY", "symbols_fetch_attempted_count": len(requested)}

    def fake_provider(_cfg):
        provider_calls["count"] += 1
        if provider_calls["count"] <= 2:
            return {
                "provider_readiness_state": "PROVIDER_PARTIAL_READY",
                "provider_status": "OK",
                "fresh_ltp_count": 35,
                "fresh_candle_count": 0,
                "candle_missing_count": 35,
                "cooldown_active": False,
                "provider_error_summary": "CORE_LTP_ONLY",
            }
        return {
            "provider_readiness_state": "CORE_DATA_READY",
            "provider_status": "OK",
            "fresh_ltp_count": 35,
            "fresh_candle_count": 35,
            "candle_missing_count": 0,
            "cooldown_active": False,
        }

    def fake_lock():
        lock_calls["count"] += 1
        if lock_calls["count"] == 1:
            return {"final_30_lock_status": "BLOCK_NEW_ORDERS", "final_30_count": 0}
        return {"final_30_lock_status": "LOCKED", "final_30_count": 30, "runtime_scan_symbols_count": 30}

    monkeypatch.setattr(supervisor, "warmup_market_data", fake_warmup)
    monkeypatch.setattr(supervisor, "provider_readiness_state", fake_provider)
    monkeypatch.setattr(supervisor, "final_30_lock_status", fake_lock)
    monkeypatch.setattr(
        supervisor,
        "_run_final30_trade_data_repair_if_needed",
        lambda _cfg, _lock, _provider: {"ready": True, "status": "FINAL30_TRADE_DATA_READY", "full_scan_used": False},
    )

    out = supervisor.supervisor_once(_args(discovery_timeout_seconds=1, sleep_cap_seconds=0))

    active_repairs = [call for call in warmup_calls if call.get("mode") == "active_universe"]
    assert active_repairs
    assert active_repairs[-1]["force"] is True
    assert len(active_repairs[-1]["symbols"]) == len(symbols)
    assert out["phase"] == "PAPER_SESSION_RUNNING"
    assert out["final_30_count"] == 30


def test_daily_start_report_includes_paper_entry_allowed_field(monkeypatch, tmp_path):
    from types import SimpleNamespace
    _tmp_data(monkeypatch, tmp_path)
    import scripts.daily_start as daily

    monkeypatch.setattr(daily, "load_config", lambda: SimpleNamespace(
        trading_mode="PAPER", allow_live_trading=False, dhan_live_order_enabled=False,
        paper_max_open_positions=10, max_open_positions=1,
        paper_max_trades_per_day=10, max_trades_per_day=3,
        nse_no_new_entries_after_ist="15:10",
    ))
    storage.write_json("positions.json", [])
    storage.write_json("orders.json", [])
    storage.write_json("daily_state.json", {"paper_trades": 0})

    gate = daily.paper_entry_allowed()
    assert "safe" in gate
    assert "blockers" in gate
    assert "safety_blockers" in gate
    assert "paper_transaction_blocker" in gate
    assert "runtime_schema_blockers" in gate
    assert "runtime_contradictions" in gate


def test_daily_start_final_verdict_not_ready_when_paper_entry_allowed_false(monkeypatch):
    import scripts.daily_start as daily

    paper_entry_gate = {"safe": False, "blockers": ["LIVE_NOT_ALLOWED_FALSE"]}
    live = {"safe": True}
    canary = {"final_verdict": "CANARY_DATA_OK"}
    status = {}
    verdict = daily.final_verdict(live, False, canary, status, paper_entry_gate=paper_entry_gate)
    assert verdict == "DAILY_START_BLOCKED_BY_PAPER_ENTRY_GATE"


def test_daily_start_final_verdict_ready_when_paper_entry_allowed_true(monkeypatch):
    import scripts.daily_start as daily

    paper_entry_gate = {"safe": True, "blockers": []}
    live = {"safe": True}
    canary = {"final_verdict": "CANARY_DATA_OK"}
    status = {}
    verdict = daily.final_verdict(live, False, canary, status, paper_entry_gate=paper_entry_gate)
    assert verdict == "DAILY_START_READY"


def test_daily_start_final_verdict_non_ready_verdicts_not_blocked_by_paper_entry_gate(monkeypatch):
    import scripts.daily_start as daily

    paper_entry_gate = {"safe": False, "blockers": ["SOME_BLOCKER"]}
    live = {"safe": True}
    canary = {"final_verdict": "WAIT_FOR_MARKET_OPEN"}
    status = {}
    verdict = daily.final_verdict(live, False, canary, status, paper_entry_gate=paper_entry_gate)
    assert verdict == "WAIT_FOR_MARKET_OPEN"


def test_daily_start_final_verdict_blocks_ready_when_paper_entry_allowed_false_via_fallback(monkeypatch):
    import scripts.daily_start as daily

    paper_entry_gate = {"safe": False, "blockers": ["SCHEMA_BLOCKER"]}
    live = {"safe": True}
    canary = {"final_verdict": "CANARY_DATA_OK"}
    status = {"final_verdict": "SOME_OTHER_KNOWN_VERDICT"}
    verdict = daily.final_verdict(live, False, canary, status, paper_entry_gate=paper_entry_gate)
    assert verdict == "DAILY_START_BLOCKED_BY_PAPER_ENTRY_GATE"


def test_daily_start_run_output_includes_paper_entry_allowed_section(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import scripts.daily_start as daily

    monkeypatch.setattr(daily, "confirm_root", lambda: None)
    monkeypatch.setattr(daily, "confirm_venv", lambda: None)
    monkeypatch.setattr(daily, "create_checkpoint", lambda: tmp_path / "backup.tar.gz")
    monkeypatch.setattr(daily, "force_paper_mode", lambda: {"returncode": 0})
    monkeypatch.setattr(daily, "verify_live_flags", lambda: {"trading_mode": "PAPER", "LIVE_NOT_ALLOWED": True, "live_order_enabled": False, "allow_live_trading": False, "safe": True})
    monkeypatch.setattr(daily, "cleanup_legacy_runtime", lambda: {"cleanup_result": "NO_LEGACY_RUNTIME_FOUND", "legacy_sessions_found": [], "legacy_processes_found": [], "safety_result": "SAFE_TO_CLEAN_LEGACY_RUNTIME"})
    monkeypatch.setattr(daily, "run_eod_reconcile", lambda: {"open_positions_count": 0})
    monkeypatch.setattr(daily, "stale_paper_positions", lambda: [])
    monkeypatch.setattr(daily, "restart_engine", lambda: {"returncode": 0})
    monkeypatch.setattr(daily, "run_local_checks", lambda: {"/positions": []})
    monkeypatch.setattr(daily, "run_dhan_budget", lambda: {"cooldown_until": None, "safe_to_call_dhan_now": True, "dhan_call_attempted": False})
    monkeypatch.setattr(daily, "run_canary_if_enabled", lambda enabled: {"final_verdict": "CANARY_DATA_OK", "dhan_request_attempted": False})
    monkeypatch.setattr(daily, "run_monday_validation_if_safe", lambda canary: {"next_action": "SKIPPED"})
    monkeypatch.setattr(daily, "run_status_summary", lambda: {"paper_auto_approval": "STOPPED", "final_verdict": "PAPER_READY_WAITING_FOR_SIGNAL", "paper_readiness": "PAPER_READY_WAITING_FOR_SIGNAL", "ltp_status": "READY", "candle_status": "READY"})
    monkeypatch.setattr(daily, "daily_session_rollover", lambda: {"status": "ROLLED"})
    monkeypatch.setattr(daily, "arm_market_open_supervisor", lambda disabled=False: {"requested": False, "armed": False})
    monkeypatch.setattr(daily, "launch_paper_session_if_safe", lambda *a, **kw: {"requested": False, "launched": False})
    monkeypatch.setattr(daily, "arm_paper_auto_approval_after_startup", lambda *a, **kw: {"enabled": False, "status": "STOPPED", "policy": "BLOCKED"})
    monkeypatch.setattr(daily, "launch_codex_if_requested", lambda *a, **kw: {"requested": False, "launched": False})
    monkeypatch.setattr(daily, "_day_controller_status", lambda: {})
    gate_called = []

    def fake_gate():
        gate_called.append(True)
        return {"safe": True, "blockers": [], "safety_blockers": [], "paper_transaction_blocker": None, "runtime_schema_blockers": [], "runtime_contradictions": []}

    monkeypatch.setattr(daily, "paper_entry_allowed", fake_gate)

    out = daily.run_daily_start(_args(no_canary=False))
    assert "paper_entry_allowed" in out
    assert out["paper_entry_allowed"]["safe"] is True
    assert gate_called


def test_daily_start_operator_summary_includes_paper_entry_gate(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import scripts.daily_start as daily

    monkeypatch.setattr(daily, "confirm_root", lambda: None)
    monkeypatch.setattr(daily, "confirm_venv", lambda: None)
    monkeypatch.setattr(daily, "create_checkpoint", lambda: tmp_path / "backup.tar.gz")
    monkeypatch.setattr(daily, "force_paper_mode", lambda: {"returncode": 0})
    monkeypatch.setattr(daily, "verify_live_flags", lambda: {"trading_mode": "PAPER", "LIVE_NOT_ALLOWED": True, "live_order_enabled": False, "allow_live_trading": False, "safe": True})
    monkeypatch.setattr(daily, "cleanup_legacy_runtime", lambda: {"cleanup_result": "NO_LEGACY_RUNTIME_FOUND"})
    monkeypatch.setattr(daily, "run_eod_reconcile", lambda: {"open_positions_count": 0})
    monkeypatch.setattr(daily, "stale_paper_positions", lambda: [])
    monkeypatch.setattr(daily, "restart_engine", lambda: {"returncode": 0})
    monkeypatch.setattr(daily, "run_local_checks", lambda: {"/positions": []})
    monkeypatch.setattr(daily, "run_dhan_budget", lambda: {"cooldown_until": None, "safe_to_call_dhan_now": True})
    monkeypatch.setattr(daily, "run_canary_if_enabled", lambda enabled: {"final_verdict": "CANARY_DATA_OK", "dhan_request_attempted": False})
    monkeypatch.setattr(daily, "run_monday_validation_if_safe", lambda canary: {"next_action": "SKIPPED"})
    monkeypatch.setattr(daily, "run_status_summary", lambda: {"paper_auto_approval": "STOPPED", "final_verdict": "PAPER_READY_WAITING_FOR_SIGNAL", "paper_readiness": "PAPER_READY_WAITING_FOR_SIGNAL", "ltp_status": "READY", "candle_status": "READY"})
    monkeypatch.setattr(daily, "daily_session_rollover", lambda: {"status": "ROLLED"})
    monkeypatch.setattr(daily, "arm_market_open_supervisor", lambda disabled=False: {"requested": False, "armed": False})
    monkeypatch.setattr(daily, "launch_paper_session_if_safe", lambda *a, **kw: {"requested": False, "launched": False})
    monkeypatch.setattr(daily, "arm_paper_auto_approval_after_startup", lambda *a, **kw: {"enabled": False, "status": "STOPPED", "policy": "BLOCKED"})
    monkeypatch.setattr(daily, "launch_codex_if_requested", lambda *a, **kw: {"requested": False, "launched": False})
    monkeypatch.setattr(daily, "_day_controller_status", lambda: {})

    def fake_gate_blocked():
        return {"safe": False, "blockers": ["TEST_BLOCKER"], "safety_blockers": [], "paper_transaction_blocker": None, "runtime_schema_blockers": [], "runtime_contradictions": []}

    monkeypatch.setattr(daily, "paper_entry_allowed", fake_gate_blocked)

    out = daily.run_daily_start(_args(no_canary=False))
    summary = out.get("operator_summary", {})
    safety = summary.get("SAFETY", {})
    assert safety.get("paper_entry_allowed_safe") is False
    assert "TEST_BLOCKER" in (safety.get("paper_entry_allowed_blockers") or [])


def test_daily_start_final_verdict_ready_when_warning_only_contradiction_and_gate_safe(monkeypatch):
    import scripts.daily_start as daily

    paper_entry_gate = {"safe": True, "blockers": []}
    live = {"safe": True}
    canary = {"final_verdict": "CANARY_DATA_OK"}
    status = {"final_verdict": "NO_VALID_SETUP_BUT_SYSTEM_READY"}
    verdict = daily.final_verdict(live, False, canary, status, paper_entry_gate=paper_entry_gate)
    assert verdict == "NO_VALID_SETUP_BUT_SYSTEM_READY"


def test_market_open_supervisor_does_not_start_duplicate_paper_session(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import scripts.market_open_supervisor as supervisor

    monkeypatch.setattr(supervisor, "LOG_FILE", tmp_path / "market_open_supervisor_events.jsonl")
    monkeypatch.setattr(supervisor, "load_config", lambda: _cfg(paper_auto_approval=False, symbols=["RELIANCE"]))
    monkeypatch.setattr(supervisor, "calendar_status", lambda _segment="NSE_EQ": {"market_open": True, "calendar_status": "MARKET_OPEN"})
    monkeypatch.setattr(supervisor, "warmup_market_data", lambda *_args, **_kwargs: {"status": "CORE_DATA_READY"})
    monkeypatch.setattr(supervisor, "provider_readiness_state", lambda _cfg: {"provider_readiness_state": "PROVIDER_FRESH_ENOUGH"})
    monkeypatch.setattr(supervisor, "final_30_lock_status", lambda: {"final_30_lock_status": "LOCKED", "final_30_count": 30, "runtime_scan_symbols_count": 30})
    monkeypatch.setattr(
        supervisor,
        "_run_final30_trade_data_repair_if_needed",
        lambda _cfg, _lock, _provider: {"ready": True, "status": "FINAL30_TRADE_DATA_READY", "full_scan_used": False},
    )
    monkeypatch.setattr(supervisor, "canonical_paper_session_active", lambda: True)
    monkeypatch.setattr(supervisor, "duplicate_session_blocker", lambda: {"duplicate_session_blocked": False})
    monkeypatch.setattr(supervisor, "cleanup_legacy_runtime", lambda: {"cleanup_result": "NO_LEGACY_RUNTIME_FOUND"})
    monkeypatch.setattr(supervisor, "start_paper_session", lambda: (_ for _ in ()).throw(AssertionError("must not start duplicate paper session")))
    monkeypatch.setattr(
        "app.runtime_lifecycle_coordinator.active_runtime_lease",
        lambda: {"active": True, "status": "LEASE_ACTIVE", "lease": {"generation": 13, "session_id": "PS-SUP"}},
    )

    out = supervisor.supervisor_once(_args(discovery_timeout_seconds=1, sleep_cap_seconds=0))

    assert out["phase"] == "PAPER_SESSION_RUNNING"
    assert out["status"] == "PAPER_SESSION_ALREADY_RUNNING"
    assert storage.read_json("war_room_paper_auto_approval.json", {})["enabled"] is True


def test_market_open_supervisor_retries_provider_without_starting_session(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import scripts.market_open_supervisor as supervisor

    monkeypatch.setattr(supervisor, "LOG_FILE", tmp_path / "market_open_supervisor_events.jsonl")
    monkeypatch.setattr(supervisor, "load_config", lambda: _cfg(symbols=["RELIANCE"]))
    monkeypatch.setattr(supervisor, "calendar_status", lambda _segment="NSE_EQ": {"market_open": True, "calendar_status": "MARKET_OPEN"})
    monkeypatch.setattr(supervisor, "warmup_market_data", lambda *_args, **_kwargs: {"status": "STALE_CACHE"})
    monkeypatch.setattr(
        supervisor,
        "provider_readiness_state",
        lambda _cfg: {"provider_readiness_state": "PROVIDER_STALE_CACHE_ONLY", "next_retry_time": "2026-06-05T04:00:00+00:00", "fresh_ltp_count": 0, "missing_ltp_count": 1, "stale_ltp_count": 1},
    )
    monkeypatch.setattr(supervisor, "cleanup_legacy_runtime", lambda: {"cleanup_result": "NO_LEGACY_RUNTIME_FOUND"})
    monkeypatch.setattr(
        supervisor,
        "start_paper_session",
        lambda: {"status": "PAPER_SESSION_START_REQUESTED", "canonical_session_restarted": True, "restart_reason": "MARKET_OPEN_SESSION_STOPPED", "duplicate_session_blocked": False},
    )
    out = supervisor.supervisor_once(_args(discovery_timeout_seconds=1, sleep_cap_seconds=0))

    assert out["phase"] == "MARKET_OPEN_BUT_PROVIDER_NOT_READY"
    assert out["provider_readiness_state"] == "PROVIDER_STALE_CACHE_ONLY"
    assert out["canonical_session_restarted"] is False
    assert out["paper_session_restart"]["status"] == "PAPER_SESSION_NOT_STARTED_GATES_NOT_READY"
    assert out["next_safe_command"] == "nse-market-open-validation --paper --hydrate-and-validate"


def test_market_open_supervisor_uses_adaptive_universe_not_full_discovery(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import scripts.market_open_supervisor as supervisor

    monkeypatch.setattr(supervisor, "LOG_FILE", tmp_path / "market_open_supervisor_events.jsonl")
    monkeypatch.setattr(supervisor, "load_config", lambda: _cfg(symbols=["RELIANCE"]))
    monkeypatch.setattr(supervisor, "calendar_status", lambda _segment="NSE_EQ": {"market_open": True, "calendar_status": "MARKET_OPEN"})
    monkeypatch.setattr(supervisor, "warmup_market_data", lambda *_args, **_kwargs: {"status": "CORE_DATA_READY"})
    monkeypatch.setattr(supervisor, "provider_readiness_state", lambda _cfg: {"provider_readiness_state": "PROVIDER_FRESH_ENOUGH"})
    monkeypatch.setattr(supervisor, "cleanup_legacy_runtime", lambda: {"cleanup_result": "NO_LEGACY_RUNTIME_FOUND"})
    states = iter([
        {"final_30_lock_status": "MISSING", "final_30_count": 0},
        {"final_30_lock_status": "MISSING", "final_30_count": 0},
    ])
    monkeypatch.setattr(supervisor, "final_30_lock_status", lambda: next(states))
    monkeypatch.setattr(
        supervisor,
        "build_active_universe",
        lambda _cfg: {"active_universe_count": 25, "live_symbols_checked_count": 25, "avoided_full_scan_count": 3475, "api_budget": {"api_budget_status": "AVAILABLE"}},
    )
    monkeypatch.setattr(supervisor, "adaptive_status", lambda _cfg: {"universe_mode": "ADAPTIVE_DEFAULT", "progressive_lock_status": "MISSING"})
    monkeypatch.setattr(
        supervisor,
        "start_paper_session",
        lambda: {"status": "PAPER_SESSION_START_REQUESTED", "canonical_session_restarted": True, "restart_reason": "MARKET_OPEN_SESSION_STOPPED", "duplicate_session_blocked": False},
    )

    out = supervisor.supervisor_once(_args(discovery_timeout_seconds=1, sleep_cap_seconds=0))

    assert out["phase"] == "FINAL30_MISSING"
    assert out["adaptive_universe"]["universe_mode"] == "ADAPTIVE_DEFAULT"
    assert out["canonical_session_restarted"] is False
    assert out["paper_session_restart"]["status"] == "PAPER_SESSION_NOT_STARTED_GATES_NOT_READY"
    assert out["next_safe_command"] == "nse-market-open-validation --paper --hydrate-and-validate"


def test_daily_start_preserves_no_setup_ready_verdict():
    import scripts.daily_start as daily

    live_flags = {"safe": True}
    canary = {"final_verdict": "CANARY_DATA_OK"}
    status = {"final_verdict": "NO_VALID_SETUP_BUT_SYSTEM_READY"}
    assert daily.final_verdict(live_flags, False, canary, status) == "NO_VALID_SETUP_BUT_SYSTEM_READY"


def test_nse_start_launcher_uses_project_root_and_daily_start():
    text = Path("/root/nse-trading-engine/scripts/nse_start.sh").read_text()
    assert 'APP_DIR="/root/nse-trading-engine"' in text
    assert "scripts/daily_start.py" in text


def test_daily_start_uses_nse_codex_not_raw_codex(monkeypatch):
    import scripts.daily_start as daily

    calls = []
    monkeypatch.setattr(daily.shutil, "which", lambda name: "/usr/local/bin/nse-codex" if name == "nse-codex" else None)
    monkeypatch.setattr(daily.subprocess, "Popen", lambda cmd, cwd: calls.append((cmd, cwd)))
    out = daily.launch_codex_if_requested(True, True)
    assert out["launcher"] == "/usr/local/bin/nse-codex"
    assert out["raw_codex_used"] is False
    assert calls[0][0] == ["/usr/local/bin/nse-codex"]


def test_start_command_existing_is_not_overwritten():
    start = Path("/usr/local/bin/start")
    if start.exists():
        text = start.read_text()
        assert "scripts/nse_start.sh" not in text


def _ready_status(**overrides):
    base = {
        "provider_status": "OK",
        "ltp_status": "READY",
        "candle_status": "READY",
        "paper_readiness": "PAPER_READY_WAITING_FOR_SIGNAL",
        "final_verdict": "PAPER_READY_WAITING_FOR_SIGNAL",
    }
    base.update(overrides)
    return base


def _locked_final30(**overrides):
    base = {
        "final_30_lock_status": "LOCKED",
        "final_30_count": 30,
        "final_30_health": "OK",
        "final_30_symbols": [f"SYM{i}" for i in range(30)],
    }
    base.update(overrides)
    return base


def test_daily_start_happy_path_auto_approval_active(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import scripts.daily_start as daily

    monkeypatch.setattr(daily, "load_config", lambda: _cfg())
    monkeypatch.setattr(
        "app.runtime_lifecycle_coordinator.active_runtime_lease",
        lambda: {"active": True, "status": "LEASE_ACTIVE", "lease": {"generation": 4, "session_id": "PS-DAILY"}},
    )
    storage.write_json("positions.json", [])
    storage.write_json("orders.json", [])
    storage.write_json("daily_state.json", {"paper_trades": 0})

    out = daily.arm_paper_auto_approval_after_startup(
        _ready_status(),
        {"safe": True, "trading_mode": "PAPER", "LIVE_NOT_ALLOWED": True, "live_order_enabled": False, "allow_live_trading": False},
        _locked_final30(),
        now=daily.datetime(2026, 6, 8, 10, 0, tzinfo=daily.IST),
        morning_acceptance=_ready_morning_acceptance(),
    )

    state = storage.read_json("war_room_paper_auto_approval.json", {})
    assert out["status"] == "PAPER_AUTO_APPROVAL_ACTIVE_FOR_TODAY"
    assert out["policy"] == "AUTO_ENABLED_FOR_PAPER"
    assert state["enabled"] is True
    assert state["status"] == "RUNNING"
    assert state["live_order_enabled"] is False
    assert state["allow_live_trading"] is False
    assert state["real_broker_order_path_called"] is False
    assert state["credentials_printed"] is False


def test_daily_start_morning_acceptance_blocks_session_launch(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import scripts.daily_start as daily

    import app.paper_session_control as control

    monkeypatch.setattr(control, "canonical_paper_session_active", lambda: False)
    monkeypatch.setattr(control, "duplicate_session_blocker", lambda: {"duplicate_session_blocked": False})
    monkeypatch.setattr(control, "legacy_paper_sessions", lambda: [])
    monkeypatch.setattr(control, "start_tmux_session", lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("must not start paper session")))

    out = daily.launch_paper_session_if_safe(
        {"safe_next_action": "RUN_PAPER_SESSION"},
        {"safe": True},
        final30_lock=_locked_final30(),
        morning_acceptance={
            "final_verdict": "WAITING_FOR_PROVIDER_DATA",
            "ready_to_run_paper": False,
            "can_start_now": False,
            "should_not_start": True,
            "primary_blocker": "PROVIDER_NOT_READY",
            "next_safe_action": "RUN_PROVIDER_HYDRATION",
        },
    )

    assert out["launched"] is False
    assert out["reason"] == "MORNING_ACCEPTANCE_BLOCKED"
    assert out["block_reason"] == "PROVIDER_NOT_READY"


def test_daily_start_morning_acceptance_ready_launches_inactive_session(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import scripts.daily_start as daily

    import app.paper_session_control as control
    import app.runtime_lifecycle_coordinator as coord

    calls = {"start": 0}
    monkeypatch.setattr(daily, "load_config", lambda: _cfg())
    monkeypatch.setattr(control, "canonical_paper_session_active", lambda: False)
    monkeypatch.setattr(control, "duplicate_session_blocker", lambda: {"duplicate_session_blocked": False})
    monkeypatch.setattr(control, "legacy_paper_sessions", lambda: [])
    monkeypatch.setattr(control, "start_tmux_session", lambda *_args, **_kwargs: calls.__setitem__("start", calls["start"] + 1) or SimpleNamespace(returncode=0, stderr=""))
    monkeypatch.setattr(coord, "_tmux_pane_pid", lambda *_args, **_kwargs: 4242)
    monkeypatch.setattr(
        coord,
        "process_identity",
        lambda pid: {
            "pid": pid,
            "alive": True,
            "identity": "test-process-identity",
            "process_start_time": "123",
            "executable": "/usr/bin/python",
            "command": "nse-paper-session --interval-seconds 60",
        },
    )

    out = daily.launch_paper_session_if_safe(
        {"safe_next_action": "RUN_PAPER_SESSION"},
        {"safe": True},
        final30_lock=_locked_final30(),
        morning_acceptance=_ready_morning_acceptance(),
    )

    assert out["requested"] is True
    assert out["launched"] is True
    assert calls["start"] == 1


def test_daily_start_morning_acceptance_blocks_persisted_auto_approval(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import scripts.daily_start as daily

    monkeypatch.setattr(daily, "load_config", lambda: _cfg())
    storage.write_json("positions.json", [])
    storage.write_json("orders.json", [])
    storage.write_json("daily_state.json", {"paper_trades": 0})

    out = daily.arm_paper_auto_approval_after_startup(
        _ready_status(),
        {"safe": True, "trading_mode": "PAPER", "LIVE_NOT_ALLOWED": True, "live_order_enabled": False, "allow_live_trading": False},
        _locked_final30(),
        now=daily.datetime(2026, 6, 8, 10, 0, tzinfo=daily.IST),
        morning_acceptance={
            "final_verdict": "WAITING_FOR_FINAL30_TRADE_DATA",
            "ready_to_run_paper": False,
            "can_start_now": False,
            "should_not_start": True,
            "primary_blocker": "FINAL30_TRADE_DATA_INSUFFICIENT",
            "next_safe_action": "RUN_FINAL30_HYDRATION_OR_REPLACEMENT",
        },
    )

    state = storage.read_json("war_room_paper_auto_approval.json", {})
    assert out["status"] == "STOPPED"
    assert "MORNING_ACCEPTANCE_BLOCKED" in out["blockers"]
    assert state["enabled"] is False
    assert state["status"] == "STOPPED"


def test_daily_start_auto_approval_blocks_live_unsafe(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import scripts.daily_start as daily

    monkeypatch.setattr(daily, "load_config", lambda: _cfg(allow_live_trading=True))
    out = daily.arm_paper_auto_approval_after_startup(
        _ready_status(),
        {"safe": False, "allow_live_trading": True, "live_order_enabled": False},
        _locked_final30(),
        now=daily.datetime(2026, 6, 8, 10, 0, tzinfo=daily.IST),
    )

    assert out["status"] == "STOPPED"
    assert "PAPER_SAFETY_FLAGS_UNSAFE" in out["blockers"]
    assert storage.read_json("war_room_paper_auto_approval.json", {})["enabled"] is False


def test_daily_start_auto_approval_blocks_provider_not_ready(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import scripts.daily_start as daily

    monkeypatch.setattr(daily, "load_config", lambda: _cfg())
    out = daily.arm_paper_auto_approval_after_startup(
        _ready_status(provider_status="DHAN_TOKEN_UNAUTHORIZED", ltp_status="BLOCKED", candle_status="BLOCKED", paper_readiness="PROVIDER_AUTH_FAILED"),
        {"safe": True},
        _locked_final30(),
        now=daily.datetime(2026, 6, 8, 10, 0, tzinfo=daily.IST),
    )

    assert out["status"] == "STOPPED"
    assert "PROVIDER_NOT_READY" in out["blockers"]


def test_daily_start_auto_approval_blocks_final30_missing(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import scripts.daily_start as daily

    monkeypatch.setattr(daily, "load_config", lambda: _cfg())
    out = daily.arm_paper_auto_approval_after_startup(
        _ready_status(),
        {"safe": True},
        {"final_30_lock_status": "MISSING", "final_30_count": 0},
        now=daily.datetime(2026, 6, 8, 10, 0, tzinfo=daily.IST),
    )

    assert out["status"] == "STOPPED"
    assert "FINAL30_NOT_LOCKED" in out["blockers"]


def test_daily_start_auto_approval_blocks_after_cutoff(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import scripts.daily_start as daily

    monkeypatch.setattr(daily, "load_config", lambda: _cfg(nse_no_new_entries_after_ist="10:00"))
    out = daily.arm_paper_auto_approval_after_startup(
        _ready_status(),
        {"safe": True},
        _locked_final30(),
        now=daily.datetime(2026, 6, 8, 10, 1, tzinfo=daily.IST),
    )

    assert out["status"] == "STOPPED"
    assert "NO_NEW_ENTRY_CUTOFF_PASSED" in out["blockers"]


def test_daily_start_auto_approval_blocks_risk_limit(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import scripts.daily_start as daily

    monkeypatch.setattr(daily, "load_config", lambda: _cfg(paper_max_open_positions=1))
    storage.write_json("positions.json", [{"mode": "PAPER", "status": "OPEN", "symbol": "RELIANCE"}])
    out = daily.arm_paper_auto_approval_after_startup(
        _ready_status(),
        {"safe": True},
        _locked_final30(),
        now=daily.datetime(2026, 6, 8, 10, 0, tzinfo=daily.IST),
        morning_acceptance=_ready_morning_acceptance(),
    )

    assert out["status"] == "STOPPED"
    assert "MAX_OPEN_POSITIONS_REACHED" in out["blockers"]


def test_daily_start_dry_run_optional_not_required(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import scripts.daily_start as daily

    monkeypatch.setattr(daily, "load_config", lambda: _cfg())
    monkeypatch.setattr(
        "app.runtime_lifecycle_coordinator.active_runtime_lease",
        lambda: {"active": True, "status": "LEASE_ACTIVE", "lease": {"generation": 14, "session_id": "PS-DAILY"}},
    )
    out = daily.arm_paper_auto_approval_after_startup(
        _ready_status(),
        {"safe": True},
        _locked_final30(),
        now=daily.datetime(2026, 6, 8, 10, 0, tzinfo=daily.IST),
        morning_acceptance=_ready_morning_acceptance(),
    )
    assert out["enabled"] is True
    assert out["policy"] == "AUTO_ENABLED_FOR_PAPER"


def test_daily_start_blocks_legacy_tmux_even_when_no_orders_or_positions(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import scripts.daily_start as daily

    storage.write_json("positions.json", [])
    storage.write_json("orders.json", [])
    calls = {"start": 0}
    monkeypatch.setattr(daily, "load_config", lambda: _cfg())
    monkeypatch.setattr(daily, "_active_orders_count", lambda: 0)
    monkeypatch.setattr(daily, "_open_positions_count", lambda: 0)
    import app.paper_session_control as control

    monkeypatch.setattr(control, "duplicate_session_blocker", lambda: {"duplicate_session_blocked": False})
    monkeypatch.setattr(control, "legacy_paper_sessions", lambda: ["tradingengine"])
    monkeypatch.setattr(control, "canonical_paper_session_active", lambda: False)
    monkeypatch.setattr(control, "start_tmux_session", lambda *_args, **_kwargs: calls.__setitem__("start", calls["start"] + 1) or SimpleNamespace(returncode=0, stderr=""))

    out = daily.launch_paper_session_if_safe(
        {"safe_next_action": "RUN_PAPER_SESSION"},
        {"safe": True},
        final30_lock=_locked_final30(),
        morning_acceptance=_ready_morning_acceptance(),
    )

    assert out["requested"] is True
    assert out["launched"] is False
    assert out["reason"] == "LEGACY_PAPER_SESSION_PRESENT"
    assert calls["start"] == 0


def test_canonical_session_rejects_recent_heartbeat_without_process_identity(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import app.paper_session_control as control
    from datetime import datetime, timezone

    storage.write_json("paper_session_state.json", {
        "status": "PAPER_SESSION_NO_VALID_SETUP",
        "pid": 12345,
        "updated_at": datetime.now(timezone.utc).isoformat(),
    })
    monkeypatch.setattr(control, "tmux_session_exists", lambda _name: False)
    monkeypatch.setattr(control, "pid_alive", lambda _pid: False)

    assert control.paper_session_pid_active() is False
    assert control.canonical_paper_session_active() is False


def test_canonical_session_rejects_stale_heartbeat_fallback(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import app.paper_session_control as control

    storage.write_json("paper_session_state.json", {
        "status": "PAPER_SESSION_NO_VALID_SETUP",
        "pid": 12345,
        "updated_at": "2026-01-01T00:00:00+00:00",
    })
    monkeypatch.setattr(control, "tmux_session_exists", lambda _name: False)
    monkeypatch.setattr(control, "pid_alive", lambda _pid: False)

    assert control.paper_session_pid_active() is False
    assert control.canonical_paper_session_active() is False
