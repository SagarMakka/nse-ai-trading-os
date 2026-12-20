from __future__ import annotations

from datetime import datetime, time, timedelta, timezone
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from app import storage


IST = ZoneInfo("Asia/Kolkata")


def _cfg(**overrides):
    base = {
        "trading_mode": "PAPER",
        "allow_live_trading": False,
        "dhan_live_order_enabled": False,
        "symbols": ["RELIANCE", "INFY", "SBIN", "TCS", "ICICIBANK", "HDFCBANK"],
        "dhan_client_id": "client",
        "dhan_access_token": "header.payload.signature",
        "dhan_exchange_segment": "NSE_EQ",
        "data_warmup_max_symbols_startup": 6,
        "min_core_candle_ready_symbols": 3,
        "morning_active_universe_max_live_checks": 650,
        "intraday_injection_max_live_checks_per_day": 300,
        "dhan_max_calls_per_minute": 45,
    }
    base.update(overrides)
    return SimpleNamespace(**base)


def _ltp_cache(symbols, now):
    event = now - timedelta(seconds=1)
    return {
        "timestamp": now.isoformat(),
        "source": "DHAN_QUOTE",
        "prices": {symbol: 100 + index for index, symbol in enumerate(symbols)},
        "price_timestamps": {symbol: event.isoformat() for symbol in symbols},
        "price_received_timestamps": {symbol: now.isoformat() for symbol in symbols},
        "price_timestamp_sources": {symbol: "DHAN_LAST_TRADE_TIME" for symbol in symbols},
        "price_timestamp_ambiguous": {symbol: False for symbol in symbols},
    }


def _completed_candles(now):
    return [
        {
            "timestamp": (now - timedelta(minutes=6 + (index * 5))).isoformat(),
            "interval": "5minute",
            "open": 100,
            "high": 101,
            "low": 99,
            "close": 100,
            "volume": 1000,
        }
        for index in range(5)
    ]


def test_market_open_ignores_previous_day_next_allowed_request_time(monkeypatch, tmp_path):
    import app.api_budget_governor as budget

    monkeypatch.setattr(storage, "DATA", tmp_path)
    monkeypatch.setattr(budget, "_now", lambda: datetime(2026, 6, 8, 4, 0, tzinfo=timezone.utc))
    storage.write_json(
        "api_budget_governor.json",
        {
            "date": "2026-06-08",
            "dhan_calls": [],
            "morning_live_symbols_checked": 0,
            "intraday_injection_live_symbols_checked": 0,
            "cooldown_until": "2026-06-05T07:32:20+00:00",
        },
    )

    out = budget.can_check_symbols(1, phase="MORNING_ACTIVE", cfg=_cfg())

    assert out["allowed"] is True
    assert out["next_allowed_request_time"] is None
    assert out["stale_discovery_cooldown_ignored"] is True


def test_provider_core_data_ready_not_classified_as_warming_up(monkeypatch, tmp_path):
    import app.dhan_market_data as dhan

    monkeypatch.setattr(storage, "DATA", tmp_path)
    dhan.reset_dhan_ltp_runtime_state()
    now = datetime(2026, 8, 6, 5, 0, tzinfo=timezone.utc)  # R20_FIXED_MARKET_TIME
    monkeypatch.setattr(dhan, "_now", lambda: now)
    symbols = _cfg().symbols
    storage.write_json("dhan_ltp_cache.json", _ltp_cache(symbols, now))
    storage.write_json("dhan_candle_cache.json", {s: {"fetched_at": now.isoformat(), "interval": "5minute", "candles": _completed_candles(now)} for s in symbols})
    storage.write_json("dhan_market_snapshot.json", {"provider_status": "OK", "reason": "CORE_DATA_READY", "symbols_requested": symbols})

    out = dhan.provider_readiness_state(_cfg())

    assert out["provider_readiness_state"] == "CORE_DATA_READY"
    assert out["provider_readiness_state"] != "PROVIDER_WARMING_UP"
    assert out["provider_error_summary"] == "CORE_DATA_READY"


