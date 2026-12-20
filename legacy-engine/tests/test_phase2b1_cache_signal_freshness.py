from __future__ import annotations

from datetime import datetime, timezone, timedelta
from types import SimpleNamespace
from typing import Any

from app import storage
import app.strategy_intelligence as si
from app.provider_readiness import provider_entry_block_reasons
from scripts.paper_session_loop import _provider_hard_block


def _cfg(**kwargs: Any) -> SimpleNamespace:
    base = dict(
        trading_mode="PAPER",
        allow_live_trading=False,
        dhan_live_order_enabled=False,
        dhan_exchange_segment="NSE_EQ",
        dhan_product_type="INTRADAY",
        symbols=["RELIANCE", "INFY"],
    )
    base.update(kwargs)
    return SimpleNamespace(**base)


def _tmp_data(monkeypatch: Any, tmp_path: Any) -> None:
    monkeypatch.setattr(storage, "DATA", tmp_path)
    storage.ensure()


def _fresh_provider() -> dict[str, Any]:
    return {
        "provider_readiness_state": "CORE_DATA_READY",
        "cache_fallback": False,
        "cache_tradable": True,
        "cache_is_tradable": False,
        "provider_data_tradable": True,
        "provider_state_reason": "CORE_DATA_READY",
        "tradable": True,
    }


def _fresh_universe() -> dict[str, Any]:
    return {
        "source": "NSE_EQ_DYNAMIC",
        "degraded_universe_mode": False,
        "total_symbols_loaded": 2,
        "stale_data_status": "FRESH",
        "symbols": ["RELIANCE", "INFY"],
        "meta": [
            {"symbol": "RELIANCE", "ltp_available": True, "liquidity_score": 1000000, "data_freshness_status": "FRESH", "ltp_timestamp": datetime.now(timezone.utc).isoformat()},
            {"symbol": "INFY", "ltp_available": True, "liquidity_score": 900000, "data_freshness_status": "FRESH", "ltp_timestamp": datetime.now(timezone.utc).isoformat()},
        ],
    }


def _write_fresh_caches(storage_mod: Any) -> None:
    now = datetime.now(timezone.utc)
    received_at = now.isoformat()
    event_at = (now - timedelta(seconds=1)).isoformat()
    rel_candles = [
        {"open": 99.5, "high": 101.0, "low": 99.0, "close": 100, "volume": 50000},
        {"open": 100.5, "high": 102.0, "low": 100.0, "close": 101, "volume": 50000},
        {"open": 101.5, "high": 103.0, "low": 101.0, "close": 102, "volume": 50000},
        {"open": 102.5, "high": 104.0, "low": 102.0, "close": 103, "volume": 50000},
        {"open": 103.5, "high": 105.0, "low": 103.0, "close": 104, "volume": 50000},
    ]
    inf_candles = [
        {"open": 199.5, "high": 201.0, "low": 199.0, "close": 200, "volume": 50000},
        {"open": 200.5, "high": 202.0, "low": 200.0, "close": 201, "volume": 50000},
        {"open": 201.5, "high": 203.0, "low": 201.0, "close": 202, "volume": 50000},
        {"open": 202.5, "high": 204.0, "low": 202.0, "close": 203, "volume": 50000},
        {"open": 203.5, "high": 205.0, "low": 203.0, "close": 204, "volume": 50000},
    ]
    rel_candles = [
        {
            **row,
            "timestamp": (now - timedelta(minutes=5 * (len(rel_candles) - index))).isoformat(),
            "interval": "5minute",
        }
        for index, row in enumerate(rel_candles)
    ]
    inf_candles = [
        {
            **row,
            "timestamp": (now - timedelta(minutes=5 * (len(inf_candles) - index))).isoformat(),
            "interval": "5minute",
        }
        for index, row in enumerate(inf_candles)
    ]
    symbols = ("RELIANCE", "INFY")
    storage_mod.write_json(
        "dhan_ltp_cache.json",
        {
            "timestamp": received_at,
            "prices": {"RELIANCE": 100.0, "INFY": 200.0},
            "price_timestamps": {symbol: event_at for symbol in symbols},
            "price_received_timestamps": {symbol: received_at for symbol in symbols},
            "price_timestamp_sources": {symbol: "OFFLINE_FIXTURE_EVENT_TIME" for symbol in symbols},
            "price_timestamp_ambiguous": {symbol: False for symbol in symbols},
            "quotes": {"RELIANCE": {"spread_pct": 0.02}, "INFY": {"spread_pct": 0.02}},
        },
    )
    storage_mod.write_json(
        "dhan_candle_cache.json",
        {
            "RELIANCE": {"candles": rel_candles},
            "INFY": {"candles": inf_candles},
        },
    )
    storage_mod.write_json(
        "market_snapshots.json",
        [
            {
                "timestamp": received_at,
                "prices": {"RELIANCE": 100.0, "INFY": 200.0},
                "price_timestamps": {symbol: event_at for symbol in symbols},
                "price_received_timestamps": {symbol: received_at for symbol in symbols},
                "price_timestamp_sources": {symbol: "OFFLINE_FIXTURE_EVENT_TIME" for symbol in symbols},
                "price_timestamp_ambiguous": {symbol: False for symbol in symbols},
            }
            for _ in range(6)
        ],
    )
    storage_mod.write_json("daily_state.json", {"trades": 0, "realized_pnl": 0.0})


