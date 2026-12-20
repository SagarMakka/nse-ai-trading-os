"""Provider recovery must mean continuously healthy, per instrument."""
from datetime import datetime, timedelta, timezone

from app.canonical_market_data_plane import MarketDataPlanePolicy, ProviderLeaseArbitrator


def health(primary):
    return {'DHAN': {'health_state': primary}, 'ZERODHA': {'health_state': 'HEALTHY'}}


def test_interrupted_primary_recovery_does_not_accumulate_healthy_time():
    arb = ProviderLeaseArbitrator()
    now = datetime(2026, 9, 29, 4, tzinfo=timezone.utc)
    assert arb.decide('INFY', health('UNHEALTHY'), now=now)[0].provider == 'ZERODHA'
    arb.decide('INFY', health('HEALTHY'), now=now + timedelta(seconds=10))
    arb.decide('INFY', health('UNHEALTHY'), now=now + timedelta(seconds=20))
    assert arb.decide('INFY', health('HEALTHY'), now=now + timedelta(seconds=41))[0].provider == 'ZERODHA'
    assert arb.decide('INFY', health('HEALTHY'), now=now + timedelta(seconds=72))[0].provider == 'DHAN'


def test_one_instrument_cannot_lend_recovery_time_to_another():
    arb = ProviderLeaseArbitrator()
    now = datetime(2026, 9, 29, 4, tzinfo=timezone.utc)
    for symbol in ('INFY', 'TCS'):
        arb.decide(symbol, health('UNHEALTHY'), now=now)
    arb.decide('INFY', health('HEALTHY'), now=now + timedelta(seconds=10))
    assert arb.decide('TCS', health('HEALTHY'), now=now + timedelta(seconds=41))[0].provider == 'ZERODHA'


def test_interrupted_primary_failure_requires_new_observation_window():
    arb = ProviderLeaseArbitrator(MarketDataPlanePolicy(emergency_immediate_failover=False))
    now = datetime(2026, 9, 29, 4, tzinfo=timezone.utc)
    arb.decide('INFY', health('UNHEALTHY'), now=now)
    arb.decide('INFY', health('HEALTHY'), now=now + timedelta(seconds=5))
    assert arb.decide('INFY', health('UNHEALTHY'), now=now + timedelta(seconds=11))[0].provider == 'DHAN'
    assert arb.decide('INFY', health('UNHEALTHY'), now=now + timedelta(seconds=22))[0].provider == 'ZERODHA'
