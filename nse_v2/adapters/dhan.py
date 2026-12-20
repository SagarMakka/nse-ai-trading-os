import os
import asyncio
import json
import struct
import time
import csv
import io
from datetime import datetime, timezone, timedelta
from dataclasses import dataclass
from enum import StrEnum

import requests
import websocket

from ..market import MarketEvent, utc
from ..auth import AuthError, acquire_token


class ProviderState(StrEnum):
    CONNECTED = "CONNECTED"; AUTH_REQUIRED = "AUTH_REQUIRED"; AUTH_REJECTED = "AUTH_REJECTED"
    NETWORK_ERROR = "NETWORK_ERROR"; RATE_LIMITED = "RATE_LIMITED"; SUBSCRIPTION_ERROR = "SUBSCRIPTION_ERROR"
    MAPPING_ERROR = "MAPPING_ERROR"; DEGRADED = "DEGRADED"; DISCONNECTED = "DISCONNECTED"


class ProviderError(RuntimeError):
    def __init__(self, state: ProviderState, message="provider failure"):
        super().__init__(message); self.state = state


class DhanTransport:
    """Small injected transport boundary. It intentionally exposes read methods only."""
    async def connect(self, client_id, access_token): raise NotImplementedError
    async def disconnect(self): raise NotImplementedError
    async def subscribe(self, provider_ids): raise NotImplementedError
    async def next_event(self): raise NotImplementedError
    async def history(self, provider_id, start, end, interval): raise NotImplementedError