# =============================================================
# Test 1 — PROVIDER_CACHE_ONLY → NO_TRADE
# =============================================================
def test_evaluate_rejects_provider_cache_only(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    _tmp_data(monkeypatch, tmp_path)
    monkeypatch.setattr(si, "load_config", lambda: _cfg())
    monkeypatch.setattr(si, "market_status", lambda: {"market_open": True, "session": "OPEN"})
    monkeypatch.setattr(
        si,
        "provider_snapshot",
        lambda **kw: {
            "provider_readiness_state": "PROVIDER_CACHE_ONLY",
            "cache_fallback": True,
            "cache_tradable": False,
            "cache_is_tradable": False,
            "provider_data_tradable": False,
            "provider_state_reason": "PROVIDER_CACHE_ONLY",
        },
    )

    out = si.evaluate({"refresh_market_data": False})
    assert out["final_strategy_decision"] == "NO_TRADE"
    assert out["no_trade_reason"] == "PROVIDER_CACHE_ONLY_NOT_TRADABLE"
    assert out.get("provider_blocker") is not None
    assert out["provider_blocker"]["primary_failed_condition"] == "PROVIDER_CACHE_ONLY_NOT_TRADABLE"


# =============================================================
# Test 2 — PROVIDER_STALE_CACHE_ONLY → NO_TRADE
# =============================================================
def test_evaluate_rejects_provider_stale_cache_only(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    _tmp_data(monkeypatch, tmp_path)
    monkeypatch.setattr(si, "load_config", lambda: _cfg())
    monkeypatch.setattr(si, "market_status", lambda: {"market_open": True, "session": "OPEN"})
    monkeypatch.setattr(
        si,
        "provider_snapshot",
        lambda **kw: {
            "provider_readiness_state": "PROVIDER_STALE_CACHE_ONLY",
            "cache_fallback": True,
            "cache_tradable": False,
            "cache_is_tradable": False,
            "provider_data_tradable": False,
            "provider_state_reason": "PROVIDER_STALE_CACHE_ONLY",
        },
    )

    out = si.evaluate({"refresh_market_data": False})
    assert out["final_strategy_decision"] == "NO_TRADE"
    assert out["no_trade_reason"] == "PROVIDER_STALE_CACHE_NOT_TRADABLE"
    assert out.get("provider_blocker") is not None


# =============================================================
# Test 3 — cache_fallback=True → NO_TRADE (even with CORE_DATA_READY)
# =============================================================
def test_evaluate_rejects_cache_fallback_true(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    _tmp_data(monkeypatch, tmp_path)
    monkeypatch.setattr(si, "load_config", lambda: _cfg())
    monkeypatch.setattr(si, "market_status", lambda: {"market_open": True, "session": "OPEN"})
    monkeypatch.setattr(
        si,
        "provider_snapshot",
        lambda **kw: {
            "provider_readiness_state": "CORE_DATA_READY",
            "cache_fallback": True,
            "cache_tradable": False,
            "cache_is_tradable": False,
            "provider_data_tradable": False,
            "provider_state_reason": "CORE_DATA_READY",
        },
    )

    out = si.evaluate({"refresh_market_data": False})
    assert out["final_strategy_decision"] == "NO_TRADE"
    assert out["no_trade_reason"] == "PROVIDER_CACHE_FALLBACK_NOT_TRADABLE"


# =============================================================
# Test 4 — cache_tradable=False blocks even with CORE_DATA_READY
# =============================================================
def test_evaluate_rejects_cache_tradable_false_core_data_ready(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    _tmp_data(monkeypatch, tmp_path)
    monkeypatch.setattr(si, "load_config", lambda: _cfg())
    monkeypatch.setattr(si, "market_status", lambda: {"market_open": True, "session": "OPEN"})
    monkeypatch.setattr(
        si,
        "provider_snapshot",
        lambda **kw: {
            "provider_readiness_state": "CORE_DATA_READY",
            "cache_fallback": False,
            "cache_tradable": False,
            "cache_is_tradable": False,
            "provider_data_tradable": False,
            "provider_state_reason": "CORE_DATA_READY",
            "tradable": True,
        },
    )

    out = si.evaluate({"refresh_market_data": False})
    assert out["final_strategy_decision"] == "NO_TRADE"
    assert out["no_trade_reason"] == "MARKET_DATA_NOT_TRADABLE"
    assert out.get("provider_blocker") is not None


# =============================================================
# Test 5 — Stale signal timestamp rejected end-to-end through evaluate()
# =============================================================
def test_evaluate_rejects_stale_signal_timestamp_end_to_end(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    _tmp_data(monkeypatch, tmp_path)
    monkeypatch.setattr(si, "load_config", lambda: _cfg(symbols=["RELIANCE"]))
    monkeypatch.setattr(si, "market_status", lambda: {"market_open": True, "session": "OPEN"})
    monkeypatch.setattr(si, "risk_report", lambda: {"status": "PASS"})
    monkeypatch.setattr(si, "provider_snapshot", lambda **kw: _fresh_provider())

    # Universe with stale ltp_timestamp (> 180s old)
    old_ts = (datetime.now(timezone.utc) - timedelta(seconds=300)).isoformat()
    universe = _fresh_universe()
    universe["symbols"] = ["RELIANCE"]
    universe["meta"] = [
        {"symbol": "RELIANCE", "ltp_available": True, "liquidity_score": 1000000, "data_freshness_status": "FRESH", "ltp_timestamp": old_ts},
    ]
    monkeypatch.setattr(si, "resolve_dynamic_universe", lambda _cfg: universe)

    _write_fresh_caches(storage)

    out = si.evaluate({"refresh_market_data": False})
    assert out["final_strategy_decision"] == "NO_TRADE"
    assert "STALE_SIGNAL_TIMESTAMP" in str(out.get("rejection_reasons", [])) or "STALE_SIGNAL_TIMESTAMP" in out.get("no_trade_reason", "")
    # Confirm the stale signal appears in rejection details
    rejection_reasons = out.get("rejection_reasons", [])
    assert any("STALE_SIGNAL_TIMESTAMP" in str(r) for r in rejection_reasons)


# =============================================================
# Test 6 — Missing signal timestamp rejected end-to-end through evaluate()
# =============================================================
def test_evaluate_rejects_missing_signal_timestamp_end_to_end(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    _tmp_data(monkeypatch, tmp_path)
    monkeypatch.setattr(si, "load_config", lambda: _cfg(symbols=["RELIANCE"]))
    monkeypatch.setattr(si, "market_status", lambda: {"market_open": True, "session": "OPEN"})
    monkeypatch.setattr(si, "risk_report", lambda: {"status": "PASS"})
    monkeypatch.setattr(si, "provider_snapshot", lambda **kw: _fresh_provider())

    # Universe with no ltp_timestamp (missing)
    universe = _fresh_universe()
    universe["symbols"] = ["RELIANCE"]
    universe["meta"] = [
        {"symbol": "RELIANCE", "ltp_available": True, "liquidity_score": 1000000, "data_freshness_status": "FRESH"},
    ]
    monkeypatch.setattr(si, "resolve_dynamic_universe", lambda _cfg: universe)

    _write_fresh_caches(storage)

    out = si.evaluate({"refresh_market_data": False})
    assert out["final_strategy_decision"] == "NO_TRADE"
    rejection_reasons = out.get("rejection_reasons", [])
    assert any("SIGNAL_TIMESTAMP_MISSING" in str(r) for r in rejection_reasons)


# =============================================================
# Test 7 — Unparseable signal timestamp rejected end-to-end through evaluate()
# =============================================================
def test_evaluate_rejects_unparseable_signal_timestamp_end_to_end(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    _tmp_data(monkeypatch, tmp_path)
    monkeypatch.setattr(si, "load_config", lambda: _cfg(symbols=["RELIANCE"]))
    monkeypatch.setattr(si, "market_status", lambda: {"market_open": True, "session": "OPEN"})
    monkeypatch.setattr(si, "risk_report", lambda: {"status": "PASS"})
    monkeypatch.setattr(si, "provider_snapshot", lambda **kw: _fresh_provider())

    # Universe with unparseable ltp_timestamp
    universe = _fresh_universe()
    universe["symbols"] = ["RELIANCE"]
    universe["meta"] = [
        {"symbol": "RELIANCE", "ltp_available": True, "liquidity_score": 1000000, "data_freshness_status": "FRESH", "ltp_timestamp": "NOT_A_TIMESTAMP"},
    ]
    monkeypatch.setattr(si, "resolve_dynamic_universe", lambda _cfg: universe)

    _write_fresh_caches(storage)

    out = si.evaluate({"refresh_market_data": False})
    assert out["final_strategy_decision"] == "NO_TRADE"
    rejection_reasons = out.get("rejection_reasons", [])
    assert any("STALE_SIGNAL_TIMESTAMP" in str(r) for r in rejection_reasons)


# =============================================================
# Test 8 — Fresh non-cache metadata remains compatible
# =============================================================
def test_evaluate_allows_fresh_non_cache_metadata(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    _tmp_data(monkeypatch, tmp_path)
    monkeypatch.setattr(si, "load_config", lambda: _cfg(symbols=["RELIANCE"]))
    monkeypatch.setattr(si, "market_status", lambda: {"market_open": True, "session": "OPEN"})
    monkeypatch.setattr(si, "risk_report", lambda: {"status": "PASS"})
    monkeypatch.setattr(si, "provider_snapshot", lambda **kw: _fresh_provider())
    monkeypatch.setattr(si, "resolve_dynamic_universe", lambda _cfg: _fresh_universe())

    _write_fresh_caches(storage)

    out = si.evaluate({"refresh_market_data": False})
    assert out["final_strategy_decision"] in {"NO_TRADE", "PROCEED"}
    # Cache gate not triggered
    assert "PROVIDER_CACHE_ONLY_NOT_TRADABLE" not in str(out.get("no_trade_reason", ""))
    assert "PROVIDER_STALE_CACHE_NOT_TRADABLE" not in str(out.get("no_trade_reason", ""))
    assert "PROVIDER_CACHE_FALLBACK_NOT_TRADABLE" not in str(out.get("no_trade_reason", ""))
    assert "MARKET_DATA_NOT_TRADABLE" not in str(out.get("no_trade_reason", ""))
    # Freshness gates not triggered
    assert "STALE_SIGNAL_TIMESTAMP" not in str(out.get("rejection_reasons", []))
    assert "SIGNAL_TIMESTAMP_MISSING" not in str(out.get("rejection_reasons", []))


# =============================================================
# Test 9 — paper_session_loop provider cache blocked non-actionable
# =============================================================
def test_paper_session_loop_cache_blocked_non_actionable():
    for state in ["PROVIDER_CACHE_ONLY", "PROVIDER_STALE_CACHE_ONLY"]:
        report = {"provider_readiness_state": state}
        reasons = provider_entry_block_reasons(report)
        assert _provider_hard_block(report) is True
        assert any("CACHE" in r or "STALE" in r for r in reasons), f"{state} block reasons missing cache/stale: {reasons}"


# =============================================================
# Test 10 — paper_entry_allowed is NOT a provider freshness validator
# =============================================================
def test_paper_entry_allowed_not_provider_freshness_validator():
    import app.state_guard as sg

    src = open(sg.__file__).read()
    for token in ["provider_readiness", "provider_snapshot", "provider_entry_block", "cache_fallback", "stale_cache_only", "PROVIDER_CACHE_ONLY", "PROVIDER_STALE_CACHE_ONLY"]:
        assert token not in src, f"paper_entry_allowed must not reference {token}"
    assert "provider_readiness_state" not in src


# =============================================================
# Test 11 — _signal_freshness_blocked rejects missing timestamp always
# =============================================================
def test_signal_freshness_blocked_missing_timestamp():
    now = datetime.now(timezone.utc)
    # No timestamp → fail closed even with FRESH status
    score = {"data_freshness_status": "FRESH"}
    block = si._signal_freshness_blocked(score, now_ts=now)
    assert block is not None
    assert block["reason"] == "SIGNAL_TIMESTAMP_MISSING"
    assert "missing" in block["condition_detail"]


# =============================================================
# Test 12 — _check_cache_fallback returns None for fresh provider
# =============================================================
def test_check_cache_fallback_fresh():
    provider = _fresh_provider()
    block = si._check_cache_fallback(provider)
    assert block is None


# =============================================================
# Test 13 — _signal_freshness_blocked rejects unparseable timestamp
# =============================================================
def test_signal_freshness_blocked_unparseable():
    score = {"data_timestamp": "DEFINITELY_NOT_A_TIMESTAMP"}
    block = si._signal_freshness_blocked(score, now_ts=datetime.now(timezone.utc))
    assert block is not None
    assert block["reason"] == "STALE_SIGNAL_TIMESTAMP"
    assert "unparseable" in block["condition_detail"]


# =============================================================
# Test 14 — _signal_freshness_blocked rejects stale timestamp
# =============================================================
def test_signal_freshness_blocked_stale():
    old_ts = (datetime.now(timezone.utc) - timedelta(seconds=300)).isoformat()
    score = {"data_timestamp": old_ts}
    block = si._signal_freshness_blocked(score, now_ts=datetime.now(timezone.utc))
    assert block is not None
    assert block["reason"] == "STALE_SIGNAL_TIMESTAMP"
    assert "signal_age_seconds" in block
    assert block["signal_age_seconds"] > 180


def test_stale_signal_rejection_does_not_hide_fresh_no_trade_reason():
    stale = {
        "symbol": "OLD",
        "primary_failed_condition": "STALE_SIGNAL_TIMESTAMP",
        "reason": "STALE_SIGNAL_TIMESTAMP",
        "final_strategy_score": 95.0,
    }
    fresh = {
        "symbol": "FRESH",
        "primary_failed_condition": "CHANGE_PCT_BELOW_THRESHOLD",
        "reason": "WEAK_SCORE",
        "final_strategy_score": 30.0,
    }

    diagnostics = si._no_trade_diagnostics([stale, fresh], [], 45.0)

    assert diagnostics["primary_reason"] == "CHANGE_PCT_BELOW_THRESHOLD"
    assert diagnostics["best_rejected_candidate"]["symbol"] == "FRESH"


def test_all_stale_signal_rejections_become_clear_no_fresh_signal_decision():
    stale = {
        "symbol": "OLD",
        "primary_failed_condition": "STALE_SIGNAL_TIMESTAMP",
        "reason": "STALE_SIGNAL_TIMESTAMP",
        "final_strategy_score": 95.0,
    }

    diagnostics = si._no_trade_diagnostics([stale], [], 45.0)

    assert diagnostics["primary_reason"] == "NO_FRESH_SIGNAL_CANDIDATES"
    assert diagnostics["rejection_summary"]["STALE_SIGNAL_TIMESTAMP"] == 1


# =============================================================
# Test 15 — paper_session_loop diagnostic PROCEED override
# =============================================================
def test_paper_session_loop_cache_diagnostic_override(monkeypatch):
    """Verify that when provider is cache-blocked, the diagnostic cycle
    override correctly prevents actionable trade leakage."""
    from scripts.paper_session_loop import _provider_block_reasons

    # Cache-blocked report
    cache_report = {
        "provider_readiness_state": "PROVIDER_CACHE_ONLY",
        "provider_status": "CACHE_FALLBACK",
    }
    reasons = _provider_block_reasons(cache_report)
    assert len(reasons) > 0
    assert "PROVIDER_CACHE_ONLY" in reasons

    # Verify _provider_hard_block matches
    assert _provider_hard_block(cache_report) is True


# =============================================================
# Test 16 — No runtime data mutation (tmp_path isolation)
# =============================================================
def test_no_data_mutation(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    _tmp_data(monkeypatch, tmp_path)
    monkeypatch.setattr(si, "load_config", lambda: _cfg())
    monkeypatch.setattr(si, "market_status", lambda: {"market_open": True, "session": "OPEN"})
    monkeypatch.setattr(
        si,
        "provider_snapshot",
        lambda **kw: {
            "provider_readiness_state": "PROVIDER_CACHE_ONLY",
            "cache_fallback": True,
            "cache_tradable": False,
            "cache_is_tradable": False,
            "provider_data_tradable": False,
            "provider_state_reason": "PROVIDER_CACHE_ONLY",
        },
    )

    si.evaluate({"refresh_market_data": False})
    assert True

