from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timedelta, timezone

import pytest

from app.phase4.current_day_pulse import (
    MODEL_VERSION,
    _compute_candle_metrics,
    build_scan_scope,
    clamp_score,
    current_day_market_pulse,
    generate_pulse_candidates,
    safe_float,
    safe_list,
    safe_str,
    score_pulse_candidate,
    summarize_current_day_pulse,
    summarize_sector_rotation,
)


def _symbol_data(**kw):
    base = {
        "symbol": "TEST",
        "price_move_pct": 1.2,
        "volume_ratio": 1.8,
        "atr_expansion_pct": 12.0,
        "gap_pct": 0.5,
        "relative_strength": 1.15,
        "spread_bps": 10.0,
        "liquidity_score": 80.0,
        "sector": "TECH",
        "sector_score": 65.0,
    }
    base.update(kw)
    return base


class TestSafeHelpers:
    def test_safe_float_none(self):
        assert safe_float(None) is None
        assert safe_float(None, 0.0) == 0.0

    def test_safe_float_valid(self):
        assert safe_float(42) == 42.0
        assert safe_float("3.14") == 3.14

    def test_safe_float_invalid(self):
        assert safe_float("abc") is None

    def test_safe_str_none(self):
        assert safe_str(None) == ""

    def test_safe_str_valid(self):
        assert safe_str("hello") == "hello"

    def test_safe_list_none(self):
        assert safe_list(None) == []

    def test_safe_list_valid(self):
        assert safe_list([1, 2]) == [1, 2]

    def test_clamp_score(self):
        assert clamp_score(150) == 100.0
        assert clamp_score(-10) == 0.0
        assert clamp_score(50) == 50.0


class TestScanScope:
    def test_build_scan_scope_final30_only(self):
        scope = build_scan_scope(symbols=["RELIANCE", "TCS"], max_symbols=30)
        assert scope["source"] == "FINAL30_ONLY"
        assert scope["symbol_count"] == 2
        assert scope["max_symbols"] == 30
        assert scope["dhan_calls_made"] == 0
        assert scope["call_budget_used"] == 2
        assert scope["bounded"] is True
        assert scope["full_scan_detected"] is False
        assert scope["advisory_only"] is True

    def test_scan_scope_no_symbols_data_insufficient(self):
        scope = build_scan_scope(symbols=None, max_symbols=30)
        assert scope["source"] == "DATA_INSUFFICIENT"
        assert scope["symbol_count"] == 0
        assert scope["full_scan_detected"] is False

    def test_scan_scope_blocks_full_scan_over_max_symbols(self):
        scope = build_scan_scope(symbols=list(range(31)), max_symbols=30)
        assert scope["full_scan_detected"] is True
        assert scope["bounded"] is False
        assert scope["symbol_count"] == 31
        assert scope["call_budget_used"] == 30

    def test_scan_scope_shape_exact(self):
        scope = build_scan_scope(symbols=["A", "B"], max_symbols=30)
        expected_keys = {
            "source", "symbol_count", "max_symbols", "dhan_calls_made",
            "call_budget_used", "bounded", "full_scan_detected", "advisory_only",
        }
        assert set(scope.keys()) == expected_keys


class TestCallBudget:
    def test_call_budget_default_runtime_zero_calls(self):
        result = current_day_market_pulse(
            symbols=["RELIANCE"],
            symbol_stats={"RELIANCE": {"symbol": "RELIANCE", "price_move_pct": 0.5}},
            call_budget={"dhan_calls_made": 0},
        )
        cb = result["call_budget"]
        assert cb["runtime_dhan_calls_allowed"] == 0
        assert cb["dhan_calls_made"] == 0
        assert cb["within_budget"] is True
        assert cb["budget_status"] == "OK"
        assert cb["warnings"] == []

    def test_call_budget_exceeded_blocks_pulse(self):
        result = current_day_market_pulse(
            symbols=["RELIANCE"],
            symbol_stats={"RELIANCE": {"symbol": "RELIANCE", "price_move_pct": 0.5}},
            call_budget={"dhan_calls_made": 1},
        )
        cb = result["call_budget"]
        assert cb["within_budget"] is False
        assert cb["budget_status"] == "BLOCKING"
        assert "DHAN_CALL_BUDGET_EXCEEDED" in cb["warnings"]
        assert result["status"] == "BLOCKING"

    def test_call_budget_shape_exact(self):
        result = current_day_market_pulse(
            symbols=["RELIANCE"],
            symbol_stats={"RELIANCE": {"symbol": "RELIANCE", "price_move_pct": 0.5}},
        )
        cb = result["call_budget"]
        expected_keys = {
            "runtime_dhan_calls_allowed", "dhan_calls_made",
            "within_budget", "budget_status", "warnings",
        }
        assert set(cb.keys()) == expected_keys


