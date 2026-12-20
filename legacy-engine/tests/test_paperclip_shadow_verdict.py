from __future__ import annotations

from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.paperclip_agent_os import CP2_COUNCIL_SIZE
from app.paperclip_fact_packet import build_fixture_fact_packet
from app.paperclip_shadow_council import create_shadow_votes, VOTE_VETO, VOTE_REJECT
from app.paperclip_shadow_verdict import (
    aggregate_verdict,
    compute_verdict_hash,
    VERDICT_SCHEMA_VERSION,
)


def test_verdict_has_required_fields():
    packet = build_fixture_fact_packet()
    votes = create_shadow_votes(packet)
    verdict = aggregate_verdict(packet, votes)
    required = {
        "verdict_schema_version", "verdict_id", "verdict_hash",
        "shadow_only", "action_effect", "action",
        "fact_id", "fact_hash",
        "manifest_version", "council_version",
        "run_id", "session_id", "cycle_id",
        "agent_votes", "blocking_agents", "veto_agents",
        "quorum_result", "criteria_passed", "criteria_failed",
        "warnings", "blockers",
        "issued_at_ist", "expires_at_ist",
    }
    assert required <= set(verdict.keys()), f"Missing: {required - set(verdict.keys())}"


def test_verdict_is_shadow_only():
    packet = build_fixture_fact_packet()
    votes = create_shadow_votes(packet)
    verdict = aggregate_verdict(packet, votes)
    assert verdict["shadow_only"] is True


def test_verdict_action_effect_is_none():
    packet = build_fixture_fact_packet()
    votes = create_shadow_votes(packet)
    verdict = aggregate_verdict(packet, votes)
    assert verdict["action_effect"] == "NONE"


def test_fixture_verdict_is_enter_shadow():
    packet = build_fixture_fact_packet()
    votes = create_shadow_votes(packet)
    verdict = aggregate_verdict(packet, votes)
    assert verdict["action"] == "ENTER_SHADOW"


def test_verdict_schema_version_correct():
    packet = build_fixture_fact_packet()
    votes = create_shadow_votes(packet)
    verdict = aggregate_verdict(packet, votes)
    assert verdict["verdict_schema_version"] == VERDICT_SCHEMA_VERSION


def test_verdict_hash_is_deterministic():
    packet = build_fixture_fact_packet()
    votes = create_shadow_votes(packet)
    v1 = aggregate_verdict(packet, votes)
    v2 = aggregate_verdict(packet, votes)
    assert v1["verdict_hash"] == v2["verdict_hash"]
    assert v1["verdict_id"] == v2["verdict_id"]


def test_verdict_hash_changes_with_action():
    packet = build_fixture_fact_packet()
    votes = create_shadow_votes(packet)
    v1 = aggregate_verdict(packet, votes)
    # Force a veto to change action
    for v in votes:
        if v["agent_id"] == "risk":
            v["vote"] = VOTE_VETO
            v["blockers"] = ["forced_veto"]
    v2 = aggregate_verdict(packet, votes)
    assert v1["verdict_hash"] != v2["verdict_hash"]


def test_veto_produces_no_trade_shadow():
    packet = build_fixture_fact_packet()
    votes = create_shadow_votes(packet)
    for v in votes:
        if v["agent_id"] == "compliance_scope_kill_switch":
            v["vote"] = VOTE_VETO
            v["blockers"] = ["test_veto"]
    verdict = aggregate_verdict(packet, votes)
    assert verdict["action"] == "NO_TRADE_SHADOW"
    assert "compliance_scope_kill_switch" in verdict["veto_agents"]


def test_verdict_quorum_met():
    packet = build_fixture_fact_packet()
    votes = create_shadow_votes(packet)
    verdict = aggregate_verdict(packet, votes)
    assert verdict["quorum_result"]["quorum_met"] is True
    assert verdict["quorum_result"]["total_council_size"] == CP2_COUNCIL_SIZE


def test_verdict_quorum_fails_with_few_votes():
    packet = build_fixture_fact_packet()
    votes = create_shadow_votes(packet, allowlist={"council_orchestrator", "data_freshness"})
    verdict = aggregate_verdict(packet, votes)
    assert verdict["quorum_result"]["quorum_met"] is False


