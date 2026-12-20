from __future__ import annotations

import json
from types import SimpleNamespace

import pytest


def _cfg():
    return SimpleNamespace(
        trading_mode="PAPER",
        allow_live_trading=False,
        dhan_live_order_enabled=False,
        symbols=["RELIANCE", "INFY"],
        paper_max_open_positions=10,
        max_open_positions=1,
        max_risk_per_trade=500,
        max_daily_loss=1500,
        min_confidence=70,
        min_rr=1.2,
    )


def _symbols(n: int) -> list[str]:
    return [f"SYM{i}" for i in range(n)]


def test_eod_builder_creates_base_universe(monkeypatch, tmp_path):
    from app import storage
    import app.adaptive_universe as au

    monkeypatch.setattr(storage, "DATA", tmp_path)
    monkeypatch.setattr(au, "_master_liquid_symbols", lambda cfg=None, limit=650: _symbols(500))
    out = au.build_base_universe(_cfg(), target_date="2026-06-05")

    assert out["symbol_count"] == 450
    assert out["full_scan_used"] is False
    assert out["previous_day_data_used_for_base_only"] is True
    assert (tmp_path / "base_universe_next_day.json").exists()


def test_base_universe_has_required_bucket_metadata(monkeypatch, tmp_path):
    from app import storage
    import app.adaptive_universe as au

    monkeypatch.setattr(storage, "DATA", tmp_path)
    monkeypatch.setattr(au, "_master_liquid_symbols", lambda cfg=None, limit=650: _symbols(300))
    out = au.build_base_universe(_cfg(), target_date="2026-06-05")
    row = out["symbols_detail"][0]

    assert row["exchange_segment"] == "NSE_EQ"
    assert row["source_buckets"]
    assert isinstance(row["bucket_scores"], dict)
    assert "bucket_breakdown" in out


def test_base_universe_target_min_max_enforced(monkeypatch, tmp_path):
    from app import storage
    import app.adaptive_universe as au

    monkeypatch.setattr(storage, "DATA", tmp_path)
    monkeypatch.setattr(au, "_master_liquid_symbols", lambda cfg=None, limit=650: _symbols(700))
    out = au.build_base_universe(_cfg())

    assert 250 <= out["symbol_count"] <= 650
    assert out["symbol_count"] == 450


def test_previous_day_data_cannot_create_partial_or_final_lock(monkeypatch, tmp_path):
    from app import storage
    from app.adaptive_universe import create_progressive_lock

    monkeypatch.setattr(storage, "DATA", tmp_path)
    rows = [{"symbol": s, "fresh_ltp": False, "fresh_candle": False} for s in _symbols(30)]
    lock = create_progressive_lock(rows, paper=True)

    assert lock["final_30_lock_status"] == "BLOCK_NEW_ORDERS"
    assert lock["blocked_reason"] == "CURRENT_DAY_FRESH_VALIDATION_MISSING"
    assert not (tmp_path / "final_30_today.json").exists()


def test_simulated_active_universe_requires_explicit_isolated_root(monkeypatch):
    from app import storage
    from app import adaptive_universe as au

    monkeypatch.setattr(
        au,
        "load_base_universe",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("state must not be read")),
    )

    with pytest.raises(storage.StateRootSafetyError, match="state root|STATE_ROOT|state_root"):
        au.build_active_universe(_cfg(), simulate_market_open=True)


def test_build_active_universe_cli_requires_root_before_loading_config(monkeypatch):
    from app import storage
    import scripts.build_active_universe as cli

    monkeypatch.setattr(
        cli,
        "load_config",
        lambda: (_ for _ in ()).throw(AssertionError("config must not load")),
    )

    with pytest.raises(storage.StateRootSafetyError, match="state root|STATE_ROOT|state_root"):
        cli.main(["--simulate-market-open"])