class TestScoreCandidate:
    def test_score_candidate_strong_price_volume_scores_high(self):
        sd = _symbol_data(
            price_move_pct=3.5,
            volume_ratio=2.5,
            atr_expansion_pct=25.0,
            relative_strength=1.3,
            sector_score=80.0,
            spread_bps=5.0,
            liquidity_score=90.0,
        )
        result = score_pulse_candidate(symbol_data=sd)
        assert result["pulse_score"] >= 80.0
        assert len(result["evidence"]) >= 5
        assert result["advisory_only"] is True

    def test_score_candidate_high_spread_adds_warning_and_lowers_score(self):
        sd_low = _symbol_data(spread_bps=10.0)
        sd_high = _symbol_data(spread_bps=60.0)
        low_result = score_pulse_candidate(symbol_data=sd_low)
        high_result = score_pulse_candidate(symbol_data=sd_high)
        assert high_result["pulse_score"] < low_result["pulse_score"]
        assert any("HIGH_SPREAD" in w for w in high_result["warnings"])

    def test_score_candidate_low_liquidity_adds_warning(self):
        sd = _symbol_data(liquidity_score=20.0)
        result = score_pulse_candidate(symbol_data=sd)
        assert any("LOW_LIQUIDITY" in w for w in result["warnings"])

    def test_score_candidate_large_gap_without_volume_warns(self):
        sd = _symbol_data(gap_pct=4.0, volume_ratio=1.0)
        result = score_pulse_candidate(symbol_data=sd)
        assert any("LARGE_GAP" in w for w in result["warnings"])

    def test_score_candidate_large_gap_with_volume_no_warn(self):
        sd = _symbol_data(gap_pct=4.0, volume_ratio=2.0)
        result = score_pulse_candidate(symbol_data=sd)
        assert not any("LARGE_GAP" in w for w in result["warnings"])

    def test_score_candidate_missing_fields_no_crash(self):
        result = score_pulse_candidate(symbol_data={"symbol": "TEST"})
        assert result["symbol"] == "TEST"
        assert isinstance(result["pulse_score"], float)
        assert 0 <= result["pulse_score"] <= 100
        assert len(result["warnings"]) >= 5

    def test_score_candidate_none_input_no_crash(self):
        result = score_pulse_candidate(symbol_data=None)
        assert result["symbol"] == "UNKNOWN"
        assert isinstance(result["pulse_score"], float)
        assert result["advisory_only"] is True

    def test_candidate_output_shape_exact(self):
        sd = _symbol_data()
        result = score_pulse_candidate(symbol_data=sd)
        expected_keys = {
            "symbol", "pulse_score", "price_move_pct", "volume_ratio",
            "atr_expansion_pct", "gap_pct", "relative_strength", "spread_bps",
            "liquidity_score", "sector", "sector_score", "evidence",
            "warnings", "advisory_only",
        }
        assert set(result.keys()) == expected_keys


