import asyncio
import json
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone

import pytest

from nse_v2.calendar import ExchangeSnapshot, MarketPhase
from nse_v2.config import Config
from nse_v2.db import CHECKSUM, SCHEMA, Database
from nse_v2.instruments import Instrument, InstrumentRegistry
from nse_v2.intelligence import (
    DecisionValidator,
    FakeIntelligenceProvider,
    IntelligenceEngine,
    MarketSnapshotBuilder,
    deterministic_quantity,
)
from nse_v2.market import Candle, MarketEvent, QuoteBook
from nse_v2.paper import PaperLedger, PaperQuote, Proposal
from nse_v2.supervisor import Supervisor


AS_OF = datetime(2026, 1, 5, 10, 0, tzinfo=timezone.utc)
INSTRUMENT = Instrument("NSE", "EQUITY", "ABC", "NSE:EQUITY:ABC", "ABC", .05, 1)


def make_context(tmp_path, *, as_of=AS_OF):
    database = Database(Config(tmp_path, intelligence_provider="fake"))
    database.upsert_instrument(INSTRUMENT)
    database.begin_session()
    bars = []
    for index in range(6):
        start = datetime(2026, 1, 5, 9, 30, tzinfo=timezone.utc) + timedelta(minutes=index * 5)
        bars.append(Candle(INSTRUMENT.canonical_id, "5m", start, start + timedelta(minutes=5),
                           10000 + index, 10010 + index, 9990 + index, 10005 + index,
                           100.0 + index, "FAKE", "test"))
    database.persist_candles(bars)
    quotes = QuoteBook(1)
    quotes.update(MarketEvent(INSTRUMENT.canonical_id, "FAKE", "QUOTE", as_of, as_of,
                              10010, 10, 1, "test"))
    registry = InstrumentRegistry([INSTRUMENT])
    builder = MarketSnapshotBuilder(database, registry, quotes, 10)
    snapshot = builder.build(as_of=as_of, exchange_date=date(2026, 1, 5), phase=MarketPhase.OPEN,
                             latest_completed_bar_end=bars[-1].bucket_end, model="fake-cp4-v1")
    return database, quotes, snapshot


def valid_response(snapshot):
    item = snapshot.symbols[0]
    return {
        "decision": "PROPOSE",
        "market_regime": {"label": "OBSERVED", "confidence": .7, "reason_codes": ["CONTEXT"]},
        "proposals": [{
            "symbol": "ABC", "side": "BUY", "setup_label": "evidence-grounded",
            "confidence": .6, "stop_price_minor": 9900, "target_price_minor": 10200,
            "expected_horizon_minutes": 30, "thesis": "bounded test thesis",
            "invalidation": "price loses supplied support", "evidence_refs": [item.evidence_refs[0]],
        }],
        "uncertainty_flags": [], "no_trade_reason_codes": [],
    }


def test_snapshot_excludes_future_bars_and_quotes(tmp_path):
    database, _, snapshot = make_context(tmp_path)
    try:
        item = snapshot.symbols[0]
        assert snapshot.latest_completed_5m_bar <= snapshot.as_of_timestamp
        assert all(bar.bucket_end <= snapshot.as_of_timestamp for bar in item.bars_5m)
        assert item.eligible is True
        future = Candle(INSTRUMENT.canonical_id, "5m", AS_OF + timedelta(minutes=5),
                        AS_OF + timedelta(minutes=10), 1, 2, 1, 2, 1, "FAKE", "future")
        database.persist_candle(future)
        rebuilt = MarketSnapshotBuilder(database, InstrumentRegistry([INSTRUMENT]),
                                         snapshot_quotes := QuoteBook(1), 10)
        snapshot_quotes.update(MarketEvent(INSTRUMENT.canonical_id, "FAKE", "QUOTE", AS_OF, AS_OF,
                                            10010, 10, 2, "test"))
        rebuilt_snapshot = rebuilt.build(as_of=AS_OF, exchange_date=date(2026, 1, 5),
                                         phase=MarketPhase.OPEN,
                                         latest_completed_bar_end=datetime.fromisoformat(snapshot.latest_completed_5m_bar),
                                         model="fake")
        assert all(bar.bucket_end <= rebuilt_snapshot.as_of_timestamp
                   for bar in rebuilt_snapshot.symbols[0].bars_5m)
    finally:
        database.close()


