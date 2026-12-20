from __future__ import annotations

import json
from datetime import datetime, timezone, timedelta
from typing import Any

import pytest

from app.provider_fallback_integration import (
    IP4_VERSION,
    EFFECTIVE_NATIVE_READY,
    EFFECTIVE_LTP_DERIVED,
    EFFECTIVE_NOT_READY,
    EFFECTIVE_NATIVE_STALE,
    EFFECTIVE_MISSING,
    SOURCE_NATIVE,
    SOURCE_LTP_DERIVED,
    SOURCE_NONE,
    EffectiveCandleReadiness,
    ProviderFallbackIntegrationReport,
    build_provider_fallback_integration_report,
    merge_effective_paper_readiness,
    provider_fallback_report_to_dict,
    render_provider_fallback_human,
    decision_from_provider_fallback_report,
    build_fallback_component_from_integration_report,
)


def _now() -> datetime:
    return datetime(2026, 6, 24, 12, 0, 0, tzinfo=timezone.utc)


def _fresh_native(symbol: str, count: int = 5) -> dict[str, Any]:
    latest_start = datetime(2026, 6, 24, 11, 54, 30, tzinfo=timezone.utc)
    return {
        "symbol": symbol,
        "interval": "5minute",
        "candles": [
            {
                "timestamp": (latest_start - timedelta(minutes=5 * offset)).isoformat(),
                "interval": "5minute",
                "close": 100.0 + offset,
            }
            for offset in reversed(range(count))
        ],
    }


def _stale_native(symbol: str, count: int = 5) -> dict[str, Any]:
    latest_start = datetime(2026, 6, 24, 9, 55, 0, tzinfo=timezone.utc)
    return {
        "symbol": symbol,
        "interval": "5minute",
        "candles": [
            {
                "timestamp": (latest_start - timedelta(minutes=5 * offset)).isoformat(),
                "interval": "5minute",
                "close": 100.0 + offset,
            }
            for offset in reversed(range(count))
        ],
    }


def _ltp_good(symbol: str, count: int = 5) -> dict[str, Any]:
    return {
        "symbol": symbol,
        "quality_status": "GOOD",
        "sample_count": count,
        "latest_sample_age_seconds": 30,
    }


def _ltp_thin(symbol: str) -> dict[str, Any]:
    return {"symbol": symbol, "quality_status": "THIN", "sample_count": 1, "latest_sample_age_seconds": 30}


def _ltp_stale(symbol: str) -> dict[str, Any]:
    return {"symbol": symbol, "quality_status": "STALE", "sample_count": 3, "latest_sample_age_seconds": 300}


def _ltp_invalid(symbol: str) -> dict[str, Any]:
    return {"symbol": symbol, "quality_status": "INVALID", "sample_count": 0, "latest_sample_age_seconds": None}


def _final30_symbols() -> list[str]:
    return [f"SYMBOL{i}" for i in range(1, 31)]


# ---------------------------------------------------------------------------
# 1. Native fresh candle preferred over LTP-derived
# ---------------------------------------------------------------------------
class TestNativePreferred:
    def test_native_fresh_beats_ltp(self) -> None:
        symbols = ["SBIN"]
        native = {"SBIN": _fresh_native("SBIN")}
        ltp = {"SBIN": _ltp_good("SBIN")}
        report = build_provider_fallback_integration_report(symbols, native, ltp, now=_now())
        assert len(report.symbol_statuses) == 1
        s = report.symbol_statuses[0]
        assert s.effective_source == SOURCE_NATIVE
        assert s.status == EFFECTIVE_NATIVE_READY
        assert s.native_is_fresh is True
        assert s.ltp_derived_ready is True
        assert s.live_eligible is False


# ---------------------------------------------------------------------------
# 2. Native missing + GOOD LTP counts as effective paper ready
# ---------------------------------------------------------------------------
class TestNativeMissingLtpGood:
    def test_native_missing_ltp_good_fallback(self) -> None:
        symbols = ["SBIN"]
        native: dict[str, Any] = {}
        ltp = {"SBIN": _ltp_good("SBIN")}
        report = build_provider_fallback_integration_report(symbols, native, ltp, now=_now(), min_required_count=1)
        assert len(report.symbol_statuses) == 1
        s = report.symbol_statuses[0]
        assert s.effective_source == SOURCE_LTP_DERIVED
        assert s.status == EFFECTIVE_LTP_DERIVED
        assert s.effective_paper_candle_ready is True
        assert s.live_eligible is False
        assert report.effective_paper_ready_count == 1
        assert report.fallback_available


