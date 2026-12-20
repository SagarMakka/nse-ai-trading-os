from __future__ import annotations

from types import SimpleNamespace


def _snapshot(monkeypatch, payload, symbols=None):
    import app.provider_readiness as pr

    monkeypatch.setattr(pr, "provider_readiness_state", lambda cfg, symbols=None: payload)
    return pr.provider_snapshot(SimpleNamespace(), symbols=symbols)


def test_provider_cache_fallback_is_not_tradable(monkeypatch):
    import app.provider_readiness as pr

    monkeypatch.setattr(
        pr,
        "provider_readiness_state",
        lambda cfg, symbols=None: {
            "provider_readiness_state": "CACHE_FALLBACK",
            "fresh_ltp_count": 0,
            "missing_ltp_count": 10,
            "stale_ltp_count": 10,
        },
    )

    out = pr.provider_snapshot(SimpleNamespace())

    assert out["provider_readiness_state"] == "PROVIDER_CACHE_ONLY"
    assert out["tradable"] is False
    assert out["cache_is_tradable"] is False


def test_provider_rate_limit_reports_retry(monkeypatch):
    import app.provider_readiness as pr

    monkeypatch.setattr(
        pr,
        "provider_readiness_state",
        lambda cfg, symbols=None: {
            "provider_readiness_state": "RATE_LIMITED",
            "next_retry_time": "2026-06-05T09:20:00+05:30",
        },
    )

    out = pr.provider_snapshot(SimpleNamespace())

    assert out["provider_readiness_state"] == "PROVIDER_RATE_LIMITED"
    assert out["next_retry_time"] == "2026-06-05T09:20:00+05:30"


def test_empty_provider_state_is_not_core_ready(monkeypatch):
    out = _snapshot(monkeypatch, {})
    assert out["provider_readiness_state"] == "PROVIDER_NOT_READY"
    assert out["tradable"] is False


def test_missing_provider_state_is_not_core_ready(monkeypatch):
    out = _snapshot(monkeypatch, {"provider_status": "OK", "fresh_ltp_count": 30, "fresh_candle_count": 30})
    assert out["provider_readiness_state"] == "PROVIDER_NOT_READY"
    assert out["tradable"] is False


def test_auth_failed_remains_blocker(monkeypatch):
    out = _snapshot(monkeypatch, {"provider_status": "AUTH_FAILED", "provider_readiness_state": "AUTH_FAILED"})
    assert out["provider_readiness_state"] == "PROVIDER_AUTH_FAILED"
    assert out["tradable"] is False


def test_cooldown_is_retry_not_green(monkeypatch):
    out = _snapshot(monkeypatch, {"provider_status": "OK", "provider_readiness_state": "CORE_DATA_READY", "cooldown_active": True, "final30_count": 30, "fresh_ltp_count": 30, "fresh_candle_count": 30})
    assert out["provider_readiness_state"] == "PROVIDER_RATE_LIMITED"
    assert out["tradable"] is False


def test_post_market_outside_session_is_not_auth_failure(monkeypatch):
    for status in ("POST_MARKET", "OUTSIDE_SESSION"):
        out = _snapshot(monkeypatch, {"provider_status": status, "provider_readiness_state": status})
        assert out["provider_readiness_state"] == "PROVIDER_NOT_READY"
        assert out["provider_readiness_state"] != "PROVIDER_AUTH_FAILED"


def test_pre_market_is_warming_not_auth_failure(monkeypatch):
    out = _snapshot(monkeypatch, {"provider_status": "PRE_MARKET", "provider_readiness_state": "PRE_MARKET"})
    assert out["provider_readiness_state"] == "PROVIDER_WARMING_UP"


def test_ltp_only_is_not_trading_ready_during_market_open(monkeypatch):
    out = _snapshot(monkeypatch, {"provider_status": "OK", "provider_readiness_state": "CORE_DATA_READY", "market_open": True, "final30_count": 30, "fresh_ltp_count": 30, "fresh_candle_count": 0})
    assert out["provider_readiness_state"] == "PROVIDER_PARTIAL_READY"
    assert out["tradable"] is False
    assert out["final30_candle_coverage_state"] == "FINAL30_DATA_PARTIAL"


