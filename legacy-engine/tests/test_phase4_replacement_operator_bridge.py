from __future__ import annotations

from copy import deepcopy

import pytest

from app.operator_report import operator_snapshot, render_operator_snapshot
from app.phase4.replacement_operator_bridge import (
    build_controlled_replacement_operator_section,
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


def _blocked_symbol(symbol: str = "B1", reason: str = "BLOCKED", **overrides) -> dict:
    return {
        "symbol": symbol,
        "reason": reason,
        "reasons": [reason],
        "warnings": [],
        "advisory_only": True,
        **overrides,
    }


def _retained_symbol(symbol: str = "R1", reason: str = "OPEN_POSITION_PROTECTED", **overrides) -> dict:
    return {
        "symbol": symbol,
        "reason": reason,
        "protected": True,
        "advisory_only": True,
        **overrides,
    }


# ===================================================================
# A. Missing / invalid plan
# ===================================================================

class TestMissingInvalidPlan:
    def test_none_plan_returns_none(self):
        assert build_controlled_replacement_operator_section(None) is None

    def test_empty_dict_returns_none(self):
        assert build_controlled_replacement_operator_section({}) is None

    def test_non_dict_returns_none(self):
        assert build_controlled_replacement_operator_section("not a dict") is None
        assert build_controlled_replacement_operator_section(42) is None
        assert build_controlled_replacement_operator_section([]) is None
        assert build_controlled_replacement_operator_section(True) is None


# ===================================================================
# B. Valid plan behavior
# ===================================================================

class TestValidPlanBehavior:
    def test_valid_blocked_plan_returns_section(self):
        plan = _sample_plan("BLOCKED")
        section = build_controlled_replacement_operator_section(plan)
        assert isinstance(section, dict)
        assert section["status"] == "BLOCKED"

    def test_valid_approved_advisory_plan_returns_section(self):
        plan = _sample_plan("APPROVED_ADVISORY", recs=[_recommendation()])
        section = build_controlled_replacement_operator_section(plan)
        assert isinstance(section, dict)
        assert section["status"] == "APPROVED_ADVISORY"

    def test_section_has_advisory_only_true(self):
        plan = _sample_plan("APPROVED_ADVISORY", recs=[_recommendation()])
        section = build_controlled_replacement_operator_section(plan)
        assert section["advisory_only"] is True

    def test_section_has_replacement_applied_false(self):
        plan = _sample_plan("APPROVED_ADVISORY", recs=[_recommendation()])
        section = build_controlled_replacement_operator_section(plan)
        assert section["replacement_applied"] is False

    def test_section_name_matches_controlled_replacement_advisory(self):
        plan = _sample_plan("APPROVED_ADVISORY", recs=[_recommendation()])
        section = build_controlled_replacement_operator_section(plan)
        assert section["section_name"] == "CONTROLLED_REPLACEMENT_ADVISORY"

    def test_status_preserved_from_plan_when_valid(self):
        plan = _sample_plan("BLOCKED")
        section = build_controlled_replacement_operator_section(plan)
        assert section["status"] == "BLOCKED"

    def test_unknown_status_becomes_not_available(self):
        plan = _sample_plan("SOME_UNKNOWN_STATUS")
        section = build_controlled_replacement_operator_section(plan)
        assert section["status"] == "NOT_AVAILABLE"


# ===================================================================
# C. Sanitization delegation
# ===================================================================

class TestSanitizationDelegation:
    def test_blocked_plan_exposes_zero_recommendations(self):
        plan = _sample_plan("BLOCKED", recs=[_recommendation()])
        section = build_controlled_replacement_operator_section(plan)
        assert section["replacement_recommendations"] == []

    def test_rejected_plan_exposes_zero_recommendations(self):
        plan = _sample_plan("REJECTED", recs=[_recommendation()])
        section = build_controlled_replacement_operator_section(plan)
        assert section["replacement_recommendations"] == []

    def test_data_insufficient_plan_exposes_zero_recommendations(self):
        plan = _sample_plan("DATA_INSUFFICIENT", recs=[_recommendation()])
        section = build_controlled_replacement_operator_section(plan)
        assert section["replacement_recommendations"] == []

    def test_approved_advisory_plan_exposes_sanitized_recommendations(self):
        rec = _recommendation(
            accepted=True,
            blocked=False,
            _internal="secret",
            replacement_applied=True,
        )
        plan = _sample_plan("APPROVED_ADVISORY", recs=[rec])
        section = build_controlled_replacement_operator_section(plan)
        assert len(section["replacement_recommendations"]) == 1
        r = section["replacement_recommendations"][0]
        assert "accepted" not in r
        assert "blocked" not in r
        assert "_internal" not in r
        assert "replacement_applied" not in r
        assert r["advisory_only"] is True

    def test_private_keys_do_not_leak(self):
        plan = _sample_plan(
            "APPROVED_ADVISORY",
            recs=[_recommendation(accepted=True, blocked=True, _internal="x", _debug="y")],
        )
        section = build_controlled_replacement_operator_section(plan)
        for r in section["replacement_recommendations"]:
            for key in ("accepted", "blocked", "_internal", "_debug", "traceback", "exception", "raw", "private"):
                assert key not in r, f"Private key leaked: {key}"

    def test_input_plan_not_mutated(self):
        plan = _sample_plan("APPROVED_ADVISORY", recs=[_recommendation()])
        plan_copy = deepcopy(plan)
        build_controlled_replacement_operator_section(plan)
        assert plan == plan_copy

    def test_deterministic_output(self):
        plan = _sample_plan(
            "APPROVED_ADVISORY",
            recs=[_recommendation("B"), _recommendation("A")],
        )
        r1 = build_controlled_replacement_operator_section(plan)
        r2 = build_controlled_replacement_operator_section(plan)
        assert r1 == r2


# ===================================================================
# D. Operator report compatibility
# ===================================================================

class TestOperatorReportCompatibility:
    def test_bridge_output_accepted_by_operator_snapshot_parameter(self):
        plan = _sample_plan("APPROVED_ADVISORY", recs=[_recommendation()])
        section = build_controlled_replacement_operator_section(plan)
        snapshot = operator_snapshot(controlled_replacement_section=section)
        assert "controlled_replacement_advisory" in snapshot
        assert snapshot["controlled_replacement_advisory"]["status"] == "APPROVED_ADVISORY"

    def test_bridge_output_renders_safely_via_render_operator_snapshot(self):
        plan = _sample_plan("APPROVED_ADVISORY", recs=[_recommendation()])
        section = build_controlled_replacement_operator_section(plan)
        snapshot = operator_snapshot(controlled_replacement_section=section)
        text = render_operator_snapshot(snapshot)
        assert "CONTROLLED_REPLACEMENT_ADVISORY" in text
        assert "APPROVED_ADVISORY" in text
        assert "advisory only" in text.lower()
        assert "no replacement applied" in text.lower()

    def test_none_bridge_output_keeps_operator_snapshot_unchanged(self):
        section = build_controlled_replacement_operator_section(None)
        snapshot = operator_snapshot(controlled_replacement_section=section)
        assert "controlled_replacement_advisory" not in snapshot

    def test_bridge_output_render_contains_advisory_only_no_replacement_applied(self):
        plan = _sample_plan("BLOCKED")
        section = build_controlled_replacement_operator_section(plan)
        snapshot = operator_snapshot(controlled_replacement_section=section)
        text = render_operator_snapshot(snapshot)
        assert "advisory only" in text.lower()
        assert "no replacement applied" in text.lower()

    def test_bridge_output_render_uses_helper_shaped_counts(self):
        plan = _sample_plan(
            "APPROVED_ADVISORY",
            recs=[_recommendation("C1", "F1"), _recommendation("C2", "F2")],
        )
        section = build_controlled_replacement_operator_section(plan)
        snapshot = operator_snapshot(controlled_replacement_section=section)
        text = render_operator_snapshot(snapshot)
        assert "Recommendations: 2" in text
        assert "Blocked: 0" in text
        assert "Override Slots: 0" in text
        assert "Retained: 0" in text


# ===================================================================
# E. Source safety
# ===================================================================

class TestSourceSafety:
    def test_bridge_source_no_controlled_replacement_import(self):
        import inspect
        from app.phase4 import replacement_operator_bridge as module
        source = inspect.getsource(module)
        assert "controlled_replacement" not in source or "replacement_report" in source
        assert "from app.phase4.controlled_replacement" not in source
        assert "import app.phase4.controlled_replacement" not in source

    def test_bridge_source_no_dhan_provider_imports(self):
        import inspect
        from app.phase4 import replacement_operator_bridge as module
        source = inspect.getsource(module)
        lower = source.lower()
        for term in ["dhan", "dhan", "provider_call", "api_call"]:
            assert term not in lower, f"Forbidden term found: {term}"

    def test_bridge_source_no_data_io(self):
        import inspect
        from app.phase4 import replacement_operator_bridge as module
        source = inspect.getsource(module)
        for term in ["read_json", "write_json", "open(", "data/*.json"]:
            assert term not in source, f"Forbidden term found: {term}"

    def test_bridge_source_no_final30_adaptive_universe_imports(self):
        import inspect
        from app.phase4 import replacement_operator_bridge as module
        source = inspect.getsource(module)
        lower = source.lower()
        for term in ["final30_guard", "adaptive_universe", "universe_discovery",
                       "lock_final_30_for_today", "create_progressive_lock"]:
            assert term not in lower, f"Forbidden term found: {term}"

    def test_bridge_source_no_broker_risk_runtime_order_imports(self):
        import inspect
        from app.phase4 import replacement_operator_bridge as module
        source = inspect.getsource(module)
        lower = source.lower()
        for term in ["risk_engine", "state_guard", "runtime_guard",
                       "broker_router", "paper_broker",
                       "place_order", "send_order", "modify_order",
                       "cancel_order", "approve_trade", "execute_trade"]:
            assert term not in lower, f"Forbidden term found: {term}"

    def test_bridge_source_no_replacement_application_terms(self):
        import inspect
        from app.phase4 import replacement_operator_bridge as module
        source = inspect.getsource(module)
        lower = source.lower()
        for term in ["final30_intraday_replacement_enabled", "replacement_policy"]:
            assert term not in lower, f"Forbidden term found: {term}"

    def test_bridge_source_no_full_scan_terms(self):
        import inspect
        from app.phase4 import replacement_operator_bridge as module
        source = inspect.getsource(module)
        lower = source.lower()
        for term in ["scan_universe", "scan_nse", "fetch_live", "nse-start", "nse-paper-watch"]:
            assert term not in lower, f"Forbidden term found: {term}"

    def test_bridge_source_no_env_access_terms(self):
        import inspect
        from app.phase4 import replacement_operator_bridge as module
        source = inspect.getsource(module)
        for term in ["os.environ", "dotenv", ".env", "max_open_positions"]:
            assert term not in source, f"Forbidden term found: {term}"

    def test_bridge_source_allows_only_replacement_report_app_import(self):
        import inspect
        from app.phase4 import replacement_operator_bridge as module
        source = inspect.getsource(module)
        lines = source.split("\n")
        app_imports = [l for l in lines if "import app." in l or "from app." in l]
        assert len(app_imports) == 1
        assert "replacement_report" in app_imports[0]


# ===================================================================
# F. Import / compile
# ===================================================================

class TestImportCompile:
    def test_module_imports_cleanly(self):
        from app.phase4 import replacement_operator_bridge
        assert hasattr(replacement_operator_bridge, "build_controlled_replacement_operator_section")

    def test_function_is_available(self):
        assert callable(build_controlled_replacement_operator_section)
