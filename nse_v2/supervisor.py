import asyncio
import json
import logging
import os
import signal
import socket
import stat
import struct
import time
from datetime import datetime, timezone, timedelta
from collections import deque
from logging.handlers import RotatingFileHandler
from json import dumps

from .adapters.fake import FakeProvider
from .adapters.dhan import DhanReadOnlyAdapter, ProviderError, ProviderState
from .calendar import ExchangeClock, MarketPhase
from .config import Config
from .db import Database
from .intelligence import (FakeIntelligenceProvider, IntelligenceEngine, IntelligenceOutcome,
                            MarketSnapshot, MarketSnapshotBuilder,
                            deterministic_quantity)
from .local_quant import LocalQuantProvider
from .instruments import Instrument, InstrumentRegistry
from .market import Candle, CandleEngine, MarketEvent, QuoteBook
from .paper import PaperLedger, PaperQuote, Proposal
from .release_gate import evaluate_alpha_release
from .types import FoundationError, Lifecycle, TemporaryProviderError, TRANSITIONS


def make_logger(config: Config) -> logging.Logger:
    path = config.state_dir / "supervisor.log"
    if path.is_symlink():
        raise FoundationError("LOG_PATH_MUST_NOT_BE_A_SYMLINK")
    logger = logging.getLogger(f"nse_v2.{os.getpid()}.{id(config)}")
    logger.setLevel(logging.INFO)
    logger.propagate = False
    handler = RotatingFileHandler(path, maxBytes=config.log_bytes, backupCount=config.log_backups)
    class StructuredFormatter(logging.Formatter):
        def format(self, record: logging.LogRecord) -> str:
            payload = {
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "session_id": getattr(record, "session_id", None),
                "mode": config.operation_mode,
                "component": getattr(record, "component", "supervisor"),
                "event": record.getMessage(),
                "symbol": getattr(record, "symbol", None),
                "decision_id": getattr(record, "decision_id", None),
                "reason_code": getattr(record, "reason_code", None),
                "level": record.levelname,
            }
            return dumps(payload, sort_keys=True, separators=(",", ":"))

    handler.setFormatter(StructuredFormatter())
    logger.addHandler(handler)
    return logger