def test_snapshot_health_blocks_missing_data(tmp_path):
    database, quotes, snapshot = make_context(tmp_path)
    database.close()
    empty_quotes = QuoteBook(1)
    second = tmp_path / "second"
    second.mkdir()
    database = Database(Config(second, intelligence_provider="fake"))
    database.upsert_instrument(INSTRUMENT)
    database.begin_session()
    database.persist_candle(Candle(INSTRUMENT.canonical_id, "5m", AS_OF - timedelta(minutes=5), AS_OF,
                                   10000, 10010, 9990, 10005, 10, "FAKE", "test"))
    try:
        result = MarketSnapshotBuilder(database, InstrumentRegistry([INSTRUMENT]), empty_quotes, 10).build(
            as_of=AS_OF, exchange_date=date(2026, 1, 5), phase=MarketPhase.OPEN,
            latest_completed_bar_end=AS_OF, model="fake")
        assert result.data_health == "DEGRADED"
        assert result.eligible_symbols == ()
    finally:
        database.close()


def test_snapshot_rejects_stale_provider_timestamp(tmp_path):
    database, quotes, _ = make_context(tmp_path)
    try:
        quotes.update(MarketEvent(INSTRUMENT.canonical_id, "FAKE", "QUOTE",
                                  AS_OF - timedelta(seconds=30), AS_OF, 10010, 10, 3, "test"))
        result = MarketSnapshotBuilder(database, InstrumentRegistry([INSTRUMENT]), quotes, 10).build(
            as_of=AS_OF, exchange_date=date(2026, 1, 5), phase=MarketPhase.OPEN,
            latest_completed_bar_end=AS_OF - timedelta(minutes=5), model="fake")
        assert result.data_health == "DEGRADED"
        assert "STALE_PROVIDER_QUOTE" in result.symbols[0].missing_data
    finally:
        database.close()


@pytest.mark.parametrize("mutate,expected", [
    (lambda r: r.update(decision="NO_TRADE"), "NO_TRADE_WITH_PROPOSALS"),
    (lambda r: r["proposals"][0].update(symbol="HALLUCINATED"), "UNKNOWN_OR_INELIGIBLE_SYMBOL"),
    (lambda r: r["proposals"][0].update(side="SELL"), "INVALID_PRICE_GEOMETRY"),
    (lambda r: r["proposals"][0].update(stop_price_minor=float("nan")), "INVALID_PRICE_GEOMETRY"),
    (lambda r: r["proposals"][0].update(stop_price_minor=9900.0), "INVALID_PRICE_GEOMETRY"),
    (lambda r: r["proposals"][0].update(target_price_minor=9000), "INVALID_PRICE_GEOMETRY"),
    (lambda r: r["proposals"][0].update(expected_horizon_minutes=0), "INVALID_HORIZON"),
])
def test_structured_decision_rejects_invalid_output(tmp_path, mutate, expected):
    database, _, snapshot = make_context(tmp_path)
    try:
        response = valid_response(snapshot)
        mutate(response)
        with pytest.raises(ValueError, match=expected):
            DecisionValidator().validate(response, snapshot)
    finally:
        database.close()


def test_no_trade_is_valid_first_class_decision(tmp_path):
    database, _, snapshot = make_context(tmp_path)
    try:
        response = {
            "decision": "NO_TRADE",
            "market_regime": {"label": "UNCERTAIN", "confidence": .4, "reason_codes": ["CHOP"]},
            "proposals": [], "uncertainty_flags": ["INSUFFICIENT_EDGE"],
            "no_trade_reason_codes": ["UNCERTAINTY"],
        }
        decision = DecisionValidator().validate(response, snapshot)
        assert decision.decision == "NO_TRADE"
        assert decision.proposals == ()
    finally:
        database.close()


def test_short_intent_is_valid_with_short_geometry(tmp_path):
    database, _, snapshot = make_context(tmp_path)
    try:
        response = valid_response(snapshot)
        response["proposals"][0].update(side="SELL", stop_price_minor=10200, target_price_minor=9900)
        decision = DecisionValidator().validate(response, snapshot)
        assert decision.proposals[0].side == "SELL"
    finally:
        database.close()


@pytest.mark.parametrize("mutate,expected", [
    (lambda r: r["proposals"].extend(dict(r["proposals"][0]) for _ in range(3)), "TOO_MANY_PROPOSALS"),
    (lambda r: r.update(extra="schema drift"), "DECISION_SCHEMA_DRIFT"),
])
def test_structured_schema_and_cardinality_fail_closed(tmp_path, mutate, expected):
    database, _, snapshot = make_context(tmp_path)
    try:
        response = valid_response(snapshot)
        mutate(response)
        with pytest.raises(ValueError, match=expected):
            DecisionValidator().validate(response, snapshot)
    finally:
        database.close()


def test_duplicate_symbol_side_is_rejected_before_cardinality(tmp_path):
    database, _, snapshot = make_context(tmp_path)
    try:
        response = valid_response(snapshot)
        response["proposals"].append(dict(response["proposals"][0]))
        with pytest.raises(ValueError, match="DUPLICATE_PROPOSAL"):
            DecisionValidator().validate(response, snapshot)
    finally:
        database.close()


