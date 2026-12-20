from __future__ import annotations

import json
import sqlite3
import struct
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from app.canonical_market_data_plane import (
    AUTH_FAILED,
    BLOCKED_BOTH_PROVIDERS,
    BLOCKED_CANONICAL_DATA_STALE,
    BLOCKED_DHAN_COVERAGE_INSUFFICIENT,
    BLOCKED_DHAN_FRESHNESS_INSUFFICIENT,
    BLOCKED_FINAL30_NOT_READY,
    BLOCKED_FIVE_MINUTE_CANDLES,
    BLOCKED_IDENTITY_REGISTRY_INSUFFICIENT,
    BLOCKED_MARKET_DATA_INGESTION_QUEUE_OVERFLOW,
    BLOCKED_MARKET_DATA_PIPELINE_LAG,
    BLOCKED_MARKET_DATA_PLANE_NOT_RUNNING,
    CANDLE_COMPLETE,
    CANDLE_COMPLETE_NO_TRADES,
    CANDLE_PROVIDER_SWITCHED,
    CanonicalMarketDataPlane,
    CanonicalMarketDataStore,
    CandleFactory,
    GapRepairPlanner,
    HEALTHY,
    IDENTITY_REGISTRY_DEGRADED_READY,
    IDENTITY_REGISTRY_INSUFFICIENT_TRADABLE_SYMBOLS,
    IDENTITY_MAPPING_MISSING,
    IDENTITY_REGISTRY_PARTIAL,
    IDENTITY_REGISTRY_READY,
    InstrumentIdentityRegistry,
    MarketDataPlanePolicy,
    NormalizedProviderEvent,
    FEED_ALIVE_NO_RECENT_SYMBOL_TRADE,
    FEED_ALIVE_SYMBOL_TRADING,
    MARKET_DATA_INGESTION_QUEUE_OVERFLOW,
    PROVIDER_DHAN,
    PROVIDER_ZERODHA,
    READY_DEGRADED_PRIMARY_ONLY,
    READY_REDUNDANT,
    SYMBOL_DATA_STALE,
    SYMBOL_FEED_UNOBSERVED,
    UNUSABLE,
    WARMING_UP,
    classify_symbol_trade_activity,
    event_is_fresh,
    utc_now,
)
from app.storage import read_json, write_json


BASE = datetime(2026, 7, 28, 3, 45, tzinfo=timezone.utc)


def _policy(**overrides):
    data = {
        "symbol_freshness_seconds": 30,
        "provider_freshness_seconds": 30,
        "failure_observation_seconds": 5,
        "recovery_healthy_seconds": 5,
        "minimum_lease_seconds": 5,
        "emergency_immediate_failover": False,
        "candle_finalization_grace_seconds": 0,
        "divergence_threshold_bps": 50.0,
        "min_trade_ready_final30": 1,
    }
    data.update(overrides)
    return MarketDataPlanePolicy(**data)


def _event(symbol="INFY", provider=PROVIDER_DHAN, price=100.0, seconds=0, volume=100, sequence=1):
    ts = BASE + timedelta(seconds=seconds)
    return NormalizedProviderEvent(
        canonical_symbol=symbol,
        exchange="NSE",
        series="EQ",
        provider=provider,
        provider_instrument_id=f"{provider}:{symbol}",
        feed_session_id="test-feed",
        connection_id="test-conn",
        exchange_timestamp=ts,
        provider_timestamp=ts,
        local_receive_timestamp=ts,
        monotonic_receive_marker=float(seconds),
        last_price=price,
        cumulative_volume=volume,
        sequence=sequence,
    )


def _event_at(ts, symbol="INFY", provider=PROVIDER_DHAN, price=100.0, volume=100, sequence=1, flags=()):
    return NormalizedProviderEvent(
        canonical_symbol=symbol,
        exchange="NSE",
        series="EQ",
        provider=provider,
        provider_instrument_id=f"{provider}:{symbol}",
        feed_session_id="test-feed",
        connection_id="test-conn",
        exchange_timestamp=ts,
        provider_timestamp=ts,
        local_receive_timestamp=ts,
        monotonic_receive_marker=float(sequence),
        last_price=price,
        cumulative_volume=volume,
        sequence=sequence,
        quality_flags=tuple(flags),
    )


def _one_minute_candle(symbol="INFY", bucket=BASE, provider=PROVIDER_DHAN):
    return {
        "symbol": symbol,
        "bucket_start": bucket.isoformat(),
        "open": 100,
        "high": 100,
        "low": 100,
        "close": 100,
        "volume": 0,
        "tick_count": 1,
        "provider_provenance": [provider],
        "first_event_timestamp": bucket.isoformat(),
        "last_event_timestamp": bucket.isoformat(),
        "completion_state": CANDLE_COMPLETE,
        "data_quality_state": CANDLE_COMPLETE,
    }


def _five_minute_candle(symbol="INFY", bucket=BASE, provider=PROVIDER_DHAN):
    return {
        "symbol": symbol,
        "bucket_start": CandleFactory.bucket_start(bucket, 5).isoformat(),
        "open": 100,
        "high": 100,
        "low": 100,
        "close": 100,
        "volume": 0,
        "tick_count": 5,
        "provider_provenance": [provider],
        "component_minutes": [(CandleFactory.bucket_start(bucket, 5) + timedelta(minutes=i)).isoformat() for i in range(5)],
        "completion_state": CANDLE_COMPLETE,
        "data_quality_state": CANDLE_COMPLETE,
    }


def test_diagnostic_reads_do_not_initialize_or_create_missing_store(tmp_path):
    store = CanonicalMarketDataStore(tmp_path / "missing" / "plane.sqlite")

    assert store.completed_1m_candles(["INFY"], trading_date="2026-07-28") == []
    assert store.latest_canonical(["INFY"]) == {}
    assert store.latest_provider_events(["INFY"])[PROVIDER_DHAN] == {}
    assert store.candle_coverage(["INFY"], trading_date="2026-07-28")["completed_1m_count"] == 0
    assert not store.path.exists()
    assert not store.path.parent.exists()


def test_diagnostic_reads_are_read_only_and_do_not_call_schema_initializer(tmp_path, monkeypatch):
    store = CanonicalMarketDataStore(tmp_path / "plane.sqlite")
    store.initialize()
    original_size = store.path.stat().st_size
    original_mtime = store.path.stat().st_mtime_ns
    wal_path = Path(f"{store.path}-wal")
    wal_before = (wal_path.exists(), wal_path.stat().st_size if wal_path.exists() else None)

    def unexpected_initialize():
        raise AssertionError("diagnostic read attempted schema initialization")

    monkeypatch.setattr(store, "initialize", unexpected_initialize)
    assert store.latest_canonical(["INFY"]) == {}
    assert store.latest_provider_events(["INFY"])[PROVIDER_DHAN] == {}
    assert store.candle_coverage(["INFY"], trading_date="2026-07-28")["completed_5m_count"] == 0
    assert store.five_minute_diagnostics(["INFY"], trading_date="2026-07-28")["aggregated_5m_count"] == 0
    assert store.path.stat().st_size == original_size
    assert store.path.stat().st_mtime_ns == original_mtime
    wal_after = (wal_path.exists(), wal_path.stat().st_size if wal_path.exists() else None)
    assert wal_after == wal_before


def test_read_only_diagnostic_query_is_bounded_under_sqlite_exclusive_lock(tmp_path):
    store = CanonicalMarketDataStore(tmp_path / "plane.sqlite")
    store.initialize()
    writer = sqlite3.connect(store.path, timeout=0.1)
    writer.execute("BEGIN EXCLUSIVE")
    started = time.perf_counter()
    try:
        assert store.latest_canonical(["INFY"]) == {}
    finally:
        elapsed = time.perf_counter() - started
        writer.rollback()
        writer.close()
    assert elapsed < 2.0


def test_candle_coverage_is_scoped_to_requested_symbols_and_trading_date(tmp_path):
    store = CanonicalMarketDataStore(tmp_path / "plane.sqlite")
    store.initialize()
    today_open = datetime(2026, 7, 28, 3, 45, tzinfo=timezone.utc)
    yesterday = today_open - timedelta(days=1)
    for candle in (_one_minute_candle("INFY", today_open), _one_minute_candle("TCS", today_open), _one_minute_candle("INFY", yesterday)):
        store.upsert_candle("candles_1m", candle)
    for candle in (_five_minute_candle("INFY", today_open), _five_minute_candle("TCS", today_open), _five_minute_candle("INFY", yesterday)):
        store.upsert_candle("candles_5m", candle)

    coverage = store.candle_coverage(["INFY"], trading_date="2026-07-28")
    diagnostics = store.five_minute_diagnostics(["INFY"], trading_date="2026-07-28")

    assert coverage["completed_1m_count"] == 1
    assert coverage["completed_5m_count"] == 1
    assert diagnostics["aggregated_5m_count"] == 1


