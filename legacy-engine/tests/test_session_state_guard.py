from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.stale_state_contract import (
    CURRENT,
    PREVIOUS_SESSION,
    SNAPSHOT_ONLY,
    SNAPSHOT_ONLY_REPORTING,
    evaluate_state_payload,
)


def test_previous_session_state_is_diagnostic_not_blocking_or_greenlighting() -> None:
    now = datetime(2026, 7, 9, 4, 0, tzinfo=timezone.utc)
    contract = evaluate_state_payload(
        {
            "date": "2026-07-08",
            "status": "PAPER_SESSION_STOPPED_OPERATOR",
            "updated_at": "2026-07-08T10:00:00+00:00",
        },
        file_name="paper_session_state.json",
        now=now,
    )

    assert contract.freshness_class == PREVIOUS_SESSION
    assert contract.can_block_today is False
    assert contract.can_greenlight_today is False
    assert contract.diagnostic_only is True
    assert contract.current_vs_historical == "HISTORICAL_DIAGNOSTIC"


def test_persistent_risk_can_block_across_dates() -> None:
    now = datetime(2026, 7, 9, 4, 0, tzinfo=timezone.utc)
    contract = evaluate_state_payload(
        {
            "date": "2026-07-08",
            "status": "OPEN",
            "updated_at": "2026-07-08T10:00:00+00:00",
        },
        file_name="positions.json",
        now=now,
        persistent_risk=True,
    )

    assert contract.freshness_class == PREVIOUS_SESSION
    assert contract.can_block_today is True
    assert contract.can_greenlight_today is False
    assert contract.recovery_required is True


def test_snapshot_only_report_cannot_claim_live_readiness() -> None:
    now = datetime(2026, 7, 9, 4, 0, tzinfo=timezone.utc)
    contract = evaluate_state_payload(
        {"date": "2026-07-09", "updated_at": (now - timedelta(seconds=5)).isoformat()},
        file_name="status_summary",
        now=now,
        snapshot_only=True,
    )

    assert contract.freshness_class == CURRENT
    assert contract.source_mode == SNAPSHOT_ONLY
    assert contract.current_vs_historical == SNAPSHOT_ONLY_REPORTING
    assert contract.can_greenlight_today is False