def test_intelligence_cycle_is_idempotent_and_persists_result(tmp_path):
    database, _, snapshot = make_context(tmp_path)
    provider = FakeIntelligenceProvider(response=valid_response(snapshot))
    engine = IntelligenceEngine(provider, database, mode="SHADOW", timeout=1,
                                 max_staleness=1_000_000_000, max_calls=3, cooldown_cycles=2)
    try:
        async def run():
            first = engine.start(snapshot)
            assert first is not None
            result = await first
            assert result.status == "VALID"
            assert engine.start(snapshot) is None
        asyncio.run(run())
        assert provider.calls == 1
        assert database.connection.execute("SELECT count(*) FROM intelligence_runs").fetchone()[0] == 1
        assert database.connection.execute("SELECT decision FROM intelligence_decisions").fetchone()[0] == "PROPOSE"
    finally:
        database.close()


def test_timeout_fails_closed_and_does_not_touch_economics(tmp_path):
    database, _, snapshot = make_context(tmp_path)
    provider = FakeIntelligenceProvider(response=valid_response(snapshot), delay=.05)
    engine = IntelligenceEngine(provider, database, mode="PAPER_AUTO", timeout=.001,
                                 max_staleness=1_000_000_000, max_calls=3, cooldown_cycles=2)
    try:
        async def run():
            task = engine.start(snapshot)
            assert task is not None
            return await task
        result = asyncio.run(run())
        assert result.status == "FAILED" and result.error_code == "TIMEOUT"
    finally:
        database.close()


def test_provider_failure_cannot_affect_existing_paper_protection(tmp_path):
    database, _, snapshot = make_context(tmp_path)
    ledger = PaperLedger(database)
    proposal = Proposal(
        "existing-position", INSTRUMENT.canonical_id, "BUY", 50, 10010, 9900, 10200,
        "test", .5, AS_OF.isoformat(), (AS_OF + timedelta(minutes=1)).isoformat(), AS_OF.isoformat(),
    )
    quote = PaperQuote(10010, AS_OF, AS_OF, INSTRUMENT.canonical_id)
    assert database.create_proposal(proposal)
    assert ledger.submit(proposal, quote, phase=MarketPhase.OPEN, protection_ready=True, now=AS_OF) == (True, "EXECUTED")
    provider = FakeIntelligenceProvider(failure="NOT_CONFIGURED")
    engine = IntelligenceEngine(provider, database, mode="PAPER_AUTO", timeout=1,
                                 max_staleness=1_000_000_000, max_calls=3, cooldown_cycles=2)
    try:
        async def run():
            return await engine.start(snapshot)
        result = asyncio.run(run())
        assert result.status == "FAILED"
        assert len(database.open_positions()) == 1
        assert ledger.reconcile() == []
    finally:
        database.close()


def test_stale_response_is_persisted_but_never_handed_off(tmp_path):
    database, _, snapshot = make_context(tmp_path)
    provider = FakeIntelligenceProvider(response={
        "decision": "NO_TRADE", "market_regime": {"label": "OBSERVED", "confidence": .5,
        "reason_codes": []}, "proposals": [], "uncertainty_flags": [], "no_trade_reason_codes": ["LATE"]
    })
    engine = IntelligenceEngine(provider, database, mode="PAPER_AUTO", timeout=1,
                                 max_staleness=1, max_calls=3, cooldown_cycles=2)
    stale = replace(snapshot, as_of_timestamp=(datetime.now(timezone.utc) - timedelta(seconds=10)).isoformat())
    try:
        async def run():
            return await engine.start(stale)
        task = asyncio.run(run())
        assert task.status == "STALE"
        assert task.error_code == "STALE_RESPONSE"
        assert database.connection.execute("SELECT status FROM intelligence_runs").fetchone()[0] == "STALE"
    finally:
        database.close()


def test_shadow_valid_decision_has_no_economic_handoff(tmp_path):
    database, _, snapshot = make_context(tmp_path)
    provider = FakeIntelligenceProvider(response=valid_response(snapshot))
    callbacks = []
    engine = IntelligenceEngine(provider, database, mode="SHADOW", timeout=1,
                                 max_staleness=1_000_000_000, max_calls=3, cooldown_cycles=2,
                                 on_valid=lambda *_: callbacks.append(True))
    try:
        async def run():
            return await engine.start(snapshot)
        result = asyncio.run(run())
        assert result.status == "VALID"
        assert callbacks == []
        assert database.connection.execute("SELECT count(*) FROM proposals").fetchone()[0] == 0
    finally:
        database.close()


