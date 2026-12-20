from datetime import datetime, timedelta, timezone
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import subprocess
import sys
import time

from nse_v2.calendar import MarketPhase
from nse_v2.config import Config
from nse_v2.db import Database
from nse_v2.instruments import Instrument
from nse_v2.calendar import ExchangeClock
from nse_v2.market import MarketEvent
from nse_v2.paper import PaperLedger, PaperQuote, Proposal, RiskEngine, RiskLimits
from nse_v2.supervisor import Supervisor


def make_db(tmp_path):
    (tmp_path / "state").mkdir(parents=True)
    db = Database(Config(tmp_path / "state"))
    db.upsert_instrument(Instrument("NSE", "EQUITY", "RELIANCE", "NSE:EQUITY:RELIANCE", "2885", .05, 1))
    db.begin_session()
    return db


def proposal(now):
    return Proposal("p-1", "NSE:EQUITY:RELIANCE", "BUY", 10, 10000, 9900, 10200,
                    created_at=now.isoformat(), expires_at=(now + timedelta(minutes=1)).isoformat(),
                    data_timestamp=now.isoformat())


def quote(price, now):
    return PaperQuote(price, now, now, "NSE:EQUITY:RELIANCE")


def test_atomic_entry_protection_and_idempotency(tmp_path):
    db = make_db(tmp_path); now = datetime.now(timezone.utc); ledger = PaperLedger(db)
    p = proposal(now)
    assert db.create_proposal(p)
    assert ledger.submit(p, quote(10000, now), phase=MarketPhase.OPEN, now=now) == (True, "EXECUTED")
    assert ledger.submit(p, quote(10000, now), phase=MarketPhase.OPEN, now=now) == (True, "EXECUTED")
    assert len(db.open_positions()) == 1
    assert db.connection.execute("select count(*) from fills").fetchone()[0] == 1
    assert ledger.reconcile() == []
    db.close()


def test_stop_and_target_are_single_shot(tmp_path):
    db = make_db(tmp_path); now = datetime.now(timezone.utc); ledger = PaperLedger(db); p = proposal(now)
    db.create_proposal(p); ledger.submit(p, quote(10000, now), phase=MarketPhase.OPEN, now=now)
    assert len(ledger.protect(quote(9890, now), phase=MarketPhase.OPEN)) == 1
    assert len(ledger.protect(quote(9890, now), phase=MarketPhase.OPEN)) == 0
    assert not db.open_positions()
    db.close()


def test_short_entry_uses_directional_protection_and_closes_once(tmp_path):
    db = make_db(tmp_path); now = datetime.now(timezone.utc); ledger = PaperLedger(db)
    p = Proposal("short-1", "NSE:EQUITY:RELIANCE", "SELL", 10, 10000, 10100, 9900,
                 created_at=now.isoformat(), expires_at=(now + timedelta(minutes=1)).isoformat(),
                 data_timestamp=now.isoformat())
    db.create_proposal(p)
    assert ledger.submit(p, quote(10000, now), phase=MarketPhase.OPEN, protection_ready=True, now=now) == (True, "EXECUTED")
    assert len(ledger.protect(quote(9900, now), phase=MarketPhase.OPEN, now=now)) == 1
    assert ledger.protect(quote(9900, now), phase=MarketPhase.OPEN, now=now) == []
    assert not db.open_positions()
    assert ledger.reconcile() == []
    db.close()


def test_stale_quote_halt_and_limits_block_entry(tmp_path):
    db = make_db(tmp_path); now = datetime.now(timezone.utc); p = proposal(now)
    db.create_proposal(p); ledger = PaperLedger(db, RiskEngine(RiskLimits(max_capital_minor=1)))
    assert ledger.submit(p, quote(10000, now - timedelta(minutes=1)), phase=MarketPhase.OPEN, now=now) == (False, "STALE_QUOTE")
    db.emergency_halt(True)
    p2 = Proposal("p-halt", p.instrument_id, p.side, p.quantity, p.entry_price_minor, p.stop_price_minor,
                  p.target_price_minor, created_at=now.isoformat(), expires_at=(now + timedelta(minutes=1)).isoformat(),
                  data_timestamp=now.isoformat())
    db.create_proposal(p2)
    assert ledger.submit(p2, quote(10000, now), phase=MarketPhase.OPEN, now=now) == (False, "EMERGENCY_HALT")
    db.close()