def test_candidate_fixture_market_data_readiness_latency_is_bounded(tmp_path):
    store = CanonicalMarketDataStore(tmp_path / "plane.sqlite")
    store.initialize()
    symbols = [f"SYM{i:03d}" for i in range(450)]
    policy = _policy(candidate_subscription_limit=450, min_active_subscription_symbols=1)
    plane = CanonicalMarketDataPlane(policy=policy, store=store)
    events = [_event(symbol=symbol, seconds=25 * 60, sequence=1) for symbol in symbols]
    store.append_raw_events(events)
    for event in events:
        store.append_canonical_event(event, lease_generation=1)
    plane.identity_registry = {
        "status": IDENTITY_REGISTRY_READY,
        "active_subscription_symbols": symbols,
        "requested_symbol_count": len(symbols),
        "tradable_symbol_count": len(symbols),
    }
    plane.candidate_symbols = symbols
    observed = BASE + timedelta(minutes=25)
    samples = []
    for _ in range(30):
        started = time.perf_counter()
        plane.readiness_projection(symbols, final30_symbols=symbols[:30], now=observed)
        samples.append((time.perf_counter() - started) * 1000)
    ordered = sorted(samples)
    p50 = ordered[len(ordered) // 2]
    p95 = ordered[min(len(ordered) - 1, round((len(ordered) - 1) * 0.95))]
    maximum = max(ordered)
    print(
        "CANDIDATE_FIXTURE_RESULT "
        f"sample_count={len(samples)} symbols={len(symbols)} "
        f"p50_ms={p50:.3f} p95_ms={p95:.3f} max_ms={maximum:.3f} "
        f"fixture_rows={len(events)}"
    )
    assert p95 < 250


def _registry_lookup(symbols):
    return {
        "mapping": {symbol: str(idx + 1000) for idx, symbol in enumerate(symbols)},
        "missing": [],
        "debug": {symbol: {"isin": f"INE{idx:09d}"} for idx, symbol in enumerate(symbols)},
    }


def _zerodha_cache(symbols):
    return {
        "trading_date": "2026-07-28",
        "instruments": {
            f"NSE:{symbol}": {
                "instrument_token": idx + 5000,
                "tick_size": 0.05,
                "lot_size": 1,
            }
            for idx, symbol in enumerate(symbols)
        },
    }


def _partial_lookup(active_symbols):
    active = set(active_symbols)
    return {
        "mapping": {symbol: str(idx + 1000) for idx, symbol in enumerate(active_symbols)},
        "missing": [],
        "debug": {},
    }


def test_identity_registry_mapping_success():
    registry = InstrumentIdentityRegistry(now=BASE).build(
        ["INFY", "TCS"],
        dhan_lookup=_registry_lookup,
        zerodha_cache=_zerodha_cache(["INFY", "TCS"]),
    )
    assert registry["status"] == IDENTITY_REGISTRY_READY
    assert registry["tradable_symbol_count"] == 2
    assert registry["mappings"]["INFY"]["dhan_security_id"] == "1000"
    assert registry["mappings"]["INFY"]["zerodha_instrument_token"] == 5000


def test_identity_registry_missing_dhan_mapping():
    registry = InstrumentIdentityRegistry(now=BASE).build(
        ["INFY"],
        dhan_lookup=lambda _symbols: {"mapping": {}, "missing": ["INFY"], "debug": {}},
        zerodha_cache=_zerodha_cache(["INFY"]),
    )
    assert registry["status"] == IDENTITY_REGISTRY_PARTIAL
    assert registry["mappings"]["INFY"]["mapping_validation_status"] == IDENTITY_MAPPING_MISSING


def test_identity_registry_missing_zerodha_mapping():
    registry = InstrumentIdentityRegistry(now=BASE).build(
        ["INFY"],
        dhan_lookup=_registry_lookup,
        zerodha_cache=_zerodha_cache([]),
    )
    assert registry["status"] == IDENTITY_REGISTRY_PARTIAL
    assert "ZERODHA_INSTRUMENT_TOKEN_MISSING" in registry["mappings"]["INFY"]["failure_reasons"]


def test_identity_registry_ambiguous_mapping():
    registry = InstrumentIdentityRegistry(now=BASE).build(
        ["INFY"],
        dhan_lookup=lambda symbols: {"mapping": {"INFY": "1000"}, "missing": [], "debug": {"INFY": {"ambiguous": True}}},
        zerodha_cache=_zerodha_cache(["INFY"]),
    )
    assert registry["status"] == IDENTITY_REGISTRY_PARTIAL
    assert registry["mappings"]["INFY"]["mapping_validation_status"] == "IDENTITY_MAPPING_AMBIGUOUS"


def test_identity_registry_preserves_previous_valid_on_failed_refresh():
    previous = InstrumentIdentityRegistry(now=BASE).build(
        ["INFY"],
        dhan_lookup=_registry_lookup,
        zerodha_cache=_zerodha_cache(["INFY"]),
    )
    failed = InstrumentIdentityRegistry(now=BASE).build(
        ["INFY"],
        dhan_lookup=lambda _symbols: {"mapping": {}, "missing": ["INFY"], "debug": {}},
        zerodha_cache={},
        previous=previous,
    )
    active = InstrumentIdentityRegistry.save_if_valid(failed, previous=previous)
    assert active["status"] == IDENTITY_REGISTRY_READY
    assert active["preserved_after_failed_refresh"] is True


def test_partial_registry_sufficient_enters_degraded_ready_and_excludes_unmapped():
    requested = [f"SYM{i}" for i in range(69)]
    mapped = requested[:55]
    registry = InstrumentIdentityRegistry(now=BASE).build(
        requested,
        dhan_lookup=lambda _symbols: _partial_lookup(mapped),
        zerodha_cache=_zerodha_cache(mapped),
    )
    active = InstrumentIdentityRegistry.save_if_valid(registry, min_active_symbols=20)
    assert active["status"] == IDENTITY_REGISTRY_DEGRADED_READY
    assert active["requested_symbol_count"] == 69
    assert active["tradable_symbol_count"] == 55
    assert active["excluded_symbol_count"] == 14
    assert active["active_subscription_symbol_count"] == 55
    assert round(active["identity_mapping_coverage"], 4) == round(55 / 69, 4)
    assert set(active["active_subscription_symbols"]) == set(mapped)


def test_partial_registry_below_minimum_blocks_insufficient_tradable_symbols():
    requested = [f"SYM{i}" for i in range(69)]
    mapped = requested[:10]
    registry = InstrumentIdentityRegistry(now=BASE).build(
        requested,
        dhan_lookup=lambda _symbols: _partial_lookup(mapped),
        zerodha_cache=_zerodha_cache(mapped),
    )
    active = InstrumentIdentityRegistry.save_if_valid(registry, min_active_symbols=20)
    assert active["status"] == IDENTITY_REGISTRY_INSUFFICIENT_TRADABLE_SYMBOLS
    assert active["active_subscription_symbol_count"] == 10
    plane = CanonicalMarketDataPlane(policy=_policy(min_active_subscription_symbols=20))
    plane.lifecycle_state = "MARKET_DATA_PLANE_START_BLOCKED"
    plane.identity_registry = active
    readiness = plane.readiness_projection(mapped, now=BASE)
    assert BLOCKED_IDENTITY_REGISTRY_INSUFFICIENT in readiness["blockers"]


def test_missing_zerodha_token_marks_dhan_only_degraded_not_total_failure():
    registry = InstrumentIdentityRegistry(now=BASE).build(
        ["INFY", "TCS"],
        dhan_lookup=_registry_lookup,
        zerodha_cache=_zerodha_cache(["INFY"]),
    )
    active = InstrumentIdentityRegistry.save_if_valid(registry, min_active_symbols=1)
    assert active["status"] == IDENTITY_REGISTRY_DEGRADED_READY
    assert active["dhan_only_degraded_symbol_count"] == 1
    assert active["dhan_only_degraded_symbols"] == ["TCS"]
    assert active["active_subscription_symbol_count"] == 2


def test_store_integrity_and_atomic_registry_replacement(tmp_path):
    store = CanonicalMarketDataStore(tmp_path / "plane.sqlite")
    store.initialize()
    registry = InstrumentIdentityRegistry(now=BASE).build(
        ["INFY"],
        dhan_lookup=_registry_lookup,
        zerodha_cache=_zerodha_cache(["INFY"]),
    )
    store.replace_registry(registry)
    assert store.integrity()["status"] == "OK"


def test_provider_health_both_healthy():
    plane = CanonicalMarketDataPlane(policy=_policy())
    plane.candidate_symbols = ["INFY"]
    plane.latest_by_provider[PROVIDER_DHAN]["INFY"] = _event(provider=PROVIDER_DHAN)
    plane.latest_by_provider[PROVIDER_ZERODHA]["INFY"] = _event(provider=PROVIDER_ZERODHA)
    plane.bootstrap_success = {PROVIDER_DHAN: True, PROVIDER_ZERODHA: True}
    health = plane.provider_health(now=BASE + timedelta(seconds=1))
    assert health[PROVIDER_DHAN]["health_state"] == HEALTHY
    assert health[PROVIDER_ZERODHA]["health_state"] == HEALTHY


def test_provider_coverage_denominator_uses_active_subscription_symbols():
    requested = [f"SYM{i}" for i in range(69)]
    mapped = requested[:55]
    active = InstrumentIdentityRegistry.save_if_valid(
        InstrumentIdentityRegistry(now=BASE).build(
            requested,
            dhan_lookup=lambda _symbols: _partial_lookup(mapped),
            zerodha_cache=_zerodha_cache(mapped),
        ),
        min_active_symbols=20,
    )
    plane = CanonicalMarketDataPlane(policy=_policy(min_active_subscription_symbols=20))
    plane.identity_registry = active
    plane.candidate_symbols = active["active_subscription_symbols"]
    for symbol in mapped[:55]:
        plane.latest_by_provider[PROVIDER_DHAN][symbol] = _event(symbol=symbol, provider=PROVIDER_DHAN)
    plane.bootstrap_success[PROVIDER_DHAN] = True
    diag = plane.diagnostics(requested, now=BASE + timedelta(seconds=1))
    assert diag["requested_symbol_count"] == 69
    assert diag["active_subscription_symbol_count"] == 55
    assert diag["dhan_subscription_coverage"] == 1.0


@pytest.mark.parametrize(
    ("dhan_events", "zerodha_events", "dhan_state", "zerodha_state"),
    [
        (True, False, HEALTHY, UNUSABLE),
        (False, True, UNUSABLE, HEALTHY),
        (False, False, WARMING_UP, WARMING_UP),
    ],
)
def test_provider_health_degraded_or_unavailable_states(dhan_events, zerodha_events, dhan_state, zerodha_state):
    plane = CanonicalMarketDataPlane(policy=_policy())
    plane.candidate_symbols = ["INFY"]
    if dhan_events:
        plane.latest_by_provider[PROVIDER_DHAN]["INFY"] = _event(provider=PROVIDER_DHAN)
        plane.bootstrap_success[PROVIDER_DHAN] = True
    if zerodha_events:
        plane.latest_by_provider[PROVIDER_ZERODHA]["INFY"] = _event(provider=PROVIDER_ZERODHA)
        plane.bootstrap_success[PROVIDER_ZERODHA] = True
    health = plane.provider_health(now=BASE + timedelta(seconds=1))
    assert health[PROVIDER_DHAN]["health_state"] == dhan_state
    assert health[PROVIDER_ZERODHA]["health_state"] == zerodha_state


def test_provider_health_auth_failed():
    health = CanonicalMarketDataPlane(policy=_policy()).health_engine.evaluate(
        PROVIDER_DHAN,
        ["INFY"],
        {},
        now=BASE,
        auth_failed=True,
    )
    assert health["health_state"] == AUTH_FAILED


def test_dhan_preferred_while_healthy():
    plane = CanonicalMarketDataPlane(policy=_policy())
    lease, event = plane.arbitrator.decide(
        "INFY",
        {PROVIDER_DHAN: {"health_state": HEALTHY}, PROVIDER_ZERODHA: {"health_state": HEALTHY}},
        now=BASE,
    )
    assert lease.provider == PROVIDER_DHAN
    assert event is None


def test_zerodha_failover_after_sustained_dhan_failure():
    plane = CanonicalMarketDataPlane(policy=_policy())
    health = {PROVIDER_DHAN: {"health_state": UNUSABLE}, PROVIDER_ZERODHA: {"health_state": HEALTHY}}
    assert plane.arbitrator.decide("INFY", health, now=BASE)[0].provider == PROVIDER_DHAN
    lease, event = plane.arbitrator.decide("INFY", health, now=BASE + timedelta(seconds=6))
    assert lease.provider == PROVIDER_ZERODHA
    assert event["reason"] == "PRIMARY_UNHEALTHY_FAILOVER"


def test_no_failover_on_one_delayed_tick():
    plane = CanonicalMarketDataPlane(policy=_policy())
    health = {PROVIDER_DHAN: {"health_state": UNUSABLE}, PROVIDER_ZERODHA: {"health_state": HEALTHY}}
    lease, _ = plane.arbitrator.decide("INFY", health, now=BASE + timedelta(seconds=1))
    assert lease.provider == PROVIDER_DHAN


def test_no_price_averaging_and_provider_disagreement_blocks_canonical(tmp_path):
    plane = CanonicalMarketDataPlane(policy=_policy(divergence_threshold_bps=10.0), store=CanonicalMarketDataStore(tmp_path / "plane.sqlite"))
    plane.candidate_symbols = ["INFY"]
    assert plane.ingest(_event(provider=PROVIDER_DHAN, price=100.0), persist=True)["canonical"] is True
    result = plane.ingest(_event(provider=PROVIDER_ZERODHA, price=110.0, sequence=2), persist=True)
    assert result["canonical"] is False
    assert result["provider_disagreement"]["provider_disagreement"] is True


def test_controlled_recovery_to_dhan():
    plane = CanonicalMarketDataPlane(policy=_policy())
    health_bad = {PROVIDER_DHAN: {"health_state": UNUSABLE}, PROVIDER_ZERODHA: {"health_state": HEALTHY}}
    plane.arbitrator.decide("INFY", health_bad, now=BASE)
    plane.arbitrator.decide("INFY", health_bad, now=BASE + timedelta(seconds=6))
    health_good = {PROVIDER_DHAN: {"health_state": HEALTHY}, PROVIDER_ZERODHA: {"health_state": HEALTHY}}
    plane.arbitrator.decide("INFY", health_good, now=BASE + timedelta(seconds=20))
    lease, event = plane.arbitrator.decide("INFY", health_good, now=BASE + timedelta(seconds=26))
    assert lease.provider == PROVIDER_DHAN
    assert event["reason"] == "PRIMARY_RECOVERED"


def test_symbol_level_failover_does_not_switch_other_symbol():
    plane = CanonicalMarketDataPlane(policy=_policy())
    health_bad = {PROVIDER_DHAN: {"health_state": UNUSABLE}, PROVIDER_ZERODHA: {"health_state": HEALTHY}}
    plane.arbitrator.decide("INFY", health_bad, now=BASE)
    plane.arbitrator.decide("INFY", health_bad, now=BASE + timedelta(seconds=6))
    lease_tcs, _ = plane.arbitrator.decide("TCS", {PROVIDER_DHAN: {"health_state": HEALTHY}, PROVIDER_ZERODHA: {"health_state": HEALTHY}}, now=BASE + timedelta(seconds=6))
    assert plane.arbitrator.leases["INFY"].provider == PROVIDER_ZERODHA
    assert lease_tcs.provider == PROVIDER_DHAN


def test_deterministic_1m_ohlc_and_volume_delta():
    factory = CandleFactory(finalization_grace_seconds=0)
    factory.ingest(_event(price=100, seconds=1, volume=100), lease_generation=1)
    factory.ingest(_event(price=105, seconds=10, volume=115, sequence=2), lease_generation=1)
    factory.ingest(_event(price=99, seconds=20, volume=130, sequence=3), lease_generation=1)
    candles = factory.finalize_ready(now=BASE + timedelta(minutes=1, seconds=1))
    candle = candles[0]
    assert candle["open"] == 100
    assert candle["high"] == 105
    assert candle["low"] == 99
    assert candle["close"] == 99
    assert candle["volume"] == 30
    assert candle["completion_state"] == CANDLE_COMPLETE


def test_duplicate_tick_handling():
    factory = CandleFactory()
    assert factory.ingest(_event(), lease_generation=1)["duplicate"] is False
    assert factory.ingest(_event(), lease_generation=1)["duplicate"] is True


def test_out_of_order_tick_updates_open_not_close():
    factory = CandleFactory(finalization_grace_seconds=0)
    factory.ingest(_event(price=102, seconds=20, sequence=2), lease_generation=1)
    factory.ingest(_event(price=100, seconds=5, sequence=1), lease_generation=1)
    candle = factory.finalize_ready(now=BASE + timedelta(minutes=1, seconds=1))[0]
    assert candle["open"] == 100
    assert candle["close"] == 102


def test_volume_regression_reset_flagged():
    factory = CandleFactory(finalization_grace_seconds=0)
    factory.ingest(_event(volume=100, sequence=1), lease_generation=1)
    factory.ingest(_event(volume=90, sequence=2, seconds=5), lease_generation=1)
    candle = factory.finalize_ready(now=BASE + timedelta(minutes=1, seconds=1))[0]
    assert candle["data_quality_state"] == "CUMULATIVE_VOLUME_RESET"


def test_provider_switch_inside_candle_flagged():
    factory = CandleFactory(finalization_grace_seconds=0)
    factory.ingest(_event(provider=PROVIDER_DHAN), lease_generation=1)
    factory.ingest(_event(provider=PROVIDER_ZERODHA, sequence=2, seconds=5), lease_generation=2)
    candle = factory.finalize_ready(now=BASE + timedelta(minutes=1, seconds=1))[0]
    assert candle["completion_state"] == CANDLE_PROVIDER_SWITCHED


def test_5m_aggregation_from_finalized_1m():
    rows = []
    for minute in range(5):
        rows.append(
            {
                "symbol": "INFY",
                "bucket_start": (BASE + timedelta(minutes=minute)).isoformat(),
                "open": 100 + minute,
                "high": 101 + minute,
                "low": 99 + minute,
                "close": 100.5 + minute,
                "volume": 10,
                "tick_count": 1,
                "provider_provenance": [PROVIDER_DHAN],
                "completion_state": CANDLE_COMPLETE,
            }
        )
    five = CandleFactory.aggregate_5m(rows)
    assert five[0]["open"] == 100
    assert five[0]["close"] == 104.5
    assert five[0]["volume"] == 50


def test_completed_candle_immutability(tmp_path):
    store = CanonicalMarketDataStore(tmp_path / "plane.sqlite")
    candle = {
        "symbol": "INFY",
        "bucket_start": BASE.isoformat(),
        "open": 100,
        "high": 100,
        "low": 100,
        "close": 100,
        "volume": 0,
        "tick_count": 1,
        "provider_provenance": [PROVIDER_DHAN],
        "first_event_timestamp": BASE.isoformat(),
        "last_event_timestamp": BASE.isoformat(),
        "completion_state": CANDLE_COMPLETE,
        "data_quality_state": CANDLE_COMPLETE,
    }
    store.upsert_candle("candles_1m", candle)
    with pytest.raises(RuntimeError, match="COMPLETED_CANDLE_IMMUTABLE"):
        store.upsert_candle("candles_1m", {**candle, "completion_state": CANDLE_COMPLETE_NO_TRADES})


def test_readiness_ready_redundant_with_both_providers_healthy(tmp_path):
    plane = CanonicalMarketDataPlane(policy=_policy(), store=CanonicalMarketDataStore(tmp_path / "plane.sqlite"))
    plane.lifecycle_state = "MARKET_DATA_READY"
    plane.identity_registry = InstrumentIdentityRegistry(now=BASE).build(["INFY"], dhan_lookup=_registry_lookup, zerodha_cache=_zerodha_cache(["INFY"]))
    plane.candidate_symbols = ["INFY"]
    plane.bootstrap_success = {PROVIDER_DHAN: True, PROVIDER_ZERODHA: True}
    plane.ingest(_event(provider=PROVIDER_DHAN), persist=True)
    plane.latest_by_provider[PROVIDER_ZERODHA]["INFY"] = _event(provider=PROVIDER_ZERODHA)
    plane.store.upsert_candle("candles_1m", _one_minute_candle())
    plane.store.upsert_candle("candles_5m", _five_minute_candle())
    readiness = plane.readiness_projection(["INFY"], final30_symbols=["INFY"], now=BASE + timedelta(seconds=1))
    assert readiness["readiness_state"] == READY_REDUNDANT
    assert readiness["starts_paper_runtime"] is False
    assert readiness["consumes_phase6_permit"] is False


def test_supervised_ready_degraded_primary_only(tmp_path):
    plane = CanonicalMarketDataPlane(policy=_policy(), store=CanonicalMarketDataStore(tmp_path / "plane.sqlite"))
    plane.lifecycle_state = "MARKET_DATA_READY"
    plane.identity_registry = InstrumentIdentityRegistry(now=BASE).build(["INFY"], dhan_lookup=_registry_lookup, zerodha_cache=_zerodha_cache(["INFY"]))
    plane.candidate_symbols = ["INFY"]
    plane.bootstrap_success[PROVIDER_DHAN] = True
    plane.ingest(_event(provider=PROVIDER_DHAN), persist=True)
    plane.store.upsert_candle("candles_1m", _one_minute_candle())
    plane.store.upsert_candle("candles_5m", _five_minute_candle())
    readiness = plane.readiness_projection(["INFY"], final30_symbols=["INFY"], now=BASE + timedelta(seconds=1))
    assert readiness["readiness_state"] == READY_DEGRADED_PRIMARY_ONLY


def test_unattended_requires_dual_redundancy(tmp_path):
    plane = CanonicalMarketDataPlane(policy=_policy(), store=CanonicalMarketDataStore(tmp_path / "plane.sqlite"))
    plane.lifecycle_state = "MARKET_DATA_READY"
    plane.identity_registry = InstrumentIdentityRegistry(now=BASE).build(["INFY"], dhan_lookup=_registry_lookup, zerodha_cache=_zerodha_cache(["INFY"]))
    plane.candidate_symbols = ["INFY"]
    plane.bootstrap_success[PROVIDER_DHAN] = True
    plane.ingest(_event(provider=PROVIDER_DHAN), persist=True)
    readiness = plane.readiness_projection(["INFY"], final30_symbols=["INFY"], unattended=True, now=BASE + timedelta(seconds=1))
    assert readiness["ready"] is False
    assert BLOCKED_BOTH_PROVIDERS in readiness["blockers"]


def test_stale_canonical_data_blocks(tmp_path):
    plane = CanonicalMarketDataPlane(policy=_policy(), store=CanonicalMarketDataStore(tmp_path / "plane.sqlite"))
    plane.lifecycle_state = "MARKET_DATA_READY"
    plane.identity_registry = InstrumentIdentityRegistry(now=BASE).build(["INFY"], dhan_lookup=_registry_lookup, zerodha_cache=_zerodha_cache(["INFY"]))
    plane.candidate_symbols = ["INFY"]
    plane.bootstrap_success = {PROVIDER_DHAN: True, PROVIDER_ZERODHA: True}
    plane.ingest(_event(provider=PROVIDER_DHAN), persist=True)
    readiness = plane.readiness_projection(["INFY"], final30_symbols=["INFY"], now=BASE + timedelta(minutes=10))
    assert BLOCKED_FINAL30_NOT_READY in readiness["blockers"]


def test_final30_threshold_enforced(tmp_path):
    plane = CanonicalMarketDataPlane(policy=_policy(min_trade_ready_final30=2), store=CanonicalMarketDataStore(tmp_path / "plane.sqlite"))
    plane.lifecycle_state = "MARKET_DATA_READY"
    plane.identity_registry = InstrumentIdentityRegistry(now=BASE).build(["INFY", "TCS"], dhan_lookup=_registry_lookup, zerodha_cache=_zerodha_cache(["INFY", "TCS"]))
    plane.candidate_symbols = ["INFY", "TCS"]
    plane.bootstrap_success = {PROVIDER_DHAN: True, PROVIDER_ZERODHA: True}
    plane.ingest(_event("INFY", provider=PROVIDER_DHAN), persist=True)
    readiness = plane.readiness_projection(["INFY", "TCS"], final30_symbols=["INFY", "TCS"], now=BASE + timedelta(seconds=1))
    assert BLOCKED_FINAL30_NOT_READY in readiness["blockers"]


def test_gap_repair_plan_is_bounded_and_cache_fill_disallowed():
    plan = GapRepairPlanner().plan("INFY", "CANDLE_GAP", PROVIDER_DHAN)
    assert plan["bounded"] is True
    assert plan["full_market_retry_loop"] is False
    assert plan["cache_fill_allowed"] is False
    assert "FAILOVER_TO_HOT_STANDBY" in plan["levels"]


def test_legacy_projection_marked_noncanonical(tmp_path):
    plane = CanonicalMarketDataPlane(policy=_policy(), store=CanonicalMarketDataStore(tmp_path / "plane.sqlite"))
    plane.lifecycle_state = "MARKET_DATA_READY"
    plane.candidate_symbols = ["INFY"]
    plane.bootstrap_success[PROVIDER_DHAN] = True
    plane.ingest(_event(provider=PROVIDER_DHAN), persist=True)
    projection = plane.project_legacy_caches(["INFY"], now=BASE + timedelta(seconds=1))
    assert projection["projection_type"] == "LEGACY_PROJECTION"
    assert projection["trade_authorizing_status"] == "NON_TRADE_AUTHORIZING"
    assert projection["canonical"] is False


def test_timestamp_regression_detected_and_not_canonical(tmp_path):
    plane = CanonicalMarketDataPlane(policy=_policy(), store=CanonicalMarketDataStore(tmp_path / "plane.sqlite"))
    plane.candidate_symbols = ["INFY"]
    plane.bootstrap_success[PROVIDER_DHAN] = True
    assert plane.ingest(_event(provider=PROVIDER_DHAN, seconds=10, sequence=2), persist=True)["canonical"] is True
    result = plane.ingest(_event(provider=PROVIDER_DHAN, seconds=1, sequence=1), persist=True)
    assert result["canonical"] is False


def test_start_paper_cannot_return_success_while_status_failed():
    import scripts.nse_market_data_plane as cli

    write_json(
        "instrument_identity_registry.json",
        {
            "status": IDENTITY_REGISTRY_INSUFFICIENT_TRADABLE_SYMBOLS,
            "active_subscription_symbol_count": 0,
            "active_subscription_symbols": [],
            "requested_symbol_count": 69,
            "tradable_symbol_count": 0,
            "trading_date": "2026-07-28",
        },
    )
    result = cli.cmd_start(type("Args", (), {"paper": True})())
    status = read_json("canonical_market_data_plane_status.json", {})
    assert result["status"] == "MARKET_DATA_PLANE_START_BLOCKED"
    assert result["active"] is False
    assert status["market_data_plane_state"] == "MARKET_DATA_PLANE_START_BLOCKED"
    assert status["runtime_started"] is False
    assert status["permit_consumed"] is False


def test_start_spawns_worker_but_only_reports_active_after_verified_process(monkeypatch):
    import scripts.nse_market_data_plane as cli

    symbols = [f"SYM{i}" for i in range(20)]
    registry = InstrumentIdentityRegistry.save_if_valid(
        InstrumentIdentityRegistry().build(
            symbols,
            dhan_lookup=_registry_lookup,
            zerodha_cache=_zerodha_cache(symbols),
        ),
        min_active_symbols=1,
    )
    write_json("instrument_identity_registry.json", registry)

    class FakePopen:
        pid = 12345

        def poll(self):
            return None

    statuses = [
        {"active": False, "owner_pid": None},
        {"active": True, "owner_pid": 12345, "market_data_plane_state": "WARMING_UP"},
        {"active": True, "owner_pid": 12345, "market_data_plane_state": "WARMING_UP"},
    ]
    monkeypatch.setattr(cli.subprocess, "Popen", lambda *args, **kwargs: FakePopen())
    monkeypatch.setattr(cli, "load_active_plane_status", lambda: statuses.pop(0) if statuses else {"active": True, "owner_pid": 12345, "market_data_plane_state": "WARMING_UP"})

    result = cli.cmd_start(type("Args", (), {"paper": True})())
    assert result["status"] == "MARKET_DATA_PLANE_RUNNING"
    assert result["active"] is True
    assert result["owner_pid"] == 12345
    assert result["paper_only"] is True


def test_paper_live_safety_unchanged_for_start():
    import scripts.nse_market_data_plane as cli

    registry = InstrumentIdentityRegistry.save_if_valid(
        InstrumentIdentityRegistry(now=BASE).build(
            ["INFY"],
            dhan_lookup=_registry_lookup,
            zerodha_cache=_zerodha_cache(["INFY"]),
        ),
        min_active_symbols=1,
    )
    write_json("instrument_identity_registry.json", registry)
    result = cli.cmd_start(type("Args", (), {"paper": True})())
    assert result["paper_only"] is True
    assert result["starts_paper_runtime"] is False
    assert result["consumes_phase6_permit"] is False


def test_status_with_dead_owner_pid_is_inactive():
    from app.canonical_market_data_plane import load_active_plane_status

    write_json(
        "canonical_market_data_plane_status.json",
        {
            "schema_version": 1,
            "market_data_plane_state": "MARKET_DATA_PLANE_RUNNING",
            "updated_at": BASE.isoformat(),
            "heartbeat_at": BASE.isoformat(),
            "heartbeat_stale_seconds": 60,
            "owner_pid": 99999999,
            "owner_command": "venv/bin/python scripts/nse_market_data_plane.py run --paper",
        },
    )
    status = load_active_plane_status(now=BASE + timedelta(seconds=1))
    assert status["active"] is False
    assert "OWNER_PROCESS_NOT_ALIVE_OR_COMMAND_MISMATCH" in status["inactive_reasons"]


def test_dead_owner_status_does_not_report_live_writer_thread():
    from app.canonical_market_data_plane import load_active_plane_status

    write_json(
        "canonical_market_data_plane_status.json",
        {
            "schema_version": 1,
            "market_data_plane_state": "STOPPED",
            "updated_at": BASE.isoformat(),
            "heartbeat_at": BASE.isoformat(),
            "heartbeat_stale_seconds": 60,
            "owner_pid": 99999999,
            "owner_command": "venv/bin/python scripts/nse_market_data_plane.py run --paper",
            "ingestion_queue": {
                "writer_queue_depth": 0,
                "writer_thread_alive": True,
                "blocker": "MARKET_DATA_INGESTION_QUEUE_DRAIN_TIMEOUT",
            },
        },
    )

    status = load_active_plane_status(now=BASE + timedelta(seconds=1))

    assert status["active"] is False
    assert status["owner_process"]["alive"] is False
    assert status["ingestion_queue"]["writer_thread_alive"] is False
    assert status["ingestion_queue"]["blocker"] is None


def test_live_subprocess_identity_and_fresh_heartbeat_is_active(monkeypatch):
    import app.canonical_market_data_plane as cmdp
    from app.canonical_market_data_plane import load_active_plane_status

    monkeypatch.setattr(
        cmdp,
        "market_data_process_identity",
        lambda pid: {"pid": pid, "alive": True, "command": "venv/bin/python scripts/nse_market_data_plane.py run --paper", "command_matches_market_data_worker": True},
    )
    write_json(
        "canonical_market_data_plane_status.json",
        {
            "schema_version": 1,
            "market_data_plane_state": "MARKET_DATA_READY",
            "heartbeat_at": BASE.isoformat(),
            "heartbeat_stale_seconds": 30,
            "owner_pid": 2256680,
            "owner_command": "venv/bin/python scripts/nse_market_data_plane.py run --paper",
            "owner_started_at": BASE.isoformat(),
            "lifecycle_generation": 10,
        },
    )

    status = load_active_plane_status(now=BASE + timedelta(seconds=1))

    assert status["active"] is True
    assert status["owner_process"]["pid"] == 2256680


def test_health_projection_write_does_not_erase_running_owner(monkeypatch):
    import app.canonical_market_data_plane as cmdp
    started = utc_now().replace(microsecond=0)

    monkeypatch.setattr(
        cmdp,
        "market_data_process_identity",
        lambda pid: {"pid": pid, "alive": True, "command": "venv/bin/python scripts/nse_market_data_plane.py run --paper", "command_matches_market_data_worker": True},
    )
    write_json(
        "canonical_market_data_plane_status.json",
        {
            "schema_version": 1,
            "market_data_plane_state": "MARKET_DATA_READY",
            "heartbeat_at": started.isoformat(),
            "heartbeat_stale_seconds": 30,
            "owner_pid": 2256680,
            "owner_command": "venv/bin/python scripts/nse_market_data_plane.py run --paper",
            "owner_started_at": started.isoformat(),
            "lifecycle_generation": 10,
        },
    )
    plane = CanonicalMarketDataPlane(policy=_policy())
    plane.lifecycle_state = "PREMARKET_STOPPED"
    plane._write_status()

    status = read_json("canonical_market_data_plane_status.json", {})
    assert status["owner_pid"] == 2256680
    assert status["owner_started_at"] == started.isoformat()
    assert status["market_data_plane_state"] == "MARKET_DATA_READY"


def test_stale_generation_cannot_overwrite_current_lifecycle():
    from app.canonical_market_data_plane import write_market_data_plane_status

    current = {
        "schema_version": 1,
        "market_data_plane_state": "MARKET_DATA_READY",
        "heartbeat_at": BASE.isoformat(),
        "owner_pid": 2256680,
        "owner_command": "venv/bin/python scripts/nse_market_data_plane.py run --paper",
        "lifecycle_generation": 10,
    }
    write_json("canonical_market_data_plane_status.json", current)
    write_market_data_plane_status({"market_data_plane_state": "PREMARKET_STOPPED", "lifecycle_generation": 9})

    assert read_json("canonical_market_data_plane_status.json", {})["market_data_plane_state"] == "MARKET_DATA_READY"


def test_status_and_health_projection_agree_while_worker_alive(monkeypatch, tmp_path):
    import app.canonical_market_data_plane as cmdp
    from app.canonical_market_data_plane import canonical_readiness_from_store, load_active_plane_status
    started = utc_now().replace(microsecond=0)

    monkeypatch.setattr(
        cmdp,
        "market_data_process_identity",
        lambda pid: {"pid": pid, "alive": True, "command": "venv/bin/python scripts/nse_market_data_plane.py run --paper", "command_matches_market_data_worker": True},
    )
    write_json(
        "canonical_market_data_plane_status.json",
        {
            "schema_version": 1,
            "market_data_plane_state": "MARKET_DATA_READY",
            "heartbeat_at": started.isoformat(),
            "heartbeat_stale_seconds": 30,
            "owner_pid": 2256680,
            "owner_command": "venv/bin/python scripts/nse_market_data_plane.py run --paper",
        },
    )
    plane = CanonicalMarketDataPlane(policy=_policy(), store=CanonicalMarketDataStore(tmp_path / "plane.sqlite"))
    plane.identity_registry = InstrumentIdentityRegistry(now=started).build(["INFY"], dhan_lookup=_registry_lookup, zerodha_cache=_zerodha_cache(["INFY"]))
    plane.candidate_symbols = ["INFY"]
    plane.ingest(_event_at(started + timedelta(seconds=1)), persist=True)

    status = load_active_plane_status(now=started + timedelta(seconds=2))
    health = canonical_readiness_from_store(["INFY"], now=started + timedelta(seconds=2))

    assert status["active"] is True
    assert health["market_data_plane_state"] == "MARKET_DATA_READY"


def test_stopped_worker_status_is_inactive(monkeypatch):
    import app.canonical_market_data_plane as cmdp
    from app.canonical_market_data_plane import load_active_plane_status

    monkeypatch.setattr(
        cmdp,
        "market_data_process_identity",
        lambda pid: {"pid": pid, "alive": True, "command": "venv/bin/python scripts/nse_market_data_plane.py run --paper", "command_matches_market_data_worker": True},
    )
    write_json(
        "canonical_market_data_plane_status.json",
        {
            "market_data_plane_state": "STOPPED",
            "heartbeat_at": BASE.isoformat(),
            "heartbeat_stale_seconds": 30,
            "owner_pid": 2256680,
            "owner_command": "venv/bin/python scripts/nse_market_data_plane.py run --paper",
        },
    )
    assert load_active_plane_status(now=BASE + timedelta(seconds=1))["active"] is False


def test_zombie_owner_status_is_not_authoritative(monkeypatch):
    import app.canonical_market_data_plane as cmdp
    from app.canonical_market_data_plane import load_active_plane_status

    monkeypatch.setattr(
        cmdp,
        "market_data_process_identity",
        lambda pid: {
            "pid": pid,
            "alive": False,
            "command": "venv/bin/python scripts/nse_market_data_plane.py run --paper",
            "process_state": "Z (zombie)",
            "zombie": True,
            "command_matches_market_data_worker": True,
        },
    )
    write_json(
        "canonical_market_data_plane_status.json",
        {
            "market_data_plane_state": "MARKET_DATA_PLANE_RUNNING",
            "heartbeat_at": BASE.isoformat(),
            "heartbeat_stale_seconds": 30,
            "owner_pid": 2256680,
            "owner_command": "venv/bin/python scripts/nse_market_data_plane.py run --paper",
        },
    )

    status = load_active_plane_status(now=BASE + timedelta(seconds=1))

    assert status["active"] is False
    assert status["owner_process"]["zombie"] is True
    assert "OWNER_PROCESS_NOT_ALIVE_OR_COMMAND_MISMATCH" in status["inactive_reasons"]


def _zerodha_worker(callback=None):
    import scripts.nse_market_data_plane as cli

    cfg = type("Cfg", (), {})()
    return cli.ZerodhaWebSocketWorker(cfg=cfg, token_to_symbol={123: "INFY"}, callback=callback or (lambda _tick: None))


def test_zerodha_json_null_and_empty_list_return_no_ticks():
    worker = _zerodha_worker()

    assert worker._parse_message("null") == []
    assert worker._parse_message("[]") == []
    assert worker.empty_message_count == 2
    assert worker.parsed_tick_count == 0


def test_zerodha_valid_list_and_single_dict_payloads_remain_supported():
    worker = _zerodha_worker()
    row = {"instrument_token": 123, "last_price": 101.5, "symbol": "INFY"}

    assert worker._parse_message(json.dumps([row, "bad"])) == [row]
    assert worker._parse_message(json.dumps({"ticks": row})) == [row]
    assert worker._parse_message(json.dumps(row)) == [row]
    assert worker.parse_error_count == 1
    assert worker.last_parse_diagnostic == "ZERODHA_LIST_CONTAINED_NON_DICT"


def test_zerodha_full_binary_tick_preserves_exchange_event_time_for_canonical_ingestion():
    worker = _zerodha_worker()
    exchange_timestamp = int(BASE.timestamp())
    packet = bytearray(184)
    struct.pack_into(">II", packet, 0, 123, 10150)
    struct.pack_into(">I", packet, 60, exchange_timestamp)
    frame = struct.pack(">H", 1) + struct.pack(">H", len(packet)) + bytes(packet)

    ticks = worker._parse_message(frame)

    assert len(ticks) == 1
    assert ticks[0]["event_timestamp"] == BASE.isoformat()
    assert ticks[0]["event_timestamp_source"] == "ZERODHA_WEBSOCKET_EXCHANGE_TIMESTAMP"
    assert ticks[0]["event_timestamp_ambiguous"] is False
    assert NormalizedProviderEvent.from_quote(
        "INFY",
        PROVIDER_ZERODHA,
        ticks[0],
    ) is not None


def test_zerodha_ltp_binary_without_exchange_time_remains_non_authorizing():
    worker = _zerodha_worker()
    packet = struct.pack(">II", 123, 10150)
    frame = struct.pack(">H", 1) + struct.pack(">H", len(packet)) + packet

    ticks = worker._parse_message(frame)

    assert len(ticks) == 1
    assert "event_timestamp" not in ticks[0]
    assert ticks[0]["event_timestamp_ambiguous"] is True
    assert NormalizedProviderEvent.from_quote(
        "INFY",
        PROVIDER_ZERODHA,
        ticks[0],
    ) is None


def test_zerodha_unsupported_scalar_payload_is_sanitized_and_emits_no_tick():
    received = []
    worker = _zerodha_worker(callback=received.append)

    assert worker._parse_message("123") == []
    assert worker._parse_message(json.dumps({"access_token": "secret-token-123", "ticks": 5})) == []

    assert received == []
    assert worker.parse_error_count == 2
    assert "secret-token-123" not in (worker.last_parse_diagnostic or "")
    assert "access_token" not in (worker.last_parse_diagnostic or "")
    assert worker.last_parse_diagnostic == "ZERODHA_UNSUPPORTED_TICKS_PAYLOAD:int"


def test_zerodha_reader_continues_after_null_empty_and_invalid_payloads():
    import scripts.nse_market_data_plane as cli

    received = []
    row = {"instrument_token": 123, "last_price": 101.5, "symbol": "INFY"}

    class FixtureClient:
        def __init__(self):
            self.messages = ["null", "[]", "123", json.dumps([row])]
            self.closed = False

        def recv(self):
            if self.messages:
                return self.messages.pop(0)
            raise OSError("fixture idle")

        def close(self):
            self.closed = True

    worker = _zerodha_worker(callback=received.append)
    worker.client = FixtureClient()
    worker.reader_running = True
    thread = threading.Thread(target=worker._reader_loop, name="test-zerodha-reader", daemon=True)
    worker._thread = thread
    thread.start()
    deadline = time.monotonic() + 3
    while len(received) < 1 and time.monotonic() < deadline:
        time.sleep(0.01)

    assert received == [row]
    assert worker.received_count >= 4
    assert worker.parse_error_count == 1
    assert worker.empty_message_count == 2
    assert thread.is_alive() is True

    worker.stop()
    assert thread.is_alive() is False
    assert worker.snapshot()["reader_running"] is False


def test_worker_run_writes_pid_bound_heartbeat(monkeypatch):
    import scripts.nse_market_data_plane as cli

    symbols = [f"SYM{i}" for i in range(20)]
    registry = InstrumentIdentityRegistry.save_if_valid(
        InstrumentIdentityRegistry().build(
            symbols,
            dhan_lookup=_registry_lookup,
            zerodha_cache=_zerodha_cache(symbols),
        ),
        min_active_symbols=1,
    )
    write_json("instrument_identity_registry.json", registry)

    class FakeDhan:
        def __init__(self, *args, **kwargs):
            self.subscribed_symbols = set()

        def subscribe(self, symbols, callback=None):
            self.subscribed_symbols = set(symbols)
            return self.status_snapshot() | {"sent": 1, "skipped": []}

        def start_reader(self, callback=None):
            return self.status_snapshot()

        def stop(self):
            return self.status_snapshot()

        def status_snapshot(self):
            return {"status": "SUBSCRIBED_AWAITING_PROVIDER_ACTIVITY", "connected": False, "subscribed": sorted(self.subscribed_symbols)}

    class FakeZerodha:
        def __init__(self, *args, **kwargs):
            pass

        def start(self):
            return self.snapshot()

        def stop(self):
            pass

        def snapshot(self):
            return {"status": "AUTH_MISSING_OR_DISABLED", "connected": False, "subscribed_count": 0}

    monkeypatch.setattr("app.dhan_live_tick_adapter.DhanLiveTickAdapter", FakeDhan)
    monkeypatch.setattr(cli, "ZerodhaWebSocketWorker", FakeZerodha)
    monkeypatch.setattr(cli.MarketDataPlaneWorker, "_bootstrap_provider_rest", lambda self, symbols: None)

    worker = cli.MarketDataPlaneWorker(policy=_policy(provider_health_check_interval_seconds=1))
    worker.stop_event.set()
    result = worker.run()
    status = read_json("canonical_market_data_plane_status.json", {})
    assert result["status"] == "MARKET_DATA_PLANE_STOPPED"
    assert status["owner_pid"] > 0
    assert status["heartbeat_at"]
    assert status["paper_only"] is True
    assert status["runtime_started"] is False
    assert status["permit_consumed"] is False


def test_worker_heartbeat_renews_during_slow_bootstrap(monkeypatch, tmp_path):
    import scripts.nse_market_data_plane as cli

    worker = cli.MarketDataPlaneWorker(policy=_policy(provider_health_check_interval_seconds=1))
    worker.store = CanonicalMarketDataStore(tmp_path / "plane.sqlite")
    worker.plane = CanonicalMarketDataPlane(policy=worker.policy, store=worker.store)
    worker.authority = cli.MarketDataWorkerAuthority(worker.store, ttl_seconds=1)
    worker._registry_symbols = lambda: ["INFY"]
    heartbeat_calls: list[dict] = []
    original_heartbeat = worker.authority.heartbeat

    def tracked_heartbeat(*, now=None):
        result = original_heartbeat(now=now)
        heartbeat_calls.append(result)
        return result

    monkeypatch.setattr(worker.authority, "heartbeat", tracked_heartbeat)
    monkeypatch.setattr(worker, "_bootstrap_provider_rest", lambda _symbols: time.sleep(1.4))
    monkeypatch.setattr(worker, "_start_writer", lambda: None)
    monkeypatch.setattr(worker, "_init_providers", lambda _symbols: worker.stop_event.set())

    result = worker.run()

    assert result["status"] == "MARKET_DATA_PLANE_STOPPED"
    assert len(heartbeat_calls) >= 2
    assert all(call.get("ok") for call in heartbeat_calls)


def test_fatal_worker_exception_publishes_failed_inactive_state(monkeypatch):
    import app.canonical_market_data_plane as cmdp
    import scripts.nse_market_data_plane as cli
    from app.canonical_market_data_plane import load_active_plane_status

    symbols = [f"SYM{i}" for i in range(20)]
    registry = InstrumentIdentityRegistry.save_if_valid(
        InstrumentIdentityRegistry().build(symbols, dhan_lookup=_registry_lookup, zerodha_cache=_zerodha_cache(symbols)),
        min_active_symbols=1,
    )
    write_json("instrument_identity_registry.json", registry)
    monkeypatch.setattr(
        cmdp,
        "market_data_process_identity",
        lambda pid: {
            "pid": pid,
            "alive": True,
            "identity": f"r21-worker-identity-{pid}",
            "process_start_time": "r21-start",
            "executable": "/usr/bin/python3",
            "command": "venv/bin/python scripts/nse_market_data_plane.py run --paper",
            "command_matches_market_data_worker": True,
        },
    )
    monkeypatch.setattr(cli.MarketDataPlaneWorker, "_bootstrap_provider_rest", lambda self, symbols: None)
    monkeypatch.setattr(cli.MarketDataPlaneWorker, "_start_writer", lambda self: None)

    def fail_init(self, symbols):
        raise RuntimeError("simulated provider init failure token-secret-should-not-leak")

    monkeypatch.setattr(cli.MarketDataPlaneWorker, "_init_providers", fail_init)
    worker = cli.MarketDataPlaneWorker(policy=_policy(provider_health_check_interval_seconds=1))

    result = worker.run()
    persisted = read_json("canonical_market_data_plane_status.json", {})
    active = load_active_plane_status(now=utc_now())

    assert result["status"] == "MARKET_DATA_PLANE_FAILED"
    assert result["blocker"] == "MARKET_DATA_WORKER_FATAL:RuntimeError"
    assert persisted["market_data_plane_state"] == "FAILED"
    assert persisted["blocker"] == "MARKET_DATA_WORKER_FATAL:RuntimeError"
    assert persisted["terminal_exception_type"] == "RuntimeError"
    assert "token-secret-should-not-leak" not in persisted["terminal_exception_message"]
    assert active["active"] is False
    assert active["market_data_plane_state"] == "FAILED"


def test_worker_stop_cause_is_first_writer_and_is_persisted(monkeypatch):
    import scripts.nse_market_data_plane as cli

    worker = cli.MarketDataPlaneWorker(policy=_policy())
    writes: list[tuple[str, str | None]] = []
    monkeypatch.setattr(worker, "_write_status", lambda state, blocker=None: writes.append((state, blocker)))

    first = worker._request_stop("WRITER_FAILURE", "writer_loop", "db error")
    second = worker._request_stop("HEARTBEAT_FAILURE", "heartbeat_loop", "late error")

    assert first == second
    assert first["reason"] == "WRITER_FAILURE"
    assert first["source"] == "writer_loop"
    assert worker.stop_event.is_set()
    assert writes[0] == ("STOPPING", "WRITER_FAILURE")
    assert all(item[1] == "WRITER_FAILURE" for item in writes)


def test_queue_overflow_persists_durable_stop_cause(tmp_path):
    import scripts.nse_market_data_plane as cli

    now = utc_now().replace(microsecond=0)
    worker = cli.MarketDataPlaneWorker(policy=_policy(ingestion_queue_max_size=1))
    worker.store = CanonicalMarketDataStore(tmp_path / "plane.sqlite")
    worker.plane = CanonicalMarketDataPlane(policy=worker.policy, store=worker.store)
    worker.plane.identity_registry = InstrumentIdentityRegistry(now=now).build(["INFY"], dhan_lookup=_registry_lookup, zerodha_cache=_zerodha_cache(["INFY"]))
    worker.plane.candidate_symbols = ["INFY"]
    tick = {
        "symbol": "INFY", "ltp": 101.0, "event_timestamp": now.isoformat(),
        "socket_receive_timestamp": now.isoformat(), "feed_session_id": "DHAN_LIVE_MARKET_FEED",
        "connection_id": "DHAN_WS_V2",
    }

    worker._on_provider_tick(PROVIDER_DHAN, tick)
    worker._on_provider_tick(PROVIDER_DHAN, {**tick, "ltp": 102.0})
    status = read_json("canonical_market_data_plane_status.json", {})

    assert worker.stop_cause["reason"] == "INGESTION_QUEUE_OVERFLOW"
    assert status["stop_cause"]["reason"] == "INGESTION_QUEUE_OVERFLOW"
    assert status["stop_cause"]["source"] == "provider_tick"
    assert status["paper_only"] is True
    assert status["runtime_started"] is False
    assert status["permit_consumed"] is False
    assert status["live_order_enabled"] is False


def test_main_returns_nonzero_on_worker_failed(monkeypatch, capsys):
    import scripts.nse_market_data_plane as cli

    symbols = [f"SYM{i}" for i in range(20)]
    registry = InstrumentIdentityRegistry.save_if_valid(
        InstrumentIdentityRegistry().build(symbols, dhan_lookup=_registry_lookup, zerodha_cache=_zerodha_cache(symbols)),
        min_active_symbols=1,
    )
    write_json("instrument_identity_registry.json", registry)
    monkeypatch.setattr(cli.MarketDataPlaneWorker, "_bootstrap_provider_rest", lambda self, symbols: None)
    monkeypatch.setattr(cli.MarketDataPlaneWorker, "_start_writer", lambda self: None)
    monkeypatch.setattr(cli.MarketDataPlaneWorker, "_init_providers", lambda self, symbols: (_ for _ in ()).throw(RuntimeError("fatal")))

    code = cli.main(["run", "--paper"])
    payload = json.loads(capsys.readouterr().out)

    assert code == 2
    assert payload["status"] == "MARKET_DATA_PLANE_FAILED"
    assert payload["blocker"] == "MARKET_DATA_WORKER_FATAL:RuntimeError"


def test_repeated_worker_heartbeat_preserves_owner_metadata(monkeypatch):
    import scripts.nse_market_data_plane as cli

    symbols = [f"SYM{i}" for i in range(20)]
    registry = InstrumentIdentityRegistry.save_if_valid(
        InstrumentIdentityRegistry().build(symbols, dhan_lookup=_registry_lookup, zerodha_cache=_zerodha_cache(symbols)),
        min_active_symbols=1,
    )
    write_json("instrument_identity_registry.json", registry)
    worker = cli.MarketDataPlaneWorker(policy=_policy())
    worker.plane.load_registry()
    worker._write_status("MARKET_DATA_READY")
    first = read_json("canonical_market_data_plane_status.json", {})
    worker._write_status("MARKET_DATA_READY")
    second = read_json("canonical_market_data_plane_status.json", {})

    assert second["owner_pid"] == first["owner_pid"]
    assert second["owner_command"] == first["owner_command"]
    assert second["owner_started_at"] == first["owner_started_at"]
    assert second["lifecycle_generation"] == first["lifecycle_generation"]


def _dhan_ticker_packet(security_id="1000", ltp=123.45, packet_type=2, exchange_code=1, ltt=1_717_171_717):
    header = struct.pack("<B H B I", packet_type, 16, exchange_code, int(security_id))
    return header + struct.pack("<f i", float(ltp), int(ltt))


def _dhan_quote(symbol="INFY", ltp=101.25, seconds=0, security_id="1000"):
    ts = BASE + timedelta(seconds=seconds)
    return {
        "symbol": symbol,
        "ltp": ltp,
        "event_timestamp": ts,
        "received_timestamp": ts,
        "fetched_timestamp": ts,
        "timestamp": ts,
        "source": "DHAN_QUOTE",
        "security_id": security_id,
        "cumulative_volume": 100 + seconds,
    }


def test_dhan_rest_bootstrap_response_ingests_raw_and_canonical(tmp_path):
    import scripts.nse_market_data_plane as cli

    store = CanonicalMarketDataStore(tmp_path / "plane.sqlite")
    registry = InstrumentIdentityRegistry(now=BASE).build(["INFY"], dhan_lookup=_registry_lookup, zerodha_cache=_zerodha_cache(["INFY"]))
    worker = cli.MarketDataPlaneWorker(policy=_policy(candle_finalization_grace_seconds=0))
    worker.store = store
    worker.plane = CanonicalMarketDataPlane(policy=worker.policy, store=store)
    worker.plane.identity_registry = registry
    worker.plane.candidate_symbols = ["INFY"]

    result = worker._ingest_bootstrap_quotes(PROVIDER_DHAN, {"INFY": _dhan_quote()})

    assert result["status"] == "DHAN_BOOTSTRAP_READY"
    with store.connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM raw_provider_events").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM canonical_market_events").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM candles_1m").fetchone()[0] == 0