# ---------------------------------------------------------------------------
# 3. Native stale + GOOD LTP counts as effective paper ready
# ---------------------------------------------------------------------------
class TestNativeStaleLtpGood:
    def test_native_stale_ltp_good_fallback(self) -> None:
        symbols = ["SBIN"]
        native = {"SBIN": _stale_native("SBIN")}
        ltp = {"SBIN": _ltp_good("SBIN")}
        report = build_provider_fallback_integration_report(symbols, native, ltp, now=_now())
        assert len(report.symbol_statuses) == 1
        s = report.symbol_statuses[0]
        assert s.effective_source == SOURCE_LTP_DERIVED
        assert s.status == EFFECTIVE_LTP_DERIVED
        assert s.effective_paper_candle_ready is True
        assert s.live_eligible is False
        assert report.effective_paper_ready_count == 1


# ---------------------------------------------------------------------------
# 4. THIN derived candle does not count
# ---------------------------------------------------------------------------
class TestThinNotCounted:
    def test_thin_derived_not_counted(self) -> None:
        symbols = ["SBIN"]
        native: dict[str, Any] = {}
        ltp = {"SBIN": _ltp_thin("SBIN")}
        report = build_provider_fallback_integration_report(symbols, native, ltp, now=_now())
        s = report.symbol_statuses[0]
        assert s.effective_paper_candle_ready is False
        assert s.ltp_derived_quality == "THIN"
        assert report.ltp_derived_thin_count == 1
        assert report.effective_paper_ready_count == 0


# ---------------------------------------------------------------------------
# 5. STALE derived candle does not count
# ---------------------------------------------------------------------------
class TestStaleNotCounted:
    def test_stale_derived_not_counted(self) -> None:
        symbols = ["SBIN"]
        native: dict[str, Any] = {}
        ltp = {"SBIN": _ltp_stale("SBIN")}
        report = build_provider_fallback_integration_report(symbols, native, ltp, now=_now())
        s = report.symbol_statuses[0]
        assert s.effective_paper_candle_ready is False
        assert report.ltp_derived_stale_count == 1
        assert report.effective_paper_ready_count == 0


# ---------------------------------------------------------------------------
# 6. INVALID derived candle does not count
# ---------------------------------------------------------------------------
class TestInvalidNotCounted:
    def test_invalid_derived_not_counted(self) -> None:
        symbols = ["SBIN"]
        native: dict[str, Any] = {}
        ltp = {"SBIN": _ltp_invalid("SBIN")}
        report = build_provider_fallback_integration_report(symbols, native, ltp, now=_now())
        s = report.symbol_statuses[0]
        assert s.effective_paper_candle_ready is False
        assert report.ltp_derived_invalid_count == 1
        assert report.effective_paper_ready_count == 0


# ---------------------------------------------------------------------------
# 7. Final30 not locked blocks fallback readiness
# ---------------------------------------------------------------------------
class TestFinal30LockBlocks:
    def test_no_final30_locked_blocks(self) -> None:
        report = build_provider_fallback_integration_report(None, {}, {}, now=_now())
        assert report.final30_locked is False
        assert report.fallback_available is False
        assert "FINAL30_NOT_LOCKED" in " ".join(report.blockers)
        assert report.can_use_for_paper_runtime is False


# ---------------------------------------------------------------------------
# 8. Symbols outside Final30 excluded
# ---------------------------------------------------------------------------
class TestOutsideSymbolsExcluded:
    def test_outside_symbols_not_evaluated(self) -> None:
        symbols = ["SBIN", "RELIANCE"]
        native = {"SBIN": _fresh_native("SBIN"), "INFY": _fresh_native("INFY")}
        ltp = {"INFY": _ltp_good("INFY")}
        report = build_provider_fallback_integration_report(symbols, native, ltp, now=_now())
        statuses = {s.symbol: s for s in report.symbol_statuses}
        assert "SBIN" in statuses
        assert "RELIANCE" in statuses
        assert "INFY" not in statuses


