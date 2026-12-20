import asyncio
from datetime import datetime, timezone

from ..types import TemporaryProviderError


class FakeProvider:
    """Deterministic sequence; never performs networking or creates raw-event files."""

    def __init__(self, interval: float, connect_delay: float = 0, failures: int = 0):
        self.interval = interval
        self.connect_delay = connect_delay
        self.failures = failures
        self.connected = False
        self.symbols: tuple[str, ...] = ()
        self.sequence = 0

    async def connect(self) -> None:
        await asyncio.sleep(self.connect_delay)
        if self.failures:
            self.failures -= 1
            raise TemporaryProviderError("FAKE_TEMPORARY_CONNECTION_FAILURE")
        self.connected = True

    async def disconnect(self) -> None:
        self.connected = False
        self.symbols = ()

    async def reconnect(self) -> None:
        await self.disconnect()
        await self.connect()

    async def subscribe(self, symbols: tuple[str, ...]) -> None:
        if not self.connected:
            raise TemporaryProviderError("FAKE_NOT_CONNECTED")
        if not symbols:
            raise ValueError("EMPTY_SUBSCRIPTION")
        self.symbols = tuple(sorted(set(symbols)))

    async def next_event(self) -> dict:
        await asyncio.sleep(self.interval)
        if not self.connected or not self.symbols:
            raise TemporaryProviderError("FAKE_DISCONNECTED")
        self.sequence += 1
        return {
            "sequence": self.sequence,
            "symbol": self.symbols[(self.sequence - 1) % len(self.symbols)],
            "price_minor": 10_000 + self.sequence % 100,
        }

    def force_failure(self, attempts: int = 1) -> None:
        if not 1 <= attempts <= 1000:
            raise ValueError("INVALID_FAILURE_COUNT")
        self.connected = False
        self.failures = attempts

    def force_recovery(self) -> None:
        self.failures = 0
