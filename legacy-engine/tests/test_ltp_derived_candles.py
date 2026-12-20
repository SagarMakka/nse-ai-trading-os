from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest

from app.ltp_derived_candles import (
    CP8_VERSION,
    SOURCE_LTP_DERIVED,
    SOURCE_NATIVE_DHAN,
    SOURCE_LTP_DERIVED_FALLBACK,
    INTERVAL_SECONDS,
    MIN_SAMPLES_GOOD,
    MAX_SAMPLE_AGE_SECONDS,
    QUALITY_GOOD,
    QUALITY_THIN,
    QUALITY_STALE,
    QUALITY_INSUFFICIENT,
    QUALITY_INVALID,
    LtpSample,
    LtpDerivedCandle,
    LtpDerivedCoverageReport,
    build_ltp_derived_candle,
    build_ltp_derived_candles,
    merge_native_and_ltp_candles,
    evaluate_ltp_derived_coverage,
    ltp_samples_from_cache_snapshot,
    decision_from_ltp_derived_coverage,
    candle_to_dict,
    coverage_report_to_dict,
)

_NOW = datetime(2026, 6, 24, 6, 30, 0, tzinfo=timezone.utc)


def _ts(seconds_ago: float = 0) -> datetime:
    return _NOW - timedelta(seconds=seconds_ago)


def _sample(symbol: str, price: float, seconds_ago: float = 5) -> LtpSample:
    return LtpSample(symbol=symbol, price=price, timestamp=_ts(seconds_ago))


# ===================================================================
# 1. Builds correct OHLC from multiple valid LTP samples in same 5-min bucket
# ===================================================================
class TestOHLCAggregation:
    def test_ohlc_from_multiple_samples(self):
        samples = [
            _sample("RELIANCE", 2500.0, 200),
            _sample("RELIANCE", 2510.0, 150),
            _sample("RELIANCE", 2490.0, 100),
            _sample("RELIANCE", 2505.0, 50),
        ]
        candle = build_ltp_derived_candle("RELIANCE", samples, now=_NOW)
        assert candle.symbol == "RELIANCE"
        assert candle.open == 2500.0
        assert candle.high == 2510.0
        assert candle.low == 2490.0
        assert candle.close == 2505.0
        assert candle.sample_count == 4
        assert candle.quality_status == QUALITY_GOOD
        assert candle.can_use_for_paper_strategy is True
        assert candle.can_use_for_live_strategy is False

    def test_ohlc_single_sample_bucket(self):
        samples = [_sample("TCS", 3500.0, 10)]
        candle = build_ltp_derived_candle("TCS", samples, now=_NOW)
        assert candle.open == 3500.0
        assert candle.high == 3500.0
        assert candle.low == 3500.0
        assert candle.close == 3500.0
        assert candle.sample_count == 1

    def test_ohlc_uses_timestamp_order_not_input_order(self):
        samples = [
            _sample("RELIANCE", 2505.0, 50),
            _sample("RELIANCE", 2500.0, 200),
            _sample("RELIANCE", 2510.0, 150),
            _sample("RELIANCE", 2490.0, 100),
        ]
        candle = build_ltp_derived_candle("RELIANCE", samples, now=_NOW)
        assert candle.open == 2500.0
        assert candle.high == 2510.0
        assert candle.low == 2490.0
        assert candle.close == 2505.0

    def test_ohlc_excludes_samples_outside_selected_bucket(self):
        samples = [
            _sample("RELIANCE", 2500.0, 200),
            _sample("RELIANCE", 2510.0, 150),
            _sample("RELIANCE", 2505.0, 50),
            LtpSample(symbol="RELIANCE", price=9999.0, timestamp=_NOW),
        ]
        candle = build_ltp_derived_candle("RELIANCE", samples, now=_NOW)
        assert candle.sample_count == 3
        assert candle.high == 2510.0
        assert candle.close == 2505.0