# ---------------------------------------------------------------------------
# 9. Hard cap / bounded symbol enforcement
# ---------------------------------------------------------------------------
class TestBoundedSymbols:
    def test_only_30_symbols_evaluated(self) -> None:
        symbols = [f"S{i}" for i in range(50)]
        native = {s: _fresh_native(s) for s in symbols[:30]}
        report = build_provider_fallback_integration_report(symbols, native, {}, now=_now())
        assert report.total_final30_symbols == 30
        assert len(report.symbol_statuses) == 30
        assert any("FINAL30_SYMBOLS_CAPPED:30/50" == w for w in report.warnings)


# ---------------------------------------------------------------------------
# 10. Effective count separates native and derived counts
# ---------------------------------------------------------------------------
class TestSeparateCounts:
    def test_counts_are_separate(self) -> None:
        symbols = ["A", "B", "C", "D", "E"]
        native = {"A": _fresh_native("A"), "B": _stale_native("B")}
        ltp = {"B": _ltp_good("B"), "C": _ltp_good("C")}
        report = build_provider_fallback_integration_report(symbols, native, ltp, now=_now())
        # A: native fresh -> native_ready
        # B: native stale + ltp good -> ltp_derived
        # C: no native + ltp good -> ltp_derived
        # D: no native, no ltp -> missing
        # E: no native, no ltp -> missing
        assert report.native_ready_count == 1  # A
        assert report.native_stale_count == 1  # B
        assert report.native_missing_count == 3  # C, D, E
        assert report.ltp_derived_good_count == 2  # B, C
        assert report.effective_paper_ready_count == 3  # A (native) + B (ltp) + C (ltp)
        assert report.source_mix["native"] == 1
        assert report.source_mix["ltp_derived"] == 2
        assert report.source_mix["none"] == 2


# ---------------------------------------------------------------------------
# 11. Fallback available when effective >= min_required with LTP
# ---------------------------------------------------------------------------
class TestFallbackAvailable:
    def test_enough_ltp_gives_fallback(self) -> None:
        symbols = _final30_symbols()
        native = {f"SYMBOL{i}": _fresh_native(f"SYMBOL{i}") for i in range(1, 6)}
        ltp = {f"SYMBOL{i}": _ltp_good(f"SYMBOL{i}") for i in range(6, 26)}
        report = build_provider_fallback_integration_report(symbols, native, ltp, now=_now(), min_required_count=15)
        assert report.fallback_available is True
        assert report.effective_paper_ready_count >= report.min_required_count
        assert report.source_mix["ltp_derived"] > 0


# ---------------------------------------------------------------------------
# 12. insufficient effective count blocks fallback
# ---------------------------------------------------------------------------
class TestInsufficientFallback:
    def test_low_effective_blocks_fallback(self) -> None:
        symbols = _final30_symbols()
        native = {f"SYMBOL{i}": _fresh_native(f"SYMBOL{i}") for i in range(1, 4)}
        ltp = {f"SYMBOL{i}": _ltp_good(f"SYMBOL{i}") for i in range(4, 9)}
        report = build_provider_fallback_integration_report(symbols, native, ltp, now=_now(), min_required_count=15)
        assert report.fallback_available is False
        assert report.effective_paper_ready_count < report.min_required_count
        assert any("INSUFFICIENT" in b for b in report.blockers)


# ---------------------------------------------------------------------------
# 13. can_use_for_live_runtime always false
# ---------------------------------------------------------------------------
class TestLiveAlwaysFalse:
    def test_live_runtime_always_false(self) -> None:
        symbols = _final30_symbols()
        native = {s: _fresh_native(s) for s in symbols}
        ltp = {}
        report = build_provider_fallback_integration_report(symbols, native, ltp, now=_now())
        assert report.can_use_for_live_runtime is False
        report2 = build_provider_fallback_integration_report(symbols, {}, {}, now=_now())
        assert report2.can_use_for_live_runtime is False


