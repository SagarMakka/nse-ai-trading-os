from copy import deepcopy

from app.smart_exit import (
    evaluate_smart_exit,
    is_active_position,
    normalize_direction,
    safe_float,
    safe_int,
)


def _position(**overrides):
    base = {
        "symbol": "RELIANCE",
        "direction": "BUY",
        "status": "OPEN",
        "entry_price": 100.0,
        "stop_loss": 99.0,
        "target": 102.0,
        "quantity": 10,
        "opened_at": "2025-06-12T09:15:00+00:00",
    }
    base.update(overrides)
    return base


def _market(**overrides):
    base = {}
    base.update(overrides)
    return base


# --- safe_float / safe_int / normalize_direction ---

def test_safe_float_valid():
    assert safe_float("3.14") == 3.14
    assert safe_float(42) == 42.0
    assert safe_float(None) == 0.0
    assert safe_float("") == 0.0
    assert safe_float("abc") == 0.0


def test_safe_int_valid():
    assert safe_int("5") == 5
    assert safe_int(3.9) == 3
    assert safe_int(None) == 0
    assert safe_int("abc") == 0


def test_normalize_direction():
    assert normalize_direction("BUY") == "BUY"
    assert normalize_direction("LONG") == "BUY"
    assert normalize_direction("BULLISH") == "BUY"
    assert normalize_direction("SELL") == "SELL"
    assert normalize_direction("SHORT") == "SELL"
    assert normalize_direction("BEARISH") == "SELL"
    assert normalize_direction("") == ""
    assert normalize_direction(None) == ""
    assert normalize_direction("HOLD") == ""


def test_is_active_position():
    assert is_active_position({"status": "OPEN"}) is True
    assert is_active_position({"status": "CLOSED"}) is False
    assert is_active_position({"status": "FORCE_CLOSED"}) is False
    assert is_active_position({"status": "REJECTED"}) is False
    assert is_active_position({"status": "CANCELLED"}) is False
    assert is_active_position({"status": "EXIT_PENDING"}) is False
    assert is_active_position({}) is False


# --- missing data / safe fails ---

def test_missing_data_no_exit():
    result = evaluate_smart_exit(_position(), {})
    assert result["exit_signal"] is False
    assert result["exit_reason"] == "NO_EXIT"
    assert result["advisory_only"] is True
    assert result["is_pure"] is True


def test_closed_rejected_positions_ignored():
    for status in ("CLOSED", "FORCE_CLOSED", "REJECTED", "CANCELLED"):
        pos = _position(status=status)
        result = evaluate_smart_exit(pos, _market())
        assert result["exit_signal"] is False, f"status={status} should not exit"
        assert result["exit_reason"] == "NO_EXIT"
        assert "status_skip" in result["rule_details"]


def test_exit_pending_position_ignored():
    pos = _position(status="EXIT_PENDING")
    result = evaluate_smart_exit(pos, _market())
    assert result["exit_signal"] is False
    assert result["exit_reason"] == "NO_EXIT"
    assert "status_skip" in result["rule_details"]


# --- TIME_EXIT ---

def test_time_exit_after_max_holding():
    md = _market(time_held_seconds=600, max_holding_seconds=600, ltp=100.5)
    result = evaluate_smart_exit(_position(), md)
    assert result["exit_signal"] is True
    assert result["exit_reason"] == "TIME_EXIT"
    assert result["exit_priority"] == 70
    assert result["recommended_price"] == 100.5


def test_no_time_exit_before_max_holding():
    md = _market(time_held_seconds=300, max_holding_seconds=600)
    result = evaluate_smart_exit(_position(), md)
    assert result["exit_signal"] is False
    assert result["exit_reason"] == "NO_EXIT"


# --- EVIDENCE_DECAY_EXIT ---

def test_evidence_decay_long():
    pos = _position(direction="BUY")
    md = _market(evidence_score=10.0, evidence_decay_threshold=20.0, ltp=100.5)
    result = evaluate_smart_exit(pos, md)
    assert result["exit_signal"] is True
    assert result["exit_reason"] == "EVIDENCE_DECAY_EXIT"
    assert result["exit_priority"] == 50
    assert result["recommended_price"] == 100.5


