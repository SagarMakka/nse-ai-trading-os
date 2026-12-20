from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from app import storage
import scripts.paper_watch as watch


def test_paper_watch_once_creates_no_state_files(monkeypatch, capsys):
    missing = storage.get_state_root() / "paper-watch-query-must-not-exist.json"
    before = sorted(path.relative_to(storage.get_state_root()) for path in storage.get_state_root().rglob("*"))

    def fake_snapshot(interval_seconds=30):
        assert storage.read_json(missing.name, {"missing": True}) == {"missing": True}
        return {"query": "read-only"}

    monkeypatch.setattr(watch, "build_snapshot", fake_snapshot)
    monkeypatch.setattr(watch, "finalize_final30_ready_snapshot", lambda value: value)

    assert watch.main(["--once", "--json"]) == 0

    after = sorted(path.relative_to(storage.get_state_root()) for path in storage.get_state_root().rglob("*"))
    assert after == before
    assert not missing.exists()


def _cfg(**overrides):
    base = {
        "trading_mode": "PAPER",
        "allow_live_trading": False,
        "dhan_live_order_enabled": False,
        "dhan_exchange_segment": "NSE_EQ",
        "paper_max_open_positions": 10,
        "paper_max_trades_per_day": 10,
        "max_open_positions": 1,
        "max_trades_per_day": 3,
    }
    base.update(overrides)
    return SimpleNamespace(**base)


def _today_ist() -> str:
    return datetime.now(ZoneInfo("Asia/Kolkata")).date().isoformat()


def _setup(monkeypatch, tmp_path):
    monkeypatch.setattr(storage, "DATA", tmp_path)
    storage.ensure()
    monkeypatch.setattr(watch, "CYCLES_FILE", tmp_path / "paper_session_cycles.jsonl")
    monkeypatch.setattr(watch, "LOG_FILE", tmp_path / "logs" / "paper_session.log")
    monkeypatch.setattr(watch, "load_config", lambda: _cfg())
    monkeypatch.setattr(watch, "_tmux_active", lambda: True)
    monkeypatch.setattr(watch, "inject_canonical_truth", lambda output, cfg=None: output)
    monkeypatch.setattr("app.exchange_calendar.calendar_status", lambda _segment="NSE_EQ": {"market_open": False})
    monkeypatch.setattr(watch, "integration_summary_dict", lambda: {
        "final_status": "READY_FOR_PAPER_RUNTIME",
        "paper_entry_allowed": True,
        "paper_runtime_allowed": True,
        "paper_exit_attention_required": False,
        "can_start_new_session": True,
        "can_resume_existing_session": False,
        "primary_blocker": None,
        "blockers": [],
        "warnings": [],
        "next_safe_action": "nse-paper-watch --once",
        "paper_execution_lifecycle": {
            "lifecycle_status": "NO_POSITION",
            "open_positions_count": 0,
            "fast_monitor_status": "NO_OPEN_POSITIONS",
            "paper_exit_attention_required": False,
            "next_safe_action": "CHECK_PAPER_SESSION",
        },
        "critical_components": {},
    })


def _write_final30_trade_data(monkeypatch, symbols: list[str]) -> None:
    import app.trade_data_readiness as tdr

    now = datetime.now(timezone.utc)
    latest_completed = now - timedelta(minutes=1)
    monkeypatch.setattr(
        tdr,
        "find_security_ids",
        lambda requested: {
            "mapping": {symbol: str(1000 + idx) for idx, symbol in enumerate(requested)},
            "missing": [],
            "debug": {},
        },
    )
    storage.write_json(
        "dhan_ltp_cache.json",
        {
            "timestamp": now.isoformat(),
            "source": "DHAN_QUOTE",
            "price_timestamps": {symbol: (now - timedelta(seconds=1)).isoformat() for symbol in symbols},
            "price_received_timestamps": {symbol: now.isoformat() for symbol in symbols},
            "price_timestamp_sources": {symbol: "DHAN_LAST_TRADE_TIME" for symbol in symbols},
            "price_timestamp_ambiguous": {symbol: False for symbol in symbols},
            "prices": {symbol: 100 + idx for idx, symbol in enumerate(symbols)},
        },
    )
    storage.write_json(
        "dhan_candle_cache.json",
        {
            symbol: {
                "fetched_at": now.isoformat(),
                "interval": "1minute",
                "candles": [
                    {
                        "timestamp": (latest_completed - timedelta(minutes=offset)).isoformat(),
                        "interval": "1minute",
                        "open": 100,
                        "high": 101,
                        "low": 99,
                        "close": 100 + offset,
                    }
                    for offset in range(5)
                ],
            }
            for symbol in symbols
        },
    )


def _write_fresh_trade_data_without_security_map(symbols: list[str]) -> None:
    now = datetime.now(timezone.utc)
    latest_completed = now - timedelta(minutes=1)
    storage.write_json(
        "dhan_ltp_cache.json",
        {
            "timestamp": now.isoformat(),
            "source": "DHAN_QUOTE",
            "price_timestamps": {symbol: (now - timedelta(seconds=1)).isoformat() for symbol in symbols},
            "price_received_timestamps": {symbol: now.isoformat() for symbol in symbols},
            "price_timestamp_sources": {symbol: "DHAN_LAST_TRADE_TIME" for symbol in symbols},
            "price_timestamp_ambiguous": {symbol: False for symbol in symbols},
            "prices": {symbol: 100 + idx for idx, symbol in enumerate(symbols)},
        },
    )
    storage.write_json(
        "dhan_candle_cache.json",
        {
            symbol: {
                "fetched_at": now.isoformat(),
                "interval": "1minute",
                "candles": [
                    {
                        "timestamp": (latest_completed - timedelta(minutes=offset)).isoformat(),
                        "interval": "1minute",
                        "open": 100,
                        "high": 101,
                        "low": 99,
                        "close": 100 + offset,
                    }
                    for offset in range(5)
                ],
            }
            for symbol in symbols
        },
    )


def test_watch_once_prints_readable_sections(monkeypatch, tmp_path, capsys):
    _setup(monkeypatch, tmp_path)
    storage.write_json(
        "paper_session_state.json",
        {
            "updated_at": "2026-06-04T03:30:00+00:00",
            "status": "PAPER_SESSION_NO_VALID_SETUP",
            "cycle": 12,
            "paper_auto_approval": "STOPPED",
            "live_flags": {
                "trading_mode": "PAPER",
                "live_not_allowed": True,
                "live_order_enabled": False,
                "allow_live_trading": False,
            },
            "last_cycle": {
                "final_decision": "NO_TRADE",
                "no_trade_reason": "NO_SETUP",
                "scanner_selected_candidates": ["RELIANCE", "INFY"],
                "scanner_selected_candidates_count": 2,
                "scanner_scanned_count": 30,
                "scanner_enabled": True,
                "score_components": {"symbol": "RELIANCE", "strategy": "DEMO", "confidence": 72},
                "required_confidence_threshold": 70,
            },
        },
    )

    assert watch.main(["--once"]) == 0
    out = capsys.readouterr().out
    for heading in ["CURRENT STATUS", "OPEN POSITIONS", "TRADES TODAY", "PREVIOUS SESSION RISK", "STALE OPEN POSITIONS", "EOD SQUAREOFF", "BEST CANDIDATE / DECISION", "SCANNER", "SAFETY"]:
        assert heading in out
    assert "raw" not in out.lower()
    assert '"last_cycle"' not in out
    assert "scanner_selected_candidates: RELIANCE, INFY" in out
    assert "live_order_enabled: false" in out
    assert "allow_live_trading: false" in out


def test_watch_handles_missing_files_gracefully(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)
    snap = watch.build_snapshot()
    text = watch.format_dashboard(snap)
    assert "CURRENT STATUS" in text
    assert "OPEN POSITIONS" in text
    assert " - none" in text
    assert snap["safety"]["live_order_enabled"] is False
    assert snap["safety"]["allow_live_trading"] is False