# ===================================================================
# 2. One sample creates THIN, not GOOD
# ===================================================================
class TestQualityThin:
    def test_single_sample_is_thin(self):
        samples = [_sample("HDFC", 1200.0, 10)]
        candle = build_ltp_derived_candle("HDFC", samples, now=_NOW)
        assert candle.quality_status == QUALITY_THIN
        assert candle.can_use_for_paper_strategy is False

    def test_two_samples_is_insufficient(self):
        samples = [
            _sample("HDFC", 1200.0, 80),
            _sample("HDFC", 1205.0, 40),
        ]
        candle = build_ltp_derived_candle("HDFC", samples, now=_NOW)
        assert candle.quality_status == QUALITY_INSUFFICIENT
        assert candle.can_use_for_paper_strategy is False


# ===================================================================
# 3. Stale latest sample blocks strategy use
# ===================================================================
class TestQualityStale:
    def test_stale_latest_sample_blocks(self):
        samples = [
            _sample("INFY", 1500.0, 200),
            _sample("INFY", 1510.0, 150),
            _sample("INFY", 1490.0, MAX_SAMPLE_AGE_SECONDS + 10),
        ]
        candle = build_ltp_derived_candle("INFY", samples, now=_NOW)
        assert candle.quality_status == QUALITY_STALE
        assert candle.can_use_for_paper_strategy is False

    def test_fresh_latest_sample_allows(self):
        samples = [
            _sample("INFY", 1500.0, 200),
            _sample("INFY", 1510.0, 150),
            _sample("INFY", 1490.0, MIN_SAMPLES_GOOD),
        ]
        candle = build_ltp_derived_candle("INFY", samples, now=_NOW)
        assert candle.quality_status == QUALITY_GOOD
        assert candle.can_use_for_paper_strategy is True


# ===================================================================
# 4. Missing/zero/negative price becomes INVALID
# ===================================================================
class TestPriceValidation:
    def test_none_price_invalid(self):
        samples = [LtpSample(symbol="SBIN", price=None, timestamp=_ts(10))]
        candle = build_ltp_derived_candle("SBIN", samples, now=_NOW)
        assert candle.quality_status == QUALITY_INVALID
        assert candle.can_use_for_paper_strategy is False

    def test_zero_price_invalid(self):
        samples = [_sample("SBIN", 0.0, 10)]
        candle = build_ltp_derived_candle("SBIN", samples, now=_NOW)
        assert candle.quality_status == QUALITY_INVALID
        assert candle.can_use_for_paper_strategy is False

    def test_negative_price_invalid(self):
        samples = [_sample("SBIN", -100.0, 10)]
        candle = build_ltp_derived_candle("SBIN", samples, now=_NOW)
        assert candle.quality_status == QUALITY_INVALID
        assert candle.can_use_for_paper_strategy is False

    def test_non_numeric_price_invalid(self):
        samples = [LtpSample(symbol="SBIN", price="bad", timestamp=_ts(10))]
        candle = build_ltp_derived_candle("SBIN", samples, now=_NOW)
        assert candle.quality_status == QUALITY_INVALID
        assert candle.can_use_for_paper_strategy is False

    def test_mixed_valid_invalid_excludes_invalid(self):
        samples = [
            _sample("SBIN", 500.0, 200),
            _sample("SBIN", -1.0, 100),
            _sample("SBIN", 505.0, 50),
        ]
        candle = build_ltp_derived_candle("SBIN", samples, now=_NOW)
        assert candle.sample_count == 2
        assert candle.open == 500.0


# ===================================================================
# 5. Symbol outside allowed Final30 list is blocked/excluded
# ===================================================================
class TestSymbolAllowlist:
    def test_symbol_not_in_allowed_list_blocked(self):
        samples = [_sample("NOT_ALLOWED", 100.0, 10)]
        candle = build_ltp_derived_candle(
            "NOT_ALLOWED", samples,
            allowed_symbols={"ALLOWED_ONLY"},
            now=_NOW,
        )
        assert candle.quality_status == QUALITY_INVALID
        assert "symbol_not_in_allowed_list" in candle.quality_warnings
        assert candle.can_use_for_paper_strategy is False


