from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from app import storage
import app.dhan_broker as broker
import app.universe_discovery as discovery


def _cfg(**overrides):
    base = {
        "trading_mode": "PAPER",
        "allow_live_trading": False,
        "dhan_live_order_enabled": False,
        "dhan_exchange_segment": "NSE_EQ",
        "dhan_product_type": "INTRADAY",
        "dhan_client_id": "client",
        "dhan_access_token": "header.payload.signature",
        "nse_discovery_chunk_size": 4,
        "nse_discovery_max_chunks": 99,
        "nse_scanner_final_count": 30,
        "nse_scanner_min_price": 50,
        "nse_scanner_max_price": 5000,
        "nse_scanner_min_turnover": 1000000,
        "nse_scanner_min_candle_count": 3,
        "nse_scanner_min_atr_pct": 0.01,
    }
    base.update(overrides)
    return SimpleNamespace(**base)


def _setup(monkeypatch, tmp_path, count=10):
    monkeypatch.setattr(storage, "DATA", tmp_path)
    storage.ensure()
    now_dt = datetime.now(timezone.utc)
    now = now_dt.isoformat()
    rows = [{"symbol": f"STOCK{idx:03d}", "security_id": str(1000 + idx), "static_turnover": 3000000 + idx * 100000, "segment": "NSE_EQ"} for idx in range(count)]
    monkeypatch.setattr(discovery, "_master_universe", lambda: rows)
    candles = {}
    for idx in range(count):
        base = 100.0 + idx
        candles[f"STOCK{idx:03d}"] = {
            "fetched_at": now,
            "candles": [
                {
                    "timestamp": (now_dt - timedelta(minutes=5 * (5 - step))).isoformat(),
                    "interval": "5minute",
                    "open": base + step,
                    "high": base + step + 1.5,
                    "low": base + step - 1.5,
                    "close": base + step,
                    "volume": 50000 + step * 1000,
                }
                for step in range(5)
            ],
        }
    storage.write_json("dhan_candle_cache.json", candles)
    return rows


def _mock_ltp(monkeypatch, stale_after: int | None = None):
    calls = {"n": 0, "batches": []}

    def fake_snapshot(symbols, _cfg, force_refresh=False):
        calls["n"] += 1
        calls["batches"].append(list(symbols))
        now_dt = datetime.now(timezone.utc)
        now = now_dt.isoformat()
        if stale_after is not None and calls["n"] > stale_after:
            storage.write_json(
                "dhan_ltp_cache.json",
                {
                    "timestamp": now,
                    "prices": {},
                    "quotes": {},
                    "provider_status": "STALE_CACHE",
                    "provider_failure_reason": "DHAN_ANTI_SPAM_GUARD_ACTIVE",
                },
            )
            return {
                "provider_status": "STALE_CACHE",
                "provider_failure_reason": "DHAN_ANTI_SPAM_GUARD_ACTIVE",
                "cooldown_until": None,
            }
        prices = {symbol: 100.0 + int(symbol[-3:]) for symbol in symbols}
        quotes = {symbol: {"turnover": 3000000 + int(symbol[-3:]) * 100000, "spread_pct": 0.05} for symbol in symbols}
        event_at = (now_dt - timedelta(seconds=1)).isoformat()
        storage.write_json(
            "dhan_ltp_cache.json",
            {
                "timestamp": now,
                "prices": prices,
                "price_timestamps": {symbol: event_at for symbol in symbols},
                "price_received_timestamps": {symbol: now for symbol in symbols},
                "price_timestamp_sources": {symbol: "OFFLINE_FIXTURE_EVENT_TIME" for symbol in symbols},
                "price_timestamp_ambiguous": {symbol: False for symbol in symbols},
                "quotes": quotes,
                "provider_status": "OK",
                "last_provider_success_at": now,
            },
        )
        storage.write_json(
            "market_snapshots.json",
            [
                {
                    "timestamp": now,
                    "price_timestamp": event_at,
                    "prices": prices,
                    "price_timestamps": {symbol: event_at for symbol in symbols},
                    "price_received_timestamps": {symbol: now for symbol in symbols},
                    "price_timestamp_sources": {symbol: "OFFLINE_FIXTURE_EVENT_TIME" for symbol in symbols},
                    "price_timestamp_ambiguous": {symbol: False for symbol in symbols},
                    "quotes": quotes,
                    "provider_status": "OK",
                }
            ],
        )
        return {"provider_status": "OK", "provider_failure_reason": None, "returned_symbols_count": len(prices)}

    monkeypatch.setattr(discovery, "get_dhan_ltp_snapshot", fake_snapshot)
    return calls


