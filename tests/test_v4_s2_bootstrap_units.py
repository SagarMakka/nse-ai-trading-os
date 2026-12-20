import numpy as np
import pandas as pd

from nse_v2.v4_route_b_screen import NAV0, _daily_nav_ledger


def test_daily_return_uses_current_start_nav_after_compounding():
    pnl = pd.Series([100_000.0, 100_000.0], index=["d1", "d2"])
    ledger = _daily_nav_ledger(pnl)
    assert ledger.loc[0, "daily_nav_return"] == 0.10
    assert ledger.loc[1, "start_nav"] == 1_100_000.0
    assert ledger.loc[1, "daily_nav_return"] == 100_000.0 / 1_100_000.0
    assert ledger.loc[1, "daily_nav_return"] != 100_000.0 / NAV0


def test_zero_trade_day_is_zero_current_nav_return():
    pnl = pd.Series([0.0], index=["d1"])
    ledger = _daily_nav_ledger(pnl, pd.Series(dtype=float))
    assert np.isclose(ledger.loc[0, "daily_nav_return"], 0.0)
    assert bool(ledger.loc[0, "active_session"]) is False