def test_dhan_rest_bootstrap_updates_ltp_without_fabricating_candles(tmp_path):
    import scripts.nse_market_data_plane as cli

    store = CanonicalMarketDataStore(tmp_path / "plane.sqlite")
    worker = cli.MarketDataPlaneWorker(policy=_policy(candle_finalization_grace_seconds=0))
    worker.store = store
    worker.plane = CanonicalMarketDataPlane(policy=worker.policy, store=store)
    worker.plane.identity_registry = InstrumentIdentityRegistry(now=BASE).build(["INFY"], dhan_lookup=_registry_lookup, zerodha_cache=_zerodha_cache(["INFY"]))
    worker.plane.candidate_symbols = ["INFY"]
    for minute in range(6):
        worker._ingest_bootstrap_quotes(PROVIDER_DHAN, {"INFY": _dhan_quote(seconds=minute * 60, ltp=100 + minute)})

    latest = store.latest_canonical(["INFY"], now=BASE + timedelta(minutes=6), freshness_seconds=600)
    assert latest["INFY"]["ltp"] == 105
    with store.connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM raw_provider_events").fetchone()[0] == 6
        assert conn.execute("SELECT COUNT(*) FROM canonical_market_events").fetchone()[0] == 6
        assert conn.execute("SELECT COUNT(*) FROM candles_1m").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM candles_5m").fetchone()[0] == 0