def test_active_universe_rejects_state_root_without_simulation(monkeypatch, tmp_path):
    from app import adaptive_universe as au
    from app import storage
    import scripts.build_active_universe as cli

    monkeypatch.setattr(
        au,
        "load_base_universe",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("state must not load")),
    )
    monkeypatch.setattr(
        cli,
        "load_config",
        lambda: (_ for _ in ()).throw(AssertionError("config must not load")),
    )

    with pytest.raises(storage.StateRootSafetyError, match="only with"):
        au.build_active_universe(_cfg(), state_root=str(tmp_path / "unused-root"))
    with pytest.raises(SystemExit) as exc:
        cli.main(["--state-root", str(tmp_path / "unused-root")])
    assert exc.value.code == 2


def test_build_active_universe_cli_loads_config_inside_simulation_root(monkeypatch, tmp_path):
    from app import storage
    import scripts.build_active_universe as cli

    simulation_root = (tmp_path / "simulation-cli-state").resolve()
    observed = {}

    def fake_load_config():
        observed["config_root"] = storage.get_state_root()
        return _cfg()

    def fake_build(cfg, *, simulate_market_open=False, state_root=None):
        observed["build_root"] = storage.get_state_root()
        observed["state_root"] = state_root
        observed["simulate"] = simulate_market_open
        return {"status": "ACTIVE_UNIVERSE_BUILT"}

    monkeypatch.setattr(cli, "load_config", fake_load_config)
    monkeypatch.setattr(cli, "build_active_universe", fake_build)

    assert cli.main(["--simulate-market-open", "--state-root", str(simulation_root)]) == 0
    assert observed == {
        "config_root": simulation_root,
        "build_root": simulation_root,
        "state_root": str(simulation_root),
        "simulate": True,
    }


def test_simulated_active_universe_uses_only_explicit_root_without_budget_debit(monkeypatch, tmp_path):
    from app import adaptive_universe as au

    symbols = [f"SIM{i}" for i in range(30)]
    monkeypatch.setattr(au, "_master_liquid_symbols", lambda cfg=None, limit=650: symbols)
    simulation_root = tmp_path / "simulation-state"

    out = au.build_active_universe(
        _cfg(),
        simulate_market_open=True,
        state_root=str(simulation_root),
    )

    assert out["validated_symbol_count"] == 30
    assert out["live_symbols_checked_count"] == 0
    assert out["simulated_symbols_checked_count"] == 30
    assert (simulation_root / "active_universe_today.json").is_file()
    budget = json.loads((simulation_root / "api_budget_governor.json").read_text())
    assert budget["live_symbols_checked"] == 0
    assert budget["morning_live_symbols_checked"] == 0
    assert budget["dhan_calls"] == []


def test_simulated_progressive_lock_never_persists_canonical_truth(monkeypatch, tmp_path):
    from app import storage
    from app.adaptive_universe import create_progressive_lock

    monkeypatch.setattr(storage, "DATA", tmp_path)
    rows = [
        {
            "symbol": symbol,
            "fresh_ltp": True,
            "fresh_candle": True,
            "current_day_validated": True,
        }
        for symbol in _symbols(30)
    ]

    lock = create_progressive_lock(rows, active={"active_universe_count": 30}, paper=True, persist=False)

    assert lock["final_30_lock_status"] == "LOCKED"
    assert not (tmp_path / "final30_truth_today.json").exists()
    assert not (tmp_path / "final_30_today.json").exists()
    assert not list(tmp_path.glob("final_30_locked_*.json"))


def test_partial_final_lock_created_for_10_to_29_fresh_symbols(monkeypatch, tmp_path):
    from app import storage
    from app.adaptive_universe import create_progressive_lock
    from app.universe_discovery import final_30_lock_status, runtime_candidates

    monkeypatch.setattr(storage, "DATA", tmp_path)
    rows = [{"symbol": s, "fresh_ltp": True, "fresh_candle": True, "current_day_validated": True} for s in _symbols(12)]
    lock = create_progressive_lock(rows, paper=True)
    status = final_30_lock_status(lock["date"])
    runtime = runtime_candidates(_cfg(), allow_fallback_scan=False)

    assert lock["status"] == "PARTIAL_FINAL_LOCK"
    assert lock["final_30_lock_status"] == "BLOCK_NEW_ORDERS"
    assert lock["can_trade_partial_universe"] is False
    assert status["final_30_lock_status"] != "LOCKED"
    assert runtime["block_new_orders"] is True


