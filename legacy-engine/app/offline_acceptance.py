from __future__ import annotations

import os
import sys
import tempfile
import datetime as _datetime_module
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from zoneinfo import ZoneInfo

from app import storage
from app.symbol_ltp_freshness import evaluate_symbol_ltp_freshness

IST = ZoneInfo("Asia/Kolkata")


REQUIRED_AGENT_VOTES = [
    ("Strategy Arbiter Agent", "strategy-arbiter", "create", "APPROVE"),
    ("Risk Sovereign Agent", "risk", "approve", "APPROVE"),
    ("Compliance & Kill Switch Agent", "compliance", "approve", "APPROVE"),
    ("Capital Allocation Agent", "capital", "approve", "APPROVE"),
    ("Chief Trading Officer", "cto", "approve", "APPROVE"),
]


def offline_cfg(**overrides):
    base = dict(
        trading_mode="PAPER",
        allow_live_trading=False,
        dhan_live_order_enabled=False,
        live_approval_code="",
        dhan_client_id="",
        dhan_access_token="",
        dhan_exchange_segment="NSE_EQ",
        dhan_product_type="INTRADAY",
        dhan_order_type="MARKET",
        data_provider="DHAN",
        symbols=["RELIANCE", "INFY", "LOWVOL", "NOLTP", "NOCANDLE", "PARTIAL"],
        data_warmup_core_symbols=["RELIANCE", "INFY", "HDFCBANK", "ICICIBANK", "SBIN", "TCS"],
        data_warmup_mode="CORE_FIRST",
        data_warmup_full_universe_enabled=False,
        data_warmup_max_symbols_startup=6,
        min_core_eligible_symbols=3,
        min_core_candle_ready_symbols=3,
        min_trade_ready_final30=1,
        candle_interval="5minute",
        paper_scan_mode="DYNAMIC_LIQUIDITY_RANKED",
        paper_scan_use_core_only=False,
        paper_scan_min_symbols=15,
        paper_scan_max_symbols=50,
        paper_scan_full_universe_enabled=False,
        paper_scan_rate_safe=True,
        paper_scan_core_symbols=["RELIANCE", "INFY", "HDFCBANK", "ICICIBANK", "SBIN", "TCS"],
        nse_scanner_enabled=False,
        max_trades_per_day=3,
        paper_max_trades_per_day=10,
        max_open_positions=1,
        paper_max_open_positions=10,
        max_risk_per_trade=500.0,
        max_daily_loss=1500.0,
        paper_capital=100000.0,
        max_total_exposure=100000.0,
        max_notional_per_trade=100000.0,
        min_confidence=70,
        min_rr=1.2,
        paper_auto_approval=False,
        paper_auto_approval_max_trades_per_day=3,
        paper_auto_approval_max_open_positions=1,
        paper_auto_approval_min_confidence=70,
        paper_auto_approval_min_rr=1.2,
        paper_auto_approval_allowed_strategies=[],
        paper_auto_approval_allowed_symbols=[],
        paper_auto_approval_block_if_decision_board_stale=True,
        paper_auto_approval_block_if_position_monitor_not_ready=True,
    )
    base.update(overrides)
    return SimpleNamespace(**base)


def fixture_symbols() -> list[str]:
    base = ["RELIANCE", "INFY", "LOWVOL", "NOLTP", "NOCANDLE", "PARTIAL"]
    return base + [f"STOCK{i:02d}" for i in range(6, 50)]


def _utc_clock(value: datetime | None = None) -> datetime:
    # Offline fixtures model an NSE regular session, not the wall-clock time
    # at which an operator happens to run the acceptance script.
    resolved = value or datetime.now(IST).replace(
        hour=10, minute=0, second=0, microsecond=0
    )
    if resolved.tzinfo is None:
        return resolved.replace(tzinfo=timezone.utc)
    return resolved.astimezone(timezone.utc)


