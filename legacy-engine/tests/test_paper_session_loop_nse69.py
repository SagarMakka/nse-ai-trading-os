from __future__ import annotations
from datetime import datetime, timedelta, timezone

import argparse
import json
import os
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from app import storage
import app.universe_discovery as discovery


def _args(**overrides):
    base = {
        "paper": True,
        "interval_seconds": 1,
        "cycles": 2,
        "dry_run": True,
        "stop": False,
    }
    base.update(overrides)
    return argparse.Namespace(**base)


def test_dry_run_routes_state_to_explicit_external_root(monkeypatch, tmp_path, production_data_hash):
    import scripts.paper_session_loop as loop

    simulation_root = tmp_path / "paper-session-dry-run"
    before = production_data_hash()

    def fake_run(_args):
        storage.write_json("paper-session-dry-run-proof.json", {"dry_run": True})
        return 0

    monkeypatch.setattr(loop, "_run_loop", fake_run)

    assert loop.run_loop(
        _args(dry_run=True, state_root=str(simulation_root))
    ) == 0
    assert (simulation_root / "paper-session-dry-run-proof.json").is_file()
    assert production_data_hash() == before


def test_paper_session_state_root_requires_dry_run(monkeypatch, tmp_path):
    import scripts.paper_session_loop as loop

    monkeypatch.setattr(
        loop,
        "run_loop",
        lambda _args: (_ for _ in ()).throw(AssertionError("loop must not run")),
    )

    with pytest.raises(SystemExit) as exc:
        loop.main([
            "--paper",
            "--state-root",
            str(tmp_path / "unused"),
        ])

    assert exc.value.code == 2


def _cfg(**overrides):
    base = {
        "trading_mode": "PAPER",
        "allow_live_trading": False,
        "dhan_live_order_enabled": False,
        "paper_max_open_positions": 10,
        "paper_max_trades_per_day": 10,
        "dhan_exchange_segment": "NSE_EQ",
        "dhan_product_type": "INTRADAY",
    }
    base.update(overrides)
    return SimpleNamespace(**base)


def _freeze_market_clock(monkeypatch, observed: datetime) -> None:
    class FrozenDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return observed.astimezone(tz) if tz is not None else observed.replace(tzinfo=None)

    import app.market_data_router as router
    import app.position_manager as position_manager
    import app.position_transition_owner as transition_owner
    import app.provider_data_contract as provider_contract
    import app.symbol_ltp_freshness as ltp_freshness

    for module in (
        router,
        position_manager,
        transition_owner,
        provider_contract,
        ltp_freshness,
    ):
        monkeypatch.setattr(module, "datetime", FrozenDateTime)


def _patch_typed_eod_quote_router(
    monkeypatch,
    observed: datetime,
    *,
    symbol: str = "INFY",
    price: float = 101.0,
) -> None:
    received = observed.astimezone(timezone.utc)
    event = received - timedelta(seconds=1)
    exit_quote = {
        "symbol": symbol,
        "price": price,
        "evidence_type": "LTP",
        "disagreement_status": "CONSENSUS_OK",
        "source": "OFFLINE_FIXTURE",
        "event_timestamp": event.isoformat(),
        "received_timestamp": received.isoformat(),
        "event_timestamp_source": "OFFLINE_FIXTURE_EVENT_TIME",
        "event_timestamp_ambiguous": False,
        "evidence_id": f"eod-fixture:{symbol}:{event.isoformat()}",
        "freshness": True,
        "use_allowed_for_normal_exit": True,
    }
    report = SimpleNamespace(
        symbols=[SimpleNamespace(symbol=symbol, exit_quote=exit_quote)]
    )
    router = SimpleNamespace(build_report=lambda *_args, **_kwargs: report)
    monkeypatch.setattr(
        "app.market_data_router.create_default_market_data_router",
        lambda *_args, **_kwargs: router,
    )


def _setup_tmp(monkeypatch, tmp_path):
    import scripts.paper_session_loop as loop

    monkeypatch.setattr(storage, "DATA", tmp_path)
    storage.ensure()
    for name in (
        "ACTIVE_POSITION_TICK_FEED_ENABLED",
        "ACTIVE_POSITION_DHAN_WS_ENABLED",
        "DHAN_LIVE_TICK_FEED_ENABLED",
        "ZERODHA_MARKET_DATA_ENABLED",
    ):
        monkeypatch.delenv(name, raising=False)
    try:
        from app import position_monitor as pm

        pm._reset_dhan_ws_bridge()
    except Exception:
        pass
    monkeypatch.setattr(loop, "LOCK_FILE", tmp_path / "paper_session.lock")
    monkeypatch.setattr(loop, "STOP_FILE", tmp_path / "paper_session_stop.json")
    monkeypatch.setattr(loop, "HEARTBEAT_FILE", tmp_path / "paper_session_cycles.jsonl")
    monkeypatch.setattr(loop, "time", SimpleNamespace(time=loop.time.time, sleep=lambda _seconds: None, monotonic=loop.time.monotonic))
    monkeypatch.setattr(loop, "start_background_monitor", lambda *args, **kwargs: None)
    monkeypatch.setattr(loop, "stop_background_monitor", lambda *args, **kwargs: None)
    return loop


def _patch_open_safe(monkeypatch, loop, cfg=None):
    monkeypatch.setattr(loop, "load_config", lambda: cfg or _cfg())
    today = datetime.now(ZoneInfo("Asia/Kolkata")).date().isoformat()
    monkeypatch.setattr(loop, "_ist_now", lambda: datetime.fromisoformat(f"{today}T10:00:00+05:30"))
    monkeypatch.setattr(loop, "calendar_status", lambda _segment="NSE_EQ": {"calendar_status": "MARKET_OPEN", "market_session_status": "MARKET_OPEN"})
    monkeypatch.setattr(loop, "should_skip_provider", lambda _cal: False)
    monkeypatch.setattr(loop, "data_status", lambda _cfg: {"provider_status": "OK", "data_ready_for_strategy": True, "cooldown_active": False})
    monkeypatch.setattr(loop, "market_context", lambda *_args, **_kwargs: {"freshness": {"provider_status": "OK"}})
    monkeypatch.setattr(loop, "paper_readiness", lambda: {"paper_readiness_status": "NO_VALID_SETUP_BUT_SYSTEM_READY"})
    monkeypatch.setattr(loop, "trade_blockers", lambda fast=True: {"status": "NO_VALID_SETUP_BUT_SYSTEM_READY"})
    monkeypatch.setattr(loop, "liquidity_diagnostics", lambda: {"status": "OK"})
    monkeypatch.setattr(loop, "strategy_diagnostics", lambda: {"final_decision": "NO_TRADE"})
    monkeypatch.setattr(loop, "agents_pipeline_diagnostics", lambda: {"final_agent_consensus": "NO_TRADE"})
    monkeypatch.setattr(loop, "session_start", lambda: {"session_start_status": "OK", "active": True})
    monkeypatch.setattr(loop, "session_stop", lambda: {"session_stop_status": "OK"})
    monkeypatch.setattr(loop, "_update_positions_from_cache", lambda: {"closed_positions": [], "open_positions": [], "prices_used": 0})
    monkeypatch.setattr(
        loop,
        "_maintain_final30_trade_data",
        lambda _cfg, dry_run=False: {"status": "FINAL30_TRADE_DATA_READY", "blocker": None, "preflight": {}, "hydration_run": None},
    )
    symbols = [f"LOCK{i:02d}" for i in range(30)]
    storage.write_json(
        "final_30_today.json",
        {
            "date": discovery._today(),
            "generated_at": "2026-06-04T03:45:00+00:00",
            "locked_at": "2026-06-04T03:45:00+00:00",
            "source": discovery.FULL_SOURCE,
            "final_30_source": discovery.FULL_SOURCE,
            "discovery_complete": True,
            "total_universe_count": 35,
            "symbols_scanned": 35,
            "final_30_count": 30,
            "final_30_symbols": symbols,
            "symbols": symbols,
            "candidates": [{"symbol": symbol, "ltp": 100 + idx} for idx, symbol in enumerate(symbols)],
            "health": "HEALTHY",
            "status": "LOCKED",
            "final_30_lock_status": "LOCKED",
            "final_30_health": "HEALTHY",
            "runtime_scan_symbols_count": 30,
        },
    )


def _write_protectable_candidate_market_data(symbol: str = "RELIANCE") -> dict:
    now_dt = datetime.now(timezone.utc)
    now = now_dt.isoformat()
    event = (now_dt - timedelta(seconds=1)).isoformat()
    latest_completed = now_dt - timedelta(minutes=1)
    storage.write_json(
        "dhan_ltp_cache.json",
        {
            "timestamp": now,
            "source": "DHAN_QUOTE",
            "price_timestamps": {symbol: event},
            "price_received_timestamps": {symbol: now},
            "price_timestamp_sources": {symbol: "DHAN_LAST_TRADE_TIME"},
            "price_timestamp_ambiguous": {symbol: False},
            "prices": {symbol: 100.0},
        },
    )
    storage.write_json(
        "dhan_candle_cache.json",
        {
            symbol: {
                "fetched_at": now,
                "interval": "1minute",
                "candles": [
                    {
                        "timestamp": (latest_completed - timedelta(minutes=idx)).isoformat(),
                        "interval": "1minute",
                        "open": 100,
                        "high": 101,
                        "low": 99,
                        "close": 100 + idx,
                    }
                    for idx in range(5)
                ],
            }
        },
    )
    return {
        "final_decision": "NO_TRADE",
        "candidate_id": "CAND-1",
        "symbol": symbol,
        "stop_loss": 99.0,
        "target": 103.0,
    }


