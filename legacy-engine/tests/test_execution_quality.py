from __future__ import annotations

from copy import deepcopy

import pytest

from app.execution_quality import (
    MODEL_VERSION,
    execution_quality_snapshot,
    normalize_side,
    safe_float,
    safe_str,
    score_execution_quality,
    summarize_execution_quality,
)


def _order(**kw):
    base = {
        "order_id": "ORD001",
        "symbol": "RELIANCE",
        "direction": "BUY",
        "status": "FILLED",
        "entry_price": 100.50,
        "intended_entry": 100.00,
        "simulated_fill_price": 100.50,
        "entry_slippage_abs": 0.50,
        "entry_slippage_bps": 50.0,
        "spread_pct": 0.02,
        "spread_to_sl_ratio": 0.2,
        "fill_quality": "SLIPPED",
        "post_fill_safety_status": "PASS",
    }
    base.update(kw)
    return base


def _position(**kw):
    base = {
        "position_id": "ORD001",
        "order_id": "ORD001",
        "symbol": "RELIANCE",
        "direction": "BUY",
        "status": "OPEN",
        "entry_price": 100.50,
        "intended_entry": 100.00,
        "exit_price": None,
        "exit_reason": None,
        "pnl": 0,
    }
    base.update(kw)
    return base


def _candidate(**kw):
    base = {
        "symbol": "RELIANCE",
        "direction": "BUY",
        "entry_price": 100.00,
        "stop_loss": 99.00,
        "target": 102.00,
        "strategy": "MOMENTUM",
        "spread_pct": 0.02,
    }
    base.update(kw)
    return base


def _close_context(**kw):
    base = {
        "symbol": "RELIANCE",
        "side": "BUY",
        "exit_reason": "TARGET",
        "exit_price": 102.00,
        "gross_pnl": 15.00,
        "paper_charges": 0.50,
        "net_pnl": 14.50,
        "pnl_basis": "NET_AFTER_PAPER_CHARGES",
    }
    base.update(kw)
    return base


# =============================================================
# 1. test_missing_inputs_produce_unknown_audit_not_crash
# =============================================================

class TestMissingInputs:
    def test_all_none(self):
        snap = execution_quality_snapshot()
        assert snap["model_version"] == MODEL_VERSION
        assert snap["symbol"] == ""
        assert snap["side"] == ""
        assert snap["intended_entry"] is None
        assert snap["actual_entry"] is None
        assert snap["fill_quality"] == "UNKNOWN"
        assert snap["post_fill_status"] == "UNKNOWN"
        assert snap["advisory_only"] is True
        assert isinstance(snap["quality_flags"], list)
        assert isinstance(snap["execution_quality_score"], (int, float))

    def test_only_order(self):
        snap = execution_quality_snapshot(order=_order())
        assert snap["symbol"] == "RELIANCE"
        assert snap["side"] == "BUY"
        assert snap["intended_entry"] == 100.00

    def test_returns_dict(self):
        snap = execution_quality_snapshot()
        assert isinstance(snap, dict)


# =============================================================
# 2. test_buy_entry_slippage_computed_correctly
# =============================================================

class TestBuySlippage:
    def test_buy_adverse_slippage(self):
        snap = execution_quality_snapshot(
            order=_order(intended_entry=100.0, simulated_fill_price=100.50, entry_slippage_abs=None, entry_slippage_bps=None),
        )
        assert snap["intended_entry"] == 100.0
        assert snap["actual_entry"] == 100.50
        assert snap["entry_slippage_abs"] == 0.50
        assert snap["entry_slippage_bps"] is not None
        assert snap["entry_slippage_bps"] > 0

    def test_buy_no_slippage(self):
        snap = execution_quality_snapshot(
            order=_order(intended_entry=100.0, simulated_fill_price=100.0, entry_slippage_abs=0.0, entry_slippage_bps=0.0),
        )
        assert snap["entry_slippage_abs"] == 0.0
        assert snap["entry_slippage_bps"] == 0.0


