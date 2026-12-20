from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from app.runtime_truth_graph import (
    GREEN_READY_PAPER_ENTRY_ALLOWED,
    YELLOW_NO_VALID_SETUP,
    BLOCKED_PROVIDER_FAILED,
    BLOCKED_FINAL30_TRADE_DATA_INSUFFICIENT,
    BLOCKED_FAST_MONITOR_STALE,
    BLOCKED_RUNTIME_CONTRADICTION,
    CLOSED_SESSION_NO_NEW_ENTRIES,
    SESSION_CLOSED_CLEAN,
    UNKNOWN_NEEDS_OPERATOR_REVIEW,
    PaperSafetyFacts,
    ProviderFacts,
    Final30Facts,
    PaperSessionFacts,
    StrategyAgentFacts,
    RiskPaperEntryFacts,
    PositionMonitorFacts,
    EodFacts,
    RuntimeContradictionFacts,
    RuntimeTruthGraph,
    _compute_verdict,
    _collect_provider_facts,
    _collect_final30_facts,
    _collect_session_facts,
    _collect_eod_facts,
    collect_truth_graph,
    truth_graph_to_dict,
)


def _make_graph(
    safety: dict[str, Any] | None = None,
    provider: dict[str, Any] | None = None,
    final30: dict[str, Any] | None = None,
    session: dict[str, Any] | None = None,
    strategy: dict[str, Any] | None = None,
    risk: dict[str, Any] | None = None,
    monitor: dict[str, Any] | None = None,
    eod: dict[str, Any] | None = None,
    contradictions: dict[str, Any] | None = None,
) -> RuntimeTruthGraph:
    s = PaperSafetyFacts(**(safety or {}))
    p = ProviderFacts(**(provider or {}))
    f = Final30Facts(**(final30 or {}))
    ses = PaperSessionFacts(**(session or {}))
    st = StrategyAgentFacts(**(strategy or {}))
    r = RiskPaperEntryFacts(**(risk or {}))
    m = PositionMonitorFacts(**(monitor or {}))
    e = EodFacts(**(eod or {}))
    c = RuntimeContradictionFacts(**(contradictions or {}))
    graph = RuntimeTruthGraph(
        safety=s, provider=p, final30=f, session=ses,
        strategy=st, risk=r, monitor=m, eod=e, contradictions=c,
    )
    verdict, reason = _compute_verdict(graph)
    graph.verdict = verdict
    graph.verdict_reason = reason
    return graph


# ======================================================================
# Test 1: All safe facts produce green or no-valid-setup (no crash, logical)
# ======================================================================
def test_safe_facts_green_or_yellow():
    """When all flags are safe and provider ready, Final30 locked, verdict is GREEN."""
    graph = _make_graph(
        safety={
            "trading_mode": "PAPER",
            "LIVE_NOT_ALLOWED": True,
            "live_order_enabled": False,
            "allow_live_trading": False,
            "real_broker_order_path_called": False,
            "credentials_printed": False,
        },
        provider={
            "provider_status": "OK",
            "provider_readiness_state": "CORE_DATA_READY",
            "ltp_count": 30,
            "candle_count": 25,
        },
        final30={
            "lock_status": "LOCKED",
            "count": 30,
            "health": "OK",
        },
        risk={"paper_entry_allowed": True, "safety_blockers": []},
        monitor={"open_positions_count": 0, "monitor_blocking_new_entries": False},
    )
    assert graph.verdict in (GREEN_READY_PAPER_ENTRY_ALLOWED, YELLOW_NO_VALID_SETUP)
    assert graph.safety.LIVE_NOT_ALLOWED is True
    assert graph.safety.live_order_enabled is False


def test_safe_provider_not_ready_is_yellow():
    """Safe flags but provider not ready yields YELLOW."""
    graph = _make_graph(
        safety={
            "trading_mode": "PAPER",
            "LIVE_NOT_ALLOWED": True,
            "live_order_enabled": False,
            "allow_live_trading": False,
            "real_broker_order_path_called": False,
            "credentials_printed": False,
        },
        provider={
            "provider_readiness_state": "PROVIDER_NOT_READY",
        },
        final30={"lock_status": "LOCKED"},
        risk={"paper_entry_allowed": True, "safety_blockers": []},
        monitor={"open_positions_count": 0, "monitor_blocking_new_entries": False},
    )
    assert graph.verdict == YELLOW_NO_VALID_SETUP