def test_final30_maintenance_refreshes_verified_snapshot_after_repair(monkeypatch, tmp_path):
    loop = _setup_tmp(monkeypatch, tmp_path)
    cfg = _cfg()
    preflights = iter([
        {
            "final_30_lock_status": "LOCKED",
            "final_30_count": 30,
            "final30_trade_data_status": "FINAL30_NOT_TRADE_READY",
            "exact_blocker": "NO_DATA_READY_CANDIDATES",
        },
        {
            "final_30_lock_status": "LOCKED",
            "final_30_count": 30,
            "final30_trade_data_status": "FINAL30_TRADE_DATA_READY",
            "exact_blocker": None,
        },
    ])
    marker = {
        "verified_final30_snapshot": {"snapshot_status": "SNAPSHOT_TRADE_DATA_READY"},
        "runtime_integration": {"final_status": "READY_FOR_PAPER_RUNTIME"},
    }
    monkeypatch.setattr("app.final30_hydration.final30_trade_data_preflight", lambda *args, **kwargs: next(preflights))
    monkeypatch.setattr(
        "app.final30_hydration.hydrate_or_replace_final30",
        lambda _cfg, no_heal=False: {
            "status": "FINAL30_TRADE_DATA_READY",
            "action": "FINAL30_BOUNDED_LTP_REFRESH",
            "full_scan_used": False,
        },
    )
    monkeypatch.setattr(loop, "_post_final30_repair_readiness", lambda: marker)

    out = loop._maintain_final30_trade_data(cfg, dry_run=False)

    assert out["status"] == "FINAL30_TRADE_DATA_READY"
    assert out["hydration_run"]["action"] == "FINAL30_BOUNDED_LTP_REFRESH"
    assert out["post_repair_readiness"] == marker


def test_final30_block_keeps_position_monitoring_and_typed_quote_evidence(monkeypatch, tmp_path):
    loop = _setup_tmp(monkeypatch, tmp_path)
    _patch_open_safe(monkeypatch, loop)
    monkeypatch.setattr(
        loop,
        "_maintain_final30_trade_data",
        lambda _cfg, dry_run=False: {
            "status": "FINAL30_NOT_TRADE_READY",
            "blocker": "FINAL30_NOT_TRADE_READY",
            "preflight": {
                "final30_trade_data_status": "FINAL30_NOT_TRADE_READY",
                "trade_data_ready_count": 0,
                "min_trade_ready_final30": 20,
            },
        },
    )
    monkeypatch.setattr(
        loop,
        "_update_positions_from_cache",
        lambda: {
            "closed_positions": [],
            "open_positions": [],
            "prices_used": 1,
            "typed_exit_quotes_used": 1,
            "exit_quote_sources": ["zerodha"],
            "exit_quote_provider_roles": ["BACKUP"],
            "zerodha_fallback_exit_quote_used": True,
        },
    )

    assert loop.run_loop(_args(cycles=1, dry_run=False)) == 0
    row = json.loads((tmp_path / "paper_session_cycles.jsonl").read_text().splitlines()[-1])
    assert row["no_trade_reason"] == "FINAL30_NOT_TRADE_READY"
    assert row["new_entries_blocked"] is True
    assert row["typed_exit_quotes_used"] == 1
    assert row["exit_quote_sources"] == ["zerodha"]
    assert row["zerodha_fallback_exit_quote_used"] is True
    assert row.get("runtime_exception_type") is None


def test_position_update_evidence_distinguishes_natural_from_forced_exits():
    import scripts.paper_session_loop as loop

    evidence = loop._position_update_evidence({
        "closed_positions": [
            {"exit_reason": "TARGET"},
            {"exit_reason": "STOP_LOSS_GAP"},
            {"exit_reason": "EOD_FORCE_CLOSE"},
        ],
        "typed_exit_quotes_used": 2,
    })

    assert evidence["natural_paper_exit_observed"] is True
    assert evidence["natural_exit_reasons"] == ["STOP_LOSS_GAP", "TARGET"]


def test_final_report_never_defaults_missing_closed_position_pnl_to_zero(monkeypatch):
    import scripts.paper_session_loop as loop

    monkeypatch.setattr(
        loop,
        "_closed_positions",
        lambda: [{"position_id": "P-1", "status": "CLOSED", "pnl": None}],
    )
    monkeypatch.setattr(loop, "_open_positions", lambda: [])
    monkeypatch.setattr(loop, "load_config", lambda: _cfg())

    report = loop._final_report(
        {"cycles_run": 1, "paper_orders_placed": 1, "paper_exits": 1},
        "PAPER_SESSION_STOPPED_OPERATOR",
        [],
    )

    assert report["realized_paper_pnl"] is None
    assert report["realized_paper_pnl_complete"] is False
    assert report["closed_positions_missing_pnl_count"] == 1
    assert "CLOSED_POSITION_PNL_EVIDENCE_INCOMPLETE" in report["errors"]


def test_continuous_loop_runs_multiple_no_setup_cycles(monkeypatch, tmp_path, capsys):
    loop = _setup_tmp(monkeypatch, tmp_path)
    _patch_open_safe(monkeypatch, loop)
    calls = {"cycle": 0}

    def _cycle():
        calls["cycle"] += 1
        return {"final_decision": "NO_TRADE", "no_trade_reason": "NO_STRATEGY_SETUP", "candidate_id": None}

    monkeypatch.setattr(loop, "cycle_run", _cycle)
    rc = loop.run_loop(_args(cycles=3, dry_run=False))
    out = capsys.readouterr().out
    assert rc == 0
    assert calls["cycle"] == 3
    assert out.count("PAPER_SESSION_NO_VALID_SETUP") >= 3
    assert "NO_STRATEGY_SETUP" in out


def test_no_valid_setup_continues_scanning(monkeypatch, tmp_path):
    loop = _setup_tmp(monkeypatch, tmp_path)
    _patch_open_safe(monkeypatch, loop)
    calls = {"cycle": 0}
    monkeypatch.setattr(loop, "cycle_run", lambda: calls.__setitem__("cycle", calls["cycle"] + 1) or {"final_decision": "NO_TRADE", "candidate_id": None})
    assert loop.run_loop(_args(cycles=2, dry_run=False)) == 0
    assert calls["cycle"] == 2


def test_insufficient_discovery_blocks_new_orders_but_monitors_open_position(monkeypatch, tmp_path):
    loop = _setup_tmp(monkeypatch, tmp_path)
    _patch_open_safe(monkeypatch, loop)
    (tmp_path / "final_30_today.json").unlink(missing_ok=True)
    storage.write_json(
        "positions.json",
        [
            {
                "status": "OPEN",
                "mode": "PAPER",
                "symbol": "INFY",
                "direction": "SELL",
                "entry_price": 100.0,
                "stop_loss": 101.0,
                "target": 98.0,
                "quantity": 1,
            }
        ],
    )
    calls = {"cycle": 0}
    monkeypatch.setattr(loop, "cycle_run", lambda: calls.__setitem__("cycle", calls["cycle"] + 1) or {"final_decision": "NO_TRADE", "candidate_id": "CAND-1"})
    assert loop.run_loop(_args(cycles=1, dry_run=False)) == 0
    row = __import__("json").loads((tmp_path / "paper_session_cycles.jsonl").read_text().splitlines()[-1])
    assert calls["cycle"] == 0
    assert row["status"] == "PAPER_SESSION_MONITORING_POSITION"
    assert row["no_trade_reason"] == "INSUFFICIENT_MORNING_DISCOVERY_BLOCK_NEW_ORDERS"
    assert row["paper_order_id"] is None


def test_missing_final30_lock_blocks_new_orders_without_runtime_discovery(monkeypatch, tmp_path):
    loop = _setup_tmp(monkeypatch, tmp_path)
    _patch_open_safe(monkeypatch, loop)
    (tmp_path / "final_30_today.json").unlink(missing_ok=True)
    calls = {"cycle": 0, "runtime_discovery": 0}
    monkeypatch.setattr(loop, "cycle_run", lambda: calls.__setitem__("cycle", calls["cycle"] + 1) or {"final_decision": "NO_TRADE", "candidate_id": "CAND-1"})

    assert loop.run_loop(_args(cycles=1, dry_run=False)) == 0
    row = __import__("json").loads((tmp_path / "paper_session_cycles.jsonl").read_text().splitlines()[-1])
    assert calls["cycle"] == 0
    assert row["no_trade_reason"] == "INSUFFICIENT_MORNING_DISCOVERY_BLOCK_NEW_ORDERS"
    assert row["final_30_lock_status"] == "MISSING"
    assert row["full_universe_discovery_ran_this_cycle"] is False
    assert row["runtime_scan_symbols_count"] == 0
    assert row["paper_order_id"] is None