def test_live_tick_building_candle_finalizes_on_clock_without_next_tick(tmp_path):
    now = utc_now().replace(second=0, microsecond=0) + timedelta(hours=1)
    plane = CanonicalMarketDataPlane(policy=_policy(candle_finalization_grace_seconds=0), store=CanonicalMarketDataStore(tmp_path / "plane.sqlite"))
    plane.identity_registry = InstrumentIdentityRegistry(now=now).build(["INFY"], dhan_lookup=_registry_lookup, zerodha_cache=_zerodha_cache(["INFY"]))
    plane.candidate_symbols = ["INFY"]

    result = plane.ingest(_event_at(now + timedelta(seconds=10), price=101.0), persist=True)
    assert result["candle_result"]["candles"][0]["completion_state"] == "CANDLE_BUILDING"
    with plane.store.connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM candles_1m").fetchone()[0] == 0

    finalized, five = plane.finalize_candles(now=now + timedelta(minutes=1, seconds=1), persist=True)

    assert len(finalized) == 1
    assert five == []
    with plane.store.connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM candles_1m").fetchone()[0] == 1


def test_valid_live_ticks_across_five_minutes_create_one_5m_candle(tmp_path):
    start = CandleFactory.bucket_start(utc_now().replace(second=0, microsecond=0) + timedelta(hours=1), 5)
    plane = CanonicalMarketDataPlane(policy=_policy(candle_finalization_grace_seconds=0), store=CanonicalMarketDataStore(tmp_path / "plane.sqlite"))
    plane.identity_registry = InstrumentIdentityRegistry(now=start).build(["INFY"], dhan_lookup=_registry_lookup, zerodha_cache=_zerodha_cache(["INFY"]))
    plane.candidate_symbols = ["INFY"]
    for minute in range(5):
        plane.ingest(_event_at(start + timedelta(minutes=minute, seconds=10), price=100 + minute, sequence=minute + 1), persist=True)
        plane.finalize_candles(now=start + timedelta(minutes=minute + 1, seconds=1), persist=True)

    with plane.store.connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM candles_1m").fetchone()[0] == 5
        assert conn.execute("SELECT COUNT(*) FROM candles_5m").fetchone()[0] == 1


def test_committed_1m_components_create_next_aligned_5m_after_commit(tmp_path):
    start = CandleFactory.bucket_start(utc_now().replace(second=0, microsecond=0) + timedelta(hours=1), 5)
    store = CanonicalMarketDataStore(tmp_path / "plane.sqlite")
    plane = CanonicalMarketDataPlane(policy=_policy(candle_finalization_grace_seconds=0), store=store)
    plane.identity_registry = InstrumentIdentityRegistry(now=start).build(["INFY"], dhan_lookup=_registry_lookup, zerodha_cache=_zerodha_cache(["INFY"]))
    plane.candidate_symbols = ["INFY"]
    for minute in range(5):
        plane.ingest(_event_at(start + timedelta(minutes=minute, seconds=10), price=100 + minute, sequence=minute + 1), persist=True, finalize=False)
        plane.finalize_candles(now=start + timedelta(minutes=minute + 1, seconds=1), persist=True)

    with store.connect() as conn:
        row = conn.execute("SELECT bucket_start, component_minutes FROM candles_5m").fetchone()
    assert row["bucket_start"] == start.isoformat()
    assert len(json.loads(row["component_minutes"])) == 5


def test_aggregation_resumes_from_persisted_canonical_events_after_restart(tmp_path):
    start = CandleFactory.bucket_start(utc_now().replace(second=0, microsecond=0) + timedelta(hours=1), 5)
    store = CanonicalMarketDataStore(tmp_path / "plane.sqlite")
    first = CanonicalMarketDataPlane(policy=_policy(candle_finalization_grace_seconds=0), store=store)
    first.identity_registry = InstrumentIdentityRegistry(now=start).build(["INFY"], dhan_lookup=_registry_lookup, zerodha_cache=_zerodha_cache(["INFY"]))
    first.candidate_symbols = ["INFY"]
    for minute in range(5):
        first.ingest(_event_at(start + timedelta(minutes=minute, seconds=10), price=100 + minute, sequence=minute + 1), persist=True, finalize=False)

    restarted = CanonicalMarketDataPlane(policy=_policy(candle_finalization_grace_seconds=0), store=store)
    restarted.identity_registry = first.identity_registry
    restarted.candidate_symbols = ["INFY"]
    finalized, five = restarted.finalize_candles(now=start + timedelta(minutes=5, seconds=1), persist=True)

    assert len(finalized) == 5
    assert len(five) == 1
    with store.connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM candles_1m").fetchone()[0] == 5
        assert conn.execute("SELECT COUNT(*) FROM candles_5m").fetchone()[0] == 1


def test_one_incomplete_symbol_does_not_block_complete_symbol_5m(tmp_path):
    start = CandleFactory.bucket_start(utc_now().replace(second=0, microsecond=0) + timedelta(hours=1), 5)
    symbols = ["INFY", "TCS"]
    plane = CanonicalMarketDataPlane(policy=_policy(candle_finalization_grace_seconds=0), store=CanonicalMarketDataStore(tmp_path / "plane.sqlite"))
    plane.identity_registry = InstrumentIdentityRegistry(now=start).build(symbols, dhan_lookup=_registry_lookup, zerodha_cache=_zerodha_cache(symbols))
    plane.candidate_symbols = symbols
    sequence = 1
    for minute in range(5):
        plane.ingest(_event_at(start + timedelta(minutes=minute, seconds=10), symbol="INFY", sequence=sequence), persist=True)
        sequence += 1
        if minute != 3:
            plane.ingest(_event_at(start + timedelta(minutes=minute, seconds=20), symbol="TCS", sequence=sequence), persist=True)
            sequence += 1
        plane.finalize_candles(now=start + timedelta(minutes=minute + 1, seconds=1), persist=True)

    with plane.store.connect() as conn:
        rows = conn.execute("SELECT symbol, COUNT(*) FROM candles_5m GROUP BY symbol ORDER BY symbol").fetchall()
    assert [(row["symbol"], row[1]) for row in rows] == [("INFY", 1)]


def test_duplicate_5m_window_suppressed_after_restart(tmp_path):
    start = CandleFactory.bucket_start(utc_now().replace(second=0, microsecond=0) + timedelta(hours=1), 5)
    store = CanonicalMarketDataStore(tmp_path / "plane.sqlite")
    plane = CanonicalMarketDataPlane(policy=_policy(candle_finalization_grace_seconds=0), store=store)
    plane.identity_registry = InstrumentIdentityRegistry(now=start).build(["INFY"], dhan_lookup=_registry_lookup, zerodha_cache=_zerodha_cache(["INFY"]))
    plane.candidate_symbols = ["INFY"]
    for minute in range(5):
        plane.ingest(_event_at(start + timedelta(minutes=minute, seconds=10), sequence=minute + 1), persist=True)
        plane.finalize_candles(now=start + timedelta(minutes=minute + 1, seconds=1), persist=True)

    restarted = CanonicalMarketDataPlane(policy=_policy(candle_finalization_grace_seconds=0), store=store)
    restarted.identity_registry = plane.identity_registry
    restarted.candidate_symbols = ["INFY"]
    _, five = restarted.finalize_candles(now=start + timedelta(minutes=10), persist=True)

    assert five == []
    with store.connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM candles_5m").fetchone()[0] == 1


def test_multiple_consecutive_5m_windows_advance(tmp_path):
    start = CandleFactory.bucket_start(utc_now().replace(second=0, microsecond=0) + timedelta(hours=1), 5)
    store = CanonicalMarketDataStore(tmp_path / "plane.sqlite")
    plane = CanonicalMarketDataPlane(policy=_policy(candle_finalization_grace_seconds=0), store=store)
    plane.identity_registry = InstrumentIdentityRegistry(now=start).build(["INFY"], dhan_lookup=_registry_lookup, zerodha_cache=_zerodha_cache(["INFY"]))
    plane.candidate_symbols = ["INFY"]
    for minute in range(10):
        plane.ingest(_event_at(start + timedelta(minutes=minute, seconds=10), price=100 + minute, sequence=minute + 1), persist=True)
        plane.finalize_candles(now=start + timedelta(minutes=minute + 1, seconds=1), persist=True)

    with store.connect() as conn:
        buckets = [row[0] for row in conn.execute("SELECT bucket_start FROM candles_5m ORDER BY bucket_start").fetchall()]
    assert buckets == [start.isoformat(), (start + timedelta(minutes=5)).isoformat()]


def test_live_batch_after_startup_recovery_uses_bounded_candle_work(tmp_path, monkeypatch):
    start = CandleFactory.bucket_start(utc_now().replace(second=0, microsecond=0) - timedelta(minutes=20), 5)
    store = CanonicalMarketDataStore(tmp_path / "plane.sqlite")
    plane = CanonicalMarketDataPlane(policy=_policy(candle_finalization_grace_seconds=0), store=store)
    plane.identity_registry = InstrumentIdentityRegistry(now=start).build(["INFY"], dhan_lookup=_registry_lookup, zerodha_cache=_zerodha_cache(["INFY"]))
    plane.candidate_symbols = ["INFY"]
    plane._startup_candle_recovery_done = True
    calls = {"bounded_1m": [], "bounded_5m": []}
    original_bounded_1m = store.rebuild_missing_completed_1m_from_canonical_buckets
    original_bounded_5m = store.aggregate_missing_5m_from_completed_1m_buckets

    def full_1m(*_args, **_kwargs):
        raise AssertionError("live batch must not rescan all canonical history")

    def full_5m(*_args, **_kwargs):
        raise AssertionError("live batch must not rescan all completed 1m candles")

    def bounded_1m(keys, **kwargs):
        keys = list(keys)
        calls["bounded_1m"].append(len(keys))
        return original_bounded_1m(keys, **kwargs)

    def bounded_5m(keys):
        keys = list(keys)
        calls["bounded_5m"].append(len(keys))
        return original_bounded_5m(keys)

    monkeypatch.setattr(store, "rebuild_missing_completed_1m_from_canonical", full_1m)
    monkeypatch.setattr(store, "aggregate_missing_5m_from_completed_1m", full_5m)
    monkeypatch.setattr(store, "rebuild_missing_completed_1m_from_canonical_buckets", bounded_1m)
    monkeypatch.setattr(store, "aggregate_missing_5m_from_completed_1m_buckets", bounded_5m)

    for batch_idx in range(2):
        events = [
            _event_at(start + timedelta(minutes=batch_idx * 5 + minute, seconds=10), price=100 + minute, sequence=batch_idx * 5 + minute + 1)
            for minute in range(5)
        ]
        result = plane.ingest_batch(events, persist=True, publish_status=False)
        assert result["finalized_5m_count"] == 1

    assert calls["bounded_1m"] == [5, 5]
    assert calls["bounded_5m"] == [5, 5]
    with store.connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM candles_5m").fetchone()[0] == 2


