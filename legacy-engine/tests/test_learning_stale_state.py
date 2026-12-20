from __future__ import annotations

from datetime import datetime, timezone


def test_expired_learning_cooldown_does_not_block_current_day() -> None:
    from app.learning_state_guard import EXPIRED_LEARNING_STATE, classify_learning_state

    now = datetime(2026, 7, 9, 4, 0, tzinfo=timezone.utc)
    contract = classify_learning_state(
        {
            "symbol": "INFY",
            "active_cooldown": True,
            "scope": "trading_date",
            "date": "2026-07-08",
            "reason": "OLD_REJECTION",
            "hard_blocking": True,
        },
        now=now,
    )

    assert contract.status == EXPIRED_LEARNING_STATE
    assert contract.can_block_today is False
    assert contract.stale_reason == "LEARNING_STATE_PREVIOUS_TRADING_DATE"


def test_persistent_learning_memory_is_advisory_without_current_evidence() -> None:
    from app.learning_state_guard import PERSISTENT_LEARNING_MEMORY, classify_learning_state

    contract = classify_learning_state(
        {
            "symbol": "INFY",
            "active_lockout": True,
            "scope": "persistent",
            "reason": "LONG_TERM_WEAK_EDGE",
            "hard_blocking": True,
            "current_evidence": False,
        },
        now=datetime(2026, 7, 9, 4, 0, tzinfo=timezone.utc),
        state_type="lockout",
    )

    assert contract.status == PERSISTENT_LEARNING_MEMORY
    assert contract.can_block_today is False
    assert contract.advisory_only is True


def test_learning_summary_counts_only_active_current_cooldowns() -> None:
    from app.learning_state_guard import summarize_learning_pairs

    now = datetime(2026, 7, 9, 4, 0, tzinfo=timezone.utc)
    summary = summarize_learning_pairs(
        [
            {"symbol": "OLD", "active_cooldown": True, "scope": "trading_date", "date": "2026-07-08"},
            {"symbol": "NOW", "active_cooldown": True, "scope": "trading_date", "date": "2026-07-09"},
        ],
        now=now,
    )

    assert summary["active_cooldowns"] == 1
    assert summary["expired_learning_state_count"] == 1
    assert summary["can_block_today_count"] == 0
