from __future__ import annotations

from copy import deepcopy


def _symbols(n: int, prefix: str = "SYM") -> list[str]:
    return [f"{prefix}{i}" for i in range(n)]


def _pulse_row(symbol: str, pulse_score: float, composite_score: float, rank: int = 0) -> dict:
    return {
        "symbol": symbol,
        "fresh_ltp": True,
        "fresh_candle": True,
        "current_day_validated": True,
        "validation_source": "CURRENT_DAY_PROVIDER_CACHE",
        "ltp": 100.0,
        "pulse_score": pulse_score,
        "pulse_evidence": ["test_evidence"],
        "pulse_warnings": [],
        "composite_score": composite_score,
    }


def _no_pulse_row(symbol: str) -> dict:
    return {
        "symbol": symbol,
        "fresh_ltp": True,
        "fresh_candle": True,
        "current_day_validated": True,
        "validation_source": "CURRENT_DAY_PROVIDER_CACHE",
        "ltp": 100.0,
    }


# ---------- _select_today_override_slots unit tests ----------


def test_override_slots_function_exists():
    from app.adaptive_universe import _select_today_override_slots

    result = _select_today_override_slots([])
    assert isinstance(result, dict)


def test_override_slots_returns_policy_block():
    from app.adaptive_universe import _select_today_override_slots

    rows = [_pulse_row("A", 85.0, 85.0)]
    result = _select_today_override_slots(rows)
    assert result["today_override_slots_enabled"] is True
    assert result["max_today_override_slots"] == 3
    assert "today_override_slots_used" in result
    assert "today_override_symbols" in result
    assert result["final30_intraday_replacement_enabled"] is False
    assert result["mutation_after_lock_enabled"] is False
    assert result["max_replacements_per_day"] == 0
    assert result["replacements_used_today"] == 0


def test_override_slots_empty_when_no_pulse():
    from app.adaptive_universe import _select_today_override_slots

    rows = [_no_pulse_row("A"), _no_pulse_row("B")]
    result = _select_today_override_slots(rows)
    assert result["today_override_slots_used"] == 0
    assert result["today_override_symbols"] == []


def test_override_slots_capped_at_three():
    from app.adaptive_universe import _select_today_override_slots

    rows = [_pulse_row(f"S{i}", float(90 - i), float(90 - i)) for i in range(10)]
    result = _select_today_override_slots(rows)
    assert result["today_override_slots_used"] == 3
    assert len(result["today_override_symbols"]) == 3


def test_override_slots_selects_highest_composite():
    from app.adaptive_universe import _select_today_override_slots

    rows = [
        _pulse_row("LOW", 30.0, 30.0),
        _pulse_row("HIGH", 90.0, 90.0),
        _pulse_row("MED", 60.0, 60.0),
    ]
    result = _select_today_override_slots(rows)
    symbols = [s["symbol"] for s in result["today_override_symbols"]]
    assert symbols == ["HIGH", "MED", "LOW"]


def test_override_slots_fewer_when_insufficient_pulse_rows():
    from app.adaptive_universe import _select_today_override_slots

    rows = [_pulse_row("A", 80.0, 80.0), _no_pulse_row("B")]
    result = _select_today_override_slots(rows)
    assert result["today_override_slots_used"] == 1
    assert len(result["today_override_symbols"]) == 1
    assert result["today_override_symbols"][0]["symbol"] == "A"


def test_override_slots_only_from_selected_rows():
    from app.adaptive_universe import _select_today_override_slots

    rows = [_pulse_row("A", 80.0, 80.0), _pulse_row("B", 70.0, 70.0)]
    result = _select_today_override_slots(rows)
    for slot in result["today_override_symbols"]:
        assert slot["symbol"] in {"A", "B"}