def test_watch_final30_diagnostics_are_bounded_without_security_lookup(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)
    symbols = [f"F30SYM{i:02d}" for i in range(30)]
    _write_fresh_trade_data_without_security_map(symbols)

    def fail_security_lookup(_symbols):
        raise AssertionError("paper-watch display path must not load the full security master")

    monkeypatch.setattr("app.trade_data_readiness.find_security_ids", fail_security_lookup)
    monkeypatch.setattr(
        watch,
        "final_30_lock_status",
        lambda: {
            "date": "2026-06-04",
            "final_30_lock_status": "LOCKED",
            "date": _today_ist(),
            "final_30_health": "HEALTHY",
            "final_30_count": 30,
            "final_30_symbols": symbols,
            "runtime_scan_symbols_count": 30,
        },
    )
    monkeypatch.setattr(
        watch,
        "final_30_payload",
        lambda: {"final_30_count": 30, "final_30_health": "HEALTHY", "symbols": symbols},
    )
    monkeypatch.setattr(
        watch,
        "provider_readiness_state",
        lambda _cfg: {
            "provider_status": "OK",
            "provider_readiness_state": "CORE_DATA_READY",
            "fresh_ltp_count": 30,
            "missing_ltp_count": 0,
            "stale_ltp_count": 0,
            "fresh_candle_count": 30,
        },
    )

    snap = watch.build_snapshot()

    assert snap["scanner"]["security_id_lookup_mode"] == "BOUNDED_CACHE_ONLY"
    assert len(snap["scanner"]["missing_security_id_symbols"]) == 30
    assert snap["scanner"]["trade_data_ready_count"] >= 20
    assert any("SECURITY_ID_MAPPING_MISSING_BOUNDED_DIAGNOSTIC" in str(w) for w in snap["scanner"]["warnings"])


def test_watch_missing_security_id_is_warning_not_hang(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)
    monkeypatch.setattr(
        watch,
        "load_config",
        lambda: _cfg(provider_reliability_missing_ltp_degrade_threshold=999),
    )
    monkeypatch.setattr(
        "app.provider_reliability_scorecard.build_provider_reliability_scorecard",
        lambda *args, **kwargs: {
            "provider_reliability_status": "PROVIDER_RELIABILITY_OK",
            "provider_demoted_reason": None,
            "backup_used_count": 0,
        },
    )
    symbols = [f"F30SYM{i:02d}" for i in range(30)]
    _write_fresh_trade_data_without_security_map(symbols)
    monkeypatch.setattr(
        "app.trade_data_readiness.find_security_ids",
        lambda _symbols: (_ for _ in ()).throw(AssertionError("unexpected full lookup")),
    )
    monkeypatch.setattr(
        watch,
        "final_30_lock_status",
            lambda: {"date": _today_ist(), "final_30_lock_status": "LOCKED", "final_30_count": 30, "final_30_symbols": symbols, "runtime_scan_symbols_count": 30},
    )
    monkeypatch.setattr(watch, "final_30_payload", lambda: {"final_30_count": 30, "symbols": symbols})

    snap = watch.build_snapshot()
    text = watch.format_dashboard(snap)

    assert snap["scanner"]["final30_trade_data_status"] == "FINAL30_TRADE_DATA_READY"
    assert snap["scanner"]["router_provider_reliability_status"] == "PROVIDER_RELIABILITY_OK"
    assert snap["scanner"]["router_backup_used_count"] == 0
    assert "trade_data_status: FINAL30_TRADE_DATA_READY" in text
    assert "router_provider_reliability_status: PROVIDER_RELIABILITY_OK" in text


def test_watch_blocked_integration_controls_operator_next_action(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)
    monkeypatch.setattr(watch, "integration_summary_dict", lambda: {
        "final_status": "BLOCKED_NEEDS_ACTION",
        "paper_entry_allowed": False,
        "paper_runtime_allowed": False,
        "paper_exit_attention_required": False,
        "can_start_new_session": False,
        "can_resume_existing_session": False,
        "primary_blocker": "PROVIDER_NOT_READY",
        "blockers": ["PROVIDER_NOT_READY"],
        "warnings": [],
        "next_safe_action": "RUN_PROVIDER_HYDRATION",
        "paper_execution_lifecycle": {
            "lifecycle_status": "NO_POSITION",
            "open_positions_count": 0,
            "fast_monitor_status": "NO_OPEN_POSITIONS",
            "paper_exit_attention_required": False,
            "next_safe_action": "CHECK_PAPER_SESSION",
        },
        "critical_components": {},
    })

    snap = watch.build_snapshot()
    text = watch.format_dashboard(snap)

    assert snap["canonical_next_safe_action"] == "RUN_PROVIDER_HYDRATION"
    assert snap["operator_next_safe_action"] == "RUN_PROVIDER_HYDRATION"
    assert "NEXT_ACTION: RUN_PROVIDER_HYDRATION" in text
    assert "PRIMARY_BLOCKER: PROVIDER_NOT_READY" in text


def test_watch_closed_session_integration_does_not_recommend_hydration(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)
    monkeypatch.setattr(watch, "integration_summary_dict", lambda: {
        "final_status": "SESSION_CLOSED_CLEAN",
        "paper_entry_allowed": False,
        "paper_runtime_allowed": False,
        "paper_exit_attention_required": False,
        "can_start_new_session": False,
        "can_resume_existing_session": False,
        "primary_blocker": "SESSION_CLOSED",
        "blockers": ["SESSION_CLOSED"],
        "warnings": ["post_close_warning:FINAL30_TRADE_DATA_INSUFFICIENT"],
        "next_safe_action": "NO_NEW_ENTRIES_SESSION_CLOSED",
        "paper_execution_lifecycle": {
            "lifecycle_status": "EXITED_CLEAN",
            "open_positions_count": 0,
            "fast_monitor_status": "NO_OPEN_POSITIONS",
            "paper_exit_attention_required": False,
            "next_safe_action": "SESSION_END_CLEAN",
        },
        "critical_components": {},
    })

    snap = watch.build_snapshot()
    text = watch.format_dashboard(snap)

    assert snap["canonical_next_safe_action"] == "NO_NEW_ENTRIES_SESSION_CLOSED"
    assert snap["operator_next_safe_action"] == "NO_NEW_ENTRIES_SESSION_CLOSED"
    assert snap["paper_entry_allowed_safe"] is False
    assert "NEXT_ACTION: NO_NEW_ENTRIES_SESSION_CLOSED" in text
    assert "RUN_PROVIDER_HYDRATION" not in text


def test_watch_bounded_summary_session_closed_overrides_final30_repair(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)
    from app.runtime_integration_render import integration_summary_dict as real_integration_summary_dict

    symbols = [f"F30SYM{i:02d}" for i in range(30)]
    monkeypatch.setattr(watch, "integration_summary_dict", real_integration_summary_dict)
    monkeypatch.setattr(watch, "_tmux_active", lambda: False)
    monkeypatch.setattr(
        watch,
        "final_30_lock_status",
        lambda: {
            "date": "2026-06-04",
            "final_30_lock_status": "LOCKED",
            "date": _today_ist(),
            "final_30_health": "HEALTHY",
            "final_30_count": 30,
            "final_30_symbols": symbols,
            "runtime_scan_symbols_count": 30,
        },
    )
    monkeypatch.setattr(
        watch,
        "final_30_payload",
        lambda: {"final_30_count": 30, "final_30_health": "HEALTHY", "symbols": symbols},
    )
    monkeypatch.setattr(
        watch,
        "provider_readiness_state",
        lambda _cfg: {
            "provider_status": "NO_DATA",
            "provider_readiness_state": "PROVIDER_NOT_READY",
            "fresh_ltp_count": 0,
            "missing_ltp_count": 30,
            "stale_ltp_count": 30,
            "fresh_candle_count": 0,
        },
    )
    storage.write_json(
        "paper_session_state.json",
        {
            "updated_at": "2026-06-04T10:35:00+00:00",
            "status": "PAPER_SESSION_STOPPED_OPERATOR",
            "cycle": 19,
            "last_cycle": {"final_decision": "NO_TRADE", "no_trade_reason": "NO_DATA_READY_CANDIDATES"},
        },
    )

    snap = watch.build_snapshot()
    text = watch.format_dashboard(snap)

    assert snap["runtime"]["session_closed_clean"] is True
    assert snap["auto_healer"]["next_data_action"] == "NO_NEW_ENTRIES_SESSION_CLOSED"
    assert snap["auto_healer"]["escalation_required"] is False
    assert snap["runtime_integration"]["final_status"] == "SESSION_CLOSED_CLEAN"
    assert snap["runtime_integration"]["primary_blocker"] == "SESSION_CLOSED"
    assert snap["canonical_next_safe_action"] == "NO_NEW_ENTRIES_SESSION_CLOSED"
    assert "NEXT_ACTION: NO_NEW_ENTRIES_SESSION_CLOSED" in text
    assert "PRIMARY_BLOCKER: SESSION_CLOSED" in text
    assert "next_data_action: NO_NEW_ENTRIES_SESSION_CLOSED" in text
    assert "escalation_required: false" in text
    assert "NEXT_SAFE_ACTION: RUN_FINAL30_HYDRATION_OR_REPLACEMENT" not in text