def test_order_placed_session_state_counts_active(monkeypatch):
    import app.runtime_truth_graph as rtg

    now = datetime(2026, 6, 23, 4, 30, tzinfo=timezone.utc)

    def fake_read_json(name, default=None):
        if name == "paper_session_state.json":
            return {
                "date": "2026-06-23",
                "status": "PAPER_SESSION_ORDER_PLACED",
                "pid": 123,
                "cycle": 1,
                "runtime_session_id": "PS-TEST",
                "runtime_generation": 4,
                "updated_at": now.isoformat(),
            }
        return default

    monkeypatch.setattr(rtg, "_read_json_read_only", fake_read_json)
    monkeypatch.setattr(rtg, "_now_utc", lambda: now)
    monkeypatch.setattr(
        "app.runtime_lifecycle_coordinator.active_runtime_lease",
        lambda: {
            "active": True,
            "status": "LEASE_ACTIVE",
            "lease": {
                "session_id": "PS-TEST",
                "generation": 4,
                "pid": 123,
                "heartbeat_at": now.isoformat(),
                "cycle": 1,
                "cycle_phase": "COMPLETED",
                "cycle_completed_at": now.isoformat(),
            },
        },
    )
    monkeypatch.setattr(
        "app.runtime_lifecycle_coordinator.stop_fence_status",
        lambda: {"active": False},
    )

    facts = _collect_session_facts()

    assert facts.tmux_session_state == "active"
    assert facts.current_status == "PAPER_SESSION_ORDER_PLACED"
    assert facts.process_active_now is True


# ======================================================================
# Test 2: Provider failed produces BLOCKED_PROVIDER_FAILED
# ======================================================================
def test_provider_failed_blocked():
    graph = _make_graph(
        safety={
            "LIVE_NOT_ALLOWED": True,
            "live_order_enabled": False,
            "allow_live_trading": False,
        },
        provider={"provider_readiness_state": "PROVIDER_FAILED"},
        monitor={"open_positions_count": 0, "monitor_blocking_new_entries": False},
    )
    assert graph.verdict == BLOCKED_PROVIDER_FAILED


def test_provider_auth_failed_blocked():
    graph = _make_graph(
        safety={
            "LIVE_NOT_ALLOWED": True,
            "live_order_enabled": False,
            "allow_live_trading": False,
        },
        provider={"provider_readiness_state": "PROVIDER_AUTH_FAILED"},
        monitor={"open_positions_count": 0, "monitor_blocking_new_entries": False},
    )
    assert graph.verdict == BLOCKED_PROVIDER_FAILED


def test_runtime_contradiction_priority_before_provider_failed():
    graph = _make_graph(
        safety={
            "LIVE_NOT_ALLOWED": True,
            "live_order_enabled": False,
            "allow_live_trading": False,
        },
        provider={"provider_readiness_state": "PROVIDER_FAILED"},
        contradictions={
            "blocking_contradictions": [
                "CONTRADICTION_AUTO_APPROVAL_RUNNING_WITHOUT_SESSION:ENTRY_BLOCKING:test"
            ],
        },
        monitor={"open_positions_count": 0, "monitor_blocking_new_entries": False},
    )
    assert graph.verdict == BLOCKED_RUNTIME_CONTRADICTION


# ======================================================================
# Test 3: Final30 locked but trade data insufficient
# ======================================================================
def test_final30_trade_data_insufficient_blocked():
    graph = _make_graph(
        safety={
            "LIVE_NOT_ALLOWED": True,
            "live_order_enabled": False,
            "allow_live_trading": False,
        },
        provider={"provider_readiness_state": "CORE_DATA_READY"},
        final30={
            "lock_status": "LOCKED",
            "count": 30,
            "blocker": "FINAL30_TRADE_DATA_INSUFFICIENT",
        },
        monitor={"open_positions_count": 0, "monitor_blocking_new_entries": False},
        risk={"paper_entry_allowed": True},
    )
    assert graph.verdict == BLOCKED_FINAL30_TRADE_DATA_INSUFFICIENT


def test_final30_no_data_ready_candidates_blocked():
    graph = _make_graph(
        safety={
            "LIVE_NOT_ALLOWED": True,
            "live_order_enabled": False,
            "allow_live_trading": False,
        },
        provider={"provider_readiness_state": "CORE_DATA_READY"},
        final30={
            "lock_status": "LOCKED",
            "count": 30,
            "blocker": "NO_DATA_READY_CANDIDATES",
        },
        monitor={"open_positions_count": 0, "monitor_blocking_new_entries": False},
        risk={"paper_entry_allowed": True},
    )
    assert graph.verdict == BLOCKED_FINAL30_TRADE_DATA_INSUFFICIENT