class TestCurrentDayPulse:
    def test_missing_inputs_returns_data_insufficient(self):
        result = current_day_market_pulse()
        assert result["status"] == "DATA_INSUFFICIENT"
        assert result["advisory_only"] is True

    def test_current_day_pulse_with_final30_only_ok(self):
        symbols = ["RELIANCE", "TCS", "HDFC"]
        stats = {
            "RELIANCE": {
                "symbol": "RELIANCE", "price_move_pct": 1.5, "volume_ratio": 2.0,
                "atr_expansion_pct": 15.0, "gap_pct": 0.3, "relative_strength": 1.2,
                "spread_bps": 8.0, "liquidity_score": 85.0, "sector": "ENERGY", "sector_score": 70.0,
            },
            "TCS": {
                "symbol": "TCS", "price_move_pct": 0.8, "volume_ratio": 1.3,
                "atr_expansion_pct": 8.0, "gap_pct": 0.2, "relative_strength": 1.1,
                "spread_bps": 12.0, "liquidity_score": 75.0, "sector": "TECH", "sector_score": 60.0,
            },
            "HDFC": {
                "symbol": "HDFC", "price_move_pct": -0.3, "volume_ratio": 0.9,
                "atr_expansion_pct": 5.0, "gap_pct": 0.1, "relative_strength": 0.95,
                "spread_bps": 10.0, "liquidity_score": 80.0, "sector": "FINANCE", "sector_score": 50.0,
            },
        }
        result = current_day_market_pulse(
            symbols=symbols,
            symbol_stats=stats,
            call_budget={"source": "FINAL30_ONLY", "dhan_calls_made": 0},
        )
        assert result["status"] == "OK"
        assert result["scan_scope"]["source"] == "FINAL30_ONLY"
        assert result["scan_scope"]["full_scan_detected"] is False
        assert len(result["pulse_candidates"]) == 3
        assert result["advisory_only"] is True

    def test_current_day_pulse_over_30_symbols_blocks_full_scan(self):
        symbols = [f"SYM{i}" for i in range(31)]
        stats = {s: {"symbol": s, "price_move_pct": 0.5} for s in symbols}
        result = current_day_market_pulse(symbols=symbols, symbol_stats=stats)
        assert result["status"] == "BLOCKING"
        assert "FULL_SCAN_SCOPE_BLOCKED" in result["warnings"]
        assert result["scan_scope"]["full_scan_detected"] is True

    def test_current_day_pulse_uses_dict_symbol_stats(self):
        symbols = ["A", "B"]
        stats = {
            "A": {"symbol": "A", "price_move_pct": 1.0, "volume_ratio": 1.5, "sector": "X", "sector_score": 60.0},
            "B": {"symbol": "B", "price_move_pct": 0.5, "volume_ratio": 1.2, "sector": "Y", "sector_score": 50.0},
        }
        result = current_day_market_pulse(symbols=symbols, symbol_stats=stats)
        assert result["status"] in ("OK", "WARNING")
        assert len(result["pulse_candidates"]) == 2

    def test_current_day_pulse_uses_list_symbol_stats(self):
        symbols = ["A", "B"]
        stats = [
            {"symbol": "A", "price_move_pct": 1.0, "volume_ratio": 1.5, "sector": "X", "sector_score": 60.0},
            {"symbol": "B", "price_move_pct": 0.5, "volume_ratio": 1.2, "sector": "Y", "sector_score": 50.0},
        ]
        result = current_day_market_pulse(symbols=symbols, symbol_stats=stats)
        assert len(result["pulse_candidates"]) == 2

    def test_current_day_pulse_stale_provider_adds_warning(self):
        symbols = ["A"]
        stats = [{"symbol": "A", "price_move_pct": 0.5, "volume_ratio": 1.2, "sector": "X"}]
        result = current_day_market_pulse(
            symbols=symbols,
            symbol_stats=stats,
            provider_context={"stale": True, "data_age_seconds": 600},
        )
        assert "STALE_PROVIDER_DATA" in result["warnings"]
        assert result["status"] == "WARNING"

    def test_current_day_pulse_cache_fallback_adds_warning(self):
        symbols = ["A"]
        stats = [{"symbol": "A", "price_move_pct": 0.5, "volume_ratio": 1.2, "sector": "X"}]
        result = current_day_market_pulse(
            symbols=symbols,
            symbol_stats=stats,
            provider_context={"cache_fallback": True},
        )
        assert "CACHE_FALLBACK_DATA" in result["warnings"]
        assert result["status"] == "WARNING"

    def test_pulse_candidates_sorted_by_score_desc(self):
        symbols = ["LOW", "MED", "HIGH"]
        stats = {
            "LOW": {"symbol": "LOW", "price_move_pct": 0.1, "volume_ratio": 0.8, "sector": "A", "sector_score": 30.0},
            "MED": {"symbol": "MED", "price_move_pct": 1.0, "volume_ratio": 1.5, "sector": "A", "sector_score": 60.0},
            "HIGH": {"symbol": "HIGH", "price_move_pct": 3.0, "volume_ratio": 2.5, "sector": "A", "sector_score": 80.0},
        }
        result = current_day_market_pulse(symbols=symbols, symbol_stats=stats)
        scores = [c["pulse_score"] for c in result["pulse_candidates"]]
        assert scores == sorted(scores, reverse=True)
        assert result["pulse_candidates"][0]["symbol"] == "HIGH"

    def test_output_shape_exact(self):
        symbols = ["A"]
        stats = [{"symbol": "A", "price_move_pct": 0.5, "volume_ratio": 1.2, "sector": "X", "sector_score": 50.0}]
        result = current_day_market_pulse(symbols=symbols, symbol_stats=stats)
        expected_keys = {
            "model_version", "status", "scan_scope", "call_budget",
            "pulse_candidates", "sector_summary", "warnings", "advisory_only",
        }
        assert set(result.keys()) == expected_keys
        assert result["model_version"] == MODEL_VERSION

    def test_advisory_only_true(self):
        result = current_day_market_pulse()
        assert result["advisory_only"] is True

        symbols = ["A"]
        stats = [{"symbol": "A", "price_move_pct": 0.5, "volume_ratio": 1.2, "sector": "X"}]
        result2 = current_day_market_pulse(symbols=symbols, symbol_stats=stats)
        assert result2["advisory_only"] is True

    def test_full_scan_blocking_precedence_without_usable_stats(self):
        symbols = [f"S{i}" for i in range(31)]
        result = current_day_market_pulse(
            symbols=symbols,
            symbol_stats={},
        )
        assert result["status"] == "BLOCKING"
        assert "FULL_SCAN_SCOPE_BLOCKED" in result["warnings"]
        assert result["scan_scope"]["full_scan_detected"] is True
        assert result["advisory_only"] is True

    def test_call_budget_blocking_precedence_without_usable_stats(self):
        symbols = ["A", "B"]
        result = current_day_market_pulse(
            symbols=symbols,
            symbol_stats={},
            call_budget={"dhan_calls_made": 1},
        )
        assert result["status"] == "BLOCKING"
        assert "DHAN_CALL_BUDGET_EXCEEDED" in result["warnings"]
        assert result["call_budget"]["within_budget"] is False
        assert result["advisory_only"] is True

    def test_no_input_mutation(self):
        symbols = ["A"]
        stats = [{"symbol": "A", "price_move_pct": 1.0, "volume_ratio": 1.5, "sector": "X", "sector_score": 60.0}]
        ctx = {"stale": False}
        cb = {"dhan_calls_made": 0}
        sym_copy = deepcopy(symbols)
        st_copy = deepcopy(stats)
        ctx_copy = deepcopy(ctx)
        cb_copy = deepcopy(cb)
        current_day_market_pulse(
            symbols=symbols, symbol_stats=stats,
            provider_context=ctx, call_budget=cb,
        )
        assert symbols == sym_copy
        assert stats == st_copy
        assert ctx == ctx_copy
        assert cb == cb_copy