def test_full_universe_chunking_and_global_top_30(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path, count=35)
    calls = _mock_ltp(monkeypatch)
    out = discovery.run_discovery(_cfg(nse_discovery_chunk_size=5), paper=True)
    assert calls["n"] == 7
    assert out["total_universe_count"] == 35
    assert out["symbols_scanned"] == 35
    assert out["discovery_complete"] is True
    assert out["final_30_source"] == discovery.FULL_SOURCE
    assert out["final_30_count"] == 30
    assert len(storage.read_json("final_30_candidates.json", {})["symbols"]) == 30
    assert storage.read_json("universe_scan_snapshot.json", {})["final_30_source"] == discovery.FULL_SOURCE


def test_partial_discovery_stops_on_dhan_budget_and_reports_fallback_status(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path, count=20)
    calls = _mock_ltp(monkeypatch, stale_after=1)
    out = discovery.run_discovery(_cfg(nse_discovery_chunk_size=5), paper=True)
    assert calls["n"] == 2
    assert out["discovery_complete"] is False
    assert out["final_30_source"] == discovery.INSUFFICIENT_SOURCE
    assert out["final_30_health"] == "BLOCK_NEW_ORDERS"
    assert storage.read_json("partial_discovery_candidates.json", {})["candidate_count"] < 30
    assert storage.read_json("final_30_candidates.json", {})["final_30_source"] == discovery.INSUFFICIENT_SOURCE
    assert out["symbols_scanned"] == 10
    assert out["provider_status"] == "STALE_CACHE"


def test_cache_fallback_never_locks_final30(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path, count=35)
    calls = _mock_ltp(monkeypatch)
    out = discovery.run_discovery(_cfg(nse_discovery_chunk_size=35), paper=True)
    final_payload = storage.read_json("final_30_candidates.json", {})
    final_payload["provider_status"] = "CACHE_FALLBACK"
    storage.write_json("final_30_candidates.json", final_payload)

    lock = discovery.lock_final_30_for_today(final_payload)
    status = discovery.final_30_lock_status()

    assert calls["n"] == 1
    assert out["final_30_count"] == 30
    assert lock["status"] == "BLOCK_NEW_ORDERS"
    assert status["final_30_lock_status"] == "BLOCK_NEW_ORDERS"
    assert status["runtime_scan_symbols_count"] == 0


def test_partial_discovery_30_ready_is_healthy(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path, count=60)
    _mock_ltp(monkeypatch)
    out = discovery.run_discovery(_cfg(nse_discovery_chunk_size=50, nse_discovery_max_chunks=1), paper=True)
    assert out["discovery_complete"] is False
    assert out["candidate_pool_count"] == 50
    assert out["final_30_count"] == 30
    assert out["final_30_source"] == discovery.PARTIAL_SOURCE
    assert out["final_30_health"] == "HEALTHY"
    assert discovery.final_30_lock_status()["final_30_lock_status"] == "MISSING"


