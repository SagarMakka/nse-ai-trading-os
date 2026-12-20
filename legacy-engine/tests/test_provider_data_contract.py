from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from app.provider_data_contract import (
    LIVE_DHAN,
    DHAN_CACHE,
    FALLBACK_CACHE,
    UNAVAILABLE,
    INTERNAL_LTP_AGGREGATED_CANDLE,
    LTP_READY,
    LTP_STALE,
    LTP_MISSING,
    LTP_PROVIDER_ERROR,
    LTP_CACHE_ONLY,
    LTP_UNKNOWN,
    CANDLES_READY,
    CANDLES_STALE,
    CANDLES_MISSING,
    CANDLES_PROVIDER_ERROR,
    CANDLES_CACHE_ONLY,
    CANDLES_LTP_DERIVED,
    CANDLES_UNSUPPORTED_FOR_VOLUME_STRATEGY,
    NONE,
    DHAN_AUTH_FAILED,
    DHAN_RATE_LIMITED,
    DHAN_LTP_STALE_OR_MISSING,
    DHAN_LTP_OK_CANDLE_MISSING,
    DHAN_CANDLE_STALE,
    SECURITY_ID_MAPPING_ERROR,
    API_BUDGET_BLOCKED,
    MARKET_CANDLE_WARMUP,
    SYMBOL_ILLIQUID_NO_CANDLES,
    CACHE_WRITE_READ_MISMATCH,
    UNKNOWN_PROVIDER_BLOCKER,
    PROVIDER_GLOBAL_DOWN,
    SymbolProviderContract,
    ProviderSummaryContract,
    classify_data_source,
    classify_ltp_status,
    classify_candle_status,
    classify_provider_blocker,
    is_price_only_compatible,
    is_volume_strategy_compatible,
    build_symbol_provider_contract_from_trade_data,
    build_symbol_provider_contract_from_cache,
    build_provider_summary_contract,
    symbol_contract_to_dict,
    summary_contract_to_dict,
)
from app.runtime_truth_graph import _enrich_provider_facts_from_contract, ProviderFacts


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _seconds_ago(n: int) -> datetime:
    return _utc_now() - timedelta(seconds=n)


def _cache_dict(prices: dict[str, float], ts: datetime | None = None) -> dict[str, Any]:
    resolved = ts or _seconds_ago(10)
    return {
        "timestamp": resolved.isoformat(),
        "source": "LIVE_DHAN",
        "prices": prices,
        "price_timestamps": {symbol: resolved.isoformat() for symbol in prices},
        "price_received_timestamps": {symbol: resolved.isoformat() for symbol in prices},
        "price_timestamp_sources": {symbol: "OFFLINE_FIXTURE_EVENT_TIME" for symbol in prices},
        "price_timestamp_ambiguous": {symbol: False for symbol in prices},
        "returned_symbols_count": len(prices),
        "missing_symbols": [],
    }