def test_risk_caps_expiry_and_tick_sanity(tmp_path):
    now = datetime.now(timezone.utc)
    for key, limits, candidate, price, expected in (
        ("capital", RiskLimits(max_capital_minor=99_999), proposal(now), 10000, "MAX_AGGREGATE_CAPITAL"),
        ("trade-risk", RiskLimits(max_trade_risk_minor=999), proposal(now), 10000, "MAX_AGGREGATE_RISK"),
        ("daily-count", RiskLimits(max_daily_trades=0), proposal(now), 10000, "MAX_DAILY_TRADES"),
        ("tick", RiskLimits(), proposal(now), 10001, "TICK_SIZE"),
    ):
        (tmp_path / key / "state").mkdir(parents=True)
        db = Database(Config(tmp_path / key / "state"))
        db.upsert_instrument(Instrument("NSE", "EQUITY", "RELIANCE", "NSE:EQUITY:RELIANCE", "2885", .05, 1))
        db.begin_session(); db.create_proposal(candidate)
        ok, reason = PaperLedger(db, RiskEngine(limits)).submit(candidate, quote(price, now),
                                                                phase=MarketPhase.OPEN, now=now)
        assert not ok and reason == expected
        db.close()

    db = make_db(tmp_path / "expired"); expired = proposal(now)
    expired = Proposal(expired.proposal_id, expired.instrument_id, expired.side, expired.quantity,
                       expired.entry_price_minor, expired.stop_price_minor, expired.target_price_minor,
                       created_at=now.isoformat(), expires_at=(now - timedelta(seconds=1)).isoformat(),
                       data_timestamp=now.isoformat())
    db.create_proposal(expired)
    assert PaperLedger(db).submit(expired, quote(10000, now), phase=MarketPhase.OPEN,
                                  now=now) == (False, "PROPOSAL_EXPIRED")
    db.close()


def test_emergency_halt_is_durable_and_reconciliation_is_derived(tmp_path):
    db = make_db(tmp_path); db.emergency_halt(True); db.close()
    db = Database(Config(tmp_path / "state"))
    assert db.is_halted()
    db.emergency_halt(False)
    assert not db.is_halted()
    db.close()


def test_restart_reconstructs_open_position_and_protection(tmp_path):
    db = make_db(tmp_path); now = datetime.now(timezone.utc); ledger = PaperLedger(db); p = proposal(now)
    db.create_proposal(p); assert ledger.submit(p, quote(10000, now), phase=MarketPhase.OPEN, now=now)[0]
    db.close()
    db = Database(Config(tmp_path / "state"))
    assert len(db.open_positions()) == 1
    assert db.connection.execute("select status from protective_plans where position_id='p-1'").fetchone()[0] == "ARMED"
    assert PaperLedger(db).reconcile() == []
    db.close()


def test_sigkill_after_entry_commit_preserves_position_and_protection(tmp_path):
    db = make_db(tmp_path)
    state = db.config.state_dir
    db.close()
    marker = tmp_path / "entry-committed"
    child_code = r'''
import sys, time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from nse_v2.config import Config
from nse_v2.db import Database
from nse_v2.paper import PaperLedger, PaperQuote, Proposal
from nse_v2.calendar import MarketPhase
db = Database(Config(Path(sys.argv[1])))
db.session_id = db.connection.execute("select id from sessions order by id desc limit 1").fetchone()[0]
now = datetime.now(timezone.utc)
p = Proposal("p-1", "NSE:EQUITY:RELIANCE", "BUY", 10, 10000, 9900, 10200,
             created_at=now.isoformat(), expires_at=(now+timedelta(minutes=1)).isoformat(), data_timestamp=now.isoformat())
db.create_proposal(p)
assert PaperLedger(db).submit(p, PaperQuote(10000, now, now, p.instrument_id), phase=MarketPhase.OPEN, now=now)[0]
db.emergency_halt(True)
Path(sys.argv[2]).write_text("committed")
while True: time.sleep(1)
'''
    child = subprocess.Popen([sys.executable, "-c", child_code, str(state), str(marker)], cwd=Path(__file__).parents[2])
    try:
        deadline = time.monotonic() + 5
        while not marker.exists() and child.poll() is None and time.monotonic() < deadline:
            time.sleep(0.02)
        assert marker.exists(), "child never committed the entry"
        os.kill(child.pid, 9)
        child.wait(timeout=3)
    finally:
        if child.poll() is None:
            child.kill(); child.wait(timeout=3)
    recovered = Database(Config(state))
    assert len(recovered.open_positions()) == 1
    assert recovered.connection.execute("select count(*) from fills").fetchone()[0] == 1
    assert recovered.connection.execute("select count(*) from protective_plans where status='ARMED'").fetchone()[0] == 1
    assert recovered.is_halted()
    assert PaperLedger(recovered).reconcile() == []
    recovered.begin_session()
    blocked = Proposal("after-restart", "NSE:EQUITY:RELIANCE", "BUY", 10, 10000, 9900, 10200,
                       created_at=datetime.now(timezone.utc).isoformat(),
                       expires_at=(datetime.now(timezone.utc)+timedelta(minutes=1)).isoformat(),
                       data_timestamp=datetime.now(timezone.utc).isoformat())
    recovered.create_proposal(blocked)
    assert PaperLedger(recovered).submit(blocked, quote(10000, datetime.now(timezone.utc)),
                                         phase=MarketPhase.OPEN) == (False, "EMERGENCY_HALT")
    recovered.close()


