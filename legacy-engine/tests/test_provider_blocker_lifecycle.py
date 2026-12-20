from __future__ import annotations

from datetime import datetime, timedelta, timezone


def test_historical_provider_auth_error_recovers_after_current_success() -> None:
    from app.provider_blocker_lifecycle import RECOVERED, lifecycle_from_observations

    rows = [
        {
            "provider_name": "zerodha",
            "data_type": "LTP",
            "symbol": "INFY",
            "timestamp": "2026-07-08T05:00:00+00:00",
            "success": False,
            "fresh": False,
            "auth_error": True,
            "error_code": "PROVIDER_AUTH_ERROR",
            "session_date": "2026-07-08",
        },
        {
            "provider_name": "zerodha",
            "data_type": "LTP",
            "symbol": "INFY",
            "timestamp": "2026-07-09T05:00:00+00:00",
            "success": True,
            "fresh": True,
            "session_date": "2026-07-09",
        },
    ]

    states = lifecycle_from_observations(rows, provider="zerodha", data_type="LTP")
    auth = next(state for state in states if state.blocker_code == "PROVIDER_AUTH_ERROR")

    assert auth.status == RECOVERED
    assert auth.can_block_entries is False
    assert auth.recovery_evidence is not None


def test_provider_global_down_expires_without_current_evidence() -> None:
    from app.provider_blocker_lifecycle import EXPIRED, PROVIDER_GLOBAL_DOWN, classify_blocker_lifecycle

    now = datetime(2026, 7, 9, 6, 0, tzinfo=timezone.utc)
    state = classify_blocker_lifecycle(
        provider="dhan",
        data_type="LTP",
        blocker_code=PROVIDER_GLOBAL_DOWN,
        first_seen_at=now - timedelta(hours=2),
        last_seen_at=now - timedelta(hours=2),
        latest_success_at=None,
        now=now,
        ttl_seconds=60,
    )

    assert state.status == EXPIRED
    assert state.can_block_entries is False


def test_current_auth_error_still_blocks_entries() -> None:
    from app.provider_blocker_lifecycle import ACTIVE, classify_blocker_lifecycle

    now = datetime(2026, 7, 9, 6, 0, tzinfo=timezone.utc)
    state = classify_blocker_lifecycle(
        provider="zerodha",
        data_type="LTP",
        blocker_code="PROVIDER_AUTH_ERROR",
        first_seen_at=now,
        last_seen_at=now,
        latest_success_at=None,
        now=now,
    )

    assert state.status == ACTIVE
    assert state.can_block_entries is True
    assert state.can_disable_provider is True