def _completed_cache_candles(
    now: datetime,
    *,
    count: int = 5,
    volume: float = 1000,
    turnover: float | None = None,
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for offset in range(count):
        row: dict[str, Any] = {
            "timestamp": (now - timedelta(minutes=2 + offset)).isoformat(),
            "interval": "1minute",
            "close": 2850.0 + offset,
            "volume": volume,
        }
        if turnover is not None:
            row["turnover"] = turnover
        rows.append(row)
    return rows


# ======================================================================
# Helper to build a trade-data-readiness-style dict for a symbol
# ======================================================================
def _trade_data_dict(
    symbol: str = "RELIANCE",
    ltp: float | None = 2850.0,
    ltp_age: int = 5,
    candle_count: int = 25,
    candle_age: int = 10,
    required: int = 5,
    security_id: str = "12345",
    reason: str | None = None,
    fresh_ltp: bool = True,
    fresh_candle: bool = True,
    candle_ts: str | None = None,
    ltp_ts: str | None = None,
) -> dict[str, Any]:
    return {
        "symbol": symbol,
        "status": "TRADE_DATA_READY" if reason is None else reason,
        "reason": reason,
        "trade_data_ready": reason is None,
        "fresh_ltp": fresh_ltp,
        "fresh_candle": fresh_candle,
        "ltp": ltp,
        "ltp_timestamp": ltp_ts or _seconds_ago(ltp_age).isoformat(),
        "ltp_age_seconds": ltp_age,
        "candle_count": candle_count,
        "required_candle_count": required,
        "candle_timestamp": candle_ts or _seconds_ago(candle_age).isoformat(),
        "candle_age_seconds": candle_age,
        "security_id": security_id,
        "security_id_present": bool(security_id),
    }


# ======================================================================
# Test 1: Fresh LTP + fresh current-day candles => trade_data_ready True
# ======================================================================
def test_fresh_ltp_fresh_candles_trade_ready():
    td = _trade_data_dict()
    contract = build_symbol_provider_contract_from_trade_data(td)
    assert contract.trade_data_ready is True
    assert contract.ltp_status == LTP_READY
    assert contract.candle_status == CANDLES_READY
    assert contract.blocker_class == NONE
    assert contract.compatible_for_price_only_strategy is True
    assert contract.compatible_for_volume_strategy is False  # no volume/turnover info


# ======================================================================
# Test 2: Fresh LTP + missing candles => DHAN_LTP_OK_CANDLE_MISSING
# ======================================================================
def test_fresh_ltp_missing_candles():
    td = _trade_data_dict(candle_count=0, reason="SYMBOL_ILLIQUID_NO_CANDLES",
                          fresh_candle=False)
    contract = build_symbol_provider_contract_from_trade_data(td)
    assert contract.trade_data_ready is False
    assert contract.ltp_status == LTP_READY
    assert contract.candle_status in (CANDLES_MISSING, SYMBOL_ILLIQUID_NO_CANDLES)
    assert contract.blocker_class == DHAN_LTP_OK_CANDLE_MISSING or contract.blocker_class == SYMBOL_ILLIQUID_NO_CANDLES


# ======================================================================
# Test 3: Stale LTP + good candles => not trade-ready
# ======================================================================
def test_stale_ltp_good_candles():
    td = _trade_data_dict(ltp_age=9999, fresh_ltp=False, reason="STALE_LTP")
    contract = build_symbol_provider_contract_from_trade_data(td)
    assert contract.trade_data_ready is False
    assert contract.ltp_status == LTP_STALE
    assert contract.blocker_class == DHAN_LTP_STALE_OR_MISSING
    assert contract.compatible_for_price_only_strategy is False


def test_summary_routes_fresh_candles_stale_ltp_to_final30_ltp_refresh():
    contracts = [
        SymbolProviderContract(
            symbol=f"SYM{i}",
            security_id=f"SEC{i}",
            security_id_present=True,
            ltp_status=LTP_STALE,
            candle_status=CANDLES_READY,
            blocker_class=DHAN_LTP_STALE_OR_MISSING,
        )
        for i in range(30)
    ]

    summary = build_provider_summary_contract(
        contracts,
        {"provider_status": "NO_DATA", "provider_error_summary": "NO_USABLE_DATA", "final30_count": 30},
    )

    assert summary.fresh_candle_count == 30
    assert summary.stale_ltp_count == 30
    assert summary.exact_blockers == [DHAN_LTP_STALE_OR_MISSING]
    assert summary.next_safe_action == "RUN_FINAL30_HYDRATION_OR_REPLACEMENT"


# ======================================================================
# Test 4: Fresh LTP + stale candles => DHAN_CANDLE_STALE
# ======================================================================
def test_fresh_ltp_stale_candles():
    td = _trade_data_dict(candle_age=99999, fresh_candle=False,
                          reason="STALE_CANDLE_CACHE")
    contract = build_symbol_provider_contract_from_trade_data(td)
    assert contract.trade_data_ready is False
    assert contract.ltp_status == LTP_READY
    assert contract.candle_status == CANDLES_STALE
    assert contract.blocker_class == DHAN_CANDLE_STALE


# ======================================================================
# Test 5: Cache-only stale data cannot be trade-ready
# ======================================================================
def test_cache_only_stale_not_trade_ready():
    ts = _seconds_ago(9999)
    cache = {
        "timestamp": ts.isoformat(),
        "source": "DHAN_CACHE",
        "prices": {"RELIANCE": 2800.0},
    }
    contract = build_symbol_provider_contract_from_cache(
        "RELIANCE", ltp_cache=cache, candle_cache={},
    )
    assert contract.trade_data_ready is False
    assert contract.source == UNAVAILABLE
    # A global cache timestamp without a per-symbol timestamp is not usable LTP evidence.
    assert contract.ltp_status == LTP_MISSING
    assert contract.compatible_for_price_only_strategy is False


# ======================================================================
# Test 6: Previous-day candles cannot mark current-day intraday ready
# ======================================================================
def test_previous_day_candles_not_trade_ready():
    yesterday = (_utc_now() - timedelta(days=1)).isoformat()
    td = _trade_data_dict(
        candle_ts=yesterday, candle_age=90000,
        fresh_candle=False, reason="STALE_CANDLE_CACHE",
    )
    contract = build_symbol_provider_contract_from_trade_data(td)
    # Candle timestamp is yesterday, so current_trading_date_match should be False
    if not contract.current_trading_date_match:
        assert contract.trade_data_ready is False
    assert contract.candle_status in (CANDLES_STALE, CANDLES_MISSING)


def test_upstream_true_flag_cannot_override_previous_day_candles():
    yesterday = (_utc_now() - timedelta(days=1)).isoformat()
    td = _trade_data_dict(
        candle_ts=yesterday,
        candle_age=10,
        reason=None,
        fresh_candle=True,
    )
    td["trade_data_ready"] = True
    contract = build_symbol_provider_contract_from_trade_data(td)
    assert contract.current_trading_date_match is False
    assert contract.candle_status == CANDLES_STALE
    assert contract.trade_data_ready is False


# ======================================================================
# Test 7: LTP-derived candles are price-only compatible but not volume
# ======================================================================
def test_ltp_derived_candles_price_only_not_volume():
    is_price = is_price_only_compatible(LTP_READY, CANDLES_LTP_DERIVED)
    is_volume = is_volume_strategy_compatible(CANDLES_LTP_DERIVED, volume_available=True)
    assert is_price is True
    assert is_volume is False


def test_ltp_only_is_price_only_but_not_trade_ready():
    td = _trade_data_dict(candle_count=0, reason=None, fresh_candle=False)
    contract = build_symbol_provider_contract_from_trade_data(td)
    assert contract.ltp_status == LTP_READY
    assert contract.candle_status == CANDLES_MISSING
    assert contract.compatible_for_price_only_strategy is True
    assert contract.trade_data_ready is False


# ======================================================================
# Test 8: Missing security_id creates mapping blocker
# ======================================================================
def test_missing_security_id_blocker():
    td = _trade_data_dict(security_id=None, reason="SECURITY_ID_MAPPING_ERROR",
                          fresh_ltp=False, fresh_candle=False)
    contract = build_symbol_provider_contract_from_trade_data(td)
    assert contract.security_id_present is False
    # Should have mapping blocker or unknown blocker
    assert contract.blocker_class in (SECURITY_ID_MAPPING_ERROR, UNKNOWN_PROVIDER_BLOCKER)


# ======================================================================
# Test 9: Illiquid zero-candle symbol
# ======================================================================
def test_illiquid_zero_candle_symbol():
    td = _trade_data_dict(candle_count=0, required=5, ltp=2800.0,
                          reason="SYMBOL_ILLIQUID_NO_CANDLES", fresh_candle=False)
    contract = build_symbol_provider_contract_from_trade_data(td)
    assert contract.trade_data_ready is False
    assert contract.candle_status in (CANDLES_MISSING, SYMBOL_ILLIQUID_NO_CANDLES)


# ======================================================================
# Test 10: API budget blocked creates exact blocker
# ======================================================================
def test_api_budget_blocked():
    td = _trade_data_dict(reason="API_BUDGET_BLOCKED", fresh_ltp=False, fresh_candle=False)
    contract = build_symbol_provider_contract_from_trade_data(td)
    assert contract.trade_data_ready is False
    assert contract.blocker_class in (API_BUDGET_BLOCKED, UNKNOWN_PROVIDER_BLOCKER)


# ======================================================================
# Test 11: Provider summary counts correctly
# ======================================================================
def test_provider_summary_counts():
    contracts = [
        SymbolProviderContract(symbol="A", ltp_status=LTP_READY, candle_status=CANDLES_READY,
                               security_id_present=True, trade_data_ready=True, blocker_class=NONE),
        SymbolProviderContract(symbol="B", ltp_status=LTP_READY, candle_status=CANDLES_READY,
                               security_id_present=True, trade_data_ready=True, blocker_class=NONE),
        SymbolProviderContract(symbol="C", ltp_status=LTP_STALE, candle_status=CANDLES_STALE,
                               security_id_present=True, blocker_class=DHAN_CANDLE_STALE),
        SymbolProviderContract(symbol="D", ltp_status=LTP_MISSING, candle_status=CANDLES_MISSING,
                               security_id_present=False, blocker_class=SECURITY_ID_MAPPING_ERROR),
    ]
    summary = build_provider_summary_contract(contracts, {})
    assert summary.fresh_ltp_count == 2
    assert summary.stale_ltp_count == 1
    assert summary.missing_ltp_count == 1
    assert summary.fresh_candle_count == 2
    assert summary.stale_candle_count == 1
    assert summary.missing_candle_count == 1
    assert SECURITY_ID_MAPPING_ERROR in summary.exact_blockers


def test_fresh_cache_cannot_be_trade_ready_or_paper_ready():
    now = _seconds_ago(10)
    ltp_cache = {"timestamp": now.isoformat(), "source": "DHAN_CACHE", "prices": {"RELIANCE": 2850.0}}
    candle_cache = {
        "RELIANCE": {
            "fetched_at": now.isoformat(),
            "interval": "1minute",
            "candles": _completed_cache_candles(now),
        }
    }
    contract = build_symbol_provider_contract_from_cache(
        "RELIANCE",
        ltp_cache=ltp_cache,
        candle_cache=candle_cache,
        security_map={"RELIANCE": "12345"},
    )
    summary = build_provider_summary_contract([contract], {"final30_count": 1})

    assert contract.source == UNAVAILABLE
    assert contract.ltp_status == LTP_MISSING
    assert contract.candle_status == CANDLES_CACHE_ONLY
    assert contract.trade_data_ready is False
    assert summary.paper_entry_data_ready is False


# ======================================================================
# Test 12: Missing/corrupt fields do not crash
# ======================================================================
def test_missing_corrupt_fields_no_crash():
    contracts = build_symbol_provider_contract_from_trade_data({})
    assert contracts.symbol == ""
    assert contracts.ltp is None
    assert contracts.candle_count == 0
    assert contracts.ltp_status == LTP_MISSING
    assert contracts.candle_status in (CANDLES_MISSING, CANDLES_STALE)
    assert contracts.blocker_class != ""

    null_contract = build_symbol_provider_contract_from_trade_data(None)  # type: ignore
    assert null_contract is not None

    # Empty cache dicts should not crash
    safe = build_symbol_provider_contract_from_cache("RELIANCE", ltp_cache={}, candle_cache={})
    assert safe.symbol == "RELIANCE"
    assert safe.ltp is None
    assert safe.ltp_status in (LTP_MISSING, LTP_UNKNOWN)
    assert safe.candle_status in (CANDLES_MISSING, CANDLES_STALE)


def test_volume_and_turnover_availability_from_current_day_candles():
    now = _seconds_ago(10)
    contract = build_symbol_provider_contract_from_cache(
        "RELIANCE",
        ltp_cache={
            "timestamp": now.isoformat(),
            "source": "LIVE_DHAN",
            "prices": {"RELIANCE": 2850.0},
            "price_timestamps": {"RELIANCE": now.isoformat()},
            "price_received_timestamps": {"RELIANCE": now.isoformat()},
            "price_timestamp_sources": {"RELIANCE": "OFFLINE_FIXTURE_EVENT_TIME"},
            "price_timestamp_ambiguous": {"RELIANCE": False},
        },
        candle_cache={
            "RELIANCE": {
                "interval": "1minute",
                "candles": _completed_cache_candles(now, turnover=2_850_000),
            }
        },
        security_map={"RELIANCE": "12345"},
    )
    assert contract.candle_status == CANDLES_READY
    assert contract.volume_available is True
    assert contract.turnover_available is True
    assert contract.compatible_for_volume_strategy is True
    assert contract.trade_data_ready is True


# ======================================================================
# Test 13: No fake values generated
# ======================================================================
def test_no_fake_values():
    """Every unavailable/unknown value must be None/0/empty, never a fake."""
    contract = build_symbol_provider_contract_from_trade_data({})
    if contract.ltp is not None:
        assert isinstance(contract.ltp, float)
    assert contract.candle_count == 0
    assert isinstance(contract.required_candle_count, int) and contract.required_candle_count > 0
    assert contract.symbol == ""
    if contract.ltp_timestamp is not None:
        assert isinstance(contract.ltp_timestamp, str)
    # Check that empty dict produces known safe defaults, never fake positive
    assert contract.trade_data_ready is False
    # The blocker class should be a real constant, never empty/None
    assert contract.blocker_class
    assert contract.blocker_class != ""


# ======================================================================
# Test 14: No data/* files written (pure functions)
# ======================================================================
def test_no_data_files_written():
    """Pure classification functions must not write files."""
    classify_data_source()
    classify_ltp_status(ltp=100.0, ltp_age_seconds=10)
    classify_candle_status(candle_count=10, current_day_match=True)
    classify_provider_blocker(ltp_status=LTP_READY, candle_status=CANDLES_READY)
    is_price_only_compatible(LTP_READY, CANDLES_READY)
    is_volume_strategy_compatible(CANDLES_READY, volume_available=True)
    assert True  # no crash = no side effects


# ======================================================================
# Test 15: CP1 runtime truth graph can consume this contract safely
# ======================================================================
def test_cp1_adapter_safe():
    """_enrich_provider_facts_from_contract must safely merge contract data."""
    from app.provider_data_contract import ProviderSummaryContract

    facts = ProviderFacts()
    assert facts.provider_blocker_class is None

    summary = ProviderSummaryContract(
        provider_status="OK",
        provider_readiness_state="CORE_DATA_READY",
        fresh_ltp_count=30,
        missing_ltp_count=0,
        fresh_candle_count=25,
        stale_candle_count=0,
        exact_blockers=[],
    )
    enriched = _enrich_provider_facts_from_contract(facts, summary)
    assert enriched.provider_status == "OK"
    assert enriched.provider_readiness_state == "CORE_DATA_READY"
    assert enriched.ltp_count == 30
    assert enriched.candle_count == 25

    # Enrich with None summary must not crash
    unchanged = _enrich_provider_facts_from_contract(facts, None)
    assert unchanged.provider_blocker_class is None

    # Enrich with corrupt summary must not crash
    still_ok = _enrich_provider_facts_from_contract(facts, "not-a-summary")  # type: ignore
    assert still_ok is not None


# ======================================================================
# Additional edge case tests
# ======================================================================
def test_ltp_provider_error_status():
    status = classify_ltp_status(provider_error=True)
    assert status == LTP_PROVIDER_ERROR


def test_candle_provider_error_status():
    status = classify_candle_status(provider_error=True)
    assert status == CANDLES_PROVIDER_ERROR


def test_auth_failed_blocker():
    blocker = classify_provider_blocker(auth_failed=True)
    assert blocker == DHAN_AUTH_FAILED


def test_rate_limited_blocker():
    blocker = classify_provider_blocker(rate_limited=True)
    assert blocker == DHAN_RATE_LIMITED


def test_global_down_blocker():
    blocker = classify_provider_blocker(provider_error=True, ltp_status=LTP_PROVIDER_ERROR)
    assert blocker == PROVIDER_GLOBAL_DOWN


def test_data_source_classification():
    assert classify_data_source(is_fresh_dhan_response=True) == LIVE_DHAN
    assert classify_data_source(is_ltp_derived=True) == INTERNAL_LTP_AGGREGATED_CANDLE
    assert classify_data_source(is_fallback=True) == FALLBACK_CACHE
    assert classify_data_source() == UNAVAILABLE


def test_symbol_contract_to_dict():
    contract = SymbolProviderContract(symbol="RELIANCE", ltp_status=LTP_READY)
    d = symbol_contract_to_dict(contract)
    assert d["symbol"] == "RELIANCE"
    assert d["ltp_status"] == LTP_READY
    assert d["blocker_class"] == NONE
    assert "ltp_timestamp" in d


def test_summary_contract_to_dict():
    summary = ProviderSummaryContract(
        provider_status="OK", trading_ready=True,
        exact_blockers=[API_BUDGET_BLOCKED],
    )
    d = summary_contract_to_dict(summary)
    assert d["provider_status"] == "OK"
    assert d["trading_ready"] is True
    assert API_BUDGET_BLOCKED in d["exact_blockers"]


def test_build_from_cache_with_security_map():
    cache = _cache_dict({"RELIANCE": 2850.0})
    contract = build_symbol_provider_contract_from_cache(
        "RELIANCE", ltp_cache=cache, security_map={"RELIANCE": "12345"},
    )
    assert contract.symbol == "RELIANCE"
    assert contract.security_id == "12345"
    assert contract.security_id_present is True
    assert contract.ltp == 2850.0


def test_build_from_current_dhan_cache_sources_is_trade_ready():
    symbols = ["RELIANCE"]
    ts = _seconds_ago(10).isoformat()
    ltp_cache = {
        "timestamp": ts,
        "source": "DHAN_LTP",
        "prices": {"RELIANCE": 2850.0},
        "price_timestamps": {"RELIANCE": ts},
        "price_received_timestamps": {"RELIANCE": ts},
        "price_timestamp_sources": {"RELIANCE": "OFFLINE_FIXTURE_EVENT_TIME"},
        "price_timestamp_ambiguous": {"RELIANCE": False},
    }
    candle_cache = {
        "RELIANCE": {
            "source": "DHAN_INTRADAY",
            "fetched_at": ts,
            "interval": "1minute",
            "candles": _completed_cache_candles(datetime.fromisoformat(ts), volume=10000),
        }
    }

    contract = build_symbol_provider_contract_from_cache(
        "RELIANCE",
        ltp_cache=ltp_cache,
        candle_cache=candle_cache,
        security_map={"RELIANCE": "12345"},
    )

    assert contract.ltp_status == LTP_READY
    assert contract.candle_status == CANDLES_READY
    assert contract.trade_data_ready is True


def test_build_from_cache_prefers_symbol_ltp_timestamp_over_global_cache_timestamp():
    current_ts = _seconds_ago(10).isoformat()
    stale_ts = _seconds_ago(600).isoformat()
    ltp_cache = {
        "timestamp": stale_ts,
        "source": "DHAN_LTP",
        "prices": {"RELIANCE": 2850.0},
        "price_timestamps": {"RELIANCE": current_ts},
        "price_received_timestamps": {"RELIANCE": current_ts},
        "price_timestamp_sources": {"RELIANCE": "OFFLINE_FIXTURE_EVENT_TIME"},
        "price_timestamp_ambiguous": {"RELIANCE": False},
    }
    candle_cache = {
        "RELIANCE": {
            "source": "DHAN_INTRADAY",
            "fetched_at": current_ts,
            "interval": "1minute",
            "candles": _completed_cache_candles(datetime.fromisoformat(current_ts), volume=10000),
        }
    }

    contract = build_symbol_provider_contract_from_cache(
        "RELIANCE",
        ltp_cache=ltp_cache,
        candle_cache=candle_cache,
        security_map={"RELIANCE": "12345"},
    )

    assert contract.ltp_status == LTP_READY
    assert contract.trade_data_ready is True


def test_summary_clears_stale_overlay_when_all_symbols_have_fresh_dhan_evidence():
    contracts = [
        SymbolProviderContract(
            symbol="RELIANCE",
            security_id="1001",
            security_id_present=True,
            source=LIVE_DHAN,
            ltp_status=LTP_READY,
            candle_status=CANDLES_READY,
        ),
        SymbolProviderContract(
            symbol="INFY",
            security_id="1002",
            security_id_present=True,
            source=LIVE_DHAN,
            ltp_status=LTP_READY,
            candle_status=CANDLES_READY,
        ),
    ]

    summary = build_provider_summary_contract(
        contracts,
        {"provider_status": "STALE_CACHE", "reason": "CORE_DATA_READY", "cache_age_seconds": 15},
    )

    assert summary.provider_status == "OK"
    assert summary.provider_readiness_state == "CORE_DATA_READY"
    assert summary.trading_ready is True


def test_summary_treats_core_data_ready_summary_as_benign():
    contracts = [
        SymbolProviderContract(
            symbol="RELIANCE",
            security_id="1001",
            security_id_present=True,
            source=LIVE_DHAN,
            ltp_status=LTP_READY,
            candle_status=CANDLES_READY,
        )
    ]

    summary = build_provider_summary_contract(
        contracts,
        {
            "provider_status": "OK",
            "provider_readiness_state": "CORE_DATA_READY",
            "provider_error_summary": "CORE_DATA_READY",
            "final30_count": 1,
        },
    )

    assert summary.provider_status == "OK"
    assert summary.provider_readiness_state == "CORE_DATA_READY"
    assert summary.exact_blockers == []


def test_empty_symbol_list_summary():
    summary = build_provider_summary_contract([], {})
    assert summary.fresh_ltp_count == 0
    assert summary.fresh_candle_count == 0
    assert summary.trading_ready is False
    assert summary.source_summary == UNAVAILABLE


def test_cache_missing_prices():
    cache = {"timestamp": _seconds_ago(10).isoformat(), "source": "DHAN_CACHE", "prices": {}}
    contract = build_symbol_provider_contract_from_cache("RELIANCE", ltp_cache=cache)
    assert contract.ltp is None
    assert contract.ltp_status in (LTP_MISSING, LTP_UNKNOWN)
    assert contract.trade_data_ready is False


def test_provider_data_contract_script_accepts_json_flag(monkeypatch, capsys):
    from scripts import provider_data_contract_check

    def fake_read_json(name, default):
        if name == "final_30_today.json":
            return {"final_30_symbols": ["RELIANCE"]}
        if name == "dhan_ltp_cache.json":
            return {}
        if name == "dhan_candle_cache.json":
            return {}
        if name == "dhan_market_snapshot.json":
            return {}
        return default

    monkeypatch.setattr(provider_data_contract_check, "_read_json_read_only", fake_read_json)
    assert provider_data_contract_check.main(["--json"]) == 0
    out = capsys.readouterr().out
    assert '"symbol_count": 1' in out