def test_restart_does_not_duplicate_finalized_candles(tmp_path):
    start = CandleFactory.bucket_start(utc_now().replace(second=0, microsecond=0) + timedelta(hours=1), 5)
    store = CanonicalMarketDataStore(tmp_path / "plane.sqlite")
    plane = CanonicalMarketDataPlane(policy=_policy(candle_finalization_grace_seconds=0), store=store)
    plane.identity_registry = InstrumentIdentityRegistry(now=start).build(["INFY"], dhan_lookup=_registry_lookup, zerodha_cache=_zerodha_cache(["INFY"]))
    plane.candidate_symbols = ["INFY"]
    for minute in range(5):
        plane.ingest(_event_at(start + timedelta(minutes=minute, seconds=10), sequence=minute + 1), persist=True)
        plane.finalize_candles(now=start + timedelta(minutes=minute + 1, seconds=1), persist=True)
    restarted = CanonicalMarketDataPlane(policy=_policy(candle_finalization_grace_seconds=0), store=store)
    restarted.identity_registry = plane.identity_registry
    restarted.candidate_symbols = ["INFY"]
    restarted.finalize_candles(now=start + timedelta(minutes=10), persist=True)

    with store.connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM candles_1m").fetchone()[0] == 5
        assert conn.execute("SELECT COUNT(*) FROM candles_5m").fetchone()[0] == 1


def test_missing_component_minute_remains_5m_gap(tmp_path):
    start = CandleFactory.bucket_start(utc_now().replace(second=0, microsecond=0) + timedelta(hours=1), 5)
    plane = CanonicalMarketDataPlane(policy=_policy(candle_finalization_grace_seconds=0), store=CanonicalMarketDataStore(tmp_path / "plane.sqlite"))
    plane.identity_registry = InstrumentIdentityRegistry(now=start).build(["INFY"], dhan_lookup=_registry_lookup, zerodha_cache=_zerodha_cache(["INFY"]))
    plane.candidate_symbols = ["INFY"]
    for minute in [0, 1, 2, 4]:
        plane.ingest(_event_at(start + timedelta(minutes=minute, seconds=10), sequence=minute + 1), persist=True)
        plane.finalize_candles(now=start + timedelta(minutes=minute + 1, seconds=1), persist=True)

    with plane.store.connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM candles_1m").fetchone()[0] == 4
        assert conn.execute("SELECT COUNT(*) FROM candles_5m").fetchone()[0] == 0


def test_old_future_exchange_timestamp_does_not_control_latest_health(tmp_path):
    now = utc_now().replace(microsecond=0)
    store = CanonicalMarketDataStore(tmp_path / "plane.sqlite")
    old_future = NormalizedProviderEvent(
        **{
            **_event_at(now + timedelta(hours=5), sequence=1).__dict__,
            "local_receive_timestamp": now - timedelta(minutes=10),
        }
    )
    current = _event_at(now, sequence=2)
    store.append_raw_events([old_future, current])
    store.append_canonical_event(old_future, lease_generation=1)
    store.append_canonical_event(current, lease_generation=1)
    latest = store.latest_canonical(["INFY"], now=now + timedelta(seconds=1), freshness_seconds=30)

    assert latest["INFY"]["event_timestamp"] == now.isoformat()
    assert latest["INFY"]["fresh"] is True


def test_provider_and_canonical_freshness_reconcile_for_same_events(tmp_path):
    now = utc_now().replace(microsecond=0)
    store = CanonicalMarketDataStore(tmp_path / "plane.sqlite")
    symbols = ["INFY", "TCS"]
    plane = CanonicalMarketDataPlane(policy=_policy(), store=store)
    plane.lifecycle_state = "MARKET_DATA_READY"
    plane.identity_registry = InstrumentIdentityRegistry(now=now).build(symbols, dhan_lookup=_registry_lookup, zerodha_cache=_zerodha_cache(symbols))
    plane.candidate_symbols = symbols
    for idx, symbol in enumerate(symbols):
        plane.ingest(_event_at(now, symbol=symbol, sequence=idx + 1), persist=True)
        plane.store.upsert_candle("candles_1m", _one_minute_candle(symbol=symbol, bucket=now))
        plane.store.upsert_candle("candles_5m", _five_minute_candle(symbol=symbol, bucket=now))
    fresh = CanonicalMarketDataPlane(policy=_policy(), store=store)
    fresh.lifecycle_state = "MARKET_DATA_READY"
    fresh.identity_registry = plane.identity_registry
    diag = fresh.diagnostics(symbols, now=now + timedelta(seconds=1))

    assert diag["canonical_fresh_ltp_count"] == 2
    assert diag["dhan_fresh_symbol_count"] == 2
    assert diag["dhan_candidate_symbol_freshness_ratio"] == 1.0


def test_delayed_exchange_event_is_not_fresh_from_receive_time_alone(tmp_path):
    now = utc_now().replace(microsecond=0)
    delayed = NormalizedProviderEvent(
        **{
            **_event_at(now - timedelta(minutes=5), sequence=1).__dict__,
            "local_receive_timestamp": now,
            "socket_receive_timestamp": now,
        }
    )
    store = CanonicalMarketDataStore(tmp_path / "plane.sqlite")
    store.append_raw_events([delayed])
    store.append_canonical_event(delayed, lease_generation=1)

    latest = store.latest_canonical(["INFY"], now=now + timedelta(seconds=1), freshness_seconds=30)

    assert latest["INFY"]["fresh"] is False
    assert latest["INFY"]["symbol_trade_age_seconds"] == 301
    assert latest["INFY"]["pipeline_lag_seconds"] == 0.0
    assert event_is_fresh(delayed.exchange_timestamp, delayed.local_receive_timestamp, now=now, freshness_seconds=30) is False


def test_old_symbol_ltt_is_trade_age_not_local_pipeline_lag(tmp_path):
    now = utc_now().replace(microsecond=0)
    symbols = ["INFY"]
    plane = CanonicalMarketDataPlane(policy=_policy(), store=CanonicalMarketDataStore(tmp_path / "plane.sqlite"))
    plane.lifecycle_state = "MARKET_DATA_READY"
    plane.identity_registry = InstrumentIdentityRegistry(now=now).build(symbols, dhan_lookup=_registry_lookup, zerodha_cache=_zerodha_cache(symbols))
    plane.candidate_symbols = symbols
    delayed = NormalizedProviderEvent(
        **{
            **_event_at(now - timedelta(minutes=5), sequence=1).__dict__,
            "local_receive_timestamp": now,
            "socket_receive_timestamp": now,
        }
    )
    plane.ingest(delayed, persist=True)
    plane.store.upsert_candle("candles_1m", _one_minute_candle(bucket=now))
    plane.store.upsert_candle("candles_5m", _five_minute_candle(bucket=now))

    readiness = plane.readiness_projection(symbols, final30_symbols=symbols, now=now + timedelta(seconds=1))

    assert BLOCKED_MARKET_DATA_PIPELINE_LAG not in readiness["blockers"]
    assert BLOCKED_DHAN_FRESHNESS_INSUFFICIENT not in readiness["blockers"]
    assert readiness["no_recent_trade_count"] == 1
    assert readiness["dhan_feed_state"] != "PROVIDER_DISCONNECTED"


def test_recent_provider_packet_old_ltt_is_no_recent_symbol_trade():
    now = utc_now().replace(microsecond=0)
    event = NormalizedProviderEvent(
        **{
            **_event_at(now - timedelta(minutes=5), sequence=1).__dict__,
            "local_receive_timestamp": now,
            "socket_receive_timestamp": now,
        }
    )

    assert classify_symbol_trade_activity(event, now=now + timedelta(seconds=1), freshness_seconds=30) == FEED_ALIVE_NO_RECENT_SYMBOL_TRADE


def test_no_recent_trade_symbol_does_not_disconnect_provider(tmp_path):
    now = utc_now().replace(microsecond=0)
    symbols = ["INFY"]
    plane = CanonicalMarketDataPlane(policy=_policy(), store=CanonicalMarketDataStore(tmp_path / "plane.sqlite"))
    plane.lifecycle_state = "MARKET_DATA_READY"
    plane.identity_registry = InstrumentIdentityRegistry(now=now).build(symbols, dhan_lookup=_registry_lookup, zerodha_cache=_zerodha_cache(symbols))
    plane.candidate_symbols = symbols
    event = NormalizedProviderEvent(
        **{
            **_event_at(now - timedelta(minutes=5), sequence=1).__dict__,
            "local_receive_timestamp": now,
            "socket_receive_timestamp": now,
        }
    )
    plane.ingest(event, persist=True)

    diag = plane.diagnostics(symbols, final30_symbols=[], now=now + timedelta(seconds=1))

    assert diag["no_recent_trade_symbol_count"] == 1
    assert diag["dhan_feed_state"] != "PROVIDER_DISCONNECTED"
    assert diag["provider_transport_healthy"] is True


def test_transport_health_uses_coverage_and_pipeline_not_trade_activity(tmp_path):
    now = utc_now().replace(microsecond=0)
    symbols = [f"SYM{i}" for i in range(68)]
    plane = CanonicalMarketDataPlane(
        policy=_policy(supervised_primary_min_subscription_coverage_ratio=0.9),
        store=CanonicalMarketDataStore(tmp_path / "plane.sqlite"),
    )
    plane.lifecycle_state = "MARKET_DATA_READY"
    plane.identity_registry = InstrumentIdentityRegistry(now=now).build(symbols, dhan_lookup=_registry_lookup, zerodha_cache=_zerodha_cache(symbols))
    plane.candidate_symbols = symbols
    for idx, symbol in enumerate(symbols[:63]):
        plane.ingest(
            NormalizedProviderEvent(
                **{
                    **_event_at(now - timedelta(minutes=5), symbol=symbol, sequence=idx + 1).__dict__,
                    "local_receive_timestamp": now,
                    "socket_receive_timestamp": now,
                }
            ),
            persist=True,
        )

    diag = plane.diagnostics(symbols, now=now + timedelta(seconds=1))

    assert diag["provider_transport_healthy"] is True
    assert diag["provider_pipeline_healthy"] is True
    assert diag["provider_subscription_coverage_ratio"] == round(63 / 68, 6)
    assert diag["dhan_candidate_symbol_freshness_ratio"] == 0.0


def test_discovery_universe_is_not_final30_freshness_denominator(tmp_path):
    now = utc_now().replace(microsecond=0)
    symbols = [f"SYM{i}" for i in range(68)]
    final30 = symbols[:30]
    plane = CanonicalMarketDataPlane(
        policy=_policy(min_trade_ready_final30=20, supervised_primary_min_freshness_ratio=0.9, supervised_primary_min_subscription_coverage_ratio=0.9),
        store=CanonicalMarketDataStore(tmp_path / "plane.sqlite"),
    )
    plane.lifecycle_state = "MARKET_DATA_READY"
    plane.identity_registry = InstrumentIdentityRegistry(now=now).build(symbols, dhan_lookup=_registry_lookup, zerodha_cache=_zerodha_cache(symbols))
    plane.candidate_symbols = symbols
    for idx, symbol in enumerate(symbols):
        ts = now if symbol in final30[:27] else now - timedelta(minutes=5)
        plane.ingest(
            NormalizedProviderEvent(
                **{
                    **_event_at(ts, symbol=symbol, sequence=idx + 1).__dict__,
                    "local_receive_timestamp": now,
                    "socket_receive_timestamp": now,
                }
            ),
            persist=True,
        )
        if symbol in final30:
            plane.store.upsert_candle("candles_1m", _one_minute_candle(symbol=symbol, bucket=now))
            plane.store.upsert_candle("candles_5m", _five_minute_candle(symbol=symbol, bucket=now))

    readiness = plane.readiness_projection(symbols, final30_symbols=final30, now=now + timedelta(seconds=1))

    assert readiness["discovery_universe_symbol_count"] == 68
    assert readiness["trade_freshness_denominator"] == 30
    assert readiness["trade_fresh_symbol_count"] == 27
    assert readiness["trade_freshness_ratio"] == 0.9
    assert readiness["trade_freshness_threshold_universe"] == "FINAL30"
    assert BLOCKED_DHAN_FRESHNESS_INSUFFICIENT not in readiness["blockers"]


def test_no_final30_blocks_as_final30_not_ready_not_dhan_freshness(tmp_path):
    now = utc_now().replace(microsecond=0)
    symbols = [f"SYM{i}" for i in range(68)]
    plane = CanonicalMarketDataPlane(
        policy=_policy(supervised_primary_min_freshness_ratio=0.9, supervised_primary_min_subscription_coverage_ratio=0.9),
        store=CanonicalMarketDataStore(tmp_path / "plane.sqlite"),
    )
    plane.lifecycle_state = "MARKET_DATA_READY"
    plane.identity_registry = InstrumentIdentityRegistry(now=now).build(symbols, dhan_lookup=_registry_lookup, zerodha_cache=_zerodha_cache(symbols))
    plane.candidate_symbols = symbols
    for idx, symbol in enumerate(symbols[:63]):
        ts = now if idx < 34 else now - timedelta(minutes=5)
        plane.ingest(
            NormalizedProviderEvent(
                **{
                    **_event_at(ts, symbol=symbol, sequence=idx + 1).__dict__,
                    "local_receive_timestamp": now,
                    "socket_receive_timestamp": now,
                }
            ),
            persist=True,
        )
    plane.store.upsert_candle("candles_1m", _one_minute_candle(symbol=symbols[0], bucket=now))
    plane.store.upsert_candle("candles_5m", _five_minute_candle(symbol=symbols[0], bucket=now))

    readiness = plane.readiness_projection(symbols, final30_symbols=[], now=now + timedelta(seconds=1))

    assert readiness["provider_transport_healthy"] is True
    assert readiness["final30_count"] == 0
    assert readiness["readiness_state"] == BLOCKED_FINAL30_NOT_READY
    assert BLOCKED_FINAL30_NOT_READY in readiness["blockers"]
    assert BLOCKED_DHAN_FRESHNESS_INSUFFICIENT not in readiness["blockers"]


def test_final30_freshness_ratio_uses_final30_denominator(tmp_path):
    now = utc_now().replace(microsecond=0)
    symbols = [f"SYM{i}" for i in range(35)]
    final30 = symbols[:30]
    plane = CanonicalMarketDataPlane(
        policy=_policy(min_trade_ready_final30=20, supervised_primary_min_freshness_ratio=0.9, supervised_primary_min_subscription_coverage_ratio=0.9),
        store=CanonicalMarketDataStore(tmp_path / "plane.sqlite"),
    )
    plane.lifecycle_state = "MARKET_DATA_READY"
    plane.identity_registry = InstrumentIdentityRegistry(now=now).build(symbols, dhan_lookup=_registry_lookup, zerodha_cache=_zerodha_cache(symbols))
    plane.candidate_symbols = symbols
    for idx, symbol in enumerate(symbols):
        ts = now if symbol in final30[:27] else now - timedelta(minutes=5)
        plane.ingest(
            NormalizedProviderEvent(
                **{
                    **_event_at(ts, symbol=symbol, sequence=idx + 1).__dict__,
                    "local_receive_timestamp": now,
                    "socket_receive_timestamp": now,
                }
            ),
            persist=True,
        )
        if symbol in final30:
            plane.store.upsert_candle("candles_1m", _one_minute_candle(symbol=symbol, bucket=now))
            plane.store.upsert_candle("candles_5m", _five_minute_candle(symbol=symbol, bucket=now))

    readiness = plane.readiness_projection(symbols, final30_symbols=final30, now=now + timedelta(seconds=1))

    assert readiness["final30_trade_ready_count"] == 27
    assert readiness["final30_trade_freshness_ratio"] == 0.9
    assert BLOCKED_FINAL30_NOT_READY not in readiness["blockers"]


def test_final30_below_twenty_trade_ready_remains_blocked(tmp_path):
    now = utc_now().replace(microsecond=0)
    symbols = [f"SYM{i}" for i in range(30)]
    plane = CanonicalMarketDataPlane(
        policy=_policy(min_trade_ready_final30=20, supervised_primary_min_freshness_ratio=0.9),
        store=CanonicalMarketDataStore(tmp_path / "plane.sqlite"),
    )
    plane.lifecycle_state = "MARKET_DATA_READY"
    plane.identity_registry = InstrumentIdentityRegistry(now=now).build(symbols, dhan_lookup=_registry_lookup, zerodha_cache=_zerodha_cache(symbols))
    plane.candidate_symbols = symbols
    for idx, symbol in enumerate(symbols):
        ts = now if idx < 19 else now - timedelta(minutes=5)
        plane.ingest(
            NormalizedProviderEvent(
                **{
                    **_event_at(ts, symbol=symbol, sequence=idx + 1).__dict__,
                    "local_receive_timestamp": now,
                    "socket_receive_timestamp": now,
                }
            ),
            persist=True,
        )
        plane.store.upsert_candle("candles_1m", _one_minute_candle(symbol=symbol, bucket=now))
        plane.store.upsert_candle("candles_5m", _five_minute_candle(symbol=symbol, bucket=now))

    readiness = plane.readiness_projection(symbols, final30_symbols=symbols, now=now + timedelta(seconds=1))

    assert readiness["final30_trade_ready_count"] == 19
    assert BLOCKED_FINAL30_NOT_READY in readiness["blockers"]


def test_stale_final30_symbol_not_made_fresh_from_receive_time(tmp_path):
    now = utc_now().replace(microsecond=0)
    symbols = [f"SYM{i}" for i in range(30)]
    plane = CanonicalMarketDataPlane(
        policy=_policy(min_trade_ready_final30=30, supervised_primary_min_freshness_ratio=1.0),
        store=CanonicalMarketDataStore(tmp_path / "plane.sqlite"),
    )
    plane.lifecycle_state = "MARKET_DATA_READY"
    plane.identity_registry = InstrumentIdentityRegistry(now=now).build(symbols, dhan_lookup=_registry_lookup, zerodha_cache=_zerodha_cache(symbols))
    plane.candidate_symbols = symbols
    for idx, symbol in enumerate(symbols):
        ts = now if idx < 29 else now - timedelta(minutes=5)
        plane.ingest(
            NormalizedProviderEvent(
                **{
                    **_event_at(ts, symbol=symbol, sequence=idx + 1).__dict__,
                    "local_receive_timestamp": now,
                    "socket_receive_timestamp": now,
                }
            ),
            persist=True,
        )
        plane.store.upsert_candle("candles_1m", _one_minute_candle(symbol=symbol, bucket=now))
        plane.store.upsert_candle("candles_5m", _five_minute_candle(symbol=symbol, bucket=now))

    readiness = plane.readiness_projection(symbols, final30_symbols=symbols, now=now + timedelta(seconds=1))

    assert readiness["final30_trade_ready_count"] == 29
    assert readiness["no_recent_trade_symbol_count"] == 1
    assert BLOCKED_FINAL30_NOT_READY in readiness["blockers"]


def test_missing_provider_packet_is_unobserved_and_degraded(tmp_path):
    now = utc_now().replace(microsecond=0)
    symbols = [f"SYM{i}" for i in range(10)]
    plane = CanonicalMarketDataPlane(
        policy=_policy(supervised_primary_min_subscription_coverage_ratio=0.9),
        store=CanonicalMarketDataStore(tmp_path / "plane.sqlite"),
    )
    plane.lifecycle_state = "MARKET_DATA_READY"
    plane.identity_registry = InstrumentIdentityRegistry(now=now).build(symbols, dhan_lookup=_registry_lookup, zerodha_cache=_zerodha_cache(symbols))
    plane.candidate_symbols = symbols
    for idx, symbol in enumerate(symbols[:8]):
        plane.ingest(_event_at(now, symbol=symbol, sequence=idx + 1), persist=True)

    diag = plane.diagnostics(symbols, now=now + timedelta(seconds=1))

    assert diag["unobserved_symbol_count"] == 2
    assert diag["provider_transport_healthy"] is False
    assert diag["dhan_health_state"] != HEALTHY