# =============================================================
# 3. test_sell_entry_slippage_computed_correctly
# =============================================================

class TestSellSlippage:
    def test_sell_adverse_slippage(self):
        o = _order(direction="SELL", intended_entry=100.0, simulated_fill_price=99.50, entry_slippage_abs=None, entry_slippage_bps=None)
        snap = execution_quality_snapshot(order=o)
        assert snap["side"] == "SELL"
        assert snap["intended_entry"] == 100.0
        assert snap["actual_entry"] == 99.50
        assert snap["entry_slippage_abs"] == 0.50
        assert snap["entry_slippage_bps"] is not None


# =============================================================
# 4. test_spread_quality_flags_high_spread
# =============================================================

class TestHighSpread:
    def test_high_spread_flag(self):
        snap = execution_quality_snapshot(order=_order(spread_pct=0.20, entry_slippage_bps=5.0))
        assert "HIGH_SPREAD" in snap["quality_flags"]

    def test_normal_spread_no_flag(self):
        snap = execution_quality_snapshot(order=_order(spread_pct=0.02, entry_slippage_bps=5.0))
        assert "HIGH_SPREAD" not in snap["quality_flags"]


# =============================================================
# 5. test_spread_to_stop_flag_when_data_available
# =============================================================

class TestSpreadToStopRatio:
    def test_spread_consumes_stop_flag(self):
        snap = execution_quality_snapshot(order=_order(spread_to_sl_ratio=0.8, spread_pct=0.02))
        assert "SPREAD_CONSUMES_STOP" in snap["quality_flags"]

    def test_low_ratio_no_flag(self):
        snap = execution_quality_snapshot(order=_order(spread_to_sl_ratio=0.2, spread_pct=0.02))
        assert "SPREAD_CONSUMES_STOP" not in snap["quality_flags"]

    def test_no_ratio_no_flag(self):
        snap = execution_quality_snapshot(order=_order(spread_to_sl_ratio=None))
        assert "SPREAD_CONSUMES_STOP" not in snap["quality_flags"]


# =============================================================
# 6. test_post_fill_rejected_flag_appears
# =============================================================

class TestPostFillRejected:
    def test_post_fill_fail_flag(self):
        snap = execution_quality_snapshot(order=_order(post_fill_safety_status="FAIL", post_fill_rejection_reason="POST_FILL_NOTIONAL_EXCEEDS_CAP"))
        assert "POST_FILL_REJECTED" in snap["quality_flags"]

    def test_post_fill_pass_no_flag(self):
        snap = execution_quality_snapshot(order=_order(post_fill_safety_status="PASS"))
        assert "POST_FILL_REJECTED" not in snap["quality_flags"]


# =============================================================
# 7. test_smart_exit_used_flag_appears
# =============================================================

class TestSmartExitFlag:
    def test_smart_exit_reason_from_close_context(self):
        cc = _close_context(smart_exit_reason="EVIDENCE_DECAY_EXIT")
        snap = execution_quality_snapshot(close_context=cc)
        assert "SMART_EXIT_USED" in snap["quality_flags"]

    def test_smart_exit_reason_from_position_metadata(self):
        pos = _position(smart_exit_metadata={"exit_reason": "VOLATILITY_TRAIL_EXIT"})
        snap = execution_quality_snapshot(position=pos, close_context=_close_context(exit_reason="TARGET"))
        assert "SMART_EXIT_USED" in snap["quality_flags"]

    def test_no_smart_exit_no_flag(self):
        snap = execution_quality_snapshot(order=_order())
        assert "SMART_EXIT_USED" not in snap["quality_flags"]


# =============================================================
# 8. test_eod_force_exit_flag_appears
# =============================================================