def test_watch_reports_open_positions_and_max(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)
    storage.write_json(
        "positions.json",
        [
            {
                "status": "OPEN",
                "symbol": "INFY",
                "direction": "BUY",
                "entry_price": 100.0,
                "stop_loss": 99.0,
                "target": 102.0,
                "quantity": 5,
                "pnl": 12.5,
                "strategy": "DEMO",
            }
        ],
    )
    snap = watch.build_snapshot()
    text = watch.format_dashboard(snap)
    assert snap["positions"]["open_positions_count"] == 1
    assert snap["positions"]["max_open_positions"] == 10
    assert "open_positions: 1 / 10" in text
    assert "symbol=INFY" in text


def test_watch_open_position_keeps_lifecycle_visible_when_final30_degrades(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)
    monkeypatch.setattr(watch, "_tmux_active", lambda: True)
    monkeypatch.setattr("app.exchange_calendar.calendar_status", lambda _segment="NSE_EQ": {"market_open": True})
    symbols = [f"F30SYM{i:02d}" for i in range(30)]
    now = datetime.now(timezone.utc).isoformat()
    storage.write_json(
        "positions.json",
        [
            {
                "status": "OPEN",
                "mode": "PAPER",
                "symbol": "MUTHOOTCAP",
                "direction": "SELL",
                "quantity": 116,
                "entry_price": 213.7,
                "stop_loss": 215.7,
                "target": 209.69,
                "last_sl_check_at": now,
                "last_sl_check_status": "CHECKED",
                "last_sl_check_source": "LTP",
                "ltp_fresh": True,
                "real_broker_order_path_called": False,
                "credentials_printed": False,
            }
        ],
    )
    storage.write_json(
        "dhan_ltp_cache.json",
        {"timestamp": now, "price_timestamps": {symbol: now for symbol in symbols}, "prices": {symbol: 100 for symbol in symbols}},
    )
    storage.write_json("dhan_candle_cache.json", {})
    monkeypatch.setattr(
        watch,
        "fast_monitor_health",
        lambda market_open=False: {
            "fast_monitor_status": "FAST_MONITOR_READY",
            "fast_monitor_alive": True,
            "monitor_blocking_new_entries": False,
            "monitor_block_reason": None,
            "open_position_symbols_monitored": ["MUTHOOTCAP"],
            "latest_sl_check_at": now,
            "latest_sl_check_status": "CHECKED",
            "latest_sl_check_source": "LTP",
            "ltp_fresh": True,
        },
    )
    monkeypatch.setattr(
        watch,
        "final_30_lock_status",
            lambda: {"date": _today_ist(), "final_30_lock_status": "LOCKED", "final_30_count": 30, "final_30_symbols": symbols, "runtime_scan_symbols_count": 30},
    )
    monkeypatch.setattr(watch, "final_30_payload", lambda: {"final_30_count": 30, "symbols": symbols})
    monkeypatch.setattr(
        watch,
        "provider_readiness_state",
        lambda _cfg: {"provider_status": "OK", "provider_readiness_state": "CORE_DATA_READY", "fresh_ltp_count": 30, "fresh_candle_count": 0},
    )

    snap = watch.build_snapshot()

    lifecycle = snap["runtime_integration"]["paper_execution_lifecycle"]
    assert snap["positions"]["open_positions_count"] == 1
    assert lifecycle["lifecycle_status"] == "POSITION_OPEN_MONITORED"
    assert snap["runtime_integration"]["paper_entry_allowed"] is False
    assert snap["runtime_integration"]["paper_runtime_allowed"] is True
    assert snap["runtime_integration"]["next_safe_action"] == "MONITOR_POSITIONS"


def test_watch_displays_fast_monitor_fields(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)
    now = datetime.now(timezone.utc).isoformat()
    monkeypatch.setattr(watch, "_age_seconds", lambda _raw: 0)
    # R21_6_DETERMINISTIC_FAST_MONITOR_PRESENTATION
    #
    # This test validates paper-watch field propagation/rendering, not the
    # fast-monitor TTL algorithm. build_snapshot() intentionally collects many
    # independent control-plane surfaces and can take longer than the monitor
    # heartbeat TTL when no real monitor process is refreshing the isolated
    # test heartbeat. Freeze the monitor-health contract so wall-clock runtime
    # cannot convert a valid synthetic heartbeat into FAST_MONITOR_STALE.
    #
    # Actual stale-monitor fail-closed semantics remain covered by the
    # position-monitor / lifecycle safety tests.
    _stable_monitor_contract = {
        "status": "FAST_MONITOR_READY",
        "alive": True,
        "heartbeat_age_seconds": 0,
        "loop_interval_seconds": 0.5,
        "last_check_at": now,
        "monitor_active": True,
        "last_checked_positions_count": 1,
        "open_positions_count": 1,
        "open_position_symbols_monitored": ["INFY"],
        "latest_sl_check_at": now,
        "latest_sl_check_status": "CHECKED",
        "latest_sl_check_source": "LTP",
        "ltp_fresh": True,
        "monitor_blocking_new_entries": False,
        "monitor_block_reason": None,

        # Paper-watch normalized names.
        "fast_monitor_status": "FAST_MONITOR_READY",
        "fast_monitor_alive": True,
        "fast_monitor_heartbeat_age_seconds": 0,
        "fast_monitor_loop_interval_seconds": 0.5,
        "fast_monitor_last_check_at": now,
    }

    if hasattr(watch, "position_state_machine_health"):
        _original_position_state_machine_health = (
            watch.position_state_machine_health
        )

        def _stable_position_state_machine_health(*args, **kwargs):
            result = _original_position_state_machine_health(
                *args, **kwargs
            )
            result = dict(result) if isinstance(result, dict) else {}
            result.update(_stable_monitor_contract)
            return result

        monkeypatch.setattr(
            watch,
            "position_state_machine_health",
            _stable_position_state_machine_health,
        )

    if hasattr(watch, "fast_monitor_health"):
        _original_fast_monitor_health = watch.fast_monitor_health

        def _stable_fast_monitor_health(*args, **kwargs):
            result = _original_fast_monitor_health(*args, **kwargs)
            result = dict(result) if isinstance(result, dict) else {}
            result.update(_stable_monitor_contract)
            return result

        monkeypatch.setattr(
            watch,
            "fast_monitor_health",
            _stable_fast_monitor_health,
        )

    storage.write_json(
        "positions.json",
        [
            {
                "status": "OPEN",
                "mode": "PAPER",
                "symbol": "INFY",
                "direction": "BUY",
                "entry_price": 100.0,
                "stop_loss": 99.0,
                "target": 102.0,
                "quantity": 5,
            }
        ],
    )
    storage.write_json(
        "position_monitor_heartbeat.json",
        {
            "timestamp": now,
            "monitor_active": True,
            "loop_interval_seconds": 0.5,
            "last_check_at": now,
            "last_checked_positions_count": 1,
            "open_positions_count": 1,
            "status": "FAST_MONITOR_READY",
            "open_position_symbols_monitored": ["INFY"],
            "latest_sl_check_at": now,
            "latest_sl_check_status": "CHECKED",
            "latest_sl_check_source": "LTP",
            "ltp_fresh": True,
        },
    )

    snap = watch.build_snapshot()
    text = watch.format_dashboard(snap)

    assert snap["positions"]["fast_monitor_status"] == "FAST_MONITOR_READY"
    assert snap["positions"]["fast_monitor_alive"] is True
    assert snap["positions"]["fast_monitor_loop_interval_seconds"] == 0.5
    assert snap["positions"]["open_position_symbols_monitored"] == ["INFY"]
    assert "fast_monitor_alive: true" in text
    assert "open_position_symbols_monitored: INFY" in text


