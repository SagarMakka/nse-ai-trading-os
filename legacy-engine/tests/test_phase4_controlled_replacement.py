from __future__ import annotations

from copy import deepcopy

import pytest

from app.phase4.controlled_replacement import (
    MODEL_VERSION,
    build_override_slots,
    build_policy,
    clamp_score,
    evaluate_controlled_replacement,
    evaluate_replacement_candidate,
    extract_protected_symbols,
    rank_replacement_candidates,
    safe_float,
    safe_list,
    safe_str,
    summarize_replacement_plan,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _pulse(symbols_and_scores: list[tuple]) -> dict:
    candidates = []
    for entry in symbols_and_scores:
        if len(entry) >= 7:
            sym, ps, spr, liq, stale, cache, sector = entry
        elif len(entry) >= 4:
            sym, ps, spr, liq = entry
            stale = False
            cache = False
            sector = "TECH"
        else:
            sym, ps = entry
            spr = 10.0
            liq = 80.0
            stale = False
            cache = False
            sector = "TECH"
        c = {
            "symbol": sym,
            "pulse_score": ps,
            "spread_bps": spr,
            "liquidity_score": liq,
            "stale": stale,
            "cache_fallback": cache,
            "sector": sector,
            "sector_score": 65.0,
            "volume_ratio": 1.8,
            "price_move_pct": 1.5,
            "warnings": [],
            "evidence": ["test_data"],
            "advisory_only": True,
        }
        candidates.append(c)
    return {"pulse_candidates": candidates, "warnings": [], "advisory_only": True}


def _regime(quality: str = "HIGH", confidence: float = 80.0) -> dict:
    return {
        "regime_quality": quality,
        "quality": quality,
        "confidence": confidence,
        "confidence_score": confidence,
        "market_regime": "TRENDING",
        "regime": "TRENDING",
        "allowed_playbooks": ["MOMENTUM"],
        "blocked_playbooks": [],
        "warnings": [],
    }


def _evidence(score: float = 70.0) -> dict:
    return {
        "evidence_score": score,
        "score": score,
        "board_score": score,
        "status": "READY",
        "warnings": [],
        "reasons": [],
    }


def _enabled_policy() -> dict:
    return {"enabled": True}


def _strong_candidate(sym: str = "STRONG1", ps: float = 90.0) -> dict:
    return {
        "symbol": sym,
        "pulse_score": ps,
        "spread_bps": 10.0,
        "liquidity_score": 85.0,
        "sector": "TECH",
        "sector_score": 70.0,
        "volume_ratio": 2.0,
        "price_move_pct": 2.5,
        "stale": False,
        "cache_fallback": False,
        "warnings": [],
        "evidence": ["strong_momentum"],
        "advisory_only": True,
    }


# ===================================================================
# A. Output / shape / invariants
# ===================================================================

class TestOutputShape:
    def test_none_inputs_returns_data_insufficient_shape_exact(self):
        result = evaluate_controlled_replacement()
        assert result["status"] == "DATA_INSUFFICIENT"
        assert result["model_version"] == MODEL_VERSION
        assert result["advisory_only"] is True
        expected_keys = {
            "model_version", "status", "override_slots",
            "replacement_recommendations", "blocked_symbols",
            "retained_symbols", "policy", "warnings", "reasons",
            "advisory_only",
        }
        assert set(result.keys()) == expected_keys
        assert result["override_slots"] == []
        assert result["replacement_recommendations"] == []
        assert result["blocked_symbols"] == []
        assert result["retained_symbols"] == []

    def test_output_shape_exact(self):
        result = evaluate_controlled_replacement(
            final30_symbols=["FINAL1", "FINAL2"],
            pulse=_pulse([("CAND1", 88.0, 8.0, 85.0)]),
            policy=_enabled_policy(),
            regime=_regime(),
        )
        expected_keys = {
            "model_version", "status", "override_slots",
            "replacement_recommendations", "blocked_symbols",
            "retained_symbols", "policy", "warnings", "reasons",
            "advisory_only",
        }
        assert set(result.keys()) == expected_keys
        assert result["status"] in ("APPROVED_ADVISORY", "BLOCKED", "REJECTED", "DATA_INSUFFICIENT")
        assert result["advisory_only"] is True

    def test_override_slot_shape_exact(self):
        slots = build_override_slots(
            pulse=_pulse([("C1", 80.0)]),
            final30_symbols=[],
            policy=_enabled_policy(),
        )
        assert len(slots) >= 1
        slot = slots[0]
        expected_keys = {
            "symbol", "rank", "pulse_score", "sector",
            "reasons", "warnings", "advisory_only",
        }
        assert set(slot.keys()) == expected_keys
        assert slot["advisory_only"] is True

    def test_recommendation_shape_exact(self):
        result = evaluate_controlled_replacement(
            final30_symbols=["FINAL1", "FINAL2"],
            pulse=_pulse([("CAND1", 88.0, 8.0, 85.0)]),
            policy=_enabled_policy(),
            regime=_regime(),
        )
        if result["replacement_recommendations"]:
            rec = result["replacement_recommendations"][0]
            expected_keys = {
                "candidate_symbol", "replace_symbol", "replacement_score",
                "candidate_pulse_score", "removal_reason",
                "acceptance_reasons", "warnings", "advisory_only",
            }
            assert set(rec.keys()) == expected_keys
            assert rec["advisory_only"] is True

    def test_blocked_symbol_shape_exact(self):
        result = evaluate_controlled_replacement(
            final30_symbols=["FINAL1"],
            pulse=_pulse([("FINAL1", 50.0, 10.0, 80.0)]),
            policy=_enabled_policy(),
            regime=_regime(),
        )
        if result["blocked_symbols"]:
            bs = result["blocked_symbols"][0]
            expected_keys = {"symbol", "reason", "reasons", "warnings", "advisory_only"}
            assert set(bs.keys()) == expected_keys
            assert bs["advisory_only"] is True

    def test_retained_symbol_shape_exact(self):
        result = evaluate_controlled_replacement(
            final30_symbols=["FINAL1", "FINAL2"],
            pulse=_pulse([("CAND1", 88.0, 8.0, 85.0)]),
            policy=_enabled_policy(),
            regime=_regime(),
        )
        if result["retained_symbols"]:
            rs = result["retained_symbols"][0]
            expected_keys = {"symbol", "reason", "protected", "advisory_only"}
            assert set(rs.keys()) == expected_keys
            assert rs["advisory_only"] is True

    def test_advisory_only_true_everywhere(self):
        result = evaluate_controlled_replacement(
            final30_symbols=["FINAL1", "FINAL2"],
            pulse=_pulse([("CAND1", 88.0, 8.0, 85.0)]),
            policy=_enabled_policy(),
            regime=_regime(),
        )
        assert result["advisory_only"] is True
        for slot in result["override_slots"]:
            assert slot["advisory_only"] is True
        for rec in result["replacement_recommendations"]:
            assert rec["advisory_only"] is True
        for bs in result["blocked_symbols"]:
            assert bs["advisory_only"] is True
        for rs in result["retained_symbols"]:
            assert rs["advisory_only"] is True
        for key in ("policy", "regime" if "regime" in result else ()):
            pass
        assert result["policy"]["advisory_only"] is True

    def test_model_version(self):
        assert MODEL_VERSION == "CONTROLLED_INTRADAY_REPLACEMENT_V1"
        result = evaluate_controlled_replacement()
        assert result["model_version"] == MODEL_VERSION


# ===================================================================
# B. Policy
# ===================================================================

class TestPolicy:
    def test_default_policy_disabled(self):
        pol = build_policy()
        assert pol["enabled"] is False
        assert pol["advisory_only"] is True
        assert pol["max_override_slots"] == 3
        assert pol["max_replacements_per_day"] == 3
        assert pol["min_pulse_score"] == 75.0
        assert pol["max_spread_bps"] == 35.0
        assert pol["min_liquidity_score"] == 60.0
        assert pol["min_regime_confidence"] == 50.0
        assert pol["allowed_regime_qualities"] == ["HIGH", "MEDIUM"]
        assert pol["require_evidence_board"] is False
        assert pol["allow_stale_candidates"] is False
        assert pol["allow_cache_fallback_candidates"] is False

    def test_policy_override_copied_not_mutated(self):
        original = {"enabled": True, "max_override_slots": 5}
        original_copy = deepcopy(original)
        pol = build_policy(original)
        assert pol["enabled"] is True
        assert pol["max_override_slots"] == 5
        assert original == original_copy
        pol["enabled"] = False
        assert original["enabled"] is True

    def test_policy_cannot_disable_advisory_only(self):
        pol = build_policy({"advisory_only": False})
        assert pol["advisory_only"] is True

    def test_max_override_slots_cap(self):
        pulse = _pulse([
            ("A", 90.0), ("B", 85.0), ("C", 80.0), ("D", 75.0), ("E", 70.0),
        ])
        slots = build_override_slots(
            pulse=pulse,
            final30_symbols=[],
            policy={"max_override_slots": 2},
        )
        assert len(slots) <= 2

    def test_max_replacements_per_day_enforced(self):
        result = evaluate_controlled_replacement(
            final30_symbols=["F1", "F2", "F3"],
            pulse=_pulse([("C1", 90.0, 8.0, 85.0)]),
            policy={"enabled": True, "max_replacements_per_day": 1},
            replacement_state={"replacements_used_today": 1},
            regime=_regime(),
        )
        assert result["status"] == "BLOCKED"
        assert "REPLACEMENT_LIMIT_REACHED" in result["reasons"]

    def test_replacements_used_today_counter_blocks_when_at_cap(self):
        result = evaluate_controlled_replacement(
            final30_symbols=["F1", "F2"],
            pulse=_pulse([("C1", 90.0, 8.0, 85.0)]),
            policy={"enabled": True},
            replacement_state={"replacements_used_today": 3},
            regime=_regime(),
        )
        assert result["status"] == "BLOCKED"
        assert "REPLACEMENT_LIMIT_REACHED" in result["reasons"]

    def test_cooldown_enforcement_blocks(self):
        result = evaluate_controlled_replacement(
            final30_symbols=["F1", "F2"],
            pulse=_pulse([("C1", 90.0, 8.0, 85.0)]),
            policy={"enabled": True},
            replacement_state={"minutes_since_last_replacement": 5},
            regime=_regime(),
        )
        assert result["status"] == "BLOCKED"
        assert "REPLACEMENT_COOLDOWN_ACTIVE" in result["reasons"]

    def test_cooldown_allows_after_min_minutes(self):
        result = evaluate_controlled_replacement(
            final30_symbols=["F1", "F2"],
            pulse=_pulse([("C1", 90.0, 8.0, 85.0)]),
            policy={"enabled": True},
            replacement_state={"minutes_since_last_replacement": 45},
            regime=_regime(),
        )
        assert "REPLACEMENT_COOLDOWN_ACTIVE" not in result["reasons"]


# ===================================================================
# C. Protected symbols
# ===================================================================

class TestProtectedSymbols:
    def test_open_position_protected(self):
        result = extract_protected_symbols(
            current_positions=[{"symbol": "RELIANCE", "status": "OPEN"}],
        )
        assert "RELIANCE" in result["protected_symbols"]

    def test_pending_order_protected(self):
        result = extract_protected_symbols(
            pending_orders=[{"symbol": "TCS", "status": "PENDING"}],
        )
        assert "TCS" in result["protected_symbols"]

    def test_unclear_position_status_protected_conservatively(self):
        result = extract_protected_symbols(
            current_positions=[{"trading_symbol": "INFY"}],
        )
        assert "INFY" in result["protected_symbols"]

    def test_closed_position_not_protected(self):
        result = extract_protected_symbols(
            current_positions=[{"symbol": "HDFC", "status": "CLOSED"}],
        )
        assert "HDFC" not in result["protected_symbols"]

    def test_closed_position_alt_marker(self):
        for marker in ("EXITED", "FLAT", "SQUAREDOFF"):
            result = extract_protected_symbols(
                current_positions=[{"symbol": "S", "status": marker}],
            )
            assert "S" not in result["protected_symbols"]

    def test_completed_order_not_protected(self):
        result = extract_protected_symbols(
            pending_orders=[{"symbol": "SBIN", "status": "COMPLETE"}],
        )
        assert "SBIN" not in result["protected_symbols"]

    def test_completed_order_alt_marker(self):
        for marker in ("FILLED", "CANCELLED", "REJECTED", "EXPIRED"):
            result = extract_protected_symbols(
                pending_orders=[{"symbol": "S", "status": marker}],
            )
            assert "S" not in result["protected_symbols"]

    def test_current_positions_dict_supported(self):
        result = extract_protected_symbols(
            current_positions={"RELIANCE": {"symbol": "RELIANCE", "status": "OPEN"}},
        )
        assert "RELIANCE" in result["protected_symbols"]

    def test_current_positions_dict_symbol_status(self):
        result = extract_protected_symbols(
            current_positions={"RELIANCE": "OPEN"},
        )
        assert "RELIANCE" in result["protected_symbols"]

    def test_pending_orders_dict_supported(self):
        result = extract_protected_symbols(
            pending_orders={"TCS": {"symbol": "TCS", "status": "PENDING"}},
        )
        assert "TCS" in result["protected_symbols"]

    def test_pending_orders_dict_symbol_status(self):
        result = extract_protected_symbols(
            pending_orders={"INFY": "NEW"},
        )
        assert "INFY" in result["protected_symbols"]

    def test_extract_multiple_symbol_fields(self):
        for field in ("trading_symbol", "stock", "security", "instrument"):
            result = extract_protected_symbols(
                current_positions=[{field: "TEST", "status": "OPEN"}],
            )
            assert "TEST" in result["protected_symbols"]


# ===================================================================
# D. Candidate rejection
# ===================================================================

class TestCandidateRejection:
    def test_duplicate_candidate_already_in_final30_rejected(self):
        result = evaluate_controlled_replacement(
            final30_symbols=["FINAL1", "FINAL2"],
            pulse=_pulse([("FINAL1", 90.0, 5.0, 95.0)]),
            policy=_enabled_policy(),
            regime=_regime(),
        )
        assert result["status"] in ("BLOCKED", "REJECTED")
        assert any(
            "DUPLICATE_FINAL30_SYMBOL" in bs.get("reasons", [])
            for bs in result["blocked_symbols"]
        )

    def test_duplicate_candidates_deduped_in_plan(self):
        pulse = _pulse([("C1", 90.0), ("C1", 85.0)])
        result = evaluate_controlled_replacement(
            final30_symbols=["FINAL1", "FINAL2"],
            pulse=pulse,
            policy=_enabled_policy(),
            regime=_regime(),
        )
        c1_recs = [r for r in result["replacement_recommendations"] if r.get("candidate_symbol") == "C1"]
        assert len(c1_recs) <= 1
        c1_blocked = [b for b in result["blocked_symbols"] if b.get("symbol") == "C1"]
        assert any("DUPLICATE_CANDIDATE" in b.get("reasons", []) for b in c1_blocked)

    def test_stale_candidate_rejected(self):
        result = evaluate_replacement_candidate(
            candidate={"symbol": "C1", "pulse_score": 90.0, "stale": True},
            final30_symbols=["FINAL1"],
            protected_symbols=[],
            policy=_enabled_policy(),
        )
        assert result["accepted"] is False
        assert "STALE_CANDIDATE" in result["reasons"]

    def test_cache_fallback_candidate_rejected(self):
        result = evaluate_replacement_candidate(
            candidate={"symbol": "C1", "pulse_score": 90.0, "cache_fallback": True},
            final30_symbols=["FINAL1"],
            protected_symbols=[],
            policy=_enabled_policy(),
        )
        assert result["accepted"] is False
        assert "CACHE_FALLBACK_CANDIDATE" in result["reasons"]

    def test_high_spread_rejected(self):
        result = evaluate_replacement_candidate(
            candidate={"symbol": "C1", "pulse_score": 90.0, "spread_bps": 100.0},
            final30_symbols=["FINAL1"],
            protected_symbols=[],
            policy=_enabled_policy(),
        )
        assert result["accepted"] is False
        assert "HIGH_SPREAD" in result["reasons"]

    def test_low_liquidity_rejected(self):
        result = evaluate_replacement_candidate(
            candidate={"symbol": "C1", "pulse_score": 90.0, "liquidity_score": 20.0},
            final30_symbols=["FINAL1"],
            protected_symbols=[],
            policy=_enabled_policy(),
        )
        assert result["accepted"] is False
        assert "LOW_LIQUIDITY" in result["reasons"]

    def test_weak_pulse_rejected(self):
        result = evaluate_replacement_candidate(
            candidate={"symbol": "C1", "pulse_score": 30.0},
            final30_symbols=["FINAL1"],
            protected_symbols=[],
            policy=_enabled_policy(),
        )
        assert result["accepted"] is False
        assert "WEAK_PULSE_SCORE" in result["reasons"]

    def test_missing_candidate_symbol_rejected(self):
        result = evaluate_replacement_candidate(
            candidate={"pulse_score": 90.0},
            final30_symbols=["FINAL1"],
            protected_symbols=[],
            policy=_enabled_policy(),
        )
        assert result["accepted"] is False
        assert "MISSING_SYMBOL" in result["reasons"]

    def test_missing_pulse_candidates_data_insufficient(self):
        result = evaluate_controlled_replacement(
            final30_symbols=["F1", "F2"],
            pulse={"pulse_candidates": []},
            policy=_enabled_policy(),
        )
        assert result["status"] == "DATA_INSUFFICIENT"

    def test_missing_pulse_data_insufficient(self):
        result = evaluate_controlled_replacement(
            final30_symbols=["F1", "F2"],
            pulse=None,
            policy=_enabled_policy(),
        )
        assert result["status"] == "DATA_INSUFFICIENT"

    def test_regime_low_quality_blocks(self):
        result = evaluate_controlled_replacement(
            final30_symbols=["F1", "F2"],
            pulse=_pulse([("C1", 90.0, 8.0, 85.0)]),
            policy=_enabled_policy(),
            regime=_regime(quality="LOW"),
        )
        assert result["status"] == "BLOCKED"
        assert "REGIME_CONFLICT" in result["reasons"]

    def test_regime_data_insufficient_blocks(self):
        result = evaluate_controlled_replacement(
            final30_symbols=["F1", "F2"],
            pulse=_pulse([("C1", 90.0, 8.0, 85.0)]),
            policy=_enabled_policy(),
            regime=None,
        )
        # No regime quality, no conflict — should proceed
        assert result["status"] not in ("DATA_INSUFFICIENT",)

    def test_regime_confidence_below_threshold_blocks(self):
        result = evaluate_controlled_replacement(
            final30_symbols=["F1", "F2"],
            pulse=_pulse([("C1", 90.0, 8.0, 85.0)]),
            policy=_enabled_policy(),
            regime=_regime(quality="HIGH", confidence=20.0),
        )
        assert result["status"] == "BLOCKED"
        assert "REGIME_CONFIDENCE_BELOW_THRESHOLD" in result["reasons"]

    def test_evidence_board_required_but_missing_blocks(self):
        result = evaluate_controlled_replacement(
            final30_symbols=["F1", "F2"],
            pulse=_pulse([("C1", 90.0, 8.0, 85.0)]),
            policy={"enabled": True, "require_evidence_board": True},
            regime=_regime(),
            evidence_board=None,
        )
        assert result["status"] == "BLOCKED"
        assert "EVIDENCE_BOARD_WEAK" in result["reasons"]

    def test_evidence_board_weak_blocks(self):
        result = evaluate_controlled_replacement(
            final30_symbols=["F1", "F2"],
            pulse=_pulse([("C1", 90.0, 8.0, 85.0)]),
            policy={"enabled": True, "require_evidence_board": True},
            regime=_regime(),
            evidence_board=_evidence(score=20.0),
        )
        assert result["status"] == "BLOCKED"
        assert "EVIDENCE_BOARD_WEAK" in result["reasons"]


# ===================================================================
# E. Positive / deterministic behavior
# ===================================================================

class TestPositiveDeterministic:
    def test_policy_enabled_strong_candidate_approved_advisory(self):
        result = evaluate_controlled_replacement(
            final30_symbols=["FINAL1", "FINAL2"],
            pulse=_pulse([("CAND1", 88.0, 8.0, 85.0)]),
            policy=_enabled_policy(),
            regime=_regime(),
        )
        assert result["status"] == "APPROVED_ADVISORY"
        assert len(result["replacement_recommendations"]) >= 1

    def test_recommendations_sorted_by_score_desc_then_symbol(self):
        pulse_data = [
            ("CAND_B", 80.0, 8.0, 85.0),
            ("CAND_A", 90.0, 8.0, 85.0),
            ("CAND_C", 85.0, 8.0, 85.0),
        ]
        result = evaluate_controlled_replacement(
            final30_symbols=["F1", "F2", "F3"],
            pulse=_pulse(pulse_data),
            policy=_enabled_policy(),
            regime=_regime(),
        )
        recs = result["replacement_recommendations"]
        if len(recs) >= 2:
            scores = [r["replacement_score"] for r in recs]
            syms = [r["candidate_symbol"] for r in recs]
            for i in range(len(recs) - 1):
                assert scores[i] >= scores[i + 1]
                if scores[i] == scores[i + 1]:
                    assert syms[i] <= syms[i + 1]

    def test_ranking_deterministic(self):
        candidates = [
            {"accepted": True, "candidate_symbol": "B", "replacement_score": 85.0},
            {"accepted": True, "candidate_symbol": "A", "replacement_score": 90.0},
            {"accepted": True, "candidate_symbol": "C", "replacement_score": 85.0},
        ]
        ranked = rank_replacement_candidates(candidates)
        assert ranked[0]["candidate_symbol"] == "A"
        assert ranked[1]["candidate_symbol"] == "B"
        assert ranked[2]["candidate_symbol"] == "C"

    def test_replace_target_never_protected(self):
        result = evaluate_controlled_replacement(
            final30_symbols=["PROTECTED", "REMOVABLE"],
            current_positions=[{"symbol": "PROTECTED", "status": "OPEN"}],
            pulse=_pulse([("CAND1", 90.0, 8.0, 85.0)]),
            policy=_enabled_policy(),
            regime=_regime(),
        )
        recs = result["replacement_recommendations"]
        if recs:
            assert all(r["replace_symbol"] != "PROTECTED" for r in recs)

    def test_replace_target_deterministic_from_lowest_final30_pulse(self):
        pulse = _pulse([
            ("CAND1", 90.0, 8.0, 85.0),
            ("LOW", 30.0, 8.0, 85.0),
            ("MED", 60.0, 8.0, 85.0),
        ])
        result = evaluate_controlled_replacement(
            final30_symbols=["LOW", "MED", "HIGH"],
            pulse=pulse,
            policy=_enabled_policy(),
            regime=_regime(),
        )
        recs = result["replacement_recommendations"]
        if recs:
            assert recs[0]["replace_symbol"] == "LOW"

    def test_replace_target_deterministic_alphabetical_fallback(self):
        result = evaluate_controlled_replacement(
            final30_symbols=["ZEBRA", "YAK", "XRAY"],
            pulse=_pulse([("CAND1", 90.0, 8.0, 85.0)]),
            policy=_enabled_policy(),
            regime=_regime(),
        )
        recs = result["replacement_recommendations"]
        if recs:
            # Last alphabetically among unprotected
            assert recs[0]["replace_symbol"] == "ZEBRA"

    def test_override_slots_sorted_by_pulse_score(self):
        slots = build_override_slots(
            pulse=_pulse([("A", 80.0), ("B", 95.0), ("C", 70.0)]),
            final30_symbols=[],
            policy={},
        )
        assert len(slots) == 3
        assert slots[0]["symbol"] == "B"
        assert slots[1]["symbol"] == "A"
        assert slots[2]["symbol"] == "C"

    def test_rejected_when_policy_enabled_but_no_candidate_passes(self):
        result = evaluate_controlled_replacement(
            final30_symbols=["F1", "F2"],
            pulse=_pulse([("C1", 50.0, 8.0, 85.0)]),
            policy=_enabled_policy(),
            regime=_regime(),
        )
        # weak pulse -> no candidate passes -> REJECTED (not BLOCKED)
        assert result["status"] == "REJECTED"

    def test_all_final30_protected_no_replacement(self):
        result = evaluate_controlled_replacement(
            final30_symbols=["F1", "F2"],
            current_positions=[{"symbol": "F1", "status": "OPEN"}, {"symbol": "F2", "status": "OPEN"}],
            pulse=_pulse([("C1", 90.0, 8.0, 85.0)]),
            policy=_enabled_policy(),
            regime=_regime(),
        )
        assert "NO_REPLACEABLE_FINAL30_SYMBOL" in str(result["blocked_symbols"])
        assert result["status"] in ("BLOCKED", "REJECTED")


# ===================================================================
# F. No mutation / purity
# ===================================================================

class TestNoMutation:
    def test_no_mutation_of_final30_symbols(self):
        final30 = ["F1", "F2"]
        copy_f30 = deepcopy(final30)
        evaluate_controlled_replacement(
            final30_symbols=final30,
            pulse=_pulse([("C1", 90.0, 8.0, 85.0)]),
            policy=_enabled_policy(),
            regime=_regime(),
        )
        assert final30 == copy_f30

    def test_no_mutation_of_current_positions(self):
        positions = [{"symbol": "P1", "status": "OPEN"}]
        copy_pos = deepcopy(positions)
        evaluate_controlled_replacement(
            final30_symbols=["F1"],
            current_positions=positions,
            pulse=_pulse([("C1", 90.0, 8.0, 85.0)]),
            policy=_enabled_policy(),
            regime=_regime(),
        )
        assert positions == copy_pos

    def test_no_mutation_of_pending_orders(self):
        orders = [{"symbol": "O1", "status": "PENDING"}]
        copy_ord = deepcopy(orders)
        evaluate_controlled_replacement(
            final30_symbols=["F1"],
            pending_orders=orders,
            pulse=_pulse([("C1", 90.0, 8.0, 85.0)]),
            policy=_enabled_policy(),
            regime=_regime(),
        )
        assert orders == copy_ord

    def test_no_mutation_of_pulse(self):
        pulse = _pulse([("C1", 90.0, 8.0, 85.0)])
        copy_pulse = deepcopy(pulse)
        evaluate_controlled_replacement(
            final30_symbols=["F1"],
            pulse=pulse,
            policy=_enabled_policy(),
            regime=_regime(),
        )
        assert pulse == copy_pulse

    def test_no_mutation_of_regime(self):
        regime = _regime()
        copy_reg = deepcopy(regime)
        evaluate_controlled_replacement(
            final30_symbols=["F1"],
            pulse=_pulse([("C1", 90.0, 8.0, 85.0)]),
            policy=_enabled_policy(),
            regime=regime,
        )
        assert regime == copy_reg

    def test_no_mutation_of_replacement_state(self):
        state = {"replacements_used_today": 0, "minutes_since_last_replacement": 45}
        copy_state = deepcopy(state)
        evaluate_controlled_replacement(
            final30_symbols=["F1"],
            pulse=_pulse([("C1", 90.0, 8.0, 85.0)]),
            policy=_enabled_policy(),
            regime=_regime(),
            replacement_state=state,
        )
        assert state == copy_state

    def test_no_mutation_of_policy(self):
        policy = {"enabled": True}
        copy_pol = deepcopy(policy)
        evaluate_controlled_replacement(
            final30_symbols=["F1"],
            pulse=_pulse([("C1", 90.0, 8.0, 85.0)]),
            policy=policy,
            regime=_regime(),
        )
        assert policy == copy_pol


# ===================================================================
# G. Source safety
# ===================================================================

class TestModuleSafety:
    def test_no_dhan_provider_broker_config_imports(self):
        import inspect
        from app.phase4 import controlled_replacement as cr_module
        source = inspect.getsource(cr_module)
        lower_src = source.lower()
        assert "import dhan" not in lower_src
        assert "from dhan" not in lower_src
        assert "dhanauth" not in lower_src
        assert "dhan_broker" not in lower_src
        assert "dhan_market" not in lower_src
        assert "paper_broker" not in lower_src
        assert "broker_router" not in lower_src
        assert "import app." not in lower_src and "from app." not in lower_src
        assert "load_config" not in lower_src
        assert "os.environ" not in source
        assert "dotenv" not in source
        assert ".env" not in source

    def test_no_app_internal_imports(self):
        import inspect
        from app.phase4 import controlled_replacement as cr_module
        source = inspect.getsource(cr_module)
        assert "import app." not in source
        assert "from app." not in source

    def test_no_file_io_or_json_write_terms(self):
        import inspect
        from app.phase4 import controlled_replacement as cr_module
        source = inspect.getsource(cr_module)
        for term in ["write_json", "open(", "file_read"]:
            assert term not in source, f"Found forbidden term: {term}"

    def test_no_final30_mutation_terms(self):
        import inspect
        from app.phase4 import controlled_replacement as cr_module
        source = inspect.getsource(cr_module)
        for term in ["lock_final_30_for_today", "create_progressive_lock"]:
            assert term not in source, f"Found forbidden term: {term}"

    def test_no_universe_or_adaptive_imports(self):
        import inspect
        from app.phase4 import controlled_replacement as cr_module
        source = inspect.getsource(cr_module)
        lower_src = source.lower()
        assert "universe_discovery" not in lower_src
        assert "adaptive_universe" not in lower_src
        assert "final30_guard" not in lower_src

    def test_no_execution_order_terms(self):
        import inspect
        from app.phase4 import controlled_replacement as cr_module
        source = inspect.getsource(cr_module)
        lower_src = source.lower()
        for term in ["place_order", "send_order", "modify_order",
                      "cancel_order", "approve_trade", "execute_trade"]:
            assert term not in lower_src, f"Found forbidden term: {term}"

    def test_no_runtime_integration_terms(self):
        import inspect
        from app.phase4 import controlled_replacement as cr_module
        source = inspect.getsource(cr_module)
        lower_src = source.lower()
        for term in ["provider_call", "api_call", "load_config"]:
            assert term not in lower_src, f"Found forbidden term: {term}"

    def test_no_full_scan_terms(self):
        import inspect
        from app.phase4 import controlled_replacement as cr_module
        source = inspect.getsource(cr_module)
        lower_src = source.lower()
        for term in ["scan_universe", "scan_nse", "fetch_live"]:
            assert term not in lower_src, f"Found forbidden term: {term}"

    def test_summary_safe_and_short(self):
        plan = {
            "status": "APPROVED_ADVISORY",
            "override_slots": [],
            "replacement_recommendations": [],
            "blocked_symbols": [],
            "retained_symbols": [],
            "warnings": [],
        }
        summary = summarize_replacement_plan(plan)
        assert isinstance(summary, str)
        assert len(summary) > 0
        assert len(summary) < 500

    def test_summary_none(self):
        summary = summarize_replacement_plan(None)
        assert summary == "CONTROLLED_REPLACEMENT: no plan data"

    def test_summary_empty_dict(self):
        summary = summarize_replacement_plan({})
        assert isinstance(summary, str)
        assert len(summary) > 0


# ===================================================================
# Safe helper tests
# ===================================================================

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

    def test_clamp_score_clamps(self):
        assert clamp_score(150) == 100.0
        assert clamp_score(-10) == 0.0
        assert clamp_score(50) == 50.0


# ===================================================================
# Edge cases
# ===================================================================

class TestEdgeCases:
    def test_no_candidates_with_symbols_data_insufficient(self):
        result = evaluate_controlled_replacement(
            final30_symbols=["F1", "F2"],
            pulse={"pulse_candidates": [{"pulse_score": 90}]},
        )
        assert result["status"] == "DATA_INSUFFICIENT"

    def test_policy_disabled_blocks_even_strong_candidate(self):
        result = evaluate_controlled_replacement(
            final30_symbols=["F1", "F2"],
            pulse=_pulse([("C1", 95.0, 5.0, 95.0)]),
            policy={"enabled": False},
            regime=_regime(),
        )
        assert result["status"] == "BLOCKED"
        assert "POLICY_DISABLED" in result["reasons"]

    def test_empty_policy_uses_defaults(self):
        pol = build_policy({})
        assert pol["enabled"] is False

    def test_override_slots_exclude_final30_symbols(self):
        slots = build_override_slots(
            pulse=_pulse([("F1", 95.0), ("C1", 80.0)]),
            final30_symbols=["F1"],
        )
        syms = [s["symbol"] for s in slots]
        assert "F1" not in syms
        assert "C1" in syms

    def test_warnings_propagate_from_pulse(self):
        pulse = {
            "pulse_candidates": [_strong_candidate()],
            "warnings": ["STALE_PROVIDER_DATA"],
            "advisory_only": True,
        }
        result = evaluate_controlled_replacement(
            final30_symbols=["F1", "F2"],
            pulse=pulse,
            policy=_enabled_policy(),
            regime=_regime(),
        )
        assert "STALE_PROVIDER_DATA" in result["warnings"]

    def test_retained_includes_protected_symbols(self):
        result = evaluate_controlled_replacement(
            final30_symbols=["F1", "F2"],
            current_positions=[{"symbol": "F1", "status": "OPEN"}],
            pulse=_pulse([("C1", 90.0, 8.0, 85.0)]),
            policy=_enabled_policy(),
            regime=_regime(),
        )
        retained_syms = {r["symbol"] for r in result["retained_symbols"]}
        assert "F1" in retained_syms

    def test_recommendations_respect_override_slot_limit(self):
        candidates = [(f"C{i}", 90.0, 8.0, 85.0) for i in range(10)]
        slots = build_override_slots(
            pulse=_pulse(candidates),
            final30_symbols=["F1", "F2"],
            policy={"max_override_slots": 2},
        )
        assert len(slots) <= 2

    def test_evaluate_controlled_replacement_handles_no_pulse_warnings(self):
        result = evaluate_controlled_replacement(
            final30_symbols=["F1"],
            pulse=_pulse([("C1", 90.0, 8.0, 85.0)]),
            policy=_enabled_policy(),
            regime=_regime(),
        )
        assert isinstance(result["warnings"], list)

    def test_evaluate_replacement_candidate_none_candidate(self):
        result = evaluate_replacement_candidate(candidate=None)
        assert result["accepted"] is False

    def test_build_policy_with_none(self):
        pol = build_policy(None)
        assert pol["enabled"] is False

    def test_build_policy_with_unknown_keys_ignored(self):
        pol = build_policy({"unknown_key": 123, "enabled": True})
        assert pol["enabled"] is True
        assert "unknown_key" not in pol


# ===================================================================
# Additional policy edge cases
# ===================================================================

class TestPolicyEdgeCases:
    def test_allowed_regime_qualities_custom(self):
        result = evaluate_controlled_replacement(
            final30_symbols=["F1", "F2"],
            pulse=_pulse([("C1", 90.0, 8.0, 85.0)]),
            policy={"enabled": True, "allowed_regime_qualities": ["HIGH"]},
            regime=_regime(quality="MEDIUM"),
        )
        assert result["status"] == "BLOCKED"
        assert "REGIME_CONFLICT" in result["reasons"]

    def test_evidence_board_required_present_and_strong(self):
        result = evaluate_controlled_replacement(
            final30_symbols=["F1", "F2"],
            pulse=_pulse([("C1", 90.0, 8.0, 85.0)]),
            policy={"enabled": True, "require_evidence_board": True},
            regime=_regime(),
            evidence_board=_evidence(score=80.0),
        )
        assert result["status"] == "APPROVED_ADVISORY"
        assert "EVIDENCE_BOARD_WEAK" not in result["reasons"]

    def test_stale_allowed_when_policy_permits(self):
        result = evaluate_replacement_candidate(
            candidate={"symbol": "C1", "pulse_score": 90.0, "stale": True,
                       "spread_bps": 10.0, "liquidity_score": 85.0},
            final30_symbols=["F1"],
            protected_symbols=[],
            policy={"enabled": True, "allow_stale_candidates": True},
        )
        assert result["accepted"] is True

    def test_cache_fallback_allowed_when_policy_permits(self):
        result = evaluate_replacement_candidate(
            candidate={"symbol": "C1", "pulse_score": 90.0, "cache_fallback": True,
                       "spread_bps": 10.0, "liquidity_score": 85.0},
            final30_symbols=["F1"],
            protected_symbols=[],
            policy={"enabled": True, "allow_cache_fallback_candidates": True},
        )
        assert result["accepted"] is True


# ===================================================================
# H. BLOCKED plan must not expose recommendations
# ===================================================================

class TestBlockedPlanNoRecommendations:
    def test_blocked_policy_disabled_has_no_recommendations(self):
        result = evaluate_controlled_replacement(
            final30_symbols=["F1", "F2"],
            pulse=_pulse([("C1", 95.0, 5.0, 95.0)]),
            policy={"enabled": False},
            regime=_regime(),
        )
        assert result["status"] == "BLOCKED"
        assert result["replacement_recommendations"] == []

    def test_blocked_cap_reached_has_no_recommendations(self):
        result = evaluate_controlled_replacement(
            final30_symbols=["F1", "F2"],
            pulse=_pulse([("C1", 95.0, 5.0, 95.0)]),
            policy={"enabled": True, "max_replacements_per_day": 2},
            replacement_state={"replacements_used_today": 2},
            regime=_regime(),
        )
        assert result["status"] == "BLOCKED"
        assert result["replacement_recommendations"] == []

    def test_blocked_cooldown_has_no_recommendations(self):
        result = evaluate_controlled_replacement(
            final30_symbols=["F1", "F2"],
            pulse=_pulse([("C1", 95.0, 5.0, 95.0)]),
            policy={"enabled": True},
            replacement_state={"minutes_since_last_replacement": 5},
            regime=_regime(),
        )
        assert result["status"] == "BLOCKED"
        assert result["replacement_recommendations"] == []

    def test_blocked_regime_conflict_has_no_recommendations(self):
        result = evaluate_controlled_replacement(
            final30_symbols=["F1", "F2"],
            pulse=_pulse([("C1", 95.0, 5.0, 95.0)]),
            policy=_enabled_policy(),
            regime=_regime(quality="LOW"),
        )
        assert result["status"] == "BLOCKED"
        assert result["replacement_recommendations"] == []

    def test_blocked_evidence_required_missing_has_no_recommendations(self):
        result = evaluate_controlled_replacement(
            final30_symbols=["F1", "F2"],
            pulse=_pulse([("C1", 95.0, 5.0, 95.0)]),
            policy={"enabled": True, "require_evidence_board": True},
            regime=_regime(),
            evidence_board=None,
        )
        assert result["status"] == "BLOCKED"
        assert result["replacement_recommendations"] == []

    def test_blocked_evidence_required_empty_has_no_recommendations(self):
        result = evaluate_controlled_replacement(
            final30_symbols=["F1", "F2"],
            pulse=_pulse([("C1", 95.0, 5.0, 95.0)]),
            policy={"enabled": True, "require_evidence_board": True},
            regime=_regime(),
            evidence_board={},
        )
        assert result["status"] == "BLOCKED"
        assert result["replacement_recommendations"] == []

    def test_blocked_evidence_required_scoreless_has_no_recommendations(self):
        result = evaluate_controlled_replacement(
            final30_symbols=["F1", "F2"],
            pulse=_pulse([("C1", 95.0, 5.0, 95.0)]),
            policy={"enabled": True, "require_evidence_board": True},
            regime=_regime(),
            evidence_board={"status": "OK"},
        )
        assert result["status"] == "BLOCKED"
        assert result["replacement_recommendations"] == []


# ===================================================================
# I. Public recommendation shape
# ===================================================================

class TestPublicRecommendationShape:
    def test_public_recommendation_shape_exact_when_approved(self):
        result = evaluate_controlled_replacement(
            final30_symbols=["FINAL1", "FINAL2"],
            pulse=_pulse([("CAND1", 88.0, 8.0, 85.0)]),
            policy=_enabled_policy(),
            regime=_regime(),
        )
        assert result["status"] == "APPROVED_ADVISORY"
        for rec in result["replacement_recommendations"]:
            expected_keys = {
                "candidate_symbol", "replace_symbol", "replacement_score",
                "candidate_pulse_score", "removal_reason",
                "acceptance_reasons", "warnings", "advisory_only",
            }
            assert set(rec.keys()) == expected_keys
            forbidden = {"accepted", "reasons", "blocked", "blocked_reason", "reason", "protected"}
            assert not forbidden.intersection(rec.keys())

    def test_blocked_plan_never_exposes_internal_candidate_eval_shape(self):
        result = evaluate_controlled_replacement(
            final30_symbols=["F1", "F2"],
            pulse=_pulse([("C1", 95.0, 5.0, 95.0)]),
            policy={"enabled": False},
            regime=_regime(),
        )
        assert result["status"] == "BLOCKED"
        assert result["replacement_recommendations"] == []
        for bs in result["blocked_symbols"]:
            expected_keys = {"symbol", "reason", "reasons", "warnings", "advisory_only"}
            assert set(bs.keys()) == expected_keys


# ===================================================================
# J. Duplicate candidate handling
# ===================================================================

class TestDuplicateCandidate:
    def test_duplicate_candidate_symbols_do_not_create_duplicate_recommendations(self):
        pulse_data = [
            ("C1", 90.0, 8.0, 85.0),
            ("C1", 85.0, 8.0, 85.0),
            ("C2", 80.0, 8.0, 85.0),
        ]
        result = evaluate_controlled_replacement(
            final30_symbols=["F1", "F2", "F3"],
            pulse=_pulse(pulse_data),
            policy=_enabled_policy(),
            regime=_regime(),
        )
        symbols = [r["candidate_symbol"] for r in result["replacement_recommendations"]]
        assert symbols.count("C1") <= 1
        assert symbols.count("C2") <= 1

    def test_duplicate_candidate_symbols_record_blocked_duplicate(self):
        pulse_data = [
            ("C1", 90.0, 8.0, 85.0),
            ("C1", 85.0, 8.0, 85.0),
        ]
        result = evaluate_controlled_replacement(
            final30_symbols=["F1", "F2"],
            pulse=_pulse(pulse_data),
            policy=_enabled_policy(),
            regime=_regime(),
        )
        dup_blocked = [b for b in result["blocked_symbols"] if b.get("symbol") == "C1" and "DUPLICATE_CANDIDATE" in b.get("reasons", [])]
        assert len(dup_blocked) >= 1


# ===================================================================
# K. Direct evaluate_replacement_candidate gate enforcement
# ===================================================================

class TestDirectEvaluateCandidateGates:
    def test_evaluate_replacement_candidate_blocks_policy_disabled(self):
        result = evaluate_replacement_candidate(
            candidate={"symbol": "C1", "pulse_score": 90.0},
            final30_symbols=["FINAL1"],
            protected_symbols=[],
            policy={"enabled": False},
        )
        assert result["accepted"] is False
        assert result["blocked_reason"] == "POLICY_DISABLED"

    def test_evaluate_replacement_candidate_blocks_cap_reached(self):
        result = evaluate_replacement_candidate(
            candidate={"symbol": "C1", "pulse_score": 90.0},
            final30_symbols=["FINAL1"],
            protected_symbols=[],
            policy={"enabled": True, "max_replacements_per_day": 2},
            replacement_state={"replacements_used_today": 2},
        )
        assert result["accepted"] is False
        assert result["blocked_reason"] == "REPLACEMENT_LIMIT_REACHED"

    def test_evaluate_replacement_candidate_blocks_cooldown(self):
        result = evaluate_replacement_candidate(
            candidate={"symbol": "C1", "pulse_score": 90.0},
            final30_symbols=["FINAL1"],
            protected_symbols=[],
            policy={"enabled": True},
            replacement_state={"minutes_since_last_replacement": 5},
        )
        assert result["accepted"] is False
        assert result["blocked_reason"] == "REPLACEMENT_COOLDOWN_ACTIVE"

    def test_evaluate_replacement_candidate_blocks_cooldown_flag(self):
        result = evaluate_replacement_candidate(
            candidate={"symbol": "C1", "pulse_score": 90.0},
            final30_symbols=["FINAL1"],
            protected_symbols=[],
            policy={"enabled": True},
            replacement_state={"cooldown_active": True},
        )
        assert result["accepted"] is False
        assert result["blocked_reason"] == "REPLACEMENT_COOLDOWN_ACTIVE"

    def test_evaluate_replacement_candidate_blocks_regime_conflict(self):
        result = evaluate_replacement_candidate(
            candidate={"symbol": "C1", "pulse_score": 90.0},
            final30_symbols=["FINAL1"],
            protected_symbols=[],
            policy=_enabled_policy(),
            regime=_regime(quality="LOW"),
        )
        assert result["accepted"] is False
        assert result["blocked_reason"] == "REGIME_CONFLICT"

    def test_evaluate_replacement_candidate_blocks_low_regime_confidence(self):
        result = evaluate_replacement_candidate(
            candidate={"symbol": "C1", "pulse_score": 90.0},
            final30_symbols=["FINAL1"],
            protected_symbols=[],
            policy=_enabled_policy(),
            regime=_regime(quality="HIGH", confidence=20.0),
        )
        assert result["accepted"] is False
        assert result["blocked_reason"] == "REGIME_CONFIDENCE_BELOW_THRESHOLD"

    def test_evaluate_replacement_candidate_blocks_required_scoreless_evidence(self):
        result = evaluate_replacement_candidate(
            candidate={"symbol": "C1", "pulse_score": 90.0},
            final30_symbols=["FINAL1"],
            protected_symbols=[],
            policy={"enabled": True, "require_evidence_board": True},
            regime=_regime(),
            evidence_board={"status": "OK"},
        )
        assert result["accepted"] is False
        assert result["blocked_reason"] == "EVIDENCE_BOARD_WEAK"


# ===================================================================
# L. REJECTED status with weak candidates
# ===================================================================

class TestRejectedStatus:
    def test_rejected_no_recommendations_when_policy_enabled_but_weak_candidate_only(self):
        result = evaluate_controlled_replacement(
            final30_symbols=["F1", "F2"],
            pulse=_pulse([("C1", 55.0, 8.0, 85.0)]),
            policy=_enabled_policy(),
            regime=_regime(),
        )
        assert result["status"] == "REJECTED"
        assert result["replacement_recommendations"] == []