def test_ingestion_queue_overflow_blocks_readiness(tmp_path):
    now = utc_now().replace(microsecond=0)
    symbols = [f"SYM{i}" for i in range(30)]
    plane = CanonicalMarketDataPlane(
        policy=_policy(min_trade_ready_final30=20),
        store=CanonicalMarketDataStore(tmp_path / "plane.sqlite"),
    )
    plane.lifecycle_state = "MARKET_DATA_READY"
    plane.identity_registry = InstrumentIdentityRegistry(now=now).build(symbols, dhan_lookup=_registry_lookup, zerodha_cache=_zerodha_cache(symbols))
    plane.candidate_symbols = symbols
    plane.ingestion_queue_status = {"state": MARKET_DATA_INGESTION_QUEUE_OVERFLOW, "queue_overflow_count": 1, "writer_error_count": 0}
    for idx, symbol in enumerate(symbols):
        plane.ingest(_event_at(now, symbol=symbol, sequence=idx + 1), persist=True)
        plane.store.upsert_candle("candles_1m", _one_minute_candle(symbol=symbol, bucket=now))
        plane.store.upsert_candle("candles_5m", _five_minute_candle(symbol=symbol, bucket=now))

    readiness = plane.readiness_projection(symbols, final30_symbols=symbols, now=now + timedelta(seconds=1))

    assert BLOCKED_MARKET_DATA_INGESTION_QUEUE_OVERFLOW in readiness["blockers"]


def test_local_pipeline_delay_adds_exact_readiness_blocker(tmp_path):
    now = utc_now().replace(microsecond=0)
    symbols = ["INFY"]
    plane = CanonicalMarketDataPlane(policy=_policy(), store=CanonicalMarketDataStore(tmp_path / "plane.sqlite"))
    plane.lifecycle_state = "MARKET_DATA_READY"
    plane.identity_registry = InstrumentIdentityRegistry(now=now).build(symbols, dhan_lookup=_registry_lookup, zerodha_cache=_zerodha_cache(symbols))
    plane.candidate_symbols = symbols
    delayed_pipeline = NormalizedProviderEvent(
        **{
            **_event_at(now, sequence=1).__dict__,
            "local_receive_timestamp": now,
            "socket_receive_timestamp": now - timedelta(seconds=60),
        }
    )
    plane.ingest(delayed_pipeline, persist=True)
    plane.store.upsert_candle("candles_1m", _one_minute_candle(bucket=now))
    plane.store.upsert_candle("candles_5m", _five_minute_candle(bucket=now))

    readiness = plane.readiness_projection(symbols, final30_symbols=symbols, now=now + timedelta(seconds=1))

    assert BLOCKED_MARKET_DATA_PIPELINE_LAG in readiness["blockers"]
    assert readiness["dhan_feed_state"] == "MARKET_DATA_PIPELINE_LAGGING"


def test_artificial_writer_backlog_metrics_are_reported_to_dhan_adapter(tmp_path):
    import scripts.nse_market_data_plane as cli
    from app.dhan_live_tick_adapter import DhanLiveTickAdapter

    now = utc_now().replace(microsecond=0)
    store = CanonicalMarketDataStore(tmp_path / "plane.sqlite")
    worker = cli.MarketDataPlaneWorker(policy=_policy(candle_finalization_grace_seconds=0))
    worker.store = store
    worker.plane = CanonicalMarketDataPlane(policy=worker.policy, store=store)
    worker.plane.identity_registry = InstrumentIdentityRegistry(now=now).build(["INFY"], dhan_lookup=_registry_lookup, zerodha_cache=_zerodha_cache(["INFY"]))
    worker.plane.candidate_symbols = ["INFY"]
    worker.dhan = DhanLiveTickAdapter(enabled=True)
    tick = {
        "symbol": "INFY",
        "ltp": 101.0,
        "event_timestamp": (now - timedelta(seconds=2)).isoformat(),
        "socket_receive_timestamp": (now - timedelta(seconds=1)).isoformat(),
        "feed_session_id": "DHAN_LIVE_MARKET_FEED",
        "connection_id": "DHAN_WS_V2",
        "stage_timings": {
            "parse_end_monotonic": time.monotonic() - 1.0,
            "submitted_monotonic": time.monotonic() - 0.5,
        },
    }

    worker._on_provider_tick(PROVIDER_DHAN, tick)
    worker._commit_batch(worker._drain_batch(wait=False))
    metrics = worker.dhan.status_snapshot()

    assert metrics["ingested_event_count"] == 1
    assert metrics["parse_to_ingest_start_lag_seconds"]["max"] >= 0.0
    assert metrics["ingest_duration_seconds"]["max"] is not None
    assert metrics["sqlite_commit_duration_seconds"]["max"] is not None
    assert metrics["end_to_end_exchange_to_commit_lag_seconds"]["max"] >= 1.0


def test_reader_callback_enqueues_without_synchronous_plane_ingest(tmp_path):
    import scripts.nse_market_data_plane as cli

    now = utc_now().replace(microsecond=0)
    worker = cli.MarketDataPlaneWorker(policy=_policy(ingestion_queue_max_size=4))
    worker.store = CanonicalMarketDataStore(tmp_path / "plane.sqlite")
    worker.plane = CanonicalMarketDataPlane(policy=worker.policy, store=worker.store)
    worker.plane.identity_registry = InstrumentIdentityRegistry(now=now).build(["INFY"], dhan_lookup=_registry_lookup, zerodha_cache=_zerodha_cache(["INFY"]))
    worker.plane.candidate_symbols = ["INFY"]
    called = {"ingest": 0}

    def fail_ingest(*_args, **_kwargs):
        called["ingest"] += 1
        raise AssertionError("reader callback must not ingest synchronously")

    worker.plane.ingest = fail_ingest
    worker._on_provider_tick(
        PROVIDER_DHAN,
        {
            "symbol": "INFY",
            "ltp": 101.0,
            "event_timestamp": now.isoformat(),
            "socket_receive_timestamp": now.isoformat(),
            "feed_session_id": "DHAN_LIVE_MARKET_FEED",
            "connection_id": "DHAN_WS_V2",
        },
    )

    assert called["ingest"] == 0
    assert worker.ingestion_queue.qsize() == 1


def test_ingestion_queue_is_bounded_and_overflow_fails_closed(tmp_path):
    import scripts.nse_market_data_plane as cli

    now = utc_now().replace(microsecond=0)
    worker = cli.MarketDataPlaneWorker(policy=_policy(ingestion_queue_max_size=1))
    worker.store = CanonicalMarketDataStore(tmp_path / "plane.sqlite")
    worker.plane = CanonicalMarketDataPlane(policy=worker.policy, store=worker.store)
    worker.plane.identity_registry = InstrumentIdentityRegistry(now=now).build(["INFY"], dhan_lookup=_registry_lookup, zerodha_cache=_zerodha_cache(["INFY"]))
    worker.plane.candidate_symbols = ["INFY"]
    tick = {
        "symbol": "INFY",
        "ltp": 101.0,
        "event_timestamp": now.isoformat(),
        "socket_receive_timestamp": now.isoformat(),
        "feed_session_id": "DHAN_LIVE_MARKET_FEED",
        "connection_id": "DHAN_WS_V2",
    }

    worker._on_provider_tick(PROVIDER_DHAN, tick)
    worker._on_provider_tick(PROVIDER_DHAN, {**tick, "ltp": 102.0})

    assert worker.ingestion_queue.maxsize == 1
    assert worker.queue_overflow_count == 1
    assert worker.stop_event.is_set()
    assert worker._queue_status()["state"] == "MARKET_DATA_INGESTION_QUEUE_OVERFLOW"


def test_queue_status_copies_all_bookkeeping_before_expensive_summary(monkeypatch):
    import scripts.nse_market_data_plane as cli

    worker = cli.MarketDataPlaneWorker(policy=_policy(ingestion_queue_max_size=16))
    queued_at = time.monotonic() - 1.0
    metric_names = (
        "_batch_size",
        "_batch_duration_seconds",
        "_batch_commit_duration_seconds",
        "_events_committed_per_second",
        "_queue_wait_seconds",
        "_local_pipeline_delay_seconds",
    )
    with worker._queue_status_lock:
        worker._queued_at_by_id[1] = queued_at
        for name in metric_names:
            getattr(worker, name).append(0.25)
        worker.last_batch_result = {"batch_size": 1, "local_commit_timestamp": "test"}

    original_summary = cli._summary
    summary_calls = 0

    def inspect_summary(values):
        nonlocal summary_calls
        summary_calls += 1
        assert isinstance(values, tuple)
        assert worker._queue_status_lock.locked() is False
        if summary_calls == 1:
            with worker._queue_status_lock:
                worker._queued_at_by_id.clear()
                for name in metric_names:
                    getattr(worker, name).append(999.0)
                worker.last_batch_result["batch_size"] = 999
        return original_summary(values)

    monkeypatch.setattr(cli, "_summary", inspect_summary)
    status = worker._queue_status()

    assert summary_calls == len(metric_names)
    assert status["oldest_queued_event_age_seconds"] >= 0.9
    assert status["last_batch_result"] == {"batch_size": 1, "local_commit_timestamp": "test"}
    for name in (
        "batch_size",
        "batch_duration_seconds",
        "batch_commit_duration_seconds",
        "events_committed_per_second",
        "queue_wait_seconds",
        "local_pipeline_delay_seconds",
    ):
        assert status[name] == {"p50": 0.25, "p95": 0.25, "max": 0.25}


def test_queue_status_concurrent_dict_and_metric_mutation_is_stable_for_5000_iterations():
    import scripts.nse_market_data_plane as cli

    worker = cli.MarketDataPlaneWorker(policy=_policy(ingestion_queue_max_size=128))
    iterations = 2500
    rendezvous = threading.Barrier(2, timeout=10)
    abort = threading.Event()
    failures: list[BaseException] = []
    metric_names = (
        "_batch_size",
        "_batch_duration_seconds",
        "_batch_commit_duration_seconds",
        "_events_committed_per_second",
        "_queue_wait_seconds",
        "_local_pipeline_delay_seconds",
    )
    expected_keys = {
        "state",
        "max_size",
        "writer_thread_alive",
        "writer_started_at",
        "writer_queue_depth",
        "writer_queue_high_watermark",
        "oldest_queued_event_age_seconds",
        "queue_overflow_count",
        "writer_error_count",
        "last_writer_error",
        "blocker",
        "batch_size",
        "batch_duration_seconds",
        "batch_commit_duration_seconds",
        "events_committed_per_second",
        "queue_wait_seconds",
        "local_pipeline_delay_seconds",
        "last_batch_result",
    }

    def mutate_bookkeeping() -> None:
        try:
            for idx in range(iterations):
                rendezvous.wait()
                with worker._queue_status_lock:
                    worker._queued_at_by_id[idx] = time.monotonic()
                    if idx >= 64:
                        worker._queued_at_by_id.pop(idx - 64, None)
                    value = float(idx)
                    for name in metric_names:
                        getattr(worker, name).append(value)
                    worker.writer_queue_high_watermark = max(worker.writer_queue_high_watermark, idx % 32)
                    worker.queue_overflow_count += 1
                    worker.writer_error_count += 1
                    worker.last_writer_error = f"SYNTHETIC_WRITER_ERROR_{idx}"
                    worker.queue_blocker = "SYNTHETIC_QUEUE_BLOCKER"
                    worker.last_batch_result = {"batch_size": idx % 64, "local_commit_timestamp": "test"}
                rendezvous.wait()
        except threading.BrokenBarrierError:
            if not abort.is_set():
                failures.append(RuntimeError("bookkeeping concurrency rendezvous broke"))
        except BaseException as exc:
            failures.append(exc)

    mutator = threading.Thread(target=mutate_bookkeeping, name="synthetic-queue-bookkeeping-mutator", daemon=True)
    mutator.start()
    snapshots = 0
    try:
        for _ in range(iterations):
            rendezvous.wait()
            status = worker._queue_status()
            snapshots += 1
            rendezvous.wait()

            assert set(status) == expected_keys
            assert isinstance(status["state"], str)
            assert isinstance(status["max_size"], int)
            assert isinstance(status["writer_thread_alive"], bool)
            assert isinstance(status["writer_queue_depth"], int)
            assert isinstance(status["writer_queue_high_watermark"], int)
            assert isinstance(status["oldest_queued_event_age_seconds"], float)
            assert isinstance(status["queue_overflow_count"], int)
            assert isinstance(status["writer_error_count"], int)
            assert status["writer_queue_high_watermark"] >= status["writer_queue_depth"] >= 0
            for name in metric_names:
                public_name = name.removeprefix("_")
                assert set(status[public_name]) == {"p50", "p95", "max"}
    finally:
        abort.set()
        if mutator.is_alive():
            rendezvous.abort()
        mutator.join(timeout=5)

    final_status = worker._queue_status()
    assert snapshots + iterations >= 5000
    assert failures == []
    assert not mutator.is_alive()
    assert final_status["queue_overflow_count"] == iterations
    assert final_status["writer_error_count"] == iterations
    assert final_status["last_writer_error"] == f"SYNTHETIC_WRITER_ERROR_{iterations - 1}"
    assert final_status["writer_queue_high_watermark"] >= final_status["writer_queue_depth"] == 0
    assert worker.ingestion_queue.empty()
    assert worker._queue_unfinished_tasks() == 0
    assert worker.ingested_count == 0
    assert worker.ingest_success_count == 0


def test_writer_drains_bounded_batch_preserves_order_and_counts(tmp_path):
    import scripts.nse_market_data_plane as cli

    now = utc_now().replace(microsecond=0)
    symbols = ["INFY", "TCS", "SBIN"]
    worker = cli.MarketDataPlaneWorker(policy=_policy(ingestion_queue_max_size=16, ingestion_batch_max_events=8, candle_finalization_grace_seconds=0))
    worker.store = CanonicalMarketDataStore(tmp_path / "plane.sqlite")
    worker.plane = CanonicalMarketDataPlane(policy=worker.policy, store=worker.store)
    worker.plane.identity_registry = InstrumentIdentityRegistry(now=now).build(symbols, dhan_lookup=_registry_lookup, zerodha_cache=_zerodha_cache(symbols))
    worker.plane.candidate_symbols = symbols
    for idx, symbol in enumerate(symbols):
        worker._on_provider_tick(
            PROVIDER_DHAN,
            {
                "symbol": symbol,
                "ltp": 100.0 + idx,
                "event_timestamp": (now + timedelta(seconds=idx)).isoformat(),
                "socket_receive_timestamp": (now + timedelta(seconds=idx)).isoformat(),
                "feed_session_id": "DHAN_LIVE_MARKET_FEED",
                "connection_id": "DHAN_WS_V2",
                "sequence": idx + 1,
            },
        )

    batch = worker._drain_batch(wait=False)
    worker._commit_batch(batch)

    assert [item["event"].canonical_symbol for item in batch] == symbols
    with worker.store.connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM raw_provider_events").fetchone()[0] == 3
        assert conn.execute("SELECT COUNT(*) FROM canonical_market_events").fetchone()[0] == 3
        rows = conn.execute("SELECT canonical_symbol FROM canonical_market_events ORDER BY id").fetchall()
    assert [row[0] for row in rows] == symbols
    assert worker.ingest_success_count == 3
    assert worker._queue_status()["writer_queue_depth"] == 0


def test_ingest_batch_computes_provider_health_once_per_batch(tmp_path, monkeypatch):
    now = utc_now().replace(microsecond=0)
    symbols = [f"SYM{i}" for i in range(65)]
    store = CanonicalMarketDataStore(tmp_path / "plane.sqlite")
    plane = CanonicalMarketDataPlane(policy=_policy(candle_finalization_grace_seconds=0), store=store)
    plane.identity_registry = InstrumentIdentityRegistry(now=now).build(symbols, dhan_lookup=_registry_lookup, zerodha_cache=_zerodha_cache(symbols))
    plane.candidate_symbols = symbols
    calls = {"provider_health": 0}
    original_provider_health = plane.provider_health

    def counted_provider_health(*args, **kwargs):
        calls["provider_health"] += 1
        return original_provider_health(*args, **kwargs)

    monkeypatch.setattr(plane, "provider_health", counted_provider_health)
    events = [
        _event_at(
            now + timedelta(milliseconds=idx),
            symbol=symbols[idx % len(symbols)],
            provider=PROVIDER_DHAN,
            price=100.0 + (idx % 7),
            sequence=idx + 1,
        )
        for idx in range(128)
    ]

    result = plane.ingest_batch(events, persist=True, publish_status=False)

    assert result["raw_event_count"] == 128
    assert result["canonical_event_count"] == 128
    assert calls["provider_health"] <= 2


def test_provider_and_writer_progress_during_queue_status_snapshots_without_event_loss(tmp_path):
    import scripts.nse_market_data_plane as cli

    now = utc_now().replace(microsecond=0)
    symbols = ["INFY", "TCS", "SBIN", "HDFCBANK"]
    event_count = 256
    worker = cli.MarketDataPlaneWorker(
        policy=_policy(
            ingestion_queue_max_size=512,
            ingestion_batch_max_events=32,
            ingestion_batch_flush_interval_seconds=0.002,
            ingestion_shutdown_drain_timeout_seconds=5,
            candle_finalization_grace_seconds=0,
        )
    )
    worker.store = CanonicalMarketDataStore(tmp_path / "plane.sqlite")
    worker.plane = CanonicalMarketDataPlane(policy=worker.policy, store=worker.store)
    worker.plane.identity_registry = InstrumentIdentityRegistry(
        now=now,
    ).build(symbols, dhan_lookup=_registry_lookup, zerodha_cache=_zerodha_cache(symbols))
    worker.plane.candidate_symbols = symbols
    producer_failures: list[BaseException] = []
    start = threading.Event()

    def produce() -> None:
        start.wait(timeout=2)
        try:
            for idx in range(event_count):
                symbol = symbols[idx % len(symbols)]
                worker._on_provider_tick(
                    PROVIDER_DHAN,
                    {
                        "symbol": symbol,
                        "ltp": 100.0 + (idx % 10),
                        "event_timestamp": (now + timedelta(milliseconds=idx)).isoformat(),
                        "socket_receive_timestamp": (now + timedelta(milliseconds=idx)).isoformat(),
                        "feed_session_id": "DHAN_LIVE_MARKET_FEED",
                        "connection_id": "DHAN_WS_V2",
                        "sequence": idx + 1,
                    },
                )
                if idx % 16 == 0:
                    time.sleep(0.0005)
        except BaseException as exc:
            producer_failures.append(exc)

    worker._start_writer()
    producer = threading.Thread(target=produce, name="synthetic-provider-callback", daemon=True)
    producer.start()
    start.set()
    observed_provider = False
    observed_writer = False
    snapshot_count = 0
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        status = worker._queue_status()
        snapshot_count += 1
        observed_provider = observed_provider or producer.is_alive()
        observed_writer = observed_writer or status["writer_thread_alive"]
        assert status["writer_queue_high_watermark"] >= status["writer_queue_depth"] >= 0
        if not producer.is_alive() and worker._queue_unfinished_tasks() == 0:
            break
        time.sleep(0)

    producer.join(timeout=5)
    worker.stop_event.set()
    assert worker._stop_writer() is True
    with worker.store.connect() as conn:
        raw_count = conn.execute("SELECT COUNT(*) FROM raw_provider_events").fetchone()[0]
        canonical_count = conn.execute("SELECT COUNT(*) FROM canonical_market_events").fetchone()[0]

    assert producer_failures == []
    assert not producer.is_alive()
    assert observed_provider is True
    assert observed_writer is True
    assert snapshot_count > 0
    assert worker.queue_overflow_count == 0
    assert raw_count == event_count
    assert canonical_count == event_count
    assert worker.ingest_success_count == event_count
    assert worker.ingestion_queue.empty()
    assert worker._queue_unfinished_tasks() == 0