def test_watch_ignores_stale_position_open_decision_when_no_positions(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)
    storage.write_json(
        "paper_session_state.json",
        {
            "status": "PAPER_SESSION_STOPPED_OPERATOR",
            "cycle": 22,
            "last_cycle": {"final_decision": "POSITION_OPEN", "no_trade_reason": "STALE"},
        },
    )

    snap = watch.build_snapshot()
    text = watch.format_dashboard(snap)

    assert snap["positions"]["open_positions_count"] == 0
    assert snap["current"]["final_decision"] == "NO_OPEN_POSITION_STALE_DECISION_IGNORED"
    assert "final_decision: POSITION_OPEN" not in text
    assert snap["paper_entry_allowed_safe"] is False
    assert snap["paper_entry_allowed_blockers"] == ["SESSION_CLOSED"]


def test_watch_does_not_treat_operator_stop_as_closed_while_market_open(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)
    monkeypatch.setattr("app.exchange_calendar.calendar_status", lambda _segment="NSE_EQ": {"market_open": True})
    storage.write_json(
        "paper_session_state.json",
        {
            "updated_at": datetime.now(timezone.utc).isoformat(),
            "status": "PAPER_SESSION_STOPPED_OPERATOR",
            "cycle": 22,
            "last_cycle": {"final_decision": "NO_TRADE", "no_trade_reason": "STALE"},
        },
    )

    snap = watch.build_snapshot()

    assert watch._session_closed_clean("PAPER_SESSION_STOPPED_OPERATOR", None, None, market_open=True) is False
    assert snap["runtime"]["session_closed_clean"] is False
    assert snap["runtime"]["next_safe_command"] != "nse-start-now"


def test_closed_session_normalization_removes_repair_and_warmup_recommendations():
    import scripts.paper_watch as watch

    snapshot = {
        "current": {"current_status": "PAPER_SESSION_STOPPED_MARKET_CLOSED"},
        "runtime": {
            "market_open_supervisor_phase": "SESSION_CLOSED_CLEAN",
            "next_safe_command": "RUN_PROVIDER_WARMUP",
            "paper_lifecycle_next_safe_action": "RUN_FINAL30_HYDRATION_OR_REPLACEMENT",
        },
        "scanner": {
            "provider_readiness_state": "PROVIDER_WARMING_UP",
            "provider_status": "NO_DATA",
            "final30_trade_data_blocker": "FINAL30_TRADE_DATA_INSUFFICIENT",
            "next_data_action": "RUN_FINAL30_HYDRATION_OR_REPLACEMENT",
            "next_discovery_action": "RUN_FINAL30_DISCOVERY",
            "provider_intelligence_action": "RUN_PROVIDER_WARMUP",
        },
        "auto_healer": {"next_data_action": "RUN_FINAL30_HYDRATION_OR_REPLACEMENT"},
        "adaptive_universe": {"next_data_action": "RUN_FINAL30_HYDRATION_OR_REPLACEMENT"},
    }

    watch._normalize_closed_session_snapshot(snapshot, market_open=False)

    assert snapshot["runtime"]["next_safe_command"] == "NO_NEW_ENTRIES_SESSION_CLOSED"
    assert snapshot["runtime"]["paper_lifecycle_next_safe_action"] == "NO_NEW_ENTRIES_SESSION_CLOSED"
    assert snapshot["scanner"]["final30_trade_data_blocker"] is None
    assert snapshot["scanner"]["historical_final30_trade_data_warning"] == "FINAL30_TRADE_DATA_INSUFFICIENT"
    assert snapshot["scanner"]["next_data_action"] == "NO_NEW_ENTRIES_SESSION_CLOSED"
    assert snapshot["scanner"]["provider_intelligence_action"] == "NO_NEW_ENTRIES_SESSION_CLOSED"
    assert snapshot["auto_healer"]["next_data_action"] == "NO_NEW_ENTRIES_SESSION_CLOSED"


def test_watch_recomputes_remaining_slots_from_current_positions(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)
    storage.write_json(
        "paper_session_state.json",
        {
            "status": "PAPER_SESSION_STOPPED_OPERATOR",
            "cycle": 22,
            "last_cycle": {
                "max_open_positions": 10,
                "remaining_position_slots": 9,
            },
        },
    )

    snap = watch.build_snapshot()
    text = watch.format_dashboard(snap)

    assert snap["positions"]["open_positions_count"] == 0
    assert snap["positions"]["remaining_position_slots"] == 10
    assert "open_positions: 0 / 10" in text
    assert "remaining_position_slots: 10" in text


def test_watch_reports_scanner_selected_candidates_count(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)
    storage.write_json(
        "universe_scan_snapshot.json",
        {
            "scanner_enabled": True,
            "scanned_count": 50,
            "selected_candidates_count": 3,
            "selected_candidates": ["RELIANCE", "INFY", "SBIN"],
            "top_rejection_reasons": {"LOW_VOLUME": 7},
        },
    )
    snap = watch.build_snapshot()
    text = watch.format_dashboard(snap)
    assert snap["scanner"]["selected_candidates_count"] == 3
    assert "selected_candidates_count: 3" in text
    assert "top_rejection_reasons: LOW_VOLUME=7" in text


def test_watch_normalizes_mixed_scanner_candidate_file(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)
    storage.write_json(
        "universe_scan_candidates.json",
        {
            "timestamp": "2026-06-04T03:30:00+00:00",
            "candidates": ["KAYA", {"symbol": "AURUM"}, None, {"symbol": "CONFIPET"}],
        },
    )
    snap = watch.build_snapshot()
    text = watch.format_dashboard(snap)
    assert snap["scanner"]["selected_candidates_count"] == 3
    assert snap["scanner"]["scanner_selected_candidates"] == ["KAYA", "AURUM", "CONFIPET"]
    assert "scanner_selected_candidates: KAYA, AURUM, CONFIPET" in text


def test_watch_json_flag_is_explicit(monkeypatch, tmp_path, capsys):
    _setup(monkeypatch, tmp_path)
    assert watch.main(["--once", "--json"]) == 0
    out = capsys.readouterr().out
    assert out.lstrip().startswith("{")
    assert '"current"' in out


def test_watch_shows_stop_loss_breach_protection_fields(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)
    today = datetime.now(ZoneInfo("Asia/Kolkata")).date().isoformat()
    storage.write_json(
        "positions.json",
        [
            {
                "order_id": "CONFIPET-BAD",
                "mode": "PAPER",
                "symbol": "CONFIPET",
                "status": "CLOSED",
                "direction": "SELL",
                "entry_price": 75.57,
                "stop_loss": 75.95,
                "quantity": 1315,
                "exit_price": 78.3,
                "pnl": -3589.95,
                "closed_at": f"{today}T10:00:00+05:30",
            }
        ],
    )

    snap = watch.build_snapshot()
    text = watch.format_dashboard(snap)

    assert snap["trades"]["blocked_new_entries_due_to_sl_breach"] is True
    assert snap["trades"]["expected_stop"] == 75.95
    assert snap["trades"]["actual_exit"] == 78.3
    assert "CRITICAL: STOP LOSS BREACH DETECTED" in text
    assert "expected_stop: 75.95" in text
    assert "actual_exit: 78.3" in text


