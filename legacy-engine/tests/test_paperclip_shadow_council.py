from __future__ import annotations

from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.paperclip_agent_os import (
    CP2_CANONICAL_AGENTS,
    CP2_COUNCIL_SIZE,
    cp2_canonical_agent_ids,
    is_cp2_canonical,
)
from app.paperclip_fact_packet import build_fixture_fact_packet
from app.paperclip_shadow_council import (
    create_shadow_votes,
    filter_legacy_agents,
    compute_votes_hash,
    VOTE_APPROVE,
    VOTE_REJECT,
    VOTE_VETO,
    VOTE_ABSTAIN,
    VOTE_REPORT,
)


def test_council_has_exactly_14_agents():
    assert CP2_COUNCIL_SIZE == 14
    assert len(CP2_CANONICAL_AGENTS) == 14


def test_all_canonical_agent_ids_unique():
    ids = [a["agent_id"] for a in CP2_CANONICAL_AGENTS]
    assert len(ids) == len(set(ids))


def test_all_canonical_agents_have_shadow_only():
    for a in CP2_CANONICAL_AGENTS:
        assert a["shadow_only"] is True


def test_all_canonical_agents_have_action_effect_none():
    for a in CP2_CANONICAL_AGENTS:
        assert a["action_effect"] == "NONE"


def test_all_canonical_agents_have_required_fields():
    required = {"agent_id", "agent_name", "agent_version", "role",
                "canonical", "allowed_phases", "action_effect",
                "shadow_only", "description"}
    for a in CP2_CANONICAL_AGENTS:
        missing = required - set(a.keys())
        assert not missing, f"{a['agent_id']} missing: {missing}"


def test_shadow_votes_have_exactly_14_votes():
    packet = build_fixture_fact_packet()
    votes = create_shadow_votes(packet)
    assert len(votes) == 14


def test_all_votes_have_shadow_only_true():
    packet = build_fixture_fact_packet()
    votes = create_shadow_votes(packet)
    for v in votes:
        assert v["shadow_only"] is True, f"{v['agent_id']} shadow_only not True"


def test_all_votes_have_action_effect_none():
    packet = build_fixture_fact_packet()
    votes = create_shadow_votes(packet)
    for v in votes:
        assert v["action_effect"] == "NONE", f"{v['agent_id']} action_effect not NONE"


def test_all_votes_have_valid_vote_type():
    packet = build_fixture_fact_packet()
    votes = create_shadow_votes(packet)
    valid = {VOTE_APPROVE, VOTE_REJECT, VOTE_VETO, VOTE_ABSTAIN, VOTE_REPORT}
    for v in votes:
        assert v["vote"] in valid, f"{v['agent_id']} invalid vote: {v['vote']}"


def test_all_votes_have_required_fields():
    packet = build_fixture_fact_packet()
    votes = create_shadow_votes(packet)
    required = {"agent_id", "agent_name", "agent_version", "fact_id",
                "fact_hash", "phase", "vote", "confidence", "reason_codes",
                "warnings", "blockers", "action_effect", "shadow_only",
                "created_at_ist"}
    for v in votes:
        missing = required - set(v.keys())
        assert not missing, f"{v['agent_id']} missing: {missing}"


def test_all_votes_have_correct_fact_id_and_hash():
    packet = build_fixture_fact_packet()
    votes = create_shadow_votes(packet)
    for v in votes:
        assert v["fact_id"] == packet["fact_id"]
        assert v["fact_hash"] == packet["fact_hash"]


def test_old_unknown_agents_cannot_vote():
    packet = build_fixture_fact_packet()
    canonical = cp2_canonical_agent_ids()
    votes = create_shadow_votes(packet)
    for v in votes:
        assert v["agent_id"] in canonical, f"Unknown agent voted: {v['agent_id']}"


def test_unknown_agent_allowlist_returns_empty_votes():
    packet = build_fixture_fact_packet()
    votes = create_shadow_votes(packet, allowlist=set())
    assert len(votes) == 0


def test_filter_legacy_agents_removes_unknown():
    packet = build_fixture_fact_packet()
    votes = create_shadow_votes(packet)
    # add a fake legacy vote
    fake = votes[0].copy()
    fake["agent_id"] = "legacy_old_agent_42"
    fake["agent_name"] = "Legacy Agent"
    votes.append(fake)
    filtered = filter_legacy_agents(votes)
    assert len(filtered) == 14
    assert all(v["agent_id"] in cp2_canonical_agent_ids() for v in filtered)


def test_filter_legacy_agents_deduplicates_canonical_roles():
    packet = build_fixture_fact_packet()
    votes = create_shadow_votes(packet)
    votes.append(votes[0].copy())
    filtered = filter_legacy_agents(votes)
    assert len(filtered) == 14
    assert len({vote["agent_id"] for vote in filtered}) == 14


