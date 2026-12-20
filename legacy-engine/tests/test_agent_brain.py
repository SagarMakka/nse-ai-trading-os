from types import SimpleNamespace

from app.daily_state_compat import daily_pnl_snapshot, daily_loss_breached
from app.agent_brain import _score_symbol


def _cfg(**overrides):
    base = dict(
        trading_mode="PAPER",
        max_trades_per_day=10,
        max_daily_loss=500,
        max_open_positions=5,
        symbols=["TEST"],
        data_provider="DEMO",
        min_rr=1.0,
        min_confidence=60,
    )
    base.update(overrides)
    return SimpleNamespace(**base)


def _snapshot_with_price(price=100.0):
    return [{"prices": {"TEST": price}}]


def test_agent_brain_daily_loss_legacy_realized_pnl_breach():
    state = {"realized_pnl": -600, "trades": 0}
    market = {"market_open": True}
    cfg = _cfg(max_daily_loss=500)
    result = _score_symbol("TEST", cfg, market, _snapshot_with_price(), set(), state)
    assert result["risk_eligibility"] is False


def test_agent_brain_daily_loss_net_realized_pnl_breach():
    state = {"net_realized_pnl": -600, "trades": 0}
    market = {"market_open": True}
    cfg = _cfg(max_daily_loss=500)
    result = _score_symbol("TEST", cfg, market, _snapshot_with_price(), set(), state)
    assert result["risk_eligibility"] is False


def test_agent_brain_daily_loss_gross_realized_pnl_breach():
    state = {"gross_realized_pnl": -600, "trades": 0}
    market = {"market_open": True}
    cfg = _cfg(max_daily_loss=500)
    result = _score_symbol("TEST", cfg, market, _snapshot_with_price(), set(), state)
    assert result["risk_eligibility"] is False


def test_agent_brain_daily_loss_both_within_limit_allows():
    state = {"gross_realized_pnl": -400, "net_realized_pnl": -400, "trades": 0}
    market = {"market_open": True}
    cfg = _cfg(max_daily_loss=500)
    result = _score_symbol("TEST", cfg, market, _snapshot_with_price(), set(), state)
    assert result["risk_eligibility"] is True


def test_agent_brain_daily_loss_invalid_values_safe():
    state = {"realized_pnl": "not-a-number", "trades": 0}
    market = {"market_open": True}
    cfg = _cfg(max_daily_loss=500)
    result = _score_symbol("TEST", cfg, market, _snapshot_with_price(), set(), state)
    assert result["risk_eligibility"] is True


def test_agent_brain_does_not_mutate_daily_state():
    original = {"realized_pnl": -400, "trades": 0}
    state = dict(original)
    market = {"market_open": True}
    cfg = _cfg(max_daily_loss=500)
    _score_symbol("TEST", cfg, market, _snapshot_with_price(), set(), state)
    assert state == original


def testdaily_pnl_snapshot_empty_state():
    snap = daily_pnl_snapshot({})
    assert snap["gross_realized_pnl"] == 0.0
    assert snap["net_realized_pnl"] == 0.0
    assert snap["paper_charges_total"] == 0.0


def testdaily_pnl_snapshot_legacy_only():
    snap = daily_pnl_snapshot({"realized_pnl": -600})
    assert snap["gross_realized_pnl"] == -600.0
    assert snap["net_realized_pnl"] == -600.0


def testdaily_pnl_snapshot_gross_preferred():
    snap = daily_pnl_snapshot({"realized_pnl": -100, "gross_realized_pnl": -200})
    assert snap["gross_realized_pnl"] == -200.0
    assert snap["net_realized_pnl"] == -200.0


def testdaily_pnl_snapshot_net_separate():
    snap = daily_pnl_snapshot({"gross_realized_pnl": -400, "net_realized_pnl": -550})
    assert snap["gross_realized_pnl"] == -400.0
    assert snap["net_realized_pnl"] == -550.0


def testdaily_loss_breached_mixed_net_breaches():
    breached, diag = daily_loss_breached({"gross_realized_pnl": -400, "net_realized_pnl": -550}, 500)
    assert breached is True
    assert diag["daily_loss_basis"] == "GROSS_OR_NET"
    assert diag["daily_loss_limit"] == 500


def testdaily_loss_breached_mixed_gross_breaches():
    breached, diag = daily_loss_breached({"gross_realized_pnl": -550, "net_realized_pnl": -400}, 500)
    assert breached is True
    assert diag["daily_loss_limit"] == 500


def testdaily_loss_breached_not_breached():
    breached, diag = daily_loss_breached({"gross_realized_pnl": -400, "net_realized_pnl": -400}, 500)
    assert breached is False
    assert diag["daily_loss_limit"] == 500


def testdaily_loss_breached_zero_limit():
    breached, diag = daily_loss_breached({"realized_pnl": -1000}, 0)
    assert breached is False