def test_watch_snapshot_includes_paper_entry_allowed_fields(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)
    from app.state_guard import paper_entry_allowed as real_gate

    snap = watch.build_snapshot()
    assert "paper_entry_allowed" in snap
    assert "paper_entry_allowed_safe" in snap
    assert "paper_entry_allowed_blockers" in snap
    assert "paper_entry_gate_report" in snap
    assert isinstance(snap["paper_entry_allowed_blockers"], list)


def test_watch_dashboard_displays_paper_entry_gate_section(monkeypatch, tmp_path, capsys):
    _setup(monkeypatch, tmp_path)

    assert watch.main(["--once"]) == 0
    out = capsys.readouterr().out
    assert "PAPER ENTRY GATE" in out
    assert "paper_entry_allowed:" in out
    assert "safe:" in out
    assert "blockers:" in out


def test_watch_paper_entry_gate_blockers_in_dashboard(monkeypatch, tmp_path, capsys):
    _setup(monkeypatch, tmp_path)
    storage.write_json(
        "paper_session_state.json",
        {
            "updated_at": "2026-06-04T03:30:00+00:00",
            "status": "PAPER_SESSION_NO_VALID_SETUP",
            "cycle": 12,
        },
    )

    snap = watch.build_snapshot()
    snap["paper_entry_allowed"] = False
    snap["paper_entry_allowed_safe"] = False
    snap["paper_entry_allowed_blockers"] = ["TEST_BLOCKER_1", "TEST_BLOCKER_2"]
    snap["paper_entry_gate_report"] = {"safety_blockers": [], "paper_transaction_blocker": None, "runtime_schema_blockers": [], "runtime_contradictions": []}
    text = watch.format_dashboard(snap)

    assert "PAPER ENTRY GATE" in text
    assert "paper_entry_allowed:" in text
    assert "blockers:" in text
    assert "test_blocker_1" in text.lower() or "TEST_BLOCKER_1" in text
    assert "test_blocker_2" in text.lower() or "TEST_BLOCKER_2" in text
    assert "WARNING: paper_entry_allowed is False" in text


def test_watch_reports_eod_squareoff_fields(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)
    storage.write_json(
        "paper_session_state.json",
        {
            "status": "PAPER_SESSION_EOD_SQUAREOFF",
            "cycle": 9,
            "last_cycle": {
                "eod_squareoff_enabled": True,
                "no_new_entries_after": "15:10",
                "force_exit_after": "15:20",
                "eod_force_close_status": "EOD_FORCE_CLOSE_DONE",
                "eod_closed_positions_count": 1,
            },
        },
    )

    snap = watch.build_snapshot()
    text = watch.format_dashboard(snap)

    assert snap["runtime"]["eod_squareoff_enabled"] is True
    assert snap["runtime"]["eod_closed_positions_count"] == 1
    assert "EOD SQUAREOFF" in text
    assert "no_new_entries_after: 15:10" in text
    assert "force_exit_after: 15:20" in text
    assert "eod_force_close_status: EOD_FORCE_CLOSE_DONE" in text


def test_watch_suppresses_stale_open_position_day_state_contradiction(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)
    monkeypatch.setattr(watch, "auto_healer_section", lambda: {"day_state": "POSITION_OPEN", "current_blockers": []})
    storage.write_json("positions.json", [])

    snap = watch.build_snapshot()

    assert snap["positions"]["open_positions_count"] == 0
    assert snap["runtime"]["day_state_raw"] == "POSITION_OPEN"
    assert snap["runtime"]["day_state_for_contradictions"] == "NO_OPEN_POSITIONS"
    assert snap["runtime"]["runtime_contradictions"] == []
    assert snap["runtime"]["runtime_consistency"] == "OK"


def test_watch_historical_sl_breach_is_not_current_critical_when_not_blocked(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)
    today = datetime.now(ZoneInfo("Asia/Kolkata")).date().isoformat()
    storage.write_json(
        "positions.json",
        [
            {
                "order_id": "OLD-BAD",
                "mode": "PAPER",
                "symbol": "RELIANCE",
                "status": "CLOSED",
                "direction": "BUY",
                "entry_price": 100,
                "stop_loss": 99,
                "quantity": 10,
                "exit_price": 95,
                "pnl": -50,
                "closed_at": f"{today}T10:00:00+05:30",
            }
        ],
    )
    monkeypatch.setattr(watch, "paper_stop_loss_breach", lambda _state=None: {"blocked": False})

    snap = watch.build_snapshot()
    text = watch.format_dashboard(snap)

    assert snap["positions"]["open_positions_count"] == 0
    assert snap["trades"]["blocked_new_entries_due_to_sl_breach"] is False
    assert snap["trades"]["critical_breach"] == {}
    assert "CRITICAL: STOP LOSS BREACH DETECTED" not in text
    assert "action_taken: new entries blocked" not in text
    assert "historical_exit_symbol: RELIANCE" in text


def test_watch_provider_core_data_ready_uses_final30_fresh_counts(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)
    symbols = [f"F30SYM{i:02d}" for i in range(30)]
    _write_final30_trade_data(monkeypatch, symbols)
    monkeypatch.setattr(
        watch,
        "final_30_lock_status",
        lambda: {"date": _today_ist(), "final_30_lock_status": "LOCKED", "final_30_health": "HEALTHY", "final_30_count": 30, "final_30_symbols": symbols, "runtime_scan_symbols_count": 30},
    )
    monkeypatch.setattr(
        watch,
        "final_30_payload",
        lambda: {"final_30_count": 30, "final_30_health": "HEALTHY", "symbols": symbols},
    )
    monkeypatch.setattr(
        watch,
        "provider_readiness_state",
        lambda _cfg: {
            "provider_status": "OK",
            "provider_readiness_state": "CORE_DATA_READY",
            "fresh_ltp_count": 30,
            "missing_ltp_count": 0,
            "stale_ltp_count": 0,
            "fresh_candle_count": 30,
        },
    )
    storage.write_json(
        "universe_scan_snapshot.json",
        {"fresh_ltp_count": 0, "missing_ltp_count": 0, "stale_ltp_count": 113, "data_timestamp": "2026-01-01T00:00:00+00:00"},
    )

    snap = watch.build_snapshot()
    text = watch.format_dashboard(snap)

    assert snap["scanner"]["provider_readiness_state"] == "CORE_DATA_READY"
    assert snap["scanner"]["current_live_fresh_ltp_count"] == 30
    assert snap["scanner"]["fresh_ltp_count"] == 30
    assert snap["scanner"]["missing_ltp_count"] == 0
    assert snap["scanner"]["stale_ltp_count"] == 0
    assert snap["scanner"]["broad_universe_stale_ltp_count"] == 113
    assert "current_live_fresh_ltp_count: 30" in text
    assert "stale_ltp_count: 0" in text
    assert "BROAD_UNIVERSE_NOT_SCANNED_BY_DESIGN:113" in text


