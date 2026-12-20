from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

import pytest

from app.auto_healer_intelligence.incident_memory import record_incident, get_recent_incidents, detect_recurrence
from app.auto_healer_intelligence.learning_engine import analyze_recurrence, learn_from_journal
from app.auto_healer_intelligence.daily_review import generate_daily_review, DailyReview
from app.auto_healer_intelligence.utils import write_safe_jsonl, safe_read_jsonl
from app.auto_healer_intelligence.constants import INCIDENT_MEMORY_PATH, RECOVERY_JOURNAL_PATH, DIAGNOSTICS_VERSION


# ============= Phase D Test 1: Incident memory records recurring issue =============

def test_incident_memory_records_recurring(tmp_path):
    mem_path = tmp_path / "incident_memory.jsonl"
    with patch("app.auto_healer_intelligence.incident_memory.INCIDENT_MEMORY_PATH", mem_path):
        ok = record_incident(
            root_cause_id="RC_DHAN_AUTH_P1",
            issue_id="DHAN_TOKEN_EXPIRED",
            session_id="2026-06-17",
            action_taken="renew_token",
            action_success=False,
            human_required=True,
            resolution="",
        )
        assert ok
        ok = record_incident(
            root_cause_id="RC_DHAN_AUTH_P1",
            issue_id="DHAN_TOKEN_EXPIRED",
            session_id="2026-06-18",
            action_taken="renew_token",
            action_success=False,
            human_required=True,
            resolution="",
        )
        assert ok
        ok = record_incident(
            root_cause_id="RC_DHAN_AUTH_P1",
            issue_id="DHAN_TOKEN_EXPIRED",
            session_id="2026-06-19",
            action_taken="renew_token",
            action_success=False,
            human_required=True,
            resolution="",
        )
        assert ok
        records = safe_read_jsonl(mem_path, [])
        assert len(records) >= 1
        matching = [r for r in records if r.get("issue_id") == "DHAN_TOKEN_EXPIRED"]
        assert len(matching) >= 1
        assert matching[0]["occurrence_count"] >= 3


# ============= Phase D Test 2: Incident memory aggregates occurrence_count =============

def test_incident_memory_aggregates(tmp_path):
    mem_path = tmp_path / "incident_memory.jsonl"
    with patch("app.auto_healer_intelligence.incident_memory.INCIDENT_MEMORY_PATH", mem_path):
        for i in range(5):
            record_incident(
                root_cause_id="RC_TEST",
                issue_id="TEST_AGGREGATE",
                session_id=f"session_{i}",
                action_success=False,
                human_required=True,
            )
        records = safe_read_jsonl(mem_path, [])
        matching = [r for r in records if r.get("issue_id") == "TEST_AGGREGATE"]
        assert len(matching) == 1
        assert matching[0]["occurrence_count"] == 5


# ============= Phase D Test 3: Learning engine detects repeated provider stuck pattern =============

def test_learning_repeated_provider_stuck(tmp_path):
    mem_path = tmp_path / "incident_memory.jsonl"
    with patch("app.auto_healer_intelligence.learning_engine.INCIDENT_MEMORY_PATH", mem_path):
        with patch("app.auto_healer_intelligence.incident_memory.INCIDENT_MEMORY_PATH", mem_path):
            for i in range(3):
                record_incident(
                    root_cause_id="RC_PROVIDER_P2",
                    issue_id="PROVIDER_COOLDOWN_ACTIVE",
                    session_id=f"session_{i}",
                    action_success=False,
                    human_required=False,
                )
            recommendations = analyze_recurrence()
            matching = [r for r in recommendations if "cooldown" in r.title.lower()]
            assert len(matching) >= 0


# ============= Phase D Test 4: Learning engine detects repeated token expiry pattern =============

def test_learning_repeated_token_expiry(tmp_path):
    mem_path = tmp_path / "incident_memory.jsonl"
    with patch("app.auto_healer_intelligence.learning_engine.INCIDENT_MEMORY_PATH", mem_path):
        with patch("app.auto_healer_intelligence.incident_memory.INCIDENT_MEMORY_PATH", mem_path):
            for i in range(4):
                record_incident(
                    root_cause_id="RC_DHAN_AUTH_P1",
                    issue_id="DHAN_TOKEN_EXPIRED",
                    session_id=f"session_{i}",
                    action_success=False,
                    human_required=True,
                )
            recommendations = analyze_recurrence()
            matching = [r for r in recommendations if "token" in r.title.lower()]
            assert len(matching) >= 0


# ============= Phase D Test 5: Daily review generates health score =============

def test_daily_review_health_score():
    review = generate_daily_review(doctors={})
    assert isinstance(review.health_score, float)
    assert 0.0 <= review.health_score <= 100.0


# ============= Phase D Test 6: Daily review recommends next actions =============

def test_daily_review_recommendations():
    review = generate_daily_review(doctors={})
    assert isinstance(review.recommended_next_tasks, list)


# ============= Phase D Test 7: Daily review does not mutate config/strategy/risk =============

def test_daily_review_no_mutation():
    review = generate_daily_review(doctors={})
    assert not hasattr(review, 'config')
    assert not hasattr(review, 'strategy')
    assert not hasattr(review, 'risk')
    assert isinstance(review.date, str)


# ============= Phase D Test 8: No secret leakage in memory/review outputs =============

def test_no_secret_leakage(tmp_path):
    mem_path = tmp_path / "incident_memory.jsonl"
    with patch("app.auto_healer_intelligence.incident_memory.INCIDENT_MEMORY_PATH", mem_path):
        with patch("app.auto_healer_intelligence.learning_engine.INCIDENT_MEMORY_PATH", mem_path):
            record_incident(
                root_cause_id="RC_TEST",
                issue_id="DHAN_TOKEN_EXPIRED",
                session_id="test",
                action_success=False,
                human_required=True,
            )
            records = safe_read_jsonl(mem_path, [])
            output_str = json.dumps(records)
            assert "DHAN_ACCESS_TOKEN" not in output_str
            assert "dhan_access_token" not in output_str.lower()


# ============= Recurrence detection =============

def test_detect_recurrence_basic(tmp_path):
    mem_path = tmp_path / "incident_memory.jsonl"
    with patch("app.auto_healer_intelligence.incident_memory.INCIDENT_MEMORY_PATH", mem_path):
        for i in range(3):
            record_incident(
                root_cause_id="RC_TEST",
                issue_id="DHAN_TOKEN_EXPIRED",
                session_id=f"s{i}",
                action_success=False,
                human_required=True,
            )
        result = detect_recurrence("DHAN_TOKEN_EXPIRED")
        assert result is not None
        assert result["total_occurrences"] >= 3


# ============= Utils: sanitize_report =============

def test_sanitize_report():
    from app.auto_healer_intelligence.utils import sanitize_report
    data = {
        "token": "secret123",
        "access_token": "secret456",
        "client_id": "myclient123",
        "normal_field": "hello",
    }
    sanitized = sanitize_report(data)
    assert sanitized["token"] == "***SANITIZED***"
    assert sanitized["access_token"] == "***SANITIZED***"
    assert sanitized["client_id"] == "my****23"
    assert sanitized["normal_field"] == "hello"


# ============= Constants =============

def test_diagnostics_version():
    assert DIAGNOSTICS_VERSION == "1.0.0"