def _worker_db(path):
    db = Database(Config(path))
    db.session_id = db.connection.execute("select id from sessions order by id desc limit 1").fetchone()[0]
    return db


def _submit(path, p, q, now, limits=None, protection_ready=True):
    db = _worker_db(path)
    try:
        return PaperLedger(db, RiskEngine(limits)).submit(p, q, phase=MarketPhase.OPEN,
                                                          now=now, protection_ready=protection_ready)
    finally:
        db.close()


def test_concurrent_duplicate_proposal_has_one_economic_effect(tmp_path):
    db = make_db(tmp_path); now = datetime.now(timezone.utc); p = proposal(now); db.create_proposal(p)
    path = db.config.state_dir
    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(lambda _: _submit(path, p, quote(10000, now), now), range(2)))
    assert results == [(True, "EXECUTED"), (True, "EXECUTED")]
    assert db.connection.execute("select count(*) from orders where kind='ENTRY'").fetchone()[0] == 1
    assert db.connection.execute("select count(*) from fills").fetchone()[0] == 1
    assert db.connection.execute("select count(*) from protective_plans").fetchone()[0] == 1
    db.close()


def test_concurrent_last_position_capacity_is_serialized(tmp_path):
    db = make_db(tmp_path); now = datetime.now(timezone.utc); p1 = proposal(now)
    p2 = Proposal("p-2", p1.instrument_id, "BUY", 10, 10000, 9900, 10200,
                  created_at=now.isoformat(), expires_at=(now + timedelta(minutes=1)).isoformat(),
                  data_timestamp=now.isoformat())
    db.create_proposal(p1); db.create_proposal(p2); path = db.config.state_dir
    limits = RiskLimits(max_positions=1)
    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(lambda p: _submit(path, p, quote(10000, now), now, limits), (p1, p2)))
    assert sum(ok for ok, _ in results) == 1
    assert len(db.open_positions()) == 1
    assert len(PaperLedger(db).reconcile()) == 0
    db.close()


def test_concurrent_exit_race_and_stale_eod_quote_never_fabricate_close(tmp_path):
    db = make_db(tmp_path); now = datetime.now(timezone.utc); p = proposal(now); ledger = PaperLedger(db)
    db.create_proposal(p); assert ledger.submit(p, quote(10000, now), phase=MarketPhase.OPEN, now=now)[0]
    stale = quote(9800, now - timedelta(minutes=1))
    assert ledger.protect(stale, phase=MarketPhase.POSTCLOSE, now=now) == []
    assert len(db.open_positions()) == 1
    fresh = quote(9800, now)
    path = db.config.state_dir
    def exit_once(_):
        worker = _worker_db(path)
        try:
            return PaperLedger(worker).protect(fresh, phase=MarketPhase.OPEN, now=now)
        finally:
            worker.close()
    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(exit_once, range(2)))
    assert sum(len(x) for x in results) == 1
    assert not db.open_positions()
    assert db.connection.execute("select count(*) from orders where kind='EXIT'").fetchone()[0] == 1
    assert ledger.reconcile() == []
    db.close()