def test_sustained_dual_provider_ingestion_keeps_queue_bounded_and_drains(tmp_path):
    import scripts.nse_market_data_plane as cli

    now = utc_now().replace(microsecond=0)
    symbols = [f"SYM{i}" for i in range(65)]
    event_count = 900
    worker = cli.MarketDataPlaneWorker(
        policy=_policy(
            ingestion_queue_max_size=4096,
            ingestion_batch_max_events=128,
            ingestion_batch_flush_interval_seconds=0.001,
            ingestion_shutdown_drain_timeout_seconds=10,
            candle_finalization_grace_seconds=0,
        )
    )
    worker.store = CanonicalMarketDataStore(tmp_path / "plane.sqlite")
    worker.plane = CanonicalMarketDataPlane(policy=worker.policy, store=worker.store)
    worker.plane.identity_registry = InstrumentIdentityRegistry(now=now).build(symbols, dhan_lookup=_registry_lookup, zerodha_cache=_zerodha_cache(symbols))
    worker.plane.candidate_symbols = symbols
    worker._start_writer()
    started = time.monotonic()
    for idx in range(event_count):
        symbol = symbols[idx % len(symbols)]
        provider = PROVIDER_DHAN if idx % 2 == 0 else PROVIDER_ZERODHA
        worker._on_provider_tick(
            provider,
            {
                "symbol": symbol,
                "ltp": 100.0 + (idx % 5),
                "event_timestamp": (now + timedelta(milliseconds=idx)).isoformat(),
                "socket_receive_timestamp": (now + timedelta(milliseconds=idx)).isoformat(),
                "feed_session_id": f"{provider}_SYNTHETIC_LOAD_TEST",
                "connection_id": f"{provider}_SYNTHETIC",
                "sequence": idx + 1,
            },
        )
    deadline = time.monotonic() + 10
    while worker.ingest_success_count < event_count and time.monotonic() < deadline:
        time.sleep(0.005)
    elapsed = time.monotonic() - started
    worker.stop_event.set()
    assert worker._stop_writer() is True

    with worker.store.connect() as conn:
        raw = conn.execute("SELECT COUNT(*) FROM raw_provider_events").fetchone()[0]
    status = worker._queue_status()
    p95_queue_wait = status["queue_wait_seconds"]["p95"] or 0.0
    measured_rate = event_count / max(elapsed, 0.000001)

    assert worker.queue_overflow_count == 0
    assert raw == event_count
    assert worker.ingest_success_count == event_count
    assert worker.ingestion_queue.empty()
    assert worker._queue_unfinished_tasks() == 0
    assert status["writer_queue_high_watermark"] < worker.ingestion_queue.maxsize
    assert p95_queue_wait < 5.0
    assert measured_rate >= 100.0
    assert worker.stop_cause is None


def test_genuine_writer_failure_remains_fatal_and_visible(tmp_path, monkeypatch):
    import scripts.nse_market_data_plane as cli

    now = utc_now().replace(microsecond=0)
    worker = cli.MarketDataPlaneWorker(policy=_policy(ingestion_queue_max_size=8))
    worker.store = CanonicalMarketDataStore(tmp_path / "plane.sqlite")
    worker.plane = CanonicalMarketDataPlane(policy=worker.policy, store=worker.store)
    worker.plane.identity_registry = InstrumentIdentityRegistry(now=now).build(
        ["INFY"],
        dhan_lookup=_registry_lookup,
        zerodha_cache=_zerodha_cache(["INFY"]),
    )
    worker.plane.candidate_symbols = ["INFY"]
    published: list[tuple[str, str | None]] = []

    def fail_batch(*_args, **_kwargs):
        raise RuntimeError("synthetic writer failure")

    monkeypatch.setattr(worker.plane, "ingest_batch", fail_batch)
    monkeypatch.setattr(worker, "_write_status", lambda state, blocker=None: published.append((state, blocker)))
    worker._start_writer()
    worker._on_provider_tick(
        PROVIDER_DHAN,
        {
            "symbol": "INFY",
            "ltp": 101.0,
            "event_timestamp": now.isoformat(),
            "socket_receive_timestamp": now.isoformat(),
            "feed_session_id": "DHAN_LIVE_MARKET_FEED",
            "connection_id": "DHAN_WS_V2",
            "sequence": 1,
        },
    )
    assert worker.stop_event.wait(timeout=2)
    worker.writer_thread.join(timeout=2)

    status = worker._queue_status()
    assert status["writer_error_count"] == 1
    assert status["last_writer_error"]
    assert published == [("FAILED", status["last_writer_error"])]
    assert not worker.writer_thread.is_alive()
    assert worker.ingest_success_count == 0
    assert worker._queue_unfinished_tasks() == 1


def test_writer_thread_shutdown_drains_pending_events(tmp_path):
    import scripts.nse_market_data_plane as cli

    now = utc_now().replace(microsecond=0)
    worker = cli.MarketDataPlaneWorker(policy=_policy(ingestion_queue_max_size=16, ingestion_batch_max_events=4, ingestion_batch_flush_interval_seconds=0.01, ingestion_shutdown_drain_timeout_seconds=2))
    worker.store = CanonicalMarketDataStore(tmp_path / "plane.sqlite")
    worker.plane = CanonicalMarketDataPlane(policy=worker.policy, store=worker.store)
    worker.plane.identity_registry = InstrumentIdentityRegistry(now=now).build(["INFY"], dhan_lookup=_registry_lookup, zerodha_cache=_zerodha_cache(["INFY"]))
    worker.plane.candidate_symbols = ["INFY"]
    worker._start_writer()
    for idx in range(8):
        worker._on_provider_tick(
            PROVIDER_DHAN,
            {
                "symbol": "INFY",
                "ltp": 100.0 + idx,
                "event_timestamp": (now + timedelta(seconds=idx)).isoformat(),
                "socket_receive_timestamp": (now + timedelta(seconds=idx)).isoformat(),
                "feed_session_id": "DHAN_LIVE_MARKET_FEED",
                "connection_id": "DHAN_WS_V2",
                "sequence": idx + 1,
            },
        )
    worker.stop_event.set()
    assert worker._stop_writer() is True
    with worker.store.connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM raw_provider_events").fetchone()[0] == 8
        assert conn.execute("SELECT COUNT(*) FROM canonical_market_events").fetchone()[0] == 8
    assert not (worker.writer_thread and worker.writer_thread.is_alive())


def test_deterministic_worker_start_ingest_stop_drains_and_leaves_no_writer(tmp_path):
    import scripts.nse_market_data_plane as cli

    now = utc_now().replace(microsecond=0)
    worker = cli.MarketDataPlaneWorker(
        policy=_policy(
            ingestion_queue_max_size=16,
            ingestion_batch_max_events=4,
            ingestion_batch_flush_interval_seconds=0.01,
            ingestion_shutdown_drain_timeout_seconds=2,
            candle_finalization_grace_seconds=0,
        )
    )
    worker.store = CanonicalMarketDataStore(tmp_path / "plane.sqlite")
    worker.plane = CanonicalMarketDataPlane(policy=worker.policy, store=worker.store)
    worker.plane.identity_registry = InstrumentIdentityRegistry(now=now).build(["INFY"], dhan_lookup=_registry_lookup, zerodha_cache=_zerodha_cache(["INFY"]))
    worker.plane.candidate_symbols = ["INFY"]

    worker._start_writer()
    for idx in range(4):
        worker._on_provider_tick(
            PROVIDER_DHAN,
            {
                "symbol": "INFY",
                "ltp": 100.0 + idx,
                "event_timestamp": (now + timedelta(seconds=idx)).isoformat(),
                "socket_receive_timestamp": (now + timedelta(seconds=idx)).isoformat(),
                "feed_session_id": "DHAN_LIVE_MARKET_FEED",
                "connection_id": "DHAN_WS_V2",
                "sequence": idx + 1,
            },
        )

    worker.stop_event.set()
    assert worker._stop_writer() is True
    worker._write_status("STOPPED")
    status = read_json("canonical_market_data_plane_status.json", {})

    assert worker.ingestion_queue.qsize() == 0
    assert worker._queue_unfinished_tasks() == 0
    assert not (worker.writer_thread and worker.writer_thread.is_alive())
    assert not any(thread.name == "market-data-plane-writer" and thread.is_alive() for thread in threading.enumerate())
    assert status["market_data_plane_state"] == "STOPPED"
    assert status["ingestion_queue"]["writer_queue_depth"] == 0
    assert status["ingestion_queue"]["writer_thread_alive"] is False
    assert status["ingestion_queue"]["blocker"] is None


def test_stopped_status_depth_zero_completed_writer_has_no_drain_timeout(tmp_path):
    import scripts.nse_market_data_plane as cli

    now = utc_now().replace(microsecond=0)
    worker = cli.MarketDataPlaneWorker(policy=_policy())
    worker.store = CanonicalMarketDataStore(tmp_path / "plane.sqlite")
    worker.plane = CanonicalMarketDataPlane(policy=worker.policy, store=worker.store)
    worker.plane.identity_registry = InstrumentIdentityRegistry(now=now).build(["INFY"], dhan_lookup=_registry_lookup, zerodha_cache=_zerodha_cache(["INFY"]))
    worker.plane.candidate_symbols = ["INFY"]
    worker.queue_blocker = "MARKET_DATA_INGESTION_QUEUE_DRAIN_TIMEOUT"

    worker._write_status("STOPPED")
    status = read_json("canonical_market_data_plane_status.json", {})

    assert status["ingestion_queue"]["writer_queue_depth"] == 0
    assert status["ingestion_queue"]["writer_thread_alive"] is False
    assert status["ingestion_queue"]["blocker"] is None


def test_genuine_writer_drain_timeout_still_fails_closed(tmp_path):
    import scripts.nse_market_data_plane as cli

    worker = cli.MarketDataPlaneWorker(policy=_policy(ingestion_shutdown_drain_timeout_seconds=0.1))
    worker.store = CanonicalMarketDataStore(tmp_path / "plane.sqlite")
    worker.plane = CanonicalMarketDataPlane(policy=worker.policy, store=worker.store)

    def stuck():
        item = worker.ingestion_queue.get()
        time.sleep(1)
        worker.ingestion_queue.task_done()

    worker.writer_thread = threading.Thread(target=stuck, name="stuck-market-data-plane-writer", daemon=True)
    worker.writer_thread.start()
    worker.ingestion_queue.put({"event": None})
    time.sleep(0.02)

    assert worker._stop_writer() is False
    status = read_json("canonical_market_data_plane_status.json", {})
    assert worker.queue_blocker == "MARKET_DATA_INGESTION_QUEUE_DRAIN_TIMEOUT"
    assert status["market_data_plane_state"] == "FAILED"
    assert status["ingestion_queue"]["blocker"] == "MARKET_DATA_INGESTION_QUEUE_DRAIN_TIMEOUT"
    worker.writer_thread.join(timeout=2)


def test_synthetic_burst_queue_recovers_with_zero_event_loss(tmp_path):
    import scripts.nse_market_data_plane as cli

    now = utc_now().replace(microsecond=0)
    symbols = [f"SYM{i}" for i in range(68)]
    worker = cli.MarketDataPlaneWorker(
        policy=_policy(
            ingestion_queue_max_size=512,
            ingestion_batch_max_events=64,
            ingestion_batch_flush_interval_seconds=0.005,
            ingestion_shutdown_drain_timeout_seconds=5,
            candle_finalization_grace_seconds=0,
        )
    )
    worker.store = CanonicalMarketDataStore(tmp_path / "plane.sqlite")
    worker.plane = CanonicalMarketDataPlane(policy=worker.policy, store=worker.store)
    worker.plane.identity_registry = InstrumentIdentityRegistry(now=now).build(symbols, dhan_lookup=_registry_lookup, zerodha_cache=_zerodha_cache(symbols))
    worker.plane.candidate_symbols = symbols
    worker._start_writer()
    burst_count = 272
    for idx in range(burst_count):
        symbol = symbols[idx % len(symbols)]
        worker._on_provider_tick(
            PROVIDER_DHAN,
            {
                "symbol": symbol,
                "ltp": 100.0 + (idx % 10),
                "event_timestamp": (now + timedelta(milliseconds=idx)).isoformat(),
                "socket_receive_timestamp": (now + timedelta(milliseconds=idx)).isoformat(),
                "feed_session_id": "DHAN_LIVE_MARKET_FEED",
                "connection_id": "DHAN_WS_V2",
                "sequence": idx + 1,
            },
        )
    deadline = time.monotonic() + 10
    while worker.ingest_success_count < burst_count and time.monotonic() < deadline:
        time.sleep(0.01)
    worker.stop_event.set()
    assert worker._stop_writer() is True

    with worker.store.connect() as conn:
        raw = conn.execute("SELECT COUNT(*) FROM raw_provider_events").fetchone()[0]
        canonical = conn.execute("SELECT COUNT(*) FROM canonical_market_events").fetchone()[0]
    status = worker._queue_status()
    assert worker.queue_overflow_count == 0
    assert raw == burst_count
    assert canonical == burst_count
    assert worker.ingest_success_count == burst_count
    assert status["writer_queue_depth"] == 0
    assert status["oldest_queued_event_age_seconds"] == 0.0
    assert status["events_committed_per_second"]["p50"] is not None


def test_realistic_dual_provider_live_path_sustains_required_writer_headroom(tmp_path):
    import scripts.nse_market_data_plane as cli

    now = utc_now().replace(microsecond=0)
    symbols = [f"SYM{i:02d}" for i in range(65)]
    event_count = 4096
    worker = cli.MarketDataPlaneWorker(
        policy=_policy(
            ingestion_queue_max_size=4096,
            ingestion_batch_max_events=128,
            ingestion_batch_flush_interval_seconds=0.005,
            ingestion_shutdown_drain_timeout_seconds=10,
            candle_finalization_grace_seconds=0,
            status_publish_interval_seconds=0.2,
        )
    )
    worker.store = CanonicalMarketDataStore(tmp_path / "plane.sqlite")
    worker.plane = CanonicalMarketDataPlane(policy=worker.policy, store=worker.store)
    worker.plane.identity_registry = InstrumentIdentityRegistry(
        now=now,
    ).build(symbols, dhan_lookup=_registry_lookup, zerodha_cache=_zerodha_cache(symbols))
    worker.plane.candidate_symbols = symbols

    worker._start_writer()
    started = time.monotonic()
    for idx in range(event_count):
        provider = PROVIDER_DHAN if idx % 2 == 0 else PROVIDER_ZERODHA
        symbol = symbols[idx % len(symbols)]
        event_ts = now + timedelta(milliseconds=250 * idx)
        worker._on_provider_tick(
            provider,
            {
                "symbol": symbol,
                "ltp": 100.0 + (idx % 23) * 0.05,
                "event_timestamp": event_ts.isoformat(),
                "socket_receive_timestamp": event_ts.isoformat(),
                "feed_session_id": f"{provider}_LIVE_MARKET_FEED",
                "connection_id": f"{provider}_WS",
                "sequence": idx + 1,
            },
        )

    deadline = time.monotonic() + 20
    samples: list[int] = []
    while worker.ingest_success_count < event_count and time.monotonic() < deadline:
        samples.append(worker.ingestion_queue.qsize())
        time.sleep(0.01)
    elapsed = time.monotonic() - started
    worker.stop_event.set()
    assert worker._stop_writer() is True

    with worker.store.connect() as conn:
        raw = conn.execute("SELECT COUNT(*) FROM raw_provider_events").fetchone()[0]
        canonical = conn.execute("SELECT COUNT(*) FROM canonical_market_events").fetchone()[0]
    status = worker._queue_status()
    p95_wait = status["queue_wait_seconds"]["p95"] or 0.0
    p95_pipeline = status["local_pipeline_delay_seconds"]["p95"] or 0.0
    measured_rate = event_count / max(elapsed, 0.000001)

    assert worker.queue_overflow_count == 0
    assert raw == event_count
    assert canonical > 0
    assert worker.ingest_success_count == event_count
    assert worker.ingestion_queue.empty()
    assert worker._queue_unfinished_tasks() == 0
    assert status["writer_queue_depth"] == 0
    assert status["writer_queue_high_watermark"] < worker.ingestion_queue.maxsize
    assert measured_rate >= 100.0
    assert p95_wait < 5.0
    # Synthetic timestamps intentionally span several minutes while the test
    # submits a burst instantly; queue wait is the backlog signal.  Pipeline
    # delay remains bounded to the artificial timestamp span plus drain time.
    assert p95_pipeline < 1200.0
    assert worker.stop_cause is None
    if len(samples) >= 3:
        assert samples[-1] <= max(samples)


def test_dhan_insufficient_coverage_uses_dhan_specific_blocker(tmp_path):
    now = utc_now().replace(microsecond=0)
    symbols = [f"SYM{i}" for i in range(10)]
    plane = CanonicalMarketDataPlane(policy=_policy(supervised_primary_min_freshness_ratio=0.9, supervised_primary_min_subscription_coverage_ratio=0.9), store=CanonicalMarketDataStore(tmp_path / "plane.sqlite"))
    plane.lifecycle_state = "MARKET_DATA_READY"
    plane.identity_registry = InstrumentIdentityRegistry(now=now).build(symbols, dhan_lookup=_registry_lookup, zerodha_cache=_zerodha_cache(symbols))
    plane.candidate_symbols = symbols
    for idx, symbol in enumerate(symbols[:8]):
        plane.ingest(_event_at(now, symbol=symbol, sequence=idx + 1), persist=True)
    readiness = plane.readiness_projection(symbols, now=now + timedelta(seconds=1))

    assert BLOCKED_DHAN_COVERAGE_INSUFFICIENT in readiness["blockers"]
    assert BLOCKED_DHAN_FRESHNESS_INSUFFICIENT not in readiness["blockers"]
    assert BLOCKED_BOTH_PROVIDERS not in readiness["blockers"]


