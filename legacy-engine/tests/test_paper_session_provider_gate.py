from __future__ import annotations

from datetime import datetime
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from app.provider_readiness import (
    provider_entry_block_reasons,
    provider_trading_ready,
    provider_usable_for_validation,
)
from scripts.paper_session_loop import _provider_hard_block, _provider_block_reasons


def test_provider_entry_gate_blocks_validation_only_partial_ready():
    report = {"provider_readiness_state": "PROVIDER_PARTIAL_READY", "provider_trading_ready": False}

    assert provider_usable_for_validation("PROVIDER_PARTIAL_READY") is True
    assert provider_trading_ready("PROVIDER_PARTIAL_READY") is False
    assert "PROVIDER_PARTIAL_READY" in provider_entry_block_reasons(report)
    assert _provider_hard_block(report) is True


def test_provider_entry_gate_blocks_not_ready_states():
    for state in [
        "PROVIDER_NOT_READY",
        "PROVIDER_WARMING_UP",
        "PROVIDER_RATE_LIMITED",
        "PROVIDER_AUTH_FAILED",
        "PROVIDER_FAILED",
        "PROVIDER_STALE_CACHE_ONLY",
        "PROVIDER_CACHE_ONLY",
    ]:
        report = {"provider_readiness_state": state}
        assert _provider_hard_block(report) is True, state
        assert provider_entry_block_reasons(report), state


def test_provider_entry_gate_blocks_data_status_not_ready_even_if_status_is_ok():
    report = {
        "provider_status": "OK",
        "data_ready_for_paper_cycle": False,
        "usable_for_strategy": False,
        "reason": "DATA_NOT_READY_CANDLES",
    }

    reasons = _provider_block_reasons(report)

    assert _provider_hard_block(report) is True
    assert "DATA_NOT_READY_FOR_PAPER_CYCLE" in reasons
    assert "DATA_NOT_USABLE_FOR_STRATEGY" in reasons


def test_provider_entry_gate_blocks_stale_previous_core_green_label():
    report = {
        "provider_readiness_state": "PROVIDER_WARMING_UP",
        "provider_error_summary": "CACHE_STALE_PREVIOUS_CORE_DATA_READY",
    }

    reasons = provider_entry_block_reasons(report)

    assert "CACHE_STALE_PREVIOUS_CORE_DATA_READY" in reasons
    assert _provider_hard_block(report) is True


def test_provider_entry_gate_allows_core_data_ready():
    report = {
        "provider_readiness_state": "CORE_DATA_READY",
        "provider_trading_ready": True,
        "data_ready_for_paper_cycle": True,
        "usable_for_strategy": True,
        "cooldown_active": False,
    }

    assert provider_entry_block_reasons(report) == []
    assert _provider_hard_block(report) is False


def _current_final30(*, ready: int = 26, status: str = "FINAL30_TRADE_DATA_READY"):
    return {
        "trading_date": datetime.now(ZoneInfo("Asia/Kolkata")).date().isoformat(),
        "freshness_class": "CURRENT",
        "final_30_lock_status": "LOCKED",
        "final30_trade_data_status": status,
        "trade_data_ready_count": ready,
        "min_trade_ready_final30": 20,
        "bad_symbols": [{"symbol": "STALE1", "reason": "LTP_STALE"}],
    }


def _paper_cfg():
    return SimpleNamespace(
        trading_mode="PAPER",
        allow_live_trading=False,
        dhan_live_order_enabled=False,
    )


def test_partial_provider_is_non_blocking_only_with_authoritative_final30_threshold():
    report = {
        "provider_status": "OK",
        "provider_readiness_state": "PROVIDER_PARTIAL_READY",
        "provider_trading_ready": False,
        "data_ready_for_paper_cycle": False,
        "usable_for_strategy": False,
    }

    reasons = _provider_block_reasons(
        report,
        final30_maintenance={"preflight": _current_final30(ready=26)},
        cfg=_paper_cfg(),
    )

    assert reasons == []
    assert provider_trading_ready(report["provider_readiness_state"]) is False


def test_partial_provider_remains_blocking_below_configured_threshold():
    reasons = _provider_block_reasons(
        {"provider_readiness_state": "PROVIDER_PARTIAL_READY"},
        final30_maintenance={"preflight": _current_final30(ready=19)},
        cfg=_paper_cfg(),
    )

    assert "PROVIDER_PARTIAL_READY" in reasons


def test_partial_provider_remains_blocking_when_threshold_metadata_is_missing():
    authority = _current_final30(ready=26)
    authority.pop("min_trade_ready_final30")

    reasons = _provider_block_reasons(
        {"provider_readiness_state": "PROVIDER_PARTIAL_READY"},
        final30_maintenance={"preflight": authority},
        cfg=_paper_cfg(),
    )

    assert "PROVIDER_PARTIAL_READY" in reasons


def test_partial_provider_transport_failure_remains_blocking():
    reasons = _provider_block_reasons(
        {
            "provider_readiness_state": "PROVIDER_PARTIAL_READY",
            "transport_ok": False,
            "provider_error_summary": "TRANSPORT_CONNECTION_DOWN",
        },
        final30_maintenance={"preflight": _current_final30()},
        cfg=_paper_cfg(),
    )

    assert reasons


def test_partial_provider_router_pipeline_failure_remains_blocking():
    reasons = _provider_block_reasons(
        {
            "provider_readiness_state": "PROVIDER_PARTIAL_READY",
            "market_data_router": {
                "external_blockers": ["MARKET_DATA_PIPELINE_FAILURE"],
            },
        },
        final30_maintenance={"preflight": _current_final30()},
        cfg=_paper_cfg(),
    )

    assert reasons


def test_partial_provider_missing_or_stale_required_candles_remain_blocking():
    for status in ("FINAL30_DATA_PARTIAL", "FINAL30_NOT_TRADE_READY"):
        reasons = _provider_block_reasons(
            {"provider_readiness_state": "PROVIDER_PARTIAL_READY"},
            final30_maintenance={"preflight": _current_final30(ready=19, status=status)},
            cfg=_paper_cfg(),
        )
        assert reasons, status