class TestEodExit:
    def test_eod_exit_reason_flag(self):
        cc = _close_context(exit_reason="EOD_FORCE_CLOSE")
        snap = execution_quality_snapshot(close_context=cc)
        assert "EOD_FORCE_EXIT" in snap["quality_flags"]

    def test_eod_in_reason_flag(self):
        cc = _close_context(exit_reason="EOD_SAFETY_EXIT")
        snap = execution_quality_snapshot(close_context=cc)
        assert "EOD_FORCE_EXIT" in snap["quality_flags"]

    def test_normal_exit_no_flag(self):
        cc = _close_context(exit_reason="TARGET")
        snap = execution_quality_snapshot(close_context=cc)
        assert "EOD_FORCE_EXIT" not in snap["quality_flags"]


# =============================================================
# 9. test_gross_net_charges_included
# =============================================================

class TestGrossNetCharges:
    def test_close_context_values(self):
        cc = _close_context(gross_pnl=20.0, paper_charges=1.0, net_pnl=19.0, pnl_basis="NET_AFTER_PAPER_CHARGES")
        snap = execution_quality_snapshot(close_context=cc)
        assert snap["gross_pnl"] == 20.0
        assert snap["paper_charges"] == 1.0
        assert snap["net_pnl"] == 19.0
        assert snap["pnl_basis"] == "NET_AFTER_PAPER_CHARGES"

    def test_position_values_fallback(self):
        pos = _position(gross_pnl=10.0, paper_charges=0.5, net_pnl=9.5, pnl_basis="NET_AFTER_PAPER_CHARGES")
        snap = execution_quality_snapshot(position=pos)
        assert snap["gross_pnl"] == 10.0
        assert snap["paper_charges"] == 0.5
        assert snap["net_pnl"] == 9.5
        assert snap["pnl_basis"] == "NET_AFTER_PAPER_CHARGES"


# =============================================================
# 10. test_net_after_charges_flag_appears
# =============================================================

class TestNetAfterCharges:
    def test_flag_when_net_basis(self):
        cc = _close_context(pnl_basis="NET_AFTER_PAPER_CHARGES", gross_pnl=10.0, net_pnl=9.5)
        snap = execution_quality_snapshot(close_context=cc)
        assert "NET_AFTER_CHARGES" in snap["quality_flags"]

    def test_no_flag_when_not_net(self):
        cc = _close_context(pnl_basis="GROSS_ONLY", gross_pnl=10.0, net_pnl=None)
        snap = execution_quality_snapshot(close_context=cc)
        assert "NET_AFTER_CHARGES" not in snap["quality_flags"]


# =============================================================
# 11. test_score_bounded_0_to_100
# =============================================================

class TestScoreBounded:
    def test_score_never_below_zero(self):
        snap = {
            "intended_entry": None,
            "actual_entry": None,
            "fill_quality": "POOR",
            "entry_slippage_bps": 50.0,
            "spread_pct": 0.30,
            "spread_to_sl_ratio": None,
            "post_fill_status": "FAIL",
            "gross_pnl": None,
            "exit_reason": "EOD_FORCE_CLOSE",
        }
        scored = score_execution_quality(snap)
        assert 0 <= scored["score"] <= 100

    def test_perfect_score(self):
        snap = {
            "intended_entry": 100.0,
            "actual_entry": 100.20,
            "fill_quality": "GOOD",
            "entry_slippage_bps": 2.0,
            "spread_pct": 0.02,
            "spread_to_sl_ratio": 0.1,
            "post_fill_status": "PASS",
            "gross_pnl": 15.0,
            "exit_reason": "TARGET",
        }
        scored = score_execution_quality(snap)
        assert scored["score"] >= 85

    def test_maximum_score_100(self):
        snap = {
            "intended_entry": 100.0,
            "actual_entry": 100.0,
            "fill_quality": "GOOD",
            "entry_slippage_bps": 0.0,
            "spread_pct": 0.01,
            "spread_to_sl_ratio": 0.1,
            "post_fill_status": "PASS",
            "gross_pnl": 10.0,
            "exit_reason": "TARGET",
        }
        scored = score_execution_quality(snap)
        assert scored["score"] == 100.0