def test_votes_hash_is_deterministic():
    packet = build_fixture_fact_packet()
    v1 = create_shadow_votes(packet)
    v2 = create_shadow_votes(packet)
    assert compute_votes_hash(v1) == compute_votes_hash(v2)


def test_votes_hash_changes_with_vote():
    packet = build_fixture_fact_packet()
    v1 = create_shadow_votes(packet)
    v2 = create_shadow_votes(packet)
    if v2:
        v2[0]["vote"] = VOTE_REJECT
    assert compute_votes_hash(v1) != compute_votes_hash(v2)


def test_data_freshness_approves_in_fixture():
    packet = build_fixture_fact_packet()
    votes = create_shadow_votes(packet)
    freshness = next(v for v in votes if v["agent_id"] == "data_freshness")
    assert freshness["vote"] in (VOTE_APPROVE,)


def test_compliance_approves_in_fixture():
    packet = build_fixture_fact_packet()
    votes = create_shadow_votes(packet)
    compliance = next(v for v in votes if v["agent_id"] == "compliance_scope_kill_switch")
    assert compliance["vote"] in (VOTE_APPROVE,)


def test_data_freshness_vetoes_stale_timestamp():
    packet = build_fixture_fact_packet()
    packet["issued_at_ist"] = "2000-01-01T00:00:00+05:30"
    votes = create_shadow_votes(packet)
    freshness = next(v for v in votes if v["agent_id"] == "data_freshness")
    assert freshness["vote"] == VOTE_VETO


def test_council_orchestrator_abstains():
    packet = build_fixture_fact_packet()
    votes = create_shadow_votes(packet)
    orch = next(v for v in votes if v["agent_id"] == "council_orchestrator")
    assert orch["vote"] == VOTE_ABSTAIN


def test_journal_reporting_reports():
    packet = build_fixture_fact_packet()
    votes = create_shadow_votes(packet)
    journal = next(v for v in votes if v["agent_id"] == "journal_reporting")
    assert journal["vote"] == VOTE_REPORT


def test_learning_research_reports():
    packet = build_fixture_fact_packet()
    votes = create_shadow_votes(packet)
    learn = next(v for v in votes if v["agent_id"] == "learning_research")
    assert learn["vote"] == VOTE_REPORT


def test_liquidity_approves_with_good_facts():
    packet = build_fixture_fact_packet()
    votes = create_shadow_votes(packet)
    liquidity = next(v for v in votes if v["agent_id"] == "liquidity")
    assert liquidity["vote"] == VOTE_APPROVE


def test_liquidity_rejects_low_avg_trade_value():
    packet = build_fixture_fact_packet()
    packet["symbol_facts"]["FIXTURE1"]["avg_trade_value"] = 50000
    votes = create_shadow_votes(packet)
    liquidity = next(v for v in votes if v["agent_id"] == "liquidity")
    assert liquidity["vote"] == VOTE_REJECT


def test_risk_approves_with_good_limits():
    packet = build_fixture_fact_packet()
    votes = create_shadow_votes(packet)
    risk = next(v for v in votes if v["agent_id"] == "risk")
    assert risk["vote"] == VOTE_APPROVE


def test_risk_vetoes_max_loss():
    packet = build_fixture_fact_packet()
    packet["risk_limit_facts"]["current_drawdown"] = 100000
    packet["risk_limit_facts"]["max_daily_loss"] = 50000
    votes = create_shadow_votes(packet)
    risk = next(v for v in votes if v["agent_id"] == "risk")
    assert risk["vote"] == VOTE_VETO


def test_capital_approves_with_good_limits():
    packet = build_fixture_fact_packet()
    votes = create_shadow_votes(packet)
    capital = next(v for v in votes if v["agent_id"] == "capital")
    assert capital["vote"] == VOTE_APPROVE


def test_capital_rejects_exhausted():
    packet = build_fixture_fact_packet()
    packet["risk_limit_facts"]["current_used_margin"] = 200000
    packet["risk_limit_facts"]["max_position_size"] = 100000
    votes = create_shadow_votes(packet)
    capital = next(v for v in votes if v["agent_id"] == "capital")
    assert capital["vote"] == VOTE_REJECT


def test_old_legacy_agents_not_in_canonical_set():
    canonical = cp2_canonical_agent_ids()
    legacy_names = [
        "legacy_agent_1", "old_ceo", "recovered_agent_42",
        "paperclip_ui_agent", "cm_historical",
    ]
    for name in legacy_names:
        assert not is_cp2_canonical(name), f"Legacy agent {name} found in canonical set"