def test_paper_tail_uses_canonical_locked_partial_not_not_locked(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)
    symbols = [f"F30SYM{i:02d}" for i in range(30)]
    truth = {
        "trading_date": _today_ist(),
        "lock_status": "LOCKED",
        "trade_readiness_status": "FINAL30_LOCKED_TRADE_DATA_PARTIAL",
        "symbols": symbols,
        "count": 30,
        "source": "ADAPTIVE_UNIVERSE",
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "source_mode": "CURRENT_SNAPSHOT",
        "freshness_class": "CURRENT",
        "current_vs_historical": "CURRENT_TRADING_DAY_TRUTH",
        "router_ready_for_entry_count": 0,
        "router_ready_for_exit_monitor_count": 30,
        "trade_data_ready_count": 0,
        "min_trade_ready_final30": 20,
        "missing_candle_count": 30,
        "stale_candle_count": 0,
        "missing_ltp_count": 0,
        "stale_ltp_count": 0,
        "symbols_needing_hydration": symbols,
        "symbols_needing_replacement": [],
        "bad_symbols": [{"symbol": symbols[0], "reason": "CANDLES_MISSING", "candle_source": "NONE"}],
        "can_block_entries": True,
        "can_greenlight_entries": False,
        "next_data_action": "RUN_FINAL30_CANDLE_HYDRATION",
        "exact_blocker": "FINAL30_LOCKED_TRADE_DATA_PARTIAL",
        "final30_trade_data_status": "FINAL30_NOT_TRADE_READY",
        "router_status": "ROUTER_PARTIAL",
        "router_next_action": "RUN_FINAL30_CANDLE_HYDRATION",
        "final_30_health": "OK",
        "runtime_scan_symbols_count": 30,
        "invariant_warnings": [],
    }
    monkeypatch.setattr(watch, "reconcile_final30_truth", lambda **kwargs: truth)
    monkeypatch.setattr(
        watch,
        "provider_readiness_state",
        lambda _cfg: {
            "provider_status": "OK",
            "provider_readiness_state": "CORE_DATA_READY",
            "fresh_ltp_count": 30,
            "missing_ltp_count": 0,
            "stale_ltp_count": 0,
            "fresh_candle_count": 0,
        },
    )

    snap = watch.build_snapshot()
    text = watch.format_live_monitor(snap)

    assert snap["scanner"]["final_30_lock_status"] == "LOCKED"
    assert snap["scanner"]["final30_trade_data_status"] == "FINAL30_LOCKED_TRADE_DATA_PARTIAL"
    assert snap["scanner"]["runtime_scan_symbols_count"] == 30
    assert "FINAL30_NOT_LOCKED" not in text
    assert "Final30: LOCKED" in text
    assert "Trade Data: FINAL30_LOCKED_TRADE_DATA_PARTIAL" in text


def test_watch_ready_running_session_next_command_is_watch(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)
    monkeypatch.setattr(watch, "duplicate_session_blocker", lambda: {"duplicate_session_blocked": False})
    monkeypatch.setattr(watch, "paper_entry_allowed", lambda _cfg=None: {"safe": True, "paper_entry_allowed": True, "blockers": []})
    monkeypatch.setattr(
        watch,
        "final_30_lock_status",
        lambda: {"date": _today_ist(), "final_30_lock_status": "LOCKED", "final_30_health": "HEALTHY", "final_30_count": 30, "runtime_scan_symbols_count": 30},
    )
    monkeypatch.setattr(watch, "final_30_payload", lambda: {"final_30_count": 30, "final_30_health": "HEALTHY", "symbols": []})
    monkeypatch.setattr(
        watch,
        "provider_readiness_state",
        lambda _cfg: {"provider_status": "OK", "provider_readiness_state": "CORE_DATA_READY", "fresh_ltp_count": 30, "missing_ltp_count": 0, "fresh_candle_count": 30},
    )

    snap = watch.build_snapshot()
    text = watch.format_dashboard(snap)

    assert snap["runtime"]["next_safe_command"] == "nse-paper-watch --once"
    assert "NEXT_ACTION: nse-paper-watch --once" in text


def test_watch_ready_stopped_session_next_command_is_start(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)
    monkeypatch.setattr(watch, "_tmux_active", lambda: False)
    monkeypatch.setattr(watch, "duplicate_session_blocker", lambda: {"duplicate_session_blocked": False})
    monkeypatch.setattr(watch, "paper_entry_allowed", lambda _cfg=None: {"safe": True, "paper_entry_allowed": True, "blockers": []})
    monkeypatch.setattr(
        watch,
        "final_30_lock_status",
        lambda: {"date": _today_ist(), "final_30_lock_status": "LOCKED", "final_30_health": "HEALTHY", "final_30_count": 30, "runtime_scan_symbols_count": 30},
    )
    monkeypatch.setattr(watch, "final_30_payload", lambda: {"final_30_count": 30, "final_30_health": "HEALTHY", "symbols": []})
    monkeypatch.setattr(
        watch,
        "provider_readiness_state",
        lambda _cfg: {"provider_status": "OK", "provider_readiness_state": "CORE_DATA_READY", "fresh_ltp_count": 30, "missing_ltp_count": 0, "fresh_candle_count": 30},
    )

    snap = watch.build_snapshot()

    assert snap["runtime"]["next_safe_command"] == "nse-paper-start"


def test_watch_market_open_running_session_does_not_show_preopen_wait(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)
    monkeypatch.setattr("app.exchange_calendar.calendar_status", lambda _segment="NSE_EQ": {"market_open": True})
    monkeypatch.setattr(watch, "duplicate_session_blocker", lambda: {"duplicate_session_blocked": False})
    monkeypatch.setattr(watch, "market_open_supervisor_state", lambda: {"phase": "PREOPEN_WAIT", "status": "PREOPEN_WAIT"})
    monkeypatch.setattr(watch, "paper_entry_allowed", lambda _cfg=None: {"safe": True, "paper_entry_allowed": True, "blockers": []})
    monkeypatch.setattr(
        watch,
        "final_30_lock_status",
        lambda: {"date": _today_ist(), "final_30_lock_status": "LOCKED", "final_30_health": "HEALTHY", "final_30_count": 30, "runtime_scan_symbols_count": 30},
    )
    monkeypatch.setattr(watch, "final_30_payload", lambda: {"final_30_count": 30, "final_30_health": "HEALTHY", "symbols": []})
    monkeypatch.setattr(
        watch,
        "provider_readiness_state",
        lambda _cfg: {"provider_status": "OK", "provider_readiness_state": "CORE_DATA_READY", "fresh_ltp_count": 30, "missing_ltp_count": 0, "fresh_candle_count": 30},
    )

    snap = watch.build_snapshot()
    text = watch.format_dashboard(snap)

    assert snap["runtime"]["market_open_supervisor_phase"] == "MARKET_OPEN_SESSION_RUNNING"
    assert snap["runtime"]["market_open_supervisor_status"] == "HISTORICAL_PREOPEN_WAIT_NON_BLOCKING"
    assert "market_open_supervisor_phase: PREOPEN_WAIT" not in text
    assert "market_open_supervisor_status: PREOPEN_WAIT" not in text


def test_watch_ready_state_clears_stale_auto_healer_blockers(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)
    monkeypatch.setattr(watch, "duplicate_session_blocker", lambda: {"duplicate_session_blocked": False})
    monkeypatch.setattr(watch, "paper_entry_allowed", lambda _cfg=None: {"safe": True, "paper_entry_allowed": True, "blockers": []})
    monkeypatch.setattr(watch, "runtime_contradictions", lambda _data: [])
    monkeypatch.setattr(
        watch,
        "auto_healer_section",
        lambda: {
            "auto_healer_status": "ACTIVE",
            "health_classification": "ORANGE_WAIT_RETRY",
            "current_blockers": ["CANONICAL_PAPER_SESSION_INACTIVE", "NO_ELIGIBLE_SYMBOLS"],
            "next_safe_command": "nse-auto-healer --once",
        },
    )
    monkeypatch.setattr(
        watch,
        "final_30_lock_status",
        lambda: {"date": _today_ist(), "final_30_lock_status": "LOCKED", "final_30_health": "HEALTHY", "final_30_count": 30, "runtime_scan_symbols_count": 30},
    )
    monkeypatch.setattr(watch, "final_30_payload", lambda: {"final_30_count": 30, "final_30_health": "HEALTHY", "symbols": []})
    monkeypatch.setattr(
        watch,
        "provider_readiness_state",
        lambda _cfg: {"provider_status": "OK", "provider_readiness_state": "CORE_DATA_READY", "fresh_ltp_count": 30, "missing_ltp_count": 0, "fresh_candle_count": 30},
    )

    snap = watch.build_snapshot()

    assert snap["auto_healer"]["auto_healer_status"] == "PASS"
    assert snap["auto_healer"]["health_classification"] == "GREEN_READY"
    assert snap["auto_healer"]["current_blockers"] == []
    assert snap["auto_healer"]["next_safe_command"] == "nse-paper-watch --once"


