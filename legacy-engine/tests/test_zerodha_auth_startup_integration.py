from __future__ import annotations

from app.startup_coordinator import (
    StartupEvidence,
    StartupState,
    ZERODHA_AUTH_REQUIRED_ACTION,
    ZERODHA_DESKTOP_AUTH_BLOCKER,
    decide_startup_state,
)


def _ready_evidence(**overrides) -> StartupEvidence:
    base = {
        "market_open": True,
        "market_phase": "MARKET_OPEN",
        "provider_status": "OK",
        "provider_readiness_state": "CORE_DATA_READY",
        "fresh_ltp_count": 30,
        "fresh_candle_count": 30,
        "missing_ltp_count": 0,
        "missing_candle_count": 0,
        "final30_lock_status": "LOCKED",
        "final30_source_mode": "CURRENT_SNAPSHOT",
        "final30_freshness_class": "CURRENT",
        "final30_current_vs_historical": "CURRENT_TRADING_DAY_TRUTH",
        "final30_can_greenlight_today": True,
        "final30_count": 30,
        "trade_data_ready_count": 30,
        "threshold": 20,
        "trade_data_status": "FINAL30_TRADE_DATA_READY",
        "trade_data_blocker": None,
        "paper_session_state": "STOPPED",
        "zerodha_market_data_enabled": True,
        "zerodha_provider_role": "backup",
        "zerodha_auth_required": True,
        "zerodha_auth_action": ZERODHA_DESKTOP_AUTH_BLOCKER,
    }
    base.update(overrides)
    return StartupEvidence(**base)


def test_startup_does_not_globally_block_dhan_only_when_zerodha_backup_expired() -> None:
    decision = decide_startup_state(_ready_evidence(zerodha_require_backup_ready=False))

    assert decision.state == StartupState.PAPER_SESSION_START_ALLOWED
    assert decision.can_start_session is True
    assert f"ZERODHA_AUTH_REQUIRED: next_action={ZERODHA_AUTH_REQUIRED_ACTION}" in decision.warnings


def test_startup_blocks_when_zerodha_backup_required() -> None:
    decision = decide_startup_state(_ready_evidence(zerodha_require_backup_ready=True))

    assert decision.state == StartupState.TRUE_EXTERNAL_PROVIDER_BLOCKER
    assert decision.primary_blocker == ZERODHA_DESKTOP_AUTH_BLOCKER
    assert decision.next_action == ZERODHA_AUTH_REQUIRED_ACTION
    assert "ZERODHA_AUTH_REQUIRED" in decision.blockers
