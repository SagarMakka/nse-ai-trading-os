from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app import storage


def _tmp_data(monkeypatch, tmp_path):
    monkeypatch.setattr(storage, "DATA", tmp_path)
    storage.ensure()
    import app.instruments as instruments
    import app.universe as universe

    master = tmp_path / "dhan_api_scrip_master.csv"
    master.write_text(
        "SEM_EXM_EXCH_ID,SEM_SEGMENT,SEM_SMST_SECURITY_ID,SEM_TRADING_SYMBOL,SEM_INSTRUMENT_NAME,SEM_TOT_TRADED_QTY\n"
        "NSE,E,1001,RELIANCE-EQ,EQUITY,5000000\n"
        "NSE,E,1002,INFY-EQ,EQUITY,4000000\n"
    )
    monkeypatch.setattr(instruments, "MASTER_PATH", master)
    monkeypatch.setattr(universe, "MASTER_PATH", master)


def _cfg(**overrides):
    base = dict(
        trading_mode="PAPER",
        allow_live_trading=False,
        dhan_live_order_enabled=False,
        dhan_client_id="client",
        dhan_access_token="header.payload.signature",
        dhan_exchange_segment="NSE_EQ",
        dhan_product_type="INTRADAY",
        data_provider="DHAN",
        symbols=["RELIANCE", "INFY"],
        max_trades_per_day=3,
        max_open_positions=1,
        max_daily_loss=1500.0,
        min_confidence=70,
        min_rr=1.2,
        paper_auto_approval_max_trades_per_day=3,
        paper_auto_approval_max_open_positions=1,
        paper_auto_approval_min_confidence=70,
        paper_auto_approval_min_rr=1.2,
        paper_auto_approval_allowed_strategies=[],
        paper_auto_approval_allowed_symbols=[],
        paper_auto_approval_block_if_decision_board_stale=True,
        paper_auto_approval_block_if_position_monitor_not_ready=True,
    )
    base.update(overrides)
    return SimpleNamespace(**base)


def _open_market(monkeypatch):
    import app.dhan_market_data as dhan

    monkeypatch.setattr(
        dhan,
        "calendar_status",
        lambda _segment="NSE_EQ": {
            "calendar_status": "MARKET_OPEN",
            "market_session_status": "MARKET_OPEN",
            "market_open": True,
            "reason": "MARKET_OPEN",
        },
    )


def _cache(ts):
    event = ts - timedelta(seconds=1)
    storage.write_json(
        "dhan_ltp_cache.json",
        {
            "timestamp": ts.isoformat(),
            "source": "DHAN_QUOTE",
            "prices": {"RELIANCE": 1200.0, "INFY": 1500.0},
            "price_timestamps": {
                "RELIANCE": event.isoformat(),
                "INFY": event.isoformat(),
            },
            "price_received_timestamps": {
                "RELIANCE": ts.isoformat(),
                "INFY": ts.isoformat(),
            },
            "price_timestamp_sources": {
                "RELIANCE": "DHAN_LAST_TRADE_TIME",
                "INFY": "DHAN_LAST_TRADE_TIME",
            },
            "price_timestamp_ambiguous": {"RELIANCE": False, "INFY": False},
            "requested_symbols_count": 2,
            "returned_symbols_count": 2,
            "missing_symbols": [],
            "last_provider_success_at": ts.isoformat(),
        },
    )


def _quote(price, *, event_time=None):
    event = event_time or (datetime.now(timezone.utc) - timedelta(seconds=1))
    return {"last_price": price, "last_trade_time": event.isoformat()}


def _event_cache(prices, *, event_time=None, received_time=None):
    event = event_time or (datetime.now(timezone.utc) - timedelta(seconds=1))
    received = received_time or datetime.now(timezone.utc)
    symbols = list(prices)
    return {
        "timestamp": received.isoformat(),
        "source": "DHAN_QUOTE",
        "prices": prices,
        "price_timestamps": {symbol: event.isoformat() for symbol in symbols},
        "price_received_timestamps": {symbol: received.isoformat() for symbol in symbols},
        "price_timestamp_sources": {symbol: "DHAN_LAST_TRADE_TIME" for symbol in symbols},
        "price_timestamp_ambiguous": {symbol: False for symbol in symbols},
        "last_provider_success_at": received.isoformat(),
    }


def _completed_candles(now, *, count=5, interval_minutes=5, latest_age_minutes=6):
    latest = now - timedelta(minutes=latest_age_minutes)
    return [
        {
            "timestamp": (latest - timedelta(minutes=interval_minutes * offset)).isoformat(),
            "interval": f"{interval_minutes}minute",
            "open": 1,
            "high": 2,
            "low": 1,
            "close": 2,
            "volume": 100,
        }
        for offset in range(count)
    ]


class _Response:
    def __init__(self, status_code, body=None):
        self.status_code = status_code
        self._body = body or {}

    def raise_for_status(self):
        if self.status_code >= 400:
            import requests

            raise requests.HTTPError(f"{self.status_code} error")

    def json(self):
        return self._body


