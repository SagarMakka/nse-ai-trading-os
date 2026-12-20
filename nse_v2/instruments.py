from dataclasses import dataclass


class InstrumentMappingError(ValueError):
    pass


@dataclass(frozen=True)
class Instrument:
    exchange: str
    segment: str
    symbol: str
    canonical_id: str
    provider_security_id: str
    tick_size: float
    lot_size: int
    tradable: bool = True


class InstrumentRegistry:
    def __init__(self, instruments=()):
        self._by_id = {}
        self._by_symbol = {}
        self._by_provider = {}
        for instrument in instruments:
            self.add(instrument)

    def add(self, instrument: Instrument):
        key = (instrument.exchange, instrument.segment, instrument.symbol)
        provider_key = (instrument.segment, instrument.provider_security_id)
        if key in self._by_symbol and self._by_symbol[key] != instrument.canonical_id:
            raise InstrumentMappingError("AMBIGUOUS_INSTRUMENT_MAPPING")
        if provider_key in self._by_provider and self._by_provider[provider_key] != instrument.canonical_id:
            raise InstrumentMappingError("AMBIGUOUS_PROVIDER_TOKEN_MAPPING")
        self._by_id[instrument.canonical_id] = instrument
        self._by_symbol[key] = instrument.canonical_id
        self._by_provider[provider_key] = instrument.canonical_id

    def resolve(self, exchange, segment, symbol):
        try:
            return self._by_id[self._by_symbol[(exchange, segment, symbol)]]
        except KeyError as exc:
            raise InstrumentMappingError("UNKNOWN_INSTRUMENT") from exc

    def all(self):
        return tuple(self._by_id.values())