def test_provider_stale_candles_do_not_create_core_data_ready(monkeypatch, tmp_path):
    import app.dhan_market_data as dhan

    monkeypatch.setattr(storage, "DATA", tmp_path)
    dhan.reset_dhan_ltp_runtime_state()
    now = datetime.combine(datetime.now(IST).date(), time(11, 45), tzinfo=IST).astimezone(timezone.utc)
    old = now - timedelta(hours=2)
    monkeypatch.setattr(dhan, "_now", lambda: now)
    symbols = _cfg().symbols[:3]
    storage.write_json(
        "dhan_ltp_cache.json",
        _ltp_cache(symbols, now),
    )
    storage.write_json("dhan_candle_cache.json", {s: {"fetched_at": old.isoformat(), "interval": "5minute", "candles": _completed_candles(old)} for s in symbols})
    storage.write_json("dhan_market_snapshot.json", {"provider_status": "OK", "reason": "CORE_DATA_READY", "symbols_requested": symbols})

    out = dhan.provider_readiness_state(_cfg(symbols=symbols, min_core_candle_ready_symbols=3), symbols=symbols)

    assert out["provider_readiness_state"] == "PROVIDER_CANDLES_STALE"
    assert out["trading_ready"] is False
    assert out["fresh_candle_count"] == 0
    assert out["stale_candle_count"] == 3


def test_partial_universe_remains_diagnostic_for_10_to_29_valid_symbols(monkeypatch, tmp_path):
    import app.adaptive_universe as au

    monkeypatch.setattr(storage, "DATA", tmp_path)
    symbols = [f"SYM{i}" for i in range(12)]
    monkeypatch.setattr(au, "_master_liquid_symbols", lambda cfg=None, limit=650: symbols)
    now = datetime.now(IST).astimezone(timezone.utc)
    storage.write_json("dhan_ltp_cache.json", _ltp_cache(symbols, now))
    storage.write_json("dhan_candle_cache.json", {s: {"fetched_at": now.isoformat(), "interval": "5minute", "candles": _completed_candles(now)} for s in symbols})

    out = au.build_active_universe(_cfg(symbols=symbols))
    status = au.adaptive_status(_cfg(symbols=symbols))

    assert out["validated_symbol_count"] == 12
    assert status["progressive_lock_status"] == "MISSING"
    assert status["partial_symbol_count"] == 0
    assert status["can_trade_partial_universe"] is False
    assert status["exact_blocker"] == "NO_VALIDATED_LOCK"
    assert status["cache_fallback_tradable"] is False


def test_no_validated_symbols_reports_precise_breakdown(monkeypatch, tmp_path):
    import app.adaptive_universe as au

    monkeypatch.setattr(storage, "DATA", tmp_path)
    symbols = [f"SYM{i}" for i in range(12)]
    monkeypatch.setattr(au, "_master_liquid_symbols", lambda cfg=None, limit=650: symbols)

    au.build_active_universe(_cfg(symbols=symbols))
    status = au.adaptive_status(_cfg(symbols=symbols))

    assert status["can_trade_partial_universe"] is False
    assert status["exact_blocker"] == "NO_VALIDATED_LOCK"
    assert status["validation_breakdown"]["missing_ltp"] == 12
    assert status["background_discovery_active"] is False


def test_overdebited_zero_check_budget_repairs_before_current_day_validation(monkeypatch, tmp_path):
    import app.adaptive_universe as au

    monkeypatch.setattr(storage, "DATA", tmp_path)
    symbols = [f"SYM{i}" for i in range(12)]
    monkeypatch.setattr(au, "_master_liquid_symbols", lambda cfg=None, limit=650: symbols)
    monkeypatch.setattr(au, "calendar_status", lambda _segment: {"market_open": True, "calendar_status": "MARKET_OPEN"})
    monkeypatch.setattr(
        au,
        "warmup_market_data",
        lambda requested, cfg, max_symbols=None, dry_run=False, force=False, mode="core_only": {
            "status": "CORE_DATA_READY",
            "symbols_fetch_attempted_count": len(requested),
        },
    )
    now = datetime.now(IST).astimezone(timezone.utc)
    storage.write_json("dhan_ltp_cache.json", _ltp_cache(symbols, now))
    storage.write_json("dhan_candle_cache.json", {s: {"fetched_at": now.isoformat(), "interval": "5minute", "candles": _completed_candles(now)} for s in symbols})
    storage.write_json(
        "api_budget_governor.json",
        {
            "date": datetime.now(timezone.utc).date().isoformat(),
            "dhan_calls": [],
            "live_symbols_checked": 650,
            "morning_live_symbols_checked": 650,
            "intraday_injection_live_symbols_checked": 0,
            "ltp_calls": 9,
            "candle_calls": 0,
            "cooldown_until": None,
        },
    )
    storage.write_json(
        "active_universe_today.json",
        {
            "date": datetime.now(timezone.utc).date().isoformat(),
            "active_universe_count": 12,
            "live_symbols_checked_count": 0,
            "active_universe_warmup": {"status": "SKIPPED"},
            "validation_breakdown": {"budget_blocked": 12, "validated": 0},
        },
    )

    out = au.build_active_universe(_cfg(symbols=symbols, morning_active_universe_max_live_checks=650, market_open_active_refresh_max_symbols=12))
    status = au.adaptive_status(_cfg(symbols=symbols))
    repaired = storage.read_json("api_budget_governor.json", {})

    assert out["live_symbols_checked_count"] == 12
    assert out["validated_symbol_count"] == 12
    assert out["full_scan_used"] is False
    assert out["full_scan_allowed"] is False
    assert status["progressive_lock_status"] == "MISSING"
    assert status["can_trade_partial_universe"] is False
    assert status["exact_blocker"] == "NO_VALIDATED_LOCK"
    assert repaired["morning_live_symbols_checked"] == 12
    assert repaired["morning_overdebit_previous_count"] == 650