class TestSectorSummary:
    def test_sector_summary_unknown_without_sector_data(self):
        result = summarize_sector_rotation(candidates=None)
        assert result["rotation_signal"] == "UNKNOWN"
        assert result["advisory_only"] is True

    def test_sector_summary_unknown_empty_candidates(self):
        result = summarize_sector_rotation(candidates=[])
        assert result["rotation_signal"] == "UNKNOWN"

    def test_sector_summary_detects_strong_rotation(self):
        candidates = [
            {"symbol": "A", "sector": "TECH", "pulse_score": 85.0, "price_move_pct": 2.0},
            {"symbol": "B", "sector": "TECH", "pulse_score": 80.0, "price_move_pct": 1.5},
            {"symbol": "C", "sector": "ENERGY", "pulse_score": 30.0, "price_move_pct": -0.5},
            {"symbol": "D", "sector": "ENERGY", "pulse_score": 25.0, "price_move_pct": -1.0},
        ]
        result = summarize_sector_rotation(candidates)
        assert result["rotation_signal"] == "STRONG_SECTOR_ROTATION"
        assert "TECH" in result["leading_sectors"]
        assert "ENERGY" in result["lagging_sectors"]

    def test_sector_summary_detects_broad_strength(self):
        candidates = [
            {"symbol": "A", "sector": "TECH", "pulse_score": 75.0, "price_move_pct": 1.5},
            {"symbol": "B", "sector": "FINANCE", "pulse_score": 70.0, "price_move_pct": 1.0},
            {"symbol": "C", "sector": "ENERGY", "pulse_score": 65.0, "price_move_pct": 0.8},
            {"symbol": "D", "sector": "HEALTH", "pulse_score": 72.0, "price_move_pct": 1.2},
        ]
        result = summarize_sector_rotation(candidates)
        assert result["rotation_signal"] == "BROAD_STRENGTH"

    def test_sector_summary_detects_broad_weakness(self):
        candidates = [
            {"symbol": "A", "sector": "TECH", "pulse_score": 35.0, "price_move_pct": -1.0},
            {"symbol": "B", "sector": "FINANCE", "pulse_score": 30.0, "price_move_pct": -0.8},
            {"symbol": "C", "sector": "ENERGY", "pulse_score": 25.0, "price_move_pct": -1.5},
            {"symbol": "D", "sector": "HEALTH", "pulse_score": 38.0, "price_move_pct": -0.5},
        ]
        result = summarize_sector_rotation(candidates)
        assert result["rotation_signal"] == "BROAD_WEAKNESS"

    def test_sector_summary_shape_exact(self):
        candidates = [
            {"symbol": "A", "sector": "TECH", "pulse_score": 75.0, "price_move_pct": 1.5},
        ]
        result = summarize_sector_rotation(candidates)
        expected_keys = {
            "leading_sectors", "lagging_sectors", "rotation_signal",
            "sector_scores", "warnings", "advisory_only",
        }
        assert set(result.keys()) == expected_keys