@contextmanager
def _offline_candle_clock(now: datetime):
    """Keep offline pipeline clocks on the same synthetic market session."""

    class OfflineDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return now.astimezone(tz) if tz is not None else now.replace(tzinfo=None)

        @classmethod
        def utcnow(cls):
            return now.astimezone(timezone.utc).replace(tzinfo=None)

    previous_datetime_type = _datetime_module.datetime
    patched_modules = []
    _datetime_module.datetime = OfflineDateTime
    for name, module in tuple(sys.modules.items()):
        if name.startswith(("app.", "scripts.")) and getattr(module, "datetime", None) is previous_datetime_type:
            patched_modules.append((module, previous_datetime_type))
            module.datetime = OfflineDateTime
    try:
        yield
    finally:
        _datetime_module.datetime = previous_datetime_type
        for module, previous_type in patched_modules:
            module.datetime = previous_type


def _candles(
    start: float,
    step: float,
    volume: float,
    *,
    now: datetime | None = None,
) -> list[dict[str, Any]]:
    rows = []
    clock = _utc_clock(now).replace(second=0, microsecond=0)
    latest_bucket_end = clock - timedelta(minutes=clock.minute % 5)
    latest_completed_start = latest_bucket_end - timedelta(minutes=5)
    for idx in range(8):
        close = round(start + step * idx, 2)
        candle_time = latest_completed_start - timedelta(minutes=5 * (7 - idx))
        rows.append(
            {
                "timestamp": candle_time.isoformat(),
                "interval": "5minute",
                "open": round(close - step * 0.5, 2),
                "high": round(close + 0.4, 2),
                "low": round(close - 0.4, 2),
                "close": close,
                "volume": volume,
            }
        )
    return rows