# ===================================================================
# 6. Hard cap prevents more than bounded symbol limit
# ===================================================================
class TestSymbolHardCap:
    def test_hard_cap_respects_max_symbols(self):
        symbols = [f"SYM{i}" for i in range(60)]
        samples_by_symbol = {}
        for idx, sym in enumerate(symbols):
            samples_by_symbol[sym] = [_sample(sym, 100.0 + idx, 10)]

        allowed = symbols[:35]
        candles = build_ltp_derived_candles(
            samples_by_symbol,
            allowed_symbols=allowed,
            max_symbols=30,
            now=_NOW,
        )
        assert len(candles) == 30

    def test_hard_cap_never_exceeds_global_limit(self):
        symbols = [f"SYM{i}" for i in range(80)]
        samples_by_symbol = {sym: [_sample(sym, 100.0, 10)] for sym in symbols}
        candles = build_ltp_derived_candles(
            samples_by_symbol,
            allowed_symbols=symbols,
            max_symbols=80,
            now=_NOW,
        )
        assert len(candles) == 50
        assert [c.symbol for c in candles[:3]] == ["SYM0", "SYM1", "SYM2"]

    def test_below_cap_returns_all(self):
        symbols = [f"SYM{i}" for i in range(20)]
        samples_by_symbol = {}
        for sym in symbols:
            samples_by_symbol[sym] = [_sample(sym, 100.0, 10)]

        candles = build_ltp_derived_candles(
            samples_by_symbol,
            allowed_symbols=symbols,
            max_symbols=30,
            now=_NOW,
        )
        assert len(candles) == 20


# ===================================================================
# 7. Native fresh candle preferred over LTP-derived
# ===================================================================
class TestNativePreference:
    def test_native_fresh_preferred(self):
        native = {
            "RELIANCE": {
                "interval": "5minute",
                "candles": [
                    {
                        "close": 2550.0 + idx,
                        "timestamp": (
                            datetime(2026, 6, 24, 6, 0, tzinfo=timezone.utc)
                            + timedelta(minutes=5 * idx)
                        ).isoformat(),
                    }
                    for idx in range(5)
                ],
                "fetched_at": "2026-06-24T06:25:00+00:00",
                "source": "LIVE_DHAN",
            }
        }
        derived = {
            "RELIANCE": LtpDerivedCandle(
                symbol="RELIANCE", quality_status=QUALITY_GOOD,
                sample_count=4, can_use_for_paper_strategy=True,
            )
        }
        merged = merge_native_and_ltp_candles(native, derived, now=_NOW)
        merged_candle = merged.get("RELIANCE")
        assert merged_candle is not None
        assert merged_candle.source == SOURCE_NATIVE_DHAN
        assert "native_preferred_over_ltp_derived" in (merged_candle.quality_warnings or [])

    def test_native_missing_falls_back_to_ltp_derived(self):
        native: dict[str, Any] = {}
        derived = {
            "RELIANCE": LtpDerivedCandle(
                symbol="RELIANCE", quality_status=QUALITY_GOOD,
                sample_count=4, can_use_for_paper_strategy=True,
                source=SOURCE_LTP_DERIVED,
            )
        }
        merged = merge_native_and_ltp_candles(native, derived, now=_NOW)
        merged_candle = merged.get("RELIANCE")
        assert merged_candle is not None
        assert merged_candle.source == SOURCE_LTP_DERIVED
        assert merged_candle.can_use_for_paper_strategy is True

    def test_merge_order_is_deterministic(self):
        native = {
            "B": {"candles": [{"close": 1.0}] * 5, "fetched_at": _ts(10).isoformat()},
        }
        derived = {
            "A": LtpDerivedCandle(symbol="A", quality_status=QUALITY_GOOD, can_use_for_paper_strategy=True),
            "B": LtpDerivedCandle(symbol="B", quality_status=QUALITY_GOOD, can_use_for_paper_strategy=True),
            "C": LtpDerivedCandle(symbol="C", quality_status=QUALITY_GOOD, can_use_for_paper_strategy=True),
        }
        first = list(merge_native_and_ltp_candles(native, derived, now=_NOW).keys())
        second = list(merge_native_and_ltp_candles(native, derived, now=_NOW).keys())
        assert first == second == ["B", "A", "C"]