class Supervisor:
    def __init__(self, config: Config, result_fd: int | None = None):
        self.config = config
        self.lifecycle = Lifecycle.BOOTING
        self.stop_requested = asyncio.Event()
        self.recovery_requested = asyncio.Event()
        self.provider = FakeProvider(config.event_interval, config.connect_delay, config.fake_failures)
        if config.provider == "dhan":
            # A transport is injected by production wiring; no order-capable client exists here.
            from .adapters.dhan import DhanRealTransport
            self.provider = DhanReadOnlyAdapter(DhanRealTransport())
        self.clock = ExchangeClock()
        self.registry = InstrumentRegistry(Instrument("NSE", "EQUITY", s, f"NSE:EQUITY:{s}", s,
                                                       0.05, 1) for s in config.universe)
        self.quotes = QuoteBook(len(config.universe))
        self.candles = CandleEngine(len(config.universe))
        self.started = time.monotonic()
        self.last_error: str | None = None
        self.failure_class: str | None = None
        self.recovery = "BOOTSTRAP"
        self.retry_times: deque[float] = deque(maxlen=config.retry_limit)
        self.restart_count = 0
        self.recovered_sessions = 0
        self.task_failure = False
        self.database: Database | None = None
        self.logger = make_logger(config)
        self.server: asyncio.Server | None = None
        self.handlers: set[asyncio.Task] = set()
        self.last_event: dict | None = None
        self.last_event_at = 0.0
        self.data_task: asyncio.Task | None = None
        self.result_fd = result_fd
        self.hydrated_once = False
        self.paper: PaperLedger | None = None
        self.intelligence: IntelligenceEngine | None = None
        self.snapshot_builder: MarketSnapshotBuilder | None = None
        self.intelligence_tasks: set[asyncio.Task] = set()
        self.protection_state = "IDLE"
        self.protection_fault = False
        self.protection_recovery_pending = False
        self.event_loop_lag_ms = 0.0
        self.event_loop_lag_max_ms = 0.0
        # Status must never query SQLite on the event loop.  Keep the small
        # operational counters in memory and update them at the write sites;
        # durable candle state remains authoritative in the database.
        self.candle_counts = {"1m": 0, "5m": 0}

    def transition(self, state: Lifecycle) -> None:
        if state == self.lifecycle:
            return
        if state not in TRANSITIONS[self.lifecycle]:
            raise FoundationError(f"INVALID_LIFECYCLE_TRANSITION:{self.lifecycle}->{state}")
        self.logger.info("Lifecycle %s -> %s", self.lifecycle, state)
        self.lifecycle = state

    def snapshot(self) -> dict:
        exchange = self.clock.snapshot()
        release = evaluate_alpha_release(self.config.alpha_release_manifest_path)
        fresh_count = self.quotes.fresh_count(exchange.now, self.config.quote_max_age)
        open_positions = []
        halted = False
        accounting = {"realized_pnl_minor": 0, "charges_minor": 0, "open_positions": 0}
        if self.database:
            try:
                open_positions = self.database.open_positions()
                halted = self.database.is_halted()
                if self.paper:
                    accounting = self.paper.accounting()
                if open_positions:
                    phase = exchange.phase
                    now = exchange.now
                    restored = phase.value == "OPEN" and self.provider.connected and all(
                        (quote := self.quotes.get(row[5])) is not None
                        and quote.fresh(now, self.config.quote_max_age)
                        and -2 <= (now - quote.provider_ts).total_seconds() <= self.config.quote_max_age
                        for row in open_positions
                    ) and not self.protection_fault and not self.protection_recovery_pending
                    self.protection_state = "HEALTHY" if restored else "DEGRADED"
                else:
                    self.protection_state = "IDLE"
            except Exception:
                self.protection_state = "DEGRADED"
        session_state = exchange.session_state or (
            "CONTINUOUS" if exchange.phase == MarketPhase.OPEN else exchange.phase.value
        )
        return {
            "process": "ALIVE", "pid": os.getpid(), "lifecycle": self.lifecycle.value,
            "healthy": bool(
                self.lifecycle == Lifecycle.RUNNING and self.provider.connected
                and self.data_task and not self.data_task.done()
                and time.monotonic() - self.last_event_at <= max(1, self.config.event_interval * 3)
            ),
            "database": "READY" if self.database else "OPENING", "database_version": 4,
            "provider": ("DHAN_" + getattr(self.provider, "state", ProviderState.DISCONNECTED).value)
                if self.config.provider == "dhan" else ("FAKE_CONNECTED" if self.provider.connected else "FAKE_DISCONNECTED"),
            "calendar": exchange.phase.value,
            "session_state": session_state.value if hasattr(session_state, "value") else session_state,
            "cas_eligible": exchange.cas_eligible,
            "continuous_entry_allowed": exchange.continuous_entry_allowed,
            "mode": self.config.operation_mode,
            "alpha_release_gate": release,
            "auto_entry": "ALLOWED" if (
                self.config.operation_mode == "PAPER"
                and self.config.intelligence_mode == "PAPER_AUTO"
                and release["entry_allowed"]
            ) else "BLOCKED",
            "data": {"fresh": fresh_count,
                     "total": len(self.registry.all())},
            "candles_1m": self.candle_counts["1m"], "candles_5m": self.candle_counts["5m"],
            "session": None if not self.database else self.database.session_id,
            "last_error": self.last_error, "failure_class": self.failure_class,
            "recovery": self.recovery, "restart_count": self.restart_count,
            "retry_limit": self.config.retry_limit, "recovered_sessions": self.recovered_sessions,
            "uptime": round(time.monotonic() - self.started, 3),
            "event_loop_lag_ms": round(self.event_loop_lag_ms, 3),
            "event_loop_lag_max_ms": round(self.event_loop_lag_max_ms, 3),
            "event_count": getattr(self.provider, "sequence", 0),
            "subscription": (("FAKE",) if self.config.provider == "fake" else self.provider.symbols),
            "paper_only": True, "trading_enabled": False,
            "intelligence": (self.intelligence.status() if self.intelligence else {
                "state": "BOOTING", "mode": self.config.intelligence_mode,
                "provider": self.config.intelligence_provider, "model": self.config.intelligence_model,
                "calls": 0, "max_calls": self.config.intelligence_max_calls,
                "cooldown_cycles": 0, "last_decision": None, "last_cycle_id": None,
                "last_error": None,
                "entries": "BLOCKED" if self.config.intelligence_mode == "SHADOW" else "PENDING",
            }),
            "paper": {"enabled": True, "positions": len(open_positions), "halted": halted,
                       "protection": self.protection_state,
                       "realized_pnl_minor": accounting["realized_pnl_minor"],
                       "charges_minor": accounting["charges_minor"],
                       "entries": "READY" if (
                           self.config.operation_mode == "PAPER"
                           and self.config.intelligence_mode == "PAPER_AUTO"
                           and release["entry_allowed"]
                           and exchange.continuous_entry_allowed and self.provider.connected and fresh_count > 0
                           and not halted and self.protection_state in {"HEALTHY", "IDLE"}
                       ) else "BLOCKED"},
        }

    async def handle_request(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        task = asyncio.current_task()
        if len(self.handlers) >= 16:
            writer.close()
            return
        self.handlers.add(task)
        try:
            sock = writer.get_extra_info("socket")
            _, uid, _ = struct.unpack("3i", sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
            if uid not in (os.getuid(), 0):
                writer.close()
                return
            line = await asyncio.wait_for(reader.readline(), 0.5)
            message = json.loads(line)
            if not isinstance(message, dict):
                raise ValueError("INVALID_REQUEST")
            action = message.get("action")
            if action == "stop":
                self.stop_requested.set()
            elif action == "halt":
                self.database.emergency_halt(True)
            elif action == "resume":
                self.database.emergency_halt(False)
            elif action == "reconnect_provider":
                # Do not make the control request wait for a provider close.
                # websocket close is bounded, but it is still unrelated to
                # acknowledging status/stop control.
                interrupt = getattr(self.provider, "force_disconnect", self.provider.disconnect)
                asyncio.create_task(interrupt(), name="provider-control-disconnect")
                self.recovery_requested.set()
            elif action == "inject" and self.config.test_controls:
                fault = message.get("fault")
                if fault == "disconnect":
                    await self.provider.disconnect()
                elif fault == "failure":
                    self.provider.force_failure(int(message.get("attempts", 1)))
                elif fault == "recover":
                    self.provider.force_recovery()
                    if self.recovery.startswith("EXHAUSTED"):
                        self.recovery_requested.set()
                elif fault == "task":
                    self.task_failure = True
                elif fault == "protection":
                    self.protection_fault = True
                    self.protection_recovery_pending = False
                    self.protection_state = "DEGRADED"
                else:
                    raise ValueError("UNKNOWN_TEST_FAULT")
            elif action != "status":
                raise ValueError("UNSUPPORTED_ACTION")
            reply = self.snapshot()
        except (ValueError, TypeError, asyncio.TimeoutError) as exc:
            reply = {**self.snapshot(), "request_error": str(exc)[:512]}
        except (OSError, ConnectionError):
            writer.close()
            return
        finally:
            self.handlers.discard(task)
        try:
            writer.write(json.dumps(reply).encode() + b"\n")
            await asyncio.wait_for(writer.drain(), 0.5)
        except (OSError, ConnectionError, asyncio.TimeoutError):
            pass
        finally:
            writer.close()

    async def consume(self) -> None:
        self.transition(Lifecycle.WAITING)
        await self.provider.reconnect()
        if self.config.provider == "dhan" and hasattr(self.provider.transport, "instrument_reference"):
            refs = await self.provider.transport.instrument_reference(self.config.universe)
            by_symbol = {r["symbol"]: r for r in refs if r.get("provider_security_id")}
            symbols = []
            for instrument in self.registry.all():
                ref = by_symbol.get(instrument.symbol)
                if ref:
                    symbols.append(ref["provider_security_id"])
                    self.provider.transport.security_to_instrument[ref["provider_security_id"]] = instrument.canonical_id
            if not symbols:
                raise ProviderError(ProviderState.MAPPING_ERROR, "DHAN_NO_VALID_INSTRUMENT_MAPPINGS")
            symbols = tuple(symbols)
            if not self.hydrated_once:
                asyncio.create_task(self._hydrate_dhan(refs), name="dhan-hydration")
                self.hydrated_once = True
        else:
            symbols = tuple(i.provider_security_id for i in self.registry.all())
        await self.provider.subscribe(symbols)
        while True:
            raw = await self.provider.next_event()
            if isinstance(raw, MarketEvent):
                event = raw
            else:
                instrument = self.registry.resolve("NSE", "EQUITY", raw["symbol"])
                now = datetime.now(timezone.utc)
                event = MarketEvent(instrument.canonical_id, "FAKE", raw.get("event_type", "QUOTE"),
                                    raw.get("exchange_ts", now), raw.get("received_ts", now), raw.get("price_minor"),
                                    raw.get("volume"), raw.get("sequence"), "fake")
            if self.task_failure:
                self.task_failure = False
                raise RuntimeError("CONTROLLED_TASK_FAILURE")
            self.quotes.update(event)
            self._evaluate_protection_event(event)
            self.candles.rollover(self.clock.snapshot().trading_date)
            for candle in self.candles.ingest(event):
                self.database.persist_candle(candle)
                self.candle_counts[candle.interval] = self.candle_counts.get(candle.interval, 0) + 1
                if candle.interval == "5m":
                    self._schedule_intelligence(candle)
            self.last_event = {"instrument_id": event.instrument_id, "event_type": event.event_type,
                               "price_minor": event.price_minor}  # bounded snapshot only
            self.last_event_at = time.monotonic()
            # A continuously full live-feed queue must not starve the control
            # socket, shutdown signal, or status surface.
            await asyncio.sleep(0.01)
            if self.lifecycle != Lifecycle.RUNNING:
                self.transition(Lifecycle.RUNNING)
                self.recovery = "HEALTHY" if self.restart_count == 0 else "RECOVERED"
                self.database.event("PROVIDER_READY", self.recovery)

    def _evaluate_protection_event(self, event: MarketEvent) -> None:
        if not self.paper or not self.database or not self.database.open_positions() or event.price_minor is None:
            return
        if self.protection_fault:
            self.protection_fault = False
            self.protection_recovery_pending = True
            self.protection_state = "DEGRADED"
            return
        quote = PaperQuote(event.price_minor, event.exchange_ts, event.received_ts, event.instrument_id)
        self.paper.protect(quote, phase=self.clock.snapshot().phase, now=event.received_ts)
        self.protection_recovery_pending = False
        self.protection_state = "HEALTHY"

    def _schedule_intelligence(self, candle: Candle) -> None:
        if not self.intelligence or not self.snapshot_builder:
            return
        exchange = self.clock.snapshot()
        now = datetime.now(timezone.utc)
        if exchange.phase != MarketPhase.OPEN or candle.bucket_end > now:
            return
        if self.database.completed_5m_count(candle.bucket_end.isoformat()) < len(self.registry.all()):
            return
        try:
            snapshot = self.snapshot_builder.build(
                as_of=now, exchange_date=exchange.trading_date, phase=exchange.phase,
                latest_completed_bar_end=candle.bucket_end, model=self.config.intelligence_model,
            )
        except (ValueError, KeyError) as exc:
            self.logger.info("INTELLIGENCE_SNAPSHOT_SKIPPED:%s", str(exc)[:160])
            return
        task = self.intelligence.start(snapshot)
        if task is not None:
            self.intelligence_tasks.add(task)
            task.add_done_callback(self.intelligence_tasks.discard)

    async def _on_intelligence_valid(self, snapshot: MarketSnapshot, outcome: IntelligenceOutcome) -> None:
        if (self.config.intelligence_mode != "PAPER_AUTO" or not outcome.decision
                or outcome.decision.decision != "PROPOSE"):
            return
        release = evaluate_alpha_release(self.config.alpha_release_manifest_path)
        if self.config.operation_mode != "PAPER" or not release["entry_allowed"]:
            if self.database:
                self.database.event("AI_PROPOSAL_REJECTED", release["reason"])
            return
        if not self.paper or not self.database:
            return
        now = datetime.now(timezone.utc)
        for intent in outcome.decision.proposals:
            instrument = self.registry.resolve("NSE", "EQUITY", intent.symbol)
            quote = self.quotes.get(instrument.canonical_id)
            if quote is None or not quote.fresh(now, self.config.quote_max_age):
                self.database.event("AI_PROPOSAL_REJECTED", f"{outcome.cycle_id}:{intent.symbol}:STALE_QUOTE")
                continue
            lot_size = instrument.lot_size
            capacity = self.paper.risk.limits.max_trade_risk_minor
            quantity = deterministic_quantity(quote.price_minor, intent.stop_price_minor, capacity, lot_size)
            if quantity <= 0:
                self.database.event("AI_PROPOSAL_REJECTED", f"{outcome.cycle_id}:{intent.symbol}:NO_RISK_CAPACITY")
                continue
            created = now.isoformat()
            proposal_id = f"{outcome.cycle_id}:{intent.symbol}:{intent.side}"
            proposal = Proposal(
                proposal_id, instrument.canonical_id, intent.side, quantity, quote.price_minor,
                intent.stop_price_minor, intent.target_price_minor, intent.setup_label,
                intent.confidence, created,
                (now + timedelta(seconds=min(30.0, self.config.intelligence_max_staleness))).isoformat(),
                quote.received_ts.isoformat(),
            )
            if not self.database.create_proposal(proposal):
                continue
            accepted, reason = self.paper.submit(
                proposal, PaperQuote(quote.price_minor, quote.provider_ts, quote.received_ts, quote.instrument_id),
                phase=self.clock.snapshot().phase,
                protection_ready=self.protection_state in {"IDLE", "HEALTHY"}, now=now,
            )
            self.database.event("AI_PROPOSAL_HANDOFF", f"{proposal_id}:{reason}")
            if not accepted:
                self.logger.info("AI_PROPOSAL_REJECTED:%s:%s", proposal_id, reason)

    async def _hydrate_dhan(self, refs):
        today = self.clock.snapshot().trading_date
        groups = {}
        one_minute = []
        for ref in refs:
            try:
                payload = await self.provider.hydrate(ref["provider_security_id"], today, today, "1m")
                fields = [payload.get(k, []) for k in ("timestamp", "open", "high", "low", "close", "volume")]
                for row in zip(*fields):
                    ts, op, hi, lo, cl, vol = row
                    start = datetime.fromtimestamp(float(ts), timezone.utc).replace(second=0, microsecond=0)
                    instrument = self.registry.resolve("NSE", "EQUITY", ref["symbol"])
                    candle = Candle(instrument.canonical_id, "1m", start, start + timedelta(minutes=1),
                                    round(float(op) * 100), round(float(hi) * 100), round(float(lo) * 100),
                                    round(float(cl) * 100), float(vol) if vol is not None else None,
                                    "DHAN", "hydrated")
                    one_minute.append(candle)
                    bucket = start.replace(minute=start.minute - start.minute % 5)
                    groups.setdefault((instrument.canonical_id, bucket), []).append(candle)
            except Exception as exc:
                self.logger.warning("HYDRATION_SYMBOL_DEGRADED:%s", ref.get("symbol", "unknown"))
        five_minute = []
        for (instrument_id, bucket), bars in groups.items():
            if not bars:
                continue
            merged = Candle(instrument_id, "5m", bucket, bucket + timedelta(minutes=5),
                            bars[0].open_minor, max(x.high_minor for x in bars), min(x.low_minor for x in bars),
                            bars[-1].close_minor, sum(x.volume or 0 for x in bars), "DHAN", "hydrated")
            five_minute.append(merged)
        hydrated = one_minute + five_minute
        self.database.persist_candles(hydrated)
        for candle in hydrated:
            self.candle_counts[candle.interval] = self.candle_counts.get(candle.interval, 0) + 1

    async def provider_task(self) -> None:
        while not self.stop_requested.is_set():
            task = asyncio.create_task(self.consume(), name="fake-market-data")
            self.data_task = task
            try:
                await task
            except asyncio.CancelledError:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
                raise
            except ProviderError as exc:
                await self.provider.disconnect()
                if self.database and self.database.open_positions():
                    self.protection_state = "DEGRADED"
                self.logger.warning("PROVIDER_ERROR:%s", exc.state.value)
                if exc.state in {ProviderState.AUTH_REQUIRED, ProviderState.AUTH_REJECTED}:
                    if self.lifecycle != Lifecycle.NEEDS_AUTH:
                        self.transition(Lifecycle.NEEDS_AUTH)
                    self.recovery = "HUMAN_AUTH_REQUIRED"
                    self.last_error = f"{exc.state.value}: {exc}"[:512]
                    self.database.event("AUTH_REQUIRED", self.last_error)
                    while not self.stop_requested.is_set():
                        await asyncio.sleep(1)
                    break
                else:
                    if self.lifecycle == Lifecycle.NEEDS_AUTH:
                        self.transition(Lifecycle.WAITING)
                    self.transition(Lifecycle.DEGRADED)
                self.failure_class = exc.state.value
                self.last_error = f"{exc.state.value}: {exc}"[:512]
                self.database.event("FAILURE", self.last_error)
                await asyncio.sleep(self.config.retry_base)
            except FoundationError:
                raise
            except Exception as exc:
                await self.provider.disconnect()
                self.transition(Lifecycle.DEGRADED)
                self.failure_class = "TEMPORARY_PROVIDER" if isinstance(exc, TemporaryProviderError) else "TASK_ERROR"
                self.last_error = f"{self.failure_class}: {exc}"[:512].replace("\n", " ")
                self.database.event("FAILURE", self.last_error)
                self.logger.warning("%s", self.last_error)
                now = time.monotonic()
                while self.retry_times and now - self.retry_times[0] > self.config.retry_window:
                    self.retry_times.popleft()
                if len(self.retry_times) >= self.config.retry_limit:
                    self.recovery = "EXHAUSTED; retries paused"
                    self.database.event("RETRY_EXHAUSTED", self.recovery)
                    self.logger.error("%s", self.recovery)
                    await self.recovery_requested.wait()
                    self.recovery_requested.clear()
                    self.retry_times.clear()
                self.retry_times.append(time.monotonic())
                self.restart_count += 1
                delay = min(self.config.retry_max, self.config.retry_base * 2 ** (len(self.retry_times) - 1))
                self.recovery = f"RETRY {len(self.retry_times)}/{self.config.retry_limit} in {delay:.3f}s"
                await asyncio.sleep(delay)

    async def event_loop_watchdog(self) -> None:
        interval = 0.1
        while not self.stop_requested.is_set():
            deadline = time.monotonic() + interval
            await asyncio.sleep(interval)
            lag = max(0.0, (time.monotonic() - deadline) * 1000.0)
            self.event_loop_lag_ms = lag
            self.event_loop_lag_max_ms = max(self.event_loop_lag_max_ms, lag)

    async def run(self) -> None:
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGTERM, signal.SIGINT):
            loop.add_signal_handler(sig, self.stop_requested.set)
        worker = stop_waiter = watchdog = None
        reason = "CLEAN_STOP"
        try:
            if self.config.socket.exists():
                if not stat.S_ISSOCK(self.config.socket.lstat().st_mode):
                    raise FoundationError("CONTROL_SOCKET_PATH_IS_NOT_A_SOCKET")
                self.config.socket.unlink()  # Stale, disposable endpoint; OS lock is already held.
            self.server = await asyncio.start_unix_server(
                self.handle_request, path=str(self.config.socket), limit=4096
            )
            os.chmod(self.config.socket, 0o600)
            self.transition(Lifecycle.RECOVERING)
            self.database = Database(self.config)
            self.paper = PaperLedger(self.database)
            if self.database.open_positions():
                self.protection_state = "DEGRADED"
            # One startup read reconstructs the display counters after a
            # restart; the live control path never performs SQLite queries.
            for interval in self.candle_counts:
                row = self.database.connection.execute(
                    "SELECT count(*) FROM candles WHERE interval=?", (interval,)
                ).fetchone()
                self.candle_counts[interval] = int(row[0]) if row else 0
            for instrument in self.registry.all():
                self.database.upsert_instrument(instrument)
            self.recovered_sessions = self.database.begin_session()
            if self.config.intelligence_provider == "fake":
                intelligence_provider = FakeIntelligenceProvider(model=self.config.intelligence_model)
            else:
                intelligence_provider = LocalQuantProvider(self.config.intelligence_artifact_path)
            self.snapshot_builder = MarketSnapshotBuilder(
                self.database, self.registry, self.quotes, self.config.quote_max_age
            )
            self.intelligence = IntelligenceEngine(
                intelligence_provider, self.database, mode=self.config.intelligence_mode,
                timeout=self.config.intelligence_timeout,
                max_staleness=self.config.intelligence_max_staleness,
                max_calls=self.config.intelligence_max_calls,
                cooldown_cycles=self.config.intelligence_cooldown_cycles,
                max_retries=self.config.intelligence_max_retries,
                on_valid=self._on_intelligence_valid,
            )
            if self.result_fd is not None:
                try:
                    os.write(self.result_fd, b"{}")
                except BrokenPipeError:
                    pass
                finally:
                    os.close(self.result_fd)
                    self.result_fd = None
            worker = asyncio.create_task(self.provider_task(), name="provider-supervision")
            stop_waiter = asyncio.create_task(self.stop_requested.wait())
            watchdog = asyncio.create_task(self.event_loop_watchdog(), name="event-loop-watchdog")
            done, _ = await asyncio.wait((worker, stop_waiter), return_when=asyncio.FIRST_COMPLETED)
            if worker in done:
                await worker
        except BaseException:
            reason = "FOUNDATION_FAILURE"
            raise
        finally:
            self.transition(Lifecycle.CLOSING)
            for task in (worker, stop_waiter, watchdog):
                if task:
                    task.cancel()
            await asyncio.gather(*(t for t in (worker, stop_waiter, watchdog) if t), return_exceptions=True)
            for task in tuple(self.intelligence_tasks):
                task.cancel()
            if self.intelligence_tasks:
                await asyncio.gather(*tuple(self.intelligence_tasks), return_exceptions=True)
                self.intelligence_tasks.clear()
            await self.provider.disconnect()
            if self.server:
                self.server.close()
                await self.server.wait_closed()
                if self.handlers:
                    await asyncio.gather(*tuple(self.handlers), return_exceptions=True)
                self.config.socket.unlink(missing_ok=True)
            if self.database:
                try:
                    self.database.finish(reason)
                finally:
                    self.database.close()
            self.transition(Lifecycle.STOPPED)


def run_supervisor(config: Config, lock_fd: int, result_fd: int | None = None) -> None:
    current = os.fstat(lock_fd)
    expected = config.lock.stat()
    if (current.st_dev, current.st_ino) != (expected.st_dev, expected.st_ino):
        raise FoundationError("INVALID_INHERITED_OWNER_LOCK")
    supervisor = Supervisor(config, result_fd)
    try:
        asyncio.run(supervisor.run())
    except BaseException as exc:
        supervisor.logger.error("Foundation failure: %s", str(exc)[:512].replace("\n", " "))
        raise
    finally:
        for handler in supervisor.logger.handlers[:]:
            handler.close()
            supervisor.logger.removeHandler(handler)
