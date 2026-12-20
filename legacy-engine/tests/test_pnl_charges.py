from app.pnl_charges import (
    CHARGES_MODEL_VERSION,
    safe_float,
    safe_int,
    leg_charges,
    trade_charge_breakdown,
    apply_charges_to_pnl,
    _BROKERAGE_RATE,
    _BROKERAGE_CAP_PER_LEG,
    _STT_INTRADAY_SELL_RATE,
    _EXCHANGE_TXN_RATE,
    _SEBI_RATE,
    _STAMP_DUTY_BUY_RATE,
    _GST_RATE,
)


class TestSafeFloat:
    def test_none_returns_default(self):
        assert safe_float(None, 5.0) == 5.0

    def test_empty_string_returns_default(self):
        assert safe_float("", 5.0) == 5.0

    def test_numeric_string_parsed(self):
        assert safe_float("3.14") == 3.14

    def test_invalid_returns_default(self):
        assert safe_float("not-a-number", 1.0) == 1.0

    def test_int_converted(self):
        assert safe_float(42) == 42.0


class TestSafeInt:
    def test_none_returns_default(self):
        assert safe_int(None, 5) == 5

    def test_empty_string_returns_default(self):
        assert safe_int("", 5) == 5

    def test_numeric_string_parsed(self):
        assert safe_int("42") == 42

    def test_invalid_returns_default(self):
        assert safe_int("not-a-number", 1) == 1

    def test_float_string_converted(self):
        assert safe_int("3.99") == 3

    def test_default_zero(self):
        assert safe_int(None) == 0
        assert safe_int("bad") == 0


class TestLegCharges:
    def test_buy_leg_has_no_stt(self):
        result = leg_charges(100.0, 10, "BUY")
        assert result["stt"] == 0.0
        assert result["stamp_duty"] > 0.0
        assert result["side"] == "BUY"

    def test_sell_leg_has_stt(self):
        result = leg_charges(100.0, 10, "SELL")
        turnover = 1000.0
        assert result["stt"] == round(turnover * _STT_INTRADAY_SELL_RATE, 2)
        assert result["stamp_duty"] == 0.0
        assert result["side"] == "SELL"

    def test_brokerage_capped_at_20(self):
        result = leg_charges(100000.0, 10, "BUY")
        turnover = 1000000.0
        uncapped = turnover * _BROKERAGE_RATE  # 300
        assert uncapped > _BROKERAGE_CAP_PER_LEG
        assert result["brokerage"] == _BROKERAGE_CAP_PER_LEG

    def test_brokerage_below_cap(self):
        result = leg_charges(100.0, 1, "BUY")
        turnover = 100.0
        expected_brokerage = round(turnover * _BROKERAGE_RATE, 2)
        assert result["brokerage"] < _BROKERAGE_CAP_PER_LEG
        assert result["brokerage"] == expected_brokerage

    def test_gst_on_eligible_components(self):
        result = leg_charges(100.0, 10, "BUY")
        eligible = result["brokerage"] + result["exchange_txn_charges"] + result["sebi_charges"]
        expected_gst = round(eligible * _GST_RATE, 2)
        assert result["gst"] == expected_gst

    def test_zero_price(self):
        result = leg_charges(0.0, 10, "BUY")
        assert result["total"] == 0.0
        assert result["turnover"] == 0.0

    def test_zero_qty(self):
        result = leg_charges(100.0, 0, "BUY")
        assert result["total"] == 0.0
        assert result["turnover"] == 0.0

    def test_side_normalized(self):
        assert leg_charges(100, 1, "buy")["side"] == "BUY"
        assert leg_charges(100, 1, "sell")["side"] == "SELL"
        assert leg_charges(100, 1, "unknown")["side"] == "BUY"

    def test_leg_charges_qty_none_is_safe(self):
        result = leg_charges(100.0, None, "BUY")
        assert result["turnover"] == 0.0
        assert result["total"] == 0.0

    def test_leg_charges_qty_nonnumeric_is_safe(self):
        result = leg_charges(100.0, "abc", "BUY")
        assert result["turnover"] == 0.0
        assert result["total"] == 0.0

    def test_leg_charges_qty_empty_string_is_safe(self):
        result = leg_charges(100.0, "", "BUY")
        assert result["turnover"] == 0.0
        assert result["total"] == 0.0

    def test_leg_charges_negative_qty_safe(self):
        result = leg_charges(100.0, -10, "BUY")
        assert result["turnover"] == 0.0
        assert result["total"] == 0.0


