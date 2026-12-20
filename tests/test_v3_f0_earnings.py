from datetime import date, datetime, time, timezone

import pytest

from nse_v2.v3_f0_earnings import (
    decision_session_for_event,
    dedupe_nse_bse,
    eligible_before_0845,
    event_bucket,
    event_session_bucket,
    information_available_at,
    matched_control_design,
    reject_sealed_path,
    revision_order,
    sample_hash,
    select_sample,
    session_date_for_event,
)


def _record(seq, year, symbol="AAA"):
    stamp = f"01-Jun-{year} 08:00:00"
    return {
        "seq_id": str(seq), "symbol": symbol, "sm_name": symbol,
        "sm_isin": "INE000A01000", "desc": "Financial Results",
        "attchmntText": "Quarterly financial results", "an_dt": stamp,
        "exchdisstime": stamp, "attchmntFile": "https://nsearchives.nseindia.com/x.pdf",
    }


def test_sample_selection_is_deterministic_and_exact():
    records = [_record(i, year, f"S{i:03d}") for year in range(2020, 2027) for i in range(20)]
    quotas = {year: 7 for year in range(2020, 2027)}
    quotas[2025] = 8
    first = select_sample(records, quotas, "V3-F0")
    second = select_sample(list(reversed(records)), quotas, "V3-F0")
    assert len(first) == 50
    assert sample_hash(first) == sample_hash(second)


def test_timestamp_and_buckets_are_conservative():
    a = datetime(2025, 1, 1, 8, 45, tzinfo=timezone.utc)
    b = datetime(2025, 1, 1, 8, 45, 1, tzinfo=timezone.utc)
    assert information_available_at(a, b) == b
    assert event_bucket(time(8, 44)) == "PREV_CLOSE_TO_0845"
    assert event_bucket(time(8, 45)) == "0845_TO_0915"
    assert event_bucket(time(9, 15)) == "INTRADAY"
    assert event_bucket(time(15, 30)) == "POST_CLOSE"
    assert eligible_before_0845(time(8, 45)) is True
    assert eligible_before_0845(time(8, 45, 1)) is False


def test_revision_order_keeps_original_before_revision():
    ordered = revision_order([
        {"sample_id": "rev", "available_at": datetime(2025, 2, 2, tzinfo=timezone.utc)},
        {"sample_id": "orig", "available_at": datetime(2025, 2, 1, tzinfo=timezone.utc)},
    ])
    assert [row["sample_id"] for row in ordered] == ["orig", "rev"]


def test_structural_boundaries():
    assert matched_control_design()["feasible"] is True
    with pytest.raises(ValueError, match="SEALED"):
        reject_sealed_path(r"C:\NSE2-CP5\sealed\legacy")
    reject_sealed_path(r"C:\NSE2-CP5\v3\events")


def test_session_holiday_and_exchange_deduplication():
    assert session_date_for_event(date(2026, 7, 4), set()) == date(2026, 7, 6)
    assert session_date_for_event(date(2026, 7, 6), {date(2026, 7, 6)}) == date(2026, 7, 7)
    events = [
        {"isin": "I", "available_at": 1, "announcement_type": "R", "exchange": "BSE", "sample_id": "b"},
        {"isin": "I", "available_at": 1, "announcement_type": "R", "exchange": "NSE", "sample_id": "n"},
    ]
    assert dedupe_nse_bse(events)[0]["exchange"] == "NSE"


def test_decision_session_moves_after_weekend_and_buckets_prior_close():
    event_at = datetime(2025, 5, 30, 17, 0, tzinfo=timezone.utc)
    sessions = [date(2025, 5, 30), date(2025, 6, 2), date(2025, 6, 3)]
    decision = decision_session_for_event(event_at, sessions)
    assert decision == date(2025, 6, 2)
    assert event_session_bucket(event_at, decision, date(2025, 5, 30)) == "PRIOR_REGULAR_CLOSE_TO_0845"


def test_sample_artifact_has_no_price_or_post_cutoff_content():
    import json
    from pathlib import Path
    artifact = json.loads((Path(__file__).parents[1] / "reports" / "v3-f0-sample-metadata.json").read_text())
    assert artifact["sample_count"] == 50
    assert all(row["year"] <= 2026 for row in artifact["records"])
    assert not any(key in row for row in artifact["records"] for key in ("open", "close", "return", "pnl"))