def test_dhan_429_uses_fresh_cache(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import app.dhan_market_data as dhan

    dhan.reset_dhan_ltp_runtime_state()
    _open_market(monkeypatch)
    monkeypatch.setenv("DHAN_LTP_CACHE_TTL_SECONDS", "180")
    _cache(datetime.now(timezone.utc))
    monkeypatch.setattr(dhan.requests, "post", lambda *a, **k: _Response(429))

    snap = dhan.get_dhan_ltp_snapshot(["RELIANCE", "INFY"], _cfg())
    assert snap["provider_status"] == "CACHE_FALLBACK"
    assert snap["using_cached_data"] is True
    assert snap["prices"]["RELIANCE"] == 1200.0
    assert snap["fresh_symbols_count"] if "fresh_symbols_count" in snap else True


def test_dhan_429_with_stale_cache_blocks_data_readiness(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import app.dhan_market_data as dhan
    from app.market_context import market_context

    dhan.reset_dhan_ltp_runtime_state()
    _open_market(monkeypatch)
    monkeypatch.setenv("DHAN_LTP_CACHE_TTL_SECONDS", "60")
    _cache(datetime.now(timezone.utc) - timedelta(minutes=10))
    monkeypatch.setattr(dhan.requests, "post", lambda *a, **k: _Response(429))

    snap = dhan.get_dhan_ltp_snapshot(["RELIANCE", "INFY"], _cfg())
    ctx = market_context(_cfg())
    assert snap["provider_status"] == "RATE_LIMITED"
    assert ctx["freshness"]["provider_status"] == "RATE_LIMITED"
    assert ctx["freshness"]["eligible_symbols_count"] == 0
    assert ctx["freshness"]["stale_symbols_count"] == 2
    assert ctx["freshness"]["data_ready_for_strategy"] is False
    assert ctx["freshness"]["data_ready_for_paper_cycle"] is False


def test_provider_cooldown_prevents_repeated_429_calls(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import app.dhan_market_data as dhan

    dhan.reset_dhan_ltp_runtime_state()
    _open_market(monkeypatch)
    monkeypatch.setenv("DHAN_LTP_CACHE_TTL_SECONDS", "180")
    monkeypatch.setenv("DHAN_LTP_RATE_LIMIT_COOLDOWN_SECONDS", "120")
    _cache(datetime.now(timezone.utc))
    calls = {"count": 0}

    def _post(*args, **kwargs):
        calls["count"] += 1
        return _Response(429)

    monkeypatch.setattr(dhan.requests, "post", _post)
    first = dhan.get_dhan_ltp_snapshot(["RELIANCE", "INFY"], _cfg())
    second = dhan.get_dhan_ltp_snapshot(["RELIANCE", "INFY"], _cfg())
    assert calls["count"] == 1
    assert first["provider_status"] == "CACHE_FALLBACK"
    assert second["provider_status"] == "CACHE_FALLBACK"
    assert second["provider_failure_reason"] == "PROVIDER_COOLDOWN_ACTIVE"


def test_dhan_401_classified_and_cooldown_prevents_spam(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import app.dhan_market_data as dhan

    dhan.reset_dhan_ltp_runtime_state()
    _open_market(monkeypatch)
    calls = {"count": 0}

    def _post(*args, **kwargs):
        calls["count"] += 1
        return _Response(401, {"error": "unauthorized"})

    monkeypatch.setattr(dhan.requests, "post", _post)
    first = dhan.get_dhan_ltp_snapshot(["RELIANCE", "INFY"], _cfg())
    second = dhan.get_dhan_ltp_snapshot(["RELIANCE", "INFY"], _cfg())
    assert calls["count"] == 1
    assert first["provider_status"] == "DHAN_TOKEN_UNAUTHORIZED"
    assert first["provider_failure_reason"] == "DHAN_TOKEN_UNAUTHORIZED"
    assert second["provider_failure_reason"] == "PROVIDER_COOLDOWN_ACTIVE"


def test_token_changed_clears_auth_cooldown_for_one_retry(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import app.dhan_market_data as dhan
    from app.dhan_auth import token_fingerprint_hash

    dhan.reset_dhan_ltp_runtime_state()
    _open_market(monkeypatch)
    storage.write_json(
        "dhan_provider_state.json",
        {
            "cooldown_until": (datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat(),
            "provider_block_reason": "DHAN_TOKEN_UNAUTHORIZED",
            "last_auth_failure_token_fingerprint_hash": token_fingerprint_hash("old.token.value"),
        },
    )
    calls = {"count": 0}

    def _post(*args, **kwargs):
        calls["count"] += 1
        return _Response(200, {"data": {"NSE_EQ": {"1001": _quote(1200.0)}}})

    monkeypatch.setattr(dhan.requests, "post", _post)
    snap = dhan.get_dhan_ltp_snapshot(["RELIANCE"], _cfg(dhan_access_token="new.token.value"))

    assert calls["count"] == 1
    assert snap["provider_status"] == "OK"
    state = storage.read_json("dhan_provider_state.json", {})
    assert state.get("auth_failure_cleared_reason") in {"TOKEN_CHANGED_BYPASS_AUTH_COOLDOWN", "AUTH_SUCCESS"}
    assert "cooldown_until" not in state


def test_token_unchanged_respects_auth_cooldown(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import app.dhan_market_data as dhan
    from app.dhan_auth import token_fingerprint_hash

    dhan.reset_dhan_ltp_runtime_state()
    _open_market(monkeypatch)
    token = "same.token.value"
    storage.write_json(
        "dhan_provider_state.json",
        {
            "cooldown_until": (datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat(),
            "provider_block_reason": "DHAN_TOKEN_UNAUTHORIZED",
            "last_auth_failure_token_fingerprint_hash": token_fingerprint_hash(token),
        },
    )
    calls = {"count": 0}
    monkeypatch.setattr(dhan.requests, "post", lambda *a, **k: calls.__setitem__("count", calls["count"] + 1) or _Response(200))

    snap = dhan.get_dhan_ltp_snapshot(["RELIANCE"], _cfg(dhan_access_token=token))

    assert calls["count"] == 0
    assert snap["provider_failure_reason"] == "PROVIDER_COOLDOWN_ACTIVE"


def test_wrong_env_key_detection(monkeypatch, tmp_path):
    from app.dhan_auth import load_dhan_auth_config

    monkeypatch.delenv("DHAN_ACCESS_TOKEN", raising=False)
    monkeypatch.setenv("ACCESS_TOKEN", "wrong.key.present")
    env_file = tmp_path / ".env"
    env_file.write_text("DHAN_CLIENT_ID=client\nACCESS_TOKEN=wrong.key.present\n")

    auth = load_dhan_auth_config(reload_env=True, config_source=env_file).sanitized()

    assert auth["client_id_present"] is True
    assert auth["token_present"] is False
    assert auth["wrong_access_token_key_present"] is True


def test_env_reload_reads_new_token_fingerprint(monkeypatch, tmp_path):
    from app.dhan_auth import load_dhan_auth_config

    env_file = tmp_path / ".env"
    env_file.write_text("DHAN_CLIENT_ID=client\nDHAN_ACCESS_TOKEN=old.token.value\n")
    old = load_dhan_auth_config(reload_env=True, config_source=env_file).sanitized()
    env_file.write_text("DHAN_CLIENT_ID=client\nDHAN_ACCESS_TOKEN=new.token.value\n")
    new = load_dhan_auth_config(reload_env=True, config_source=env_file).sanitized()

    assert old["token_fingerprint_hash"] != new["token_fingerprint_hash"]
    assert new["token_length"] == len("new.token.value")


def test_ip_block_hint_classification(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import app.dhan_market_data as dhan

    dhan.reset_dhan_ltp_runtime_state()
    _open_market(monkeypatch)
    monkeypatch.setattr(dhan.requests, "post", lambda *a, **k: _Response(401, {"message": "IP not whitelisted"}))

    snap = dhan.get_dhan_ltp_snapshot(["RELIANCE"], _cfg())
    ready = dhan.provider_readiness_state(_cfg(symbols=["RELIANCE"]))

    assert snap["provider_failure_reason"] == "DHAN_TOKEN_UNAUTHORIZED_WITH_IP_BLOCK_HINT"
    assert ready["provider_readiness_state"] == "PROVIDER_AUTH_FAILED"
    assert ready["provider_error_summary"] == "AUTH_FAILED_OR_IP_BLOCKED"


def test_successful_auth_stale_market_data_validation_only(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import app.dhan_market_data as dhan

    dhan.reset_dhan_ltp_runtime_state()
    now = datetime.now(timezone.utc)
    storage.write_json(
        "dhan_ltp_cache.json",
        _event_cache({"RELIANCE": 1200.0}, received_time=now),
    )
    storage.write_json("dhan_market_snapshot.json", {"symbols_requested": ["RELIANCE"], "provider_status": "OK"})

    ready = dhan.provider_readiness_state(_cfg(symbols=["RELIANCE"]))

    assert ready["provider_readiness_state"] == "PROVIDER_PARTIAL_READY"
    assert ready["trading_ready"] is False


def test_successful_auth_and_fresh_data_trading_ready(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import app.dhan_market_data as dhan

    dhan.reset_dhan_ltp_runtime_state()
    now = datetime(2026, 8, 6, 5, 0, tzinfo=timezone.utc)  # R20_FIXED_MARKET_TIME
    monkeypatch.setattr(dhan, "_now", lambda: now)
    candles = _completed_candles(now)
    storage.write_json(
        "dhan_ltp_cache.json",
        _event_cache({"RELIANCE": 1200.0, "INFY": 1500.0}, event_time=now - timedelta(seconds=1), received_time=now),
    )
    storage.write_json(
        "dhan_candle_cache.json",
        {
            "RELIANCE": {"symbol": "RELIANCE", "fetched_at": now.isoformat(), "interval": "5minute", "candles": candles},
            "INFY": {"symbol": "INFY", "fetched_at": now.isoformat(), "interval": "5minute", "candles": candles},
        },
    )
    storage.write_json("dhan_market_snapshot.json", {"symbols_requested": ["RELIANCE", "INFY"], "provider_status": "OK"})

    ready = dhan.provider_readiness_state(_cfg(symbols=["RELIANCE", "INFY"], min_core_candle_ready_symbols=2))

    assert ready["provider_readiness_state"] == "CORE_DATA_READY"
    assert ready["trading_ready"] is True


def test_locked_final30_does_not_hide_stale_ltp(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import app.dhan_market_data as dhan
    import app.universe_discovery as discovery

    dhan.reset_dhan_ltp_runtime_state()
    monkeypatch.setattr(
        discovery,
        "final_30_lock_status",
        lambda: {
            "final_30_lock_status": "LOCKED",
            "final_30_health": "HEALTHY",
            "final_30_count": 2,
            "final_30_symbols": ["RELIANCE", "INFY"],
        },
    )
    monkeypatch.setenv("DHAN_LTP_CACHE_TTL_SECONDS", "180")
    fresh_ts = datetime(2026, 8, 6, 5, 0, tzinfo=timezone.utc)  # R20_FIXED_MARKET_TIME
    stale_ts = fresh_ts - timedelta(minutes=10)
    monkeypatch.setattr(dhan, "_now", lambda: fresh_ts)
    candles = _completed_candles(fresh_ts)
    storage.write_json(
        "dhan_ltp_cache.json",
        _event_cache(
            {"RELIANCE": 1200.0, "INFY": 1500.0},
            event_time=stale_ts - timedelta(seconds=1),
            received_time=stale_ts,
        ),
    )
    storage.write_json(
        "dhan_candle_cache.json",
        {
            "RELIANCE": {"symbol": "RELIANCE", "fetched_at": fresh_ts.isoformat(), "interval": "5minute", "candles": candles},
            "INFY": {"symbol": "INFY", "fetched_at": fresh_ts.isoformat(), "interval": "5minute", "candles": candles},
        },
    )
    storage.write_json("dhan_market_snapshot.json", {"symbols_requested": ["RELIANCE", "INFY"], "provider_status": "OK"})

    ready = dhan.provider_readiness_state(_cfg(symbols=["RELIANCE", "INFY"], min_core_candle_ready_symbols=2))

    assert ready["fresh_ltp_count"] == 0
    assert ready["stale_ltp_count"] == 2
    assert ready["fresh_candle_count"] == 2
    assert ready["provider_readiness_state"] == "PROVIDER_PARTIAL_READY"
    assert ready["trading_ready"] is False


def test_auth_diagnostics_do_not_leak_token(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import app.dhan_market_data as dhan

    raw_token = "secret.payload.signature"
    monkeypatch.setenv("DHAN_CLIENT_ID", "client")
    monkeypatch.setenv("DHAN_ACCESS_TOKEN", raw_token)
    diag = dhan.dhan_auth_diagnostic(_cfg(dhan_access_token=raw_token))
    text = str(diag)

    assert raw_token not in text
    assert "authorization" not in text.lower()
    assert diag["token_length"] == len(raw_token)
    assert diag["token_fingerprint_hash"]


def test_provider_readiness_exact_states_for_cache_and_auth(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import app.dhan_market_data as dhan

    now = datetime.now(timezone.utc)
    monkeypatch.setenv("DHAN_LTP_CACHE_TTL_SECONDS", "60")
    storage.write_json(
        "dhan_ltp_cache.json",
        {"timestamp": (now - timedelta(minutes=10)).isoformat(), "prices": {"RELIANCE": 1200.0}},
    )
    storage.write_json("dhan_market_snapshot.json", {"symbols_requested": ["RELIANCE"], "provider_status": "CACHE_FALLBACK"})

    stale = dhan.provider_readiness_state(_cfg(symbols=["RELIANCE"]))
    assert stale["provider_readiness_state"] == "PROVIDER_STALE_CACHE_ONLY"
    assert stale["provider_legacy_readiness_state"] == "PROVIDER_CACHE_ONLY"
    assert stale["cache_stale"] is True

    storage.write_json("dhan_provider_state.json", {"provider_block_reason": "DHAN_TOKEN_UNAUTHORIZED"})
    storage.write_json("dhan_market_snapshot.json", {"symbols_requested": ["RELIANCE"], "provider_status": "DHAN_TOKEN_UNAUTHORIZED"})
    auth = dhan.provider_readiness_state(_cfg(symbols=["RELIANCE"]))
    assert auth["provider_readiness_state"] == "PROVIDER_AUTH_FAILED"
    assert auth["provider_error_summary"] == "AUTH_FAILED_OR_IP_BLOCKED"


def test_data_status_counts_same_cached_candles_as_canary(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import app.dhan_market_data as dhan

    dhan.reset_dhan_ltp_runtime_state()
    _open_market(monkeypatch)
    now = datetime(2026, 8, 6, 5, 0, tzinfo=timezone.utc)  # R20_FIXED_MARKET_TIME
    monkeypatch.setattr(dhan, "_now", lambda: now)
    _cache(now)
    old = now - timedelta(hours=2)
    candles = _completed_candles(now)
    storage.write_json(
        "dhan_candle_cache.json",
        {
            "RELIANCE": {"symbol": "RELIANCE", "fetched_at": old.isoformat(), "interval": "5minute", "candles": candles},
            "INFY": {"symbol": "INFY", "fetched_at": old.isoformat(), "interval": "5minute", "candles": candles},
        },
    )
    storage.write_json("dhan_market_snapshot.json", {"symbols_requested": ["RELIANCE", "INFY"], "provider_status": "CACHE_FALLBACK"})

    status = dhan.data_status(_cfg(min_core_eligible_symbols=2, min_core_candle_ready_symbols=2))
    assert status["candle_count"] == 2
    assert status["available_candle_count"] == 2
    assert status["data_ready_for_strategy"] is True


def test_persistent_anti_spam_guard_survives_runtime_reset(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import app.dhan_market_data as dhan

    dhan.reset_dhan_ltp_runtime_state()
    _open_market(monkeypatch)
    monkeypatch.setenv("DHAN_LTP_MIN_REFRESH_INTERVAL_SECONDS", "45")
    storage.write_json(
        "dhan_provider_state.json",
        {"last_dhan_request_at": datetime.now(timezone.utc).isoformat()},
    )
    calls = {"count": 0}

    def _post(*args, **kwargs):
        calls["count"] += 1
        return _Response(200, {"data": {"NSE_EQ": {"1001": _quote(1200.0)}}})

    monkeypatch.setattr(dhan.requests, "post", _post)
    dhan.reset_dhan_ltp_runtime_state()
    snap = dhan.get_dhan_ltp_snapshot(["RELIANCE", "INFY"], _cfg())
    assert calls["count"] == 0
    assert snap["provider_status"] == "STALE_CACHE"
    assert snap["provider_failure_reason"] == "DHAN_ANTI_SPAM_GUARD_ACTIVE"


def test_market_snapshot_reports_provider_status(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import app.agent_brain as brain
    import app.dhan_market_data as dhan

    dhan.reset_dhan_ltp_runtime_state()
    _open_market(monkeypatch)
    _cache(datetime.now(timezone.utc))
    monkeypatch.setenv("DHAN_LTP_CACHE_TTL_SECONDS", "180")
    monkeypatch.setattr(dhan.requests, "post", lambda *a, **k: _Response(429))
    monkeypatch.setattr(brain, "market_status", lambda: {"market_open": True, "session": "OPEN"})
    monkeypatch.setattr(brain, "risk_report", lambda: {"status": "PASS"})

    out = brain.market_snapshot(_cfg())
    assert out["provider_status"] == "CACHE_FALLBACK"
    assert out["using_cached_data"] is True
    assert out["freshness"]["eligible_symbols_count"] == 2


def _good_board(**overrides):
    now = datetime.now(timezone.utc).isoformat()
    board = {
        "last_update_timestamp": now,
        "provider_status": "OK",
        "provider_failure_reason": None,
        "cache_age_seconds": 0,
        "cache_ttl_seconds": 180,
        "using_cached_data": False,
        "fresh_symbols_count": 1,
        "stale_symbols_count": 0,
        "missing_ltp_count": 0,
        "eligible_symbols_count": 1,
        "ltp_only_symbols_count": 1,
        "candle_ready_symbols_count": 0,
        "blocking_rule": "APPROVAL_PENDING",
        "final_decision": "CANDIDATE_PENDING_APPROVAL",
        "no_trade_reason": None,
        "candidate_id": "C1",
        "risk_status": "PASS",
        "compliance_status": "PASS",
        "scope_status": "PASS",
        "latest_candidate": {
            "candidate_id": "C1",
            "symbol": "RELIANCE",
            "strategy": "DEMO_MOMENTUM",
            "confidence": 80,
            "planned_rr": 1.5,
        },
    }
    board.update(overrides)
    return board


def test_decision_board_shows_matching_freshness_buckets(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import app.war_room_os as wr

    monkeypatch.setattr(wr, "load_config", lambda: _cfg())
    monkeypatch.setattr(wr, "market_status", lambda: {"market_open": True, "session": "OPEN"})
    monkeypatch.setattr(
        wr,
        "market_context",
        lambda _cfg: {
            "universe": {"source": "NSE_EQ_DYNAMIC", "degraded_universe_mode": False, "total_symbols_loaded": 2},
            "freshness": {
                "fresh_symbols_count": 1,
                "stale_symbols_count": 1,
                "missing_ltp_count": 0,
                "missing_candle_count": 2,
                "eligible_symbols_count": 1,
                "ltp_only_symbols_count": 1,
                "candle_ready_symbols_count": 0,
                "rejected_count": 1,
                "rejection_reasons": {"stale_ltp": 1},
                "data_freshness_reason": "PARTIAL_DATA_AVAILABLE",
                "provider_status": "CACHE_FALLBACK",
                "provider_failure_reason": "DHAN_RATE_LIMITED; using fresh cache",
                "cache_age_seconds": 30,
                "cache_ttl_seconds": 180,
                "using_cached_data": True,
                "last_provider_success_at": "2026-05-28T00:00:00+00:00",
                "last_provider_error_at": "2026-05-28T00:01:00+00:00",
                "cooldown_until": "2026-05-28T00:03:00+00:00",
            },
        },
    )

    board = wr._no_trade({"session_id": "S1", "trading_date": "2026-05-28"}, {"session": "OPEN"}, "NO_TRADE", "CTO", "TEST")
    assert board["provider_status"] == "CACHE_FALLBACK"
    assert board["fresh_symbols_count"] == board["eligible_symbols_count"] == 1
    assert board["ltp_only_symbols_count"] == 1


def test_paper_auto_approval_off_by_default_and_blocks_stale_rate_limit(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import app.war_room_os as wr

    monkeypatch.setattr(wr, "load_config", lambda: _cfg())
    monkeypatch.setattr(wr, "market_status", lambda: {"market_open": True, "session": "OPEN"})
    monkeypatch.setattr(
        wr,
        "decision_board",
        lambda: _good_board(provider_status="RATE_LIMITED", cache_age_seconds=500, cache_ttl_seconds=180),
    )

    assert wr.paper_auto_approval_status()["enabled"] is False
    start = wr.paper_auto_approval_start()
    assert start["blocked"] is True
    assert "PROVIDER_RATE_LIMITED_STALE_CACHE" in start["blockers"]


def test_paper_auto_approval_blocks_zero_eligible_symbols(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import app.war_room_os as wr

    monkeypatch.setattr(wr, "load_config", lambda: _cfg())
    monkeypatch.setattr(wr, "market_status", lambda: {"market_open": True, "session": "OPEN"})
    monkeypatch.setattr(wr, "decision_board", lambda: _good_board(fresh_symbols_count=0, eligible_symbols_count=0))
    start = wr.paper_auto_approval_start()
    assert start["blocked"] is True
    assert "NO_ELIGIBLE_SYMBOLS" in start["blockers"]


def test_paper_auto_approval_start_allowed_only_paper_safe_gates(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import app.war_room_os as wr

    monkeypatch.setattr(wr, "load_config", lambda: _cfg())
    monkeypatch.setattr(wr, "market_status", lambda: {"market_open": True, "session": "OPEN"})
    monkeypatch.setattr(wr, "decision_board", lambda: _good_board())
    monkeypatch.setattr(
        "app.runtime_lifecycle_coordinator.active_runtime_lease",
        lambda: {"active": True, "status": "LEASE_ACTIVE", "lease": {"generation": 3, "session_id": "PS-TEST"}},
    )
    storage.write_json("orders.json", [])
    out = wr.paper_auto_approval_start()
    assert out["ok"] is True
    assert wr.paper_auto_approval_status()["enabled"] is True
    assert storage.read_json("orders.json", []) == []


def test_live_flags_block_auto_approval(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import app.war_room_os as wr

    monkeypatch.setattr(wr, "load_config", lambda: _cfg(allow_live_trading=True))
    monkeypatch.setattr(wr, "market_status", lambda: {"market_open": True, "session": "OPEN"})
    monkeypatch.setattr(wr, "decision_board", lambda: _good_board())
    out = wr.paper_auto_approval_start()
    assert out["blocked"] is True
    assert "ALLOW_LIVE_TRADING_TRUE" in out["blockers"]


def test_valid_dhan_ltp_response_parses_and_writes_cache(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import app.dhan_market_data as dhan

    dhan.reset_dhan_ltp_runtime_state()
    _open_market(monkeypatch)
    seen = {}

    def _post(url, headers, json, timeout):
        seen["payload"] = json
        return _Response(
            200,
            {
                "status": "success",
                "data": {
                    "NSE_EQ": {
                        "1001": _quote(1201.5),
                        "1002": {**_quote("1501.25"), "ltp": "1501.25"},
                    }
                },
            },
        )

    monkeypatch.setattr(dhan.requests, "post", _post)
    snap = dhan.get_dhan_ltp_snapshot(["RELIANCE", "INFY"], _cfg())
    assert seen["payload"] == {"NSE_EQ": [1001, 1002]}
    assert snap["provider_status"] == "OK"
    assert snap["returned_symbols_count"] == 2
    assert snap["prices"] == {"RELIANCE": 1201.5, "INFY": 1501.25}
    cache = storage.read_json("dhan_ltp_cache.json", {})
    assert cache["prices"]["RELIANCE"] == 1201.5


def test_successful_dhan_ltp_does_not_fake_candle_history(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import app.dhan_market_data as dhan
    from app.market_context import market_context

    dhan.reset_dhan_ltp_runtime_state()
    _open_market(monkeypatch)
    monkeypatch.setenv("DHAN_CANDLE_WARMUP_BARS", "5")
    monkeypatch.setattr(
        dhan.requests,
        "post",
        lambda *a, **k: _Response(
            200,
            {
                "status": "success",
                "data": {
                    "NSE_EQ": {
                        "1001": _quote(1201.5),
                        "1002": {**_quote("1501.25"), "ltp": "1501.25"},
                    }
                },
            },
        ),
    )

    dhan.get_dhan_ltp_snapshot(["RELIANCE", "INFY"], _cfg())
    ctx = market_context(_cfg())
    assert ctx["freshness"]["candle_ready_symbols_count"] == 0
    assert ctx["freshness"]["missing_candle_count"] == 2
    assert ctx["freshness"]["data_freshness_reason"] in {"CORE_LTP_ONLY", "CANDLES_MISSING", "LTP_ONLY_AVAILABLE: 2/2 symbols have fresh LTP; 2 missing candle history"}


def test_valid_dhan_ltp_list_response_parses(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import app.dhan_market_data as dhan

    dhan.reset_dhan_ltp_runtime_state()
    _open_market(monkeypatch)
    body = {
        "data": [
            {"exchangeSegment": "NSE_EQ", "securityId": 1001, "ltp": 1202.0, "last_trade_time": _quote(0)["last_trade_time"]},
            {"exchangeSegment": "NSE_EQ", "security_id": "1002", "lastPrice": "1502.0", "last_trade_time": _quote(0)["last_trade_time"]},
        ]
    }
    monkeypatch.setattr(dhan.requests, "post", lambda *a, **k: _Response(200, body))
    snap = dhan.get_dhan_ltp_snapshot(["RELIANCE", "INFY"], _cfg())
    assert snap["provider_status"] == "OK"
    assert snap["prices"] == {"RELIANCE": 1202.0, "INFY": 1502.0}


def test_empty_dhan_response_maps_to_no_data(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import app.dhan_market_data as dhan

    dhan.reset_dhan_ltp_runtime_state()
    _open_market(monkeypatch)
    monkeypatch.setattr(dhan.requests, "post", lambda *a, **k: _Response(200, {"status": "success", "data": {"NSE_EQ": {}}}))
    snap = dhan.get_dhan_ltp_snapshot(["RELIANCE", "INFY"], _cfg())
    assert snap["provider_status"] == "ENTITLEMENT_EMPTY"
    assert snap["returned_symbols_count"] == 0
    assert snap["using_cached_data"] is False


def test_empty_cache_is_not_treated_as_fresh_data(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import app.dhan_market_data as dhan

    dhan.reset_dhan_ltp_runtime_state()
    _open_market(monkeypatch)
    storage.write_json("dhan_ltp_cache.json", {"timestamp": datetime.now(timezone.utc).isoformat(), "prices": {}})
    monkeypatch.setattr(dhan.requests, "post", lambda *a, **k: _Response(200, {"data": {"NSE_EQ": {}}}))
    snap = dhan.get_dhan_ltp_snapshot(["RELIANCE", "INFY"], _cfg())
    assert snap["provider_status"] == "EMPTY_CACHE"
    assert snap["using_cached_data"] is False
    assert snap["returned_symbols_count"] == 0


def test_force_refresh_bypasses_fresh_cache_and_min_interval(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import app.dhan_market_data as dhan

    dhan.reset_dhan_ltp_runtime_state()
    _open_market(monkeypatch)
    _cache(datetime.now(timezone.utc))
    dhan._LAST_REQUEST_AT = datetime.now(timezone.utc)
    calls = {"count": 0}

    def _post(*args, **kwargs):
        calls["count"] += 1
        return _Response(200, {"data": {"NSE_EQ": {"1001": _quote(1220.0), "1002": _quote(1550.0)}}})

    monkeypatch.setattr(dhan.requests, "post", _post)
    snap = dhan.get_dhan_ltp_snapshot(["RELIANCE", "INFY"], _cfg(), force_refresh=True)
    assert calls["count"] == 1
    assert snap["provider_status"] == "OK"
    assert snap["prices"]["RELIANCE"] == 1220.0


def test_dhan_diagnostic_is_sanitized_and_reports_shape(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import app.dhan_market_data as dhan

    dhan.reset_dhan_ltp_runtime_state()
    monkeypatch.setattr(
        dhan.requests,
        "post",
        lambda *a, **k: _Response(200, {"status": "success", "data": {"NSE_EQ": {"1001": _quote(1200.0)}}}),
    )
    _open_market(monkeypatch)
    out = dhan.dhan_ltp_forced_refresh_diagnostic(["RELIANCE", "INFY"], _cfg(dhan_client_id="secret-client", dhan_access_token="secret-token"))
    assert out["endpoint_path"] == "/v2/marketfeed/quote"
    assert out["http_status_code"] == 200
    assert out["request_exchange_segment_keys"] == ["NSE_EQ"]
    assert out["requested_security_ids_count"] == 2
    assert "data" in out["response_top_level_keys"]
    assert out["parser_result_count"] == 1
    dumped = str(out)
    assert "secret-client" not in dumped
    assert "secret-token" not in dumped


def test_dhan_execute_diagnostic_can_persist_approved_normalized_cache_from_one_call(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import app.dhan_market_data as dhan

    dhan.reset_dhan_ltp_runtime_state()
    calls = {"count": 0}

    def _post(*args, **kwargs):
        calls["count"] += 1
        return _Response(
            200,
            {
                "status": "success",
                "data": {"NSE_EQ": {"1001": _quote(1200.0)}},
            },
        )

    monkeypatch.setattr(dhan.requests, "post", _post)
    _open_market(monkeypatch)

    out = dhan.dhan_ltp_forced_refresh_diagnostic(
        ["RELIANCE", "INFY"],
        _cfg(dhan_client_id="secret-client", dhan_access_token="secret-token"),
        force=True,
        persist_cache=True,
    )

    cache = storage.read_json("dhan_ltp_cache.json", {})
    assert calls["count"] == 1
    assert out["cache_persisted"] is True
    assert cache["prices"] == {"RELIANCE": 1200.0}
    assert cache["source"] == "DHAN_QUOTE"
    assert "secret-client" not in str(out)
    assert "secret-token" not in str(out)


def test_dhan_execute_diagnostic_rejects_prior_session_event_time(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import app.dhan_market_data as dhan

    dhan.reset_dhan_ltp_runtime_state()
    stale_event = datetime.now(timezone.utc) - timedelta(days=1)
    monkeypatch.setattr(
        dhan.requests,
        "post",
        lambda *args, **kwargs: _Response(
            200,
            {
                "status": "success",
                "data": {"NSE_EQ": {"1001": _quote(1200.0, event_time=stale_event)}},
            },
        ),
    )
    _open_market(monkeypatch)

    out = dhan.dhan_ltp_forced_refresh_diagnostic(
        ["RELIANCE"],
        _cfg(dhan_client_id="secret-client", dhan_access_token="secret-token"),
        force=True,
        persist_cache=True,
    )

    assert out["event_evidence_status"] == "DHAN_EVENT_TIME_NOT_READY"
    assert out["event_ready_symbol_count"] == 0
    assert out["cache_persisted"] is False
    assert storage.read_json("dhan_ltp_cache.json", {}) == {}


@pytest.mark.parametrize(
    ("body", "expected_error"),
    [
        (
            {"status": "failure", "code": "805", "message": "Too many requests"},
            "DHAN_RATE_LIMITED_805",
        ),
        (
            {"status": "failure", "message": "Market data entitlement not subscribed"},
            "DHAN_ENTITLEMENT_EMPTY",
        ),
        (
            {"status": "failure", "message": "Invalid token"},
            "DHAN_TOKEN_UNAUTHORIZED",
        ),
    ],
)
def test_dhan_execute_diagnostic_classifies_success_http_provider_failures(
    monkeypatch,
    tmp_path,
    body,
    expected_error,
):
    _tmp_data(monkeypatch, tmp_path)
    import app.dhan_market_data as dhan

    dhan.reset_dhan_ltp_runtime_state()
    monkeypatch.setattr(dhan.requests, "post", lambda *args, **kwargs: _Response(200, body))
    _open_market(monkeypatch)

    out = dhan.dhan_ltp_forced_refresh_diagnostic(
        ["RELIANCE"],
        _cfg(dhan_client_id="secret-client", dhan_access_token="secret-token"),
        force=True,
        persist_cache=True,
    )

    assert out["provider_error_message"] == expected_error
    assert out["cache_persisted"] is False


def test_empty_cache_blocks_auto_approval(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import app.war_room_os as wr

    monkeypatch.setattr(wr, "load_config", lambda: _cfg())
    monkeypatch.setattr(wr, "market_status", lambda: {"market_open": True, "session": "OPEN"})
    monkeypatch.setattr(
        wr,
        "decision_board",
        lambda: _good_board(provider_status="EMPTY_CACHE", fresh_symbols_count=0, eligible_symbols_count=0, cache_age_seconds=10, cache_ttl_seconds=180),
    )
    start = wr.paper_auto_approval_start()
    assert start["blocked"] is True
    assert "EMPTY_CACHE" in start["blockers"]