def test_legitimate_exhausted_budget_is_not_repaired(monkeypatch, tmp_path):
    import app.api_budget_governor as budget

    monkeypatch.setattr(storage, "DATA", tmp_path)
    today = datetime.now(timezone.utc).date().isoformat()
    storage.write_json(
        "api_budget_governor.json",
        {
            "date": today,
            "dhan_calls": [],
            "live_symbols_checked": 650,
            "morning_live_symbols_checked": 650,
            "intraday_injection_live_symbols_checked": 0,
            "cooldown_until": None,
        },
    )
    storage.write_json(
        "active_universe_today.json",
        {
            "date": today,
            "active_universe_count": 80,
            "live_symbols_checked_count": 80,
            "active_universe_warmup": {"status": "CORE_DATA_READY"},
            "validation_breakdown": {"validated": 0},
        },
    )

    out = budget.can_check_symbols(1, phase="MORNING_ACTIVE", cfg=_cfg())
    state = storage.read_json("api_budget_governor.json", {})

    assert out["allowed"] is False
    assert out["reason"] == "LIVE_SYMBOL_CHECK_BUDGET_EXHAUSTED"
    assert state["morning_live_symbols_checked"] == 650
    assert "morning_overdebit_repair_date" not in state


def test_market_open_supervisor_restarts_stopped_canonical_session_safely(monkeypatch, tmp_path):
    import scripts.market_open_supervisor as sup

    monkeypatch.setattr(storage, "DATA", tmp_path)
    monkeypatch.setattr(sup, "LOG_FILE", tmp_path / "market_open_supervisor_events.jsonl")
    monkeypatch.setattr(sup, "load_config", lambda: _cfg())
    monkeypatch.setattr(sup, "calendar_status", lambda _segment: {"market_open": True, "calendar_status": "MARKET_OPEN"})
    monkeypatch.setattr(sup, "cleanup_legacy_runtime", lambda: {"cleanup_result": "OK"})
    monkeypatch.setattr(sup, "duplicate_session_blocker", lambda: {"duplicate_session_blocked": False})
    monkeypatch.setattr(sup, "stale_open_intraday_positions", lambda _today: {"count": 0})
    monkeypatch.setattr(sup, "open_paper_positions", lambda: [])
    monkeypatch.setattr(sup, "canonical_paper_session_active", lambda: False)
    monkeypatch.setattr(
        sup,
        "start_canonical_paper_session_if_safe",
        lambda reason: {"status": "PAPER_SESSION_START_REQUESTED", "canonical_session_restarted": True, "restart_reason": reason, "duplicate_session_blocked": False},
    )
    monkeypatch.setattr(sup, "warmup_market_data", lambda *_args, **_kwargs: {"status": "CORE_DATA_READY"})
    monkeypatch.setattr(sup, "provider_readiness_state", lambda _cfg: {"provider_readiness_state": "PROVIDER_NOT_READY"})

    out = sup.supervisor_once(SimpleNamespace())

    assert out["phase"] == "MARKET_OPEN_BUT_PROVIDER_NOT_READY"
    assert out["canonical_session_restarted"] is False
    assert out["restart_reason"] == "GATES_NOT_READY"
    assert out["paper_session_restart"]["status"] == "PAPER_SESSION_NOT_STARTED_GATES_NOT_READY"