def test_deterministic_sizing_is_independent_of_confidence():
    assert deterministic_quantity(10000, 9900, 10000, 1) == 100
    assert deterministic_quantity(10000, 9900, 10000, 10) == 100
    assert deterministic_quantity(10000, 9900, 10000, 3) == 99
    assert deterministic_quantity(10000, 10000, 10000, 1) == 0


def test_cp3_schema_migrates_to_cp4_intelligence_tables(tmp_path):
    state = tmp_path / "migration"
    state.mkdir()
    import sqlite3
    connection = sqlite3.connect(state / "engine.sqlite")
    try:
        for statement in SCHEMA[:11]:
            connection.execute(statement)
        connection.execute("INSERT INTO schema_migrations VALUES(?,?)",
                           (3, "cp3-sessions-controls-events-instruments-candles-economic-v3"))
        connection.execute("INSERT INTO controls VALUES(1,0)")
        connection.execute("INSERT INTO paper_controls VALUES(1,0)")
        connection.commit()
    finally:
        connection.close()
    database = Database(Config(state, intelligence_provider="fake"))
    try:
        names = {row[0] for row in database.connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}
        assert {"intelligence_runs", "intelligence_decisions"}.issubset(names)
        assert database.connection.execute("SELECT version,checksum FROM schema_migrations").fetchone() == (4, CHECKSUM)
    finally:
        database.close()


def test_valid_intent_hands_off_to_cp3_sizing_and_paper_ledger(tmp_path, monkeypatch):
    release = tmp_path / "alpha-release.json"
    release.write_text(json.dumps({
        "research_generation": "ENGINEERING_FIXTURE",
        "hypothesis_hash": "a" * 64, "corpus_hash": "b" * 64,
        "feature_dataset_hash": "c" * 64, "model_hash": "d" * 64,
        "policy_hash": "e" * 64, "code_commit": "f" * 64,
        "development_result_hash": "1" * 64,
        "sealed_authorization_hash": "2" * 64, "sealed_result_hash": "3" * 64,
        "edge_proven": True, "sealed_unseal_count": 1,
    }), encoding="utf-8")
    config = Config(tmp_path, provider="fake", intelligence_provider="fake",
                    intelligence_mode="PAPER_AUTO", operation_mode="PAPER",
                    alpha_release_manifest_path=release, universe=("ABC",))
    supervisor = Supervisor(config)
    database = Database(config)
    database.upsert_instrument(INSTRUMENT)
    database.begin_session()
    supervisor.database = database
    supervisor.paper = PaperLedger(database)
    now = datetime.now(timezone.utc)
    supervisor.quotes.update(MarketEvent(INSTRUMENT.canonical_id, "FAKE", "QUOTE", now, now,
                                         10000, 10, 1, "test"))
    monkeypatch.setattr(supervisor.clock, "snapshot", lambda: ExchangeSnapshot(
        now, date(2026, 1, 5), True, MarketPhase.OPEN, True))
    builder = MarketSnapshotBuilder(database, supervisor.registry, supervisor.quotes, 10)
    candle_end = now.replace(second=0, microsecond=0)
    database.persist_candle(Candle(INSTRUMENT.canonical_id, "5m", candle_end - timedelta(minutes=5),
                                   candle_end, 9950, 10020, 9940, 10000, 10, "FAKE", "test"))
    database.persist_candle(Candle(INSTRUMENT.canonical_id, "5m", candle_end - timedelta(minutes=10),
                                   candle_end - timedelta(minutes=5), 9940, 10000, 9930, 9950, 10, "FAKE", "test"))
    database.persist_candle(Candle(INSTRUMENT.canonical_id, "5m", candle_end - timedelta(minutes=15),
                                   candle_end - timedelta(minutes=10), 9930, 9950, 9920, 9940, 10, "FAKE", "test"))
    snapshot = builder.build(as_of=now, exchange_date=date(2026, 1, 5), phase=MarketPhase.OPEN,
                             latest_completed_bar_end=candle_end, model="fake")
    response = valid_response(snapshot)
    decision = DecisionValidator().validate(response, snapshot)
    outcome = type("Outcome", (), {"cycle_id": snapshot.cycle_id, "decision": decision})()
    try:
        asyncio.run(supervisor._on_intelligence_valid(snapshot, outcome))
        position = database.open_positions()
        assert len(position) == 1
        assert position[0][2] == deterministic_quantity(10000, 9900, 10000, 1)
        assert position[0][3] == 10000
        assert PaperLedger(database).reconcile() == []
    finally:
        database.close()
        for handler in supervisor.logger.handlers:
            handler.close()