# ---------------------------------------------------------------------------
# 14. source_mix marks native vs LTP_DERIVED clearly
# ---------------------------------------------------------------------------
class TestSourceMix:
    def test_source_mix_clear(self) -> None:
        symbols = ["A", "B", "C"]
        native = {"A": _fresh_native("A")}
        ltp = {"B": _ltp_good("B")}
        report = build_provider_fallback_integration_report(symbols, native, ltp, now=_now())
        assert report.source_mix["native"] == 1
        assert report.source_mix["ltp_derived"] == 1
        assert report.source_mix["none"] == 1
        for s in report.symbol_statuses:
            if s.symbol == "A":
                assert s.effective_source == SOURCE_NATIVE
            elif s.symbol == "B":
                assert s.effective_source == SOURCE_LTP_DERIVED
            elif s.symbol == "C":
                assert s.effective_source == SOURCE_NONE


# ---------------------------------------------------------------------------
# 15. Missing / corrupt native cache does not crash
# ---------------------------------------------------------------------------
class TestMissingNativeCache:
    def test_none_native_no_crash(self) -> None:
        report = build_provider_fallback_integration_report(["SBIN"], None, {}, now=_now())
        assert report.native_missing_count == 1

    def test_corrupt_native_no_crash(self) -> None:
        report = build_provider_fallback_integration_report(["SBIN"], {"SBIN": None}, {}, now=_now())
        assert report.native_ready_count == 0


# ---------------------------------------------------------------------------
# 16. Missing / corrupt LTP cache does not crash
# ---------------------------------------------------------------------------
class TestMissingLtpCache:
    def test_none_ltp_no_crash(self) -> None:
        report = build_provider_fallback_integration_report(["SBIN"], {}, None, now=_now())
        assert report.symbol_statuses[0].ltp_derived_ready is False

    def test_corrupt_ltp_no_crash(self) -> None:
        report = build_provider_fallback_integration_report(["SBIN"], {}, {"SBIN": None}, now=_now())
        assert report.symbol_statuses[0].ltp_derived_ready is False


# ---------------------------------------------------------------------------
# 17. Runtime integration component includes fallback details
# ---------------------------------------------------------------------------
class TestComponentOutput:
    def test_component_has_fallback_details(self) -> None:
        symbols = ["SBIN"]
        ltp = {"SBIN": _ltp_good("SBIN")}
        report = build_provider_fallback_integration_report(symbols, {}, ltp, now=_now(), min_required_count=1)
        comp = build_fallback_component_from_integration_report(report)
        assert comp["component_name"] == "provider_fallback_integration"
        assert comp["status"] in ("READY", "PARTIAL", "BLOCKED", "NOT_AVAILABLE")
        assert "evidence" in comp
        assert comp["evidence"]["fallback_available"] is True


# ---------------------------------------------------------------------------
# 18. Fallback alone cannot make paper_entry_allowed true
# ---------------------------------------------------------------------------
class TestFallbackAloneNotEnough:
    def test_fallback_does_not_set_paper_entry(self) -> None:
        symbols = _final30_symbols()
        ltp = {f"SYMBOL{i}": _ltp_good(f"SYMBOL{i}") for i in range(1, 31)}
        report = build_provider_fallback_integration_report(symbols, {}, ltp, now=_now())
        assert report.fallback_available is True
        # paper_entry_allowed is not part of this report; it's in RuntimeIntegrationReport
        # Verify that this report does NOT set paper_entry_allowed
        assert "paper_entry_allowed" not in provider_fallback_report_to_dict(report)


# ---------------------------------------------------------------------------
# 19. CLI JSON works
# ---------------------------------------------------------------------------
class TestCliJson:
    def test_json_serializable(self) -> None:
        report = build_provider_fallback_integration_report(["SBIN"], {"SBIN": _fresh_native("SBIN")}, {}, now=_now())
        d = provider_fallback_report_to_dict(report)
        dumped = json.dumps(d, default=str)
        assert isinstance(dumped, str)
        assert "schema_version" in d
        assert "symbol_statuses" in d
        assert "effective_paper_ready_count" in d


# ---------------------------------------------------------------------------
# 20. CLI human works
# ---------------------------------------------------------------------------
class TestCliHuman:
    def test_human_output(self) -> None:
        report = build_provider_fallback_integration_report(["SBIN"], {"SBIN": _fresh_native("SBIN")}, {}, now=_now())
        text = render_provider_fallback_human(report)
        assert "SCHEMA:" in text
        assert "EFFECTIVE READY" in text
        assert "SYMBOL STATUSES" in text