def test_market_open_supervisor_attempts_bounded_active_warmup_before_provider_block(monkeypatch, tmp_path):
    import scripts.market_open_supervisor as sup

    monkeypatch.setattr(storage, "DATA", tmp_path)
    monkeypatch.setattr(sup, "LOG_FILE", tmp_path / "market_open_supervisor_events.jsonl")
    monkeypatch.setattr(sup, "load_config", lambda: _cfg())
    monkeypatch.setattr(sup, "calendar_status", lambda _segment: {"market_open": True, "calendar_status": "MARKET_OPEN"})
    monkeypatch.setattr(sup, "cleanup_legacy_runtime", lambda: {"cleanup_result": "OK"})
    monkeypatch.setattr(sup, "duplicate_session_blocker", lambda: {"duplicate_session_blocked": False})
    monkeypatch.setattr(sup, "stale_open_intraday_positions", lambda _today: {"count": 0})
    monkeypatch.setattr(sup, "open_paper_positions", lambda: [])
    monkeypatch.setattr(sup, "canonical_paper_session_active", lambda: True)
    monkeypatch.setattr(sup, "warmup_market_data", lambda *_args, **_kwargs: {"status": "CORE_DATA_READY"})
    states = iter([
        {"provider_readiness_state": "PROVIDER_NOT_READY", "fresh_ltp_count": 0},
        {"provider_readiness_state": "PROVIDER_FRESH_ENOUGH", "fresh_ltp_count": 30, "fresh_candle_count": 30},
    ])
    monkeypatch.setattr(sup, "provider_readiness_state", lambda _cfg: next(states))
    calls = {"active": 0}
    monkeypatch.setattr(sup, "build_active_universe", lambda _cfg: calls.__setitem__("active", calls["active"] + 1) or {"active_universe_count": 250, "live_symbols_checked_count": 250, "avoided_full_scan_count": 3250, "api_budget": {"api_budget_status": "AVAILABLE"}})
    monkeypatch.setattr(sup, "final_30_lock_status", lambda: {"final_30_lock_status": "LOCKED", "final_30_count": 30, "runtime_scan_symbols_count": 30})
    monkeypatch.setattr(
        sup,
        "_run_final30_trade_data_repair_if_needed",
        lambda _cfg, _lock, _provider: {"ready": True, "status": "FINAL30_TRADE_DATA_READY", "full_scan_used": False},
    )

    out = sup.supervisor_once(SimpleNamespace())

    assert calls["active"] == 1
    assert out["phase"] == "PAPER_SESSION_RUNNING"


def test_auto_healer_provider_warmup_once_updates_result(monkeypatch, tmp_path):
    import app.auto_healer as healer
    import app.config as config
    import app.recovery_playbooks as playbooks
    import app.adaptive_universe as au

    monkeypatch.setattr(storage, "DATA", tmp_path)
    monkeypatch.setattr(config, "load_config", lambda: _cfg())
    calls = {"active": 0}
    monkeypatch.setattr(au, "build_active_universe", lambda _cfg: calls.__setitem__("active", calls["active"] + 1) or {"status": "ACTIVE_UNIVERSE_BUILT", "live_symbols_checked_count": 30})
    monkeypatch.setattr(au, "adaptive_status", lambda _cfg=None: {"progressive_lock_status": "MISSING"})
    monkeypatch.setattr(playbooks, "provider_snapshot", lambda: {"provider_readiness_state": "PROVIDER_FRESH_ENOUGH", "fresh_ltp_count": 30, "fresh_candle_count": 30})
    telemetry = {
        "market_open": True,
        "day_state": "PROVIDER_WARMUP",
        "provider": {"provider_readiness_state": "PROVIDER_WARMING_UP"},
        "final30": {"final_30_lock_status": "MISSING", "blockers": ["FINAL30_NOT_LOCKED_BLOCK_NEW_ENTRIES"]},
        "session": {"canonical_paper_session_active": True, "duplicate_sessions_detected": False, "legacy_sessions_detected": [], "runtime_contradictions": []},
        "fast_monitor": {},
        "open_positions_count": 0,
    }
    monkeypatch.setattr(healer, "collect_telemetry", lambda simulate_market_open=False: telemetry)
    monkeypatch.setattr(healer, "safety_blockers", lambda: [])
    monkeypatch.setattr(playbooks, "safety_blockers", lambda: [])

    out = healer.build_status(no_heal=False)

    assert out["last_heal_action"] == "HEAL_PROVIDER_WARMUP"
    assert out["last_heal_result"] != "NOT_RUN"
    assert out["playbook_result"]["status"] == "HEAL_PROVIDER_WARMUP_PASS"
    assert calls["active"] == 1