# =============================================================
# 12. test_grade_assignment
# =============================================================

class TestGradeAssignment:
    def test_grade_unknown_when_entry_missing(self):
        snap = {
            "intended_entry": None,
            "actual_entry": None,
            "fill_quality": "UNKNOWN",
            "entry_slippage_bps": None,
            "spread_pct": None,
            "spread_to_sl_ratio": None,
            "post_fill_status": "UNKNOWN",
            "gross_pnl": None,
            "exit_reason": None,
        }
        scored = score_execution_quality(snap)
        assert scored["grade"] == "UNKNOWN"

    def test_grade_a(self):
        snap = {
            "intended_entry": 100.0,
            "actual_entry": 100.10,
            "fill_quality": "GOOD",
            "entry_slippage_bps": 10.0,
            "spread_pct": 0.02,
            "spread_to_sl_ratio": 0.1,
            "post_fill_status": "PASS",
            "gross_pnl": 5.0,
            "exit_reason": "TARGET",
        }
        scored = score_execution_quality(snap)
        assert scored["grade"] == "A"

    def test_grade_b(self):
        snap = {
            "intended_entry": 100.0,
            "actual_entry": 101.0,
            "fill_quality": "ACCEPTABLE",
            "entry_slippage_bps": 10.0,
            "spread_pct": 0.10,
            "spread_to_sl_ratio": None,
            "post_fill_status": "PASS",
            "gross_pnl": 5.0,
            "exit_reason": "TARGET",
        }
        scored = score_execution_quality(snap)
        assert scored["grade"] in ("A", "B")

    def test_grade_d(self):
        snap = {
            "intended_entry": 100.0,
            "actual_entry": 102.0,
            "fill_quality": "POOR",
            "entry_slippage_bps": 200.0,
            "spread_pct": 0.30,
            "spread_to_sl_ratio": None,
            "post_fill_status": "FAIL",
            "gross_pnl": 5.0,
            "exit_reason": "TARGET",
        }
        scored = score_execution_quality(snap)
        assert scored["grade"] == "D"


# =============================================================
# 13. test_summary_safe_and_short
# =============================================================

class TestSummary:
    def test_summary_not_crash_empty(self):
        snap = execution_quality_snapshot()
        summary = summarize_execution_quality(snap)
        assert isinstance(summary, str)
        assert len(summary) <= 200

    def test_summary_includes_grade_and_score(self):
        snap = execution_quality_snapshot(order=_order())
        summary = summarize_execution_quality(snap)
        assert "EXEC_QUALITY" in summary
        assert len(summary) <= 200

    def test_summary_with_flags(self):
        cc = _close_context(exit_reason="EOD_FORCE_CLOSE")
        snap = execution_quality_snapshot(close_context=cc)
        summary = summarize_execution_quality(snap)
        assert len(summary) <= 200


# =============================================================
# 14. test_no_input_mutation
# =============================================================

class TestNoInputMutation:
    def test_order_not_mutated(self):
        orig = _order(intended_entry=100.0, simulated_fill_price=100.50, entry_slippage_abs=0.50, entry_slippage_bps=50.0)
        order_copy = deepcopy(orig)
        _ = execution_quality_snapshot(order=orig)
        assert orig == order_copy

    def test_position_not_mutated(self):
        orig = _position(exit_price=None, exit_reason=None)
        pos_copy = deepcopy(orig)
        _ = execution_quality_snapshot(position=orig)
        assert orig == pos_copy

    def test_candidate_not_mutated(self):
        orig = _candidate(entry_price=100.0, spread_pct=0.02)
        cand_copy = deepcopy(orig)
        _ = execution_quality_snapshot(candidate=orig)
        assert orig == cand_copy

    def test_close_context_not_mutated(self):
        orig = _close_context(exit_reason="TARGET", exit_price=102.0)
        cc_copy = deepcopy(orig)
        _ = execution_quality_snapshot(close_context=orig)
        assert orig == cc_copy