def test_weak_partial_result_does_not_overwrite_previous_healthy_final30(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path, count=12)
    healthy = [{"symbol": f"HEALTHY{idx:02d}", "ltp": 100 + idx} for idx in range(30)]
    storage.write_json(
        "final_30_candidates.json",
        {
            "final_30_source": discovery.FULL_SOURCE,
            "final_30_count": 30,
            "final_30_health": "HEALTHY",
            "symbols": [row["symbol"] for row in healthy],
            "candidates": healthy,
        },
    )
    _mock_ltp(monkeypatch)
    out = discovery.run_discovery(_cfg(nse_discovery_chunk_size=12), paper=True)
    final30 = storage.read_json("final_30_candidates.json", {})
    assert out["candidate_pool_count"] == 12
    assert out["final_30_source"] == discovery.PREVIOUS_HEALTHY_SOURCE
    assert out["weak_partial_prevented_from_overwriting_final30"] is True
    assert final30["final_30_count"] == 30
    assert final30["symbols"][0] == "HEALTHY00"


def test_discovery_resume_continues_from_saved_next_start_index(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path, count=12)
    calls = _mock_ltp(monkeypatch)
    first = discovery.run_discovery(_cfg(nse_discovery_chunk_size=4), paper=True, reset=True, max_chunks=1)
    assert first["symbols_scanned"] == 4
    progress = storage.read_json("market_open_discovery_progress.json", {})
    assert progress["next_start_index"] == 4
    second = discovery.resume_discovery(_cfg(nse_discovery_chunk_size=4), paper=True)
    assert second["symbols_scanned"] == 8
    assert calls["batches"][1] == ["STOCK004", "STOCK005", "STOCK006", "STOCK007"]


def test_learning_cooldown_and_lockout_reduce_or_remove_ranking(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path, count=8)
    _mock_ltp(monkeypatch)
    storage.write_json(
        "learning_symbol_strategy_scorecard.json",
        {
            "pairs": [
                {"symbol": "STOCK007", "active_cooldown": True},
                {"symbol": "STOCK006", "active_lockout": True},
            ]
        },
    )
    out = discovery.run_discovery(_cfg(nse_discovery_chunk_size=8), paper=True)
    symbols = out["final_30_symbols"]
    assert "STOCK006" not in symbols
    assert any(row["symbol"] == "STOCK007" and row["learning_penalty"] > 0 for row in storage.read_json("partial_discovery_candidates.json", {})["candidates"])


def test_runtime_candidates_blocks_partial_final_30_without_operator_lock(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path, count=5)
    storage.write_json(
        "final_30_candidates.json",
        {
            "final_30_source": discovery.PARTIAL_SOURCE,
            "final_30_count": 30,
            "final_30_health": "HEALTHY",
            "symbols": [f"STOCK{idx:03d}" for idx in range(30)],
            "candidates": [{"symbol": f"STOCK{idx:03d}", "ltp": 100 + idx} for idx in range(30)],
        },
    )
    discovery.lock_final_30_for_today(storage.read_json("final_30_candidates.json", {}))
    monkeypatch.setattr(discovery, "scan_universe", lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("fallback scan called")))
    out = discovery.runtime_candidates(_cfg())
    assert out["block_new_orders"] is True
    assert out["final_30_lock_status"] == "BLOCK_NEW_ORDERS"
    assert out["symbols"] == []


def test_runtime_candidates_use_full_discovery_lock_before_batch_scan(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path, count=35)
    storage.write_json(
        "final_30_candidates.json",
        {
            "final_30_source": discovery.FULL_SOURCE,
            "discovery_complete": True,
            "total_universe_count": 35,
            "symbols_scanned": 35,
            "final_30_count": 30,
            "final_30_health": "HEALTHY",
            "symbols": [f"STOCK{idx:03d}" for idx in range(30)],
            "candidates": [{"symbol": f"STOCK{idx:03d}", "ltp": 100 + idx} for idx in range(30)],
        },
    )
    discovery.lock_final_30_for_today(storage.read_json("final_30_candidates.json", {}))
    monkeypatch.setattr(discovery, "scan_universe", lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("fallback scan called")))
    out = discovery.runtime_candidates(_cfg())
    assert out["source"] == discovery.FULL_SOURCE
    assert len(out["symbols"]) == 30
    assert out["final_30_lock_status"] == "LOCKED"


