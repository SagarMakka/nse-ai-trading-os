import math

from app.daily_state_compat import safe_float, daily_pnl_snapshot, daily_loss_breached


class TestSafeFloat:
    def test_none_returns_default(self):
        assert safe_float(None) == 0.0
        assert safe_float(None, 5.0) == 5.0

    def test_empty_string_returns_default(self):
        assert safe_float("") == 0.0

    def test_nonnumeric_string_returns_default(self):
        assert safe_float("abc") == 0.0
        assert safe_float("not_a_number") == 0.0

    def test_numeric_string_converts(self):
        assert safe_float("42.5") == 42.5
        assert safe_float("-10") == -10.0

    def test_int_float_converts(self):
        assert safe_float(42) == 42.0
        assert safe_float(-10.5) == -10.5

    def test_nan_returns_default(self):
        assert safe_float(float("nan"), 0.0) == 0.0

    def test_inf_returns_default(self):
        assert safe_float(float("inf"), 0.0) == 0.0
        assert safe_float(float("-inf"), 0.0) == 0.0


class TestDailyPnlSnapshot:
    def test_empty_state(self):
        snap = daily_pnl_snapshot({})
        assert snap["realized_pnl"] == 0.0
        assert snap["gross_realized_pnl"] == 0.0
        assert snap["net_realized_pnl"] == 0.0
        assert snap["paper_charges_total"] == 0.0
        assert snap["pnl_source"] == "EMPTY"

    def test_none_state(self):
        snap = daily_pnl_snapshot(None)
        assert snap["realized_pnl"] == 0.0
        assert snap["gross_realized_pnl"] == 0.0
        assert snap["net_realized_pnl"] == 0.0
        assert snap["paper_charges_total"] == 0.0
        assert snap["pnl_source"] == "EMPTY"

    def test_legacy_realized_only(self):
        snap = daily_pnl_snapshot({"realized_pnl": -600})
        assert snap["realized_pnl"] == -600.0
        assert snap["gross_realized_pnl"] == -600.0
        assert snap["net_realized_pnl"] == -600.0
        assert snap["paper_charges_total"] == 0.0
        assert snap["pnl_source"] == "LEGACY_REALIZED"

    def test_gross_net_fields(self):
        snap = daily_pnl_snapshot({"gross_realized_pnl": -400, "net_realized_pnl": -550})
        assert snap["realized_pnl"] == 0.0
        assert snap["gross_realized_pnl"] == -400.0
        assert snap["net_realized_pnl"] == -550.0
        assert snap["paper_charges_total"] == 0.0
        assert snap["pnl_source"] == "GROSS_NET"

    def test_net_falls_back_to_gross(self):
        snap = daily_pnl_snapshot({"gross_realized_pnl": -300})
        assert snap["gross_realized_pnl"] == -300.0
        assert snap["net_realized_pnl"] == -300.0
        assert snap["pnl_source"] == "GROSS_NET"

    def test_gross_falls_back_to_legacy_realized(self):
        snap = daily_pnl_snapshot({"realized_pnl": -200})
        assert snap["realized_pnl"] == -200.0
        assert snap["gross_realized_pnl"] == -200.0
        assert snap["net_realized_pnl"] == -200.0
        assert snap["pnl_source"] == "LEGACY_REALIZED"

    def test_charges_included(self):
        snap = daily_pnl_snapshot({"gross_realized_pnl": -300, "net_realized_pnl": -350, "paper_charges_total": 50})
        assert snap["paper_charges_total"] == 50.0
        assert snap["pnl_source"] == "GROSS_NET"

    def test_invalid_values_safe(self):
        snap = daily_pnl_snapshot({"gross_realized_pnl": "bad", "net_realized_pnl": None, "realized_pnl": "also_bad"})
        assert snap["gross_realized_pnl"] == 0.0
        assert snap["net_realized_pnl"] == 0.0
        assert snap["realized_pnl"] == 0.0


class TestDailyLossBreached:
    def test_legacy_realized(self):
        breached, diag = daily_loss_breached({"realized_pnl": -600}, 500)
        assert breached is True
        assert diag["daily_loss_limit"] == 500
        assert diag["daily_loss_basis"] == "GROSS_OR_NET"
        assert diag["pnl_source"] == "LEGACY_REALIZED"

    def test_gross_only(self):
        breached, diag = daily_loss_breached({"gross_realized_pnl": -600}, 500)
        assert breached is True
        assert diag["pnl_source"] == "GROSS_NET"

    def test_net_only(self):
        breached, diag = daily_loss_breached({"net_realized_pnl": -600}, 500)
        assert breached is True
        assert diag["net_realized_pnl"] == -600.0
        assert diag["pnl_source"] == "GROSS_NET"

    def test_not_breached_when_both_within_limit(self):
        breached, diag = daily_loss_breached({"gross_realized_pnl": -400, "net_realized_pnl": -400}, 500)
        assert breached is False
        assert diag["daily_loss_limit"] == 500

    def test_mixed_net_breaches(self):
        breached, diag = daily_loss_breached({"gross_realized_pnl": -400, "net_realized_pnl": -550}, 500)
        assert breached is True
        assert diag["gross_realized_pnl"] == -400.0
        assert diag["net_realized_pnl"] == -550.0

    def test_mixed_gross_breaches(self):
        breached, diag = daily_loss_breached({"gross_realized_pnl": -550, "net_realized_pnl": -400}, 500)
        assert breached is True

    def test_zero_limit_never_blocks(self):
        breached, diag = daily_loss_breached({"realized_pnl": -1000}, 0)
        assert breached is False

    def test_none_state_with_zero_limit(self):
        breached, diag = daily_loss_breached(None, 0)
        assert breached is False
        assert diag["realized_pnl"] == 0.0
        assert diag["pnl_source"] == "EMPTY"

    def test_empty_state_not_breached(self):
        breached, diag = daily_loss_breached({}, 500)
        assert breached is False
        assert diag["pnl_source"] == "EMPTY"

    def test_diag_includes_all_fields(self):
        _, diag = daily_loss_breached({"gross_realized_pnl": -400, "net_realized_pnl": -350, "paper_charges_total": 50}, 500)
        assert "gross_realized_pnl" in diag
        assert "net_realized_pnl" in diag
        assert "realized_pnl" in diag
        assert "paper_charges_total" in diag
        assert "daily_loss_limit" in diag
        assert "daily_loss_basis" in diag
        assert "pnl_source" in diag
        assert diag["pnl_source"] == "GROSS_NET"

    def test_input_state_not_mutated(self):
        original = {"realized_pnl": -400, "gross_realized_pnl": -400}
        state = dict(original)
        daily_loss_breached(state, 500)
        assert state == original
        daily_pnl_snapshot(state)
        assert state == original
