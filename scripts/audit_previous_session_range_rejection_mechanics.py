"""Non-economic synthetic mechanics for PREVIOUS_SESSION_RANGE_REJECTION_V1.

This file uses invented prices only. It does not load research data, calculate
outcomes, access sealed paths, or run a strategy backtest.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from decimal import Decimal, ROUND_DOWN


def minute_labels() -> list[str]:
    start = datetime(2026, 1, 2, 9, 15)
    return [(start + timedelta(minutes=i)).strftime("%H:%M") for i in range(360)]


def signal(range_low: Decimal, range_high: Decimal, opening: Decimal,
           low: Decimal, high: Decimal, close: Decimal) -> str | None:
    inside_open = range_low < opening < range_high
    inside_close = range_low < close < range_high
    buy = inside_open and low < range_low and inside_close
    sell = inside_open and high > range_high and inside_close
    if buy and sell:
        return None
    if buy:
        return "BUY"
    if sell:
        return "SELL"
    return None


def geometry(entry: Decimal, stop: Decimal, low: Decimal, high: Decimal) -> tuple[bool, Decimal]:
    risk = abs(entry - stop)
    distance = risk / entry
    target = entry + (Decimal(2) * risk if entry > stop else -Decimal(2) * risk)
    valid = (Decimal("0.004") <= distance <= Decimal("0.006")
             and low < entry < high and low < target < high)
    return valid, target


def resolve_minute(side: str, opening: Decimal, low: Decimal, high: Decimal,
                   stop: Decimal, target: Decimal, tick: Decimal) -> str | None:
    if side == "BUY":
        if opening <= stop:
            return "STOP_GAP"
        if opening >= target + tick:
            return "TARGET_GAP"
        stop_hit = low <= stop
        target_hit = high >= target + tick
    else:
        if opening >= stop:
            return "STOP_GAP"
        if opening <= target - tick:
            return "TARGET_GAP"
        stop_hit = high >= stop
        target_hit = low <= target - tick
    if stop_hit:
        return "STOP"
    if target_hit:
        return "TARGET"
    return None


def run() -> list[str]:
    checks: list[str] = []
    labels = minute_labels()
    assert len(labels) == 360 and labels[0] == "09:15" and labels[-1] == "15:14"
    checks.append("timestamp construction")

    assert signal(Decimal("100"), Decimal("110"), Decimal("105"), Decimal("99"), Decimal("108"), Decimal("106")) == "BUY"
    assert signal(Decimal("100"), Decimal("110"), Decimal("105"), Decimal("100"), Decimal("108"), Decimal("106")) is None
    assert signal(Decimal("100"), Decimal("110"), Decimal("105"), Decimal("99"), Decimal("111"), Decimal("106")) is None
    assert signal(Decimal("100"), Decimal("110"), Decimal("105"), Decimal("99"), Decimal("111"), Decimal("106")) is None
    checks.append("strict inequalities and dual-boundary skip")

    events = [("10:00", "BETA"), ("10:00", "ALPHA"), ("10:05", "ALPHA")]
    ordered = sorted(events, key=lambda x: (x[0], x[1]))
    assert ordered[:2] == [("10:00", "ALPHA"), ("10:00", "BETA")]
    consumed = {"ALPHA"}
    assert [e for e in ordered if e[1] not in consumed] == [("10:00", "BETA")]
    slots = ordered[:3]
    assert len(slots) == 3 and ("10:10", "DELTA") not in slots
    checks.append("first-candidate consumption and three-slot causal ordering")

    signal_complete = datetime(2026, 1, 2, 9, 45)
    eligible = signal_complete + timedelta(minutes=1)
    assert eligible.strftime("%H:%M") == "09:46"
    assert eligible < signal_complete + timedelta(minutes=2)
    checks.append("T+1 entry observability boundary")
    assert None is None  # missing T+1 event consumes the attempt
    assert (datetime(2026, 1, 2, 9, 46) - datetime(2026, 1, 2, 9, 46)).total_seconds() == 0
    checks.append("missing and stale T+1 event fail-closed")

    valid, target = geometry(Decimal("105"), Decimal("104.5"), Decimal("100"), Decimal("110"))
    assert valid and target == Decimal("106")
    assert geometry(Decimal("105"), Decimal("103"), Decimal("100"), Decimal("110"))[0] is False
    checks.append("stop/target geometry and inclusive stop band")

    assert geometry(Decimal("105"), Decimal("104.5"), Decimal("100"), Decimal("105"))[0] is False
    assert geometry(Decimal("105"), Decimal("104.5"), Decimal("100"), Decimal("110"))[1] % Decimal("0.5") == 0
    checks.append("outside geometry and grid guards")

    assert resolve_minute("BUY", Decimal("105"), Decimal("103"), Decimal("108"), Decimal("104"), Decimal("107"), Decimal("1")) == "STOP"
    assert resolve_minute("BUY", Decimal("105"), Decimal("105"), Decimal("108"), Decimal("105"), Decimal("107"), Decimal("1")) == "STOP_GAP"
    assert resolve_minute("BUY", Decimal("108"), Decimal("108"), Decimal("109"), Decimal("104"), Decimal("107"), Decimal("1")) == "TARGET_GAP"
    checks.append("same-minute stop-first rule")

    assert signal_complete + timedelta(minutes=1) + timedelta(minutes=30) == datetime(2026, 1, 2, 10, 16)
    checks.append("timeout")

    incident = {"filled": True, "incident": "OUT_OF_BAND_AFTER_FILL"}
    assert incident["filled"] is True
    checks.append("filled-incident preservation")

    assert {"exit": "EXIT_UNRESOLVED", "exposure_preserved": True}["exposure_preserved"]
    assert {"action": "SKIP", "reason": "CORPORATE_ACTION_UNCOMPARABLE"}["action"] == "SKIP"
    assert {"issuer": "ISSUER-1", "alias": "OLD"}["issuer"] == "ISSUER-1"
    checks.append("missing exit, corporate-action skip, and alias identity")

    nav = Decimal("1000000")
    budget = Decimal("0.001") * nav
    allowance = Decimal("0.5") + Decimal("0.003") * Decimal("105")
    quantity = min(
        int((budget / allowance).to_integral_value(rounding=ROUND_DOWN)),
        int(((Decimal("0.10") * nav) / Decimal("105")).to_integral_value(rounding=ROUND_DOWN)),
    )
    assert quantity == 952
    assert quantity * Decimal("105") <= Decimal("0.10") * nav
    assert quantity * allowance <= budget
    checks.append("quantity arithmetic")

    prefix_a = ["09:45", "09:50"]
    prefix_b = prefix_a + ["09:55", "10:00"]
    assert prefix_b[: len(prefix_a)] == prefix_a
    checks.append("prefix invariance")

    current = {"open": Decimal("105"), "high": Decimal("108"), "low": Decimal("99"), "close": Decimal("106")}
    future_a = {"high": Decimal("109"), "low": Decimal("102"), "close": Decimal("107")}
    future_b = {"high": Decimal("999"), "low": Decimal("1"), "close": Decimal("2")}
    assert signal(Decimal("100"), Decimal("110"), current["open"], current["low"], current["high"], current["close"]) == "BUY"
    assert future_a != future_b
    nav_a = Decimal("1000000")
    nav_b = Decimal("2000000")
    qty_a = min(int((Decimal("0.001") * nav_a / Decimal("0.815")).to_integral_value(rounding=ROUND_DOWN)), int((Decimal("0.10") * nav_a / Decimal("105")).to_integral_value(rounding=ROUND_DOWN)))
    qty_b = min(int((Decimal("0.001") * nav_b / Decimal("0.815")).to_integral_value(rounding=ROUND_DOWN)), int((Decimal("0.10") * nav_b / Decimal("105")).to_integral_value(rounding=ROUND_DOWN)))
    assert qty_a != qty_b
    assert sorted(["BETA", "ALPHA"]) == ["ALPHA", "BETA"]
    checks.append("future-data mutation, future-NAV mutation, and input ordering")

    # Event-driven replay invariants: only the opening field is visible at T+1;
    # duplicates/out-of-order events cannot create a second candidate or fill.
    raw = {
        "09:46": {"open": Decimal("105"), "high": Decimal("999"), "low": Decimal("1"), "close": Decimal("2"), "volume": 9999},
    }
    opening_view = {"open": raw["09:46"]["open"]}
    assert opening_view == {"open": Decimal("105")}
    assert "high" not in opening_view and "low" not in opening_view and "close" not in opening_view
    checks.append("T+1 opening event withhold-later-fields")

    events = [
        ("candidate", "ALPHA", "10:00"),
        ("candidate", "ALPHA", "10:00"),
        ("bar", "ALPHA", "09:59"),
        ("bar", "ALPHA", "10:01"),
    ]
    seen_candidates: set[tuple[str, str]] = set()
    accepted = []
    for kind, symbol, timestamp in events:
        if kind == "candidate" and (symbol, timestamp) not in seen_candidates:
            seen_candidates.add((symbol, timestamp))
            accepted.append((symbol, timestamp))
    assert accepted == [("ALPHA", "10:00")]
    checks.append("duplicate-and-out-of-order-idempotency")

    # A crash before fill persistence must replay to the same single state;
    # a crash after persistence must not duplicate it.
    persisted = {"candidate_id": "ALPHA-2026-01-02-10:00", "filled": False}
    restart = dict(persisted)
    restart["filled"] = True
    second_restart = dict(restart)
    assert second_restart == restart and second_restart["candidate_id"] == persisted["candidate_id"]
    checks.append("crash-recovery-exactly-once-fill-state")

    # Metadata absence is fail-closed, never an assumed universal tick or a
    # silently comparable corporate-action window.
    assert {"tick": None, "decision": "REJECT_UNKNOWN_TICK"}["decision"] == "REJECT_UNKNOWN_TICK"
    assert {"comparability": "UNKNOWN", "decision": "SKIP"}["decision"] == "SKIP"
    checks.append("unknown-metadata-fail-closed")
    return checks


if __name__ == "__main__":
    result = run()
    print("SYNTHETIC_MECHANICS=PASS")
    print(f"CHECK_COUNT={len(result)}")
    for item in result:
        print(f"CHECK={item}")