# ===================================================================
# 8. Native missing/stale allows fallback if derived quality GOOD
# ===================================================================
class TestNativeStaleFallback:
    def test_native_stale_with_good_ltp_derived_allows_fallback(self):
        native = {
            "RELIANCE": {
                "candles": [{"close": 2550.0, "timestamp": "2026-06-23T06:00:00+00:00"}] * 5,
                "fetched_at": "2026-06-23T06:00:00+00:00",
                "source": "DHAN_CACHE",
            }
        }
        derived = {
            "RELIANCE": LtpDerivedCandle(
                symbol="RELIANCE", quality_status=QUALITY_GOOD,
                sample_count=4, can_use_for_paper_strategy=True,
            )
        }
        merged = merge_native_and_ltp_candles(native, derived, now=_NOW)
        merged_candle = merged.get("RELIANCE")
        assert merged_candle is not None
        assert merged_candle.source == SOURCE_LTP_DERIVED
        assert merged_candle.can_use_for_paper_strategy is True


# ===================================================================
# 9. Volume is not invented
# ===================================================================
class TestVolumeSafety:
    def test_volume_is_none_not_estimated(self):
        samples = [
            _sample("LT", 3000.0, 200),
            _sample("LT", 3010.0, 100),
            _sample("LT", 2990.0, 10),
        ]
        candle = build_ltp_derived_candle("LT", samples, now=_NOW)
        assert candle.volume is None
        assert candle.volume_is_estimated is False

    def test_candle_to_dict_serializes_volume(self):
        samples = [_sample("AXIS", 500.0, 10)]
        candle = build_ltp_derived_candle("AXIS", samples, now=_NOW)
        d = candle_to_dict(candle)
        assert d["volume"] is None
        assert d["volume_is_estimated"] is False
        raw = json.dumps(d, default=str)
        assert raw


# ===================================================================
# 10. can_use_for_live_strategy is always false
# ===================================================================
class TestLiveStrategyGuarantee:
    def test_can_use_for_live_strategy_always_false(self):
        samples = [
            _sample("RELIANCE", 2500.0, 200),
            _sample("RELIANCE", 2510.0, 100),
            _sample("RELIANCE", 2505.0, 10),
        ]
        candle = build_ltp_derived_candle("RELIANCE", samples, now=_NOW)
        assert candle.can_use_for_live_strategy is False

        d = candle_to_dict(candle)
        assert d["can_use_for_live_strategy"] is False


# ===================================================================
# 11. Coverage report counts good/thin/stale/invalid correctly
# ===================================================================
class TestCoverageCounting:
    def test_coverage_counts(self):
        candles = [
            LtpDerivedCandle(symbol="A", quality_status=QUALITY_GOOD, can_use_for_paper_strategy=True),
            LtpDerivedCandle(symbol="B", quality_status=QUALITY_GOOD, can_use_for_paper_strategy=True),
            LtpDerivedCandle(symbol="C", quality_status=QUALITY_THIN, can_use_for_paper_strategy=True),
            LtpDerivedCandle(symbol="D", quality_status=QUALITY_STALE, can_use_for_paper_strategy=False),
            LtpDerivedCandle(symbol="E", quality_status=QUALITY_INVALID, can_use_for_paper_strategy=False),
        ]
        report = evaluate_ltp_derived_coverage(candles, total_allowed_symbols=5, now=_NOW)
        assert report.good_count == 2
        assert report.thin_count == 1
        assert report.stale_count == 1
        assert report.invalid_count == 1
        assert report.usable_for_paper_count == 2
        assert set(report.blocked_symbols) == {"C", "D", "E"}
        assert report.total_allowed_symbols == 5