# =============================================================
# 15. test_execution_quality_snapshot_deterministic
# =============================================================

class TestDeterministic:
    def test_same_inputs_same_output(self):
        order = _order(intended_entry=100.0, simulated_fill_price=100.50, entry_slippage_abs=0.50)
        pos = _position()
        cand = _candidate()
        snap1 = execution_quality_snapshot(order=order, position=pos, candidate=cand)
        snap2 = execution_quality_snapshot(order=order, position=pos, candidate=cand)
        assert snap1 == snap2


# =============================================================
# 16. test_unknown_fill_quality_flag
# =============================================================

class TestUnknownFillQuality:
    def test_flag_when_missing_all(self):
        snap = execution_quality_snapshot()
        assert snap["fill_quality"] == "UNKNOWN"
        assert "UNKNOWN_FILL_QUALITY" in snap["quality_flags"]

    def test_no_flag_when_good(self):
        snap = execution_quality_snapshot(order=_order(fill_quality="GOOD"))
        assert "UNKNOWN_FILL_QUALITY" not in snap["quality_flags"]


# =============================================================
# 17. test_good_fill_quality_score_high
# =============================================================

class TestGoodFillQuality:
    def test_good_quality_high_score(self):
        snap = {
            "intended_entry": 100.0,
            "actual_entry": 100.10,
            "fill_quality": "GOOD",
            "entry_slippage_bps": 3.0,
            "spread_pct": 0.02,
            "spread_to_sl_ratio": 0.1,
            "post_fill_status": "PASS",
            "gross_pnl": 10.0,
            "exit_reason": "TARGET",
        }
        scored = score_execution_quality(snap)
        assert scored["score"] >= 85


# =============================================================
# 18. test_poor_fill_quality_score_lower
# =============================================================

class TestPoorFillQuality:
    def test_poor_quality_lower_score(self):
        good = {
            "intended_entry": 100.0,
            "actual_entry": 100.10,
            "fill_quality": "GOOD",
            "entry_slippage_bps": 3.0,
            "spread_pct": 0.02,
            "spread_to_sl_ratio": None,
            "post_fill_status": "PASS",
            "gross_pnl": 10.0,
            "exit_reason": "TARGET",
        }
        poor = dict(good)
        poor["fill_quality"] = "POOR"
        good_score = score_execution_quality(good)["score"]
        poor_score = score_execution_quality(poor)["score"]
        assert poor_score < good_score

    def test_poor_quality_penalty_applied(self):
        snap = {
            "intended_entry": 100.0,
            "actual_entry": 101.0,
            "fill_quality": "POOR",
            "entry_slippage_bps": 3.0,
            "spread_pct": 0.02,
            "spread_to_sl_ratio": None,
            "post_fill_status": "PASS",
            "gross_pnl": 10.0,
            "exit_reason": "TARGET",
        }
        scored = score_execution_quality(snap)
        assert scored["score"] <= 80


# =============================================================
# 19. test_missing_pnl_flag
# =============================================================

class TestMissingPnl:
    def test_missing_pnl_flag(self):
        snap = execution_quality_snapshot(order=_order(gross_pnl=None))
        assert "MISSING_PNL" in snap["quality_flags"]

    def test_pnl_present_no_flag(self):
        snap = execution_quality_snapshot(order=_order(gross_pnl=10.0))
        assert "MISSING_PNL" not in snap["quality_flags"]


# =============================================================
# 20. test_snapshot_preserves_existing_field_values
# =============================================================

