from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.morning_failure_matrix import (
    FailureEntry,
    FAILURE_MATRIX,
    lookup_failure,
    lookup_by_name,
    search_failures,
    matrix_summary,
)


class TestFailureMatrixStructure:
    def test_has_120_entries(self):
        assert len(FAILURE_MATRIX) >= 120, f"Expected >= 120 entries, got {len(FAILURE_MATRIX)}"

    def test_all_entries_have_required_fields(self):
        for entry in FAILURE_MATRIX:
            assert entry.code > 0, f"Entry {entry.name} missing code"
            assert entry.name, f"Entry {entry.code} missing name"
            assert entry.detector, f"Entry {entry.code} missing detector"
            assert entry.severity in ("BLOCKER", "WARNING", "INFO"), f"Entry {entry.code} invalid severity: {entry.severity}"
            assert entry.repair, f"Entry {entry.code} missing repair"
            assert entry.fallback, f"Entry {entry.code} missing fallback"

    def test_unique_codes(self):
        codes = [e.code for e in FAILURE_MATRIX]
        assert len(codes) == len(set(codes)), "Duplicate failure codes found"

    def test_unique_names(self):
        names = [e.name for e in FAILURE_MATRIX]
        assert len(names) == len(set(names)), "Duplicate failure names found"

    def test_codes_sequential(self):
        codes = sorted([e.code for e in FAILURE_MATRIX])
        expected = list(range(1, len(FAILURE_MATRIX) + 1))
        assert codes == expected, f"Codes not sequential: {codes[:10]}..."


class TestFailureSeverity:
    def test_blockers_exist(self):
        blockers = [e for e in FAILURE_MATRIX if e.severity == "BLOCKER"]
        assert len(blockers) > 0

    def test_warnings_exist(self):
        warnings = [e for e in FAILURE_MATRIX if e.severity == "WARNING"]
        assert len(warnings) > 0

    def test_info_exist(self):
        infos = [e for e in FAILURE_MATRIX if e.severity == "INFO"]
        assert len(infos) > 0


class TestLookupFunctions:
    def test_lookup_failure_exists(self):
        entry = lookup_failure(1)
        assert entry is not None
        assert entry.code == 1

    def test_lookup_failure_not_found(self):
        entry = lookup_failure(999)
        assert entry is None

    def test_lookup_by_name(self):
        entry = lookup_by_name("PYTHONPATH missing")
        assert entry is not None
        assert entry.code == 1

    def test_lookup_by_name_case_insensitive(self):
        entry = lookup_by_name("pythonpath missing")
        assert entry is not None

    def test_lookup_by_name_not_found(self):
        entry = lookup_by_name("nonexistent failure")
        assert entry is None

    def test_search_failures(self):
        results = search_failures("PYTHONPATH")
        assert len(results) >= 1

    def test_search_failures_empty(self):
        results = search_failures("zzzznonexistent")
        assert len(results) == 0


class TestMatrixSummary:
    def test_summary_structure(self):
        s = matrix_summary()
        assert "total" in s
        assert "blockers" in s
        assert "warnings" in s
        assert "info" in s
        assert s["total"] == len(FAILURE_MATRIX)
        assert s["blockers"] == len([e for e in FAILURE_MATRIX if e.severity == "BLOCKER"])
        assert s["warnings"] == len([e for e in FAILURE_MATRIX if e.severity == "WARNING"])
        assert s["info"] == len([e for e in FAILURE_MATRIX if e.severity == "INFO"])


class TestSpecificFailures:
    def test_live_flag_failure(self):
        entry = lookup_by_name("live flag true")
        assert entry is not None
        assert entry.severity == "BLOCKER"
        assert entry.code == 101

    def test_real_broker_path(self):
        entry = lookup_by_name("real broker order path reachable")
        assert entry is not None
        assert entry.severity == "BLOCKER"

    def test_credentials_printed(self):
        entry = lookup_by_name("credentials printed")
        assert entry is not None
        assert entry.severity == "BLOCKER"

    def test_wrong_trading_mode(self):
        entry = lookup_by_name("wrong trading mode")
        assert entry is not None
        assert entry.severity == "BLOCKER"

    def test_full_scan_attempted(self):
        entry = lookup_by_name("full scan attempted")
        assert entry is not None
        assert entry.severity == "BLOCKER"

    def test_dhan_token_missing(self):
        entry = lookup_by_name("Dhan token missing")
        assert entry is not None
        assert entry.severity == "BLOCKER"

    def test_no_valid_setup_is_info(self):
        entry = lookup_by_name("no valid setup")
        assert entry is not None
        assert entry.severity == "INFO"

    def test_market_holiday_info(self):
        entry = lookup_by_name("market holiday")
        assert entry is not None
        assert entry.severity == "INFO"

    def test_post_market_info(self):
        entry = lookup_by_name("post-market")
        assert entry is not None
        assert entry.severity == "INFO"

    def test_paper_session_stopped_zero_positions(self):
        entry = lookup_by_name("paper session with zero positions stopped")
        assert entry is not None
        assert entry.severity == "INFO"

    def test_broad_universe_stale_non_blocking(self):
        entry = lookup_by_name("broad universe stale LTP")
        assert entry is not None
        assert entry.severity == "INFO"

    def test_valid_setup_reason_is_not_blocker(self):
        no_trade_reasons = [
            "weak score",
            "low volume",
            "change percent below threshold",
            "stale signal timestamp",
            "no valid setup",
            "trade notional cap",
        ]
        for reason in no_trade_reasons:
            entry = lookup_by_name(reason)
            assert entry is not None, f"Entry not found: {reason}"
            assert entry.severity in ("INFO", "WARNING"), f"{reason} should not be BLOCKER"


class TestFailureMatrixConsistency:
    def test_no_secrets_in_failure_matrix(self):
        matrix_text = str([e.__dict__ for e in FAILURE_MATRIX if hasattr(e, "__dict__")])
        assert "DHAN_ACCESS_TOKEN" not in matrix_text
        assert "DHAN_CLIENT_ID" not in matrix_text

    def test_test_coverage_tracked(self):
        covered = [e for e in FAILURE_MATRIX if e.test_coverage]
        assert len(covered) > 0

    def test_all_blockers_have_stop_command(self):
        blockers = [e for e in FAILURE_MATRIX if e.severity == "BLOCKER"]
        for b in blockers:
            assert b.next_command, f"Blocker {b.code} missing next_command"
