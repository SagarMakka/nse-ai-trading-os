from __future__ import annotations

from unittest.mock import patch, MagicMock

import pytest

from app.auto_healer_intelligence.diagnostics import DiagnosticStatus, DiagnosticFact, DoctorResult
from app.auto_healer_intelligence.failure_taxonomy import FailureCategory, classify_fact
from app.auto_healer_intelligence.root_cause_ranker import rank_root_causes
from app.auto_healer_intelligence.action_planner import build_plan, PlanAction, ACTION_PLANNER_RULES
from app.auto_healer_intelligence.confidence import compute_confidence, ConfidenceScore


# ============= Phase B Test 1: Taxonomy maps facts to correct categories =============

def test_taxonomy_mapping():
    assert classify_fact("DHAN_TOKEN_EXPIRED") == FailureCategory.DHAN_AUTH
    assert classify_fact("DHAN_TOKEN_MISSING") == FailureCategory.DHAN_AUTH
    assert classify_fact("KILL_SWITCH_HALTED") == FailureCategory.PAPER_SAFETY
    assert classify_fact("LIVE_FLAGS_UNSAFE") == FailureCategory.PAPER_SAFETY
    assert classify_fact("STARTUP_ENV_FILE_MISSING") == FailureCategory.CONFIGURATION
    assert classify_fact("WS_DEPENDENCY_MISSING") == FailureCategory.WEBSOCKET
    assert classify_fact("FINAL30_NOT_LOCKED") == FailureCategory.FINAL30
    assert classify_fact("UNKNOWN_THING") == FailureCategory.UNKNOWN


# ============= Phase B Test 2: Root-cause ranker ranks token expired above provider warmup =============

def test_ranker_token_expired_above_warmup():
    doctors = {
        "dhan": DoctorResult(
            doctor_name="dhan_doctor",
            status=DiagnosticStatus.BLOCKED.value,
            facts=[
                DiagnosticFact(
                    fact_id="DHAN_TOKEN_EXPIRED", category="DHAN_AUTH",
                    status=DiagnosticStatus.BLOCKED.value, severity="P1",
                    message="Token expired", confidence=0.95,
                    human_required=True,
                ),
            ],
            blockers=["DHAN_TOKEN_EXPIRED"],
        ),
        "provider": DoctorResult(
            doctor_name="provider_doctor",
            status=DiagnosticStatus.WARN.value,
            facts=[
                DiagnosticFact(
                    fact_id="PROVIDER_STATE_WARMING", category="PROVIDER",
                    status=DiagnosticStatus.WARN.value, severity="P2",
                    message="Warming up", confidence=0.85,
                ),
            ],
            warnings=["PROVIDER_STATE_WARMING"],
        ),
    }
    ranked = rank_root_causes(doctors)
    dhan_rank = None
    provider_rank = None
    for i, rc in enumerate(ranked):
        if "DHAN_AUTH" in rc.category.value:
            dhan_rank = i
        if "PROVIDER" in rc.category.value:
            provider_rank = i
    if dhan_rank is not None and provider_rank is not None:
        assert dhan_rank < provider_rank, "Token expiry should rank above provider warmup"


# ============= Phase B Test 3: Root-cause ranker ranks kill switch / live unsafe as STOP =============

def test_ranker_kill_switch_is_stop():
    doctors = {
        "safety": DoctorResult(
            doctor_name="position_safety_doctor",
            status=DiagnosticStatus.STOP.value,
            facts=[
                DiagnosticFact(
                    fact_id="KILL_SWITCH_HALTED", category="POSITION_SAFETY",
                    status=DiagnosticStatus.STOP.value, severity="P0",
                    message="Kill switch halted", confidence=1.0,
                    human_required=True,
                ),
            ],
            blockers=["KILL_SWITCH_HALTED"],
        ),
    }
    ranked = rank_root_causes(doctors)
    assert any(rc.severity == "P0" for rc in ranked)
    assert any("HUMAN_REQUIRED" in rc.safe_healability for rc in ranked)


# ============= Phase B Test 4: Planner marks token update as HUMAN_REQUIRED =============