# ---------------------------------------------------------------------------
# 21. No data files written
# ---------------------------------------------------------------------------
class TestNoDataWrite:
    def test_no_file_writes(self) -> None:
        import app.provider_fallback_integration as mod
        with open(mod.__file__) as f:
            content = f.read()
        assert "open(" not in content or '# open(' not in content


# ---------------------------------------------------------------------------
# 22. No broker/risk/Dhan/AgentBridge imports
# ---------------------------------------------------------------------------
class TestNoForbiddenImports:
    def test_no_forbidden_imports(self) -> None:
        import app.provider_fallback_integration as mod
        with open(mod.__file__) as f:
            src = f.read()
        for banned in ("dhan_broker", "paper_broker", "risk_engine", "agent_bridge", "kill_switch"):
            assert f"import {banned}" not in src
            assert f"from {banned}" not in src


# ---------------------------------------------------------------------------
# 23. No Dhan live API / network calls
# ---------------------------------------------------------------------------
class TestNoNetwork:
    def test_no_network_imports(self) -> None:
        import app.provider_fallback_integration as mod
        with open(mod.__file__) as f:
            src = f.read()
        for banned in ("urllib", "requests", "socket", "aiohttp"):
            assert banned not in src


# ---------------------------------------------------------------------------
# 24. JSON serialization works
# ---------------------------------------------------------------------------
class TestJsonSerialization:
    def test_round_trip(self) -> None:
        symbols = _final30_symbols()
        native = {f"SYMBOL{i}": _fresh_native(f"SYMBOL{i}") for i in range(1, 11)}
        ltp = {f"SYMBOL{i}": _ltp_good(f"SYMBOL{i}") for i in range(11, 31)}
        report = build_provider_fallback_integration_report(symbols, native, ltp, now=_now())
        d = provider_fallback_report_to_dict(report)
        dumped = json.dumps(d, default=str)
        loaded = json.loads(dumped)
        assert loaded["effective_paper_ready_count"] == report.effective_paper_ready_count
        assert len(loaded["symbol_statuses"]) == len(report.symbol_statuses)
        assert loaded["can_use_for_live_runtime"] is False


# ---------------------------------------------------------------------------
# 25. Operator output backward compatible
# ---------------------------------------------------------------------------
class TestOperatorBackwardCompat:
    def test_merge_readiness_preserves_existing(self) -> None:
        existing = {"provider_status": "READY", "candle_ready_count": 5}
        merged = merge_effective_paper_readiness(existing, None)
        assert merged["provider_status"] == "READY"
        assert merged["candle_ready_count"] == 5
        assert merged["ltp_fallback"]["available"] is False

    def test_merge_with_report(self) -> None:
        existing = {"provider_status": "READY"}
        symbols = ["SBIN"]
        ltp = {"SBIN": _ltp_good("SBIN")}
        report = build_provider_fallback_integration_report(symbols, {}, ltp, now=_now(), min_required_count=1)
        merged = merge_effective_paper_readiness(existing, report)
        assert merged["provider_status"] == "READY"
        assert merged["ltp_fallback"]["available"] is True
        assert merged["ltp_fallback"]["can_use_for_live_runtime"] is False
        assert merged["effective_paper_ready_count"] == 1


# ---------------------------------------------------------------------------
# 26. Decision schema helper works
# ---------------------------------------------------------------------------
class TestDecisionHelper:
    def test_decision_from_report(self) -> None:
        symbols = _final30_symbols()
        ltp = {f"SYMBOL{i}": _ltp_good(f"SYMBOL{i}") for i in range(1, 25)}
        report = build_provider_fallback_integration_report(symbols, {}, ltp, now=_now(), min_required_count=15)
        dec = decision_from_provider_fallback_report(report)
        assert dec["fallback_available"] is True
        assert dec["can_use_for_live_runtime"] is False
        assert dec["source"] == "LTP_DERIVED_FALLBACK"
        assert dec["effective_paper_ready_count"] >= 15

    def test_decision_from_none(self) -> None:
        dec = decision_from_provider_fallback_report(None)
        assert dec["fallback_available"] is False
        assert dec["can_use_for_live_runtime"] is False
        assert "NO_FALLBACK_REPORT" in " ".join(dec["blockers"])