def test_full_core_counts_become_ready(monkeypatch):
    out = _snapshot(monkeypatch, {"provider_status": "OK", "provider_readiness_state": "CORE_DATA_READY", "market_open": True, "final30_count": 30, "fresh_ltp_count": 30, "fresh_candle_count": 30, "missing_ltp_count": 0, "missing_candle_count": 0})
    assert out["provider_readiness_state"] == "CORE_DATA_READY"
    assert out["tradable"] is True


def test_missing_candles_block_market_open_ready(monkeypatch):
    out = _snapshot(monkeypatch, {"provider_status": "OK", "provider_readiness_state": "CORE_DATA_READY", "market_open": True, "final30_count": 30, "fresh_ltp_count": 30, "fresh_candle_count": 30, "missing_candle_count": 1})
    assert out["provider_readiness_state"] == "CORE_DATA_READY"
    assert out["final30_candle_coverage_state"] == "FINAL30_DATA_PARTIAL"


def test_security_id_keyed_ltp_requires_matching_symbol_count(monkeypatch):
    out = _snapshot(monkeypatch, {"provider_status": "OK", "provider_readiness_state": "CORE_DATA_READY", "market_open": True, "fresh_ltp_count": 29, "fresh_candle_count": 30, "missing_ltp_count": 1}, symbols=[f"S{i}" for i in range(30)])
    assert out["provider_readiness_state"] == "PROVIDER_PARTIAL_READY"
    assert out["tradable"] is False


def test_broad_universe_stale_does_not_reduce_current_final30_ready(monkeypatch):
    out = _snapshot(monkeypatch, {"provider_status": "OK", "provider_readiness_state": "CORE_DATA_READY", "market_open": True, "final30_count": 30, "fresh_ltp_count": 30, "fresh_candle_count": 30, "missing_ltp_count": 0, "missing_candle_count": 0, "broad_universe_stale_count": 3500})
    assert out["provider_readiness_state"] == "CORE_DATA_READY"


def test_provider_cache_age_threshold_blocks_ready(monkeypatch):
    out = _snapshot(monkeypatch, {"provider_status": "STALE_CACHE", "provider_readiness_state": "PROVIDER_STALE_CACHE_ONLY", "final30_count": 30, "fresh_ltp_count": 30, "fresh_candle_count": 30, "cache_age_seconds": 9999})
    assert out["provider_readiness_state"] == "PROVIDER_STALE_CACHE_ONLY"
    assert out["tradable"] is False


def test_current_core_data_clears_stale_cache_overlay(monkeypatch):
    out = _snapshot(
        monkeypatch,
        {
            "provider_status": "STALE_CACHE",
            "provider_readiness_state": "CORE_DATA_READY",
            "market_open": True,
            "final30_count": 30,
            "fresh_ltp_count": 30,
            "fresh_candle_count": 30,
            "missing_ltp_count": 0,
            "missing_candle_count": 0,
            "stale_ltp_count": 0,
            "stale_candle_count": 0,
            "cache_age_seconds": 15,
            "cache_stale": False,
        },
    )

    assert out["provider_status"] == "OK"
    assert out["provider_readiness_state"] == "CORE_DATA_READY"
    assert out["tradable"] is True
    assert out["cache_fallback"] is False


def test_provider_snapshot_does_not_promote_stale_candle_overlay(monkeypatch):
    out = _snapshot(
        monkeypatch,
        {
            "provider_status": "STALE_CACHE",
            "provider_readiness_state": "CORE_DATA_READY",
            "provider_error_summary": "CORE_DATA_READY",
            "market_open": True,
            "final30_count": 30,
            "fresh_ltp_count": 30,
            "fresh_candle_count": 0,
            "missing_ltp_count": 0,
            "missing_candle_count": 0,
            "stale_ltp_count": 0,
            "stale_candle_count": 30,
            "cache_age_seconds": 30,
            "cache_stale": False,
        },
    )

    assert out["provider_readiness_state"] == "PROVIDER_CANDLES_STALE"
    assert out["provider_stale_reason"] == "PROVIDER_CANDLES_STALE"
    assert out["tradable"] is False
    assert out["blocker"] == "PROVIDER_CANDLES_STALE"