def test_partial_trading_blocked_below_minimum(monkeypatch, tmp_path):
    from app import storage
    from app.adaptive_universe import create_progressive_lock

    monkeypatch.setattr(storage, "DATA", tmp_path)
    rows = [{"symbol": s, "fresh_ltp": True, "fresh_candle": True, "current_day_validated": True} for s in _symbols(9)]
    lock = create_progressive_lock(rows, paper=True)

    assert lock["status"] == "SAFE_BLOCKED"
    assert lock["blocked_reason"] == "PROGRESSIVE_MIN_VALIDATED_SYMBOLS_NOT_MET"


def test_background_discovery_upgrades_partial_to_final30(monkeypatch, tmp_path):
    from app import storage
    from app.adaptive_universe import create_progressive_lock

    monkeypatch.setattr(storage, "DATA", tmp_path)
    partial = create_progressive_lock([{"symbol": s, "fresh_ltp": True, "fresh_candle": True, "current_day_validated": True} for s in _symbols(15)], paper=True)
    full = create_progressive_lock([{"symbol": s, "fresh_ltp": True, "fresh_candle": True, "current_day_validated": True} for s in _symbols(30)], paper=True)

    assert partial["status"] == "PARTIAL_FINAL_LOCK"
    assert full["status"] == "FINAL30_LOCKED"
    assert full["final_30_count"] == 30


def test_full_scan_requires_explicit_force(monkeypatch, tmp_path):
    from app import storage
    import app.adaptive_universe as au

    monkeypatch.setattr(storage, "DATA", tmp_path)
    monkeypatch.setattr(au, "_master_liquid_symbols", lambda cfg=None, limit=650: _symbols(500))
    base = au.build_base_universe(_cfg())
    active = au.build_active_universe(_cfg())

    assert base["full_scan_allowed"] is False
    assert active["full_scan_used"] is False
    assert active["live_symbols_checked_count"] <= 650


def test_active_universe_validation_uses_reduced_capped_symbols(monkeypatch, tmp_path):
    from app import storage
    import app.adaptive_universe as au

    monkeypatch.setattr(storage, "DATA", tmp_path)
    monkeypatch.setattr(au, "_master_liquid_symbols", lambda cfg=None, limit=650: _symbols(500))
    monkeypatch.setattr(au, "calendar_status", lambda _segment: {"market_open": True, "calendar_status": "MARKET_OPEN"})
    seen = {}

    def _warm(symbols, cfg, max_symbols=None, dry_run=False, force=False, mode="core_only"):
        seen["count"] = len(symbols)
        seen["mode"] = mode
        return {"status": "NO_DATA", "symbols_fetch_attempted_count": len(symbols)}

    monkeypatch.setattr(au, "warmup_market_data", _warm)
    cfg = SimpleNamespace(
        trading_mode="PAPER",
        allow_live_trading=False,
        dhan_live_order_enabled=False,
        symbols=["RELIANCE", "INFY"],
        paper_max_open_positions=10,
        max_open_positions=1,
        market_open_active_refresh_max_symbols=25,
        morning_active_universe_max_live_checks=650,
        dhan_max_calls_per_minute=45,
    )

    out = au.build_active_universe(cfg)

    assert seen["mode"] == "active_universe"
    assert seen["count"] == 25
    assert out["live_symbols_checked_count"] == 25
    assert out["morning_live_scan_count_planned"] == 25
    assert out["full_scan_used"] is False
    assert out["full_scan_allowed"] is False
    assert out["avoided_full_scan_count"] == 3500 - 25