def test_final30_raw_trade_data_collected_blocks_false_green(monkeypatch):
    symbols = [f"SYM{i}" for i in range(30)]
    now = datetime(2026, 6, 23, 4, 30, tzinfo=timezone.utc)

    def fake_read_json(name, default):
        if name == "final_30_today.json":
            return {
                "date": "2026-06-23",
                "final_30_lock_status": "LOCKED",
                "final_30_count": 30,
                "current_tradable_universe_source": "FINAL30_LOCKED",
                "final_30_health": "HEALTHY",
                "final_30_symbols": symbols,
            }
        if name in {"dhan_ltp_cache.json", "dhan_candle_cache.json", "market_snapshots.json"}:
            return {} if name != "market_snapshots.json" else []
        return default

    monkeypatch.setattr("app.runtime_truth_graph._today_ist", lambda: "2026-06-23")
    monkeypatch.setattr("app.runtime_truth_graph._now_utc", lambda: now)
    monkeypatch.setattr("app.runtime_truth_graph._read_json_read_only", fake_read_json)
    monkeypatch.setattr("app.trade_data_readiness._now_utc", lambda: now)

    final30 = _collect_final30_facts(cfg=object())
    graph = _make_graph(
        safety={
            "LIVE_NOT_ALLOWED": True,
            "live_order_enabled": False,
            "allow_live_trading": False,
            "real_broker_order_path_called": False,
            "credentials_printed": False,
        },
        provider={"provider_status": "OK", "provider_readiness_state": "CORE_DATA_READY"},
        final30=final30.__dict__,
        monitor={"open_positions_count": 0, "monitor_blocking_new_entries": False},
        risk={"paper_entry_allowed": True},
    )

    assert final30.trade_data_ready_count == 0
    assert final30.missing_candle_count == 30
    assert final30.stale_candle_count == 0
    assert graph.verdict == BLOCKED_FINAL30_TRADE_DATA_INSUFFICIENT


def test_final30_reader_uses_per_symbol_ltp_timestamps(monkeypatch):
    from datetime import datetime, timedelta, timezone

    symbols = [f"SYM{i}" for i in range(30)]
    now = datetime(2026, 6, 23, 4, 30, tzinfo=timezone.utc)
    old = now - timedelta(minutes=20)

    def fake_read_json(name, default):
        if name == "final_30_today.json":
            return {
                "date": "2026-06-23",
                "final_30_lock_status": "LOCKED",
                "final_30_count": 30,
                "current_tradable_universe_source": "FINAL30_LOCKED",
                "final_30_health": "HEALTHY",
                "final_30_symbols": symbols,
            }
        if name == "dhan_ltp_cache.json":
            return {
                "timestamp": old.isoformat(),
                "prices": {symbol: 100 + idx for idx, symbol in enumerate(symbols)},
                "price_timestamps": {symbol: now.isoformat() for symbol in symbols},
                "price_received_timestamps": {symbol: now.isoformat() for symbol in symbols},
                "price_timestamp_sources": {symbol: "OFFLINE_FIXTURE_EVENT_TIME" for symbol in symbols},
                "price_timestamp_ambiguous": {symbol: False for symbol in symbols},
            }
        if name == "dhan_candle_cache.json":
            return {
                symbol: {
                    "fetched_at": now.isoformat(),
                    "interval": "1minute",
                    "candles": [
                        {
                            "timestamp": (now - timedelta(minutes=1 + offset)).isoformat(),
                            "interval": "1minute",
                            "open": 1,
                            "high": 2,
                            "low": 1,
                            "close": 2,
                        }
                        for offset in range(5)
                    ],
                }
                for symbol in symbols
            }
        if name == "market_snapshots.json":
            return []
        return default

    monkeypatch.setattr("app.runtime_truth_graph._today_ist", lambda: "2026-06-23")
    monkeypatch.setattr("app.runtime_truth_graph._now_utc", lambda: now)
    monkeypatch.setattr("app.runtime_truth_graph._read_json_read_only", fake_read_json)
    monkeypatch.setattr("app.trade_data_readiness._now_utc", lambda: now)

    final30 = _collect_final30_facts(cfg=object())

    assert final30.trade_data_status == "FINAL30_TRADE_DATA_READY"
    assert final30.trade_data_ready_count == 30


def test_provider_failed_with_locked_final30_insufficient_stays_on_final30_path():
    graph = _make_graph(
        safety={
            "LIVE_NOT_ALLOWED": True,
            "live_order_enabled": False,
            "allow_live_trading": False,
        },
        provider={"provider_readiness_state": "PROVIDER_FAILED"},
        final30={
            "lock_status": "LOCKED",
            "count": 30,
            "trade_data_status": "FINAL30_NOT_TRADE_READY",
            "trade_data_ready_count": 0,
            "min_trade_ready_final30": 20,
            "blocker": "NO_DATA_READY_CANDIDATES",
        },
        monitor={"open_positions_count": 0, "monitor_blocking_new_entries": False},
        risk={"paper_entry_allowed": False},
    )

    assert graph.verdict == BLOCKED_FINAL30_TRADE_DATA_INSUFFICIENT