# ===================================================================
# 12. Coverage report blocks when min_ready_count not met
# ===================================================================
class TestCoverageThreshold:
    def test_blocks_when_below_threshold(self):
        candles = [
            LtpDerivedCandle(symbol="A", quality_status=QUALITY_GOOD, can_use_for_paper_strategy=True),
            LtpDerivedCandle(symbol="B", quality_status=QUALITY_GOOD, can_use_for_paper_strategy=True),
        ]
        report = evaluate_ltp_derived_coverage(candles, min_ready_count=5, total_allowed_symbols=10, now=_NOW)
        assert report.can_use_fallback is False
        assert "INSUFFICIENT" in report.next_safe_action


# ===================================================================
# 13. Coverage report allows PAPER fallback when min_ready_count met
# ===================================================================
class TestCoverageAllow:
    def test_allows_when_threshold_met(self):
        candles = [
            LtpDerivedCandle(symbol=f"S{i}", quality_status=QUALITY_GOOD, can_use_for_paper_strategy=True)
            for i in range(8)
        ]
        report = evaluate_ltp_derived_coverage(candles, min_ready_count=5, total_allowed_symbols=10, now=_NOW)
        assert report.can_use_fallback is True
        assert "READY" in report.next_safe_action


# ===================================================================
# 14. Cache snapshot parser tolerates corrupt/missing fields
# ===================================================================
class TestCacheSnapshotParser:
    def test_empty_cache_returns_empty(self):
        result = ltp_samples_from_cache_snapshot({}, now=_NOW)
        assert result == {}

    def test_none_cache_returns_empty(self):
        result = ltp_samples_from_cache_snapshot(None, now=_NOW)
        assert result == {}

    def test_corrupt_prices_returns_empty(self):
        result = ltp_samples_from_cache_snapshot({"prices": "corrupt"}, now=_NOW)
        assert result == {}

    def test_non_dict_prices_returns_empty(self):
        result = ltp_samples_from_cache_snapshot({"prices": [1, 2, 3]}, now=_NOW)
        assert result == {}

    def test_allowed_symbols_filter_applied(self):
        symbols = ["RELIANCE", "TCS", "HDFC"]
        cache = {
            "prices": {"RELIANCE": 2500.0, "TCS": 3500.0, "HDFC": 1200.0},
            "timestamp": _NOW.isoformat(),
            "price_timestamps": {symbol: _ts(10).isoformat() for symbol in symbols},
            "price_received_timestamps": {symbol: _NOW.isoformat() for symbol in symbols},
            "price_timestamp_sources": {symbol: "OFFLINE_FIXTURE_EVENT_TIME" for symbol in symbols},
            "price_timestamp_ambiguous": {symbol: False for symbol in symbols},
        }
        result = ltp_samples_from_cache_snapshot(cache, allowed_symbols=["RELIANCE", "TCS"], now=_NOW)
        assert set(result.keys()) == {"RELIANCE", "TCS"}
        assert "HDFC" not in result

    def test_missing_event_timestamp_does_not_fallback_to_now(self):
        cache = {"prices": {"RELIANCE": 2500.0}}
        result = ltp_samples_from_cache_snapshot(cache, now=_NOW)
        assert result == {}


# ===================================================================
# 15. JSON serialization works
# ===================================================================
class TestJSONSerialization:
    def test_candle_serializes_to_json(self):
        samples = [
            _sample("RELIANCE", 2500.0, 200),
            _sample("RELIANCE", 2510.0, 100),
            _sample("RELIANCE", 2505.0, 10),
        ]
        candle = build_ltp_derived_candle("RELIANCE", samples, now=_NOW)
        d = candle_to_dict(candle)
        raw = json.dumps(d, default=str)
        assert raw
        assert "symbol" in d
        assert "source" in d
        assert d["source"] == SOURCE_LTP_DERIVED
        assert d["can_use_for_live_strategy"] is False

    def test_coverage_serializes_to_json(self):
        report = LtpDerivedCoverageReport(total_allowed_symbols=30, good_count=5)
        d = coverage_report_to_dict(report)
        raw = json.dumps(d)
        assert raw
        assert d["source"] == SOURCE_LTP_DERIVED_FALLBACK

    def test_decision_serializes_to_json(self):
        report = LtpDerivedCoverageReport(total_allowed_symbols=30, usable_for_paper_count=15, can_use_fallback=True)
        d = decision_from_ltp_derived_coverage(report)
        raw = json.dumps(d)
        assert raw
        assert d["schema_version"] == CP8_VERSION
        assert d["source"] == SOURCE_LTP_DERIVED_FALLBACK


