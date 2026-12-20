import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote
from zoneinfo import ZoneInfo

from .config import Config
from .types import FoundationError

VERSION = 4
CHECKSUM = "cp4-sessions-controls-events-instruments-candles-economic-intelligence-v4"
TABLES = {"schema_migrations", "sessions", "controls", "events", "instruments", "candles",
          "paper_controls", "proposals", "orders", "fills", "protective_plans",
          "intelligence_runs", "intelligence_decisions"}
SCHEMA = (
    "CREATE TABLE schema_migrations (version INTEGER PRIMARY KEY, checksum TEXT NOT NULL)",
    """CREATE TABLE sessions (
        id INTEGER PRIMARY KEY, exchange_date TEXT NOT NULL, started_at TEXT NOT NULL,
        ended_at TEXT, end_reason TEXT)""",
    """CREATE TABLE controls (
        id INTEGER PRIMARY KEY CHECK(id=1),
        desired_running INTEGER NOT NULL CHECK(desired_running IN (0,1)))""",
    """CREATE TABLE paper_controls (
        id INTEGER PRIMARY KEY CHECK(id=1), emergency_halt INTEGER NOT NULL CHECK(emergency_halt IN (0,1)))""",
    """CREATE TABLE events (
        id INTEGER PRIMARY KEY, session_id INTEGER REFERENCES sessions(id),
        timestamp TEXT NOT NULL, kind TEXT NOT NULL,
        message TEXT NOT NULL CHECK(length(message)<=512))""",
    """CREATE TABLE instruments (
        canonical_id TEXT PRIMARY KEY, exchange TEXT NOT NULL, segment TEXT NOT NULL,
        symbol TEXT NOT NULL, provider_security_id TEXT NOT NULL, tick_size REAL NOT NULL,
        lot_size INTEGER NOT NULL, tradable INTEGER NOT NULL CHECK(tradable IN (0,1)),
        UNIQUE(exchange, segment, symbol), UNIQUE(segment, provider_security_id))""",
    """CREATE TABLE candles (
        id INTEGER PRIMARY KEY, canonical_id TEXT NOT NULL REFERENCES instruments(canonical_id),
        interval TEXT NOT NULL CHECK(interval IN ('1m','5m')), bucket_start TEXT NOT NULL,
        bucket_end TEXT NOT NULL, open_minor INTEGER NOT NULL, high_minor INTEGER NOT NULL,
        low_minor INTEGER NOT NULL, close_minor INTEGER NOT NULL, volume REAL,
        provider TEXT NOT NULL, provenance TEXT NOT NULL, completion_status TEXT NOT NULL,
        UNIQUE(canonical_id, interval, bucket_start))""",
    """CREATE TABLE proposals (
        proposal_id TEXT PRIMARY KEY, session_id INTEGER REFERENCES sessions(id), canonical_id TEXT NOT NULL REFERENCES instruments(canonical_id),
        side TEXT NOT NULL CHECK(side IN ('BUY','SELL')), quantity INTEGER NOT NULL CHECK(quantity>0), entry_price_minor INTEGER NOT NULL CHECK(entry_price_minor>0),
        stop_price_minor INTEGER NOT NULL CHECK(stop_price_minor>0), target_price_minor INTEGER NOT NULL CHECK(target_price_minor>0), strategy TEXT NOT NULL,
        confidence REAL, created_at TEXT NOT NULL, expires_at TEXT NOT NULL, data_timestamp TEXT NOT NULL,
        status TEXT NOT NULL CHECK(status IN ('PENDING','APPROVED','REJECTED','EXECUTED','EXPIRED')))""",
    """CREATE TABLE orders (
        order_id TEXT PRIMARY KEY, proposal_id TEXT REFERENCES proposals(proposal_id), position_id TEXT NOT NULL,
        kind TEXT NOT NULL CHECK(kind IN ('ENTRY','EXIT')), side TEXT NOT NULL CHECK(side IN ('BUY','SELL')), quantity INTEGER NOT NULL CHECK(quantity>0),
        status TEXT NOT NULL CHECK(status IN ('FILLED','REJECTED')), reason TEXT, created_at TEXT NOT NULL,
        UNIQUE(proposal_id), UNIQUE(position_id,kind))""",
    """CREATE TABLE fills (
        fill_id TEXT PRIMARY KEY, order_id TEXT NOT NULL UNIQUE REFERENCES orders(order_id), position_id TEXT NOT NULL,
        side TEXT NOT NULL CHECK(side IN ('BUY','SELL')), quantity INTEGER NOT NULL CHECK(quantity>0), price_minor INTEGER NOT NULL CHECK(price_minor>0),
        quote_timestamp TEXT NOT NULL, received_timestamp TEXT NOT NULL, charges_minor INTEGER NOT NULL CHECK(charges_minor>=0), charge_model TEXT NOT NULL)""",
    """CREATE TABLE protective_plans (
        position_id TEXT PRIMARY KEY, canonical_id TEXT NOT NULL REFERENCES instruments(canonical_id), stop_price_minor INTEGER NOT NULL CHECK(stop_price_minor>0),
        target_price_minor INTEGER NOT NULL CHECK(target_price_minor>0), eod_policy TEXT NOT NULL,
        status TEXT NOT NULL CHECK(status IN ('ARMED','TRIGGERED','CLOSED')), created_at TEXT NOT NULL)""",
    """CREATE TABLE intelligence_runs (
        cycle_id TEXT PRIMARY KEY, session_id INTEGER REFERENCES sessions(id), exchange_date TEXT NOT NULL,
        decision_time TEXT NOT NULL, market_as_of TEXT NOT NULL, latest_completed_5m_bar TEXT NOT NULL,
        provider TEXT NOT NULL, model TEXT NOT NULL, prompt_version TEXT NOT NULL, schema_version TEXT NOT NULL,
        input_hash TEXT NOT NULL, status TEXT NOT NULL CHECK(status IN ('RUNNING','VALID','INVALID','STALE','FAILED')),
        latency_ms INTEGER, error_code TEXT, created_at TEXT NOT NULL, completed_at TEXT)""",
    """CREATE TABLE intelligence_decisions (
        cycle_id TEXT PRIMARY KEY REFERENCES intelligence_runs(cycle_id), decision TEXT NOT NULL,
        result_json TEXT NOT NULL CHECK(length(result_json)<=16384), validation_result TEXT NOT NULL,
        proposal_count INTEGER NOT NULL CHECK(proposal_count>=0), created_at TEXT NOT NULL)""",
)


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def validate(connection: sqlite3.Connection) -> None:
    if connection.execute("PRAGMA page_size").fetchone()[0] != 4096:
        raise FoundationError("UNSUPPORTED_DATABASE_PAGE_SIZE")
    rows = connection.execute("SELECT version,checksum FROM schema_migrations").fetchall()
    if rows != [(VERSION, CHECKSUM)]:
        raise FoundationError("INCOMPATIBLE_DATABASE_VERSION_OR_MIGRATION")
    names = {r[0] for r in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if names != TABLES:
        raise FoundationError("INVALID_DATABASE_SCHEMA")
    if connection.execute("PRAGMA quick_check").fetchone()[0] != "ok":
        raise FoundationError("CORRUPTED_DATABASE")
    if connection.execute("PRAGMA foreign_key_check").fetchone() is not None:
        raise FoundationError("INVALID_DATABASE_FOREIGN_KEYS")
    if connection.execute("SELECT id,desired_running FROM controls").fetchall() not in (
        [(1, 0)], [(1, 1)]
    ):
        raise FoundationError("INVALID_DATABASE_CONTROLS")
    if connection.execute("SELECT id,emergency_halt FROM paper_controls").fetchall() not in ([(1, 0)], [(1, 1)]):
        raise FoundationError("INVALID_DATABASE_PAPER_CONTROLS")


def inspect_database(path: Path) -> dict:
    if not path.exists():
        return {"state": "ABSENT", "version": None, "session": None}
    connection = None
    try:
        connection = sqlite3.connect(f"file:{quote(str(path))}?mode=ro", uri=True, timeout=0.2)
        connection.execute("PRAGMA query_only=ON")
        validate(connection)
        row = connection.execute(
            "SELECT id,exchange_date,ended_at,end_reason FROM sessions ORDER BY id DESC LIMIT 1"
        ).fetchone()
        return {
            "state": "READY", "version": VERSION,
            "session": None if row is None else {
                "id": row[0], "exchange_date": row[1], "ended_at": row[2], "end_reason": row[3]
            },
        }
    except (sqlite3.Error, FoundationError) as exc:
        return {"state": "ERROR", "version": None, "session": None, "error": str(exc)[:512]}
    finally:
        if connection is not None:
            connection.close()


class Database:
    def __init__(self, config: Config):
        self.config = config
        self.connection = sqlite3.connect(config.database, timeout=0.2, isolation_level=None)
        self.session_id: int | None = None
        try:
            existing = self.connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
            if existing:
                self._migrate_existing()
            self.connection.execute("PRAGMA foreign_keys=ON")
            self.connection.execute("PRAGMA synchronous=FULL")
            self.connection.execute("PRAGMA journal_mode=WAL")
            self.connection.execute("PRAGMA wal_autocheckpoint=16")
            self.connection.execute("PRAGMA journal_size_limit=65536")
            with self.transaction():
                tables = self.connection.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).fetchall()
                if not tables:
                    for statement in SCHEMA:
                        self.connection.execute(statement)
                    self.connection.execute(
                        "INSERT INTO schema_migrations VALUES(?,?)", (VERSION, CHECKSUM)
                    )
                    self.connection.execute("INSERT INTO controls VALUES(1,0)")
                    self.connection.execute("INSERT INTO paper_controls VALUES(1,0)")
                validate(self.connection)
        except Exception:
            self.connection.close()
            raise

    def _migrate_existing(self) -> None:
        rows = self.connection.execute("SELECT version,checksum FROM schema_migrations").fetchall()
        if rows == [(1, "cp1-sessions-controls-events-v1")]:
            with self.connection:
                for index in (3, 5, 6, 7, 8, 9, 10, 11, 12):
                    statement = SCHEMA[index]
                    self.connection.execute(statement)
                self.connection.execute("INSERT INTO paper_controls VALUES(1,0)")
                self.connection.execute("DELETE FROM schema_migrations")
                self.connection.execute("INSERT INTO schema_migrations VALUES(?,?)", (VERSION, CHECKSUM))
            return
        if rows == [(2, "cp2-sessions-controls-events-instruments-candles-v2")]:
            with self.transaction():
                self.connection.execute(SCHEMA[3])
                self.connection.execute("INSERT INTO paper_controls VALUES(1,0)")
                for statement in SCHEMA[7:]:
                    self.connection.execute(statement)
                self.connection.execute("DELETE FROM schema_migrations")
                self.connection.execute("INSERT INTO schema_migrations VALUES(?,?)", (VERSION, CHECKSUM))
            return
        if rows == [(3, "cp3-sessions-controls-events-instruments-candles-economic-v3")]:
            with self.transaction():
                self.connection.execute(SCHEMA[11])
                self.connection.execute(SCHEMA[12])
                self.connection.execute("DELETE FROM schema_migrations")
                self.connection.execute("INSERT INTO schema_migrations VALUES(?,?)", (VERSION, CHECKSUM))
            return
        if rows == [(VERSION, CHECKSUM)]:
            # Complete an interrupted CP3 migration before normal validation.
            if self.connection.execute("SELECT count(*) FROM paper_controls").fetchone()[0] == 0:
                with self.transaction():
                    self.connection.execute("INSERT INTO paper_controls VALUES(1,0)")
            return
        validate(self.connection)

    def _check_wal(self) -> None:
        # Checkpointing is an operational hint, never a write admission gate. SQLite's
        # autocheckpoint and bounded diagnostics keep WAL growth manageable while a
        # reader is active.
        return None

    @contextmanager
    def transaction(self):
        self._check_wal()
        self.connection.execute("BEGIN IMMEDIATE")
        try:
            yield
            self.connection.commit()
        except Exception:
            self.connection.rollback()
            raise

    def _event(self, kind: str, message: str) -> None:
        self.connection.execute(
            "INSERT INTO events(session_id,timestamp,kind,message) VALUES(?,?,?,?)",
            (self.session_id, utc_now(), kind, message[:512]),
        )
        self.connection.execute(
            "DELETE FROM events WHERE id NOT IN (SELECT id FROM events ORDER BY id DESC LIMIT ?)",
            (self.config.event_retention,),
        )

    def begin_session(self) -> int:
        with self.transaction():
            abandoned = self.connection.execute(
                "SELECT count(*) FROM sessions WHERE ended_at IS NULL"
            ).fetchone()[0]
            self.connection.execute(
                "UPDATE sessions SET ended_at=?,end_reason='CRASH_RECOVERED' WHERE ended_at IS NULL",
                (utc_now(),),
            )
            today = datetime.now(ZoneInfo("Asia/Kolkata")).date().isoformat()
            row = self.connection.execute(
                "INSERT INTO sessions(exchange_date,started_at) VALUES(?,?)", (today, utc_now())
            )
            self.session_id = row.lastrowid
            self.connection.execute("UPDATE controls SET desired_running=1 WHERE id=1")
            # Events reference sessions; prune old diagnostics before removing old sessions.
            cutoff = self.connection.execute(
                "SELECT id FROM sessions ORDER BY id DESC LIMIT 1 OFFSET ?",
                (self.config.session_retention - 1,),
            ).fetchone()
            if cutoff:
                self.connection.execute("DELETE FROM events WHERE session_id<?", cutoff)
                self.connection.execute("DELETE FROM sessions WHERE id<?", cutoff)
            self._event("START", f"Recovered {abandoned} interrupted session(s)")
        return abandoned

    def event(self, kind: str, message: str) -> None:
        with self.transaction():
            self._event(kind, message)

    def finish(self, reason: str) -> None:
        with self.transaction():
            self.connection.execute("UPDATE controls SET desired_running=0 WHERE id=1")
            self.connection.execute(
                "UPDATE sessions SET ended_at=?,end_reason=? WHERE id=?",
                (utc_now(), reason, self.session_id),
            )
            self._event("STOP", reason)

    def close(self) -> None:
        self.connection.close()

    def emergency_halt(self, active: bool) -> None:
        with self.transaction():
            self.connection.execute("UPDATE paper_controls SET emergency_halt=? WHERE id=1", (int(active),))
            self._event("EMERGENCY_HALT", "ACTIVE" if active else "CLEARED")

    def is_halted(self) -> bool:
        return bool(self.connection.execute("SELECT emergency_halt FROM paper_controls WHERE id=1").fetchone()[0])

    def intelligence_cycle_seen(self, cycle_id: str) -> bool:
        return self.connection.execute(
            "SELECT 1 FROM intelligence_runs WHERE cycle_id=?", (cycle_id,)
        ).fetchone() is not None

    def intelligence_call_count(self) -> int:
        return self.connection.execute(
            "SELECT count(*) FROM intelligence_runs WHERE session_id=?", (self.session_id,)
        ).fetchone()[0]

    def record_intelligence_run(self, cycle_id: str, snapshot, provider: str, model: str, *, status: str) -> bool:
        with self.transaction():
            try:
                self.connection.execute(
                    """INSERT INTO intelligence_runs(cycle_id,session_id,exchange_date,decision_time,market_as_of,
                    latest_completed_5m_bar,provider,model,prompt_version,schema_version,input_hash,status,created_at)
                    VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (cycle_id, self.session_id, snapshot.exchange_date, utc_now(), snapshot.as_of_timestamp,
                     snapshot.latest_completed_5m_bar, provider, model, "cp4-market-intelligence-v1",
                     "cp4-decision-v1", snapshot.input_hash, status, utc_now()),
                )
                return True
            except sqlite3.IntegrityError:
                return False

    def finish_intelligence_run(self, cycle_id: str, status: str, latency_ms: int | None,
                                error_code: str | None) -> None:
        with self.transaction():
            self.connection.execute(
                "UPDATE intelligence_runs SET status=?,latency_ms=?,error_code=?,completed_at=? WHERE cycle_id=?",
                (status, latency_ms, error_code, utc_now(), cycle_id),
            )

    def persist_intelligence_decision(self, cycle_id: str, decision: str, result: dict,
                                      validation_result: str, proposal_count: int) -> None:
        encoded = json.dumps(result, sort_keys=True, separators=(",", ":"))
        if len(encoded.encode()) > 16_384:
            raise FoundationError("INTELLIGENCE_RESULT_TOO_LARGE")
        with self.transaction():
            self.connection.execute(
                """INSERT OR REPLACE INTO intelligence_decisions
                (cycle_id,decision,result_json,validation_result,proposal_count,created_at)
                VALUES(?,?,?,?,?,?)""",
                (cycle_id, decision, encoded, validation_result, proposal_count, utc_now()),
            )

    def create_proposal(self, proposal) -> bool:
        with self.transaction():
            try:
                self.connection.execute(
                    """INSERT INTO proposals(proposal_id,session_id,canonical_id,side,quantity,entry_price_minor,
                    stop_price_minor,target_price_minor,strategy,confidence,created_at,expires_at,data_timestamp,status)
                    VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (proposal.proposal_id, self.session_id, proposal.instrument_id, proposal.side, proposal.quantity,
                     proposal.entry_price_minor, proposal.stop_price_minor, proposal.target_price_minor, proposal.strategy,
                     proposal.confidence, proposal.created_at, proposal.expires_at, proposal.data_timestamp, "PENDING"))
                return True
            except sqlite3.IntegrityError:
                return False

    def open_positions(self):
        return self.connection.execute(
            """SELECT f.position_id,f.side,f.quantity,f.price_minor,f.charges_minor,p.canonical_id,
            pp.stop_price_minor,pp.target_price_minor,pp.status
            FROM fills f JOIN orders o ON o.order_id=f.order_id
            JOIN proposals p ON p.proposal_id=o.proposal_id
            LEFT JOIN protective_plans pp ON pp.position_id=f.position_id
            WHERE o.kind='ENTRY' AND NOT EXISTS
            (SELECT 1 FROM orders x WHERE x.position_id=f.position_id AND x.kind='EXIT')""").fetchall()

    def _realized_for_date(self, exchange_date: str) -> int:
        rows = self.connection.execute(
            """SELECT e.side,e.quantity,e.price_minor,e.charges_minor,x.price_minor,x.charges_minor
            FROM fills e JOIN orders eo ON eo.order_id=e.order_id
            JOIN proposals p ON p.proposal_id=eo.proposal_id
            JOIN sessions s ON s.id=p.session_id
            JOIN fills x ON x.position_id=e.position_id JOIN orders xo ON xo.order_id=x.order_id
            WHERE eo.kind='ENTRY' AND xo.kind='EXIT' AND s.exchange_date=?""",
            (exchange_date,),
        ).fetchall()
        # The session is sourced from the entry proposal, not the exit order (which has no proposal).
        total = 0
        for side, quantity, entry, entry_fee, exit_price, exit_fee in rows:
            gross = (exit_price - entry) * quantity if side == "BUY" else (entry - exit_price) * quantity
            total += gross - entry_fee - exit_fee
        return total

    def _daily_trade_count(self, exchange_date: str) -> int:
        return self.connection.execute(
            """SELECT count(*) FROM orders o JOIN proposals p ON p.proposal_id=o.proposal_id
            JOIN sessions s ON s.id=p.session_id WHERE o.kind='ENTRY' AND s.exchange_date=?""",
            (exchange_date,),
        ).fetchone()[0]

    def paper_entry(self, proposal, quote, charges_minor: int, charge_model: str, *,
                    risk, phase, now, protection_ready: bool) -> tuple[bool, str]:
        """Recheck admission and atomically commit order, fill, and protection."""
        from .paper import Proposal, _dt

        with self.transaction():
            row = self.connection.execute(
                """SELECT status,canonical_id,side,quantity,entry_price_minor,stop_price_minor,target_price_minor,
                strategy,confidence,created_at,expires_at,data_timestamp,session_id
                FROM proposals WHERE proposal_id=?""", (proposal.proposal_id,)
            ).fetchone()
            if not row:
                return False, "PROPOSAL_NOT_PERSISTED"
            (status, canonical_id, side, quantity, entry, stop, target,
             strategy, confidence, created, expiry, data_timestamp, session_id) = row
            if (canonical_id, side, quantity, entry, stop, target, strategy, confidence, created, expiry, data_timestamp) != (
                proposal.instrument_id, proposal.side, proposal.quantity, proposal.entry_price_minor,
                proposal.stop_price_minor, proposal.target_price_minor, proposal.strategy,
                proposal.confidence, proposal.created_at, proposal.expires_at, proposal.data_timestamp
            ):
                return False, "PROPOSAL_IDENTITY_MISMATCH"
            existing = self.connection.execute("SELECT order_id FROM orders WHERE proposal_id=?", (proposal.proposal_id,)).fetchone()
            if existing:
                return True, "EXECUTED"
            if status != "PENDING":
                return False, "PROPOSAL_NOT_PENDING"
            if self.is_halted():
                return False, "EMERGENCY_HALT"
            instrument = self.connection.execute(
                "SELECT exchange,segment,tradable,round(tick_size*100),lot_size FROM instruments WHERE canonical_id=?",
                (canonical_id,),
            ).fetchone()
            opened = self.open_positions()
            exchange_date = self.connection.execute("SELECT exchange_date FROM sessions WHERE id=?", (session_id,)).fetchone()[0]
            canonical_proposal = Proposal(proposal.proposal_id, canonical_id, side, quantity, entry,
                                          stop, target, strategy, confidence, created, expiry, data_timestamp)
            ok, reason = risk.validate(
                canonical_proposal, quote, phase=phase, open_positions=opened, halted=False,
                instrument=instrument or (), daily_trade_count=self._daily_trade_count(exchange_date),
                daily_realized_pnl_minor=self._realized_for_date(exchange_date),
                protection_ready=(not opened or protection_ready), now=now,
            )
            if not ok:
                self.connection.execute("UPDATE proposals SET status=? WHERE proposal_id=?",
                                        ("EXPIRED" if reason == "PROPOSAL_EXPIRED" else "REJECTED", proposal.proposal_id))
                self._event("PAPER_ENTRY_REJECTED", f"{proposal.proposal_id}:{reason}")
                return False, reason
            # A request must carry the current quote and not a proposal's stale indicative price.
            if quote.instrument_id != canonical_id:
                return False, "QUOTE_INSTRUMENT_MISMATCH"
            position_id = proposal.proposal_id
            order_id = f"{position_id}:ENTRY"; fill_id = f"{order_id}:FILL"; created = utc_now()
            self.connection.execute("UPDATE proposals SET status='EXECUTED' WHERE proposal_id=?", (position_id,))
            self.connection.execute("INSERT INTO orders VALUES(?,?,?,?,?,?,?,?,?)",
                                    (order_id, position_id, position_id, "ENTRY", proposal.side, proposal.quantity, "FILLED", "PAPER", created))
            self.connection.execute("INSERT INTO fills VALUES(?,?,?,?,?,?,?,?,?,?)",
                                    (fill_id, order_id, position_id, proposal.side, proposal.quantity, quote.price_minor,
                                     _dt(quote.provider_ts).isoformat(), _dt(quote.received_ts).isoformat(), charges_minor, charge_model))
            self.connection.execute("INSERT INTO protective_plans VALUES(?,?,?,?,?,?,?)",
                                    (position_id, canonical_id, proposal.stop_price_minor, proposal.target_price_minor,
                                     "SQUARE_OFF", "ARMED", created))
            self._event("PAPER_ENTRY", position_id)
            return True, "EXECUTED"

    def paper_exit(self, position_id: str, quote, reason: str, charges_minor: int, charge_model: str,
                   *, phase, now: datetime | None = None, quote_max_age: float = 10.0) -> str | None:
        from .paper import _dt

        now_dt = now or datetime.now(timezone.utc)
        age = (now_dt - _dt(quote.received_ts)).total_seconds()
        provider_age = (now_dt - _dt(quote.provider_ts)).total_seconds()
        if age < -2 or age > quote_max_age or provider_age < -2 or provider_age > quote_max_age:
            return None
        with self.transaction():
            entry = self.connection.execute(
                """SELECT f.quantity,f.side,p.canonical_id FROM fills f JOIN orders o ON o.order_id=f.order_id
                JOIN proposals p ON p.proposal_id=o.proposal_id WHERE f.position_id=? AND o.kind='ENTRY'""",
                (position_id,)).fetchone()
            if not entry or self.connection.execute("SELECT 1 FROM orders WHERE position_id=? AND kind='EXIT'", (position_id,)).fetchone():
                return None
            if quote.instrument_id != entry[2] or quote.price_minor <= 0:
                return None
            plan = self.connection.execute(
                "SELECT stop_price_minor,target_price_minor,status FROM protective_plans WHERE position_id=?",
                (position_id,),
            ).fetchone()
            if not plan or plan[2] != "ARMED":
                return None
            stop, target, _ = plan
            eligible = ((reason == "STOP" and quote.price_minor <= stop)
                        or (reason == "TARGET" and quote.price_minor >= target)
                        or (reason == "EOD" and getattr(phase, "value", phase) in {"POSTCLOSE", "CLOSED"}))
            if not eligible:
                return None
            order_id = f"{position_id}:EXIT"; fill_id = f"{order_id}:FILL"; now = utc_now()
            side = "SELL" if entry[1] == "BUY" else "BUY"
            self.connection.execute("INSERT INTO orders VALUES(?,?,?,?,?,?,?,?,?)",
                                    (order_id, None, position_id, "EXIT", side, entry[0], "FILLED", reason, now))
            self.connection.execute("INSERT INTO fills VALUES(?,?,?,?,?,?,?,?,?,?)",
                                    (fill_id, order_id, position_id, side, entry[0], quote.price_minor,
                                     _dt(quote.provider_ts).isoformat(), _dt(quote.received_ts).isoformat(), charges_minor, charge_model))
            self.connection.execute("UPDATE protective_plans SET status='CLOSED' WHERE position_id=?", (position_id,))
            self._event("PAPER_EXIT", f"{position_id}:{reason}")
            return order_id

    def upsert_instrument(self, instrument) -> None:
        with self.transaction():
            self.connection.execute(
                """INSERT INTO instruments(canonical_id,exchange,segment,symbol,provider_security_id,
                tick_size,lot_size,tradable) VALUES(?,?,?,?,?,?,?,?)
                ON CONFLICT(canonical_id) DO UPDATE SET exchange=excluded.exchange,
                segment=excluded.segment,symbol=excluded.symbol,provider_security_id=excluded.provider_security_id,
                tick_size=excluded.tick_size,lot_size=excluded.lot_size,tradable=excluded.tradable""",
                (instrument.canonical_id, instrument.exchange, instrument.segment, instrument.symbol,
                 instrument.provider_security_id, instrument.tick_size, instrument.lot_size,
                 int(instrument.tradable)),
            )

    def persist_candle(self, candle) -> None:
        self.persist_candles([candle])

    def persist_candles(self, candles) -> None:
        if not candles:
            return
        with self.transaction():
            rows = [(candle.instrument_id, candle.interval, candle.bucket_start.isoformat(), candle.bucket_end.isoformat(),
                     candle.open_minor, candle.high_minor, candle.low_minor, candle.close_minor, candle.volume,
                     candle.provider, candle.provenance, "COMPLETED") for candle in candles]
            self.connection.executemany(
                """INSERT INTO candles(canonical_id,interval,bucket_start,bucket_end,open_minor,high_minor,
                low_minor,close_minor,volume,provider,provenance,completion_status) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(canonical_id,interval,bucket_start) DO UPDATE SET bucket_end=excluded.bucket_end,
                open_minor=excluded.open_minor,high_minor=excluded.high_minor,low_minor=excluded.low_minor,
                close_minor=excluded.close_minor,volume=excluded.volume,provider=excluded.provider,
                provenance=excluded.provenance,completion_status=excluded.completion_status""",
                rows,
            )

    def completed_5m_count(self, bucket_end: str) -> int:
        return self.connection.execute(
            """SELECT count(*) FROM candles
            WHERE interval='5m' AND completion_status='COMPLETED' AND bucket_end=?""",
            (bucket_end,),
        ).fetchone()[0]