def test_active_universe_uses_remaining_budget_instead_of_blocking_all(monkeypatch, tmp_path):
    from app import storage
    import app.adaptive_universe as au

    monkeypatch.setattr(storage, "DATA", tmp_path)
    monkeypatch.setattr(au, "_master_liquid_symbols", lambda cfg=None, limit=650: _symbols(74))
    monkeypatch.setattr(au, "calendar_status", lambda _segment: {"market_open": True, "calendar_status": "MARKET_OPEN"})
    monkeypatch.setattr(
        au,
        "can_check_symbols",
        lambda count, phase, cfg=None: {
            "allowed": count <= 50,
            "phase_remaining": 50,
            "api_budget_status": "AVAILABLE",
            "reason": None if count <= 50 else "LIVE_SYMBOL_CHECK_BUDGET_EXHAUSTED",
        },
    )
    recorded = {}
    monkeypatch.setattr(au, "record_checks", lambda count, phase, cfg=None: recorded.setdefault("count", count) or {"api_budget_status": "AVAILABLE"})
    monkeypatch.setattr(au, "warmup_market_data", lambda symbols, cfg, max_symbols=None, dry_run=False, force=False, mode="core_only": {"status": "NO_DATA", "symbols_fetch_attempted_count": len(symbols)})
    cfg = SimpleNamespace(
        trading_mode="PAPER",
        allow_live_trading=False,
        dhan_live_order_enabled=False,
        symbols=["RELIANCE", "INFY"],
        paper_max_open_positions=10,
        max_open_positions=1,
        market_open_active_refresh_max_symbols=74,
        morning_active_universe_max_live_checks=74,
        dhan_max_calls_per_minute=45,
    )

    out = au.build_active_universe(cfg)

    assert out["active_universe_count"] == 74
    assert out["morning_live_scan_count_planned"] == 50
    assert out["live_symbols_checked_count"] == 50
    assert recorded["count"] == 50
    assert out["validation_breakdown"].get("budget_blocked") != 74
    assert out["full_scan_used"] is False
    assert out["full_scan_allowed"] is False


def test_active_universe_does_not_debit_budget_when_warmup_attempts_zero(monkeypatch, tmp_path):
    from app import storage
    import app.adaptive_universe as au

    monkeypatch.setattr(storage, "DATA", tmp_path)
    monkeypatch.setattr(au, "_master_liquid_symbols", lambda cfg=None, limit=650: _symbols(40))
    monkeypatch.setattr(au, "calendar_status", lambda _segment: {"market_open": True, "calendar_status": "MARKET_OPEN"})
    monkeypatch.setattr(
        au,
        "can_check_symbols",
        lambda count, phase, cfg=None: {
            "allowed": True,
            "phase_remaining": 40,
            "api_budget_status": "AVAILABLE",
            "reason": None,
        },
    )
    recorded = {}
    monkeypatch.setattr(au, "record_checks", lambda count, phase, cfg=None: recorded.setdefault("count", count) or {"api_budget_status": "AVAILABLE"})
    monkeypatch.setattr(
        au,
        "warmup_market_data",
        lambda symbols, cfg, max_symbols=None, dry_run=False, force=False, mode="core_only": {
            "status": "PROVIDER_ERROR",
            "symbols_fetch_attempted_count": 0,
        },
    )
    cfg = SimpleNamespace(
        trading_mode="PAPER",
        allow_live_trading=False,
        dhan_live_order_enabled=False,
        symbols=["RELIANCE", "INFY"],
        paper_max_open_positions=10,
        max_open_positions=1,
        market_open_active_refresh_max_symbols=40,
        morning_active_universe_max_live_checks=40,
        dhan_max_calls_per_minute=45,
    )

    out = au.build_active_universe(cfg)

    assert out["live_symbols_checked_count"] == 0
    assert recorded == {}
    assert out["validation_breakdown"]["warmup_status"] == "PROVIDER_ERROR"


def test_opportunity_injection_adds_watchlist_only(monkeypatch, tmp_path):
    from app import storage
    import app.opportunity_injection as oi
    from app.opportunity_injection import run_injection_once
    from datetime import datetime
    from zoneinfo import ZoneInfo

    monkeypatch.setattr(storage, "DATA", tmp_path)
    monkeypatch.setattr(oi, "_now", lambda: datetime(2026, 6, 5, 10, 0, tzinfo=ZoneInfo("Asia/Kolkata")))
    storage.write_json("active_universe_today.json", {"symbols": _symbols(20)})
    out = run_injection_once(_cfg(), paper=True)

    assert out["status"] == "WATCHLIST_INJECTION_POOL"
    assert out["injection_pool_count"] <= 50
    assert all(row["tradable"] is False for row in out["pool"])


