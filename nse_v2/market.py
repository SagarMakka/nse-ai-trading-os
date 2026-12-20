from collections import OrderedDict
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone


@dataclass(frozen=True)
class MarketEvent:
    instrument_id: str
    provider: str
    event_type: str
    exchange_ts: datetime
    received_ts: datetime
    price_minor: int | None = None
    volume: float | None = None
    sequence: str | int | None = None
    provenance: str = "provider"


@dataclass(frozen=True)
class Quote:
    instrument_id: str
    price_minor: int
    provider_ts: datetime
    received_ts: datetime
    provenance: str

    def fresh(self, now: datetime, max_age: float) -> bool:
        return (now - self.received_ts).total_seconds() <= max_age


@dataclass(frozen=True)
class Candle:
    instrument_id: str
    interval: str
    bucket_start: datetime
    bucket_end: datetime
    open_minor: int
    high_minor: int
    low_minor: int
    close_minor: int
    volume: float | None
    provider: str
    provenance: str


def utc(dt):
    return dt.astimezone(timezone.utc) if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


class QuoteBook:
    def __init__(self, max_symbols=30):
        self.max_symbols = max_symbols
        self.quotes = OrderedDict()

    def update(self, event: MarketEvent):
        if event.event_type not in {"QUOTE", "TRADE"} or event.price_minor is None:
            return
        self.quotes[event.instrument_id] = Quote(event.instrument_id, event.price_minor,
                                                  utc(event.exchange_ts), utc(event.received_ts), event.provenance)
        self.quotes.move_to_end(event.instrument_id)
        while len(self.quotes) > self.max_symbols:
            self.quotes.popitem(last=False)

    def fresh_count(self, now, max_age):
        return sum(q.fresh(utc(now), max_age) for q in self.quotes.values())

    def get(self, instrument_id):
        return self.quotes.get(instrument_id)


class CandleEngine:
    def __init__(self, max_symbols=30, intervals=("1m", "5m")):
        self.max_buckets = max_symbols * len(intervals) * 2
        self.buckets = OrderedDict()
        self.seen = OrderedDict()
        self.day: date | None = None

    @staticmethod
    def _bucket(ts, minutes):
        ts = utc(ts).replace(second=0, microsecond=0)
        return ts - timedelta(minutes=ts.minute % minutes)

    def rollover(self, trading_date):
        if self.day != trading_date:
            self.day = trading_date
            self.buckets.clear(); self.seen.clear()

    def ingest(self, event: MarketEvent):
        if event.price_minor is None or event.event_type not in {"QUOTE", "TRADE"}:
            return []
        key = (event.instrument_id, event.sequence)
        if event.sequence is not None and key in self.seen:
            return []
        if event.sequence is not None:
            self.seen[key] = None
            self.seen.move_to_end(key)
            while len(self.seen) > self.max_buckets * 8:
                self.seen.popitem(last=False)
        completed = []
        for interval, size in (("1m", 1), ("5m", 5)):
            bucket = self._bucket(event.exchange_ts, size)
            bkey = (event.instrument_id, interval)
            previous = self.buckets.get(bkey)
            if previous and previous["start"] != bucket:
                completed.append(self._finish(event, interval, previous))
            if not previous or previous["start"] != bucket:
                previous = {"start": bucket, "open": event.price_minor, "high": event.price_minor,
                            "low": event.price_minor, "close": event.price_minor, "volume": event.volume or 0}
            else:
                previous["high"] = max(previous["high"], event.price_minor)
                previous["low"] = min(previous["low"], event.price_minor)
                previous["close"] = event.price_minor
                if event.volume is not None: previous["volume"] += event.volume
            self.buckets[bkey] = previous
            self.buckets.move_to_end(bkey)
        while len(self.buckets) > self.max_buckets:
            self.buckets.popitem(last=False)
        return completed

    def _finish(self, event, interval, b):
        size = 1 if interval == "1m" else 5
        return Candle(event.instrument_id, interval, b["start"], b["start"] + timedelta(minutes=size),
                      b["open"], b["high"], b["low"], b["close"], b["volume"], event.provider, event.provenance)
