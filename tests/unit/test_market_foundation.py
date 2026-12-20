from datetime import date, datetime, timezone, timedelta

import pytest

from nse_v2.calendar import ExchangeClock, MarketPhase
from nse_v2.instruments import Instrument, InstrumentMappingError, InstrumentRegistry
from nse_v2.market import CandleEngine, MarketEvent, QuoteBook
from nse_v2.adapters.dhan import DhanReadOnlyAdapter, DhanRealTransport, ProviderError, ProviderState


def event(seq, minute, price, volume=1):
    ts = datetime(2026, 1, 5, 9, minute, tzinfo=timezone.utc)
    return MarketEvent("NSE:EQUITY:ABC", "FAKE", "QUOTE", ts, ts, price, volume, seq, "test")


def test_calendar_weekend_holiday_and_open():
    assert ExchangeClock(lambda: datetime(2026, 1, 3, 10, tzinfo=timezone.utc)).snapshot().phase == MarketPhase.CLOSED
    assert ExchangeClock(lambda: datetime(2026, 1, 26, 10, tzinfo=timezone.utc)).snapshot().phase == MarketPhase.CLOSED
    assert ExchangeClock(lambda: datetime(2026, 1, 5, 5, tzinfo=timezone.utc)).snapshot().phase == MarketPhase.OPEN


def test_instrument_identity_rejects_ambiguous_provider_token():
    a = Instrument("NSE", "EQUITY", "ABC", "NSE:EQUITY:ABC", "1", .05, 1)
    registry = InstrumentRegistry([a])
    with pytest.raises(InstrumentMappingError):
        registry.add(Instrument("NSE", "EQUITY", "XYZ", "NSE:EQUITY:XYZ", "1", .05, 1))


def test_quotes_distinguish_stale_and_heartbeat():
    book = QuoteBook(2); now = datetime.now(timezone.utc)
    book.update(MarketEvent("a", "F", "HEARTBEAT", now, now, None))
    book.update(MarketEvent("a", "F", "QUOTE", now, now, 100, 1, 1, "test"))
    assert book.fresh_count(now, 10) == 1
    assert book.fresh_count(now + timedelta(seconds=11), 10) == 0


def test_candles_are_idempotent_and_bounded():
    engine = CandleEngine(2)
    engine.rollover(date(2026, 1, 5))
    assert engine.ingest(event(1, 0, 100)) == []
    assert engine.ingest(event(1, 0, 100)) == []
    engine.ingest(event(2, 1, 101))
    completed = engine.ingest(event(3, 2, 102))
    assert any(c.interval == "1m" for c in completed)
    assert len(engine.seen) <= engine.max_buckets * 8


def test_dhan_missing_credentials_is_structured_auth(monkeypatch):
    class Transport: pass
    monkeypatch.setattr("nse_v2.adapters.dhan.acquire_token", lambda: (_ for _ in ()).throw(__import__('nse_v2.auth', fromlist=['AuthError']).AuthError("AUTH_REQUIRED", "missing")))
    async def direct_thread_call(function, *args, **kwargs):
        return function(*args, **kwargs)
    monkeypatch.setattr("asyncio.to_thread", direct_thread_call)
    adapter = DhanReadOnlyAdapter(Transport(), credentials=(None, None))
    import asyncio
    with pytest.raises(ProviderError) as error:
        asyncio.run(adapter.connect())
    assert error.value.state == ProviderState.AUTH_REQUIRED


def test_dhan_surface_is_market_data_only():
    public = {name for name in dir(DhanRealTransport) if not name.startswith("_")}
    assert not public.intersection({"place_order", "modify_order", "cancel_order", "execute_order"})


def test_dhan_nse_ltt_is_normalized_from_india_local_epoch():
    import struct
    transport = DhanRealTransport()
    ltt = int(datetime(2026, 1, 5, 9, 15, tzinfo=timezone.utc).timestamp())
    event = transport._decode_ticker(struct.pack("<B3xIfI", 2, 2885, 1234.5, ltt))
    assert event["exchange_ts"] == datetime(2026, 1, 5, 3, 45, tzinfo=timezone.utc)