def test_final30_minor_bad_symbols_do_not_block_when_threshold_met():
    graph = _make_graph(
        safety={
            "trading_mode": "PAPER",
            "LIVE_NOT_ALLOWED": True,
            "live_order_enabled": False,
            "allow_live_trading": False,
            "real_broker_order_path_called": False,
            "credentials_printed": False,
        },
        provider={
            "provider_status": "OK",
            "provider_readiness_state": "CORE_DATA_READY",
            "candle_count": 28,
            "candle_missing_count": 2,
            "candle_stale_count": 0,
        },
        final30={
            "lock_status": "LOCKED",
            "count": 30,
            "health": "OK",
            "trade_data_status": "FINAL30_TRADE_DATA_READY",
            "trade_data_ready_count": 28,
            "min_trade_ready_final30": 20,
            "missing_candle_count": 2,
            "stale_candle_count": 0,
        },
        monitor={"open_positions_count": 0, "monitor_blocking_new_entries": False},
        risk={"paper_entry_allowed": True, "safety_blockers": []},
        eod={"session_closed_clean": False},
    )

    assert graph.verdict == GREEN_READY_PAPER_ENTRY_ALLOWED


# ======================================================================
# Test 4: Runtime contradiction produces BLOCKED_RUNTIME_CONTRADICTION
# ======================================================================
def test_runtime_contradiction_blocked():
    graph = _make_graph(
        safety={
            "LIVE_NOT_ALLOWED": True,
            "live_order_enabled": False,
            "allow_live_trading": False,
        },
        provider={"provider_readiness_state": "CORE_DATA_READY"},
        contradictions={
            "blocking_contradictions": [
                "CONTRADICTION_AUTO_APPROVAL_RUNNING_WITHOUT_SESSION:ENTRY_BLOCKING:test"
            ],
        },
        monitor={"open_positions_count": 0, "monitor_blocking_new_entries": False},
        risk={"paper_entry_allowed": True},
    )
    assert graph.verdict == BLOCKED_RUNTIME_CONTRADICTION


def test_live_flags_unsafe_contradiction():
    """Live flags disabled remains required for green."""
    graph = _make_graph(
        safety={
            "LIVE_NOT_ALLOWED": False,
            "live_order_enabled": True,
            "allow_live_trading": False,
        },
        provider={"provider_readiness_state": "CORE_DATA_READY"},
        monitor={"open_positions_count": 0, "monitor_blocking_new_entries": False},
        risk={"paper_entry_allowed": True},
    )
    assert graph.verdict == BLOCKED_RUNTIME_CONTRADICTION


def test_live_safety_priority_before_closed_session():
    graph = _make_graph(
        safety={
            "LIVE_NOT_ALLOWED": False,
            "live_order_enabled": False,
            "allow_live_trading": False,
        },
        eod={"session_closed_clean": True},
        monitor={"open_positions_count": 0, "monitor_blocking_new_entries": False},
    )
    assert graph.verdict == BLOCKED_RUNTIME_CONTRADICTION


# ======================================================================
# Test 5: Closed session produces CLOSED_SESSION_NO_NEW_ENTRIES
# ======================================================================
def test_closed_session():
    graph = _make_graph(
        safety={
            "LIVE_NOT_ALLOWED": True,
            "live_order_enabled": False,
            "allow_live_trading": False,
        },
        eod={"session_closed_clean": True},
    )
    assert graph.verdict == CLOSED_SESSION_NO_NEW_ENTRIES
    assert graph.verdict == "SESSION_CLOSED_CLEAN"
    assert SESSION_CLOSED_CLEAN == "SESSION_CLOSED_CLEAN"


def test_closed_session_suspended_auto_approval_clean():
    graph = _make_graph(
        safety={
            "LIVE_NOT_ALLOWED": True,
            "live_order_enabled": False,
            "allow_live_trading": False,
            "real_broker_order_path_called": False,
            "credentials_printed": False,
        },
        provider={"provider_status": "OK", "provider_readiness_state": "CORE_DATA_READY"},
        final30={"lock_status": "LOCKED", "count": 30, "health": "OK"},
        session={"tmux_session_state": "inactive", "current_status": "SESSION_CLOSED_CLEAN"},
        risk={"paper_entry_allowed": False, "safety_blockers": ["SUSPENDED_CLOSED_SESSION"]},
        monitor={"open_positions_count": 0, "monitor_blocking_new_entries": False},
        eod={"session_closed_clean": True},
        contradictions={"blocking_contradictions": [], "warning_contradictions": []},
    )
    assert graph.verdict == CLOSED_SESSION_NO_NEW_ENTRIES
    assert "AUTO_APPROVAL_RUNNING_WITHOUT_SESSION" not in graph.verdict_reason