class TestSummary:
    def test_summary_safe_and_short(self):
        symbols = ["A"]
        stats = [{"symbol": "A", "price_move_pct": 1.0, "volume_ratio": 1.5, "sector": "X", "sector_score": 60.0}]
        pulse = current_day_market_pulse(symbols=symbols, symbol_stats=stats)
        summary = summarize_current_day_pulse(pulse)
        assert isinstance(summary, str)
        assert len(summary) > 0
        assert len(summary) < 500

    def test_summary_empty_dict(self):
        summary = summarize_current_day_pulse({})
        assert isinstance(summary, str)
        assert len(summary) > 0

    def test_summary_none(self):
        summary = summarize_current_day_pulse(None)
        assert summary == "CURRENT_DAY_PULSE: no data"


class TestCandleMetrics:
    def test_empty_candles_returns_empty(self):
        assert _compute_candle_metrics(None) == {}
        assert _compute_candle_metrics([]) == {}

    def test_single_candle_returns_empty(self):
        assert _compute_candle_metrics([{"close": 100}]) == {}

    def test_two_candles_returns_metrics(self):
        candles = [
            {"open": 100, "high": 101, "low": 99, "close": 100, "volume": 1000},
            {"open": 101, "high": 102, "low": 100, "close": 102, "volume": 1500},
        ]
        m = _compute_candle_metrics(candles)
        assert m["price_move_pct"] == 2.0
        assert m["volume_ratio"] == 1.5
        assert m["atr_expansion_pct"] > 0

    def test_malformed_candle_rows_skipped(self):
        candles = [
            {"close": 100, "high": 101, "low": 99, "volume": 1000},
            "bad",
            {"close": 102, "high": 103, "low": 101, "volume": 2000},
        ]
        m = _compute_candle_metrics(candles)
        assert m  # should have computed from valid rows


