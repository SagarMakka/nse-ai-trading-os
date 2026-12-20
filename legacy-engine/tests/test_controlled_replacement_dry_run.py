from __future__ import annotations

from copy import deepcopy

import pytest

from app.phase4.controlled_replacement import (
    _build_dry_run_policy,
    _is_fresh_validated,
    _pick_score,
    plan_controlled_replacement,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _final30_row(symbol: str, score: float = 50.0, field: str = "pulse_score") -> dict:
    return {"symbol": symbol, field: score}


def _pulse_candidate(
    symbol: str,
    score: float = 80.0,
    field: str = "pulse_score",
    stale: bool = False,
    cache_fallback: bool = False,
) -> dict:
    return {
        "symbol": symbol,
        field: score,
        "stale": stale,
        "cache_fallback": cache_fallback,
    }


# ===================================================================
# 1. Pure and deterministic
# ===================================================================

class TestPureDeterministic:
    def test_deterministic_same_input_same_output(self):
        f30 = [_final30_row("WEAK1", 30.0), _final30_row("HOLD1", 70.0)]
        candidates = [_pulse_candidate("STRONG1", 90.0)]
        protected = []
        policy = {"enabled": True}

        r1 = plan_controlled_replacement(f30, candidates, protected, policy)
        r2 = plan_controlled_replacement(f30, candidates, protected, policy)
        assert r1 == r2

    def test_deterministic_ordering_of_eligible(self):
        f30 = [_final30_row("W", 20.0)]
        candidates = [
            _pulse_candidate("A", 85.0),
            _pulse_candidate("B", 90.0),
            _pulse_candidate("C", 80.0),
        ]
        r = plan_controlled_replacement(f30, candidates, [], {"enabled": True})
        # Should pick the highest score candidate (B)
        assert r["replace_in_symbol"] == "B"

    def test_weakest_final30_selected(self):
        f30 = [
            _final30_row("WEAK", 25.0),
            _final30_row("MID", 55.0),
            _final30_row("STRONG", 85.0),
        ]
        candidates = [_pulse_candidate("C1", 95.0)]
        r = plan_controlled_replacement(f30, candidates, [], {"enabled": True})
        assert r["replace_out_symbol"] == "WEAK"


# ===================================================================
# 2. No mutation of inputs
# ===================================================================

class TestNoMutation:
    def test_no_mutation_final30(self):
        f30 = [_final30_row("W", 30.0)]
        copy_f30 = deepcopy(f30)
        candidates = [_pulse_candidate("S", 90.0)]
        plan_controlled_replacement(f30, candidates, [])
        assert f30 == copy_f30

    def test_no_mutation_candidates(self):
        candidates = [_pulse_candidate("S", 90.0)]
        copy_candidates = deepcopy(candidates)
        f30 = [_final30_row("W", 30.0)]
        plan_controlled_replacement(f30, candidates, [])
        assert candidates == copy_candidates

    def test_no_mutation_protected(self):
        protected = ["PROT1"]
        copy_protected = deepcopy(protected)
        f30 = [_final30_row("W", 30.0)]
        candidates = [_pulse_candidate("S", 90.0)]
        plan_controlled_replacement(f30, candidates, protected)
        assert protected == copy_protected

    def test_no_mutation_policy(self):
        policy = {"enabled": True, "min_score_delta": 10.0}
        copy_policy = deepcopy(policy)
        f30 = [_final30_row("W", 30.0)]
        candidates = [_pulse_candidate("S", 90.0)]
        plan_controlled_replacement(f30, candidates, [], policy)
        assert policy == copy_policy


# ===================================================================
# 3. Advisory-only, execution_action NONE, apply_allowed false
# ===================================================================

class TestAdvisoryOnlyInvariants:
    def test_advisory_only_true(self):
        r = plan_controlled_replacement(
            [_final30_row("W", 30.0)],
            [_pulse_candidate("S", 90.0)],
        )
        assert r["advisory_only"] is True

    def test_execution_action_none(self):
        r = plan_controlled_replacement(
            [_final30_row("W", 30.0)],
            [_pulse_candidate("S", 90.0)],
        )
        assert r["execution_action"] == "NONE"

    def test_apply_allowed_false(self):
        r = plan_controlled_replacement(
            [_final30_row("W", 30.0)],
            [_pulse_candidate("S", 90.0)],
        )
        assert r["apply_allowed"] is False

    def test_mutation_after_lock_enabled_false(self):
        r = plan_controlled_replacement(
            [_final30_row("W", 30.0)],
            [_pulse_candidate("S", 90.0)],
        )
        assert r["mutation_after_lock_enabled"] is False

    def test_final30_intraday_replacement_enabled_false(self):
        r = plan_controlled_replacement(
            [_final30_row("W", 30.0)],
            [_pulse_candidate("S", 90.0)],
        )
        assert r["final30_intraday_replacement_enabled"] is False

    def test_all_invariants_together(self):
        r = plan_controlled_replacement(
            [_final30_row("W", 30.0)],
            [_pulse_candidate("S", 90.0)],
        )
        assert r["advisory_only"] is True
        assert r["execution_action"] == "NONE"
        assert r["apply_allowed"] is False
        assert r["mutation_after_lock_enabled"] is False
        assert r["final30_intraday_replacement_enabled"] is False


# ===================================================================
# 4. Return shape verification
# ===================================================================

class TestReturnShape:
    def test_required_keys_present(self):
        r = plan_controlled_replacement(
            [_final30_row("W", 30.0)],
            [_pulse_candidate("S", 90.0)],
        )
        expected_keys = {
            "advisory_only", "execution_action", "apply_allowed",
            "mutation_after_lock_enabled", "final30_intraday_replacement_enabled",
            "decision", "replace_out_symbol", "replace_in_symbol",
            "score_delta", "reasons", "blockers", "audit_notes",
            "candidate_evidence", "protected_symbols", "policy_snapshot",
        }
        assert set(r.keys()) == expected_keys

    def test_decision_is_valid_value(self):
        r = plan_controlled_replacement(
            [_final30_row("W", 30.0)],
            [_pulse_candidate("S", 90.0)],
        )
        assert r["decision"] in ("NO_REPLACEMENT", "REPLACEMENT_CANDIDATE_FOUND", "BLOCKED")

    def test_reasons_is_list(self):
        r = plan_controlled_replacement(
            [_final30_row("W", 30.0)],
            [_pulse_candidate("S", 90.0)],
        )
        assert isinstance(r["reasons"], list)

    def test_blockers_is_list(self):
        r = plan_controlled_replacement(
            [_final30_row("W", 30.0)],
            [_pulse_candidate("S", 90.0)],
        )
        assert isinstance(r["blockers"], list)


# ===================================================================
# 5. Planner does not write Final30 or any file
# ===================================================================

class TestNoFileIO:
    def test_no_file_io_terms_in_source(self):
        import inspect
        from app.phase4 import controlled_replacement as cr_module
        source = inspect.getsource(cr_module)
        for term in ["write_json", "open(", "file_read", "final_30_today"]:
            assert term not in source, f"Found forbidden term: {term}"

    def test_no_json_write_terms(self):
        import inspect
        from app.phase4 import controlled_replacement as cr_module
        source = inspect.getsource(cr_module)
        assert ".json" not in source.lower()


# ===================================================================
# 6. Strong fresh pulse candidate produces replacement recommendation
# ===================================================================

class TestStrongCandidateProducesRecommendation:
    def test_strong_candidate_recommendation_found(self):
        f30 = [_final30_row("WEAK", 30.0)]
        candidates = [_pulse_candidate("STRONG", 90.0)]
        r = plan_controlled_replacement(
            f30, candidates, [],
            {"enabled": True, "max_replacements_per_day": 3},
        )
        assert r["decision"] == "REPLACEMENT_CANDIDATE_FOUND"
        assert r["replace_out_symbol"] == "WEAK"
        assert r["replace_in_symbol"] == "STRONG"
        assert r["score_delta"] >= 10.0

    def test_composite_score_used(self):
        f30 = [{"symbol": "W", "composite_score": 25.0}]
        candidates = [{"symbol": "S", "composite_score": 85.0}]
        r = plan_controlled_replacement(
            f30, candidates, [],
            {"enabled": True, "max_replacements_per_day": 3},
        )
        assert r["decision"] == "REPLACEMENT_CANDIDATE_FOUND"

    def test_adaptive_score_used(self):
        f30 = [{"symbol": "W", "adaptive_score": 20.0}]
        candidates = [{"symbol": "S", "adaptive_score": 90.0}]
        r = plan_controlled_replacement(
            f30, candidates, [],
            {"enabled": True, "max_replacements_per_day": 3},
        )
        assert r["decision"] == "REPLACEMENT_CANDIDATE_FOUND"

    def test_score_precedence_composite_over_pulse(self):
        f30 = [_final30_row("W", 30.0)]
        candidates = [{
            "symbol": "S",
            "composite_score": 95.0,
            "pulse_score": 50.0,
        }]
        r = plan_controlled_replacement(f30, candidates, [], {"enabled": True})
        assert r["replace_in_symbol"] == "S"
        # composite_score (95.0) should be picked over pulse_score (50.0)
        assert r["candidate_evidence"]["best_candidate_score"] == 95.0

    def test_score_delta_calculated_correctly(self):
        f30 = [_final30_row("W", 25.0)]
        candidates = [_pulse_candidate("S", 90.0)]
        r = plan_controlled_replacement(f30, candidates, [], {"enabled": True})
        assert r["score_delta"] == 65.0


# ===================================================================
# 7. Candidate already in Final30 is blocked
# ===================================================================

class TestCandidateInFinal30Blocked:
    def test_duplicate_symbol_in_final30_blocked(self):
        f30 = [_final30_row("SAME", 50.0)]
        candidates = [_pulse_candidate("SAME", 90.0)]
        r = plan_controlled_replacement(f30, candidates, [])
        assert r["replace_in_symbol"] is None
        assert r["decision"] in ("NO_REPLACEMENT", "BLOCKED")
        assert any("ELIGIBLE" in reason or "CANDIDATES" in reason for reason in r["reasons"])

    def test_duplicate_symbol_not_in_candidate_evidence(self):
        f30 = [_final30_row("DUP", 50.0)]
        candidates = [_pulse_candidate("DUP", 90.0)]
        r = plan_controlled_replacement(f30, candidates, [])
        # DUP should not appear as replace_in
        assert r["replace_in_symbol"] != "DUP"


# ===================================================================
# 8. Candidate without fresh validation is blocked
# ===================================================================

class TestFreshValidation:
    def test_stale_candidate_blocked(self):
        f30 = [_final30_row("W", 30.0)]
        candidates = [_pulse_candidate("S", 90.0, stale=True)]
        r = plan_controlled_replacement(f30, candidates, [])
        assert r["decision"] in ("NO_REPLACEMENT", "BLOCKED")
        assert r["replace_in_symbol"] is None

    def test_cache_fallback_candidate_blocked(self):
        f30 = [_final30_row("W", 30.0)]
        candidates = [_pulse_candidate("S", 90.0, cache_fallback=True)]
        r = plan_controlled_replacement(f30, candidates, [])
        assert r["decision"] in ("NO_REPLACEMENT", "BLOCKED")
        assert r["replace_in_symbol"] is None

    def test_fresh_validation_pass(self):
        f30 = [_final30_row("W", 30.0)]
        candidates = [_pulse_candidate("S", 90.0, stale=False, cache_fallback=False)]
        r = plan_controlled_replacement(
            f30, candidates, [],
            {"enabled": True, "max_replacements_per_day": 3},
        )
        assert r["decision"] == "REPLACEMENT_CANDIDATE_FOUND"

    def test_is_fresh_validated_helper(self):
        assert _is_fresh_validated({"symbol": "S", "pulse_score": 80.0}) is True
        assert _is_fresh_validated({"symbol": "S", "pulse_score": 80.0, "stale": True}) is False
        assert _is_fresh_validated({"symbol": "S", "pulse_score": 80.0, "cache_fallback": True}) is False
        assert _is_fresh_validated({"symbol": "S", "pulse_score": 80.0, "stale": False, "cache_fallback": False}) is True


# ===================================================================
# 9. Candidate in protected/open-position list is blocked
# ===================================================================

class TestCandidateProtected:
    def test_candidate_in_protected_list_blocked(self):
        f30 = [_final30_row("W", 30.0)]
        candidates = [_pulse_candidate("PROT", 90.0)]
        r = plan_controlled_replacement(f30, candidates, ["PROT"])
        assert r["replace_in_symbol"] is None
        assert r["decision"] in ("NO_REPLACEMENT", "BLOCKED")

    def test_protected_symbols_in_output(self):
        f30 = [_final30_row("W", 30.0)]
        candidates = [_pulse_candidate("S", 90.0)]
        r = plan_controlled_replacement(f30, candidates, ["PROT1", "PROT2"])
        assert "PROT1" in r["protected_symbols"]
        assert "PROT2" in r["protected_symbols"]


# ===================================================================
# 10. Weak current Final30 symbol in protected list not replaceable
# ===================================================================

class TestWeakFinal30Protected:
    def test_weak_final30_protected_not_replaceable(self):
        f30 = [_final30_row("WEAK_PROT", 10.0)]
        candidates = [_pulse_candidate("S", 90.0)]
        r = plan_controlled_replacement(f30, candidates, ["WEAK_PROT"])
        assert r["replace_out_symbol"] is None
        assert r["decision"] == "BLOCKED"
        assert "ALL_FINAL30_PROTECTED" in r["reasons"]

    def test_mixed_protected_unprotected_selects_unprotected(self):
        f30 = [
            _final30_row("PROT", 10.0),
            _final30_row("UNPROT", 30.0),
        ]
        candidates = [_pulse_candidate("S", 90.0)]
        r = plan_controlled_replacement(f30, candidates, ["PROT"])
        assert r["replace_out_symbol"] == "UNPROT"


# ===================================================================
# 11. Score delta below threshold blocks replacement
# ===================================================================

class TestScoreDeltaThreshold:
    def test_delta_below_threshold_blocked(self):
        f30 = [_final30_row("W", 75.0)]
        candidates = [_pulse_candidate("S", 80.0)]
        r = plan_controlled_replacement(f30, candidates, [], {"min_score_delta": 10.0})
        assert r["decision"] in ("NO_REPLACEMENT", "BLOCKED")
        assert "SCORE_DELTA_BELOW_THRESHOLD" in r["reasons"]

    def test_delta_exactly_at_threshold_allowed(self):
        f30 = [_final30_row("W", 70.0)]
        candidates = [_pulse_candidate("S", 80.0)]
        r = plan_controlled_replacement(
            f30, candidates, [],
            {"enabled": True, "min_score_delta": 10.0, "max_replacements_per_day": 3},
        )
        # delta = 80 - 70 = 10 >= 10 -> found
        assert r["decision"] == "REPLACEMENT_CANDIDATE_FOUND"

    def test_delta_above_threshold_found(self):
        f30 = [_final30_row("W", 20.0)]
        candidates = [_pulse_candidate("S", 90.0)]
        r = plan_controlled_replacement(
            f30, candidates, [],
            {"enabled": True, "min_score_delta": 10.0, "max_replacements_per_day": 3},
        )
        assert r["decision"] == "REPLACEMENT_CANDIDATE_FOUND"
        assert r["score_delta"] == 70.0

    def test_default_min_score_delta(self):
        f30 = [_final30_row("W", 76.0)]
        candidates = [_pulse_candidate("S", 80.0)]
        r = plan_controlled_replacement(f30, candidates, [])
        # delta = 4.0 < 10.0 (default) -> blocked
        assert r["decision"] in ("NO_REPLACEMENT", "BLOCKED")


# ===================================================================
# 12. Disabled policy returns dry-run plan only
# ===================================================================

class TestDisabledPolicy:
    def test_disabled_policy_returns_dry_run_plan(self):
        f30 = [_final30_row("W", 30.0)]
        candidates = [_pulse_candidate("S", 90.0)]
        r = plan_controlled_replacement(f30, candidates, [], {"enabled": False})
        # Should still produce a plan, never mutate
        assert isinstance(r, dict)
        assert r["advisory_only"] is True
        assert r["execution_action"] == "NONE"
        assert r["apply_allowed"] is False
        # Decision is REPLACEMENT_CANDIDATE_FOUND because a valid pair exists
        assert r["decision"] == "REPLACEMENT_CANDIDATE_FOUND"
        assert "POLICY_DISABLED" in r["blockers"]

    def test_disabled_policy_still_reports_candidate(self):
        f30 = [_final30_row("W", 30.0)]
        candidates = [_pulse_candidate("S", 90.0)]
        r = plan_controlled_replacement(f30, candidates, [], {"enabled": False})
        # Even though blocked, the candidate info should be present
        assert r["replace_out_symbol"] is not None
        assert r["replace_in_symbol"] is not None
        assert r["score_delta"] > 0


# ===================================================================
# 13. Cooldown/max replacement limits as blockers
# ===================================================================

class TestPolicyLimitsAsBlockers:
    def test_max_replacements_per_day_zero_blocker(self):
        f30 = [_final30_row("W", 30.0)]
        candidates = [_pulse_candidate("S", 90.0)]
        r = plan_controlled_replacement(f30, candidates, [], {"enabled": True, "max_replacements_per_day": 0})
        assert r["decision"] == "REPLACEMENT_CANDIDATE_FOUND"
        assert any("MAX_REPLACEMENTS" in b for b in r["blockers"])

    def test_max_replacements_per_day_positive_blocker_absent(self):
        f30 = [_final30_row("W", 30.0)]
        candidates = [_pulse_candidate("S", 90.0)]
        r = plan_controlled_replacement(f30, candidates, [], {"enabled": True, "max_replacements_per_day": 3})
        # Should not have MAX_REPLACEMENTS blocker
        assert not any("MAX_REPLACEMENTS" in b for b in r["blockers"])

    def test_cooldown_minutes_in_policy(self):
        pol = _build_dry_run_policy({"cooldown_minutes": 60})
        assert pol["cooldown_minutes"] == 60

    def test_default_cooldown_minutes(self):
        pol = _build_dry_run_policy()
        assert pol["cooldown_minutes"] == 30


# ===================================================================
# 14. No Dhan/provider/broker/risk/storage imports
# ===================================================================

class TestNoForbiddenImports:
    def test_no_dhan_provider_broker_imports(self):
        import inspect
        from app.phase4 import controlled_replacement as cr_module
        source = inspect.getsource(cr_module)
        lower_src = source.lower()
        assert "import dhan" not in lower_src
        assert "from dhan" not in lower_src
        assert "dhan_broker" not in lower_src
        assert "dhan_market" not in lower_src
        assert "paper_broker" not in lower_src
        assert "broker_router" not in lower_src
        assert "risk_engine" not in lower_src
        assert "storage" not in lower_src
        assert "load_config" not in lower_src
        assert "os.environ" not in source
        assert "dotenv" not in source

    def test_no_app_internal_imports(self):
        import inspect
        from app.phase4 import controlled_replacement as cr_module
        source = inspect.getsource(cr_module)
        # The module only imports from __future__, copy, typing, and typing_extensions
        assert "import app." not in source
        assert "from app." not in source

    def test_no_final30_mutation_terms(self):
        import inspect
        from app.phase4 import controlled_replacement as cr_module
        source = inspect.getsource(cr_module)
        for term in ["lock_final_30_for_today", "create_progressive_lock"]:
            assert term not in source, f"Found forbidden term: {term}"

    def test_no_execution_order_terms(self):
        import inspect
        from app.phase4 import controlled_replacement as cr_module
        source = inspect.getsource(cr_module)
        lower_src = source.lower()
        for term in ["place_order", "send_order", "modify_order",
                      "cancel_order", "approve_trade", "execute_trade"]:
            assert term not in lower_src, f"Found forbidden term: {term}"


# ===================================================================
# 15. Helper function tests
# ===================================================================

class TestHelpers:
    def test_pick_score_none(self):
        assert _pick_score({}) == 0.0

    def test_pick_score_pulse(self):
        assert _pick_score({"pulse_score": 85.0}) == 85.0

    def test_pick_score_composite(self):
        assert _pick_score({"composite_score": 90.0, "pulse_score": 80.0}) == 90.0

    def test_pick_score_adaptive(self):
        assert _pick_score({"adaptive_score": 75.0}) == 75.0

    def test_pick_score_fallback(self):
        assert _pick_score({"other_score": 50.0}) == 0.0

    def test_build_dry_run_policy_defaults(self):
        pol = _build_dry_run_policy()
        assert pol["enabled"] is False
        assert pol["max_replacements_per_day"] == 0
        assert pol["min_score_delta"] == 10.0
        assert pol["cooldown_minutes"] == 30
        assert pol["mutation_after_lock_enabled"] is False
        assert pol["final30_intraday_replacement_enabled"] is False
        assert pol["dry_run_only"] is True

    def test_build_dry_run_policy_with_overrides(self):
        pol = _build_dry_run_policy({"enabled": True, "min_score_delta": 20.0})
        assert pol["enabled"] is True
        assert pol["min_score_delta"] == 20.0
        assert pol["max_replacements_per_day"] == 0  # default preserved

    def test_build_dry_run_policy_forces_advisory_boundaries(self):
        pol = _build_dry_run_policy({
            "mutation_after_lock_enabled": True,
            "final30_intraday_replacement_enabled": True,
            "dry_run_only": False,
        })
        assert pol["mutation_after_lock_enabled"] is False
        assert pol["final30_intraday_replacement_enabled"] is False
        assert pol["dry_run_only"] is True

    def test_build_dry_run_policy_no_mutation(self):
        original = {"enabled": True}
        pol = _build_dry_run_policy(original)
        pol["enabled"] = False
        assert original["enabled"] is True

    def test_policy_snapshot_in_output(self):
        f30 = [_final30_row("W", 30.0)]
        candidates = [_pulse_candidate("S", 90.0)]
        r = plan_controlled_replacement(f30, candidates, [], {"enabled": True, "min_score_delta": 15.0})
        snap = r["policy_snapshot"]
        assert snap["enabled"] is True
        assert snap["min_score_delta"] == 15.0

    def test_policy_snapshot_forces_advisory_boundaries(self):
        f30 = [_final30_row("W", 30.0)]
        candidates = [_pulse_candidate("S", 90.0)]
        r = plan_controlled_replacement(
            f30,
            candidates,
            [],
            {
                "enabled": True,
                "mutation_after_lock_enabled": True,
                "final30_intraday_replacement_enabled": True,
                "dry_run_only": False,
            },
        )
        assert r["mutation_after_lock_enabled"] is False
        assert r["final30_intraday_replacement_enabled"] is False
        assert r["policy_snapshot"]["mutation_after_lock_enabled"] is False
        assert r["policy_snapshot"]["final30_intraday_replacement_enabled"] is False
        assert r["policy_snapshot"]["dry_run_only"] is True


# ===================================================================
# 16. Edge cases
# ===================================================================

class TestEdgeCases:
    def test_no_final30_returns_blocked(self):
        r = plan_controlled_replacement(None, [_pulse_candidate("S", 90.0)])
        assert r["decision"] == "BLOCKED"
        assert "NO_FINAL30_SYMBOLS" in r["reasons"]

    def test_empty_final30_list_returns_blocked(self):
        r = plan_controlled_replacement([], [_pulse_candidate("S", 90.0)])
        assert r["decision"] == "BLOCKED"

    def test_no_candidates_returns_no_replacement(self):
        r = plan_controlled_replacement([_final30_row("W", 30.0)], None)
        assert r["decision"] == "NO_REPLACEMENT"
        assert "NO_PULSE_CANDIDATES" in r["reasons"]

    def test_empty_candidates_returns_no_replacement(self):
        r = plan_controlled_replacement([_final30_row("W", 30.0)], [])
        assert r["decision"] == "NO_REPLACEMENT"

    def test_final30_row_missing_symbol_blocked(self):
        r = plan_controlled_replacement(
            [{"pulse_score": 50.0}],
            [_pulse_candidate("S", 90.0)],
        )
        assert r["decision"] == "BLOCKED"
        assert "FINAL30_SYMBOLS_MISSING_SYMBOL_FIELD" in r["reasons"]

    def test_candidate_missing_symbol_skipped(self):
        f30 = [_final30_row("W", 30.0)]
        candidates = [
            {"pulse_score": 90.0},  # no symbol
            _pulse_candidate("S", 85.0),
        ]
        r = plan_controlled_replacement(f30, candidates, [], {"enabled": True})
        assert r["replace_in_symbol"] == "S"

    def test_all_eligible_have_zero_score(self):
        f30 = [_final30_row("W", 30.0)]
        candidates = [{"symbol": "ZERO", "pulse_score": 0.0}]
        r = plan_controlled_replacement(f30, candidates, [])
        assert r["decision"] in ("NO_REPLACEMENT", "BLOCKED")

    def test_protected_symbols_sorted(self):
        r = plan_controlled_replacement(
            [_final30_row("W", 30.0)],
            [_pulse_candidate("S", 90.0)],
            ["Z", "A", "M"],
        )
        assert r["protected_symbols"] == ["A", "M", "Z"]

    def test_audit_notes_present(self):
        r = plan_controlled_replacement(
            [_final30_row("W", 30.0)],
            [_pulse_candidate("S", 90.0)],
        )
        assert isinstance(r["audit_notes"], list)
        assert len(r["audit_notes"]) > 0

    def test_candidate_evidence_present(self):
        r = plan_controlled_replacement(
            [_final30_row("W", 30.0)],
            [_pulse_candidate("S", 90.0)],
        )
        assert isinstance(r["candidate_evidence"], dict)
        assert "weakest_symbol" in r["candidate_evidence"]
        assert "best_candidate_symbol" in r["candidate_evidence"]