def test_override_slot_metadata_fields():
    from app.adaptive_universe import _select_today_override_slots

    rows = [_pulse_row("TEST", 88.0, 92.0)]
    result = _select_today_override_slots(rows)
    assert len(result["today_override_symbols"]) == 1
    slot = result["today_override_symbols"][0]
    assert slot["symbol"] == "TEST"
    assert slot["slot_index"] == 0
    assert isinstance(slot["rank"], int)
    assert slot["reason"] == "CURRENT_DAY_PULSE"
    assert slot["pulse_score"] == 88.0
    assert slot["composite_score"] == 92.0
    assert slot["validation_status"] == "FRESH_VALIDATED"
    assert slot["source"] == "CURRENT_DAY_PROVIDER_CACHE"
    assert slot["filled_at_lock_creation"] is True


def test_override_slots_skip_zero_pulse_score():
    from app.adaptive_universe import _select_today_override_slots

    rows = [
        _pulse_row("POSITIVE", 50.0, 50.0),
        {**_pulse_row("ZERO", 0.0, 0.0), "pulse_score": 0.0},
        _no_pulse_row("NONE"),
    ]
    result = _select_today_override_slots(rows)
    assert result["today_override_slots_used"] == 1
    assert result["today_override_symbols"][0]["symbol"] == "POSITIVE"


def test_override_slots_skip_rows_missing_fresh_validation():
    from app.adaptive_universe import _select_today_override_slots

    stale = _pulse_row("STALE", 99.0, 99.0)
    stale["current_day_validated"] = False
    stale["fresh_ltp"] = False
    valid = _pulse_row("VALID", 80.0, 80.0)
    result = _select_today_override_slots([stale, valid])
    assert result["today_override_slots_used"] == 1
    assert result["today_override_symbols"][0]["symbol"] == "VALID"


# ---------- create_progressive_lock integration tests ----------


def test_lock_payload_includes_override_policy(monkeypatch, tmp_path):
    from app import storage
    from app.adaptive_universe import create_progressive_lock

    monkeypatch.setattr(storage, "DATA", tmp_path)
    rows = [_pulse_row("A", 85.0, 85.0), _pulse_row("B", 75.0, 75.0)]
    lock = create_progressive_lock(rows, paper=True)
    assert "replacement_policy" in lock
    pol = lock["replacement_policy"]
    assert pol["today_override_slots_enabled"] is True
    assert "today_override_slots_used" in pol
    assert "today_override_symbols" in pol


def test_final30_symbols_unchanged_by_override(monkeypatch, tmp_path):
    from app import storage
    from app.adaptive_universe import create_progressive_lock

    monkeypatch.setattr(storage, "DATA", tmp_path)
    rows = [_pulse_row(f"S{i}", float(90 - i), float(90 - i)) for i in range(30)]
    lock = create_progressive_lock(rows, paper=True)
    assert len(lock["symbols"]) == 30
    assert len(lock["final_30_symbols"]) == 30
    pol = lock["replacement_policy"]
    assert 0 < pol["today_override_slots_used"] <= 3
    override_symbols = {s["symbol"] for s in pol["today_override_symbols"]}
    lock_symbols = set(lock["symbols"])
    assert override_symbols.issubset(lock_symbols)


def test_no_unvalidated_symbols_in_override_slots(monkeypatch, tmp_path):
    from app import storage
    from app.adaptive_universe import create_progressive_lock

    monkeypatch.setattr(storage, "DATA", tmp_path)
    rows = [_pulse_row("VALID", 80.0, 80.0)]
    lock = create_progressive_lock(rows, paper=True)
    pol = lock["replacement_policy"]
    for slot in pol["today_override_symbols"]:
        assert slot["validation_status"] == "FRESH_VALIDATED"
        assert slot["symbol"] in {r["symbol"] for r in rows}


def test_no_extra_symbols_beyond_final30(monkeypatch, tmp_path):
    from app import storage
    from app.adaptive_universe import create_progressive_lock

    monkeypatch.setattr(storage, "DATA", tmp_path)
    rows = [_pulse_row(f"S{i}", float(90 - i), float(90 - i)) for i in range(30)]
    lock = create_progressive_lock(rows, paper=True)
    pol = lock["replacement_policy"]
    for slot in pol["today_override_symbols"]:
        assert slot["symbol"] in lock["symbols"]