def test_evidence_decay_short():
    pos = _position(direction="SELL")
    md = _market(evidence_score=5.0, evidence_decay_threshold=20.0, ltp=99.5)
    result = evaluate_smart_exit(pos, md)
    assert result["exit_signal"] is True
    assert result["exit_reason"] == "EVIDENCE_DECAY_EXIT"


def test_evidence_missing_no_exit():
    md = _market(evidence_score=10.0)
    result = evaluate_smart_exit(_position(), md)
    assert result["exit_signal"] is False


# --- VOLATILITY_TRAIL_EXIT ---

def test_volatility_trail_long_tightens_only():
    pos = _position(direction="BUY", entry_price=100.0, stop_loss=97.0, trailing_stop=None)
    md = _market(ltp=96.5, atr=1.0, volatility_trail_multiplier=2.0)
    result = evaluate_smart_exit(pos, md)
    assert result["exit_signal"] is True
    assert result["exit_reason"] == "VOLATILITY_TRAIL_EXIT"
    assert result["exit_priority"] == 60
    detail = result["rule_details"].get("VOLATILITY_TRAIL_EXIT", {})
    assert detail.get("computed_trail") is not None


def test_volatility_trail_short_tightens_only():
    pos = _position(direction="SELL", entry_price=100.0, stop_loss=103.0, trailing_stop=None)
    md = _market(ltp=103.5, atr=1.0, volatility_trail_multiplier=2.0)
    result = evaluate_smart_exit(pos, md)
    assert result["exit_signal"] is True
    assert result["exit_reason"] == "VOLATILITY_TRAIL_EXIT"
    detail = result["rule_details"].get("VOLATILITY_TRAIL_EXIT", {})
    assert detail.get("computed_trail") is not None


def test_trail_never_loosens_for_long():
    pos = _position(direction="BUY", entry_price=100.0, stop_loss=98.0, trailing_stop=None)
    md = _market(ltp=99.0, atr=0.5, volatility_trail_multiplier=2.0)
    result = evaluate_smart_exit(pos, md)
    detail_long = result["rule_details"].get("VOLATILITY_TRAIL_EXIT", {})
    candidate = detail_long.get("candidate_trail")
    effective = detail_long.get("computed_trail")
    existing = detail_long.get("existing_stop")
    assert effective >= candidate, "trail must never loosen below candidate"
    if existing is not None:
        assert effective >= existing, "trail must never loosen below existing stop"


def test_trail_never_loosens_for_short():
    pos = _position(direction="SELL", entry_price=100.0, stop_loss=102.0, trailing_stop=None)
    md = _market(ltp=101.0, atr=0.5, volatility_trail_multiplier=2.0)
    result = evaluate_smart_exit(pos, md)
    detail_short = result["rule_details"].get("VOLATILITY_TRAIL_EXIT", {})
    candidate = detail_short.get("candidate_trail")
    effective = detail_short.get("computed_trail")
    existing = detail_short.get("existing_stop")
    assert effective <= candidate, "trail must never loosen above candidate"
    if existing is not None:
        assert effective <= existing, "trail must never loosen above existing stop"


# --- TARGET_TIGHTEN_EXIT ---

def test_target_tighten_long_only_when_profitable():
    pos = _position(direction="BUY", entry_price=100.0, target=102.0)
    md = _market(
        ltp=101.9,
        target_tighten_pct=5.0,
        min_profit_for_target_tighten_pct=0.5,
    )
    result = evaluate_smart_exit(pos, md)
    assert result["exit_signal"] is True
    assert result["exit_reason"] == "TARGET_TIGHTEN_EXIT"
    assert result["exit_priority"] == 40

    pos2 = _position(direction="BUY", entry_price=100.0, target=102.0)
    md2 = _market(ltp=99.0, target_tighten_pct=5.0)
    result2 = evaluate_smart_exit(pos2, md2)
    assert result2["exit_signal"] is False