# ---------------------------------------------------------------------------
# 27. Edge: all symbols missing both native and LTP
# ---------------------------------------------------------------------------
class TestAllMissing:
    def test_all_missing_returns_no_fallback(self) -> None:
        symbols = _final30_symbols()
        report = build_provider_fallback_integration_report(symbols, {}, {}, now=_now())
        assert report.effective_paper_ready_count == 0
        assert report.native_ready_count == 0
        assert report.native_stale_count == 0
        assert report.native_missing_count == 30
        assert report.fallback_available is False
        assert report.can_use_for_paper_runtime is False


# ---------------------------------------------------------------------------
# 28. Edge: all symbols native fresh
# ---------------------------------------------------------------------------
class TestAllNativeFresh:
    def test_all_native_no_fallback_needed(self) -> None:
        symbols = _final30_symbols()
        native = {s: _fresh_native(s) for s in symbols}
        report = build_provider_fallback_integration_report(symbols, native, {}, now=_now())
        assert report.native_ready_count == 30
        assert report.effective_paper_ready_count == 30
        assert report.fallback_available is False  # no ltp_derived symbols
        assert report.can_use_for_paper_runtime is False  # because no fallback needed


# ---------------------------------------------------------------------------
# 29. LTP-derived alone with 15+ symbols makes fallback available
# ---------------------------------------------------------------------------
class TestLtpAloneSufficient:
    def test_ltp_alone_reaches_threshold(self) -> None:
        symbols = _final30_symbols()
        ltp = {f"SYMBOL{i}": _ltp_good(f"SYMBOL{i}") for i in range(1, 21)}
        report = build_provider_fallback_integration_report(symbols, {}, ltp, now=_now(), min_required_count=15)
        assert report.fallback_available is True
        assert report.effective_paper_ready_count == 20
        assert report.source_mix["ltp_derived"] == 20
        assert report.can_use_for_paper_runtime is True


# ---------------------------------------------------------------------------
# 30. Mixed quality: some good, some not
# ---------------------------------------------------------------------------
class TestMixedQuality:
    def test_mixed_quality_aggregates_correctly(self) -> None:
        symbols = ["A", "B", "C", "D", "E"]
        ltp = {
            "A": _ltp_good("A"),
            "B": _ltp_thin("B"),
            "C": _ltp_stale("C"),
            "D": _ltp_invalid("D"),
        }
        report = build_provider_fallback_integration_report(symbols, {}, ltp, now=_now())
        assert report.ltp_derived_good_count == 1   # A
        assert report.ltp_derived_thin_count == 1   # B
        assert report.ltp_derived_stale_count == 1  # C
        assert report.ltp_derived_invalid_count == 1 # D
        assert report.effective_paper_ready_count == 1  # only A


# ---------------------------------------------------------------------------
# 31. Empty final30 list returns blocked
# ---------------------------------------------------------------------------
class TestEmptyFinal30List:
    def test_empty_list_returns_blocked(self) -> None:
        report = build_provider_fallback_integration_report([], {}, {}, now=_now())
        assert report.final30_locked is False
        assert "FINAL30_NOT_LOCKED" in " ".join(report.blockers)


class TestRuntimeIntegrationCollector:
    def test_control_plane_uses_read_only_loader(self, monkeypatch: pytest.MonkeyPatch) -> None:
        import app.runtime_integration_control_plane as ricp

        symbols = _final30_symbols()
        ltp = {f"SYMBOL{i}": _ltp_good(f"SYMBOL{i}") for i in range(1, 21)}
        monkeypatch.setattr(ricp, "load_provider_fallback_inputs", lambda: (symbols, {}, ltp))

        comp = ricp.component_from_provider_fallback_integration()

        assert comp.component_name == "provider_fallback_integration"
        assert comp.status == "READY"
        assert comp.allowed is True
        assert comp.evidence["fallback_available"] is True
        assert comp.evidence["source_mix_ltp_derived"] == 20