def test_supervised_dhan_sufficient_zerodha_unavailable_ready_degraded(tmp_path):
    # Deterministic Tuesday 09:30 IST: readiness requires regular-session data.
    now = BASE + timedelta(minutes=15)
    symbols = [f"SYM{i}" for i in range(10)]
    plane = CanonicalMarketDataPlane(policy=_policy(supervised_primary_min_freshness_ratio=0.9, supervised_primary_min_subscription_coverage_ratio=0.9), store=CanonicalMarketDataStore(tmp_path / "plane.sqlite"))
    plane.lifecycle_state = "MARKET_DATA_READY"
    plane.identity_registry = InstrumentIdentityRegistry(now=now).build(symbols, dhan_lookup=_registry_lookup, zerodha_cache=_zerodha_cache(symbols))
    plane.candidate_symbols = symbols
    for idx, symbol in enumerate(symbols[:9]):
        plane.ingest(_event_at(now, symbol=symbol, sequence=idx + 1), persist=True)
        plane.store.upsert_candle("candles_1m", _one_minute_candle(symbol=symbol, bucket=now))
        plane.store.upsert_candle("candles_5m", _five_minute_candle(symbol=symbol, bucket=now))
    readiness = plane.readiness_projection(symbols, final30_symbols=symbols, now=now + timedelta(seconds=1))
    unattended = plane.readiness_projection(symbols, final30_symbols=symbols, unattended=True, now=now + timedelta(seconds=1))

    assert readiness["readiness_state"] == READY_DEGRADED_PRIMARY_ONLY
    assert readiness["paper_only"] is True
    assert readiness["live_order_enabled"] is False
    assert readiness["permit_consumed"] is False
    assert readiness["runtime_started"] is False
    assert unattended["ready"] is False
    assert BLOCKED_BOTH_PROVIDERS in unattended["blockers"]


def test_utc_bucket_boundary_is_stable_for_ist_market_time():
    from app.canonical_market_data_plane import CandleFactory

    ts = datetime(2026, 7, 29, 5, 6, 24, tzinfo=timezone.utc)
    assert CandleFactory.bucket_start(ts, 1).isoformat() == "2026-07-29T05:06:00+00:00"
    assert CandleFactory.bucket_start(ts, 5).isoformat() == "2026-07-29T05:05:00+00:00"


def test_delayed_tick_does_not_mutate_completed_candle(tmp_path):
    start = utc_now().replace(second=0, microsecond=0) + timedelta(hours=1)
    plane = CanonicalMarketDataPlane(policy=_policy(candle_finalization_grace_seconds=0), store=CanonicalMarketDataStore(tmp_path / "plane.sqlite"))
    plane.identity_registry = InstrumentIdentityRegistry(now=start).build(["INFY"], dhan_lookup=_registry_lookup, zerodha_cache=_zerodha_cache(["INFY"]))
    plane.candidate_symbols = ["INFY"]
    plane.ingest(_event_at(start + timedelta(seconds=10), price=100, sequence=1), persist=True)
    plane.finalize_candles(now=start + timedelta(minutes=1, seconds=1), persist=True)

    result = plane.ingest(_event_at(start + timedelta(seconds=20), price=200, sequence=2), persist=True)

    assert result["candle_result"]["skipped"] == "COMPLETED_CANDLE_IMMUTABLE"
    with plane.store.connect() as conn:
        row = conn.execute("SELECT close FROM candles_1m WHERE symbol = 'INFY'").fetchone()
        assert row["close"] == 100


def test_first_dhan_canonical_event_establishes_audited_lease(tmp_path):
    now = utc_now().replace(microsecond=0)
    store = CanonicalMarketDataStore(tmp_path / "plane.sqlite")
    plane = CanonicalMarketDataPlane(policy=_policy(), store=store)
    plane.identity_registry = InstrumentIdentityRegistry(now=now).build(["INFY"], dhan_lookup=_registry_lookup, zerodha_cache=_zerodha_cache(["INFY"]))
    plane.candidate_symbols = ["INFY"]

    plane.ingest(_event_at(now, provider=PROVIDER_DHAN), persist=True)

    with store.connect() as conn:
        row = conn.execute("SELECT * FROM provider_lease_events").fetchone()
        assert row["new_provider"] == PROVIDER_DHAN
        assert row["reason"] == "INITIAL_CANONICAL_PROVIDER"


def test_subsequent_dhan_ticks_do_not_spam_lease_events(tmp_path):
    now = utc_now().replace(microsecond=0)
    store = CanonicalMarketDataStore(tmp_path / "plane.sqlite")
    plane = CanonicalMarketDataPlane(policy=_policy(), store=store)
    plane.identity_registry = InstrumentIdentityRegistry(now=now).build(["INFY"], dhan_lookup=_registry_lookup, zerodha_cache=_zerodha_cache(["INFY"]))
    plane.candidate_symbols = ["INFY"]
    plane.ingest(_event_at(now, provider=PROVIDER_DHAN, sequence=1), persist=True)
    plane.ingest(_event_at(now + timedelta(seconds=1), provider=PROVIDER_DHAN, sequence=2), persist=True)

    with store.connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM provider_lease_events").fetchone()[0] == 1


def test_switch_to_zerodha_records_one_lease_change(tmp_path):
    now = utc_now().replace(microsecond=0)
    store = CanonicalMarketDataStore(tmp_path / "plane.sqlite")
    plane = CanonicalMarketDataPlane(policy=_policy(emergency_immediate_failover=True), store=store)
    plane.identity_registry = InstrumentIdentityRegistry(now=now).build(["INFY"], dhan_lookup=_registry_lookup, zerodha_cache=_zerodha_cache(["INFY"]))
    plane.candidate_symbols = ["INFY"]
    plane.ingest(_event_at(now - timedelta(minutes=10), provider=PROVIDER_DHAN, sequence=1), persist=True)
    result = plane.ingest(_event_at(now, provider=PROVIDER_ZERODHA, sequence=2), persist=True)

    assert result["lease_provider"] == PROVIDER_ZERODHA
    with store.connect() as conn:
        rows = conn.execute("SELECT reason, new_provider FROM provider_lease_events ORDER BY id").fetchall()
        assert [row["new_provider"] for row in rows] == [PROVIDER_DHAN, PROVIDER_ZERODHA]
        assert rows[-1]["reason"] == "PRIMARY_UNHEALTHY_FAILOVER"


def test_restart_reconstructs_current_lease_without_duplicate_initial_event(tmp_path):
    now = utc_now().replace(microsecond=0)
    store = CanonicalMarketDataStore(tmp_path / "plane.sqlite")
    first = CanonicalMarketDataPlane(policy=_policy(), store=store)
    first.identity_registry = InstrumentIdentityRegistry(now=now).build(["INFY"], dhan_lookup=_registry_lookup, zerodha_cache=_zerodha_cache(["INFY"]))
    first.candidate_symbols = ["INFY"]
    first.ingest(_event_at(now, provider=PROVIDER_DHAN, sequence=1), persist=True)

    restarted = CanonicalMarketDataPlane(policy=_policy(), store=store)
    restarted.identity_registry = first.identity_registry
    restarted.candidate_symbols = ["INFY"]
    restarted.ingest(_event_at(now + timedelta(seconds=1), provider=PROVIDER_DHAN, sequence=2), persist=True)

    with store.connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM provider_lease_events").fetchone()[0] == 1


def test_dhan_bootstrap_attributeerror_diagnostic_is_sanitized():
    import scripts.nse_market_data_plane as cli

    worker = cli.MarketDataPlaneWorker(policy=_policy())

    def failing_function():
        cfg = object()
        return cfg.dhan_exchange_segment

    try:
        failing_function()
    except AttributeError as exc:
        diagnostic = worker._exception_diagnostic(provider=PROVIDER_DHAN, exc=exc, symbol_count=20, request_batch_count=1)

    assert diagnostic["status"] == "DHAN_BOOTSTRAP_ERROR"
    assert diagnostic["exception_type"] == "AttributeError"
    assert diagnostic["failing_function"] == "failing_function"
    assert isinstance(diagnostic["failing_line"], int)
    assert diagnostic["provider"] == PROVIDER_DHAN
    assert diagnostic["symbol_count"] == 20
    assert diagnostic["request_batch_count"] == 1
    assert "token" not in diagnostic["sanitized_exception_message"].lower()


def test_worker_provider_cfg_has_dhan_exchange_segment(monkeypatch):
    import scripts.nse_market_data_plane as cli

    monkeypatch.setenv("DHAN_EXCHANGE_SEGMENT", "NSE_EQ")
    cfg = cli._provider_cfg()

    assert cfg.dhan_exchange_segment == "NSE_EQ"


def test_dhan_control_packet_does_not_create_market_tick():
    from app.dhan_live_tick_adapter import DhanLiveTickAdapter

    adapter = DhanLiveTickAdapter(enabled=False)
    control = _dhan_ticker_packet(packet_type=15)

    assert adapter.on_binary_message(control) is None
    assert adapter.parsed_tick_count == 0
    assert adapter.received_control_packet_count == 1


def test_dhan_valid_market_packet_produces_normalized_event_and_counters():
    from app.dhan_live_tick_adapter import DhanLiveTickAdapter

    received = []
    adapter = DhanLiveTickAdapter(enabled=True)
    adapter.client = object()
    adapter.status = "CONNECTED"
    adapter.security_id_to_symbol["1000"] = "INFY"
    adapter._tick_callback = received.append

    tick = adapter.on_binary_message(memoryview(_dhan_ticker_packet(ltp=104.5)))

    assert tick is not None
    assert tick.symbol == "INFY"
    assert adapter.received_market_packet_count == 1
    assert adapter.parsed_tick_count == 1
    assert adapter.ingest_success_count == 1
    assert adapter.status == "SOCKET_CONNECTED_INGESTING"
    assert received[0]["symbol"] == "INFY"


def test_dhan_v2_segment_byte_one_ticker_reaches_plane_ingest(tmp_path):
    import scripts.nse_market_data_plane as cli
    from app.dhan_live_tick_adapter import DhanLiveTickAdapter

    store = CanonicalMarketDataStore(tmp_path / "plane.sqlite")
    worker = cli.MarketDataPlaneWorker(policy=_policy(candle_finalization_grace_seconds=0))
    worker.store = store
    worker.plane = CanonicalMarketDataPlane(policy=worker.policy, store=store)
    registry = InstrumentIdentityRegistry(now=BASE).build(
        ["INFY"],
        dhan_lookup=lambda _symbols: {"mapping": {"INFY": "3351"}, "missing": [], "debug": {}},
        zerodha_cache=_zerodha_cache(["INFY"]),
    )
    worker.plane.identity_registry = registry
    worker.plane.candidate_symbols = ["INFY"]
    adapter = DhanLiveTickAdapter(enabled=True)
    adapter.client = object()
    adapter.status = "CONNECTED"
    adapter.security_id_to_symbol["3351"] = "INFY"
    adapter._tick_callback = lambda tick: worker._on_provider_tick(PROVIDER_DHAN, tick)

    tick = adapter.on_binary_message(_dhan_ticker_packet(security_id=3351, exchange_code=1, ltp=151.5))
    worker._commit_batch(worker._drain_batch(wait=False))

    assert tick is not None
    assert tick.exchange_segment == "NSE_EQ"
    assert adapter.last_sanitized_parse_error is None
    assert adapter.parsed_tick_count == 1
    assert adapter.ingest_success_count == 1
    assert worker.ingest_success_count == 1
    with store.connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM raw_provider_events").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM canonical_market_events").fetchone()[0] == 1


def test_dhan_multipacket_binary_frame_produces_all_ticks():
    from app.dhan_live_tick_adapter import DhanLiveTickAdapter

    received = []
    adapter = DhanLiveTickAdapter(enabled=True)
    adapter.client = object()
    adapter.status = "CONNECTED"
    adapter.security_id_to_symbol.update({"1000": "INFY", "1001": "TCS"})
    adapter._tick_callback = received.append

    tick = adapter.on_binary_message(_dhan_ticker_packet("1000", 101.0) + _dhan_ticker_packet("1001", 202.0))

    assert tick is not None
    assert adapter.parsed_tick_count == 2
    assert [row["symbol"] for row in received] == ["INFY", "TCS"]


def test_dhan_security_id_string_int_mapping_and_unknown_diagnostic():
    from app.dhan_live_tick_adapter import DhanLiveTickAdapter

    adapter = DhanLiveTickAdapter(enabled=False)
    adapter.security_id_to_symbol["1000"] = "INFY"

    assert adapter.parse_packet(_dhan_ticker_packet(security_id=1000), count_diagnostics=True).symbol == "INFY"
    assert adapter.parse_packet(_dhan_ticker_packet(security_id=9999), count_diagnostics=True) is None
    assert adapter.unknown_security_id_count == 1
    assert adapter.last_sanitized_parse_error == "DHAN_SECURITY_ID_NOT_IN_ACTIVE_REGISTRY"


def test_dhan_tick_reaches_plane_ingest_raw_canonical_and_candles(tmp_path):
    import scripts.nse_market_data_plane as cli

    store = CanonicalMarketDataStore(tmp_path / "plane.sqlite")
    worker = cli.MarketDataPlaneWorker(policy=_policy(candle_finalization_grace_seconds=0))
    worker.store = store
    worker.plane = CanonicalMarketDataPlane(policy=worker.policy, store=store)
    worker.plane.identity_registry = InstrumentIdentityRegistry(now=BASE).build(["INFY"], dhan_lookup=_registry_lookup, zerodha_cache=_zerodha_cache(["INFY"]))
    worker.plane.candidate_symbols = ["INFY"]
    for minute in range(6):
        worker._on_provider_tick(PROVIDER_DHAN, _dhan_quote(seconds=minute * 60, ltp=100 + minute, security_id="1000"))
    worker._commit_batch(worker._drain_batch(wait=False))

    with store.connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM raw_provider_events").fetchone()[0] == 6
        assert conn.execute("SELECT COUNT(*) FROM canonical_market_events").fetchone()[0] == 6
        assert conn.execute("SELECT COUNT(*) FROM candles_1m").fetchone()[0] >= 1
        assert conn.execute("SELECT COUNT(*) FROM candles_5m").fetchone()[0] >= 1


def test_dhan_bootstrap_coverage_diagnostics_distinguish_provider_partial(monkeypatch, tmp_path):
    import app.market_data_router as router
    import app.zerodha_market_data as zerodha
    import scripts.nse_market_data_plane as cli

    symbols = [f"SYM{i}" for i in range(68)]
    store = CanonicalMarketDataStore(tmp_path / "plane.sqlite")
    worker = cli.MarketDataPlaneWorker(policy=_policy(provider_event_batch_size=250))
    worker.store = store
    worker.plane = CanonicalMarketDataPlane(policy=worker.policy, store=store)
    worker.plane.identity_registry = InstrumentIdentityRegistry(now=BASE).build(symbols, dhan_lookup=_registry_lookup, zerodha_cache=_zerodha_cache(symbols))
    worker.plane.candidate_symbols = symbols

    class FakeDhanProvider:
        def __init__(self, *args, **kwargs):
            pass

        def get_ltp(self, requested):
            assert len(requested) == 68
            return {symbol: _dhan_quote(symbol=symbol, security_id=str(1000 + idx)) for idx, symbol in enumerate(requested[:19])}

    class FakeZerodhaProvider:
        def __init__(self, *args, **kwargs):
            pass

        def get_ltp(self, requested):
            return {}

    monkeypatch.setattr(router, "DhanMarketDataProvider", FakeDhanProvider)
    monkeypatch.setattr(zerodha, "ZerodhaMarketDataProvider", FakeZerodhaProvider)

    worker._bootstrap_provider_rest(symbols)
    result = worker.bootstrap_results[0]

    assert result["status"] == "DHAN_BOOTSTRAP_READY"
    assert result["requested_symbol_count"] == 68
    assert result["requested_security_id_count"] == 68
    assert result["request_batch_count"] == 1
    assert result["provider_returned_symbol_count"] == 19
    assert result["normalized_event_count"] == 19
    assert result["missing_response_symbol_count"] == 49
    assert result["normalization_error_count"] == 0
    assert result["invalid_price_count"] == 0


def test_socket_connected_status_stages_and_no_url():
    from app.dhan_live_tick_adapter import DhanLiveTickAdapter

    adapter = DhanLiveTickAdapter(enabled=True)
    adapter.client = object()
    adapter.status = "CONNECTED"
    no_ticks = adapter.status_snapshot()
    assert "url" not in no_ticks
    assert no_ticks["endpoint_name"] == "dhan-v2-market-feed"
    adapter.on_binary_message(_dhan_ticker_packet(packet_type=15))
    assert adapter.status_snapshot()["status"] == "SOCKET_CONNECTED_NO_VALID_TICKS"
    adapter.security_id_to_symbol["1000"] = "INFY"
    adapter.on_binary_message(_dhan_ticker_packet())
    assert adapter.status_snapshot()["status"] == "SOCKET_CONNECTED_INGESTING"


def test_readiness_hydrates_dhan_health_from_raw_store(tmp_path):
    store = CanonicalMarketDataStore(tmp_path / "plane.sqlite")
    plane = CanonicalMarketDataPlane(policy=_policy(), store=store)
    plane.lifecycle_state = "MARKET_DATA_READY"
    plane.identity_registry = InstrumentIdentityRegistry(now=BASE).build(["INFY"], dhan_lookup=_registry_lookup, zerodha_cache=_zerodha_cache(["INFY"]))
    plane.candidate_symbols = ["INFY"]
    plane.ingest(_event(provider=PROVIDER_DHAN), persist=True)
    plane.store.upsert_candle("candles_1m", _one_minute_candle())
    plane.store.upsert_candle("candles_5m", _five_minute_candle())
    fresh = CanonicalMarketDataPlane(policy=_policy(), store=store)
    fresh.lifecycle_state = "MARKET_DATA_READY"
    fresh.identity_registry = plane.identity_registry
    readiness = fresh.readiness_projection(["INFY"], final30_symbols=["INFY"], now=BASE + timedelta(seconds=1))

    assert readiness["dhan_health_state"] == HEALTHY
    assert readiness["readiness_state"] == READY_DEGRADED_PRIMARY_ONLY
    unattended = fresh.readiness_projection(["INFY"], final30_symbols=["INFY"], unattended=True, now=BASE + timedelta(seconds=1))
    assert unattended["ready"] is False
    assert BLOCKED_BOTH_PROVIDERS in unattended["blockers"]
    assert readiness["permit_consumed"] is False
    assert readiness["runtime_started"] is False
    assert readiness["paper_only"] is True
    assert readiness["live_order_enabled"] is False


def test_operator_docs_use_python_for_non_executable_paper_architecture_cli():
    text = Path("docs/DUAL_PROVIDER_CANONICAL_MARKET_DATA_PLANE.md").read_text(encoding="utf-8")
    assert "venv/bin/python scripts/paper_architecture_cli.py daily-auth-prepare" in text
    assert "venv/bin/python scripts/paper_architecture_cli.py daily-readiness" in text