def test_target_tighten_short_only_when_profitable():
    pos = _position(direction="SELL", entry_price=100.0, target=98.0)
    md = _market(
        ltp=98.1,
        target_tighten_pct=5.0,
        min_profit_for_target_tighten_pct=0.5,
    )
    result = evaluate_smart_exit(pos, md)
    assert result["exit_signal"] is True
    assert result["exit_reason"] == "TARGET_TIGHTEN_EXIT"

    pos2 = _position(direction="SELL", entry_price=100.0, target=98.0)
    md2 = _market(ltp=101.0, target_tighten_pct=5.0)
    result2 = evaluate_smart_exit(pos2, md2)
    assert result2["exit_signal"] is False


def test_target_tighten_missing_target_no_exit():
    pos = _position(target=None)
    md = _market(ltp=101.9, target_tighten_pct=5.0)
    result = evaluate_smart_exit(pos, md)
    assert result["exit_signal"] is False


# --- LATE_SESSION_EXIT ---

def test_late_session_exit():
    md = _market(hour_ist=15, late_session_start_hour=15)
    result = evaluate_smart_exit(_position(), md)
    assert result["exit_signal"] is True
    assert result["exit_reason"] == "LATE_SESSION_EXIT"
    assert result["exit_priority"] == 90

    md2 = _market(hour_ist=14, late_session_start_hour=15)
    result2 = evaluate_smart_exit(_position(), md2)
    assert result2["exit_signal"] is False


# --- EOD_SAFETY_EXIT ---

def test_eod_safety_exit():
    md = _market(minutes_to_close=10, eod_safety_minutes_before_close=15)
    result = evaluate_smart_exit(_position(), md)
    assert result["exit_signal"] is True
    assert result["exit_reason"] == "EOD_SAFETY_EXIT"
    assert result["exit_priority"] == 100

    md2 = _market(minutes_to_close=30, eod_safety_minutes_before_close=15)
    result2 = evaluate_smart_exit(_position(), md2)
    assert result2["exit_signal"] is False


# --- multiple rules ---

def test_multiple_rule_hits_choose_highest_priority():
    md = _market(
        time_held_seconds=600,
        max_holding_seconds=600,
        hour_ist=15,
        late_session_start_hour=15,
        minutes_to_close=10,
        eod_safety_minutes_before_close=15,
        evidence_score=5.0,
        evidence_decay_threshold=20.0,
        atr=0.5,
        volatility_trail_multiplier=2.0,
        ltp=100.5,
    )
    result = evaluate_smart_exit(_position(), md)
    assert result["exit_signal"] is True
    assert result["exit_reason"] == "EOD_SAFETY_EXIT"
    assert result["exit_priority"] == 100
    assert "TIME_EXIT" in result["rule_hits"]
    assert "LATE_SESSION_EXIT" in result["rule_hits"]
    assert "EOD_SAFETY_EXIT" in result["rule_hits"]
    assert len(result["rule_hits"]) >= 3


# --- invalid values ---

def test_invalid_values_do_not_crash():
    for bad_val in (None, "abc", {}, [], float("nan")):
        pos = _position(entry_price=bad_val, stop_loss=bad_val, target=bad_val)
        md = _market(
            ltp=bad_val,
            atr=bad_val,
            evidence_score=bad_val,
            time_held_seconds=bad_val,
            hour_ist=bad_val,
            minutes_to_close=bad_val,
            max_holding_seconds=600,
            evidence_decay_threshold=20.0,
            late_session_start_hour=15,
            eod_safety_minutes_before_close=15,
        )
        try:
            result = evaluate_smart_exit(pos, md)
            assert isinstance(result, dict)
            assert "exit_signal" in result
        except Exception:
            assert False, f"crashed on bad value {bad_val!r}"


# --- no mutation ---

def test_smart_exit_does_not_mutate_position_input():
    original = _position()
    pos_copy = deepcopy(original)
    evaluate_smart_exit(pos_copy, _market())
    assert pos_copy == original