class TestTradeChargeBreakdown:
    def test_long_trade_charges_breakdown(self):
        result = trade_charge_breakdown(100.0, 102.0, 10, "BUY")
        assert result["charges_model_version"] == CHARGES_MODEL_VERSION
        assert result["entry_side"] == "BUY"
        assert result["exit_side"] == "SELL"
        assert result["entry_turnover"] == 1000.0
        assert result["exit_turnover"] == 1020.0
        assert result["total_turnover"] == 2020.0
        assert result["entry_charges"]["stt"] == 0.0
        assert result["exit_charges"]["stt"] > 0.0
        total = result["total_charges"]
        assert total > 0.0
        assert isinstance(total, float)

    def test_short_trade_charges_breakdown(self):
        result = trade_charge_breakdown(100.0, 98.0, 10, "SELL")
        assert result["charges_model_version"] == CHARGES_MODEL_VERSION
        assert result["entry_side"] == "SELL"
        assert result["exit_side"] == "BUY"
        assert result["entry_turnover"] == 1000.0
        assert result["exit_turnover"] == 980.0
        assert result["entry_charges"]["stt"] > 0.0
        assert result["exit_charges"]["stt"] == 0.0

    def test_long_direction_accepts_long(self):
        result = trade_charge_breakdown(100.0, 102.0, 10, "LONG")
        assert result["entry_side"] == "BUY"
        assert result["exit_side"] == "SELL"

    def test_short_direction_accepts_short(self):
        result = trade_charge_breakdown(100.0, 98.0, 10, "SHORT")
        assert result["entry_side"] == "SELL"
        assert result["exit_side"] == "BUY"


class TestApplyChargesToPnl:
    def test_net_pnl_equals_gross_minus_charges(self):
        result = apply_charges_to_pnl(20.0, 100.0, 102.0, 10, "BUY")
        assert result["gross_pnl"] == 20.0
        assert result["paper_charges"] > 0.0
        assert result["net_pnl"] == round(20.0 - result["paper_charges"], 2)
        assert result["charges_model_version"] == CHARGES_MODEL_VERSION
        breakdown = result["charges_breakdown"]
        assert breakdown["total_charges"] == result["paper_charges"]

    def test_negative_gross_pnl(self):
        result = apply_charges_to_pnl(-50.0, 100.0, 95.0, 10, "BUY")
        assert result["gross_pnl"] == -50.0
        assert result["paper_charges"] > 0.0
        assert result["net_pnl"] < result["gross_pnl"]

    def test_model_is_deterministic(self):
        r1 = apply_charges_to_pnl(20.0, 100.0, 102.0, 10, "BUY")
        r2 = apply_charges_to_pnl(20.0, 100.0, 102.0, 10, "BUY")
        assert r1 == r2

    def test_zero_or_invalid_inputs_safe(self):
        result = apply_charges_to_pnl(0.0, 0.0, 0.0, 0, "BUY")
        assert result["gross_pnl"] == 0.0
        assert result["paper_charges"] == 0.0
        assert result["net_pnl"] == 0.0

    def test_short_net_pnl(self):
        result = apply_charges_to_pnl(20.0, 100.0, 98.0, 10, "SELL")
        assert result["gross_pnl"] == 20.0
        assert result["paper_charges"] > 0.0
        assert result["net_pnl"] < result["gross_pnl"]

    def test_breakdown_includes_charge_components(self):
        result = apply_charges_to_pnl(50.0, 100.0, 105.0, 25, "BUY")
        bd = result["charges_breakdown"]
        for field in ("brokerage", "stt", "exchange_txn_charges", "sebi_charges", "stamp_duty", "gst"):
            assert field in bd
            assert bd[field] >= 0.0
        assert bd["entry_charges"]["stt"] == 0.0
        assert bd["exit_charges"]["stt"] > 0.0