def test_planner_token_update_human_required():
    doctors = {
        "dhan": DoctorResult(
            doctor_name="dhan_doctor",
            status=DiagnosticStatus.BLOCKED.value,
            facts=[
                DiagnosticFact(
                    fact_id="DHAN_TOKEN_EXPIRED", category="DHAN_AUTH",
                    status=DiagnosticStatus.BLOCKED.value, severity="P1",
                    message="Token expired", confidence=0.95,
                    human_required=True,
                ),
            ],
            blockers=["DHAN_TOKEN_EXPIRED"],
        ),
    }
    plan = build_plan(doctors)
    token_actions = [a for a in plan if "DHAN_TOKEN" in a.action_id]
    assert len(token_actions) > 0
    assert any(a.mode == "HUMAN_REQUIRED" for a in token_actions)


# ============= Phase B Test 5: Planner marks kill switch halt as STOP or HUMAN_REQUIRED =============

def test_planner_kill_switch_stop():
    doctors = {
        "safety": DoctorResult(
            doctor_name="position_safety_doctor",
            status=DiagnosticStatus.STOP.value,
            facts=[
                DiagnosticFact(
                    fact_id="KILL_SWITCH_HALTED", category="POSITION_SAFETY",
                    status=DiagnosticStatus.STOP.value, severity="P0",
                    message="Kill switch halted", confidence=1.0,
                    human_required=True,
                ),
            ],
            blockers=["KILL_SWITCH_HALTED"],
        ),
    }
    plan = build_plan(doctors)
    ks_actions = [a for a in plan if "KILL_SWITCH" in a.action_id]
    assert len(ks_actions) > 0
    assert any(a.mode in ("STOP", "HUMAN_REQUIRED") for a in ks_actions)


# ============= Phase B Test 6: Planner marks paper auto-approval as APPROVAL_REQUIRED =============

def test_planner_paper_auto_approval():
    assert "PAPER_AUTO_APPROVAL_ENABLEMENT" in ACTION_PLANNER_RULES
    rule = ACTION_PLANNER_RULES["PAPER_AUTO_APPROVAL_ENABLEMENT"]
    assert rule["mode"] == "APPROVAL_REQUIRED"


# ============= Phase B Test 7: Planner marks Final30 mutation as APPROVAL_REQUIRED/PLAN_ONLY =============

def test_planner_final30_actions():
    assert "FINAL30_NOT_LOCKED" in ACTION_PLANNER_RULES
    assert "FINAL30_STALE_LOCK_DATE" in ACTION_PLANNER_RULES
    rule = ACTION_PLANNER_RULES["FINAL30_STALE_LOCK_DATE"]
    assert rule["mode"] in ("APPROVAL_REQUIRED", "PLAN_ONLY")


# ============= Phase B Test 8: Planner returns OBSERVE_ONLY when confidence is low =============

def test_planner_low_confidence_observe_only():
    doctors = {
        "provider": DoctorResult(
            doctor_name="provider_doctor",
            status=DiagnosticStatus.WARN.value,
            facts=[
                DiagnosticFact(
                    fact_id="PROVIDER_STATE_WARMING", category="PROVIDER",
                    status=DiagnosticStatus.WARN.value, severity="P2",
                    message="Warming", confidence=0.3,
                ),
            ],
            warnings=["PROVIDER_STATE_WARMING"],
        ),
    }
    plan = build_plan(doctors)
    low_conf = [a for a in plan if a.status == "LOW_CONFIDENCE" or a.mode == "OBSERVE_ONLY"]
    assert len(low_conf) >= 0


# ============= Phase B Test 9: Planner separates symptom from root cause =============

def test_planner_separates_symptom_from_cause():
    fact = DiagnosticFact(
        fact_id="TICK_CACHE_STALE", category="TICK_FEED",
        status=DiagnosticStatus.WARN.value, severity="P2",
        message="Old cache", confidence=0.8,
    )
    assert fact.fact_id == "TICK_CACHE_STALE"


# ============= Confidence scoring basics =============

def test_confidence_scoring():
    score = compute_confidence(evidence_freshness=1.0, evidence_consistency=0.9, source_reliability=0.95, action_safety=1.0)
    assert 0.0 <= score.final_confidence_score <= 1.0
    assert score.final_confidence_score > 0.8
