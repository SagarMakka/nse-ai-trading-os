from __future__ import annotations

from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.paperclip_entry_verdict import (
    build_entry_verdict_intent,
    build_entry_verdict_from_shadow,
    build_fixture_candidate,
    build_fixture_entry_verdict,
    PAPER_ENTRY_APPROVED,
    PAPER_ENTRY_REJECTED,
    PAPER_ENTRY_BLOCKED,
    NO_TRADE,
    ENTRY_ACTION_SCOPE,
    ENTRY_ACTION_EFFECT_ALLOW,
    ENTRY_ACTION_EFFECT_BLOCK,
    ENTRY_ACTION_EFFECT_NONE,
    ENTRY_VERDICT_SCHEMA_VERSION,
)


def test_build_entry_verdict_intent_approved():
    intent = build_entry_verdict_intent("ENTER_SHADOW", PAPER_ENTRY_APPROVED)
    assert intent["action_scope"] == ENTRY_ACTION_SCOPE
    assert intent["action_effect"] == ENTRY_ACTION_EFFECT_ALLOW
    assert intent["entry_verdict_type"] == PAPER_ENTRY_APPROVED
    assert intent["shadow_action"] == "ENTER_SHADOW"


def test_build_entry_verdict_intent_rejected():
    intent = build_entry_verdict_intent("NO_TRADE_SHADOW", PAPER_ENTRY_REJECTED)
    assert intent["action_effect"] == ENTRY_ACTION_EFFECT_BLOCK
    assert intent["entry_verdict_type"] == PAPER_ENTRY_REJECTED


def test_build_entry_verdict_intent_blocked():
    intent = build_entry_verdict_intent("HALT_SHADOW", PAPER_ENTRY_BLOCKED)
    assert intent["action_effect"] == ENTRY_ACTION_EFFECT_BLOCK
    assert intent["entry_verdict_type"] == PAPER_ENTRY_BLOCKED


def test_build_entry_verdict_intent_no_trade():
    intent = build_entry_verdict_intent("REPORT_ONLY", NO_TRADE)
    assert intent["action_effect"] == ENTRY_ACTION_EFFECT_NONE
    assert intent["entry_verdict_type"] == NO_TRADE


def test_build_entry_verdict_from_shadow_approved():
    shadow = {"action": "ENTER_SHADOW", "verdict_id": "v1", "verdict_hash": "vh1",
              "fact_id": "f1", "fact_hash": "fh1",
              "run_id": "r1", "session_id": "s1", "cycle_id": "c1"}
    candidate = build_fixture_candidate()
    entry = build_entry_verdict_from_shadow(shadow, candidate)
    assert entry["entry_verdict_type"] == PAPER_ENTRY_APPROVED
    assert entry["candidate_id"] == candidate["candidate_id"]
    assert entry["symbol"] == candidate["symbol"]


def test_build_entry_verdict_from_shadow_rejected():
    shadow = {"action": "NO_TRADE_SHADOW", "verdict_id": "v1", "verdict_hash": "vh1",
              "fact_id": "f1", "fact_hash": "fh1",
              "run_id": "r1", "session_id": "s1", "cycle_id": "c1"}
    entry = build_entry_verdict_from_shadow(shadow)
    assert entry["entry_verdict_type"] == PAPER_ENTRY_REJECTED


def test_build_entry_verdict_from_shadow_blocked():
    shadow = {"action": "HALT_SHADOW", "verdict_id": "v1", "verdict_hash": "vh1",
              "fact_id": "f1", "fact_hash": "fh1",
              "run_id": "r1", "session_id": "s1", "cycle_id": "c1"}
    entry = build_entry_verdict_from_shadow(shadow)
    assert entry["entry_verdict_type"] == PAPER_ENTRY_REJECTED


def test_build_entry_verdict_from_shadow_no_trade():
    shadow = {"action": "REPORT_ONLY", "verdict_id": "v1", "verdict_hash": "vh1",
              "fact_id": "f1", "fact_hash": "fh1",
              "run_id": "r1", "session_id": "s1", "cycle_id": "c1"}
    entry = build_entry_verdict_from_shadow(shadow)
    assert entry["entry_verdict_type"] == NO_TRADE


def test_build_entry_verdict_from_shadow_without_candidate():
    shadow = {"action": "ENTER_SHADOW", "verdict_id": "v1", "verdict_hash": "vh1",
              "fact_id": "f1", "fact_hash": "fh1",
              "run_id": "r1", "session_id": "s1", "cycle_id": "c1"}
    entry = build_entry_verdict_from_shadow(shadow)
    assert entry["candidate_id"] == ""
    assert entry["symbol"] == ""


def test_fixture_candidate_has_required_fields():
    c = build_fixture_candidate()
    assert c["candidate_id"]
    assert c["symbol"]
    assert c["strategy_id"]
    assert c["direction"]
    assert c["entry_price_reference"] > 0
    assert c["quantity"] > 0


def test_fixture_entry_verdict_approved():
    entry = build_fixture_entry_verdict()
    assert entry["entry_verdict_id"]
    assert entry["entry_verdict_type"] == PAPER_ENTRY_APPROVED
    assert entry["action_scope"] == ENTRY_ACTION_SCOPE


def test_entry_verdict_has_schema_version():
    intent = build_entry_verdict_intent("ENTER_SHADOW", PAPER_ENTRY_APPROVED)
    assert intent["schema_version"] == ENTRY_VERDICT_SCHEMA_VERSION


def test_entry_verdict_shadow_only_true():
    intent = build_entry_verdict_intent("ENTER_SHADOW", PAPER_ENTRY_APPROVED)
    assert intent["shadow_only"] is True


def test_entry_verdict_has_timestamps():
    entry = build_fixture_entry_verdict()
    assert "issued_at_ist" in entry
    assert "expires_at_ist" in entry