def test_watch_provider_ready_suppresses_stale_data_warning(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)
    monkeypatch.setattr("app.exchange_calendar.calendar_status", lambda _segment="NSE_EQ": {"market_open": True})
    monkeypatch.setattr(
        watch,
        "final_30_lock_status",
        lambda: {"date": _today_ist(), "final_30_lock_status": "LOCKED", "final_30_health": "HEALTHY", "final_30_count": 30, "runtime_scan_symbols_count": 30},
    )
    monkeypatch.setattr(watch, "final_30_payload", lambda: {"final_30_count": 30, "final_30_health": "HEALTHY", "symbols": []})
    monkeypatch.setattr(
        watch,
        "provider_readiness_state",
        lambda _cfg: {"provider_status": "OK", "provider_readiness_state": "CORE_DATA_READY", "fresh_ltp_count": 30, "missing_ltp_count": 0, "fresh_candle_count": 30},
    )
    storage.write_json("universe_scan_snapshot.json", {"data_timestamp": "2026-01-01T00:00:00+00:00", "stale_ltp_count": 113})

    snap = watch.build_snapshot()

    assert not any(str(w).startswith("data timestamp stale") for w in snap["runtime"]["warnings"])


def test_watch_active_session_canonical_final30_overlay_sanitizes_stale_scanner_payload(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)
    monkeypatch.setattr("app.exchange_calendar.calendar_status", lambda _segment="NSE_EQ": {"market_open": True})
    monkeypatch.setattr(watch, "duplicate_session_blocker", lambda: {"duplicate_session_blocked": False})
    monkeypatch.setattr(
        watch,
        "paper_entry_allowed",
        lambda _cfg=None: {
            "safe": True,
            "paper_entry_allowed": True,
            "blockers": ["CONTRADICTION_PROVIDER_READY_WITH_ZERO_FRESH_DATA"],
            "safety_blockers": [],
            "paper_transaction_blocker": None,
            "runtime_schema_blockers": [],
            "runtime_contradictions": [
                "CONTRADICTION_PROVIDER_READY_WITH_ZERO_FRESH_DATA:WARNING:Provider is trading-ready but fresh LTP or candle count is zero"
            ],
        },
    )
    symbols = [f"F30SYM{i:02d}" for i in range(30)]
    _write_final30_trade_data(monkeypatch, symbols)
    monkeypatch.setattr(
        watch,
        "final_30_lock_status",
        lambda: {"date": _today_ist(), "final_30_lock_status": "LOCKED", "final_30_health": "HEALTHY", "final_30_count": 30, "final_30_symbols": symbols, "runtime_scan_symbols_count": 30},
    )
    monkeypatch.setattr(
        watch,
        "final_30_payload",
        lambda: {"final_30_count": 30, "final_30_health": "HEALTHY", "symbols": symbols},
    )
    monkeypatch.setattr(
        watch,
        "provider_readiness_state",
        lambda _cfg: {
            "provider_status": "OK",
            "provider_readiness_state": "CORE_DATA_READY",
            "fresh_ltp_count": 30,
            "missing_ltp_count": 0,
            "stale_ltp_count": 0,
            "fresh_candle_count": 30,
        },
    )
    storage.write_json(
        "paper_session_state.json",
        {
            "updated_at": "2026-06-04T03:30:00+00:00",
            "status": "PAPER_SESSION_NO_VALID_SETUP",
            "cycle": 19,
            "last_cycle": {
                "scanner_top_rejection_reasons": {
                    "NOT_SCANNED_BY_DESIGN": 3070,
                    "STALE_LTP": 113,
                    "LOW_CANDLE_VOLUME": 4,
                    "CHANGE_PCT_BELOW_THRESHOLD": 3,
                    "STALE_SIGNAL_TIMESTAMP": 2,
                    "TRADE_NOTIONAL_EXCEEDS_CAP": 1,
                },
            },
        },
    )
    storage.write_json(
        "universe_scan_snapshot.json",
        {
            "current_live_fresh_ltp_count": "-",
            "fresh_ltp_count": 0,
            "missing_ltp_count": 0,
            "stale_ltp_count": 113,
            "broad_universe_stale_ltp_count": "-",
            "fresh_candle_count": "-",
            "provider_status_context": "MARKET_OPEN_TRADING",
            "data_timestamp": "2026-01-01T00:00:00+00:00",
        },
    )

    snap = watch.build_snapshot()
    text = watch.format_dashboard(snap)

    assert snap["current"]["latest_cycle"] == 19
    assert snap["scanner"]["current_live_fresh_ltp_count"] == 30
    assert snap["scanner"]["fresh_candle_count"] == 30
    assert snap["scanner"]["missing_ltp_count"] == 0
    assert snap["scanner"]["stale_ltp_count"] == 0
    assert snap["scanner"]["broad_universe_stale_ltp_count"] == 113
    assert snap["scanner"]["provider_status_context"] == "FINAL30_CURRENT_PROVIDER_READY"
    assert snap["runtime"]["next_safe_command"] == "nse-paper-watch --once"
    assert "BROAD_UNIVERSE_NOT_SCANNED_BY_DESIGN:113" in snap["scanner"]["non_blocking_warnings"]
    assert not any(str(w).startswith("data timestamp stale") for w in snap["runtime"]["warnings"])
    assert snap["paper_entry_gate_report"]["runtime_contradictions"] == []
    assert snap["paper_entry_gate_report"]["blockers"] == []
    assert "CONTRADICTION_PROVIDER_READY_WITH_ZERO_FRESH_DATA" not in text
    assert "top_rejection_reasons: NOT_SCANNED_BY_DESIGN=3070, BROAD_UNIVERSE_STALE_LTP_NON_BLOCKING=113" in text
    assert "LOW_CANDLE_VOLUME=4" in text
    assert "CHANGE_PCT_BELOW_THRESHOLD=3" in text
    assert "STALE_SIGNAL_TIMESTAMP=2" in text
    assert "TRADE_NOTIONAL_EXCEEDS_CAP=1" in text
    assert "data timestamp stale" not in text
    assert "current_live_fresh_ltp_count: 30" in text
    assert "fresh_candle_count: 30" in text
    assert "stale_ltp_count: 0" in text


def test_watch_finalizer_repairs_exact_failed_render_payload(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)
    monkeypatch.setattr("app.exchange_calendar.calendar_status", lambda _segment="NSE_EQ": {"market_open": True})
    monkeypatch.setattr(watch, "duplicate_session_blocker", lambda: {"duplicate_session_blocked": False})
    monkeypatch.setattr(watch, "paper_entry_allowed", lambda _cfg=None: {"safe": True, "paper_entry_allowed": True, "blockers": [], "runtime_contradictions": []})
    monkeypatch.setattr(
        watch,
        "final_30_lock_status",
        lambda: {"date": _today_ist(), "final_30_lock_status": "LOCKED", "final_30_health": "HEALTHY", "final_30_count": 30, "runtime_scan_symbols_count": 30},
    )
    monkeypatch.setattr(watch, "final_30_payload", lambda: {"final_30_count": 30, "final_30_health": "HEALTHY", "symbols": []})
    provider_ready = {
        "provider_status": "OK",
        "provider_readiness_state": "CORE_DATA_READY",
        "fresh_ltp_count": 30,
        "missing_ltp_count": 0,
        "stale_ltp_count": 0,
        "fresh_candle_count": 30,
    }
    monkeypatch.setattr(watch, "provider_readiness_state", lambda _cfg: provider_ready)

    snap = watch.build_snapshot()
    snap["runtime"]["next_safe_command"] = "nse-market-open-validation --paper"
    snap["runtime"]["warnings"] = ["data timestamp stale (14588s)"]
    snap["scanner"].update(
        {
            "current_live_fresh_ltp_count": "-",
            "stale_ltp_count": 113,
            "broad_universe_stale_ltp_count": "-",
            "fresh_candle_count": "-",
            "provider_status_context": "MARKET_OPEN_TRADING",
            "non_blocking_warnings": [],
            "top_rejection_reasons": {"STALE_LTP": 113},
        }
    )
    snap["paper_entry_gate_report"]["runtime_contradictions"] = [
        "CONTRADICTION_PROVIDER_READY_WITH_ZERO_FRESH_DATA:WARNING:Provider is trading-ready but fresh LTP or candle count is zero"
    ]

    snap = watch.finalize_final30_ready_snapshot(snap, provider_ready)
    text = watch.format_dashboard(snap)

    assert "data timestamp stale" not in text
    assert "CONTRADICTION_PROVIDER_READY_WITH_ZERO_FRESH_DATA" not in text
    assert "NEXT_ACTION: nse-market-open-validation --paper" not in text
    assert "NEXT_ACTION: nse-paper-watch --once" in text
    assert "current_live_fresh_ltp_count: 30" in text
    assert "fresh_candle_count: 30" in text
    assert "stale_ltp_count: 0" in text
    assert "broad_universe_stale_ltp_count: 113" in text
    assert "provider_status_context: FINAL30_CURRENT_PROVIDER_READY" in text
    assert "non_blocking_warnings: BROAD_UNIVERSE_NOT_SCANNED_BY_DESIGN:113" in text


