from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from app import storage
import app.api_server as api
import app.strategy_intelligence as si


def _cfg(**kwargs):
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


def _tmp_data(monkeypatch, tmp_path):
    monkeypatch.setattr(storage, "DATA", tmp_path)
    storage.ensure()


def test_registry_and_families(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    _tmp_data(monkeypatch, tmp_path)
    monkeypatch.setattr(si, "load_config", lambda: _cfg())
    reg = si.strategy_registry()
    fam = si.strategy_families()
    assert len(reg["strategies"]) >= 30
    assert len(fam["families"]) >= 8


def test_only_paper_tradable_executable_allowed(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    _tmp_data(monkeypatch, tmp_path)
    monkeypatch.setattr(si, "load_config", lambda: _cfg())
    reg = si.strategy_registry()["strategies"]
    allowed = [r for r in reg if r["allowed_for_candidate_creation"]]
    assert len(allowed) > 0
    assert all(r["status"] == "PAPER_TRADABLE" and r["executable"] for r in allowed)


def test_registry_tolerates_strategy_lab_dict_schema_and_string_rows(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    _tmp_data(monkeypatch, tmp_path)
    monkeypatch.setattr(si, "load_config", lambda: _cfg())
    storage.write_json(
        "strategy_registry.json",
        {
            "as_of": "2026-06-04T00:00:00+00:00",
            "strategies": [
                "PULLBACK_CONFIRMED_MOMENTUM",
                {"hypothesis_id": "RESEARCH_ONLY_TEST", "status": "RESEARCH_ONLY", "enabled_for_paper": False},
            ],
        },
    )

    rows = si.strategy_registry()["strategies"]
    assert any(row.get("strategy_id") == "INTRADAY_MOMENTUM_CONTINUATION" for row in rows)
    assert any(row.get("strategy_id") == "RESEARCH_ONLY_TEST" for row in rows)
    assert si._eligible(["BAD_ROW", {"status": "SPEC_ONLY"}, {"status": "PAPER_TRADABLE", "executable": True, "allowed_for_candidate_creation": True}]) == [
        {"status": "PAPER_TRADABLE", "executable": True, "allowed_for_candidate_creation": True}
    ]


def test_evaluate_no_trade_when_scope_invalid(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    _tmp_data(monkeypatch, tmp_path)
    monkeypatch.setattr(si, "load_config", lambda: _cfg(dhan_exchange_segment="BSE_EQ"))
    out = si.evaluate({"refresh_market_data": True})
    assert out["final_strategy_decision"] == "NO_TRADE"
    assert out["no_trade_reason"] == "SCOPE_VIOLATION_NO_TRADE"


def test_shadow_evaluate_never_creates_order(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    _tmp_data(monkeypatch, tmp_path)
    monkeypatch.setattr(si, "load_config", lambda: _cfg())
    out = si.shadow_evaluate({})
    assert out["paper_order_created"] is False
    assert all(row["result_tag"] == "SHADOW_ONLY_NOT_EXECUTED" for row in out["rows"])


def test_api_routes_present(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    _tmp_data(monkeypatch, tmp_path)
    monkeypatch.setattr(si, "load_config", lambda: _cfg())
    monkeypatch.setattr(api, "load_config", lambda: _cfg())
    assert "strategy_intelligence_enabled" in api.paperclip_strategy_intelligence_status()
    assert "strategies" in api.paperclip_strategy_intelligence_registry()
    assert "families" in api.paperclip_strategy_intelligence_families()
    assert "strategies" in api.paperclip_strategy_intelligence_executable()
    assert "strategies" in api.paperclip_strategy_intelligence_shadow()


def test_evaluate_uses_dynamic_universe(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    _tmp_data(monkeypatch, tmp_path)
    monkeypatch.setattr(si, "load_config", lambda: _cfg(symbols=["RELIANCE"]))
    monkeypatch.setattr(si, "market_status", lambda: {"market_open": True, "session": "OPEN"})
    monkeypatch.setattr(
        si,
        "resolve_dynamic_universe",
        lambda _cfg: {
            "source": "NSE_EQ_DYNAMIC",
            "degraded_universe_mode": False,
            "total_symbols_loaded": 2,
            "stale_data_status": "FRESH",
            "symbols": ["RELIANCE", "INFY"],
            "meta": [{"symbol": "RELIANCE", "ltp_available": True, "liquidity_score": 1000000}, {"symbol": "INFY", "ltp_available": True, "liquidity_score": 900000}],
        },
    )
    storage.write_json(
        "market_snapshots.json",
        [
            {"prices": {"RELIANCE": 100.0, "INFY": 200.0}},
            {"prices": {"RELIANCE": 101.0, "INFY": 201.0}},
            {"prices": {"RELIANCE": 102.0, "INFY": 202.0}},
            {"prices": {"RELIANCE": 103.0, "INFY": 203.0}},
            {"prices": {"RELIANCE": 104.0, "INFY": 204.0}},
        ],
    )
    out = si.evaluate({"refresh_market_data": True})
    assert out["selection_report"]["universe_source"] == "NSE_EQ_DYNAMIC"
    assert out["selection_report"]["universe_size"] == 2


def test_evaluate_no_keyerror_on_insufficient_snapshots(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    _tmp_data(monkeypatch, tmp_path)
    monkeypatch.setattr(si, "load_config", lambda: _cfg(symbols=["RELIANCE"]))
    monkeypatch.setattr(si, "market_status", lambda: {"market_open": True, "session": "OPEN"})
    monkeypatch.setattr(
        si,
        "resolve_dynamic_universe",
        lambda _cfg: {
            "source": "NSE_EQ_DYNAMIC",
            "degraded_universe_mode": False,
            "total_symbols_loaded": 1,
            "stale_data_status": "FRESH",
            "symbols": ["RELIANCE"],
            "meta": [{"symbol": "RELIANCE", "ltp_available": True, "liquidity_score": 1000000}],
        },
    )
    storage.write_json("market_snapshots.json", [{"prices": {"RELIANCE": 100.0}}])
    out = si.evaluate({"refresh_market_data": True})
    assert out["final_strategy_decision"] in {"NO_TRADE", "PROCEED"}


def test_evaluate_tolerates_mixed_string_and_dict_universe_symbols(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    _tmp_data(monkeypatch, tmp_path)
    monkeypatch.setattr(si, "load_config", lambda: _cfg(symbols=["RELIANCE"]))
    monkeypatch.setattr(si, "market_status", lambda: {"market_open": True, "session": "OPEN"})
    monkeypatch.setattr(si, "risk_report", lambda: {"status": "PASS"})
    monkeypatch.setattr(
        si,
        "resolve_dynamic_universe",
        lambda _cfg: {
            "source": "NSE_EQ_DYNAMIC",
            "degraded_universe_mode": False,
            "total_symbols_loaded": 3,
            "stale_data_status": "FRESH",
            "symbols": ["RELIANCE", {"symbol": "INFY"}, None],
            "meta": [
                {"symbol": "RELIANCE", "ltp_available": True, "liquidity_score": 1000000, "data_freshness_status": "FRESH"},
                {"symbol": "INFY", "ltp_available": True, "liquidity_score": 1000000, "data_freshness_status": "FRESH"},
            ],
        },
    )
    storage.write_json(
        "dhan_ltp_cache.json",
        {"prices": {"RELIANCE": 100.0, "INFY": 200.0}, "quotes": {"RELIANCE": {"spread_pct": 0.02}, "INFY": {"spread_pct": 0.02}}},
    )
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
    storage.write_json(
        "dhan_candle_cache.json",
        {
            "RELIANCE": {"candles": rel_candles},
            "INFY": {"candles": inf_candles},
        },
    )

    out = si.evaluate({"refresh_market_data": False})
    assert out["final_strategy_decision"] in {"NO_TRADE", "PROCEED"}
    assert out["selection_report"]["universe_size"] == 2


def test_evaluate_refreshes_snapshot_for_dynamic_universe(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    _tmp_data(monkeypatch, tmp_path)
    monkeypatch.setattr(si, "load_config", lambda: _cfg(data_provider="DHAN"))
    monkeypatch.setattr(si, "market_status", lambda: {"market_open": True, "session": "OPEN"})

    call_count = {"n": 0}

    def _resolve(_cfg):
        call_count["n"] += 1
        if call_count["n"] == 1:
            return {
                "source": "NSE_EQ_DYNAMIC",
                "degraded_universe_mode": False,
                "total_symbols_loaded": 2,
                "stale_data_status": "FRESH",
                "symbols": ["RELIANCE", "INFY"],
                "meta": [{"symbol": "RELIANCE", "ltp_available": False, "liquidity_score": 1000000}, {"symbol": "INFY", "ltp_available": False, "liquidity_score": 900000}],
            }
        return {
            "source": "NSE_EQ_DYNAMIC",
            "degraded_universe_mode": False,
            "total_symbols_loaded": 2,
            "stale_data_status": "FRESH",
            "symbols": ["RELIANCE", "INFY"],
            "meta": [{"symbol": "RELIANCE", "ltp_available": True, "liquidity_score": 1000000}, {"symbol": "INFY", "ltp_available": True, "liquidity_score": 900000}],
        }

    monkeypatch.setattr(si, "resolve_dynamic_universe", _resolve)
    monkeypatch.setattr(si, "get_snapshot", lambda syms: {"source": "DHAN_LTP", "prices": {s: 100.0 for s in syms}})
    storage.write_json(
        "market_snapshots.json",
        [
            {"prices": {"RELIANCE": 100.0, "INFY": 200.0}},
            {"prices": {"RELIANCE": 101.0, "INFY": 201.0}},
            {"prices": {"RELIANCE": 102.0, "INFY": 202.0}},
            {"prices": {"RELIANCE": 103.0, "INFY": 203.0}},
            {"prices": {"RELIANCE": 104.0, "INFY": 204.0}},
        ],
    )

    out = si.evaluate({"refresh_market_data": True})
    assert out["selection_report"]["universe_source"] == "NSE_EQ_DYNAMIC"
    assert call_count["n"] >= 2


def test_no_setup_reports_failed_strategy_condition(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    _tmp_data(monkeypatch, tmp_path)
    monkeypatch.setattr(si, "load_config", lambda: _cfg(symbols=["RELIANCE"]))
    monkeypatch.setattr(si, "market_status", lambda: {"market_open": True, "session": "OPEN"})
    monkeypatch.setattr(si, "risk_report", lambda: {"status": "PASS"})
    now = datetime.now(timezone.utc)
    monkeypatch.setattr(
        si,
        "resolve_dynamic_universe",
        lambda _cfg: {
            "source": "NSE_EQ_DYNAMIC",
            "degraded_universe_mode": False,
            "total_symbols_loaded": 1,
            "stale_data_status": "FRESH",
            "symbols": ["RELIANCE"],
            "meta": [{"symbol": "RELIANCE", "ltp_available": True, "liquidity_score": 1000000, "data_freshness_status": "FRESH", "ltp_timestamp": now.isoformat()}],
        },
    )
    storage.write_json(
        "dhan_ltp_cache.json",
        {
            "prices": {"RELIANCE": 100.0},
            "quotes": {"RELIANCE": {"bid": 99.99, "ask": 100.01, "spread_pct": 0.02}},
            "timestamp": now.isoformat(),
            "price_timestamps": {"RELIANCE": (now - timedelta(seconds=1)).isoformat()},
            "price_received_timestamps": {"RELIANCE": now.isoformat()},
            "price_timestamp_sources": {"RELIANCE": "OFFLINE_FIXTURE_EVENT_TIME"},
            "price_timestamp_ambiguous": {"RELIANCE": False},
        },
    )
    storage.write_json(
        "dhan_candle_cache.json",
        {
            "RELIANCE": {
                "interval": "5minute",
                "candles": [
                    {
                        "timestamp": (now - timedelta(minutes=30 - index * 5)).isoformat(),
                        "interval": "5minute",
                        "open": 100.0,
                        "high": 100.5,
                        "low": 99.5,
                        "close": 100.0,
                        "volume": 50000,
                    }
                    for index in range(5)
                ]
            }
        },
    )

    out = si.evaluate({"refresh_market_data": False})
    diagnostics = out["no_trade_diagnostics"]
    assert out["final_strategy_decision"] == "NO_TRADE"
    assert out["no_trade_reason"] == "NO_STRATEGY_SETUP"
    assert diagnostics["primary_reason"] == "CHANGE_PCT_BELOW_THRESHOLD"
    assert diagnostics["best_rejected_candidate"]["symbol"] == "RELIANCE"
    assert "threshold=45.0" in out["diagnostic_reason"]


def test_risk_status_pass_does_not_apply_strategy_penalty(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    _tmp_data(monkeypatch, tmp_path)
    cfg = _cfg(symbols=["RELIANCE"])
    monkeypatch.setattr(si, "risk_report", lambda: {"risk_status": "PASS", "violations": []})
    storage.write_json(
        "dhan_ltp_cache.json",
        {
            "prices": {"RELIANCE": 108.0},
            "quotes": {"RELIANCE": {"bid": 107.98, "ask": 108.02, "spread_pct": 0.04}},
        },
    )
    storage.write_json(
        "dhan_candle_cache.json",
        {
            "RELIANCE": {
                "candles": [
                    {"close": 100.0, "volume": 50000},
                    {"close": 101.0, "volume": 50000},
                    {"close": 102.0, "volume": 50000},
                    {"close": 103.0, "volume": 50000},
                    {"close": 104.0, "volume": 50000},
                ]
            }
        },
    )
    universe = {
        "symbols": ["RELIANCE"],
        "meta": [{"symbol": "RELIANCE", "ltp_available": True, "liquidity_score": 1000000, "data_freshness_status": "FRESH"}],
    }

    row = si._symbol_scores(cfg, ["RELIANCE"], universe)[0]
    assert row["risk_penalty"] == 0.0


# =============================================================
# CP-3E: Advisory Trade Quality Score v1 integration
# =============================================================


def test_strategy_intelligence_attaches_advisory_trade_quality_no_trade(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    _tmp_data(monkeypatch, tmp_path)
    monkeypatch.setattr(si, "load_config", lambda: _cfg(symbols=["RELIANCE"]))
    monkeypatch.setattr(si, "market_status", lambda: {"market_open": True, "session": "OPEN"})
    monkeypatch.setattr(si, "risk_report", lambda: {"status": "PASS"})
    monkeypatch.setattr(
        si,
        "resolve_dynamic_universe",
        lambda _cfg: {
            "source": "NSE_EQ_DYNAMIC",
            "degraded_universe_mode": False,
            "total_symbols_loaded": 1,
            "stale_data_status": "FRESH",
            "symbols": ["RELIANCE"],
            "meta": [{"symbol": "RELIANCE", "ltp_available": True, "liquidity_score": 1000000, "data_freshness_status": "FRESH", "ltp_timestamp": datetime.now(timezone.utc).isoformat()}],
        },
    )
    storage.write_json(
        "dhan_ltp_cache.json",
        {
            "prices": {"RELIANCE": 100.0},
            "quotes": {"RELIANCE": {"bid": 99.99, "ask": 100.01, "spread_pct": 0.02}},
        },
    )
    storage.write_json(
        "dhan_candle_cache.json",
        {
            "RELIANCE": {
                "candles": [
                    {"open": 100.0, "high": 100.5, "low": 99.5, "close": 100.0, "volume": 50000},
                    {"open": 100.0, "high": 100.5, "low": 99.5, "close": 100.0, "volume": 50000},
                    {"open": 100.0, "high": 100.5, "low": 99.5, "close": 100.0, "volume": 50000},
                    {"open": 100.0, "high": 100.5, "low": 99.5, "close": 100.0, "volume": 50000},
                    {"open": 100.0, "high": 100.5, "low": 99.5, "close": 100.0, "volume": 50000},
                ]
            }
        },
    )

    out = si.evaluate({"refresh_market_data": False})
    assert out["final_strategy_decision"] == "NO_TRADE"
    assert "advisory_trade_quality" in out
    assert isinstance(out["advisory_trade_quality"], dict)
    assert out["advisory_trade_quality"].get("advisory_only") is True


def test_strategy_intelligence_advisory_score_does_not_change_no_trade_decision(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    _tmp_data(monkeypatch, tmp_path)
    monkeypatch.setattr(si, "load_config", lambda: _cfg(symbols=["RELIANCE"]))
    monkeypatch.setattr(si, "market_status", lambda: {"market_open": True, "session": "OPEN"})
    monkeypatch.setattr(
        si,
        "resolve_dynamic_universe",
        lambda _cfg: {
            "source": "NSE_EQ_DYNAMIC",
            "degraded_universe_mode": False,
            "total_symbols_loaded": 1,
            "stale_data_status": "STALE",
            "symbols": ["RELIANCE"],
            "meta": [{"symbol": "RELIANCE", "ltp_available": False, "liquidity_score": 0}],
        },
    )
    out = si.evaluate({"refresh_market_data": False})
    # Decision must remain NO_TRADE regardless of advisory score
    assert out["final_strategy_decision"] == "NO_TRADE"
    # The decision is unchanged by advisory score
    assert "no_trade_reason" in out


def test_strategy_intelligence_advisory_score_does_not_change_approved_candidate(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    _tmp_data(monkeypatch, tmp_path)
    monkeypatch.setattr(si, "load_config", lambda: _cfg(symbols=["RELIANCE"]))
    monkeypatch.setattr(si, "market_status", lambda: {"market_open": True, "session": "OPEN"})
    monkeypatch.setattr(si, "risk_report", lambda: {"status": "PASS"})
    monkeypatch.setattr(
        si,
        "resolve_dynamic_universe",
        lambda _cfg: {
            "source": "NSE_EQ_DYNAMIC",
            "degraded_universe_mode": False,
            "total_symbols_loaded": 1,
            "stale_data_status": "FRESH",
            "symbols": ["RELIANCE"],
            "meta": [{"symbol": "RELIANCE", "ltp_available": True, "liquidity_score": 1000000, "data_freshness_status": "FRESH", "ltp_timestamp": datetime.now(timezone.utc).isoformat()}],
        },
    )
    storage.write_json(
        "dhan_ltp_cache.json",
        {
            "prices": {"RELIANCE": 108.0},
            "quotes": {"RELIANCE": {"bid": 107.98, "ask": 108.02, "spread_pct": 0.02}},
        },
    )
    change_candles = [
        {"open": 100.0, "high": 101.0, "low": 99.0, "close": 100.5, "volume": 50000},
        {"open": 100.5, "high": 101.5, "low": 100.0, "close": 101.0, "volume": 50000},
        {"open": 101.0, "high": 102.0, "low": 100.5, "close": 101.5, "volume": 50000},
        {"open": 101.5, "high": 102.5, "low": 101.0, "close": 102.0, "volume": 50000},
        {"open": 102.0, "high": 108.5, "low": 102.0, "close": 108.0, "volume": 50000},
        {"open": 108.0, "high": 109.0, "low": 107.5, "close": 108.5, "volume": 50000},
    ]
    storage.write_json(
        "dhan_candle_cache.json",
        {
            "RELIANCE": {"candles": change_candles},
        },
    )
    out = si.evaluate({"refresh_market_data": False})
    if out["final_strategy_decision"] == "PROCEED":
        assert "advisory_trade_quality" in out
        assert out["advisory_trade_quality"].get("advisory_only") is True
        assert out["selected_strategy"] is not None
        assert out["selected_symbol"] is not None
    else:
        # May be NO_TRADE due to other gates; verify no decision change
        assert out["final_strategy_decision"] == "NO_TRADE"