def test_closed_session_overrides_post_close_final30_repair_blocker():
    graph = _make_graph(
        safety={
            "LIVE_NOT_ALLOWED": True,
            "live_order_enabled": False,
            "allow_live_trading": False,
            "real_broker_order_path_called": False,
            "credentials_printed": False,
        },
        provider={"provider_status": "NO_DATA", "provider_readiness_state": "PROVIDER_NOT_READY"},
        final30={
            "lock_status": "LOCKED",
            "count": 30,
            "trade_data_status": "FINAL30_NOT_TRADE_READY",
            "trade_data_ready_count": 0,
            "min_trade_ready_final30": 20,
            "missing_candle_count": 30,
            "blocker": "NO_DATA_READY_CANDIDATES",
        },
        risk={"paper_entry_allowed": False, "safety_blockers": ["NO_DATA_READY_CANDIDATES", "SESSION_CLOSED"]},
        monitor={"open_positions_count": 0, "monitor_blocking_new_entries": False},
        eod={"session_closed_clean": True},
        contradictions={"blocking_contradictions": [], "warning_contradictions": []},
    )

    assert graph.verdict == CLOSED_SESSION_NO_NEW_ENTRIES
    assert graph.verdict_reason == "session_closed_clean"


def test_stopped_operator_during_market_open_is_not_session_closed(monkeypatch):
    now = datetime(2026, 7, 2, 5, 30, tzinfo=timezone.utc)

    def fake_read_json(name, default):
        if name == "paper_session_state.json":
            return {
                "status": "PAPER_SESSION_STOPPED_OPERATOR",
                "last_cycle": {
                    "no_new_entries_after": "15:10",
                    "force_exit_after": "15:20",
                },
            }
        if name == "positions.json":
            return []
        return default

    monkeypatch.setattr("app.runtime_truth_graph._read_json_read_only", fake_read_json)
    monkeypatch.setattr("app.runtime_truth_graph._market_open_for_eod", lambda cfg=None: True)
    monkeypatch.setattr("app.runtime_truth_graph._now_utc", lambda: now)

    eod = _collect_eod_facts(
        SimpleNamespace(
            dhan_exchange_segment="NSE_EQ",
            nse_no_new_entries_after_ist="15:10",
            nse_force_exit_after_ist="15:20",
        )
    )
    graph = _make_graph(
        safety={
            "LIVE_NOT_ALLOWED": True,
            "live_order_enabled": False,
            "allow_live_trading": False,
            "real_broker_order_path_called": False,
            "credentials_printed": False,
        },
        provider={"provider_status": "OK", "provider_readiness_state": "CORE_DATA_READY"},
        final30={
            "lock_status": "LOCKED",
            "count": 30,
            "health": "HEALTHY",
            "trade_data_status": "FINAL30_NOT_TRADE_READY",
            "trade_data_ready_count": 0,
            "min_trade_ready_final30": 20,
            "blocker": "NO_DATA_READY_CANDIDATES",
        },
        monitor={"open_positions_count": 0, "monitor_blocking_new_entries": False},
        risk={"paper_entry_allowed": False, "safety_blockers": ["NO_DATA_READY_CANDIDATES"]},
        eod=eod.__dict__,
    )

    assert eod.session_closed_clean is False
    assert graph.verdict == BLOCKED_FINAL30_TRADE_DATA_INSUFFICIENT


def test_current_supervisor_clean_close_overrides_stale_paper_cycle(monkeypatch):
    now = datetime.now(timezone.utc)

    def fake_read_json(name, default):
        if name == "paper_session_state.json":
            return {
                "updated_at": "2026-01-01T00:00:00+00:00",
                "status": "PAPER_SESSION_RUNNING",
            }
        if name == "market_open_supervisor_state.json":
            return {
                "timestamp": now.isoformat(),
                "phase": "SESSION_CLOSED_CLEAN",
                "status": "SESSION_CLOSED_CLEAN",
                "open_positions_count": 0,
                "paper_exit_attention_required": False,
            }
        if name == "positions.json":
            return []
        return default

    monkeypatch.setattr("app.runtime_truth_graph._read_json_read_only", fake_read_json)
    monkeypatch.setattr("app.runtime_truth_graph._market_open_for_eod", lambda cfg=None: False)
    monkeypatch.setattr("app.runtime_truth_graph._now_utc", lambda: now)

    eod = _collect_eod_facts(SimpleNamespace())

    assert eod.session_closed_clean is True
    assert eod.close_authority == "market_open_supervisor_state.json"
    assert eod.zero_position_evidence is True


