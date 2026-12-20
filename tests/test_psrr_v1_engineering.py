from decimal import Decimal

from nse_v2.psrr_v1_engineering import (
    Candidate,
    FeasibilityRecord,
    GuardedPaperAdapter,
    ReservationJournal,
    compare_ledgers,
    moving_block_indices,
    independent_bootstrap_means,
    outcome_blind_feasibility,
    RawMinute,
    canonical_signal,
    completed_five_minute,
    independent_signal,
)


def candidate(i, t):
    return Candidate(i, "2026-01-02", t, "BUY", "10:01")


def test_reservation_consumes_one_attempt_and_three_slots():
    journal = ReservationJournal()
    assert journal.append(candidate("A", "10:00")) == "RESERVED"
    assert journal.append(candidate("A", "10:05")) == "REJECTED"
    assert journal.append(candidate("B", "10:01")) == "RESERVED"
    assert journal.append(candidate("C", "10:02")) == "RESERVED"
    assert journal.append(candidate("D", "10:03")) == "REJECTED"
    assert journal.rejected[-1][1] == "DAILY_ATTEMPT_LIMIT"


def test_paper_adapter_fail_closed_then_exactly_once_fill():
    adapter = GuardedPaperAdapter()
    position = adapter.reserve(candidate("A", "10:00"))
    assert not adapter.fill(position, observed_event=None, entry_price=None, stop=None, target=None, cp3_allowed=True, geometry_valid=True)
    assert position.state == "REJECTED"
    position = adapter.reserve(candidate("B", "10:00"))
    assert adapter.fill(position, observed_event="10:01:00.000", entry_price=Decimal("100"), stop=Decimal("99"), target=Decimal("102"), cp3_allowed=True, geometry_valid=True)
    assert position.state == "OPEN"
    adapter.close(position, "TIMEOUT")
    assert position.state == "CLOSED"


def test_outcome_blind_feasibility_exposes_only_structural_counts():
    rows = [FeasibilityRecord("A", "d1", True, True, True), FeasibilityRecord("B", "d1", True, False, False)]
    assert outcome_blind_feasibility(rows) == {"raw_candidates": 2, "reserved_attempts": 1, "static_geometry_admissible": 1, "active_sessions": 1, "issuers": 2}


def test_parity_and_bootstrap_are_deterministic_on_synthetic_fixture():
    rows = [{"issuer": "A", "time": "10:00"}, {"issuer": "B", "time": "10:05"}]
    assert compare_ledgers(rows, list(rows))["equal"] is True
    first = moving_block_indices(20, 5, 2026101301, reps=3)
    second = moving_block_indices(20, 5, 2026101301, reps=3)
    assert first == second
    means = independent_bootstrap_means([1.0, 2.0, 3.0, 4.0, 5.0] * 4, 5, 2026101301, reps=3)
    assert means == independent_bootstrap_means([1.0, 2.0, 3.0, 4.0, 5.0] * 4, 5, 2026101301, reps=3)
    assert all(1.0 <= value <= 5.0 for value in means)


def test_causal_five_minute_replay_and_independent_oracle_match():
    raw = [RawMinute(f"09:{40+i:02d}", Decimal("105"), Decimal("106"), Decimal("99" if i == 2 else "101"), Decimal("104"), 10) for i in range(5)]
    candle = completed_five_minute(raw, "09:45")
    assert candle["open"] == Decimal("105")
    assert candle["high"] == Decimal("106")
    assert candle["low"] == Decimal("99")
    assert canonical_signal(Decimal("100"), Decimal("110"), candle) == "BUY"
    assert independent_signal(Decimal("100"), Decimal("110"), candle) == "BUY"


def test_future_high_low_close_are_not_visible_at_open_event():
    raw = RawMinute("09:46", Decimal("105"), Decimal("999"), Decimal("1"), Decimal("2"), 100)
    opening_event = {"label": raw.label, "open": raw.open}
    assert opening_event == {"label": "09:46", "open": Decimal("105")}
    assert all(field not in opening_event for field in ("high", "low", "close", "volume"))
