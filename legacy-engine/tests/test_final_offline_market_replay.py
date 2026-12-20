from __future__ import annotations

from datetime import datetime, timezone

from app.offline_acceptance import run_offline_acceptance


def _stable_lifecycle_summary(result: dict) -> dict:
    return {
        key: result[key]
        for key in (
            "final_verdict",
            "symbols_selected",
            "symbols_evaluated",
            "ltp_status",
            "candle_status",
            "candidate_status",
            "agent_status",
            "risk_status",
            "paper_order_status",
            "paper_exit_status",
            "orders_count",
            "closed_positions_count",
            "open_positions_count",
            "real_broker_order_path_called",
            "dhan_calls_attempted",
        )
    }


def test_fixed_clock_full_paper_lifecycle_replays_deterministically() -> None:
    # Capture at test execution, not module collection: in the serial full
    # suite collection precedes this test by more than the market-data TTL.
    replay_clock = datetime.now(timezone.utc)
    first = run_offline_acceptance(now=replay_clock)
    second = run_offline_acceptance(now=replay_clock)

    expected = {
        "final_verdict": "OFFLINE_PAPER_PIPELINE_ACCEPTANCE_PASS",
        "symbols_selected": 50,
        "symbols_evaluated": 50,
        "ltp_status": "READY",
        "candle_status": "READY",
        "candidate_status": "READY",
        "agent_status": "APPROVED",
        "risk_status": "PASS",
        "paper_order_status": "PLACED",
        "paper_exit_status": "CLOSED",
        "orders_count": 1,
        "closed_positions_count": 1,
        "open_positions_count": 0,
        "real_broker_order_path_called": False,
        "dhan_calls_attempted": False,
    }
    assert _stable_lifecycle_summary(first) == expected
    assert _stable_lifecycle_summary(second) == expected
    assert first["live_flags"] == second["live_flags"] == {
        "trading_mode": "PAPER",
        "live_not_allowed": True,
        "live_order_enabled": False,
        "allow_live_trading": False,
    }


def test_fixed_clock_observation_mode_creates_no_order_or_position() -> None:
    replay_clock = datetime.now(timezone.utc)
    result = run_offline_acceptance(
        allow_paper_order=False,
        now=replay_clock,
    )

    assert result["final_verdict"] == "OFFLINE_PAPER_PIPELINE_ACCEPTANCE_PASS"
    assert result["orders_count"] == 0
    assert result["closed_positions_count"] == 0
    assert result["open_positions_count"] == 0
    assert result["real_broker_order_path_called"] is False
    assert result["dhan_calls_attempted"] is False
