from __future__ import annotations

import builtins
import inspect
import sys
from copy import deepcopy

import pytest

from app.phase4.replacement_runtime_report_preview import (
    render_controlled_replacement_runtime_report_preview,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _sample_section(
    status: str = "APPROVED_ADVISORY",
    recs: list | None = None,
    blocked: list | None = None,
    retained: list | None = None,
    override_slots: list | None = None,
    **overrides,
) -> dict:
    return {
        "section_name": "CONTROLLED_REPLACEMENT_ADVISORY",
        "status": status,
        "summary": "Controlled replacement approved as advisory. Display only — no replacement applied.",
        "override_slots": override_slots or [],
        "replacement_recommendations": recs or [],
        "blocked_symbols": blocked or [],
        "retained_symbols": retained or [],
        "warnings": [],
        "reasons": [],
        "advisory_only": True,
        "replacement_applied": False,
        **overrides,
    }


def _sample_plan(
    status: str = "APPROVED_ADVISORY",
    recs: list | None = None,
    blocked: list | None = None,
    retained: list | None = None,
    override_slots: list | None = None,
    **overrides,
) -> dict:
    return {
        "model_version": "CONTROLLED_INTRADAY_REPLACEMENT_V1",
        "status": status,
        "override_slots": override_slots or [],
        "replacement_recommendations": recs or [],
        "blocked_symbols": blocked or [],
        "retained_symbols": retained or [],
        "policy": {"enabled": True, "advisory_only": True},
        "warnings": [],
        "reasons": [],
        "advisory_only": True,
        **overrides,
    }


def _recommendation(
    candidate: str = "C1",
    replace: str = "F1",
    score: float = 85.0,
    **overrides,
) -> dict:
    rec = {
        "candidate_symbol": candidate,
        "replace_symbol": replace,
        "replacement_score": score,
        "candidate_pulse_score": 88.0,
        "removal_reason": f"REMOVE_{replace}_FOR_REPLACEMENT",
        "acceptance_reasons": ["PULSE_SCORE_OK"],
        "warnings": [],
        "advisory_only": True,
        **overrides,
    }
    return rec


# ===================================================================
# A. Basic preview behavior
# ===================================================================

class TestBasicPreviewBehavior:
    def test_preview_returns_string_without_section_or_plan(self):
        result = render_controlled_replacement_runtime_report_preview()
        assert isinstance(result, str)
        assert len(result) > 0

    def test_preview_without_section_has_no_controlled_replacement_block(self):
        result = render_controlled_replacement_runtime_report_preview()
        assert "CONTROLLED_REPLACEMENT_ADVISORY" not in result

    def test_preview_with_controlled_replacement_section_renders_block(self):
        section = _sample_section()
        result = render_controlled_replacement_runtime_report_preview(
            controlled_replacement_section=section,
            positions=[],
            daily_state={},
        )
        assert isinstance(result, str)
        assert "CONTROLLED_REPLACEMENT_ADVISORY" in result
        assert "APPROVED_ADVISORY" in result

    def test_preview_with_section_contains_advisory_only_no_replacement_applied(self):
        section = _sample_section()
        result = render_controlled_replacement_runtime_report_preview(
            controlled_replacement_section=section,
            positions=[],
            daily_state={},
        )
        assert "no replacement applied" in result.lower()

    def test_preview_with_section_uses_helper_shaped_counts(self):
        section = _sample_section(
            recs=[_recommendation("C1", "F1"), _recommendation("C2", "F2")],
            blocked=[{"symbol": "B1"}, {"symbol": "B2"}, {"symbol": "B3"}],
            override_slots=[{"symbol": "O1"}],
            retained=[{"symbol": "R1"}, {"symbol": "R2"}],
        )
        result = render_controlled_replacement_runtime_report_preview(
            controlled_replacement_section=section,
            positions=[],
            daily_state={},
        )
        assert "Recommendations: 2" in result
        assert "Blocked: 3" in result
        assert "Override Slots: 1" in result
        assert "Retained: 2" in result

    def test_preview_with_replacement_plan_builds_section_and_renders_block(self):
        plan = _sample_plan(
            "APPROVED_ADVISORY",
            recs=[_recommendation("C1", "F1")],
        )
        result = render_controlled_replacement_runtime_report_preview(
            replacement_plan=plan,
            positions=[],
            daily_state={},
        )
        assert isinstance(result, str)
        assert "CONTROLLED_REPLACEMENT_ADVISORY" in result
        assert "APPROVED_ADVISORY" in result
        assert "no replacement applied" in result.lower()

    def test_section_input_wins_over_replacement_plan(self):
        section = _sample_section(status="APPROVED_ADVISORY", recs=[_recommendation("C1", "F1")])
        plan = _sample_plan("BLOCKED", recs=[_recommendation("C2", "F2")])
        result = render_controlled_replacement_runtime_report_preview(
            controlled_replacement_section=section,
            replacement_plan=plan,
            positions=[],
            daily_state={},
        )
        assert "APPROVED_ADVISORY" in result
        assert "BLOCKED" not in result

    def test_invalid_section_and_invalid_plan_produce_baseline_preview(self):
        result = render_controlled_replacement_runtime_report_preview(
            controlled_replacement_section={},
            replacement_plan={},
        )
        assert isinstance(result, str)
        assert "CONTROLLED_REPLACEMENT_ADVISORY" not in result


# ===================================================================
# B. No fallback data reads
# ===================================================================

class TestNoFallbackDataReads:
    def test_preview_does_not_call_read_json_with_no_inputs(self, monkeypatch):
        import app.storage
        calls = []
        monkeypatch.setattr(app.storage, "read_json", lambda *a, **kw: calls.append(True) or [])
        result = render_controlled_replacement_runtime_report_preview()
        assert len(calls) == 0, f"read_json was called {len(calls)} times"
        assert isinstance(result, str)

    def test_preview_does_not_call_read_json_with_explicit_none_inputs(self, monkeypatch):
        import app.storage
        calls = []
        monkeypatch.setattr(app.storage, "read_json", lambda *a, **kw: calls.append(True) or [])
        result = render_controlled_replacement_runtime_report_preview(
            controlled_replacement_section=None,
            replacement_plan=None,
            positions=None,
            daily_state=None,
            market_context=None,
            trade_decision=None,
            safety_data=None,
            warnings=None,
        )
        assert len(calls) == 0, f"read_json was called {len(calls)} times"
        assert isinstance(result, str)

    def test_preview_does_not_call_read_json_with_section_input(self, monkeypatch):
        import app.storage
        calls = []
        monkeypatch.setattr(app.storage, "read_json", lambda *a, **kw: calls.append(True) or [])
        section = _sample_section()
        result = render_controlled_replacement_runtime_report_preview(
            controlled_replacement_section=section,
            positions=[],
            daily_state={},
        )
        assert len(calls) == 0, f"read_json was called {len(calls)} times"
        assert isinstance(result, str)

    def test_preview_does_not_call_read_json_with_replacement_plan_input(self, monkeypatch):
        import app.storage
        calls = []
        monkeypatch.setattr(app.storage, "read_json", lambda *a, **kw: calls.append(True) or [])
        plan = _sample_plan(
            "APPROVED_ADVISORY",
            recs=[_recommendation("C1", "F1")],
        )
        result = render_controlled_replacement_runtime_report_preview(
            replacement_plan=plan,
            positions=[],
            daily_state={},
        )
        assert len(calls) == 0, f"read_json was called {len(calls)} times"
        assert isinstance(result, str)

    def test_preview_direct_snapshot_receives_non_none_defaults(self, monkeypatch):
        import app.phase4.replacement_runtime_report_preview as module_under_test

        captured = {}

        def capturing_snapshot(**kw):
            captured.update({
                "market_context": kw.get("market_context"),
                "trade_decision": kw.get("trade_decision"),
                "positions": kw.get("positions"),
                "pnl_data": kw.get("pnl_data"),
                "quality_data": kw.get("quality_data"),
                "safety_data": kw.get("safety_data"),
                "warnings": kw.get("warnings"),
                "controlled_replacement_section": kw.get("controlled_replacement_section"),
            })
            from app.operator_report import operator_snapshot as real_ss
            return real_ss(**kw)

        monkeypatch.setattr(module_under_test, "operator_snapshot", capturing_snapshot)
        render_controlled_replacement_runtime_report_preview()
        assert captured["positions"] == []
        assert captured["pnl_data"] == {}
        assert captured["market_context"] == {}
        assert captured["trade_decision"] == {}
        assert captured["quality_data"] == {}
        assert captured["safety_data"] == {}
        assert captured["warnings"] == []


# ===================================================================
# C. Input preservation
# ===================================================================

class TestInputPreservation:
    def test_preview_does_not_mutate_section_input(self):
        section = _sample_section()
        section_copy = deepcopy(section)
        render_controlled_replacement_runtime_report_preview(
            controlled_replacement_section=section,
            positions=[],
            daily_state={},
        )
        assert section == section_copy

    def test_preview_does_not_mutate_plan_input(self):
        plan = _sample_plan()
        plan_copy = deepcopy(plan)
        render_controlled_replacement_runtime_report_preview(
            replacement_plan=plan,
            positions=[],
            daily_state={},
        )
        assert plan == plan_copy

    def test_preview_does_not_mutate_market_inputs(self):
        mc = {"session": "OPEN"}
        td = {"decision": "ENTER"}
        sd = {"paper_mode": True}
        warns = ["TEST"]
        mc_c = deepcopy(mc)
        td_c = deepcopy(td)
        sd_c = deepcopy(sd)
        warns_c = deepcopy(warns)
        render_controlled_replacement_runtime_report_preview(
            controlled_replacement_section=_sample_section(),
            positions=[{"symbol": "A", "status": "OPEN"}],
            daily_state={"gross_realized_pnl": 100.0},
            market_context=mc,
            trade_decision=td,
            safety_data=sd,
            warnings=warns,
        )
        assert mc == mc_c
        assert td == td_c
        assert sd == sd_c
        assert warns == warns_c

    def test_preview_deterministic_with_same_inputs(self):
        section = _sample_section(recs=[_recommendation("C1", "F1")])
        kwargs = {
            "controlled_replacement_section": section,
            "positions": [{"symbol": "A", "status": "OPEN"}],
            "daily_state": {"gross_realized_pnl": 100.0},
            "market_context": {"session": "OPEN"},
        }
        r1 = render_controlled_replacement_runtime_report_preview(**kwargs)
        r2 = render_controlled_replacement_runtime_report_preview(**kwargs)
        assert r1 == r2


# ===================================================================
# D. Replacement plan bridge behavior
# ===================================================================

class TestReplacementPlanBridgeBehavior:
    def test_blocked_plan_renders_zero_recommendations(self):
        plan = _sample_plan("BLOCKED", recs=[_recommendation("C1", "F1")])
        result = render_controlled_replacement_runtime_report_preview(
            replacement_plan=plan,
            positions=[],
            daily_state={},
        )
        assert "Recommendations: 0" in result
        assert "CONTROLLED_REPLACEMENT_ADVISORY" in result

    def test_approved_advisory_plan_renders_recommendation_count(self):
        plan = _sample_plan(
            "APPROVED_ADVISORY",
            recs=[_recommendation("C1", "F1"), _recommendation("C2", "F2")],
        )
        result = render_controlled_replacement_runtime_report_preview(
            replacement_plan=plan,
            positions=[],
            daily_state={},
        )
        assert "Recommendations: 2" in result

    def test_unknown_status_plan_renders_safely(self):
        plan = _sample_plan("SOME_UNKNOWN_STATUS", recs=[_recommendation("C1", "F1")])
        result = render_controlled_replacement_runtime_report_preview(
            replacement_plan=plan,
            positions=[],
            daily_state={},
        )
        assert "NOT_AVAILABLE" in result
        assert "no replacement applied" in result.lower()

    def test_invalid_plan_type_ignored_safely(self):
        result = render_controlled_replacement_runtime_report_preview(
            replacement_plan="not a dict",
        )
        assert isinstance(result, str)
        assert "CONTROLLED_REPLACEMENT_ADVISORY" not in result


# ===================================================================
# E. Render safety
# ===================================================================

class TestRenderSafety:
    def test_malicious_summary_is_sanitized_in_preview_output(self):
        malicious = (
            "replace now with APPL. apply replacement for MSFT. "
            "execute swap for GOOG. swap now with AMZN. "
            "trade now for AAPL. order 100 shares. buy TSLA. sell NVDA."
        )
        section = _sample_section(summary=malicious)
        result = render_controlled_replacement_runtime_report_preview(
            controlled_replacement_section=section,
            positions=[],
            daily_state={},
        )
        lower = result.lower()
        assert "replace now" not in lower
        assert "apply replacement" not in lower
        assert "execute swap" not in lower
        assert "swap now" not in lower
        assert "trade now" not in lower
        assert "no replacement applied" in lower

    def test_preview_output_never_contains_replacement_applied_true(self):
        section = _sample_section(replacement_applied=True)
        result = render_controlled_replacement_runtime_report_preview(
            controlled_replacement_section=section,
            positions=[],
            daily_state={},
        )
        assert "replacement_applied" not in result
        assert "no replacement applied" in result.lower()

    def test_preview_output_no_actionable_language(self):
        section = _sample_section(recs=[_recommendation("C1", "F1")])
        result = render_controlled_replacement_runtime_report_preview(
            controlled_replacement_section=section,
            positions=[],
            daily_state={},
        )
        lower = result.lower()
        assert "replace now" not in lower
        assert "apply replacement" not in lower
        assert "execute swap" not in lower
        assert "swap now" not in lower
        assert "trade now" not in lower

    def test_preview_handles_malformed_section_safely(self):
        section = {"weird_field": "value", "missing_lists": True}
        result = render_controlled_replacement_runtime_report_preview(
            controlled_replacement_section=section,
            positions=[],
            daily_state={},
        )
        assert isinstance(result, str)
        assert "no replacement applied" in result.lower()


# ===================================================================
# F. Source safety
# ===================================================================

class TestSourceSafety:
    def test_preview_source_does_not_import_reporting(self):
        source = inspect.getsource(sys.modules["app.phase4.replacement_runtime_report_preview"])
        assert "from app.reporting" not in source
        assert "import app.reporting" not in source
        assert "operator_daily_summary" not in source

    def test_preview_uses_operator_snapshot_directly(self):
        source = inspect.getsource(sys.modules["app.phase4.replacement_runtime_report_preview"])
        assert "operator_snapshot" in source
        assert "render_operator_snapshot" in source

    def test_preview_source_no_controlled_replacement_import_or_evaluate_call(self):
        import inspect
        from app.phase4 import replacement_runtime_report_preview as module
        source = inspect.getsource(module)
        assert "controlled_replacement" not in source or "replacement_operator_bridge" in source
        assert "from app.phase4.controlled_replacement" not in source
        assert "import app.phase4.controlled_replacement" not in source
        assert "evaluate_controlled_replacement" not in source

    def test_preview_source_no_dhan_provider_broker_imports(self):
        import inspect
        from app.phase4 import replacement_runtime_report_preview as module
        source = inspect.getsource(module)
        lower = source.lower()
        for term in ["dhan", "dhan", "provider_call", "api_call"]:
            assert term not in lower, f"Forbidden term found: {term}"

    def test_preview_source_no_data_io_terms(self):
        import inspect
        from app.phase4 import replacement_runtime_report_preview as module
        source = inspect.getsource(module)
        for term in ["read_json", "write_json", "open(", "data/*.json"]:
            assert term not in source, f"Forbidden term found: {term}"

    def test_preview_source_no_final30_adaptive_universe_terms(self):
        import inspect
        from app.phase4 import replacement_runtime_report_preview as module
        source = inspect.getsource(module)
        lower = source.lower()
        for term in ["final30_guard", "adaptive_universe", "universe_discovery",
                       "lock_final_30_for_today", "create_progressive_lock"]:
            assert term not in lower, f"Forbidden term found: {term}"

    def test_preview_source_no_risk_runtime_order_terms(self):
        import inspect
        from app.phase4 import replacement_runtime_report_preview as module
        source = inspect.getsource(module)
        lower = source.lower()
        for term in ["risk_engine", "state_guard", "runtime_guard",
                       "broker_router", "paper_broker",
                       "place_order", "send_order", "modify_order",
                       "cancel_order", "approve_trade", "execute_trade"]:
            assert term not in lower, f"Forbidden term found: {term}"

    def test_preview_source_no_full_scan_terms(self):
        import inspect
        from app.phase4 import replacement_runtime_report_preview as module
        source = inspect.getsource(module)
        lower = source.lower()
        for term in ["scan_universe", "scan_nse", "fetch_live", "nse-start", "nse-paper-watch"]:
            assert term not in lower, f"Forbidden term found: {term}"

    def test_preview_source_no_env_access_terms(self):
        import inspect
        from app.phase4 import replacement_runtime_report_preview as module
        source = inspect.getsource(module)
        for term in ["os.environ", "dotenv", ".env", "max_open_positions",
                      "app.config", "load_config", "load_dotenv"]:
            assert term not in source, f"Forbidden term found: {term}"

    def test_preview_source_no_runtime_script_imports(self):
        import inspect
        from app.phase4 import replacement_runtime_report_preview as module
        source = inspect.getsource(module)
        for term in ["scripts.", "paper_watch", "paper_operator", "market_open_validation"]:
            assert term not in source, f"Forbidden term found: {term}"

    def test_preview_source_allowed_imports_only(self):
        import inspect
        from app.phase4 import replacement_runtime_report_preview as module
        source = inspect.getsource(module)
        lines = source.split("\n")
        app_imports = [l.strip() for l in lines if ("import app." in l or "from app." in l)]
        for imp in app_imports:
            known_allowed = [
                "app.phase4.replacement_operator_bridge",
                "app.operator_report",
            ]
            assert any(allowed in imp for allowed in known_allowed), f"Unexpected import: {imp}"

    def test_preview_source_does_not_call_operator_daily_summary(self):
        source = inspect.getsource(sys.modules["app.phase4.replacement_runtime_report_preview"])
        assert "operator_daily_summary" not in source


# ===================================================================
# G. Import / compile
# ===================================================================

class TestImportCompile:
    def test_preview_module_imports_cleanly(self):
        from app.phase4 import replacement_runtime_report_preview as module
        assert hasattr(module, "render_controlled_replacement_runtime_report_preview")

    def test_preview_function_is_available(self):
        assert callable(render_controlled_replacement_runtime_report_preview)


# ===================================================================
# H. Import-time side-effect safety
# ===================================================================

class TestImportSideEffectSafety:
    def test_preview_import_does_not_call_dotenv_or_read_env(self, monkeypatch):
        import dotenv
        import importlib

        for mod in list(sys.modules.keys()):
            if "replacement_runtime_report_preview" in mod:
                del sys.modules[mod]

        calls = []
        monkeypatch.setattr(dotenv, "load_dotenv", lambda *a, **kw: calls.append(True))

        import app.phase4.replacement_runtime_report_preview
        importlib.reload(app.phase4.replacement_runtime_report_preview)

        assert len(calls) == 0, f"dotenv.load_dotenv was called {len(calls)} times"

    def test_preview_import_does_not_trigger_reporting_or_config_import(self, monkeypatch):
        original_import = builtins.__import__

        forbidden_imported = []

        def guarded_import(name, *args, **kwargs):
            if name in ("app.reporting", "app.config"):
                forbidden_imported.append(name)
            return original_import(name, *args, **kwargs)

        monkeypatch.setattr(builtins, "__import__", guarded_import)

        import importlib
        import app.phase4.replacement_runtime_report_preview
        importlib.reload(app.phase4.replacement_runtime_report_preview)

        assert len(forbidden_imported) == 0, (
            f"Forbidden import triggered: {forbidden_imported}"
        )