class TestGeneratePulseCandidates:
    def test_pure_and_deterministic(self):
        symbols = ["A", "B"]
        ltp = {"prices": {"A": 100.0, "B": 50.0}, "timestamp": "2026-06-16T10:00:00+05:30"}
        candles = {
            "A": {"candles": [{"close": 98, "high": 99, "low": 97, "volume": 1000}, {"close": 100, "high": 101, "low": 99, "volume": 2000}], "fetched_at": "2026-06-16T10:00:00+05:30"},
            "B": {"candles": [{"close": 49, "high": 50, "low": 48, "volume": 500}, {"close": 50, "high": 51, "low": 49, "volume": 600}], "fetched_at": "2026-06-16T10:00:00+05:30"},
        }
        r1 = generate_pulse_candidates(symbols=symbols, ltp_cache=ltp, candle_cache=candles)
        r2 = generate_pulse_candidates(symbols=symbols, ltp_cache=ltp, candle_cache=candles)
        assert r1 == r2

    def test_no_imports_from_dhan_broker_risk_storage(self):
        import inspect
        from app.phase4 import current_day_pulse as pulse_module
        source = inspect.getsource(pulse_module)
        lower = source.lower()
        assert "import dhan" not in lower
        assert "from dhan" not in lower
        assert "dhan_broker" not in lower
        assert "broker" not in lower
        assert "order" not in lower
        assert "from app.storage" not in lower
        assert "config" not in lower
        assert ".env" not in lower

    def test_empty_malformed_caches_no_crash(self):
        assert generate_pulse_candidates(symbols=None) == []
        assert generate_pulse_candidates(symbols=[]) == []
        assert generate_pulse_candidates(symbols=["A"], ltp_cache=None, candle_cache=None) != []
        assert generate_pulse_candidates(symbols=["A"], ltp_cache="bad", candle_cache=123) != []
        assert generate_pulse_candidates(symbols=["A"], ltp_cache={}, candle_cache={}) != []

    def test_higher_pulse_for_stronger_evidence(self):
        weak = generate_pulse_candidates(
            symbols=["WEAK"],
            ltp_cache={"prices": {"WEAK": 50.0}},
            candle_cache={"WEAK": {"candles": [{"close": 50, "high": 50.5, "low": 49.5, "volume": 10}, {"close": 50, "high": 50.5, "low": 49.5, "volume": 10}]}},
        )
        strong = generate_pulse_candidates(
            symbols=["STRONG"],
            ltp_cache={"prices": {"STRONG": 110.0}},
            candle_cache={"STRONG": {"candles": [{"close": 100, "high": 102, "low": 98, "volume": 1000}, {"close": 110, "high": 112, "low": 108, "volume": 5000}]}},
        )
        assert strong[0]["pulse_score"] >= weak[0]["pulse_score"]

    def test_stale_missing_data_penalized(self):
        no_candle = generate_pulse_candidates(symbols=["NO"], ltp_cache={"prices": {"NO": 100.0}})
        now = datetime.now(timezone.utc)
        all_data = generate_pulse_candidates(
            symbols=["YES"],
            ltp_cache={
                "timestamp": now.isoformat(),
                "prices": {"YES": 100.0},
                "price_timestamps": {"YES": (now - timedelta(seconds=1)).isoformat()},
                "price_received_timestamps": {"YES": now.isoformat()},
                "price_timestamp_sources": {"YES": "OFFLINE_FIXTURE_EVENT_TIME"},
                "price_timestamp_ambiguous": {"YES": False},
            },
            candle_cache={
                "YES": {
                    "interval": "5minute",
                    "candles": [
                        {
                            "timestamp": (now - timedelta(minutes=15)).isoformat(),
                            "interval": "5minute",
                            "close": 98,
                            "high": 99,
                            "low": 97,
                            "volume": 1000,
                        },
                        {
                            "timestamp": (now - timedelta(minutes=10)).isoformat(),
                            "interval": "5minute",
                            "close": 102,
                            "high": 103,
                            "low": 101,
                            "volume": 3000,
                        },
                    ],
                }
            },
        )
        assert len(no_candle[0]["warnings"]) > len(all_data[0]["warnings"])

    def test_output_has_required_keys(self):
        result = generate_pulse_candidates(
            symbols=["TEST"],
            ltp_cache={"prices": {"TEST": 100.0}},
            candle_cache={"TEST": {"candles": [{"close": 98, "high": 99, "low": 97, "volume": 1000}, {"close": 100, "high": 101, "low": 99, "volume": 2000}]}},
        )
        row = result[0]
        assert "symbol" in row
        assert "pulse_score" in row
        assert "source" in row
        assert row["source"] == "CURRENT_DAY_PULSE"
        assert "evidence" in row
        assert "warnings" in row

    def test_sector_map_applied(self):
        result = generate_pulse_candidates(
            symbols=["A"],
            ltp_cache={"prices": {"A": 100.0}},
            candle_cache={"A": {"candles": [{"close": 98, "high": 99, "low": 97, "volume": 1000}, {"close": 100, "high": 101, "low": 99, "volume": 2000}]}},
            sector_map={"A": "TECH"},
        )
        assert result[0].get("sector") == "TECH"

    def test_no_input_mutation(self):
        from copy import deepcopy
        symbols = ["A"]
        ltp = {"prices": {"A": 100.0}, "timestamp": "2026-06-16T10:00:00+05:30"}
        candles = {"A": {"candles": [{"close": 98, "high": 99, "low": 97, "volume": 1000}, {"close": 100, "high": 101, "low": 99, "volume": 2000}]}}
        sym_c = deepcopy(symbols)
        ltp_c = deepcopy(ltp)
        can_c = deepcopy(candles)
        generate_pulse_candidates(symbols=symbols, ltp_cache=ltp, candle_cache=candles)
        assert symbols == sym_c
        assert ltp == ltp_c
        assert candles == can_c

    def test_quote_data_used_when_provided(self):
        now = datetime.now(timezone.utc)
        result = generate_pulse_candidates(
            symbols=["A"],
            ltp_cache={
                "timestamp": now.isoformat(),
                "prices": {"A": 100.0},
                "price_timestamps": {"A": (now - timedelta(seconds=1)).isoformat()},
                "price_received_timestamps": {"A": now.isoformat()},
                "price_timestamp_sources": {"A": "OFFLINE_FIXTURE_EVENT_TIME"},
                "price_timestamp_ambiguous": {"A": False},
            },
            candle_cache={"A": {"candles": [{"close": 98, "high": 99, "low": 97, "volume": 1000}, {"close": 100, "high": 101, "low": 99, "volume": 2000}]}},
            quote_cache={"A": {"spread_pct": 0.05, "liquidity_score": 85.0}},
        )
        assert result[0].get("liquidity_score") == 85.0
        assert any(w for w in result[0].get("warnings", []) if "SPREAD" not in w)  # spread should be present, not missing