def test_partial_provider_is_green_only_with_current_locked_final30_authority():
    today = datetime.now(ZoneInfo("Asia/Kolkata")).date().isoformat()
    graph = _make_graph(
        safety={
            "trading_mode": "PAPER",
            "LIVE_NOT_ALLOWED": True,
            "live_order_enabled": False,
            "allow_live_trading": False,
        },
        provider={
            "provider_status": "OK",
            "provider_readiness_state": "PROVIDER_PARTIAL_READY",
            "ltp_count": 26,
            "candle_count": 26,
        },
        final30={
            "lock_status": "LOCKED",
            "count": 30,
            "trading_date": today,
            "freshness_class": "CURRENT",
            "trade_data_status": "FINAL30_TRADE_DATA_READY",
            "trade_data_ready_count": 26,
            "min_trade_ready_final30": 20,
            "can_greenlight_today": True,
            "bad_symbols": [
                {"symbol": "STALE1", "reason": "LTP_STALE"},
                {"symbol": "STALE2", "reason": "CANDLE_STALE"},
            ],
        },
        risk={"paper_entry_allowed": True, "safety_blockers": []},
        monitor={"open_positions_count": 0, "monitor_blocking_new_entries": False},
    )

    assert graph.verdict == GREEN_READY_PAPER_ENTRY_ALLOWED
    assert graph.provider.provider_readiness_state == "PROVIDER_PARTIAL_READY"
    assert graph.provider.degraded_warnings == ["PROVIDER_PARTIAL_READY_FINAL30_THRESHOLD_SATISFIED"]
    assert graph.provider.partial_entry_authority["excluded_symbols"] == ["STALE1", "STALE2"]
    assert graph.provider.partial_entry_authority["full_provider_health_claimed"] is False


def test_partial_provider_transport_failure_is_hard_blocked():
    today = datetime.now(ZoneInfo("Asia/Kolkata")).date().isoformat()
    graph = _make_graph(
        safety={"trading_mode": "PAPER", "LIVE_NOT_ALLOWED": True},
        provider={
            "provider_readiness_state": "PROVIDER_PARTIAL_READY",
            "provider_blocker_class": "TRANSPORT_CONNECTION_DOWN",
        },
        final30={
            "lock_status": "LOCKED",
            "count": 30,
            "trading_date": today,
            "freshness_class": "CURRENT",
            "trade_data_status": "FINAL30_TRADE_DATA_READY",
            "trade_data_ready_count": 26,
            "min_trade_ready_final30": 20,
        },
        risk={"paper_entry_allowed": True},
    )

    assert graph.verdict == BLOCKED_PROVIDER_FAILED


def test_stale_required_candles_remain_final30_blocker():
    graph = _make_graph(
        safety={"trading_mode": "PAPER", "LIVE_NOT_ALLOWED": True},
        provider={"provider_readiness_state": "PROVIDER_PARTIAL_READY"},
        final30={
            "lock_status": "LOCKED",
            "count": 30,
            "trade_data_status": "FINAL30_DATA_PARTIAL",
            "trade_data_ready_count": 19,
            "min_trade_ready_final30": 20,
            "stale_candle_count": 11,
            "blocker": "FINAL30_TRADE_DATA_INSUFFICIENT",
        },
        risk={"paper_entry_allowed": False},
    )

    assert graph.verdict == BLOCKED_FINAL30_TRADE_DATA_INSUFFICIENT


# ======================================================================
# Test 6: Open positions with stale fast monitor
# ======================================================================
def test_stale_fast_monitor_blocked():
    graph = _make_graph(
        safety={
            "LIVE_NOT_ALLOWED": True,
            "live_order_enabled": False,
            "allow_live_trading": False,
        },
        provider={"provider_readiness_state": "CORE_DATA_READY"},
        monitor={
            "open_positions_count": 2,
            "monitor_blocking_new_entries": True,
            "monitor_block_reason": "FAST_MONITOR_STALE",
        },
        final30={"lock_status": "LOCKED"},
        risk={"paper_entry_allowed": True},
    )
    assert graph.verdict == BLOCKED_FAST_MONITOR_STALE


def test_provider_ok_but_stale_candles_not_green():
    graph = _make_graph(
        safety={
            "trading_mode": "PAPER",
            "LIVE_NOT_ALLOWED": True,
            "live_order_enabled": False,
            "allow_live_trading": False,
            "real_broker_order_path_called": False,
            "credentials_printed": False,
        },
        provider={
            "provider_status": "OK",
            "provider_readiness_state": "CORE_DATA_READY",
            "candle_count": 27,
            "candle_missing_count": 0,
            "candle_stale_count": 3,
        },
        final30={"lock_status": "LOCKED", "count": 30, "health": "OK"},
        monitor={"open_positions_count": 0, "monitor_blocking_new_entries": False},
        risk={"paper_entry_allowed": True, "safety_blockers": []},
        eod={"session_closed_clean": False},
    )
    assert graph.verdict == YELLOW_NO_VALID_SETUP