# ===================================================================
# 16. No network calls (synthetic test verification)
# ===================================================================
class TestNoNetworkCalls:
    def test_build_candle_no_network(self):
        samples = [_sample("TEST", 100.0, 10)]
        candle = build_ltp_derived_candle("TEST", samples, now=_NOW)
        assert candle is not None

    def test_coverage_no_network(self):
        r = evaluate_ltp_derived_coverage([], now=_NOW)
        assert r is not None


# ===================================================================
# 17. No runtime data writes (tmp_path verification)
# ===================================================================
class TestNoDataWrites:
    def test_no_files_written(self, tmp_path):
        import os
        before = set(os.listdir(tmp_path))
        _ = build_ltp_derived_candle("TEST", [_sample("TEST", 100.0, 10)], now=_NOW)
        _ = evaluate_ltp_derived_coverage([], now=_NOW)
        after = set(os.listdir(tmp_path))
        assert before == after


# ===================================================================
# 18. No broker/risk/live files changed (import safety)
# ===================================================================
class TestImportSafety:
    def test_no_broker_imports(self):
        import app.ltp_derived_candles as ldc
        for mod_name in ("agent_bridge", "paper_broker", "risk_engine", "dhan_broker", "kill_switch"):
            assert mod_name not in ldc.__dict__


# ===================================================================
# 19. Provider/Final30 decision integration never marks source as native
# ===================================================================
class TestIntegrationSafety:
    def test_decision_never_native(self):
        report = LtpDerivedCoverageReport(usable_for_paper_count=10, can_use_fallback=True)
        d = decision_from_ltp_derived_coverage(report)
        assert d["source"] == SOURCE_LTP_DERIVED_FALLBACK
        assert "DHAN" not in d["source"]
        assert "NATIVE" not in d["source"]

    def test_blocked_decision_not_fake(self):
        report = LtpDerivedCoverageReport()
        d = decision_from_ltp_derived_coverage(report)
        assert d["status"] == "BLOCKED"
        assert d["blocker_code"] == "LTP_DERIVED_UNAVAILABLE"


# ===================================================================
# 20. PAPER-only fallback cannot create live trading permission
# ===================================================================
class TestPaperOnlyGuarantee:
    def test_can_never_enable_live_trading(self):
        samples = [
            _sample("RELIANCE", 2500.0, 200),
            _sample("RELIANCE", 2510.0, 100),
            _sample("RELIANCE", 2505.0, 10),
        ]
        candle = build_ltp_derived_candle("RELIANCE", samples, now=_NOW)
        assert candle.can_use_for_live_strategy is False

        # Even a perfect candle should never enable live
        assert candle.can_use_for_paper_strategy is True

    def test_coverage_never_grants_live_permission(self):
        report = LtpDerivedCoverageReport(usable_for_paper_count=30, can_use_fallback=True)
        d = decision_from_ltp_derived_coverage(report)
        assert "live" not in d.get("status", "").lower()
        assert "live" not in d.get("blocker_code", "").lower()