class TestPreservesExisting:
    def test_order_fields_used(self):
        o = _order(intended_entry=100.0, simulated_fill_price=100.50, entry_slippage_abs=0.50, entry_slippage_bps=50.0, spread_pct=0.02, fill_quality="SLIPPED", post_fill_safety_status="PASS")
        snap = execution_quality_snapshot(order=o)
        assert snap["intended_entry"] == 100.0
        assert snap["actual_entry"] == 100.50
        assert snap["entry_slippage_abs"] == 0.50
        assert snap["entry_slippage_bps"] == 50.0
        assert snap["spread_pct"] == 0.02
        assert snap["fill_quality"] == "SLIPPED"
        assert snap["post_fill_status"] == "PASS"

    def test_close_context_takes_precedence(self):
        o = _order(exit_reason="STOP_LOSS", exit_price=99.0)
        cc = _close_context(exit_reason="TARGET", exit_price=102.0)
        snap = execution_quality_snapshot(order=o, close_context=cc)
        assert snap["exit_reason"] == "TARGET"
        assert snap["exit_price"] == 102.0


# =============================================================
# 21. Missing intended/actual entry flags
# =============================================================

class TestMissingEntryFlags:
    def test_missing_intended_entry_flag(self):
        snap = execution_quality_snapshot(order=_order(intended_entry=None))
        assert "MISSING_INTENDED_ENTRY" in snap["quality_flags"]

    def test_missing_actual_entry_flag(self):
        snap = execution_quality_snapshot(order=_order(simulated_fill_price=None, entry_price=None))
        assert "MISSING_ACTUAL_ENTRY" in snap["quality_flags"]


# =============================================================
# 22. High slippage flag
# =============================================================

class TestHighSlippage:
    def test_high_slippage_flag(self):
        snap = execution_quality_snapshot(order=_order(entry_slippage_bps=20.0))
        assert "HIGH_SLIPPAGE" in snap["quality_flags"]

    def test_low_slippage_no_flag(self):
        snap = execution_quality_snapshot(order=_order(entry_slippage_bps=5.0))
        assert "HIGH_SLIPPAGE" not in snap["quality_flags"]

    def test_no_slippage_data_no_flag(self):
        snap = execution_quality_snapshot(order=_order(entry_slippage_bps=None, simulated_fill_price=None, intended_entry=None))
        assert "HIGH_SLIPPAGE" not in snap["quality_flags"]


# =============================================================
# 23. Module constants
# =============================================================

class TestModuleConstants:
    def test_model_version(self):
        assert MODEL_VERSION == "EXECUTION_QUALITY_AUDIT_V1"


# =============================================================
# 24. safe_float / safe_str / normalize_side
# =============================================================

class TestHelpers:
    def test_safe_float_none(self):
        assert safe_float(None) is None
        assert safe_float(None, 0.0) == 0.0

    def test_safe_float_valid(self):
        assert safe_float("3.14") == 3.14
        assert safe_float(42) == 42.0

    def test_safe_float_invalid(self):
        assert safe_float("abc") is None

    def test_safe_str_none(self):
        assert safe_str(None) == ""
        assert safe_str(None, "x") == "x"

    def test_safe_str_valid(self):
        assert safe_str("hello") == "hello"
        assert safe_str(123) == "123"

    def test_normalize_side_buy(self):
        assert normalize_side("BUY") == "BUY"
        assert normalize_side("LONG") == "BUY"

    def test_normalize_side_sell(self):
        assert normalize_side("SELL") == "SELL"
        assert normalize_side("SHORT") == "SELL"

    def test_normalize_side_other(self):
        assert normalize_side(None) == ""
        assert normalize_side("HOLD") == ""


# =============================================================
# 25. score_execution_quality returns dict with correct keys
# =============================================================

class TestScoreDictShape:
    def test_score_keys(self):
        snap = execution_quality_snapshot()
        scored = score_execution_quality(snap)
        assert "score" in scored
        assert "grade" in scored
        assert "flags" in scored
        assert isinstance(scored["flags"], list)