def test_core_provider_ready_without_final30_still_rejects_stale_candles(monkeypatch):
    out = _snapshot(
        monkeypatch,
        {
            "provider_status": "OK",
            "provider_readiness_state": "CORE_DATA_READY",
            "provider_error_summary": "CORE_DATA_READY",
            "market_open": True,
            "final30_count": 0,
            "fresh_ltp_count": 13,
            "fresh_candle_count": 0,
            "missing_ltp_count": 0,
            "missing_candle_count": 0,
            "stale_ltp_count": 0,
            "stale_candle_count": 13,
            "cache_age_seconds": 30,
            "cache_stale": False,
            "cooldown_active": False,
        },
    )

    assert out["provider_readiness_state"] == "PROVIDER_CANDLES_STALE"
    assert out["provider_status"] == "OK"
    assert out["blocker"] == "PROVIDER_CANDLES_STALE"
    assert out["tradable"] is False


def test_token_changed_requires_fresh_probe_success_to_bypass_cooldown(monkeypatch):
    blocked = _snapshot(monkeypatch, {"provider_status": "OK", "provider_readiness_state": "CORE_DATA_READY", "cooldown_active": True, "token_changed_since_last_failure": True, "fresh_probe_success": False, "final30_count": 30, "fresh_ltp_count": 30, "fresh_candle_count": 30})
    assert blocked["provider_readiness_state"] == "PROVIDER_RATE_LIMITED"
    ready = _snapshot(monkeypatch, {"provider_status": "OK", "provider_readiness_state": "CORE_DATA_READY", "cooldown_active": True, "token_changed_since_last_failure": True, "fresh_probe_success": True, "final30_count": 30, "fresh_ltp_count": 30, "fresh_candle_count": 30})
    assert ready["provider_readiness_state"] == "CORE_DATA_READY"


def test_missing_status_or_readiness_never_ready(monkeypatch):
    missing_status = _snapshot(monkeypatch, {"provider_readiness_state": "CORE_DATA_READY", "final30_count": 30, "fresh_ltp_count": 30, "fresh_candle_count": 30})
    assert missing_status["provider_status"] is None
    missing_readiness = _snapshot(monkeypatch, {"provider_status": "OK", "final30_count": 30, "fresh_ltp_count": 30, "fresh_candle_count": 30})
    assert missing_readiness["provider_readiness_state"] == "PROVIDER_NOT_READY"


def test_final30_zero_and_missing_ltp_block_ready(monkeypatch):
    zero = _snapshot(monkeypatch, {"provider_status": "OK", "provider_readiness_state": "CORE_DATA_READY", "final30_count": 0, "fresh_ltp_count": 30, "fresh_candle_count": 30})
    assert zero["provider_readiness_state"] == "PROVIDER_NOT_READY"
    missing = _snapshot(monkeypatch, {"provider_status": "OK", "provider_readiness_state": "CORE_DATA_READY", "market_open": True, "final30_count": 30, "fresh_ltp_count": 30, "fresh_candle_count": 30, "missing_ltp_count": 1})
    assert missing["provider_readiness_state"] == "PROVIDER_NOT_READY"


def test_stale_cache_alone_not_ready_during_market_open(monkeypatch):
    out = _snapshot(monkeypatch, {"provider_status": "CACHE_ONLY", "provider_readiness_state": "PROVIDER_CACHE_ONLY", "market_open": True, "final30_count": 30, "fresh_ltp_count": 30, "fresh_candle_count": 30})
    assert out["tradable"] is False
