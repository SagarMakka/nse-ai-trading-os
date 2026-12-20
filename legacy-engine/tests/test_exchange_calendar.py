from __future__ import annotations


def test_pre_market_skips_trading_provider_but_allows_warmup():
    from app.exchange_calendar import should_skip_provider, should_skip_provider_for_warmup

    status = {"calendar_status": "PRE_MARKET"}

    assert should_skip_provider(status) is True
    assert should_skip_provider_for_warmup(status) is False


def test_holiday_skips_provider_for_warmup():
    from app.exchange_calendar import should_skip_provider_for_warmup

    assert should_skip_provider_for_warmup({"calendar_status": "EXCHANGE_HOLIDAY"}) is True