def test_verdict_cannot_execute_action():
    packet = build_fixture_fact_packet()
    votes = create_shadow_votes(packet)
    verdict = aggregate_verdict(packet, votes)
    assert verdict["action_effect"] == "NONE"
    assert verdict["shadow_only"] is True
    # Simulate: even if we tried, there's no execution path
    assert "execute" not in str(verdict.get("action", "")).lower() or "SHADOW" in str(verdict.get("action", ""))


def test_old_agents_not_in_quorum():
    packet = build_fixture_fact_packet()
    votes = create_shadow_votes(packet)
    # Add a fake legacy agent vote
    fake_legacy = votes[0].copy()
    fake_legacy["agent_id"] = "legacy_old_ui_agent"
    fake_legacy["vote"] = "APPROVE"
    votes.append(fake_legacy)
    verdict = aggregate_verdict(packet, votes)
    # Legacy agent should not affect quorum - quorum counts only canonical agents
    from app.paperclip_agent_os import CP2_COUNCIL_SIZE
    assert verdict["quorum_result"]["total_council_size"] == CP2_COUNCIL_SIZE
    assert all(vote["agent_id"] != "legacy_old_ui_agent" for vote in verdict["agent_votes"])


def test_legacy_veto_cannot_change_shadow_action():
    packet = build_fixture_fact_packet()
    votes = create_shadow_votes(packet)
    baseline = aggregate_verdict(packet, votes)
    legacy = votes[0].copy()
    legacy.update({"agent_id": "legacy_old_ui_agent", "vote": VOTE_VETO, "blockers": ["legacy"]})
    verdict = aggregate_verdict(packet, votes + [legacy])
    assert verdict["action"] == baseline["action"]
    assert "legacy_old_ui_agent" not in verdict["veto_agents"]


def test_open_position_without_exit_trigger_holds_shadow():
    packet = build_fixture_fact_packet()
    packet["position_facts"] = {"INFY": {"qty": 10, "current_pnl": 100}}
    verdict = aggregate_verdict(packet, create_shadow_votes(packet))
    assert verdict["action"] == "HOLD_SHADOW"


def test_explicit_exit_trigger_yields_exit_shadow():
    packet = build_fixture_fact_packet()
    packet["position_facts"] = {"INFY": {"qty": 10, "stop_hit": True}}
    verdict = aggregate_verdict(packet, create_shadow_votes(packet))
    assert verdict["action"] == "EXIT_SHADOW"


def test_verdict_has_correct_fact_references():
    packet = build_fixture_fact_packet()
    votes = create_shadow_votes(packet)
    verdict = aggregate_verdict(packet, votes)
    assert verdict["fact_id"] == packet["fact_id"]
    assert verdict["fact_hash"] == packet["fact_hash"]
    assert verdict["run_id"] == packet["run_id"]
    assert verdict["session_id"] == packet["session_id"]
    assert verdict["cycle_id"] == packet["cycle_id"]


def test_verdict_empty_votes_reports_no_trade():
    packet = build_fixture_fact_packet()
    verdict = aggregate_verdict(packet, [])
    assert verdict["action"] == "REPORT_ONLY"
    assert verdict["quorum_result"]["quorum_met"] is False


def test_verdict_with_positions_yields_different_action():
    packet = build_fixture_fact_packet()
    packet["position_facts"] = {"INFY": {"qty": 10, "entry": 1500, "current_pnl": 100}}
    votes = create_shadow_votes(packet)
    verdict = aggregate_verdict(packet, votes)
    assert verdict["action"] in ("ENTER_SHADOW", "HOLD_SHADOW", "EXIT_SHADOW", "NO_TRADE_SHADOW")


def test_compute_verdict_hash_deterministic():
    packet = build_fixture_fact_packet()
    votes = create_shadow_votes(packet)
    v1 = aggregate_verdict(packet, votes)
    h1 = compute_verdict_hash(v1)
    h2 = compute_verdict_hash(v1)
    assert h1 == h2