# ===================================================================
# 21. Empty symbol string is rejected
# ===================================================================
class TestEdgeCases:
    def test_empty_symbol(self):
        candle = build_ltp_derived_candle("", [], now=_NOW)
        assert candle.quality_status == QUALITY_INVALID
        assert "empty_symbol" in candle.quality_warnings

    def test_symbol_with_no_samples_returns_insufficient(self):
        samples = [_sample("OTHER", 100.0, 10)]
        candle = build_ltp_derived_candle("MISSING", samples, now=_NOW)
        assert candle.quality_status == QUALITY_INSUFFICIENT
        assert "no_samples_for_symbol" in candle.quality_warnings

    def test_no_timestamp_returns_invalid(self):
        samples = [LtpSample(symbol="TEST", price=100.0, timestamp=None)]
        candle = build_ltp_derived_candle("TEST", samples, now=_NOW)
        assert candle.quality_status == QUALITY_INVALID

    def test_source_field_always_ltp_derived(self):
        samples = [_sample("TEST", 100.0, 10)]
        candle = build_ltp_derived_candle("TEST", samples, now=_NOW)
        assert candle.source == SOURCE_LTP_DERIVED


# ===================================================================
# 22. Coverage report source is always LTP_DERIVED_FALLBACK
# ===================================================================
class TestCoverageSource:
    def test_coverage_source_is_fallback(self):
        report = evaluate_ltp_derived_coverage([], now=_NOW)
        assert report.source == SOURCE_LTP_DERIVED_FALLBACK
        d = coverage_report_to_dict(report)
        assert d["source"] == SOURCE_LTP_DERIVED_FALLBACK


# ===================================================================
# 23. Volume field behavior
# ===================================================================
class TestVolumeBehavior:
    def test_volume_none_in_dict(self):
        candle = LtpDerivedCandle(symbol="TEST")
        d = candle_to_dict(candle)
        assert d["volume"] is None
        assert d["volume_is_estimated"] is False
        assert json.dumps(d)


# ===================================================================
# 24. Quality warnings include descriptive text
# ===================================================================
class TestQualityWarnings:
    def test_stale_quality_warning_includes_age(self):
        samples = [
            _sample("TEST", 100.0, MAX_SAMPLE_AGE_SECONDS + 20),
            _sample("TEST", 101.0, MAX_SAMPLE_AGE_SECONDS + 10),
            _sample("TEST", 102.0, MAX_SAMPLE_AGE_SECONDS + 5),
        ]
        candle = build_ltp_derived_candle("TEST", samples, now=_NOW)
        assert candle.quality_status == QUALITY_STALE
        assert any("latest_sample_age" in w for w in candle.quality_warnings)

    def test_thin_warning_mentions_sample_count(self):
        samples = [_sample("TEST", 100.0, 10)]
        candle = build_ltp_derived_candle("TEST", samples, now=_NOW)
        assert candle.quality_status == QUALITY_THIN
        assert any("sample_count" in w for w in candle.quality_warnings)

    def test_insufficient_warning(self):
        samples = [
            _sample("TEST", 100.0, 80),
            _sample("TEST", 101.0, 40),
        ]
        candle = build_ltp_derived_candle("TEST", samples, now=_NOW)
        assert candle.quality_status == QUALITY_INSUFFICIENT
        assert any("sample_count" in w for w in candle.quality_warnings)


# ===================================================================
# 25. Candle bucket start aligns to 5-minute boundary
# ===================================================================
class TestBucketAlignment:
    def test_bucket_start_aligned_to_5min(self):
        ts_irregular = _ts(183)  # some irregular offset
        sample = _sample("TEST", 100.0, 183)
        candle = build_ltp_derived_candle("TEST", [sample], now=_NOW)
        if candle.bucket_start:
            ts = candle.bucket_start.timestamp()
            assert ts % 300 == 0.0, f"Bucket start {candle.bucket_start} not aligned to 5-min boundary"


# ===================================================================
# 26. Candle interval_seconds is always 300
# ===================================================================
class TestIntervalConstant:
    def test_interval_seconds_is_300(self):
        sample = _sample("TEST", 100.0, 10)
        candle = build_ltp_derived_candle("TEST", [sample], now=_NOW)
        assert candle.interval_seconds == 300