def test_session_cycle_summary_overlays_final30_provider_ready_counts(monkeypatch, tmp_path):
    loop = _setup_tmp(monkeypatch, tmp_path)
    cfg = _cfg()
    monkeypatch.setattr(loop, "latest_scan", lambda: {"stale_ltp_count": 113, "top_rejection_reasons": {"STALE_LTP": 113}})
    monkeypatch.setattr(loop, "adaptive_status", lambda: {})
    monkeypatch.setattr(
        loop,
        "final_30_lock_status",
        lambda: {"final_30_lock_status": "LOCKED", "final_30_health": "HEALTHY", "final_30_count": 30, "final_30_symbols": [f"F30{i:02d}" for i in range(30)], "runtime_scan_symbols_count": 30},
    )
    monkeypatch.setattr(
        loop,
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

    row = loop._summarize_cycle(
        19,
        "PAPER_SESSION_NO_VALID_SETUP",
        {"paper_readiness_status": "NO_VALID_SETUP_BUT_SYSTEM_READY"},
        {"final_decision": "NO_TRADE"},
        {},
        {"final_decision": "NO_TRADE"},
        {},
        None,
        {"provider_status": "OK"},
        True,
        0,
        cfg,
        final30_maintenance={
            "status": "FINAL30_TRADE_DATA_READY",
            "postflight": {
                "final30_trade_data_status": "FINAL30_TRADE_DATA_READY",
                "trade_data_ready_count": 30,
                "min_trade_ready_final30": 20,
            },
        },
    )

    assert row["current_live_fresh_ltp_count"] == 30
    assert row["fresh_candle_count"] == 30
    assert row["missing_ltp_count"] == 0
    assert row["stale_ltp_count"] == 0
    assert row["broad_universe_stale_ltp_count"] == 113
    assert row["provider_status_context"] == "FINAL30_CURRENT_PROVIDER_READY"
    assert row["scanner_top_rejection_reasons"] == {"BROAD_UNIVERSE_STALE_LTP_NON_BLOCKING": 113}
    assert row["provider_readiness_state"] == "CORE_DATA_READY"
    assert row["final30_trade_data_status"] == "FINAL30_TRADE_DATA_READY"
    assert row["trade_data_ready_count"] == 30
    assert row["min_trade_ready_final30"] == 20


def test_session_loop_writers_persist_finalized_final30_ready_status(monkeypatch, tmp_path):
    loop = _setup_tmp(monkeypatch, tmp_path)
    provider_ready = {
        "provider_status": "OK",
        "provider_readiness_state": "CORE_DATA_READY",
        "fresh_ltp_count": 30,
        "missing_ltp_count": 0,
        "stale_ltp_count": 0,
        "fresh_candle_count": 30,
    }
    monkeypatch.setattr(loop, "load_config", lambda: _cfg())
    monkeypatch.setattr(loop, "provider_readiness_state", lambda _cfg: provider_ready)
    stale_row = {
        "type": "paper_session_cycle",
        "cycle": 3,
        "status": "PAPER_SESSION_NO_VALID_SETUP",
        "provider_status": "OK",
        "provider_readiness_state": "CORE_DATA_READY",
        "final_30_lock_status": "LOCKED",
        "final_30_health": "HEALTHY",
        "final_30_count": 30,
        "current_live_fresh_ltp_count": "-",
        "fresh_candle_count": "-",
        "missing_ltp_count": 0,
        "stale_ltp_count": 113,
        "broad_universe_stale_ltp_count": "-",
        "provider_status_context": "MARKET_OPEN_TRADING",
        "scanner_top_rejection_reasons": {"STALE_LTP": 113},
    }

    loop.append_heartbeat(dict(stale_row))
    loop.write_state(status="PAPER_SESSION_NO_VALID_SETUP", cycle=3, last_cycle=dict(stale_row))

    heartbeat = json.loads((tmp_path / "paper_session_cycles.jsonl").read_text().splitlines()[-1])
    state = storage.read_json("paper_session_state.json", {})
    state_row = state["last_cycle"]

    for row in (heartbeat, state_row):
        assert row["current_live_fresh_ltp_count"] == 30
        assert row["fresh_candle_count"] == 30
        assert row["missing_ltp_count"] == 0
        assert row["stale_ltp_count"] == 0
        assert row["broad_universe_stale_ltp_count"] == 113
        assert row["provider_status_context"] == "FINAL30_CURRENT_PROVIDER_READY"
        assert row["scanner_top_rejection_reasons"] == {"BROAD_UNIVERSE_STALE_LTP_NON_BLOCKING": 113}


def test_stop_loss_check_runs_before_new_candidate_scan(monkeypatch, tmp_path):
    loop = _setup_tmp(monkeypatch, tmp_path)
    _patch_open_safe(monkeypatch, loop)
    from app.position_manager import update_positions
    received = datetime.now(timezone.utc)
    event = received - timedelta(seconds=1)
    storage.write_json(
        "positions.json",
        [{"order_id": "SL-FIRST", "mode": "PAPER", "symbol": "INFY", "direction": "BUY", "entry_price": 100.0, "stop_loss": 99.0, "target": 103.0, "quantity": 10, "status": "OPEN", "opened_at": (event - timedelta(seconds=1)).isoformat()}],
    )
    storage.write_json(
        "dhan_ltp_cache.json",
        {
            "timestamp": received.isoformat(),
            "source": "DHAN_QUOTE",
            "prices": {"INFY": 98.5},
            "price_timestamps": {"INFY": event.isoformat()},
            "price_received_timestamps": {"INFY": received.isoformat()},
            "price_timestamp_sources": {"INFY": "DHAN_LAST_TRADE_TIME"},
            "price_timestamp_ambiguous": {"INFY": False},
        },
    )
    exit_quote = {
        "symbol": "INFY",
        "price": 98.5,
        "evidence_type": "LTP",
        "disagreement_status": "CONSENSUS_OK",
        "source": "DHAN_CACHE",
        "event_timestamp": event.isoformat(),
        "received_timestamp": received.isoformat(),
        "event_timestamp_source": "DHAN_LAST_TRADE_TIME",
        "event_timestamp_ambiguous": False,
        "evidence_id": f"fixture:INFY:{event.isoformat()}",
        "freshness": True,
        "use_allowed_for_normal_exit": True,
    }
    monkeypatch.setattr(
        loop,
        "_update_positions_from_cache",
        lambda: {
            **update_positions({"INFY": 98.5}, exit_quotes={"INFY": exit_quote}),
            "prices_used": 1,
        },
    )
    calls = {"cycle": 0}
    monkeypatch.setattr(loop, "cycle_run", lambda: calls.__setitem__("cycle", calls["cycle"] + 1) or {"final_decision": "NO_TRADE", "candidate_id": None})
    assert loop.run_loop(_args(cycles=1, dry_run=False)) == 0
    positions = storage.read_json("positions.json", [])
    assert positions[0]["status"] == "CLOSED"
    assert positions[0]["exit_reason"] == "STOP_LOSS_GAP"
    assert calls["cycle"] == 1


def test_position_before_force_exit_time_remains_open(monkeypatch, tmp_path):
    loop = _setup_tmp(monkeypatch, tmp_path)
    cfg = _cfg(nse_no_new_entries_after_ist="15:10", nse_force_exit_after_ist="15:20", eod_force_close_paper_positions=True)
    _patch_open_safe(monkeypatch, loop, cfg=cfg)
    today = datetime.now(ZoneInfo("Asia/Kolkata")).date().isoformat()
    monkeypatch.setattr(loop, "_ist_now", lambda: datetime.fromisoformat(f"{today}T15:00:00+05:30"))
    storage.write_json(
        "positions.json",
        [
            {
                "order_id": "EOD-BEFORE",
                "mode": "PAPER",
                "symbol": "INFY",
                "direction": "BUY",
                "entry_price": 100.0,
                "stop_loss": 99.0,
                "target": 103.0,
                "quantity": 1,
                "opened_at": f"{today}T09:30:00+05:30",
                "status": "OPEN",
            }
        ],
    )
    monkeypatch.setattr(loop, "cycle_run", lambda: {"final_decision": "NO_TRADE", "candidate_id": None})

    assert loop.run_loop(_args(cycles=1, dry_run=False)) == 0
    assert storage.read_json("positions.json", [])[0]["status"] == "OPEN"


def test_force_exit_window_closes_open_position_and_blocks_entries(monkeypatch, tmp_path):
    loop = _setup_tmp(monkeypatch, tmp_path)
    cfg = _cfg(nse_no_new_entries_after_ist="15:10", nse_force_exit_after_ist="15:20", eod_force_close_paper_positions=True)
    _patch_open_safe(monkeypatch, loop, cfg=cfg)
    today = datetime.now(ZoneInfo("Asia/Kolkata")).date().isoformat()
    simulated_now = datetime.fromisoformat(f"{today}T15:20:00+05:30")
    monkeypatch.setattr(loop, "_ist_now", lambda: simulated_now)
    _freeze_market_clock(monkeypatch, simulated_now)
    _patch_typed_eod_quote_router(monkeypatch, simulated_now)
    received = simulated_now.astimezone(timezone.utc)
    event = received - timedelta(seconds=1)
    storage.write_json(
        "dhan_ltp_cache.json",
        {
            "timestamp": received.isoformat(),
            "source": "DHAN_QUOTE",
            "prices": {"INFY": 101.0},
            "price_timestamps": {"INFY": event.isoformat()},
            "price_received_timestamps": {"INFY": received.isoformat()},
            "price_timestamp_sources": {"INFY": "DHAN_LAST_TRADE_TIME"},
            "price_timestamp_ambiguous": {"INFY": False},
        },
    )
    storage.write_json(
        "positions.json",
        [
            {
                "order_id": "EOD-FORCE",
                "mode": "PAPER",
                "symbol": "INFY",
                "direction": "BUY",
                "entry_price": 100.0,
                "stop_loss": 99.0,
                "target": 103.0,
                "quantity": 1,
                "opened_at": f"{today}T09:30:00+05:30",
                "status": "OPEN",
            }
        ],
    )
    calls = {"cycle": 0}
    monkeypatch.setattr(loop, "cycle_run", lambda: calls.__setitem__("cycle", calls["cycle"] + 1) or {"final_decision": "NO_TRADE", "candidate_id": None})

    assert loop.run_loop(_args(cycles=1, dry_run=False)) == 0
    row = json.loads((tmp_path / "paper_session_cycles.jsonl").read_text().splitlines()[-1])
    pos = storage.read_json("positions.json", [])[0]
    assert pos["status"] == "CLOSED"
    assert pos["exit_reason"] == "EOD_FORCE_CLOSE"
    assert row["no_trade_reason"] == "NO_NEW_ENTRIES_EOD_WINDOW"
    assert row["eod_force_close_status"] == "EOD_FORCE_CLOSE_DONE"
    assert row["eod_closed_positions_count"] == 1
    assert calls["cycle"] == 0


def test_recoverable_provider_and_candle_errors_continue_loop(monkeypatch, tmp_path, capsys):
    loop = _setup_tmp(monkeypatch, tmp_path)
    _patch_open_safe(monkeypatch, loop)
    calls = {"cycle": 0}
    monkeypatch.setattr(
        loop,
        "data_status",
        lambda _cfg: {
            "provider_status": "PROVIDER_ERROR",
            "provider_failure_reason": "DHAN_CANDLE_PROVIDER_ERROR",
            "data_ready_for_strategy": False,
            "cooldown_active": False,
            "ltp_count": 10,
            "candle_count": 0,
            "available_candle_count": 0,
            "required_candle_count": 3,
        },
    )
    monkeypatch.setattr(loop, "trade_blockers", lambda fast=True: {"status": "TECHNICAL_BLOCKER_RUNTIME", "provider_blockers": ["DHAN_CANDLE_PROVIDER_ERROR"], "strategy_blockers": ["NO_STRATEGY_SETUP"]})
    monkeypatch.setattr(loop, "cycle_run", lambda: calls.__setitem__("cycle", calls["cycle"] + 1) or {"final_decision": "NO_TRADE", "no_trade_reason": "NO_STRATEGY_SETUP", "candidate_id": None})

    rc = loop.run_loop(_args(cycles=2, dry_run=False))
    out = capsys.readouterr().out
    assert rc == 0
    assert calls["cycle"] == 2
    assert "DHAN_CANDLE_PROVIDER_ERROR" in out
    assert "PAPER_SESSION_NO_VALID_SETUP" in out


def test_cycle_heartbeat_jsonl_contains_required_fields(monkeypatch, tmp_path):
    loop = _setup_tmp(monkeypatch, tmp_path)
    _patch_open_safe(monkeypatch, loop)
    monkeypatch.setattr(
        loop,
        "data_status",
        lambda _cfg: {
            "provider_status": "OK",
            "data_ready_for_strategy": True,
            "cooldown_active": False,
            "ltp_count": 10,
            "candle_count": 4,
            "available_candle_count": 4,
            "required_candle_count": 3,
        },
    )
    monkeypatch.setattr(loop, "cycle_run", lambda: {"final_decision": "NO_TRADE", "no_trade_reason": "NO_STRATEGY_SETUP", "candidate_id": None})
    assert loop.run_loop(_args(cycles=1, dry_run=False)) == 0
    row = __import__("json").loads((tmp_path / "paper_session_cycles.jsonl").read_text().splitlines()[-1])
    for key in [
        "cycle",
        "timestamp",
        "status",
        "paper_readiness",
        "strategy_status",
        "agent_status",
        "no_trade_reason",
        "provider_status",
        "candle_count",
        "ltp_count",
        "historical_orders_count",
        "current_session_orders_placed",
        "current_cycle_order_placed",
        "orders_placed",
        "paper_trades_today",
        "paper_max_trades_per_day",
        "open_positions_count",
        "max_open_positions",
        "remaining_position_slots",
        "final_decision",
    ]:
        assert key in row


def test_historical_orders_are_not_reported_as_current_session_orders(monkeypatch, tmp_path):
    loop = _setup_tmp(monkeypatch, tmp_path)
    _patch_open_safe(monkeypatch, loop)
    storage.write_json(
        "orders.json",
        [
            {"order_id": "PAPER-OLD-1", "mode": "PAPER", "status": "CLOSED"},
            {"order_id": "PAPER-OLD-2", "mode": "PAPER", "status": "CLOSED"},
            {"order_id": "LIVE-IGNORED", "mode": "LIVE", "status": "CLOSED"},
        ],
    )
    monkeypatch.setattr(loop, "cycle_run", lambda: {"final_decision": "NO_TRADE", "no_trade_reason": "NO_STRATEGY_SETUP", "candidate_id": None})

    assert loop.run_loop(_args(cycles=1, dry_run=False)) == 0
    row = __import__("json").loads((tmp_path / "paper_session_cycles.jsonl").read_text().splitlines()[-1])
    assert row["historical_orders_count"] == 2
    assert row["current_session_orders_placed"] == 0
    assert row["current_cycle_order_placed"] is False
    assert row["orders_placed"] == 0
    assert row["paper_order_id"] is None


def test_no_setup_cycle_heartbeat_reports_strategy_diagnostics(monkeypatch, tmp_path):
    loop = _setup_tmp(monkeypatch, tmp_path)
    _patch_open_safe(monkeypatch, loop)
    monkeypatch.setattr(
        loop,
        "strategy_diagnostics",
        lambda: {
            "final_decision": "NO_TRADE",
            "diagnostic_reason": "CHANGE_PCT_BELOW_THRESHOLD: best=RELIANCE score=28.1 threshold=45.0",
            "rejection_summary": {"CHANGE_PCT_BELOW_THRESHOLD": 3},
            "best_rejected_candidate": {"symbol": "RELIANCE", "final_strategy_score": 28.1},
        },
    )
    monkeypatch.setattr(
        loop,
        "cycle_run",
        lambda: {
            "final_decision": "NO_TRADE",
            "no_trade_reason": "CHANGE_PCT_BELOW_THRESHOLD: best=RELIANCE score=28.1 threshold=45.0",
            "diagnostic_reason": "CHANGE_PCT_BELOW_THRESHOLD: best=RELIANCE score=28.1 threshold=45.0",
            "strategy_rejection_summary": {"CHANGE_PCT_BELOW_THRESHOLD": 3},
            "best_rejected_candidate": {"symbol": "RELIANCE", "final_strategy_score": 28.1},
            "candidate_id": None,
        },
    )
    assert loop.run_loop(_args(cycles=2, dry_run=False)) == 0
    rows = [__import__("json").loads(line) for line in (tmp_path / "paper_session_cycles.jsonl").read_text().splitlines()]
    assert len(rows) == 2
    assert rows[-1]["status"] == "PAPER_SESSION_NO_VALID_SETUP"
    assert rows[-1]["strategy_rejection_summary"] == {"CHANGE_PCT_BELOW_THRESHOLD": 3}
    assert rows[-1]["best_rejected_candidate"]["symbol"] == "RELIANCE"
    assert rows[-1]["best_rejected_candidate_symbol"] == "RELIANCE"
    assert rows[-1]["candidate_reached_proceed_stage"] is False


def test_confidence_below_threshold_diagnostics(monkeypatch, tmp_path):
    loop = _setup_tmp(monkeypatch, tmp_path)
    _patch_open_safe(monkeypatch, loop)
    monkeypatch.setattr(
        loop,
        "cycle_run",
        lambda: {
            "final_decision": "NO_TRADE",
            "no_trade_reason": "Confidence below threshold",
            "candidate_reached_proceed_stage": True,
            "confidence_score": 64,
            "required_confidence_threshold": 70,
            "score_components": {"symbol": "HDFCBANK", "confidence": 64, "final_strategy_score": 47.2},
            "risk_gate_reason": "Confidence below threshold",
            "candidate_id": None,
        },
    )

    assert loop.run_loop(_args(cycles=1, dry_run=False)) == 0
    row = __import__("json").loads((tmp_path / "paper_session_cycles.jsonl").read_text().splitlines()[-1])
    assert row["no_trade_reason"] == "Confidence below threshold"
    assert row["confidence_score"] == 64
    assert row["required_confidence_threshold"] == 70
    assert row["risk_gate_reason"] == "Confidence below threshold"
    assert row["candidate_reached_proceed_stage"] is True
    assert row["score_components"]["symbol"] == "HDFCBANK"


def test_no_strategy_candidate_diagnostics(monkeypatch, tmp_path):
    loop = _setup_tmp(monkeypatch, tmp_path)
    _patch_open_safe(monkeypatch, loop)
    monkeypatch.setattr(
        loop,
        "cycle_run",
        lambda: {
            "final_decision": "NO_TRADE",
            "no_trade_reason": "CHANGE_PCT_BELOW_THRESHOLD: best=RELIANCE score=28.1 threshold=45.0",
            "candidate_reached_proceed_stage": False,
            "best_rejected_candidate": {"symbol": "RELIANCE", "confidence": 48, "final_strategy_score": 28.1},
            "strategy_rejection_summary": {"CHANGE_PCT_BELOW_THRESHOLD": 1},
            "candidate_id": None,
        },
    )

    assert loop.run_loop(_args(cycles=1, dry_run=False)) == 0
    row = __import__("json").loads((tmp_path / "paper_session_cycles.jsonl").read_text().splitlines()[-1])
    assert row["best_rejected_candidate_symbol"] == "RELIANCE"
    assert row["confidence_score"] == 48
    assert row["rejection_summary"] == {"CHANGE_PCT_BELOW_THRESHOLD": 1}
    assert row["candidate_reached_proceed_stage"] is False


def test_strategy_proceed_but_risk_rejected_diagnostics(monkeypatch, tmp_path):
    loop = _setup_tmp(monkeypatch, tmp_path)
    _patch_open_safe(monkeypatch, loop)
    monkeypatch.setattr(
        loop,
        "strategy_diagnostics",
        lambda: {"final_decision": "PROCEED", "rejection_summary": {"WEAK_SCORE": 2}},
    )
    monkeypatch.setattr(
        loop,
        "cycle_run",
        lambda: {
            "final_decision": "NO_TRADE",
            "no_trade_reason": "Reward:risk below threshold",
            "candidate_reached_proceed_stage": True,
            "confidence_score": 74,
            "required_confidence_threshold": 70,
            "score_components": {"symbol": "SBIN", "planned_rr": 1.05, "confidence": 74},
            "risk_gate_reason": "Reward:risk below threshold",
            "candidate_id": None,
        },
    )

    assert loop.run_loop(_args(cycles=1, dry_run=False)) == 0
    row = __import__("json").loads((tmp_path / "paper_session_cycles.jsonl").read_text().splitlines()[-1])
    assert row["candidate_reached_proceed_stage"] is True
    assert row["risk_gate_reason"] == "Reward:risk below threshold"
    assert row["score_components"]["planned_rr"] == 1.05
    assert row["rejection_summary"] == {"WEAK_SCORE": 2}


def test_valid_candidate_creates_paper_order_only_after_operator_approval(monkeypatch, tmp_path):
    loop = _setup_tmp(monkeypatch, tmp_path)
    _patch_open_safe(monkeypatch, loop)
    import app.dhan_broker as dhan_broker

    live_calls = {"count": 0}
    paper_calls = {"count": 0}

    def _live_order(*_args, **_kwargs):
        live_calls["count"] += 1
        raise AssertionError("live broker path must not be called")

    def _paper_execute(candidate_id, *_args, **_kwargs):
        paper_calls["count"] += 1
        assert candidate_id == "CAND-1"
        return {"ok": True, "order": {"order_id": "PAPER-TEST"}}

    monkeypatch.setattr(dhan_broker, "place_order", _live_order)
    monkeypatch.setattr(loop, "cycle_run", lambda: _write_protectable_candidate_market_data())
    monkeypatch.setattr(loop, "approve_candidate_and_execute", _paper_execute)
    monkeypatch.setattr("builtins.input", lambda _prompt: "YES")
    rc = loop.run_loop(_args(cycles=1, dry_run=False))
    row = __import__("json").loads((tmp_path / "paper_session_cycles.jsonl").read_text().splitlines()[-1])
    assert rc == 0
    assert paper_calls["count"] == 1
    assert live_calls["count"] == 0
    assert row["paper_order_id"] == "PAPER-TEST"
    assert row["historical_orders_count"] == 0
    assert row["current_session_orders_placed"] == 1
    assert row["current_cycle_order_placed"] is True
    assert row["orders_placed"] == 1


def test_operator_approval_required_for_continuous_paper_execution(monkeypatch, tmp_path, capsys):
    loop = _setup_tmp(monkeypatch, tmp_path)
    _patch_open_safe(monkeypatch, loop)
    calls = {"execute": 0}
    monkeypatch.setattr(loop, "cycle_run", lambda: _write_protectable_candidate_market_data())
    monkeypatch.setattr(loop, "approve_candidate_and_execute", lambda *_args, **_kwargs: calls.__setitem__("execute", calls["execute"] + 1))
    monkeypatch.setattr("builtins.input", lambda _prompt: "NO")
    rc = loop.run_loop(_args(cycles=1, dry_run=False))
    out = capsys.readouterr().out
    assert rc == 0
    assert calls["execute"] == 0
    assert "PAPER_ORDER_READY" in out
    assert "PAPER_ORDER_BLOCKED_APPROVAL_POLICY" in out
    assert '"paper_auto_approval": "STOPPED"' in out
    assert "PAPER_AUTO_APPROVAL_BLOCKED" not in out


def test_date_scoped_paper_auto_approval_executes_without_prompt(monkeypatch, tmp_path):
    loop = _setup_tmp(monkeypatch, tmp_path)
    today = datetime.now(ZoneInfo("Asia/Kolkata")).date().isoformat()
    _patch_open_safe(monkeypatch, loop, cfg=_cfg(paper_auto_approval=True))
    calls = {"execute": 0, "prompt": 0}

    def _paper_execute(candidate_id, *_args, **_kwargs):
        calls["execute"] += 1
        return {"ok": True, "order": {"order_id": "PAPER-AUTO"}}

    storage.write_json(
        "war_room_paper_auto_approval.json",
        {
            "enabled": True,
            "status": "RUNNING",
            "date": today,
            "reason": "test",
            "session_id": "PS-TEST",
            "session_generation": 7,
        },
    )
    monkeypatch.setattr(loop, "cycle_run", lambda: _write_protectable_candidate_market_data())
    monkeypatch.setattr(loop, "approve_candidate_and_execute", _paper_execute)
    monkeypatch.setattr("builtins.input", lambda _prompt: calls.__setitem__("prompt", calls["prompt"] + 1) or "NO")

    rc = loop.run_loop(_args(cycles=1, dry_run=False))
    row = json.loads((tmp_path / "paper_session_cycles.jsonl").read_text().splitlines()[-1])

    assert rc == 0
    assert calls["prompt"] == 0
    assert calls["execute"] == 1
    assert row["status"] == "PAPER_SESSION_ORDER_PLACED"
    assert row["paper_auto_approval_policy"] == "AUTO_ENABLED_FOR_PAPER"


def test_live_flags_unsafe_stops_loop(monkeypatch, tmp_path, capsys):
    loop = _setup_tmp(monkeypatch, tmp_path)
    _patch_open_safe(monkeypatch, loop, cfg=_cfg(allow_live_trading=True))
    rc = loop.run_loop(_args(cycles=3, dry_run=False))
    out = capsys.readouterr().out
    assert rc == 1
    assert "PAPER_SESSION_STOPPED_SAFETY_BLOCKER" in out


def test_market_closed_stops_loop_and_does_not_call_dhan(monkeypatch, tmp_path, capsys):
    loop = _setup_tmp(monkeypatch, tmp_path)
    monkeypatch.setattr(loop, "load_config", lambda: _cfg())
    monkeypatch.setattr(loop, "session_start", lambda: {"session_start_status": "OK", "active": True})
    monkeypatch.setattr(loop, "session_stop", lambda: {"session_stop_status": "OK"})
    monkeypatch.setattr(loop, "calendar_status", lambda _segment="NSE_EQ": {"calendar_status": "MARKET_CLOSED"})
    monkeypatch.setattr(loop, "should_skip_provider", lambda _cal: True)
    monkeypatch.setattr(loop, "data_status", lambda _cfg: (_ for _ in ()).throw(AssertionError("Dhan/cache status must not be called after market closed gate")))
    monkeypatch.setattr(loop, "_run_eod_reconcile", lambda: {"final_verdict": "EOD_RECONCILED_OK"})
    rc = loop.run_loop(_args(cycles=1, dry_run=False))
    out = capsys.readouterr().out
    assert rc == 0
    assert "PAPER_SESSION_EOD_RECONCILED" in out
    assert "dhan_call_attempted" in out


def test_clean_close_stop_request_exits_only_when_protection_is_clear(monkeypatch, tmp_path):
    loop = _setup_tmp(monkeypatch, tmp_path)

    assert loop._shutdown_protection_state()["clean_close_shutdown_allowed"] is True
    requested = loop.request_stop(
        reason="SESSION_CLOSED_CLEAN",
        requested_by="market_open_supervisor",
    )
    assert requested["status"] == "PAPER_SESSION_STOP_REQUESTED_SESSION_CLOSED"
    assert loop._stop_request()["reason"] == "SESSION_CLOSED_CLEAN"


def test_clean_close_shutdown_remains_protective_for_exit_attention(monkeypatch, tmp_path):
    loop = _setup_tmp(monkeypatch, tmp_path)
    storage.write_json(
        "positions.json",
        [{"mode": "PAPER", "symbol": "INFY", "status": "EXIT_PENDING"}],
    )
    storage.write_json(
        "orders.json",
        [{"mode": "PAPER", "symbol": "INFY", "status": "EXIT_PENDING"}],
    )

    protection = loop._shutdown_protection_state()

    assert protection["clean_close_shutdown_allowed"] is False
    assert protection["paper_exit_attention_required"] is True
    assert protection["active_exposure_count"] == 1
    assert protection["pending_exit_count"] == 1


def test_market_closed_force_closes_open_position_before_stop(monkeypatch, tmp_path, capsys):
    loop = _setup_tmp(monkeypatch, tmp_path)
    today = datetime.now(ZoneInfo("Asia/Kolkata")).date().isoformat()
    cfg = _cfg(eod_force_close_paper_positions=True)
    monkeypatch.setattr(loop, "load_config", lambda: cfg)
    simulated_now = datetime.fromisoformat(f"{today}T15:31:00+05:30")
    monkeypatch.setattr(loop, "_ist_now", lambda: simulated_now)
    _freeze_market_clock(monkeypatch, simulated_now)
    _patch_typed_eod_quote_router(monkeypatch, simulated_now)
    monkeypatch.setattr(loop, "session_start", lambda: {"session_start_status": "OK", "active": True})
    monkeypatch.setattr(loop, "session_stop", lambda: {"session_stop_status": "OK"})
    monkeypatch.setattr(loop, "calendar_status", lambda _segment="NSE_EQ": {"calendar_status": "MARKET_CLOSED"})
    monkeypatch.setattr(loop, "should_skip_provider", lambda _cal: True)
    monkeypatch.setattr(loop, "data_status", lambda _cfg: (_ for _ in ()).throw(AssertionError("Dhan/cache status must not be called after market closed gate")))
    monkeypatch.setattr(loop, "_run_eod_reconcile", lambda: {"final_verdict": "EOD_RECONCILED_OK"})
    received = simulated_now.astimezone(timezone.utc)
    event = received - timedelta(seconds=1)
    storage.write_json(
        "dhan_ltp_cache.json",
        {
            "timestamp": received.isoformat(),
            "source": "DHAN_QUOTE",
            "prices": {"INFY": 101.0},
            "price_timestamps": {"INFY": event.isoformat()},
            "price_received_timestamps": {"INFY": received.isoformat()},
            "price_timestamp_sources": {"INFY": "DHAN_LAST_TRADE_TIME"},
            "price_timestamp_ambiguous": {"INFY": False},
        },
    )
    storage.write_json(
        "positions.json",
        [
            {
                "order_id": "MARKET-CLOSE",
                "mode": "PAPER",
                "symbol": "INFY",
                "direction": "BUY",
                "entry_price": 100.0,
                "stop_loss": 99.0,
                "target": 103.0,
                "quantity": 1,
                "opened_at": f"{today}T09:30:00+05:30",
                "status": "OPEN",
            }
        ],
    )

    assert loop.run_loop(_args(cycles=1, dry_run=False)) == 0
    out = capsys.readouterr().out
    row = json.loads((tmp_path / "paper_session_cycles.jsonl").read_text().splitlines()[-1])
    assert storage.read_json("positions.json", [])[0]["status"] == "CLOSED"
    assert storage.read_json("positions.json", [])[0]["exit_reason"] == "MARKET_CLOSE_FORCE_CLOSE"
    assert row["status"] == "PAPER_SESSION_STOPPED_MARKET_CLOSED"
    assert row["open_positions_count"] == 0
    assert row["eod_closed_positions_count"] == 1
    assert "EOD_CLOSE_FAILED" not in out


def test_duplicate_lock_prevents_second_session(monkeypatch, tmp_path):
    loop = _setup_tmp(monkeypatch, tmp_path)
    (tmp_path / "paper_session.lock").write_text('{"pid": %d}' % os.getpid())
    rc = loop.run_loop(_args(cycles=1))
    assert rc == 1


def test_stale_lock_is_handled_safely(monkeypatch, tmp_path):
    loop = _setup_tmp(monkeypatch, tmp_path)
    _patch_open_safe(monkeypatch, loop)
    monkeypatch.setattr(loop, "cycle_run", lambda: {"final_decision": "NO_TRADE", "candidate_id": None})
    (tmp_path / "paper_session.lock").write_text('{"pid": 999999}')
    rc = loop.run_loop(_args(cycles=1, dry_run=False))
    assert rc == 0
    assert not (tmp_path / "paper_session.lock").exists()


def test_session_lock_is_private_and_refresh_preserves_original_on_replace_failure(monkeypatch, tmp_path):
    loop = _setup_tmp(monkeypatch, tmp_path)
    acquired, payload = loop.acquire_lock(dry_run=True)
    lock_path = tmp_path / "paper_session.lock"
    assert acquired is True
    assert lock_path.stat().st_mode & 0o777 == 0o600
    original = json.loads(lock_path.read_text())
    assert original == payload

    monkeypatch.setattr(
        loop.os,
        "replace",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(OSError("synthetic replace failure")),
    )
    with pytest.raises(OSError, match="synthetic replace failure"):
        loop.refresh_lock(3)

    assert json.loads(lock_path.read_text()) == original
    assert not list(tmp_path.glob(".paper_session.lock.*.tmp"))


def test_cycle_heartbeat_is_bound_to_runtime_lease_identity(monkeypatch, tmp_path):
    loop = _setup_tmp(monkeypatch, tmp_path)
    import app.runtime_lifecycle_coordinator as coordinator

    monkeypatch.setattr(loop, "_finalize_status_row", lambda row: row)
    monkeypatch.setattr(
        coordinator,
        "validate_runtime_lease_authority",
        lambda **_kwargs: {"ok": True, "status": "LEASE_AUTHORITY_VALID"},
    )
    (tmp_path / "paper_session.lock").write_text(json.dumps({
        "pid": os.getpid(),
        "runtime_generation": 9,
        "runtime_session_id": "runtime-session-9",
        "process_identity": "pid:9",
        "process_start_time": "start:9",
    }))

    loop.append_heartbeat({"timestamp": "2026-07-22T05:05:00Z", "status": "PAPER_SESSION_RUNNING"})

    heartbeat = json.loads((tmp_path / "paper_session_cycles.jsonl").read_text())
    assert heartbeat["runtime_generation"] == 9
    assert heartbeat["runtime_session_id"] == "runtime-session-9"
    assert heartbeat["process_identity"] == "pid:9"
    assert heartbeat["process_start_time"] == "start:9"


def test_paper_auto_approval_stopped_is_safe(monkeypatch, tmp_path):
    loop = _setup_tmp(monkeypatch, tmp_path)
    _patch_open_safe(monkeypatch, loop)
    storage.write_json("war_room_paper_auto_approval.json", {"enabled": False, "status": "STOPPED"})
    monkeypatch.setattr(loop, "cycle_run", lambda: {"final_decision": "NO_TRADE", "candidate_id": None})
    assert loop.run_loop(_args(cycles=1, dry_run=False)) == 0
    assert storage.read_json("war_room_paper_auto_approval.json", {})["status"] == "STOPPED"


def test_terminal_state_persists_safe_observed_safety_attestation(monkeypatch, tmp_path):
    loop = _setup_tmp(monkeypatch, tmp_path)
    _patch_open_safe(monkeypatch, loop)
    writes = []
    original_write_state = loop.write_state

    def capture_write_state(**state):
        writes.append(dict(state))
        return original_write_state(**state)

    monkeypatch.setattr(loop, "write_state", capture_write_state)
    monkeypatch.setattr(
        loop,
        "cycle_run",
        lambda: {"final_decision": "NO_TRADE", "candidate_id": None},
    )

    assert loop.run_loop(_args(cycles=1, dry_run=False)) == 0

    state = storage.read_json("paper_session_state.json", {})
    attestation = state["terminal_paper_safety_attestation"]
    assert any(
        write.get("live_flags") == {
            "trading_mode": "PAPER",
            "live_not_allowed": True,
            "LIVE_NOT_ALLOWED": True,
            "live_order_enabled": False,
            "allow_live_trading": False,
        }
        for write in writes
    )
    assert attestation["trading_mode"] == "PAPER"
    assert attestation["live_not_allowed"] is True
    assert attestation["LIVE_NOT_ALLOWED"] is True
    assert attestation["live_order_enabled"] is False
    assert attestation["allow_live_trading"] is False
    assert attestation["real_broker_order_path_called"] is False
    assert attestation["complete"] is True
    assert attestation["safe"] is True
    assert attestation["trading_date"] == datetime.now(ZoneInfo("Asia/Kolkata")).date().isoformat()
    assert type(state["runtime_generation"]) is int
    assert state["runtime_generation"] > 0
    assert type(state["runtime_session_id"]) is str
    assert state["runtime_session_id"].strip()
    assert type(state["process_identity"]) is str
    assert state["process_identity"].strip()
    assert attestation["runtime_generation"] == state["runtime_generation"]
    assert attestation["session_id"] == state["runtime_session_id"]
    assert attestation["process_identity"] == state["process_identity"]
    assert state["status"] == "PAPER_SESSION_NO_VALID_SETUP"
    assert isinstance(state["final_report"], dict)


@pytest.mark.parametrize(
    "overrides",
    [
        {"trading_mode": "LIVE"},
        {"allow_live_trading": True},
        {"dhan_live_order_enabled": True},
    ],
)
def test_unsafe_observed_config_cannot_produce_safe_terminal_attestation(
    monkeypatch, tmp_path, overrides
):
    loop = _setup_tmp(monkeypatch, tmp_path)
    _patch_open_safe(monkeypatch, loop, cfg=_cfg(**overrides))

    assert loop.run_loop(_args(cycles=1, dry_run=False)) == 1

    attestation = storage.read_json("paper_session_state.json", {})[
        "terminal_paper_safety_attestation"
    ]
    assert attestation["complete"] is True
    assert attestation["safe"] is False
    assert attestation["reason"] == "SAFETY_FLAGS_UNSAFE"


def test_terminal_attestation_fails_closed_without_safety_observation(monkeypatch, tmp_path):
    loop = _setup_tmp(monkeypatch, tmp_path)
    _patch_open_safe(monkeypatch, loop)
    monkeypatch.setattr(
        loop,
        "session_start",
        lambda: (_ for _ in ()).throw(RuntimeError("synthetic startup failure")),
    )

    with pytest.raises(RuntimeError, match="synthetic startup failure"):
        loop.run_loop(_args(cycles=1, dry_run=False))

    attestation = storage.read_json("paper_session_state.json", {})[
        "terminal_paper_safety_attestation"
    ]
    assert attestation["complete"] is False
    assert attestation["safe"] is False
    assert attestation["reason"] == "SAFETY_OBSERVATION_UNAVAILABLE"


def test_terminal_attestation_latches_actual_order_result_across_true_false_missing(monkeypatch, tmp_path):
    loop = _setup_tmp(monkeypatch, tmp_path)
    _patch_open_safe(monkeypatch, loop)
    cycles = iter(
        [
            {"final_decision": "PROCEED", "candidate_id": "candidate-1"},
            {"final_decision": "PROCEED", "candidate_id": "candidate-2"},
            {"final_decision": "PROCEED", "candidate_id": "candidate-3"},
        ]
    )
    order_results = iter(
        [
            {"ok": True, "order": {"order_id": "paper-1", "real_broker_order_path_called": True}},
            {"ok": True, "order": {"order_id": "paper-2", "real_broker_order_path_called": False}},
            {"ok": True, "order": {"order_id": "paper-3"}},
        ]
    )
    monkeypatch.setattr(loop, "cycle_run", lambda: next(cycles))
    monkeypatch.setattr(
        loop,
        "_maybe_execute_paper_candidate",
        lambda _cycle, _args, approval_allowed, safety_observer=None: (
            "PAPER_SESSION_ORDER_PLACED",
            next(order_results),
            approval_allowed,
        ),
    )

    assert loop.run_loop(_args(cycles=3, dry_run=False)) == 0

    attestation = storage.read_json("paper_session_state.json", {})[
        "terminal_paper_safety_attestation"
    ]
    assert attestation["real_broker_order_path_called"] is True
    assert attestation["safe"] is False
    assert attestation["reason"] == "REAL_BROKER_ORDER_PATH_OBSERVED"


def test_terminal_attestation_latches_current_eod_force_close_result(monkeypatch, tmp_path):
    loop = _setup_tmp(monkeypatch, tmp_path)
    _patch_open_safe(monkeypatch, loop)
    today = datetime.now(ZoneInfo("Asia/Kolkata")).date().isoformat()
    monkeypatch.setattr(
        loop,
        "_ist_now",
        lambda: datetime.fromisoformat(f"{today}T15:21:00+05:30"),
    )
    monkeypatch.setattr(loop, "_open_positions", lambda: [{"symbol": "INFY", "status": "OPEN"}])
    monkeypatch.setattr(loop, "_update_positions_from_cache", lambda: {"closed_positions": []})
    monkeypatch.setattr(
        loop,
        "_force_close_eod",
        lambda *_args: {"ok": True, "closed_positions_count": 0, "real_broker_order_path_called": True},
    )

    assert loop.run_loop(_args(cycles=1, dry_run=False)) == 0

    attestation = storage.read_json("paper_session_state.json", {})[
        "terminal_paper_safety_attestation"
    ]
    assert attestation["real_broker_order_path_called"] is True
    assert attestation["safe"] is False


def test_terminal_attestation_latches_current_position_exit_result(monkeypatch, tmp_path):
    loop = _setup_tmp(monkeypatch, tmp_path)
    _patch_open_safe(monkeypatch, loop)
    monkeypatch.setattr(
        loop,
        "_update_positions_from_cache",
        lambda: {"closed_positions": [], "real_broker_order_path_called": True},
    )
    monkeypatch.setattr(
        loop,
        "cycle_run",
        lambda: {"final_decision": "NO_TRADE", "candidate_id": None},
    )

    assert loop.run_loop(_args(cycles=1, dry_run=False)) == 0

    attestation = storage.read_json("paper_session_state.json", {})[
        "terminal_paper_safety_attestation"
    ]
    assert attestation["real_broker_order_path_called"] is True
    assert attestation["safe"] is False


def test_diagnostic_nested_broker_true_does_not_poison_terminal_evidence(monkeypatch, tmp_path):
    loop = _setup_tmp(monkeypatch, tmp_path)
    _patch_open_safe(monkeypatch, loop)
    monkeypatch.setattr(
        loop,
        "cycle_run",
        lambda: {
            "final_decision": "NO_TRADE",
            "candidate_id": None,
            "diagnostics": {"historical": {"real_broker_order_path_called": True}},
        },
    )

    assert loop.run_loop(_args(cycles=1, dry_run=False)) == 0

    attestation = storage.read_json("paper_session_state.json", {})[
        "terminal_paper_safety_attestation"
    ]
    assert attestation["real_broker_order_path_called"] is False
    assert attestation["safe"] is True


def test_nested_diagnostic_in_entry_wrapper_does_not_poison_terminal_evidence(monkeypatch, tmp_path):
    loop = _setup_tmp(monkeypatch, tmp_path)
    _patch_open_safe(monkeypatch, loop)
    monkeypatch.setattr(
        loop,
        "cycle_run",
        lambda: {"final_decision": "PROCEED", "candidate_id": "candidate-1"},
    )
    monkeypatch.setattr(
        loop,
        "_maybe_execute_paper_candidate",
        lambda _cycle, _args, approval_allowed, safety_observer=None: (
            "PAPER_ORDER_READY",
            {
                "ok": False,
                "order": {"order_id": "paper-1"},
                "diagnostics": {
                    "historical": {"real_broker_order_path_called": True},
                },
            },
            approval_allowed,
        ),
    )

    assert loop.run_loop(_args(cycles=1, dry_run=False)) == 0

    attestation = storage.read_json("paper_session_state.json", {})[
        "terminal_paper_safety_attestation"
    ]
    assert attestation["real_broker_order_path_called"] is False
    assert attestation["safe"] is True


def test_terminal_attestation_uses_start_session_date_after_rollover(monkeypatch, tmp_path):
    loop = _setup_tmp(monkeypatch, tmp_path)
    _patch_open_safe(monkeypatch, loop)
    start = datetime.fromisoformat("2026-09-02T15:29:59+05:30")
    cleanup = datetime.fromisoformat("2026-09-03T00:00:01+05:30")
    calls = {"count": 0}

    def session_clock():
        calls["count"] += 1
        return start if calls["count"] == 1 else cleanup

    monkeypatch.setattr(loop, "_ist_now", session_clock)
    monkeypatch.setattr(
        loop,
        "cycle_run",
        lambda: {"final_decision": "NO_TRADE", "candidate_id": None},
    )

    assert loop.run_loop(_args(cycles=1, dry_run=False)) == 0

    attestation = storage.read_json("paper_session_state.json", {})[
        "terminal_paper_safety_attestation"
    ]
    assert attestation["trading_date"] == "2026-09-02"


def test_candidate_execution_safety_observation_updates_session_snapshot(monkeypatch):
    import scripts.paper_session_loop as loop

    observations = []
    monkeypatch.setattr(loop, "load_config", lambda: _cfg(allow_live_trading=True))
    monkeypatch.setattr(
        loop,
        "_paper_auto_approval_policy",
        lambda _cfg: {"can_place_paper_order": False},
    )
    monkeypatch.setattr(loop, "_approval_allowed", lambda *_args: True)

    status, _result, _approval = loop._maybe_execute_paper_candidate(
        {"candidate_id": "candidate-1"},
        _args(dry_run=False),
        False,
        safety_observer=observations.append,
    )

    assert status == "PAPER_SESSION_STOPPED_SAFETY_BLOCKER"
    assert observations == [{
        "trading_mode": "PAPER",
        "live_not_allowed": False,
        "LIVE_NOT_ALLOWED": False,
        "live_order_enabled": False,
        "allow_live_trading": True,
    }]


@pytest.mark.parametrize(
    "overrides",
    [
        {"allow_live_trading": "false"},
        {"dhan_live_order_enabled": "true"},
    ],
)
def test_string_safety_values_are_incomplete_not_safe_evidence(overrides):
    import scripts.paper_session_loop as loop

    safe, flags = loop._safe_flags(_cfg(**overrides))
    attestation = loop._terminal_paper_safety_attestation(
        trading_date="2026-09-03",
        lock={
            "runtime_generation": 11,
            "runtime_session_id": "PS-11",
            "process_identity": "identity-11",
        },
        observed_safety=loop._terminal_safety_observation(flags),
        real_broker_order_path_called=False,
    )

    assert safe is False
    assert attestation["complete"] is False
    assert attestation["safe"] is False
    assert attestation["reason"] == "SAFETY_OBSERVATION_INVALID"


@pytest.mark.parametrize(
    "overrides, complete",
    [
        ({"allow_live_trading": True}, True),
        ({"dhan_live_order_enabled": True}, True),
        *[({"allow_live_trading": value}, False) for value in (0, 1, "false", "true", "False", "True", "", None, [], {}, object())],
        *[({"dhan_live_order_enabled": value}, False) for value in (0, 1, "false", "true", "False", "True", "", None, [], {}, object())],
    ],
)
def test_terminal_attestation_requires_exact_boolean_safety_evidence(overrides, complete):
    import scripts.paper_session_loop as loop

    _safe, flags = loop._safe_flags(_cfg(**overrides))
    attestation = loop._terminal_paper_safety_attestation(
        trading_date="2026-09-03",
        lock={
            "runtime_generation": 11,
            "runtime_session_id": "PS-11",
            "process_identity": "identity-11",
        },
        observed_safety=loop._terminal_safety_observation(flags),
        real_broker_order_path_called=False,
    )

    assert attestation["complete"] is complete
    assert attestation["safe"] is False


@pytest.mark.parametrize(
    "mode, complete, safe",
    [
        ("PAPER", True, True),
        ("paper", True, True),
        ("LIVE", True, False),
        ("", True, False),
        (None, False, False),
        (0, False, False),
    ],
)
def test_terminal_attestation_trading_mode_requires_normalized_paper(mode, complete, safe):
    import scripts.paper_session_loop as loop

    _safe, flags = loop._safe_flags(_cfg(trading_mode=mode))
    attestation = loop._terminal_paper_safety_attestation(
        trading_date="2026-09-03",
        lock={
            "runtime_generation": 11,
            "runtime_session_id": "PS-11",
            "process_identity": "identity-11",
        },
        observed_safety=loop._terminal_safety_observation(flags),
        real_broker_order_path_called=False,
    )

    assert attestation["complete"] is complete
    assert attestation["safe"] is safe


def test_terminal_attestation_keeps_session_date_identity_and_no_secret_fields():
    import scripts.paper_session_loop as loop

    attestation = loop._terminal_paper_safety_attestation(
        trading_date="2026-09-02",
        lock={
            "runtime_generation": 12,
            "runtime_session_id": "PS-12",
            "process_identity": "identity-12",
        },
        observed_safety={
            "trading_mode": "PAPER",
            "live_not_allowed": True,
            "LIVE_NOT_ALLOWED": True,
            "live_order_enabled": False,
            "allow_live_trading": False,
        },
        real_broker_order_path_called=False,
    )

    assert attestation["trading_date"] == "2026-09-02"
    assert attestation["runtime_generation"] == 12
    assert attestation["session_id"] == "PS-12"
    assert attestation["process_identity"] == "identity-12"
    assert not {
        key
        for key in attestation
        if any(term in key.lower() for term in ("token", "credential", "secret", "password", "authorization", "client_id", "env"))
    }


@pytest.mark.parametrize(
    "trading_date, lock",
    [
        ("2026-09-02", {"runtime_generation": None, "runtime_session_id": "PS-12", "process_identity": "identity-12"}),
        ("2026-09-02", {"runtime_generation": 0, "runtime_session_id": "PS-12", "process_identity": "identity-12"}),
        ("2026-09-02", {"runtime_generation": True, "runtime_session_id": "PS-12", "process_identity": "identity-12"}),
        ("2026-09-02", {"runtime_generation": 12, "runtime_session_id": None, "process_identity": "identity-12"}),
        ("2026-09-02", {"runtime_generation": 12, "runtime_session_id": "", "process_identity": "identity-12"}),
        ("2026-09-02", {"runtime_generation": 12, "runtime_session_id": "   ", "process_identity": "identity-12"}),
        ("2026-09-02", {"runtime_generation": 12, "runtime_session_id": "PS-12", "process_identity": None}),
        ("2026-09-02", {"runtime_generation": 12, "runtime_session_id": "PS-12", "process_identity": ""}),
        ("2026-09-02", {"runtime_generation": 12, "runtime_session_id": "PS-12", "process_identity": "   "}),
        ("", {"runtime_generation": 12, "runtime_session_id": "PS-12", "process_identity": "identity-12"}),
        ("2026-02-30", {"runtime_generation": 12, "runtime_session_id": "PS-12", "process_identity": "identity-12"}),
        ("2026/09/02", {"runtime_generation": 12, "runtime_session_id": "PS-12", "process_identity": "identity-12"}),
    ],
)
def test_terminal_attestation_fails_closed_when_identity_binding_is_invalid(trading_date, lock):
    import scripts.paper_session_loop as loop

    attestation = loop._terminal_paper_safety_attestation(
        trading_date=trading_date,
        lock=lock,
        observed_safety={
            "trading_mode": "PAPER",
            "live_not_allowed": True,
            "LIVE_NOT_ALLOWED": True,
            "live_order_enabled": False,
            "allow_live_trading": False,
        },
        real_broker_order_path_called=False,
    )

    assert attestation["complete"] is False
    assert attestation["safe"] is False
    assert attestation["reason"] == "SESSION_IDENTITY_INCOMPLETE"


@pytest.mark.allow_subprocess("multiprocessing")
def test_status_summary_shows_session_state(monkeypatch, tmp_path, capsys):
    _setup_tmp(monkeypatch, tmp_path)
    storage.write_json("paper_session_state.json", {"status": "PAPER_SESSION_RUNNING", "pid": 123, "cycle": 4})
    import scripts.status_summary as summary

    monkeypatch.setattr(summary, "_get", lambda path: {"runtime_status": "RUNTIME_OK"} if path == "/paperclip/runtime/health" else {"paper_readiness_status": "NO_VALID_SETUP_BUT_SYSTEM_READY"} if path == "/paperclip/paper-readiness" else {"final_preflight_status": "PAPER_PREFLIGHT_READY", "trading_mode": "PAPER", "live_not_allowed": True, "live_order_enabled": False, "allow_live_trading": False, "calendar_status": "MARKET_OPEN", "risk_status": "PASS", "compliance_status": "PASS"} if path == "/paperclip/preflight" else {"status": "STOPPED", "enabled": False} if "paper-auto-approval" in path else [] if path in {"/orders", "/positions"} else {})
    assert summary.main() == 0
    out = capsys.readouterr().out
    assert "PAPER_SESSION_RUNNING" in out


def test_operator_doctor_detects_session_state(monkeypatch, tmp_path):
    _setup_tmp(monkeypatch, tmp_path)
    storage.write_json("paper_session_state.json", {"status": "PAPER_SESSION_RUNNING", "pid": 123, "cycle": 2})
    import scripts.operator_doctor as doctor

    monkeypatch.setattr(doctor, "_curl", lambda *_args, **_kwargs: {"returncode": 0, "elapsed_ms": 1, "json": {"runtime_status": "RUNTIME_OK", "paper_readiness_status": "NO_VALID_SETUP_BUT_SYSTEM_READY"}})
    monkeypatch.setattr(doctor, "_run", lambda *_args, **_kwargs: {"returncode": 0, "elapsed_ms": 1, "stdout": '{"final_verdict":"NO_VALID_SETUP_BUT_SYSTEM_READY","agent_status":"NO_TRADE","risk_compliance_capital":{"risk":"PASS","compliance":"PASS"}}', "stderr": ""})
    monkeypatch.setattr(doctor, "load_config", lambda: _cfg())
    monkeypatch.setattr(doctor, "data_status", lambda _cfg: {"provider_status": "OK", "data_ready_for_strategy": True, "ltp_count": 3, "candle_count": 3, "required_candle_count": 3, "available_candle_count": 3})
    monkeypatch.setattr(doctor, "load_cached_universe", lambda _cfg: {"cache_valid": True, "symbol_count": 3, "symbols": ["A", "B", "C"]})
    monkeypatch.setattr(doctor, "calendar_status", lambda _segment: {"calendar_status": "MARKET_OPEN"})
    report = doctor.build_report()
    assert report["checks"]["paper_session"]["status"] == "PAPER_SESSION_RUNNING"
