from __future__ import annotations

from app.startup_coordinator import RepairAction, StartupEvidence, StartupState, decide_startup_state


def _symbols(n: int = 30) -> list[str]:
    return [f"SYM{i:02d}" for i in range(1, n + 1)]


def _evidence(**overrides) -> StartupEvidence:
    data = {
        "trading_date": "2026-07-03",
        "market_phase": "OPEN",
        "market_open": True,
        "trading_mode": "PAPER",
        "live_not_allowed": True,
        "live_order_enabled": False,
        "allow_live_trading": False,
        "real_broker_order_path_called": False,
        "credentials_printed": False,
        "provider_status": "OK",
        "provider_readiness_state": "CORE_DATA_READY",
        "fresh_ltp_count": 30,
        "fresh_candle_count": 30,
        "final30_lock_status": "LOCKED",
        "final30_source_mode": "CURRENT_SNAPSHOT",
        "final30_freshness_class": "CURRENT",
        "final30_current_vs_historical": "CURRENT_TRADING_DAY_TRUTH",
        "final30_can_greenlight_today": True,
        "final30_count": 30,
        "final30_symbols": _symbols(),
        "verified_snapshot_status": "FINAL30_TRADE_DATA_READY",
        "trade_data_status": "FINAL30_TRADE_DATA_READY",
        "trade_data_ready_count": 22,
        "threshold": 20,
        "paper_session_state": "STOPPED",
        "paper_session_source_mode": "CURRENT_SNAPSHOT",
        "paper_session_freshness_class": "CURRENT",
        "paper_session_current_vs_historical": "CURRENT_SESSION_EVIDENCE",
        "paper_session_process_active_now": False,
        "paper_auto_approval_state": "STOPPED",
        "monitor_state": "NO_OPEN_POSITIONS",
        "open_positions": 0,
    }
    data.update(overrides)
    return StartupEvidence(**data)


def test_rehearsal_state_matrix():
    cases = [
        (
            "PRE_MARKET_ARMED",
            _evidence(market_open=False, market_phase="PRE_MARKET", market_open_supervisor_active=True),
            StartupState.PREMARKET_ARMED,
            RepairAction.WAIT_FOR_MARKET_OPEN,
            False,
        ),
        (
            "MARKET_OPEN_PROVIDER_WARMUP",
            _evidence(
                provider_readiness_state="PROVIDER_WARMING_UP",
                fresh_ltp_count=0,
                fresh_candle_count=0,
                final30_lock_status="MISSING",
                final30_count=0,
                final30_symbols=[],
                trade_data_ready_count=0,
                verified_snapshot_status="UNKNOWN",
            ),
            StartupState.PROVIDER_WARMING_UP,
            RepairAction.RUN_PROVIDER_WARMUP,
            False,
        ),
        (
            "FINAL30_NOT_LOCKED",
            _evidence(final30_lock_status="MISSING", final30_count=0, final30_symbols=[]),
            StartupState.FINAL30_DISCOVERY_REQUIRED,
            RepairAction.RUN_FINAL30_DISCOVERY,
            False,
        ),
        (
            "FINAL30_LOCKED_LTP_STALE_CANDLES_FRESH",
            _evidence(fresh_ltp_count=0, missing_ltp_count=30, stale_ltp_count=30, trade_data_ready_count=0),
            StartupState.FINAL30_TRADE_DATA_REPAIR_REQUIRED,
            RepairAction.RUN_FINAL30_LTP_REFRESH,
            False,
        ),
        (
            "FINAL30_LOCKED_LTP_FRESH_CANDLES_MISSING",
            _evidence(fresh_candle_count=0, missing_candle_count=30, trade_data_ready_count=0),
            StartupState.FINAL30_TRADE_DATA_REPAIR_REQUIRED,
            RepairAction.RUN_FINAL30_CANDLE_HYDRATION,
            False,
        ),
        (
            "FINAL30_TRADE_DATA_READY",
            _evidence(),
            StartupState.PAPER_SESSION_START_ALLOWED,
            RepairAction.START_PAPER_SESSION,
            True,
        ),
        (
            "READY_NO_VALID_SETUP",
            _evidence(
                paper_session_state="PAPER_SESSION_NO_VALID_SETUP",
                paper_session_process_active_now=True,
                last_cycle_no_trade_reason="NO_VALID_SETUP",
            ),
            StartupState.SYSTEM_READY_NO_VALID_SETUP,
            RepairAction.NONE,
            False,
        ),
        (
            "OPEN_POSITION_MONITORED",
            _evidence(open_positions=1, monitor_state="FAST_MONITOR_READY"),
            StartupState.POSITION_OPEN_MONITORED,
            RepairAction.BLOCK_NEW_ENTRIES_POSITION_OPEN,
            False,
        ),
        (
            "SESSION_CLOSED_CLEAN",
            _evidence(market_open=False, market_phase="CLOSED", paper_session_state="PAPER_SESSION_STOPPED_MARKET_CLOSED"),
            StartupState.SESSION_CLOSED_CLEAN,
            RepairAction.DO_NOT_START_SESSION_CLOSED,
            False,
        ),
        (
            "TRUE_EXTERNAL_DHAN_LTP_BLOCKER",
            _evidence(
                provider_readiness_state="PROVIDER_AUTH_FAILED",
                provider_error_summary="AUTH_FAILED_OR_IP_BLOCKED",
                fresh_ltp_count=0,
                fresh_candle_count=0,
                trade_data_ready_count=0,
            ),
            StartupState.TRUE_EXTERNAL_PROVIDER_BLOCKER,
            RepairAction.REPORT_EXTERNAL_PROVIDER_BLOCKER,
            False,
        ),
    ]

    for name, evidence, expected_state, expected_repair, can_start in cases:
        decision = decide_startup_state(evidence)
        assert decision.state == expected_state, name
        assert decision.repair_action == expected_repair, name
        assert decision.can_start_session is can_start, name


def test_post_entry_data_degradation_blocks_new_entries_only():
    decision = decide_startup_state(
        _evidence(
            open_positions=1,
            monitor_state="FAST_MONITOR_READY",
            fresh_ltp_count=0,
            fresh_candle_count=0,
            trade_data_ready_count=0,
        )
    )

    assert decision.state == StartupState.POSITION_OPEN_MONITORED
    assert decision.paper_entry_allowed is False
    assert decision.paper_runtime_allowed is True
    assert decision.can_start_session is False
