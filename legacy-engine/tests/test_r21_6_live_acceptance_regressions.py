
from types import SimpleNamespace

from app import runtime_integration_control_plane as ric


def _graph(provider_state="PROVIDER_DATA_STALE", ready=24):
    return SimpleNamespace(
        provider=SimpleNamespace(
            provider_readiness_state=provider_state,
            provider_status="STALE_CACHE",
            ltp_count=ready,
            ltp_missing_count=max(0, 30 - ready),
            candle_count=30,
            candle_missing_count=0,
            candle_stale_count=0,
            cooldown_active=False,
            cooldown_until=None,
            market_data_router={},
            provider_intelligence_summary={},
        ),
        final30=SimpleNamespace(
            lock_status="LOCKED",
            count=30,
            trade_data_status="FINAL30_TRADE_DATA_READY",
            trade_data_ready_count=ready,
            min_trade_ready_final30=20,
            blocker=None,
        ),
    )


def test_provider_stale_is_advisory_when_canonical_final30_threshold_ready():
    graph = _graph(
        provider_state="PROVIDER_DATA_STALE",
        ready=24,
    )

    comp = ric.component_from_provider_contract(graph)

    assert comp.allowed is True
    assert comp.status == ric.READY
    assert comp.blocker_code is None
    assert (
        "PROVIDER_PARTIAL_READY_FINAL30_THRESHOLD_SATISFIED"
        in comp.warnings
    )


def test_provider_stale_still_blocks_when_final30_below_threshold():
    graph = _graph(
        provider_state="PROVIDER_DATA_STALE",
        ready=19,
    )

    # Canonical trade status must not claim ready below threshold.
    graph.final30.trade_data_status = "FINAL30_DATA_PARTIAL"

    comp = ric.component_from_provider_contract(graph)

    assert comp.allowed is False
    assert comp.status == ric.PARTIAL
    assert comp.blocker_code == "PROVIDER_NOT_READY"


def test_auth_failure_never_overridden_by_final30_threshold():
    graph = _graph(
        provider_state="PROVIDER_AUTH_FAILED",
        ready=30,
    )

    comp = ric.component_from_provider_contract(graph)

    assert comp.allowed is False
    assert comp.status == ric.BLOCKED
    assert comp.blocker_code == "DHAN_AUTH_FAILED"


def test_hard_provider_failure_never_overridden_by_final30_threshold():
    graph = _graph(
        provider_state="PROVIDER_FAILED",
        ready=30,
    )

    comp = ric.component_from_provider_contract(graph)

    assert comp.allowed is False
    assert comp.status == ric.BLOCKED
    assert comp.blocker_code == "PROVIDER_FAILED"


def test_canonical_final30_authority_requires_exact_30():
    graph = _graph(
        provider_state="PROVIDER_DATA_STALE",
        ready=24,
    )
    graph.final30.count = 29

    assert ric._canonical_final30_authoritative_ready(graph) is False


def test_canonical_final30_authority_requires_threshold():
    graph = _graph(
        provider_state="PROVIDER_DATA_STALE",
        ready=19,
    )
    graph.final30.trade_data_status = "FINAL30_DATA_PARTIAL"

    assert ric._canonical_final30_authoritative_ready(graph) is False
