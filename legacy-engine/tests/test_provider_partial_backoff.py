from types import SimpleNamespace
from app.provider_backoff import BoundedBackoff


def _snapshot(monkeypatch, fresh):
    import app.provider_readiness as readiness
    payload = {"provider_status": "OK", "provider_readiness_state": "CORE_DATA_READY", "market_open": True, "market_phase": "MARKET_OPEN", "final30_count": 30, "fresh_ltp_count": fresh, "fresh_candle_count": 30 if fresh else 0, "missing_ltp_count": 30 - fresh}
    monkeypatch.setattr(readiness, "provider_readiness_state", lambda cfg, symbols=None: payload)
    return readiness.provider_snapshot(SimpleNamespace())


def test_partial_response_is_not_ok(monkeypatch):
    out = _snapshot(monkeypatch, 5)
    assert out["provider_readiness_state"] == "PROVIDER_PARTIAL_READY"
    assert not out["tradable"]
    assert (out["requested_count"], out["received_count"], out["missing_count"]) == (30, 5, 25)


def test_zero_response_failed_during_market_open(monkeypatch):
    assert _snapshot(monkeypatch, 0)["provider_readiness_state"] == "PROVIDER_FAILED"


def test_backoff_increases_caps_resets_and_escalates():
    backoff = BoundedBackoff(base_seconds=10, max_seconds=25, max_attempts=3, jitter=lambda: 0.5)
    assert backoff.failure()["delay_seconds"] == 10
    assert backoff.failure()["delay_seconds"] == 20
    last = backoff.failure()
    assert last["delay_seconds"] == 25 and last["escalated"]
    backoff.fresh_success()
    assert backoff.attempts == 0