def test_watch_true_provider_not_ready_keeps_stale_data_warning(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)
    monkeypatch.setattr("app.exchange_calendar.calendar_status", lambda _segment="NSE_EQ": {"market_open": True})
    monkeypatch.setattr(
        watch,
        "final_30_lock_status",
        lambda: {"date": _today_ist(), "final_30_lock_status": "LOCKED", "final_30_health": "HEALTHY", "final_30_count": 30, "runtime_scan_symbols_count": 30},
    )
    monkeypatch.setattr(watch, "final_30_payload", lambda: {"final_30_count": 30, "final_30_health": "HEALTHY", "symbols": []})
    monkeypatch.setattr(
        watch,
        "provider_readiness_state",
        lambda _cfg: {"provider_status": "NO_DATA", "provider_readiness_state": "PROVIDER_NOT_READY", "fresh_ltp_count": 0, "missing_ltp_count": 30, "stale_ltp_count": 30, "fresh_candle_count": 0},
    )
    storage.write_json("universe_scan_snapshot.json", {"data_timestamp": "2026-01-01T00:00:00+00:00", "stale_ltp_count": 113})

    snap = watch.build_snapshot()

    assert any(str(w).startswith("data timestamp stale") for w in snap["runtime"]["warnings"])
    assert snap["scanner"]["provider_blocking_readiness"] is True


def test_watch_no_trades_today_suppresses_stale_latest_order_current_fields(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)
    monkeypatch.setattr(watch, "paper_trades_today", lambda state=None: 0)
    storage.write_json("orders.json", [{"mode": "PAPER", "order_id": "OLD-ORDER", "status": "FILLED", "created_at": "2026-01-01T00:00:00+00:00"}])
    storage.write_json(
        "positions.json",
        [
            {
                "mode": "PAPER",
                "symbol": "INFY",
                "status": "CLOSED",
                "entry_price": 100,
                "stop_loss": 99,
                "exit_price": 100.5,
                "pnl": 5,
                "closed_at": "2026-01-01T00:00:00+00:00",
            }
        ],
    )

    snap = watch.build_snapshot()
    text = watch.format_dashboard(snap)

    assert snap["trades"]["paper_trades_today"] == 0
    assert snap["trades"]["latest_paper_order_id"] is None
    assert snap["trades"]["expected_stop"] is None
    assert snap["trades"]["historical_exit_protection"].get("expected_stop") == 99
    assert "latest_paper_order_id: OLD-ORDER" not in text


def test_watch_true_open_position_monitor_down_still_warns(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)
    storage.write_json("positions.json", [{"mode": "PAPER", "symbol": "INFY", "status": "OPEN"}])
    monkeypatch.setattr(
        watch,
        "fast_monitor_health",
        lambda market_open=False: {"fast_monitor_status": "STALE", "monitor_blocking_new_entries": True, "monitor_block_reason": "FAST_MONITOR_STALE_BLOCK_NEW_ENTRIES"},
    )

    snap = watch.build_snapshot()

    assert snap["positions"]["open_positions_count"] == 1
    assert snap["positions"]["monitor_blocking_new_entries"] is True
    assert "FAST_MONITOR_STALE_BLOCK_NEW_ENTRIES" in snap["runtime"]["warnings"]


def test_watch_true_active_sl_breach_still_prints_critical(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)
    today = datetime.now(ZoneInfo("Asia/Kolkata")).date().isoformat()
    storage.write_json(
        "positions.json",
        [
            {
                "order_id": "CONFIPET-BAD",
                "mode": "PAPER",
                "symbol": "CONFIPET",
                "status": "CLOSED",
                "direction": "SELL",
                "entry_price": 75.57,
                "stop_loss": 75.95,
                "quantity": 1315,
                "exit_price": 78.3,
                "pnl": -3589.95,
                "closed_at": f"{today}T10:00:00+05:30",
            }
        ],
    )
    monkeypatch.setattr(watch, "paper_stop_loss_breach", lambda _state=None: {"blocked": True, "symbol": "CONFIPET"})

    snap = watch.build_snapshot()
    text = watch.format_dashboard(snap)

    assert snap["trades"]["blocked_new_entries_due_to_sl_breach"] is True
    assert snap["trades"]["critical_breach"]["symbol"] == "CONFIPET"
    assert "CRITICAL: STOP LOSS BREACH DETECTED" in text
    assert "action_taken: new entries blocked; existing positions monitored" in text


def test_cycle_readiness_proof_accepts_complete_unblocked_final30_cycle():
    cycle = {
        "new_entries_blocked": False,
        "provider_entry_blocked": False,
        "provider_status": "OK",
        "final_30_lock_status": "LOCKED",
        "final_30_count": 30,
        "runtime_scan_symbols_count": 30,
        "available_candle_count": 30,
        "required_candle_count": 3,
    }

    assert watch._cycle_proves_entry_ready(cycle) is True


def test_cycle_readiness_proof_fails_closed_on_provider_or_final30_blocker():
    base = {
        "new_entries_blocked": False,
        "provider_entry_blocked": False,
        "provider_status": "OK",
        "final_30_lock_status": "LOCKED",
        "final_30_count": 30,
        "runtime_scan_symbols_count": 30,
        "candle_count": 3,
        "required_candle_count": 3,
    }
    assert watch._cycle_proves_entry_ready({**base, "provider_entry_blocked": True}) is False
    assert watch._cycle_proves_entry_ready({**base, "runtime_scan_symbols_count": 29}) is False
    assert watch._cycle_proves_entry_ready({**base, "candle_count": 2}) is False


def test_paper_watch_renders_lifecycle_blocker_and_historical_order_state() -> None:
    text = watch.format_live_monitor(
        {
            "current": {"timestamp": "2026-07-09T05:00:00+00:00", "latest_cycle": 16},
            "positions": {"open_positions_count": 0},
            "trades": {},
            "candidate": {"primary_failed_condition": "HISTORICAL_DECISION_DIAGNOSTIC_ONLY"},
            "scanner": {
                "provider_readiness_state": "CORE_DATA_READY",
                "final_30_lock_status": "LOCKED",
                "final30_trade_data_status": "FINAL30_TRADE_DATA_READY",
            },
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
                "state_trading_date": "2026-07-09",
                "state_age_seconds": 1000,
                "source_mode": "STALE",
                "freshness_class": "STALE_SAME_DAY",
                "paper_lifecycle_status": "STALE_SESSION_DIAGNOSTIC",
                "paper_lifecycle_latest_order_state": "FILLED_OR_COMPLETED",
                "paper_lifecycle_blockers": ["SESSION_NOT_RUNNING", "AUTO_APPROVAL_WITHOUT_SESSION"],
            },
            "paper_entry_allowed_safe": False,
            "paper_entry_allowed_blockers": ["SESSION_NOT_RUNNING"],
            "paper_entry_gate_report": {"blockers": ["SESSION_NOT_RUNNING"], "runtime_contradictions": []},
            "auto_healer": {},
        }
    )

    assert "ENTRY BLOCKED" in text
    assert "SESSION_NOT_RUNNING" in text
    assert "Lifecycle: STALE_SESSION_DIAGNOSTIC" in text
    assert "Order state: FILLED_OR_COMPLETED" in text