def test_provider_facts_use_hardened_provider_snapshot(monkeypatch):
    def fake_provider_snapshot(_cfg=None):
        return {
            "provider_status": "OK",
            "provider_readiness_state": "PROVIDER_WARMING_UP",
            "fresh_ltp_count": 6,
            "fresh_candle_count": 0,
            "missing_candle_count": 6,
            "cache_stale": True,
            "blocker": "PROVIDER_WARMING_UP",
        }

    monkeypatch.setattr("app.provider_readiness.provider_snapshot", fake_provider_snapshot)

    facts = _collect_provider_facts(cfg=object())

    assert facts.provider_readiness_state == "PROVIDER_WARMING_UP"
    assert facts.ltp_count == 6
    assert facts.candle_count == 0
    assert facts.candle_missing_count == 6
    assert facts.provider_blocker_class == "PROVIDER_WARMING_UP"


def test_provider_facts_pass_locked_final30_symbols(monkeypatch):
    captured: dict[str, Any] = {}

    def fake_provider_snapshot(_cfg=None, symbols=None):
        captured["symbols"] = symbols
        return {
            "provider_status": "OK",
            "provider_readiness_state": "CORE_DATA_READY",
            "fresh_ltp_count": 2,
            "fresh_candle_count": 2,
            "final30_count": 2,
        }

    def fake_read_json(name, default):
        if name == "final_30_today.json":
            return {
                "date": "2026-06-23",
                "final_30_lock_status": "LOCKED",
                "final_30_symbols": ["INFY", "TCS"],
            }
        return default

    monkeypatch.setattr("app.provider_readiness.provider_snapshot", fake_provider_snapshot)
    monkeypatch.setattr("app.runtime_truth_graph._today_ist", lambda: "2026-06-23")
    monkeypatch.setattr("app.runtime_truth_graph._read_json_read_only", fake_read_json)

    facts = _collect_provider_facts(cfg=object())

    assert captured["symbols"] == ["INFY", "TCS"]
    assert facts.provider_readiness_state == "CORE_DATA_READY"


def test_provider_core_ready_with_zero_fresh_snapshot_does_not_become_green(monkeypatch):
    def fake_provider_snapshot(_cfg=None):
        return {
            "provider_status": "OK",
            "provider_readiness_state": "PROVIDER_WARMING_UP",
            "fresh_ltp_count": 0,
            "fresh_candle_count": 0,
            "missing_candle_count": 30,
            "blocker": "PROVIDER_WARMING_UP",
        }

    monkeypatch.setattr("app.provider_readiness.provider_snapshot", fake_provider_snapshot)

    provider = _collect_provider_facts(cfg=object())
    graph = _make_graph(
        safety={
            "trading_mode": "PAPER",
            "LIVE_NOT_ALLOWED": True,
            "live_order_enabled": False,
            "allow_live_trading": False,
            "real_broker_order_path_called": False,
            "credentials_printed": False,
        },
        provider=provider.__dict__,
        final30={"lock_status": "LOCKED", "count": 30, "health": "OK"},
        monitor={"open_positions_count": 0, "monitor_blocking_new_entries": False},
        risk={"paper_entry_allowed": True, "safety_blockers": []},
    )

    assert graph.verdict != GREEN_READY_PAPER_ENTRY_ALLOWED
    assert graph.verdict == YELLOW_NO_VALID_SETUP


# ======================================================================
# Test 7: Missing data files do not crash
# ======================================================================
def test_missing_data_files_no_crash():
    """collect_truth_graph should not crash when data files are missing."""
    from app import storage
    import tempfile, os

    original_data = storage.DATA

    with tempfile.TemporaryDirectory() as tmp:
        storage.DATA = type(storage.DATA)(tmp) if hasattr(storage.DATA, "__class__") else tmp
        try:
            graph = collect_truth_graph()
            assert graph is not None
            assert graph.verdict in (
                GREEN_READY_PAPER_ENTRY_ALLOWED, YELLOW_NO_VALID_SETUP,
                BLOCKED_PROVIDER_FAILED, BLOCKED_FINAL30_TRADE_DATA_INSUFFICIENT,
                BLOCKED_FAST_MONITOR_STALE, BLOCKED_RUNTIME_CONTRADICTION,
                CLOSED_SESSION_NO_NEW_ENTRIES, UNKNOWN_NEEDS_OPERATOR_REVIEW,
            )
            assert graph.verdict_reason != "" or graph.verdict == UNKNOWN_NEEDS_OPERATOR_REVIEW
        finally:
            storage.DATA = original_data


# ======================================================================
# Test 8: Live flags disabled remain required for green
# ======================================================================
def test_live_flags_required_for_green():
    """Every combination of unsafe live flags must prevent GREEN."""
    unsafe_cases = [
        {"LIVE_NOT_ALLOWED": False},
        {"live_order_enabled": True},
        {"allow_live_trading": True},
        {"real_broker_order_path_called": True},
        {"credentials_printed": True},
    ]
    for flags in unsafe_cases:
        safety_defaults = {
            "trading_mode": "PAPER",
            "LIVE_NOT_ALLOWED": True,
            "live_order_enabled": False,
            "allow_live_trading": False,
            "real_broker_order_path_called": False,
            "credentials_printed": False,
        }
        safety_defaults.update(flags)
        graph = _make_graph(
            safety=safety_defaults,
            provider={"provider_readiness_state": "CORE_DATA_READY"},
            final30={"lock_status": "LOCKED", "count": 30, "health": "OK"},
            monitor={"open_positions_count": 0, "monitor_blocking_new_entries": False},
            risk={"paper_entry_allowed": True, "safety_blockers": []},
            eod={"session_closed_clean": False},
        )
        assert graph.verdict != GREEN_READY_PAPER_ENTRY_ALLOWED, f"Flags {flags} should not produce GREEN"