def test_runtime_candidates_blocks_when_discovery_insufficient(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path, count=5)
    storage.write_json("final_30_candidates.json", {"final_30_source": discovery.INSUFFICIENT_SOURCE, "final_30_count": 0, "symbols": [], "candidates": []})
    out = discovery.runtime_candidates(_cfg())
    assert out["source"] == discovery.INSUFFICIENT_SOURCE
    assert out["block_new_orders"] is True
    assert out["candidates"] == []


def test_runtime_candidates_blocks_when_final30_lock_missing(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path, count=35)
    monkeypatch.setattr(discovery, "scan_universe", lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("runtime discovery called")))
    out = discovery.runtime_candidates(_cfg())
    assert out["final_30_lock_status"] == "MISSING"
    assert out["block_new_orders"] is True
    assert out["reason"] == "INSUFFICIENT_MORNING_DISCOVERY_BLOCK_NEW_ORDERS"


def test_ensure_final30_lock_runs_discovery_once_and_creates_lock(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path, count=35)
    calls = _mock_ltp(monkeypatch)
    out = discovery.ensure_final_30_lock(_cfg(nse_discovery_chunk_size=35), paper=True)
    assert out["final_30_lock_status"] == "LOCKED"
    assert out["final_30_count"] == 30
    assert out["discovery_ran"] is True
    assert calls["n"] == 1


def test_morning_orchestration_locks_after_resumed_chunks(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path, count=35)
    calls = _mock_ltp(monkeypatch)
    out = discovery.morning_discovery_orchestration(_cfg(nse_discovery_chunk_size=10), paper=True, timeout_seconds=10, sleep_cap_seconds=0)
    assert out["status"] == "LOCKED"
    assert out["lock"]["final_30_lock_status"] == "LOCKED"
    assert out["lock"]["final_30_count"] == 30
    assert calls["n"] == 4


def test_morning_orchestration_partial_1300_27_blocks_without_fake_lock(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path, count=3595)
    pool = [{"symbol": f"STOCK{idx:03d}", "adjusted_scanner_score": 100 - idx, "scanner_score": 100 - idx} for idx in range(27)]
    storage.write_json(
        "market_open_discovery.json",
        {
            "timestamp": "2026-06-04T09:00:00+00:00",
            "total_universe_count": 3595,
            "symbols_scanned": 1300,
            "scanned_symbols": [f"STOCK{idx:03d}" for idx in range(1300)],
            "candidate_pool_count": 27,
            "candidate_pool": pool,
            "discovery_complete": False,
            "final_30_count": 0,
            "final_30_source": discovery.INSUFFICIENT_SOURCE,
            "provider_status": "STALE_CACHE",
            "dhan_budget_status": "MIN_REFRESH_INTERVAL_ACTIVE",
            "next_allowed_request_time": "2999-01-01T00:00:00+00:00",
        },
    )
    storage.write_json(
        "market_open_discovery_progress.json",
        {
            "total_universe_count": 3595,
            "scanned_symbols_count": 1300,
            "next_start_index": 1300,
            "discovery_complete": False,
            "partial_candidate_count": 27,
            "next_allowed_request_time": "2999-01-01T00:00:00+00:00",
        },
    )
    out = discovery.morning_discovery_orchestration(_cfg(), paper=True, timeout_seconds=0, sleep_cap_seconds=0)
    assert out["status"] == "BLOCK_NEW_ORDERS"
    assert out["symbols_scanned"] == 1300
    assert out["candidate_pool_count"] == 27
    assert discovery.final_30_lock_status()["final_30_lock_status"] == "MISSING"


def test_discovery_keeps_live_flags_and_does_not_call_broker(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path, count=3)
    _mock_ltp(monkeypatch)
    monkeypatch.setattr(broker, "place_order", lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("broker path called")))
    cfg = _cfg()
    out = discovery.run_discovery(cfg, paper=True)
    assert out["status"] == "OK"
    assert cfg.trading_mode == "PAPER"
    assert cfg.allow_live_trading is False
    assert cfg.dhan_live_order_enabled is False
    assert "client" not in str(out)
    assert "token" not in str(out)