def test_halt_racing_entry_is_serialized_and_durable(tmp_path):
    db = make_db(tmp_path); now = datetime.now(timezone.utc); p = proposal(now); db.create_proposal(p)
    path = db.config.state_dir
    def halt():
        worker = _worker_db(path)
        try: worker.emergency_halt(True)
        finally: worker.close()
    with ThreadPoolExecutor(2) as pool:
        entry_future = pool.submit(_submit, path, p, quote(10000, now), now)
        halt_future = pool.submit(halt)
        entry_result = entry_future.result(); halt_future.result()
    assert db.is_halted()
    assert len(db.open_positions()) in (0, 1)
    if db.open_positions():
        assert db.connection.execute("select status from protective_plans where position_id=?", (p.proposal_id,)).fetchone()[0] == "ARMED"
    assert entry_result[0] in (True, False)
    db.close()


def test_entry_rollback_before_fill_and_after_commit_recovery(tmp_path):
    db = make_db(tmp_path); now = datetime.now(timezone.utc); p = proposal(now); db.create_proposal(p)
    db.connection.execute("CREATE TRIGGER fail_entry_fill BEFORE INSERT ON fills WHEN NEW.side='BUY' BEGIN SELECT RAISE(ABORT,'injected'); END")
    try:
        PaperLedger(db).submit(p, quote(10000, now), phase=MarketPhase.OPEN, now=now)
        assert False, "trigger should abort the whole entry transaction"
    except Exception as exc:
        assert "injected" in str(exc)
    assert db.connection.execute("select count(*) from orders").fetchone()[0] == 0
    assert db.connection.execute("select count(*) from fills").fetchone()[0] == 0
    assert db.connection.execute("select count(*) from protective_plans").fetchone()[0] == 0
    db.connection.execute("DROP TRIGGER fail_entry_fill")
    assert PaperLedger(db).submit(p, quote(10000, now), phase=MarketPhase.OPEN, now=now)[0]
    path = db.config.state_dir; db.close()
    db = Database(Config(path)); assert len(db.open_positions()) == 1
    assert PaperLedger(db).reconcile() == []
    db.close()


def test_exit_transaction_rollback_then_accounting_reconciles(tmp_path):
    db = make_db(tmp_path); now = datetime.now(timezone.utc); p = proposal(now); ledger = PaperLedger(db)
    db.create_proposal(p); assert ledger.submit(p, quote(10000, now), phase=MarketPhase.OPEN, now=now)[0]
    db.connection.execute("CREATE TRIGGER fail_exit_fill BEFORE INSERT ON fills WHEN NEW.side='SELL' BEGIN SELECT RAISE(ABORT,'injected'); END")
    try:
        ledger.protect(quote(9890, now), phase=MarketPhase.OPEN, now=now)
    except Exception as exc:
        assert "injected" in str(exc)
    assert db.connection.execute("select count(*) from orders where kind='EXIT'").fetchone()[0] == 0
    assert len(db.open_positions()) == 1
    db.connection.execute("DROP TRIGGER fail_exit_fill")
    assert len(ledger.protect(quote(9890, now), phase=MarketPhase.OPEN, now=now)) == 1
    accounting = ledger.accounting()
    assert accounting["realized_pnl_minor"] == (9890 - 10000) * 10 - 50 - 49
    assert ledger.reconcile() == []
    db.close()


def test_protection_readiness_blocks_entry_and_halt_survives_reopen(tmp_path):
    db = make_db(tmp_path); now = datetime.now(timezone.utc); p = proposal(now); ledger = PaperLedger(db); db.create_proposal(p)
    assert ledger.submit(p, quote(10000, now), phase=MarketPhase.OPEN, now=now)[0]
    p2 = Proposal("p-2", p.instrument_id, "BUY", 10, 10000, 9900, 10200,
                  created_at=now.isoformat(), expires_at=(now + timedelta(minutes=1)).isoformat(),
                  data_timestamp=now.isoformat())
    db.create_proposal(p2)
    assert ledger.submit(p2, quote(10000, now), phase=MarketPhase.OPEN,
                         protection_ready=False, now=now) == (False, "PROTECTION_NOT_READY")
    db.emergency_halt(True); path = db.config.state_dir; db.close()
    db = Database(Config(path)); assert db.is_halted(); assert len(db.open_positions()) == 1; db.close()