def test_api_budget_exhausted_triggers_cooldown(monkeypatch, tmp_path):
    from app import storage
    from app.api_budget_governor import can_check_symbols, record_checks

    monkeypatch.setattr(storage, "DATA", tmp_path)
    cfg = SimpleNamespace(dhan_max_calls_per_minute=1, provider_retry_backoff_seconds=60)
    record_checks(1, phase="MORNING_ACTIVE", cfg=cfg)
    out = can_check_symbols(1, phase="MORNING_ACTIVE", cfg=cfg)

    assert out["allowed"] is False
    assert out["reason"] == "DHAN_MAX_CALLS_PER_MINUTE_EXHAUSTED"


def test_event_source_unavailable_does_not_block(monkeypatch, tmp_path):
    from app import storage
    from app.event_sources import collect_event_symbols

    monkeypatch.setattr(storage, "DATA", tmp_path)
    out = collect_event_symbols("2026-06-05")

    assert out["status"] == "EVENT_SOURCE_UNAVAILABLE"
    assert out["symbols"] == []


def test_event_symbols_added_only_to_injection_pool(monkeypatch, tmp_path):
    from app import storage
    import app.opportunity_injection as oi
    from app.opportunity_injection import run_injection_once
    from datetime import datetime
    from zoneinfo import ZoneInfo

    monkeypatch.setattr(storage, "DATA", tmp_path)
    monkeypatch.setattr(oi, "_now", lambda: datetime(2026, 6, 5, 10, 0, tzinfo=ZoneInfo("Asia/Kolkata")))
    storage.write_json("news_watchlist.json", [{"symbol": "RELIANCE", "event_type": "RESULT", "date": "2026-06-05"}])
    out = run_injection_once(_cfg(), paper=True)

    assert "RELIANCE" in out["symbols"]
    assert all(row["tradable"] is False for row in out["pool"])


def test_malformed_event_file_is_ignored_and_quarantined(monkeypatch, tmp_path):
    from app import storage
    from app.event_sources import collect_event_symbols

    monkeypatch.setattr(storage, "DATA", tmp_path)
    storage.ensure()
    (tmp_path / "news_watchlist.json").write_text("{bad json")
    out = collect_event_symbols("2026-06-05")

    assert out["symbols"] == []
    assert out["status"] == "EVENT_SOURCE_UNAVAILABLE"


def test_event_symbol_outside_validated_lock_cannot_trade(monkeypatch, tmp_path):
    from app import storage
    from app.adaptive_universe import create_progressive_lock
    from app.risk_engine import validate

    monkeypatch.setattr(storage, "DATA", tmp_path)
    create_progressive_lock([{"symbol": f"LOCK{i}", "fresh_ltp": True, "fresh_candle": True, "current_day_validated": True} for i in range(10)], paper=True)
    candidate = {"symbol": "RELIANCE", "direction": "BUY", "entry_price": 100, "stop_loss": 99, "target": 103, "confidence": 80, "rr": 3}
    out = validate(candidate, {"market_open": True}, _cfg())

    assert out["approved"] is False
    assert out["reason"] == "FINAL30_EXACT_CARDINALITY_REQUIRED"


def test_concentration_guard_caps_partial_under_15(monkeypatch, tmp_path):
    from app import storage
    from app.adaptive_universe import create_progressive_lock
    from app.risk_engine import max_open_positions_for_mode, validate

    monkeypatch.setattr(storage, "DATA", tmp_path)
    create_progressive_lock([{"symbol": s, "fresh_ltp": True, "fresh_candle": True, "current_day_validated": True} for s in _symbols(12)], paper=True)

    assert max_open_positions_for_mode(_cfg()) == 10
    out = validate(
        {
            "symbol": _symbols(12)[0],
            "direction": "BUY",
            "entry_price": 100,
            "stop_loss": 99,
            "target": 103,
            "confidence": 80,
            "rr": 3,
        },
        {"market_open": True},
        _cfg(),
    )
    assert out["approved"] is False
    assert out["reason"] == "FINAL30_EXACT_CARDINALITY_REQUIRED"