def install_offline_fixtures(
    root: Path,
    cfg=None,
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    cfg = cfg or offline_cfg()
    now_utc = _utc_clock(now)
    now_iso = now_utc.isoformat()
    storage.DATA = Path(root)
    storage.ensure()

    import app.instruments as instruments
    import app.universe as universe

    master = storage.DATA / "dhan_api_scrip_master.csv"
    symbols = fixture_symbols()
    rows = ["SEM_EXM_EXCH_ID,SEM_SEGMENT,SEM_SMST_SECURITY_ID,SEM_TRADING_SYMBOL,SEM_INSTRUMENT_NAME,SEM_TOT_TRADED_QTY"]
    for idx, symbol in enumerate(symbols):
        rows.append(f"NSE,E,{1000 + idx},{symbol}-EQ,EQUITY,{5000000 - idx * 1000}")
    master.write_text("\n".join(rows) + "\n")
    instruments.MASTER_PATH = master
    universe.MASTER_PATH = master

    locked_symbols = ["RELIANCE", "INFY", "LOWVOL", "PARTIAL"] + [f"STOCK{i:02d}" for i in range(6, 32)]
    ltp_symbols = locked_symbols + ["NOCANDLE"]
    prices = {symbol: round(100.0 + idx * 2.0, 2) for idx, symbol in enumerate(ltp_symbols)}
    prices["RELIANCE"] = 108.0
    prices["INFY"] = 100.2
    prices["LOWVOL"] = 104.0
    prices["NOCANDLE"] = 106.0
    prices["PARTIAL"] = 110.0
    price_timestamps = {symbol: now_iso for symbol in prices}
    price_received_timestamps = {symbol: now_iso for symbol in prices}
    price_timestamp_sources = {symbol: "OFFLINE_FIXTURE_EVENT_TIME" for symbol in prices}
    price_timestamp_ambiguous = {symbol: False for symbol in prices}
    storage.write_json(
        "market_snapshots.json",
        [{
            "timestamp": now_iso,
            "source": "OFFLINE_FIXTURE",
            "prices": prices,
            "price_timestamps": price_timestamps,
            "price_received_timestamps": price_received_timestamps,
            "price_timestamp_sources": price_timestamp_sources,
            "price_timestamp_ambiguous": price_timestamp_ambiguous,
        }],
    )

    quotes = {}
    for symbol in [s for s in ltp_symbols if s != "PARTIAL"]:
        ltp = prices[symbol]
        quotes[symbol] = {
            "ltp": ltp,
            "volume": 250000,
            "turnover": ltp * 250000,
            "bid": round(ltp - 0.02, 2),
            "ask": round(ltp + 0.02, 2),
            "spread": 0.04,
            "spread_pct": round(0.04 / ltp * 100.0, 4),
            "depth": {"available": True, "best_bid": {"price": round(ltp - 0.02, 2), "quantity": 5000}, "best_ask": {"price": round(ltp + 0.02, 2), "quantity": 4500}},
        }
    storage.write_json(
        "dhan_ltp_cache.json",
        {
            "timestamp": now_iso,
            "source": "OFFLINE_FIXTURE",
            "prices": prices,
            "price_timestamps": price_timestamps,
            "price_received_timestamps": price_received_timestamps,
            "price_timestamp_sources": price_timestamp_sources,
            "price_timestamp_ambiguous": price_timestamp_ambiguous,
            "quotes": quotes,
            "requested_symbols_count": len(symbols),
            "returned_symbols_count": len(prices),
            "missing_symbols": [s for s in symbols if s not in prices],
            "last_provider_success_at": now_iso,
        },
    )

    candle_cache = {
        "RELIANCE": {"symbol": "RELIANCE", "fetched_at": now_iso, "interval": "5minute", "candles": _candles(100.0, 1.0, 50000, now=now_utc)},
        "INFY": {"symbol": "INFY", "fetched_at": now_iso, "interval": "5minute", "candles": _candles(100.0, 0.02, 50000, now=now_utc)},
        "LOWVOL": {"symbol": "LOWVOL", "fetched_at": now_iso, "interval": "5minute", "candles": _candles(100.0, 0.8, 1, now=now_utc)},
        "PARTIAL": {"symbol": "PARTIAL", "fetched_at": now_iso, "interval": "5minute", "candles": _candles(102.0, 0.6, 40000, now=now_utc)},
    }
    for symbol in [s for s in locked_symbols if s.startswith("STOCK")]:
        candle_cache[symbol] = {"symbol": symbol, "fetched_at": now_iso, "interval": "5minute", "candles": _candles(prices[symbol] - 0.2, 0.02, 30000, now=now_utc)}
    storage.write_json("dhan_candle_cache.json", candle_cache)
    today_ist = now_utc.astimezone(IST).date().isoformat()
    storage.write_json("daily_state.json", {"date": today_ist, "trades": 0, "realized_pnl": 0, "halted": False})
    storage.write_json("mode_state.json", {"TRADING_MODE": "PAPER"})
    final30_lock = {
        "date": today_ist,
        "status": "FINAL30_LOCKED",
        "final_30_lock_status": "LOCKED",
        "final_30_count": 30,
        "final_30_symbols": locked_symbols,
        "source": "ADAPTIVE_UNIVERSE",
        "final_30_source": "ADAPTIVE_UNIVERSE",
        "current_day_fresh_validation": True,
        "freshness_summary": {
            "current_day_fresh_validation": True,
            "fresh_ltp_count": 30,
            "fresh_candle_count": 30,
            "cache_only": False,
        },
        "validation_summary": {
            "validated_symbol_count": 30,
            "current_day_fresh_validation": True,
            "cache_fallback_tradable": False,
        },
    }
    storage.write_json("final_30_today.json", final30_lock)
    import app.final30_mutation_service as final30_mutation_service
    import app.final30_truth as final30_truth

    original_truth_clock = final30_truth._now_utc
    original_mutation_clock = final30_mutation_service._now
    final30_truth._now_utc = lambda: now_utc
    final30_mutation_service._now = lambda: now_iso
    try:
        final30_truth.write_final30_truth_from_lock(
            final30_lock,
            cfg=cfg,
            trade_data={
                "trade_data_ready_count": 30,
                "ready_for_entry_count": 30,
                "ready_for_exit_monitor_count": 30,
                "min_trade_ready_final30": cfg.min_trade_ready_final30,
                "final30_trade_data_status": "FINAL30_TRADE_DATA_READY",
                "data_router_status": "READY",
                "next_data_action": "EVALUATE_DATA_READY_SYMBOLS",
            },
            source_name="offline_acceptance_fixture",
            write_legacy=True,
            mutation_reason="OFFLINE_ACCEPTANCE_FIXTURE",
        )
    finally:
        final30_truth._now_utc = original_truth_clock
        final30_mutation_service._now = original_mutation_clock
    storage.write_json(
        "paper_session_state.json",
        {
            "date": today_ist,
            "status": "PAPER_SESSION_RUNNING",
            "session_id": "OFFLINE_FIXTURE",
            "source": "OFFLINE_ACCEPTANCE",
            "source_mode": "OFFLINE_FIXTURE",
            "timestamp": now_iso,
            "updated_at": now_iso,
            "paper_only": True,
            "live_order_enabled": False,
            "allow_live_trading": False,
            "real_broker_order_path_called": False,
            "credentials_printed": False,
        },
    )
    from app.runtime_lifecycle_coordinator import write_auto_approval_state

    write_auto_approval_state(enabled=False, status="STOPPED", reason="default_off")
    return {"symbols": symbols, "ltp_symbols": ltp_symbols, "quote_symbols": sorted(quotes), "candle_symbols": sorted(candle_cache)}


@contextmanager
def isolated_offline_environment():
    original_data = storage.DATA
    original_env = os.environ.get("NSE_OFFLINE_ACCEPTANCE_TEST")
    saved_attrs: list[tuple[Any, str, Any]] = []
    for module_name, attr_names in {
        "app.api_server": ["load_config"],
        "app.config": ["load_config"],
        "app.dhan_market_data": [],
        "app.instruments": ["MASTER_PATH"],
        "app.market_session": ["market_status"],
        "app.paper_broker": ["load_config", "_canonical_final30_entry_status", "_symbol_protection_status"],
        "app.paper_runtime_lifecycle": ["_detect_process_active", "_detect_tmux_active"],
        "app.paper_session_control": ["canonical_paper_session_active", "paper_session_pid_active", "tmux_session_exists"],
        "app.position_monitor": ["entry_blocker", "fast_monitor_health"],
        "app.risk_engine": ["is_halted"],
        "app.runtime_guard": ["legacy_tmux_session_names", "tmux_session_exists"],
        "app.strategy_intelligence": ["load_config", "market_status", "risk_report"],
        "app.universe": ["MASTER_PATH"],
        "app.war_room_os": ["load_config", "market_status", "decision_board"],
    }.items():
        try:
            module = __import__(module_name, fromlist=["_"])
            for attr in attr_names:
                if hasattr(module, attr):
                    saved_attrs.append((module, attr, getattr(module, attr)))
        except Exception:
            continue
    for module_name in ["app.dhan_market_data"]:
        try:
            module = __import__(module_name, fromlist=["_"])
            saved_attrs.append((module.requests, "post", module.requests.post))
        except Exception:
            continue
    import app.strategy_intelligence as strategy_intelligence

    same_candle_cache = strategy_intelligence._SAME_CANDLE_SEEN
    original_same_candle_cache = dict(same_candle_cache)
    with tempfile.TemporaryDirectory(prefix="nse66-offline-") as tmp:
        os.environ["NSE_OFFLINE_ACCEPTANCE_TEST"] = "true"
        try:
            yield Path(tmp)
        finally:
            for module, attr, value in reversed(saved_attrs):
                try:
                    setattr(module, attr, value)
                except Exception:
                    pass
            same_candle_cache.clear()
            same_candle_cache.update(original_same_candle_cache)
            storage.DATA = original_data
            if original_env is None:
                os.environ.pop("NSE_OFFLINE_ACCEPTANCE_TEST", None)
            else:
                os.environ["NSE_OFFLINE_ACCEPTANCE_TEST"] = original_env


def _block_network(*_args, **_kwargs):
    raise RuntimeError("OFFLINE_ACCEPTANCE_BLOCKED_NETWORK_CALL")


def _patch_runtime(cfg, *, now: datetime | None = None):
    now_utc = _utc_clock(now)
    import app.api_server as api
    import app.config as app_config
    import app.dhan_market_data as dhan
    import app.market_session as market_session
    import app.paper_runtime_lifecycle as paper_runtime_lifecycle
    import app.paper_session_control as paper_session_control
    import app.position_monitor as position_monitor
    import app.risk_engine as risk_engine
    import app.runtime_guard as runtime_guard
    import app.strategy_intelligence as si
    import app.war_room_os as wr
    import app.paper_broker as paper_broker

    open_market = {"market_open": True, "session": "OPEN", "calendar_status": "MARKET_OPEN", "market_session_status": "MARKET_OPEN"}
    for module in [api, app_config, paper_broker, si, wr]:
        if hasattr(module, "load_config"):
            module.load_config = lambda cfg=cfg: cfg
    market_session.market_status = lambda: open_market
    si.market_status = lambda: open_market
    wr.market_status = lambda: open_market
    si.risk_report = lambda: {"status": "PASS"}
    si._reset_same_candle_dedup()
    dhan.requests.post = _block_network
    paper_runtime_lifecycle._detect_process_active = lambda: True
    paper_runtime_lifecycle._detect_tmux_active = lambda: True
    paper_session_control.canonical_paper_session_active = lambda: True
    paper_session_control.paper_session_pid_active = lambda: True
    paper_session_control.tmux_session_exists = lambda name: name == paper_session_control.CANONICAL_PAPER_SESSION
    paper_broker._canonical_final30_entry_status = lambda cfg, symbol: {
        "ok": True,
        "status": "FINAL30_TRADE_READY",
        "trading_date": now_utc.astimezone(IST).date().isoformat(),
        "ready_count": cfg.min_trade_ready_final30,
        "minimum": cfg.min_trade_ready_final30,
    }

    def _offline_symbol_protection_status(cfg, candidate):
        symbol = str((candidate or {}).get("symbol") or "").upper()
        cache = storage.read_json("dhan_ltp_cache.json", {}) or {}
        freshness = evaluate_symbol_ltp_freshness(symbol, cache, now=now_utc)
        price = freshness.get("price")
        timestamp = freshness.get("event_timestamp")
        ready = bool(freshness.get("fresh"))
        return {
            "ok": ready,
            "status": "SYMBOL_PROTECTION_READY" if ready else "SYMBOL_PROTECTION_EVIDENCE_UNKNOWN",
            "selected_ltp_source": "OFFLINE_FIXTURE",
            "selected_candle_source": "OFFLINE_FIXTURE",
            "usable_for_entry": ready,
            "usable_for_exit_monitor": ready,
            "ltp": float(price) if price is not None else None,
            "quote_timestamp": timestamp,
            "quote_age_seconds": freshness.get("age_seconds"),
        }

    paper_broker._symbol_protection_status = _offline_symbol_protection_status
    position_monitor.entry_blocker = lambda: {"ok": True, "fast_monitor_status": "READY"}
    position_monitor.fast_monitor_health = lambda market_open=None: {
        "fast_monitor_alive": True,
        "fast_monitor_heartbeat_age_seconds": 0,
        "stale_threshold_seconds": 2,
        "monitor_blocking_new_entries": False,
        "monitor_block_reason": None,
        "open_positions_count": 0,
        "last_checked_positions_count": 0,
        "open_position_symbols_monitored": [],
    }
    runtime_guard.legacy_tmux_session_names = lambda: []
    runtime_guard.tmux_session_exists = lambda name: name == paper_session_control.CANONICAL_PAPER_SESSION
    risk_engine.is_halted = lambda: False
    return open_market


def run_offline_acceptance(
    allow_paper_order: bool = True,
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    now_utc = _utc_clock(now)
    now_iso = now_utc.isoformat()
    cfg = offline_cfg()
    with _offline_candle_clock(now_utc), isolated_offline_environment() as root:
        fixtures = install_offline_fixtures(root, cfg, now=now_utc)
        market = _patch_runtime(cfg, now=now_utc)

        from app import universe
        from app.agent_bridge import approve_candidate_and_execute, create_candidate
        from app.paper_broker import place_order as paper_place_order
        from app.position_manager import update_positions
        from app.risk_engine import validate
        from app.storage import read_json, write_json
        from app.strategy_intelligence import _symbol_scores, evaluate
        import app.war_room_os as wr
        from app.war_room_os import agent_decision_board, agent_vote, paper_auto_approval_start, paper_auto_approval_status

        dynamic = universe.resolve_dynamic_universe(cfg, min_symbols=15, max_symbols=50)
        scores = _symbol_scores(cfg, dynamic["symbols"], dynamic)
        liquidity_rejected = [s for s in scores if s.get("liquidity_status") in {"LOW_CANDLE_VOLUME", "SPREAD_TOO_WIDE", "NO_LTP", "NO_CANDLES"}]
        selection = evaluate({"refresh_market_data": False, "session_id": "OFFLINE"})
        best = selection.get("score_breakdown") or {}
        signal = {
            "symbol": selection.get("selected_symbol"),
            "direction": selection.get("selected_direction"),
            "strategy": selection.get("selected_strategy"),
            "entry_price": best.get("entry_price"),
            "stop_loss": best.get("stop_loss"),
            "target": best.get("target"),
            "confidence": best.get("confidence"),
            "rr": best.get("planned_rr"),
            "change_pct": best.get("change_pct"),
        }
        risk = validate(signal, market, cfg) if selection.get("final_strategy_decision") == "PROCEED" else {"approved": False, "reason": "NO_CANDIDATE"}
        candidate = create_candidate(signal, risk, cfg, metadata={"origin": "OFFLINE_ACCEPTANCE", "strategy_grade": "PAPER_TRADABLE"}) if risk.get("approved") else {}

        from app.runtime_lifecycle_coordinator import write_auto_approval_state

        write_auto_approval_state(enabled=False, status="STOPPED", reason="default_off")
        auto_default = paper_auto_approval_status()

        for name, role, vote_type, verdict in REQUIRED_AGENT_VOTES:
            agent_vote(
                {
                    "agent_name": name,
                    "agent_role": role,
                    "vote_type": vote_type,
                    "verdict": verdict,
                    "decision": verdict,
                    "reason": "offline acceptance approval",
                    "confidence": 95,
                    "timestamp": now_iso,
                    "session_id": "OFFLINE",
                    "phase": "APPROVAL_REVIEW",
                    "candidate_id": candidate.get("candidate_id"),
                    "input_freshness_seconds": 0,
                    "symbol": signal.get("symbol"),
                    "direction": signal.get("direction"),
                    "strategy": signal.get("strategy"),
                }
            )
        write_auto_approval_state(
            enabled=True,
            status="RUNNING",
            reason="offline_agent_consensus_probe",
            allow_fixture_without_session=True,
            extra={"source": "OFFLINE_ACCEPTANCE_FIXTURE"},
        )
        agent_board = agent_decision_board({"calendar_status": "MARKET_OPEN", "provider_status": "OK"})
        write_auto_approval_state(enabled=False, status="STOPPED", reason="default_off")
        if candidate.get("candidate_id"):
            board_fixture = {
                    "session_id": "OFFLINE",
                    "trading_date": now_utc.date().isoformat(),
                    "market_status": "OPEN",
                    "provider_status": "OK",
                    "provider_failure_reason": None,
                    "cache_age_seconds": 0,
                    "cache_ttl_seconds": 180,
                    "fresh_symbols_count": len([s for s in scores if s.get("ltp_available")]),
                    "eligible_symbols_count": len([s for s in scores if s.get("ltp_available") and s.get("candle_ready")]),
                    "missing_ltp_count": len([s for s in scores if not s.get("ltp_available")]),
                    "candle_ready_symbols_count": len([s for s in scores if s.get("candle_ready")]),
                    "candidate_id": candidate.get("candidate_id"),
                    "selected_symbol": signal.get("symbol"),
                    "selected_strategy": signal.get("strategy"),
                    "selected_direction": signal.get("direction"),
                    "final_decision": "CANDIDATE_PENDING_APPROVAL",
                    "no_trade_reason": None,
                    "blocking_rule": "APPROVAL_PENDING",
                    "risk_status": "PASS",
                    "compliance_status": "PASS",
                    "scope_status": "PASS",
                    "capital_verdict": "CAPITAL_PASS",
                    "last_update_timestamp": now_iso,
                    "latest_candidate": candidate,
                    "active_position": False,
                    "open_positions_count": 0,
                }
            write_json("war_room_decision_board.json", board_fixture)
            wr.decision_board = lambda board_fixture=board_fixture: board_fixture

        dry_run = paper_auto_approval_start(dry_run=True)
        order_result = {"status": "SKIPPED"}
        exit_result = {"status": "SKIPPED"}
        if allow_paper_order and candidate.get("candidate_id"):
            order_result = paper_auto_approval_start(offline_test_execute=True)
            approval_result = order_result.get("result") or {}
            order = approval_result.get("order") or {}
            close_price = signal["target"] + 0.5 if signal.get("direction") == "BUY" else signal["target"] - 0.5
            created_position = next(
                (
                    row
                    for row in read_json("positions.json", [])
                    if isinstance(row, dict)
                    and str(row.get("symbol") or "").upper() == str(signal["symbol"]).upper()
                    and str(row.get("status") or "").upper() == "OPEN"
                ),
                {},
            )
            opened_at = _utc_clock(
                datetime.fromisoformat(
                    str(created_position.get("opened_at") or created_position.get("entry_time") or now_iso).replace("Z", "+00:00")
                )
            )
            exit_event = max(now_utc, opened_at)
            exit_received = max(now_utc, exit_event)
            exit_event_iso = exit_event.isoformat()
            exit_received_iso = exit_received.isoformat()
            ltp_cache = read_json("dhan_ltp_cache.json", {}) or {}
            ltp_cache["timestamp"] = exit_received_iso
            ltp_cache.setdefault("price_timestamps", {})[signal["symbol"]] = exit_event_iso
            ltp_cache.setdefault("price_received_timestamps", {})[signal["symbol"]] = exit_received_iso
            ltp_cache.setdefault("price_timestamp_sources", {})[signal["symbol"]] = "OFFLINE_FIXTURE_EVENT_TIME"
            ltp_cache.setdefault("price_timestamp_ambiguous", {})[signal["symbol"]] = False
            ltp_cache.setdefault("prices", {})[signal["symbol"]] = close_price
            write_json("dhan_ltp_cache.json", ltp_cache)
            exit_quote = {
                "symbol": signal["symbol"],
                "price": close_price,
                "source": "OFFLINE_ACCEPTANCE_FIXTURE",
                "event_timestamp": exit_event_iso,
                "received_timestamp": exit_received_iso,
                "event_timestamp_source": "OFFLINE_FIXTURE_EVENT_TIME",
                "event_timestamp_ambiguous": False,
                "evidence_id": f"offline:{signal['symbol']}:{exit_event_iso}:{close_price}",
                "evidence_type": "LTP",
                "freshness": True,
                "disagreement_status": "CONSENSUS_OK",
                "use_allowed_for_normal_exit": True,
                "rejection_reason": None,
            }
            exit_result = update_positions(
                {signal["symbol"]: close_price},
                exit_quotes={signal["symbol"]: exit_quote},
            )

        orders = read_json("orders.json", [])
        positions = read_json("positions.json", [])
        open_positions = [p for p in positions if isinstance(p, dict) and p.get("status") == "OPEN"]
        closed_positions = [p for p in positions if isinstance(p, dict) and p.get("status") == "CLOSED"]
        live_flags = {
            "trading_mode": cfg.trading_mode,
            "live_not_allowed": cfg.trading_mode == "PAPER" and not cfg.allow_live_trading and not cfg.dhan_live_order_enabled,
            "live_order_enabled": cfg.dhan_live_order_enabled,
            "allow_live_trading": cfg.allow_live_trading,
        }
        pass_conditions = [
            len(dynamic.get("symbols", [])) > 6,
            len([s for s in scores if s.get("ltp_available")]) >= 15,
            len([s for s in scores if s.get("candle_ready")]) >= 15,
            selection.get("final_strategy_decision") == "PROCEED",
            bool(best),
            bool(risk.get("approved")),
            bool(candidate.get("candidate_id")),
            not agent_board.get("missing_agents"),
            not agent_board.get("vetoes"),
            dry_run.get("dry_run") is True and bool(dry_run.get("ok")),
            bool(order_result.get("ok")) if allow_paper_order else True,
            len(open_positions) == 0 if allow_paper_order else True,
            bool(closed_positions) if allow_paper_order else True,
            live_flags["live_not_allowed"],
            auto_default.get("status") == "STOPPED",
        ]
        verdict = "OFFLINE_PAPER_PIPELINE_ACCEPTANCE_PASS" if all(pass_conditions) else "OFFLINE_PAPER_PIPELINE_ACCEPTANCE_BLOCKED"
        return {
            "dynamic_universe_status": dynamic.get("source"),
            "symbols_selected": len(dynamic.get("symbols", [])),
            "symbols_evaluated": len(scores),
            "ltp_status": "READY" if len([s for s in scores if s.get("ltp_available")]) >= 15 else "BLOCKED",
            "candle_status": "READY" if len([s for s in scores if s.get("candle_ready")]) >= 15 else "BLOCKED",
            "quote_depth_status": "READY" if len(fixtures["quote_symbols"]) >= 5 else "BLOCKED",
            "liquidity_status": "READY" if len(liquidity_rejected) < len(scores) else "BLOCKED",
            "candidate_status": "READY" if candidate.get("candidate_id") else "BLOCKED",
            "selected_symbol": signal.get("symbol"),
            "selected_strategy": signal.get("strategy"),
            "strategy_score_breakdown": best,
            "agent_status": "APPROVED" if not agent_board.get("missing_agents") and not agent_board.get("vetoes") else "BLOCKED",
            "risk_status": "PASS" if risk.get("approved") else "BLOCKED",
            "compliance_status": "PASS",
            "capital_status": "PASS",
            "paper_order_status": "PLACED" if order_result.get("ok") else "BLOCKED",
            "paper_exit_status": "CLOSED" if closed_positions and not open_positions else "BLOCKED",
            "orders_count": len(orders),
            "closed_positions_count": len(closed_positions),
            "open_positions_count": len(open_positions),
            "paper_auto_approval_default": auto_default.get("status"),
            "paper_auto_approval_dry_run": dry_run,
            "real_broker_order_path_called": False,
            "dhan_calls_attempted": False,
            "live_flags": live_flags,
            "blockers": [] if all(pass_conditions) else [f"condition_{idx}" for idx, ok in enumerate(pass_conditions) if not ok],
            "final_verdict": verdict,
        }