# ======================================================================
# Test 9: Final verdict is deterministic
# ======================================================================
def test_verdict_deterministic():
    """Same inputs always produce the same verdict."""
    safety = {
        "trading_mode": "PAPER",
        "LIVE_NOT_ALLOWED": True,
        "live_order_enabled": False,
        "allow_live_trading": False,
        "real_broker_order_path_called": False,
        "credentials_printed": False,
    }
    provider = {"provider_readiness_state": "CORE_DATA_READY"}
    final30 = {"lock_status": "LOCKED", "count": 30, "health": "OK"}
    monitor = {"open_positions_count": 0, "monitor_blocking_new_entries": False}
    risk = {"paper_entry_allowed": True, "safety_blockers": []}
    eod = {"session_closed_clean": False}

    results = []
    for _ in range(5):
        g = _make_graph(
            safety=safety, provider=provider, final30=final30,
            monitor=monitor, risk=risk, eod=eod,
        )
        results.append(g.verdict)

    assert all(v == results[0] for v in results)


# ======================================================================
# Test 10: truth_graph_to_dict is safe, has all keys
# ======================================================================
def test_truth_graph_to_dict_structure():
    graph = _make_graph(
        safety={"LIVE_NOT_ALLOWED": True, "live_order_enabled": False, "allow_live_trading": False},
        provider={"provider_readiness_state": "PROVIDER_NOT_READY"},
        final30={"lock_status": "NOT_LOCKED"},
        monitor={"open_positions_count": 0, "monitor_blocking_new_entries": False},
    )
    d = truth_graph_to_dict(graph)
    assert "verdict" in d
    assert "safety" in d
    assert "provider" in d
    assert "final30" in d
    assert "session" in d
    assert "strategy" in d
    assert "risk_paper_entry" in d
    assert "position_monitor" in d
    assert "eod" in d
    assert "contradictions" in d

    assert d["safety"]["LIVE_NOT_ALLOWED"] is True
    assert d["provider"]["provider_readiness_state"] == "PROVIDER_NOT_READY"


# ======================================================================
# Test 11: Safety blockers carry through
# ======================================================================
def test_safety_blockers_in_risk():
    graph = _make_graph(
        safety={
            "LIVE_NOT_ALLOWED": True,
            "live_order_enabled": False,
            "allow_live_trading": False,
        },
        risk={"paper_entry_allowed": False, "safety_blockers": ["SOME_BLOCKER"]},
        monitor={"open_positions_count": 0, "monitor_blocking_new_entries": False},
    )
    assert graph.risk.paper_entry_allowed is False
    assert "SOME_BLOCKER" in graph.risk.safety_blockers


# ======================================================================
# Test 12: Contradiction warnings do not block
# ======================================================================
def test_contradiction_warnings_non_blocking():
    graph = _make_graph(
        safety={
            "LIVE_NOT_ALLOWED": True,
            "live_order_enabled": False,
            "allow_live_trading": False,
        },
        provider={"provider_readiness_state": "CORE_DATA_READY"},
        final30={"lock_status": "LOCKED", "count": 30, "health": "OK"},
        monitor={"open_positions_count": 0, "monitor_blocking_new_entries": False},
        risk={"paper_entry_allowed": True},
        contradictions={
            "blocking_contradictions": [],
            "warning_contradictions": ["SOME_WARNING:WARNING:test"],
        },
    )
    assert graph.verdict == GREEN_READY_PAPER_ENTRY_ALLOWED


@pytest.mark.allow_subprocess("multiprocessing")
def test_runtime_truth_script_accepts_json_flag(monkeypatch, capsys):
    from scripts import runtime_truth

    graph = RuntimeTruthGraph(verdict=YELLOW_NO_VALID_SETUP, verdict_reason="test")
    monkeypatch.setattr(runtime_truth, "collect_truth_graph", lambda: graph)
    monkeypatch.setattr(
        runtime_truth,
        "truth_graph_to_dict",
        lambda received: {"verdict": received.verdict, "verdict_reason": received.verdict_reason},
    )

    assert runtime_truth.main(["--json"]) == 0
    out = capsys.readouterr().out
    assert '"verdict": "YELLOW_NO_VALID_SETUP"' in out
