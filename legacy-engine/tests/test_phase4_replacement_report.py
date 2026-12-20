from __future__ import annotations

from copy import deepcopy

import pytest

from app.phase4.replacement_report import (
    SECTION_NAME,
    build_replacement_report_section,
    safe_list,
    safe_str,
    summarize_replacement_report_section,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _sample_plan(
    status: str = "APPROVED_ADVISORY",
    recs: list | None = None,
    blocked: list | None = None,
    retained: list | None = None,
    override_slots: list | None = None,
    warnings: list | None = None,
    reasons: list | None = None,
) -> dict:
    return {
        "model_version": "CONTROLLED_INTRADAY_REPLACEMENT_V1",
        "status": status,
        "override_slots": override_slots or [],
        "replacement_recommendations": recs or [],
        "blocked_symbols": blocked or [],
        "retained_symbols": retained or [],
        "policy": {"enabled": True, "advisory_only": True},
        "warnings": warnings or [],
        "reasons": reasons or [],
        "advisory_only": True,
    }


def _recommendation(
    candidate: str = "C1",
    replace: str = "F1",
    score: float = 85.0,
    pulse_score: float = 88.0,
    **overrides,
) -> dict:
    rec = {
        "candidate_symbol": candidate,
        "replace_symbol": replace,
        "replacement_score": score,
        "candidate_pulse_score": pulse_score,
        "removal_reason": f"REMOVE_{replace}_FOR_REPLACEMENT",
        "acceptance_reasons": ["PULSE_SCORE_OK"],
        "warnings": [],
        "advisory_only": True,
        **overrides,
    }
    return rec


def _override_slot(symbol: str = "C1", rank: int = 1, **overrides) -> dict:
    slot = {
        "symbol": symbol,
        "rank": rank,
        "pulse_score": 88.0,
        "sector": "TECH",
        "reasons": ["STRONG_PULSE_SCORE"],
        "warnings": [],
        "advisory_only": True,
        **overrides,
    }
    return slot


def _blocked_symbol(symbol: str = "B1", reason: str = "BLOCKED", **overrides) -> dict:
    bs = {
        "symbol": symbol,
        "reason": reason,
        "reasons": [reason],
        "warnings": [],
        "advisory_only": True,
        **overrides,
    }
    return bs


def _retained_symbol(symbol: str = "R1", reason: str = "OPEN_POSITION_PROTECTED", **overrides) -> dict:
    rs = {
        "symbol": symbol,
        "reason": reason,
        "protected": True,
        "advisory_only": True,
        **overrides,
    }
    return rs


# ===================================================================
# A. Shape and missing plan
# ===================================================================

class TestShapeAndMissingPlan:
    def test_missing_plan_returns_not_available_shape_exact(self):
        result = build_replacement_report_section()
        assert result["section_name"] == SECTION_NAME
        assert result["status"] == "NOT_AVAILABLE"
        assert result["summary"] == "Controlled replacement plan not computed. No advisory available."
        assert result["override_slots"] == []
        assert result["replacement_recommendations"] == []
        assert result["blocked_symbols"] == []
        assert result["retained_symbols"] == []
        assert result["warnings"] == ["NO_PLAN_DATA"]
        assert result["reasons"] == ["NO_PLAN_DATA"]
        assert result["advisory_only"] is True
        assert result["replacement_applied"] is False

    def test_none_plan_returns_not_available(self):
        result = build_replacement_report_section(None)
        assert result["status"] == "NOT_AVAILABLE"

    def test_empty_plan_returns_not_available(self):
        result = build_replacement_report_section({})
        assert result["status"] == "NOT_AVAILABLE"

    def test_non_dict_plan_returns_not_available(self):
        result = build_replacement_report_section("not a dict")
        assert result["status"] == "NOT_AVAILABLE"

    def test_output_shape_exact(self):
        plan = _sample_plan("APPROVED_ADVISORY")
        result = build_replacement_report_section(plan)
        expected_keys = {
            "section_name", "status", "summary",
            "override_slots", "replacement_recommendations",
            "blocked_symbols", "retained_symbols",
            "warnings", "reasons",
            "advisory_only", "replacement_applied",
        }
        assert set(result.keys()) == expected_keys
        assert len(result.keys()) == len(expected_keys)

    def test_section_name_contains_advisory(self):
        assert "ADVISORY" in SECTION_NAME

    def test_advisory_only_true(self):
        plan = _sample_plan("APPROVED_ADVISORY")
        result = build_replacement_report_section(plan)
        assert result["advisory_only"] is True

    def test_replacement_applied_false(self):
        plan = _sample_plan("APPROVED_ADVISORY")
        result = build_replacement_report_section(plan)
        assert result["replacement_applied"] is False


# ===================================================================
# B. Status handling
# ===================================================================

class TestStatusHandling:
    def test_data_insufficient_shown_honestly(self):
        plan = _sample_plan("DATA_INSUFFICIENT")
        result = build_replacement_report_section(plan)
        assert result["status"] == "DATA_INSUFFICIENT"
        assert "data insufficient" in result["summary"].lower()
        assert result["replacement_recommendations"] == []

    def test_blocked_plan_has_no_recommendations(self):
        plan = _sample_plan("BLOCKED")
        result = build_replacement_report_section(plan)
        assert result["status"] == "BLOCKED"
        assert result["replacement_recommendations"] == []

    def test_rejected_plan_has_no_recommendations(self):
        plan = _sample_plan("REJECTED")
        result = build_replacement_report_section(plan)
        assert result["status"] == "REJECTED"
        assert result["replacement_recommendations"] == []

    def test_approved_advisory_plan_has_recommendations(self):
        plan = _sample_plan("APPROVED_ADVISORY", recs=[_recommendation()])
        result = build_replacement_report_section(plan)
        assert result["status"] == "APPROVED_ADVISORY"
        assert len(result["replacement_recommendations"]) == 1

    def test_unknown_status_becomes_not_available(self):
        plan = _sample_plan("SOME_UNKNOWN_STATUS")
        result = build_replacement_report_section(plan)
        assert result["status"] == "NOT_AVAILABLE"

    def test_unknown_status_has_warning_and_reason(self):
        plan = _sample_plan("SOME_UNKNOWN_STATUS")
        result = build_replacement_report_section(plan)
        assert "UNKNOWN_PLAN_STATUS" in result["warnings"]
        assert "UNKNOWN_PLAN_STATUS" in result["reasons"]

    def test_status_values_limited(self):
        plan = _sample_plan("APPROVED_ADVISORY")
        result = build_replacement_report_section(plan)
        assert result["status"] in (
            "BLOCKED", "APPROVED_ADVISORY", "REJECTED",
            "DATA_INSUFFICIENT", "NOT_AVAILABLE",
        )


# ===================================================================
# C. Sanitization
# ===================================================================

class TestSanitization:
    def test_private_keys_removed_from_recommendations(self):
        rec = _recommendation(
            accepted=True,
            blocked=False,
            blocked_reason=None,
            _internal="secret",
            _debug="debug",
        )
        plan = _sample_plan("APPROVED_ADVISORY", recs=[rec])
        result = build_replacement_report_section(plan)
        for r in result["replacement_recommendations"]:
            assert "accepted" not in r
            assert "blocked" not in r
            assert "blocked_reason" not in r
            assert "_internal" not in r
            assert "_debug" not in r

    def test_private_keys_removed_from_override_slots(self):
        slot = _override_slot(accepted=True, _internal="x")
        plan = _sample_plan("APPROVED_ADVISORY", override_slots=[slot])
        result = build_replacement_report_section(plan)
        for s in result["override_slots"]:
            assert "accepted" not in s
            assert "_internal" not in s

    def test_private_keys_removed_from_blocked_symbols(self):
        bs = _blocked_symbol(accepted=True, _internal="x")
        plan = _sample_plan("BLOCKED", blocked=[bs])
        result = build_replacement_report_section(plan)
        for b in result["blocked_symbols"]:
            assert "accepted" not in b
            assert "_internal" not in b

    def test_private_keys_removed_from_retained_symbols(self):
        rs = _retained_symbol(accepted=True, _internal="x")
        plan = _sample_plan("APPROVED_ADVISORY", retained=[rs])
        result = build_replacement_report_section(plan)
        for r in result["retained_symbols"]:
            assert "accepted" not in r
            assert "_internal" not in r

    def test_nested_advisory_only_for_recommendations(self):
        plan = _sample_plan("APPROVED_ADVISORY", recs=[_recommendation(advisory_only=False)])
        result = build_replacement_report_section(plan)
        for r in result["replacement_recommendations"]:
            assert r["advisory_only"] is True

    def test_nested_advisory_only_for_override_slots(self):
        plan = _sample_plan("APPROVED_ADVISORY", override_slots=[_override_slot(advisory_only=False)])
        result = build_replacement_report_section(plan)
        for s in result["override_slots"]:
            assert s["advisory_only"] is True

    def test_nested_advisory_only_for_blocked_symbols(self):
        plan = _sample_plan("BLOCKED", blocked=[_blocked_symbol(advisory_only=False)])
        result = build_replacement_report_section(plan)
        for b in result["blocked_symbols"]:
            assert b["advisory_only"] is True

    def test_nested_advisory_only_for_retained_symbols(self):
        plan = _sample_plan("APPROVED_ADVISORY", retained=[_retained_symbol(advisory_only=False)])
        result = build_replacement_report_section(plan)
        for r in result["retained_symbols"]:
            assert r["advisory_only"] is True

    def test_nested_replacement_applied_not_leaked(self):
        rec = _recommendation(replacement_applied=True)
        plan = _sample_plan("APPROVED_ADVISORY", recs=[rec])
        result = build_replacement_report_section(plan)
        for r in result["replacement_recommendations"]:
            assert "replacement_applied" not in r

    def test_blocked_plan_recommendations_forced_empty_even_if_input_has_recommendations(self):
        plan = _sample_plan("BLOCKED", recs=[_recommendation()])
        result = build_replacement_report_section(plan)
        assert result["replacement_recommendations"] == []

    def test_rejected_plan_recommendations_forced_empty_even_if_input_has_recommendations(self):
        plan = _sample_plan("REJECTED", recs=[_recommendation()])
        result = build_replacement_report_section(plan)
        assert result["replacement_recommendations"] == []

    def test_data_insufficient_plan_recommendations_forced_empty_even_if_input_has_recommendations(self):
        plan = _sample_plan("DATA_INSUFFICIENT", recs=[_recommendation()])
        result = build_replacement_report_section(plan)
        assert result["replacement_recommendations"] == []


# ===================================================================
# D. Lists and summary
# ===================================================================

class TestListsAndSummary:
    def test_blocked_symbols_rendered_safely(self):
        plan = _sample_plan("BLOCKED", blocked=[_blocked_symbol("B1")])
        result = build_replacement_report_section(plan)
        assert len(result["blocked_symbols"]) == 1
        bs = result["blocked_symbols"][0]
        assert bs["symbol"] == "B1"

    def test_override_slots_rendered_safely(self):
        plan = _sample_plan("APPROVED_ADVISORY", override_slots=[_override_slot("C1")])
        result = build_replacement_report_section(plan)
        assert len(result["override_slots"]) == 1
        slot = result["override_slots"][0]
        assert slot["symbol"] == "C1"

    def test_retained_symbols_rendered_safely(self):
        plan = _sample_plan("APPROVED_ADVISORY", retained=[_retained_symbol("R1")])
        result = build_replacement_report_section(plan)
        assert len(result["retained_symbols"]) == 1
        rs = result["retained_symbols"][0]
        assert rs["symbol"] == "R1"

    def test_warnings_and_reasons_are_lists(self):
        plan = _sample_plan(
            "APPROVED_ADVISORY",
            warnings=["WARN1"],
            reasons=["REASON1"],
        )
        result = build_replacement_report_section(plan)
        assert isinstance(result["warnings"], list)
        assert isinstance(result["reasons"], list)

    def test_summary_safe_and_short(self):
        plan = _sample_plan("APPROVED_ADVISORY")
        result = build_replacement_report_section(plan)
        assert isinstance(result["summary"], str)
        assert len(result["summary"]) > 0
        assert len(result["summary"]) < 500

    def test_summary_contains_advisory_only(self):
        plan = _sample_plan("BLOCKED")
        result = build_replacement_report_section(plan)
        assert "advisory" in result["summary"].lower()

    def test_summary_contains_no_replacement_applied(self):
        plan = _sample_plan("APPROVED_ADVISORY")
        result = build_replacement_report_section(plan)
        assert "no replacement applied" in result["summary"].lower()

    def test_no_actionable_language_in_all_status_summaries(self):
        forbidden = ["replace now", "apply replacement", "execute swap",
                     "swap now", "trade now", "order", "buy", "sell"]
        for status in ("BLOCKED", "REJECTED", "DATA_INSUFFICIENT", "APPROVED_ADVISORY"):
            plan = _sample_plan(status)
            if status == "APPROVED_ADVISORY":
                plan["replacement_recommendations"] = [_recommendation()]
            result = build_replacement_report_section(plan)
            low = result["summary"].lower()
            for term in forbidden:
                assert term not in low, f"Found forbidden term '{term}' in summary for {status}"


# ===================================================================
# E. No mutation / purity
# ===================================================================

class TestNoMutation:
    def test_no_input_plan_mutation(self):
        plan = _sample_plan("APPROVED_ADVISORY", recs=[_recommendation()])
        plan_copy = deepcopy(plan)
        build_replacement_report_section(plan)
        assert plan == plan_copy

    def test_no_mutation_of_nested_lists(self):
        recs = [_recommendation()]
        plan = _sample_plan("APPROVED_ADVISORY", recs=recs)
        recs_copy = deepcopy(recs)
        build_replacement_report_section(plan)
        assert recs == recs_copy

    def test_deterministic_output(self):
        plan = _sample_plan("APPROVED_ADVISORY", recs=[
            _recommendation("B"),
            _recommendation("A"),
        ])
        r1 = build_replacement_report_section(plan)
        r2 = build_replacement_report_section(plan)
        assert r1 == r2


# ===================================================================
# F. Source safety
# ===================================================================

class TestSourceSafety:
    def test_no_file_io_terms(self):
        import inspect
        from app.phase4 import replacement_report as rr_module
        source = inspect.getsource(rr_module)
        for term in ["write_json", "read_json", "open(", "pathlib"]:
            assert term not in source, f"Found forbidden term: {term}"

    def test_no_dhan_provider_broker_imports(self):
        import inspect
        from app.phase4 import replacement_report as rr_module
        source = inspect.getsource(rr_module)
        lower_src = source.lower()
        for term in ["dhan", "broker", "paper_broker", "broker_router"]:
            assert term not in lower_src, f"Found forbidden term: {term}"

    def test_no_storage_imports(self):
        import inspect
        from app.phase4 import replacement_report as rr_module
        source = inspect.getsource(rr_module)
        assert "storage" not in source

    def test_no_risk_guard_imports(self):
        import inspect
        from app.phase4 import replacement_report as rr_module
        source = inspect.getsource(rr_module)
        lower_src = source.lower()
        for term in ["risk_engine", "state_guard", "runtime_guard"]:
            assert term not in lower_src, f"Found forbidden term: {term}"

    def test_no_universe_final30_imports(self):
        import inspect
        from app.phase4 import replacement_report as rr_module
        source = inspect.getsource(rr_module)
        lower_src = source.lower()
        for term in ["final30_guard", "adaptive_universe", "universe_discovery",
                      "lock_final_30_for_today", "create_progressive_lock"]:
            assert term not in lower_src, f"Found forbidden term: {term}"

    def test_no_order_execution_terms(self):
        import inspect
        from app.phase4 import replacement_report as rr_module
        source = inspect.getsource(rr_module)
        lower_src = source.lower()
        for term in ["place_order", "send_order", "modify_order",
                      "cancel_order", "approve_trade", "execute_trade"]:
            assert term not in lower_src, f"Found forbidden term: {term}"

    def test_no_runtime_integration_terms(self):
        import inspect
        from app.phase4 import replacement_report as rr_module
        source = inspect.getsource(rr_module)
        lower_src = source.lower()
        for term in ["provider_call", "api_call"]:
            assert term not in lower_src, f"Found forbidden term: {term}"

    def test_no_full_scan_terms(self):
        import inspect
        from app.phase4 import replacement_report as rr_module
        source = inspect.getsource(rr_module)
        lower_src = source.lower()
        for term in ["scan_universe", "scan_nse", "fetch_live"]:
            assert term not in lower_src, f"Found forbidden term: {term}"

    def test_no_replacement_policy_mutation_terms(self):
        import inspect
        from app.phase4 import replacement_report as rr_module
        source = inspect.getsource(rr_module)
        lower_src = source.lower()
        for term in ["final30_intraday_replacement_enabled", "replacement_policy"]:
            assert term not in lower_src, f"Found forbidden term: {term}"

    def test_no_env_access_terms(self):
        import inspect
        from app.phase4 import replacement_report as rr_module
        source = inspect.getsource(rr_module)
        for term in ["os.environ", "dotenv", ".env"]:
            assert term not in source, f"Found forbidden term: {term}"

    def test_no_app_internal_imports(self):
        import inspect
        from app.phase4 import replacement_report as rr_module
        source = inspect.getsource(rr_module)
        assert "import app." not in source
        assert "from app." not in source


# ===================================================================
# G. Regression / compile
# ===================================================================

class TestRegression:
    def test_module_imports_cleanly(self):
        from app.phase4 import replacement_report
        assert replacement_report.SECTION_NAME == "CONTROLLED_REPLACEMENT_ADVISORY"

    def test_compileall_safe(self):
        import py_compile
        import tempfile
        with tempfile.NamedTemporaryFile(suffix=".pyc", delete=True) as tmp:
            py_compile.compile(
                "app/phase4/replacement_report.py",
                cfile=tmp.name,
                doraise=True,
            )

    def test_safe_str_none(self):
        assert safe_str(None) == ""

    def test_safe_str_valid(self):
        assert safe_str("hello") == "hello"

    def test_safe_list_none(self):
        assert safe_list(None) == []

    def test_safe_list_valid(self):
        assert safe_list([1, 2]) == [1, 2]

    def test_safe_list_non_list(self):
        assert safe_list("not a list") == []

    def test_safe_str_non_string(self):
        assert safe_str(123) == "123"


# ===================================================================
# H. Edge cases
# ===================================================================

class TestEdgeCases:
    def test_non_dict_items_in_override_slots_skipped(self):
        plan = _sample_plan("APPROVED_ADVISORY", override_slots=["not a dict"])
        result = build_replacement_report_section(plan)
        assert result["override_slots"] == []

    def test_non_dict_items_in_recommendations_skipped(self):
        plan = _sample_plan("APPROVED_ADVISORY", recs=["not a dict"])
        result = build_replacement_report_section(plan)
        assert result["replacement_recommendations"] == []

    def test_non_dict_items_in_blocked_skipped(self):
        plan = _sample_plan("BLOCKED", blocked=["not a dict"])
        result = build_replacement_report_section(plan)
        assert result["blocked_symbols"] == []

    def test_non_dict_items_in_retained_skipped(self):
        plan = _sample_plan("APPROVED_ADVISORY", retained=["not a dict"])
        result = build_replacement_report_section(plan)
        assert result["retained_symbols"] == []

    def test_warnings_filtered_to_strings(self):
        plan = _sample_plan("APPROVED_ADVISORY", warnings=["OK", 123, None])
        result = build_replacement_report_section(plan)
        assert result["warnings"] == ["OK"]

    def test_reasons_filtered_to_strings(self):
        plan = _sample_plan("APPROVED_ADVISORY", reasons=["OK", 123, None])
        result = build_replacement_report_section(plan)
        assert result["reasons"] == ["OK"]

    def test_summarize_with_none_section(self):
        s = summarize_replacement_report_section(None)
        assert isinstance(s, str)
        assert len(s) > 0
        assert len(s) < 500
        assert "advisory only" in s.lower()
        assert "no replacement applied" in s.lower()

    def test_summarize_with_empty_dict(self):
        s = summarize_replacement_report_section({})
        assert isinstance(s, str)
        assert len(s) > 0
        assert len(s) < 500
        assert "advisory only" in s.lower()
        assert "no replacement applied" in s.lower()

    def test_summarize_with_valid_section(self):
        section = build_replacement_report_section(
            _sample_plan("APPROVED_ADVISORY", recs=[_recommendation("C1", "F1", 85.0)])
        )
        s = summarize_replacement_report_section(section)
        assert isinstance(s, str)
        assert len(s) > 0
        assert "Report Status: APPROVED_ADVISORY" in s

    def test_summarize_includes_warnings(self):
        plan = _sample_plan("BLOCKED", warnings=["POLICY_DISABLED"])
        section = build_replacement_report_section(plan)
        s = summarize_replacement_report_section(section)
        assert isinstance(s, str)
        assert len(s) > 0
        assert len(s) < 500
        assert "advisory only" in s.lower()
        assert "no replacement applied" in s.lower()
        assert "warnings" in s.lower()

    def test_blocked_summary_says_blocked(self):
        plan = _sample_plan("BLOCKED")
        result = build_replacement_report_section(plan)
        assert "blocked" in result["summary"].lower()

    def test_rejected_summary_says_rejected(self):
        plan = _sample_plan("REJECTED")
        result = build_replacement_report_section(plan)
        assert "rejected" in result["summary"].lower()

    def test_data_insufficient_summary_says_data_insufficient(self):
        plan = _sample_plan("DATA_INSUFFICIENT")
        result = build_replacement_report_section(plan)
        assert "data insufficient" in result["summary"].lower()

    def test_approved_advisory_summary_says_advisory(self):
        plan = _sample_plan("APPROVED_ADVISORY", recs=[_recommendation()])
        result = build_replacement_report_section(plan)
        assert "advisory" in result["summary"].lower()
        assert "display only" in result["summary"].lower()


# ===================================================================
# I. Summary helper safety
# ===================================================================

class TestSummaryHelperSafety:
    def test_summarize_helper_under_500_chars_with_long_warnings(self):
        long_warn = "X" * 5000
        plan = _sample_plan("APPROVED_ADVISORY", recs=[_recommendation()], warnings=[long_warn])
        section = build_replacement_report_section(plan)
        s = summarize_replacement_report_section(section)
        assert len(s) < 500

    def test_summarize_helper_contains_advisory_only_meaning(self):
        for status in ("APPROVED_ADVISORY", "BLOCKED", "REJECTED", "DATA_INSUFFICIENT", "NOT_AVAILABLE"):
            if status == "NOT_AVAILABLE":
                section = None
            else:
                plan = _sample_plan(status)
                if status == "APPROVED_ADVISORY":
                    plan["replacement_recommendations"] = [_recommendation()]
                section = build_replacement_report_section(plan)
            s = summarize_replacement_report_section(section)
            assert "advisory only" in s.lower(), f"Missing 'advisory only' for {status}"

    def test_summarize_helper_contains_no_replacement_applied_meaning(self):
        for status in ("APPROVED_ADVISORY", "BLOCKED", "REJECTED", "DATA_INSUFFICIENT", "NOT_AVAILABLE"):
            if status == "NOT_AVAILABLE":
                section = None
            else:
                plan = _sample_plan(status)
                if status == "APPROVED_ADVISORY":
                    plan["replacement_recommendations"] = [_recommendation()]
                section = build_replacement_report_section(plan)
            s = summarize_replacement_report_section(section)
            assert "no replacement applied" in s.lower(), f"Missing 'no replacement applied' for {status}"

    def test_summarize_helper_has_no_actionable_language(self):
        forbidden = [
            "replace now", "apply replacement", "execute swap",
            "swap now", "trade now", "order", "buy", "sell",
        ]
        for status in ("APPROVED_ADVISORY", "BLOCKED", "REJECTED", "DATA_INSUFFICIENT", "NOT_AVAILABLE"):
            if status == "NOT_AVAILABLE":
                section = None
            else:
                plan = _sample_plan(status)
                if status == "APPROVED_ADVISORY":
                    plan["replacement_recommendations"] = [_recommendation()]
                section = build_replacement_report_section(plan)
            s = summarize_replacement_report_section(section)
            low = s.lower()
            for term in forbidden:
                assert term not in low, f"Found forbidden term '{term}' in summary for {status}"

    def test_summarize_helper_none_safe(self):
        s = summarize_replacement_report_section(None)
        assert isinstance(s, str)
        assert len(s) > 0
        assert len(s) < 500
        assert "not available" in s.lower() or "report not available" in s.lower()
        assert "advisory only" in s.lower()
        assert "no replacement applied" in s.lower()

    def test_summarize_helper_does_not_mutate_input(self):
        plan = _sample_plan("APPROVED_ADVISORY", recs=[_recommendation()])
        section = build_replacement_report_section(plan)
        section_copy = deepcopy(section)
        summarize_replacement_report_section(section)
        assert section == section_copy