def test_status_blocks_entries_until_open_position_has_fresh_provider_quote(tmp_path):
    state = tmp_path / "state"; state.mkdir()
    config = Config(state, provider="fake")
    supervisor = Supervisor(config)
    db = Database(config); supervisor.database = db; supervisor.paper = PaperLedger(db)
    db.upsert_instrument(Instrument("NSE", "EQUITY", "RELIANCE", "NSE:EQUITY:RELIANCE", "2885", .05, 1))
    db.begin_session()
    now = datetime(2026, 1, 5, 4, 0, tzinfo=timezone.utc)
    supervisor.clock = ExchangeClock(lambda: now)
    p = Proposal("status-position", "NSE:EQUITY:RELIANCE", "BUY", 10, 10000, 9900, 10200,
                 created_at=now.isoformat(), expires_at=(now+timedelta(minutes=1)).isoformat(), data_timestamp=now.isoformat())
    db.create_proposal(p)
    assert supervisor.paper.submit(p, PaperQuote(10000, now, now, p.instrument_id), phase=MarketPhase.OPEN, now=now)[0]
    supervisor.provider.connected = True
    before = supervisor.snapshot()["paper"]
    assert before["protection"] == "DEGRADED" and before["entries"] == "BLOCKED"
    supervisor.quotes.update(MarketEvent(p.instrument_id, "FAKE", "QUOTE", now, now, 10000, 1, 1, "test"))
    restored = supervisor.snapshot()["paper"]
    assert restored["protection"] == "HEALTHY" and restored["entries"] == "BLOCKED"
    fault_event = MarketEvent(p.instrument_id, "FAKE", "QUOTE", now, now, 10000, 1, 2, "test")
    supervisor.protection_fault = True
    supervisor._evaluate_protection_event(fault_event)
    failed = supervisor.snapshot()["paper"]
    assert failed["protection"] == "DEGRADED" and failed["entries"] == "BLOCKED"
    supervisor._evaluate_protection_event(fault_event)
    retried = supervisor.snapshot()["paper"]
    assert retried["protection"] == "HEALTHY" and retried["entries"] == "BLOCKED"
    supervisor.provider.connected = False
    disconnected = supervisor.snapshot()["paper"]
    assert disconnected["protection"] == "DEGRADED" and disconnected["entries"] == "BLOCKED"
    db.close()
    for handler in supervisor.logger.handlers[:]:
        handler.close(); supervisor.logger.removeHandler(handler)


def test_status_never_says_entries_ready_after_market_close(tmp_path):
    state = tmp_path / "state"; state.mkdir()
    config = Config(state, provider="fake")
    supervisor = Supervisor(config)
    supervisor.clock = ExchangeClock(lambda: datetime(2026, 1, 5, 11, 0, tzinfo=timezone.utc))
    supervisor.provider.connected = True
    status = supervisor.snapshot()
    assert status["calendar"] == "POSTCLOSE"
    assert status["paper"]["entries"] == "BLOCKED"
    for handler in supervisor.logger.handlers[:]:
        handler.close(); supervisor.logger.removeHandler(handler)


def test_eod_fresh_quote_closes_but_wrong_instrument_does_not(tmp_path):
    db = make_db(tmp_path); now = datetime.now(timezone.utc); p = proposal(now); ledger = PaperLedger(db)
    db.create_proposal(p); ledger.submit(p, quote(10000, now), phase=MarketPhase.OPEN, now=now)
    wrong = PaperQuote(10000, now, now, "NSE:EQUITY:OTHER")
    assert ledger.protect(wrong, phase=MarketPhase.POSTCLOSE, now=now) == []
    assert db.paper_exit(p.proposal_id, quote(10000, now), "EOD", 50, "TEST",
                         phase=MarketPhase.OPEN, now=now) is None
    assert db.paper_exit(p.proposal_id, quote(10000, now), "STOP", 50, "TEST",
                         phase=MarketPhase.OPEN, now=now) is None
    assert len(db.open_positions()) == 1
    assert len(ledger.protect(quote(10000, now), phase=MarketPhase.POSTCLOSE, now=now)) == 1
    assert not db.open_positions(); assert ledger.reconcile() == []
    db.close()


def test_reconciliation_detects_corruption_in_isolated_database(tmp_path):
    db = make_db(tmp_path); now = datetime.now(timezone.utc); p = proposal(now); ledger = PaperLedger(db)
    db.create_proposal(p); ledger.submit(p, quote(10000, now), phase=MarketPhase.OPEN, now=now)
    db.connection.execute("DELETE FROM protective_plans WHERE position_id='p-1'")
    errors = ledger.reconcile()
    assert "UNPROTECTED:p-1" in errors
    assert "ENTRY_WITHOUT_VALID_PLAN:p-1" in errors
    db.close()