def test_attach_pulse_scores_merges_by_symbol():
    from app.adaptive_universe import _attach_pulse_scores
    validated = [
        {"symbol": "A", "fresh_ltp": True, "ltp": 100.0},
        {"symbol": "B", "fresh_ltp": True, "ltp": 50.0},
    ]
    pulse = [
        {"symbol": "A", "pulse_score": 85.0, "evidence": ["strong"], "warnings": []},
        {"symbol": "B", "pulse_score": 45.0, "evidence": ["weak"], "warnings": ["NO_DATA"]},
    ]
    result = _attach_pulse_scores(validated, pulse)
    assert len(result) == 2
    assert result[0]["pulse_score"] == 85.0
    assert result[0]["pulse_evidence"] == ["strong"]
    assert result[1]["pulse_score"] == 45.0
    assert result[1]["pulse_warnings"] == ["NO_DATA"]


def test_attach_pulse_scores_missing_pulse_does_not_remove_row():
    from app.adaptive_universe import _attach_pulse_scores
    validated = [
        {"symbol": "A", "fresh_ltp": True, "ltp": 100.0},
        {"symbol": "B", "fresh_ltp": True, "ltp": 50.0},
    ]
    pulse = [
        {"symbol": "A", "pulse_score": 85.0, "evidence": ["strong"], "warnings": []},
    ]
    result = _attach_pulse_scores(validated, pulse)
    assert len(result) == 2
    assert result[1]["symbol"] == "B"
    assert result[1].get("pulse_score") is None


def test_rank_validated_active_universe_sorts_by_composite():
    from app.adaptive_universe import _rank_validated_active_universe
    rows = [
        {"symbol": "LOW", "pulse_score": 30.0, "ltp": 100.0},
        {"symbol": "HIGH", "pulse_score": 90.0, "ltp": 200.0},
        {"symbol": "MED", "pulse_score": 60.0, "ltp": 150.0},
    ]
    ranked = _rank_validated_active_universe(rows)
    assert len(ranked) == 3
    scores = [r["composite_score"] for r in ranked]
    assert scores == sorted(scores, reverse=True)
    assert ranked[0]["symbol"] == "HIGH"
    assert ranked[2]["symbol"] == "LOW"


def test_rank_validated_active_universe_high_pulse_moves_up():
    from app.adaptive_universe import _rank_validated_active_universe
    rows = [
        {"symbol": "STALE", "pulse_score": 10.0, "ltp": 500.0},
        {"symbol": "MOVING", "pulse_score": 80.0, "ltp": 100.0},
    ]
    ranked = _rank_validated_active_universe(rows)
    assert ranked[0]["symbol"] == "MOVING"
    assert ranked[0]["composite_score"] > ranked[1]["composite_score"]


def test_rank_validated_active_universe_missing_pulse_still_eligible():
    from app.adaptive_universe import _rank_validated_active_universe
    rows = [
        {"symbol": "A", "pulse_score": 80.0, "ltp": 100.0},
        {"symbol": "B", "ltp": 200.0},
        {"symbol": "C", "pulse_score": 60.0, "ltp": 150.0},
    ]
    ranked = _rank_validated_active_universe(rows)
    assert len(ranked) == 3
    symbols = [r["symbol"] for r in ranked]
    assert "B" in symbols  # B still eligible


def test_rank_validated_active_universe_no_mutation():
    from copy import deepcopy
    from app.adaptive_universe import _rank_validated_active_universe
    rows = [
        {"symbol": "A", "pulse_score": 30.0, "ltp": 100.0},
        {"symbol": "B", "pulse_score": 90.0, "ltp": 200.0},
    ]
    orig = deepcopy(rows)
    _rank_validated_active_universe(rows)
    assert rows == orig


def test_no_live_flags_changed(monkeypatch, tmp_path):
    from app import storage
    from app.adaptive_universe import create_progressive_lock

    monkeypatch.setattr(storage, "DATA", tmp_path)
    lock = create_progressive_lock([{"symbol": s, "fresh_ltp": True, "fresh_candle": True, "current_day_validated": True} for s in _symbols(10)], paper=True)

    safety = lock["paper_only_safety"]
    assert safety["LIVE_NOT_ALLOWED"] is True
    assert safety["live_order_enabled"] is False
    assert safety["allow_live_trading"] is False
    assert safety["real_broker_order_path_called"] is False
    assert safety["credentials_printed"] is False