def test_replacement_disabled_flags(monkeypatch, tmp_path):
    from app import storage
    from app.adaptive_universe import create_progressive_lock

    monkeypatch.setattr(storage, "DATA", tmp_path)
    rows = [_pulse_row("A", 80.0, 80.0)]
    lock = create_progressive_lock(rows, paper=True)
    pol = lock["replacement_policy"]
    assert pol["final30_intraday_replacement_enabled"] is False
    assert pol["mutation_after_lock_enabled"] is False


def test_no_pulse_slots_used_zero(monkeypatch, tmp_path):
    from app import storage
    from app.adaptive_universe import create_progressive_lock

    monkeypatch.setattr(storage, "DATA", tmp_path)
    rows = [_no_pulse_row(f"S{i}") for i in range(30)]
    lock = create_progressive_lock(rows, paper=True)
    pol = lock["replacement_policy"]
    assert pol["today_override_slots_used"] == 0
    assert pol["today_override_symbols"] == []


def test_safe_blocked_lock_does_not_mark_unfresh_override_slots(monkeypatch, tmp_path):
    from app import storage
    from app.adaptive_universe import create_progressive_lock

    monkeypatch.setattr(storage, "DATA", tmp_path)
    rows = [_pulse_row(f"S{i}", float(90 - i), float(90 - i)) for i in range(10)]
    for row in rows:
        row["current_day_validated"] = False
        row["fresh_ltp"] = False
    lock = create_progressive_lock(rows, paper=True)
    pol = lock["replacement_policy"]
    assert lock["final_30_lock_status"] == "BLOCK_NEW_ORDERS"
    assert pol["today_override_slots_used"] == 0
    assert pol["today_override_symbols"] == []


def test_backward_compatible_structure(monkeypatch, tmp_path):
    from app import storage
    from app.adaptive_universe import create_progressive_lock

    monkeypatch.setattr(storage, "DATA", tmp_path)
    rows = [_pulse_row("A", 80.0, 80.0), _pulse_row("B", 70.0, 70.0)]
    lock = create_progressive_lock(rows, paper=True)
    assert "symbols" in lock
    assert "final_30_symbols" in lock
    assert "candidates" in lock
    assert "status" in lock
    assert "date" in lock
    assert "paper_only_safety" in lock
    assert lock["paper_only_safety"]["LIVE_NOT_ALLOWED"] is True
    assert lock["paper_only_safety"]["live_order_enabled"] is False


def test_runtime_tradable_list_same_as_final30(monkeypatch, tmp_path):
    from app import storage
    from app.adaptive_universe import create_progressive_lock
    from app.universe_discovery import final_30_lock_status

    monkeypatch.setattr(storage, "DATA", tmp_path)
    rows = [_pulse_row(f"S{i}", float(90 - i), float(90 - i)) for i in range(30)]
    lock = create_progressive_lock(rows, paper=True)
    status = final_30_lock_status(lock["date"])
    status_symbols = status.get("final_30_symbols") or status.get("symbols") or []
    assert set(status_symbols) == set(lock["symbols"])


def test_all_safety_invariants_preserved(monkeypatch, tmp_path):
    from app import storage
    from app.adaptive_universe import create_progressive_lock

    monkeypatch.setattr(storage, "DATA", tmp_path)
    rows = [_pulse_row("A", 80.0, 80.0)]
    lock = create_progressive_lock(rows, paper=True)
    safety = lock["paper_only_safety"]
    assert safety["LIVE_NOT_ALLOWED"] is True
    assert safety["live_order_enabled"] is False
    assert safety["allow_live_trading"] is False
    assert safety["real_broker_order_path_called"] is False
    assert safety["credentials_printed"] is False