class DhanRealTransport(DhanTransport):
    """Read-only Dhan v2 transport.

    The object deliberately has no order/execution methods. Blocking HTTP and
    websocket-client calls are isolated in worker threads so provider I/O never
    blocks the asyncio supervisor.
    """
    API = "https://api.dhan.co/v2"
    FEED = "wss://api-feed.dhan.co?version=2&authType=2"

    def __init__(self, segment="NSE_EQ"):
        self.segment = segment
        self.client_id = None
        self.token = None
        self.ws = None
        self.queue = asyncio.Queue(maxsize=512)
        self.reader = None
        self.generation = 0
        self.security_to_instrument = {}
        self.reference_cache = {}
        self.last_emit = 0.0

    async def connect(self, client_id, access_token):
        self.client_id, self.token = client_id, access_token
        try:
            await asyncio.to_thread(self._connect_sync)
            self.generation += 1
            generation = self.generation
            self.reader = asyncio.create_task(self._read_loop(generation))
        except requests.HTTPError as exc:
            code = exc.response.status_code if exc.response is not None else 0
            state = ProviderState.AUTH_REJECTED if code in (401, 403) else ProviderState.NETWORK_ERROR
            raise ProviderError(state, f"DHAN_CONNECT_HTTP_{code}") from exc
        except Exception as exc:
            raise ProviderError(ProviderState.NETWORK_ERROR, "DHAN_WEBSOCKET_CONNECT_FAILED") from exc

    def _connect_sync(self):
        # A small authenticated read-only quote request validates the token
        # before opening the feed; response contents are never logged.
        response = requests.post(self.API + "/marketfeed/ltp", headers={
            "access-token": self.token, "client-id": self.client_id,
            "Content-Type": "application/json"}, json={self.segment: []}, timeout=10)
        if response.status_code in (401, 403):
            response.raise_for_status()
        response.raise_for_status()
        self.ws = websocket.create_connection(
            self.FEED + "&token=" + self.token + "&clientId=" + self.client_id,
            # Keep recv workers bounded so cancellation and intentional stop
            # do not wait for a long blocking socket call to expire.
            timeout=2, origin="https://api.dhan.co")

    async def disconnect(self):
        self.generation += 1
        if self.reader:
            self.reader.cancel(); await asyncio.gather(self.reader, return_exceptions=True); self.reader = None
        if self.ws:
            try:
                await asyncio.wait_for(asyncio.to_thread(self.ws.close), 2)
            except (asyncio.TimeoutError, OSError):
                pass
            self.ws = None

    async def subscribe(self, provider_ids):
        if not self.ws: raise ProviderError(ProviderState.DISCONNECTED, "DHAN_FEED_NOT_CONNECTED")
        values = list(provider_ids)
        try:
            for offset in range(0, len(values), 100):
                subset = values[offset:offset + 100]
                payload = {"RequestCode": 15, "InstrumentCount": len(subset),
                           "InstrumentList": [{"ExchangeSegment": self.segment, "SecurityId": str(x)} for x in subset]}
                await asyncio.to_thread(self.ws.send, json.dumps(payload))
        except Exception as exc:
            raise ProviderError(ProviderState.SUBSCRIPTION_ERROR, "DHAN_SUBSCRIPTION_SEND_FAILED") from exc

    async def _read_loop(self, generation):
        try:
            while True:
                if generation != self.generation:
                    return
                try:
                    packet = await asyncio.to_thread(self.ws.recv)
                except websocket.WebSocketTimeoutException:
                    await asyncio.sleep(0)
                    continue
                if isinstance(packet, str):
                    # websocket-client returns an empty/text close frame on
                    # some peer failures.  Yield before the next recv so a
                    # dead provider cannot spin the asyncio loop and starve
                    # the local status/stop control plane.
                    await asyncio.sleep(0.05)
                    continue
                if not packet:
                    await asyncio.sleep(0.05)
                    continue
                event = self._decode_ticker(packet)
                if event is not None:
                    if generation != self.generation:
                        return
                    now = time.monotonic()
                    if now - self.last_emit < 0.05:
                        continue
                    self.last_emit = now
                    try: self.queue.put_nowait(event)
                    except asyncio.QueueFull: self.queue.get_nowait(); self.queue.put_nowait(event)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            try: self.queue.put_nowait(ProviderError(ProviderState.NETWORK_ERROR, "DHAN_FEED_DISCONNECTED"))
            except asyncio.QueueFull: pass

    def _decode_ticker(self, packet):
        if len(packet) < 16: return None
        code = packet[0]
        if code != 2: return None
        security_id = str(struct.unpack_from("<I", packet, 4)[0])
        price = struct.unpack_from("<f", packet, 8)[0]
        ltt = struct.unpack_from("<I", packet, 12)[0]
        instrument_id = self.security_to_instrument.get(security_id, security_id)
        # Dhan's NSE feed encodes LTT as an India-local wall-clock epoch.
        # Normalize it before risk freshness checks compare it with UTC now.
        ts = datetime.fromtimestamp(ltt, timezone.utc) - timedelta(hours=5, minutes=30)
        return {"instrument_id": instrument_id, "event_type": "QUOTE", "exchange_ts": ts,
                "received_ts": datetime.now(timezone.utc), "price_minor": round(price * 100),
                "sequence": f"{security_id}:{ltt}", "volume": None}

    async def next_event(self):
        value = await self.queue.get()
        if isinstance(value, ProviderError): raise value
        return value

    async def history(self, provider_id, start, end, interval):
        payload = {"securityId": str(provider_id), "exchangeSegment": self.segment,
                   "instrument": "EQUITY", "fromDate": str(start), "toDate": str(end),
                   "oi": False, "expiryCode": 0}
        path = "/charts/intraday" if interval in ("1m", "5m") else "/charts/historical"
        response = await asyncio.to_thread(requests.post, self.API + path,
                                            headers={"access-token": self.token, "client-id": self.client_id,
                                                     "Content-Type": "application/json"},
                                            json=payload, timeout=15)
        if response.status_code in (401, 403):
            raise ProviderError(ProviderState.AUTH_REJECTED, "DHAN_HISTORY_AUTH_REJECTED")
        if response.status_code == 429:
            raise ProviderError(ProviderState.RATE_LIMITED, "DHAN_HISTORY_RATE_LIMITED")
        response.raise_for_status()
        return response.json()

    async def instrument_reference(self, symbols):
        cached = [self.reference_cache[s] for s in symbols if s in self.reference_cache]
        if len(cached) == len(tuple(symbols)):
            return cached
        # Fetch off-loop, then parse cooperatively.  A full CSV parse in a
        # worker thread cannot be cancelled at shutdown because asyncio waits
        # for the executor during interpreter teardown.
        response = await asyncio.to_thread(
            requests.get, "https://images.dhan.co/api-data/api-scrip-master.csv", timeout=30
        )
        response.raise_for_status()
        wanted = set(symbols); result = []
        source = await asyncio.to_thread(io.StringIO, response.text)
        for index, row in enumerate(csv.DictReader(source)):
            symbol = (row.get("SEM_TRADING_SYMBOL") or row.get("SYMBOL_NAME") or "").strip()
            segment = (row.get("SEM_EXM_EXCH_ID") or row.get("EXCH_ID") or "").strip()
            if symbol in wanted and segment in {"NSE", "NSE_EQ"}:
                result.append({"symbol": symbol, "segment": self.segment,
                               "provider_security_id": row.get("SEM_SMST_SECURITY_ID") or row.get("SECURITY_ID"),
                               "tick_size": float(row.get("SEM_TICK_SIZE") or 0.05), "lot_size": 1})
            if index % 100 == 0:
                await asyncio.sleep(0)
        for item in result:
            self.reference_cache[item["symbol"]] = item
        return result