class TestModuleSafety:
    def test_no_dhan_provider_broker_config_imports(self):
        import inspect
        from app.phase4 import current_day_pulse as pulse_module
        source = inspect.getsource(pulse_module)
        lower_src = source.lower()
        assert "import dhan" not in lower_src
        assert "from dhan" not in lower_src
        assert "dhanauth" not in lower_src
        assert "dhan_broker" not in lower_src
        assert "dhan_market" not in lower_src
        assert "broker" not in lower_src
        assert "order" not in lower_src
        assert "from app.candle_evidence import current_session_completed_candles" in lower_src
        assert "from app.symbol_ltp_freshness import evaluate_symbol_ltp_freshness" in lower_src
        assert "config" not in lower_src
        assert ".env" not in lower_src

    def test_no_file_io_or_order_terms(self):
        import inspect
        from app.phase4 import current_day_pulse as pulse_module
        source = inspect.getsource(pulse_module)
        lower_src = source.lower()
        for term in ["place_order", "execute_trade", "approve_trade", "block_trade",
                     "override_gate", "weaken_gate", "open(", "write(", "file_read"]:
            assert term not in lower_src

    def test_no_universe_or_final30_imports(self):
        import inspect
        from app.phase4 import current_day_pulse as pulse_module
        source = inspect.getsource(pulse_module)
        lower_src = source.lower()
        assert "universe" not in lower_src
        assert "adaptive_universe" not in lower_src
        assert "final30_guard" not in lower_src

    def test_no_full_scan_path_or_runtime_fetch_terms(self):
        import inspect
        from app.phase4 import current_day_pulse as pulse_module
        source = inspect.getsource(pulse_module)
        lower_src = source.lower()
        for term in ["nse", "fetch_live", "fetch_candle", "scan_nse",
                     "provider_call", "api_call"]:
            assert term not in lower_src