class DhanReadOnlyAdapter:
    def __init__(self, transport: DhanTransport, credentials=None):
        self.transport = transport
        self.credentials = (credentials if credentials is not None else
                           (os.environ.get("DHAN_CLIENT_ID"), os.environ.get("DHAN_ACCESS_TOKEN")))
        self.connected = False
        self.state = ProviderState.DISCONNECTED
        self.symbols = ()

    async def connect(self):
        attempts = 0
        while attempts < 2:
            attempts += 1
            try:
                if self.credentials and all(self.credentials):
                    client_id, token = self.credentials
                else:
                    client_id, token, _ = await __import__("asyncio").to_thread(acquire_token)
                    self.credentials = (client_id, token)
                await self.transport.connect(client_id, token)
                self.connected = True; self.state = ProviderState.CONNECTED
                return
            except AuthError as exc:
                self.state = ProviderState.AUTH_REQUIRED if exc.code in {"AUTH_REQUIRED", "INVALID_AUTH_INPUT"} else ProviderState.AUTH_REJECTED
                raise ProviderError(self.state, f"DHAN_{exc.code}") from exc
            except ProviderError as exc:
                if exc.state != ProviderState.AUTH_REJECTED or attempts >= 2:
                    raise
                self.credentials = None
            except Exception as exc:
                self.state = ProviderState.NETWORK_ERROR
                raise ProviderError(self.state, "DHAN_NETWORK_ERROR") from exc

    async def disconnect(self):
        try: await self.transport.disconnect()
        finally: self.connected = False; self.state = ProviderState.DISCONNECTED; self.symbols = ()

    async def force_disconnect(self):
        """Interrupt an active read loop and wake the supervisor for retry."""
        await self.disconnect()
        try:
            self.transport.queue.put_nowait(
                ProviderError(ProviderState.DISCONNECTED, "DHAN_DISCONNECTED")
            )
        except (AttributeError, asyncio.QueueFull):
            pass

    async def reconnect(self):
        await self.disconnect(); await self.connect()

    async def subscribe(self, symbols):
        if not self.connected: raise ProviderError(ProviderState.DISCONNECTED, "DHAN_NOT_CONNECTED")
        try:
            await self.transport.subscribe(tuple(symbols)); self.symbols = tuple(symbols)
        except ProviderError: raise
        except Exception as exc:
            self.state = ProviderState.SUBSCRIPTION_ERROR
            raise ProviderError(self.state, "DHAN_SUBSCRIPTION_ERROR") from exc

    async def next_event(self):
        try:
            raw = await self.transport.next_event()
            return MarketEvent(raw["instrument_id"], "DHAN", raw.get("event_type", "QUOTE"),
                               utc(raw["exchange_ts"]), utc(raw.get("received_ts", raw["exchange_ts"])),
                               raw.get("price_minor"), raw.get("volume"), raw.get("sequence"), "dhan")
        except ProviderError: raise
        except Exception as exc:
            self.state = ProviderState.NETWORK_ERROR
            raise ProviderError(self.state, "DHAN_NETWORK_ERROR") from exc

    async def hydrate(self, provider_id, start, end, interval):
        try:
            return await self.transport.history(provider_id, start, end, interval)
        except ProviderError: raise
        except Exception as exc:
            self.state = ProviderState.DEGRADED
            raise ProviderError(self.state, "DHAN_HYDRATION_ERROR") from exc
