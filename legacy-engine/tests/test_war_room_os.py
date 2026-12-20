from types import SimpleNamespace

from app import storage
from app.war_room_os import (
    agent_registry,
    hierarchy,
    skill_matrix,
    governance_policy,
    normalize_agent_decision,
    agent_decision_board,
    session_start,
    cycle_run,
    decision_board,
    agent_vote,
    final_decision,
    emergency_halt,
    resume_paper_only,
    supervisor_start,
    supervisor_stop,
    supervisor_status,
    eod_summary,
    paper_auto_approval_status,
    paper_auto_approval_start,
    paper_auto_approval_stop,
)


def _cfg(**overrides):
    base = dict(
        trading_mode="PAPER",
        allow_live_trading=False,
        dhan_live_order_enabled=False,
        dhan_exchange_segment="NSE_EQ",
        dhan_product_type="INTRADAY",
        max_trades_per_day=3,
        max_open_positions=1,
        max_daily_loss=1500.0,
        min_confidence=70,
        min_rr=1.2,
        paper_auto_approval_max_trades_per_day=3,
        paper_auto_approval_max_open_positions=1,
        paper_auto_approval_min_confidence=70,
        paper_auto_approval_min_rr=1.2,
        paper_auto_approval_allowed_strategies=[],
        paper_auto_approval_allowed_symbols=[],
    )
    base.update(overrides)
    return SimpleNamespace(**base)


def _tmp_data(monkeypatch, tmp_path):
    monkeypatch.setattr(storage, "DATA", tmp_path)
    monkeypatch.setattr(
        "app.runtime_lifecycle_coordinator.start_paper_session",
        lambda **_kwargs: {
            "status": "PAPER_SESSION_START_REQUESTED",
            "requested": True,
            "launched": False,
            "test_fixture": True,
        },
    )
    monkeypatch.setattr(
        "app.runtime_lifecycle_coordinator.stop_paper_session",
        lambda **_kwargs: {
            "status": "PAPER_SESSION_STOP_REQUESTED",
            "test_fixture": True,
        },
    )
    storage.ensure()


def test_registry_hard_safety_flags(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    reg = agent_registry()["agents"]
    assert len(reg) > 0
    assert all(item["can_execute_order"] is False for item in reg)
    assert all(item["can_modify_env"] is False for item in reg)
    assert all(item["can_enable_live"] is False for item in reg)


def test_hierarchy_has_single_cto_root(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    tree = hierarchy()
    assert tree["root"] == "Chief Trading Officer"
    assert tree["levels"][0]["agents"] == ["Chief Trading Officer"]
    assert tree["reporting_chain"]["Risk Sovereign Agent"] == "Chief Trading Officer"


def test_skill_matrix_and_governance_policy_are_paper_safe(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import app.war_room_os as wr

    monkeypatch.setattr(wr, "load_config", lambda: _cfg())
    matrix = skill_matrix()
    assert matrix["count"] > 0
    by_name = {row["agent_name"]: row for row in matrix["skill_matrix"]}
    assert "risk_veto" in by_name["Risk Sovereign Agent"]["skills"]
    assert by_name["Risk Sovereign Agent"]["authority_rank"] >= by_name["Strategy Arbiter Agent"]["authority_rank"]
    assert by_name["Strategy Arbiter Agent"]["output_schema"]["decision"].startswith("APPROVE")
    assert by_name["CMO"]["can_vote"] is False
    assert by_name["CMO"]["allowed_in_trade_workflow"] is False
    assert all(row["can_execute_order"] is False for row in matrix["skill_matrix"])
    policy = governance_policy()
    assert policy["live_not_allowed"] is True
    assert policy["trading_action_allowed"] is False
    assert "single_agent_cannot_create_and_approve" in policy["required_candidate_controls"]


def test_agent_decision_contract_normalizes_ambiguous_output(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    decision = normalize_agent_decision({"agent_name": "Risk Sovereign Agent", "role": "risk", "decision": "maybe"})
    assert set(
        [
            "agent_id",
            "agent_name",
            "role",
            "timestamp_ist",
            "input_freshness_seconds",
            "decision",
            "confidence",
            "reason",
            "blockers",
            "veto",
            "requires_escalation",
            "escalation_target",
            "allowed_next_action",
            "trading_action_allowed",
            "live_action_allowed",
            "paper_only_guard",
        ]
    ).issubset(decision)
    assert decision["decision"] == "BLOCKED"
    assert decision["trading_action_allowed"] is False


def test_session_start_blocks_when_market_closed(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import app.war_room_os as wr

    monkeypatch.setattr(wr, "load_config", lambda: _cfg())
    monkeypatch.setattr(wr, "market_status", lambda: {"market_open": False, "session": "CLOSED"})

    out = session_start()
    assert out["session_start_status"] == "BLOCKED"
    assert out["final_decision"] == "NO_TRADE"


def test_cycle_run_scope_violation(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import app.war_room_os as wr

    monkeypatch.setattr(wr, "load_config", lambda: _cfg(dhan_exchange_segment="BSE_EQ"))
    monkeypatch.setattr(wr, "market_status", lambda: {"market_open": True, "session": "OPEN"})
    wr.session_start()

    out = cycle_run()
    assert out["final_decision"] == "NO_TRADE"
    assert out["no_trade_reason"] == "SCOPE_VIOLATION_NO_TRADE"


def test_emergency_halt_then_resume_paper_only(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import app.war_room_os as wr

    monkeypatch.setattr(wr, "load_config", lambda: _cfg())
    monkeypatch.setattr(wr, "market_status", lambda: {"market_open": True, "session": "OPEN"})
    wr.session_start()

    halted = emergency_halt("test")
    assert halted["ok"] is True

    resumed = resume_paper_only()
    assert resumed["ok"] is True


def test_supervisor_start_stop_and_status(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import app.war_room_os as wr

    monkeypatch.setattr(wr, "load_config", lambda: _cfg())
    monkeypatch.setattr(wr, "market_status", lambda: {"market_open": True, "session": "OPEN"})
    started = supervisor_start()
    assert started["ok"] is True
    assert supervisor_status()["running"] is True
    stopped = supervisor_stop("test-stop")
    assert stopped["ok"] is True
    assert supervisor_status()["running"] is False


def test_supervisor_start_blocked_when_not_paper(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import app.war_room_os as wr

    monkeypatch.setattr(wr, "load_config", lambda: _cfg(trading_mode="LIVE"))
    monkeypatch.setattr(wr, "market_status", lambda: {"market_open": True, "session": "OPEN"})
    out = supervisor_start()
    assert out["blocked"] is True
    assert out["reason"].startswith("NO_TRADE")


def test_eod_summary_fields(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    storage.write_json("trade_journal.json", [{"pnl": 100}, {"pnl": -50}])
    out = eod_summary()
    assert "gross_pnl" in out
    assert "estimated_charges" in out
    assert "estimated_slippage" in out
    assert "net_pnl" in out
    assert out["live_not_allowed"] is True


def test_registry_covers_all_paperclip_agents(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import app.war_room_os as wr

    monkeypatch.setattr(
        wr,
        "_paperclip_agents",
        lambda: [
            {"id": "1", "name": "Chief Trading Officer", "role": "ceo", "status": "idle"},
            {"id": "2", "name": "CTO", "role": "cto", "status": "running"},
            {"id": "3", "name": "CMO", "role": "cmo", "status": "idle"},
        ],
    )
    reg = agent_registry()
    assert reg["count"] == 3
    classes = {a["agent_name"]: a["activation_type"] for a in reg["agents"]}
    assert classes["Chief Trading Officer"] == "DAILY_CORE"
    assert classes["CMO"] == "DISABLED_FOR_TRADING"


def test_agent_vote_support_role_blocked(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    out = agent_vote(
        {
            "agent_name": "Alert Agent",
            "agent_role": "monitoring",
            "vote_type": "approve",
            "verdict": "YES",
            "reason": "n/a",
            "confidence": 0.9,
            "timestamp": "2026-05-25T00:00:00Z",
            "session_id": "S1",
            "phase": "APPROVAL_REVIEW",
        }
    )
    assert out["status"] == "NO_TRADE"
    assert out["blocking_rule"] == "SUPPORT_OR_DISABLED_CANNOT_APPROVE_VETO_CREATE"


def test_agent_vote_role_must_match_vote_type(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    out = agent_vote(
        {
            "agent_name": "Strategy Arbiter Agent",
            "agent_role": "strategy-arbiter",
            "vote_type": "risk_veto",
            "verdict": "NO",
            "reason": "not risk",
            "confidence": 0.9,
            "timestamp": "2026-05-25T00:00:00Z",
            "session_id": "S1",
            "phase": "RISK_REVIEW",
        }
    )
    assert out["status"] == "NO_TRADE"
    assert out["blocking_rule"] == "AGENT_GOVERNANCE_PERMISSION_DENIED"


def test_final_decision_ownership_audit_and_strict_approver(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    bad = final_decision(
        {
            "session_id": "S1",
            "candidate_id": "C1",
            "decision": "APPROVE",
            "candidate_created_by": "CTO",
            "candidate_approved_by": "Support Agent",
            "creator_role": "cto",
            "approver_role": "monitoring",
        }
    )
    assert bad["status"] == "NO_TRADE"
    ok = final_decision(
        {
            "session_id": "S1",
            "candidate_id": "C1",
            "decision": "APPROVE",
            "candidate_created_by": "CTO",
            "candidate_approved_by": "Risk Sovereign Agent",
            "creator_role": "cto",
            "approver_role": "risk",
        }
    )
    assert ok["status"] == "OK"
    assert ok["audit"]["single_agent_controlled"] is False
    same_agent = final_decision(
        {
            "session_id": "S1",
            "candidate_id": "C2",
            "decision": "APPROVE",
            "candidate_created_by": "CTO",
            "candidate_approved_by": "CTO",
            "creator_role": "cto",
            "approver_role": "cto",
        }
    )
    assert same_agent["status"] == "NO_TRADE"
    assert same_agent["blocking_rule"] == "SINGLE_AGENT_CANNOT_CREATE_AND_APPROVE"


def test_agent_decision_board_blocks_veto_missing_stale_and_closed_market(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    storage.write_json(
        "war_room_votes.json",
        [
            {
                "agent_name": "Risk Sovereign Agent",
                "agent_role": "risk",
                "vote_type": "risk_veto",
                "decision": "VETO",
                "reason": "drawdown",
                "confidence": 90,
                "input_freshness_seconds": 0,
            },
            {
                "agent_name": "Strategy Arbiter Agent",
                "agent_role": "strategy-arbiter",
                "decision": "APPROVE",
                "symbol": "RELIANCE",
                "direction": "BUY",
                "strategy": "A",
                "input_freshness_seconds": 999,
            },
        ],
    )
    board = agent_decision_board({"calendar_status": "EXCHANGE_HOLIDAY", "provider_status": "MARKET_CLOSED"})
    assert board["final_agent_consensus"] == "NO_TRADE"
    assert "AGENT_VETO_PRESENT" in board["blockers"]
    assert "MISSING_REQUIRED_AGENT_DECISION" not in board["blockers"]
    assert "NO_CURRENT_CANDIDATE" in board["blockers"]
    assert "STALE_AGENT_DECISION" in board["blockers"]
    assert "EXCHANGE_HOLIDAY" in board["blockers"]


def test_cto_cannot_override_risk_veto_in_decision_board(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    storage.write_json(
        "war_room_votes.json",
        [
            {"agent_name": "Chief Trading Officer", "agent_role": "cto", "decision": "APPROVE", "confidence": 95, "input_freshness_seconds": 0},
            {"agent_name": "Risk Sovereign Agent", "agent_role": "risk", "decision": "VETO", "confidence": 95, "input_freshness_seconds": 0},
            {"agent_name": "Strategy Arbiter Agent", "agent_role": "strategy-arbiter", "decision": "APPROVE", "confidence": 95, "input_freshness_seconds": 0},
            {"agent_name": "Capital Allocation Agent", "agent_role": "capital", "decision": "APPROVE", "confidence": 95, "input_freshness_seconds": 0},
            {"agent_name": "Compliance & Kill Switch Agent", "agent_role": "compliance", "decision": "APPROVE", "confidence": 95, "input_freshness_seconds": 0},
        ],
    )
    storage.write_json("war_room_paper_auto_approval.json", {"enabled": True})
    board = agent_decision_board({"calendar_status": "MARKET_OPEN", "provider_status": "OK"})
    assert board["final_agent_consensus"] == "NO_TRADE"
    assert "AGENT_VETO_PRESENT" in board["blockers"]
    assert board["trading_action_allowed"] is False


def test_cycle_idempotency_duplicate(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import app.war_room_os as wr

    class _U:
        hex = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"

    monkeypatch.setattr(wr, "uuid4", lambda: _U())
    monkeypatch.setattr(wr, "load_config", lambda: _cfg())
    monkeypatch.setattr(wr, "market_status", lambda: {"market_open": True, "session": "OPEN"})
    wr.session_start()
    _ = cycle_run()
    second = cycle_run()
    assert second["blocking_rule"] == "IDEMPOTENT_DUPLICATE"


def test_old_day_stale_rejected(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import app.war_room_os as wr

    monkeypatch.setattr(wr, "load_config", lambda: _cfg())
    monkeypatch.setattr(wr, "market_status", lambda: {"market_open": True, "session": "OPEN"})
    st = wr.session_start()
    st["trading_date"] = "2000-01-01"
    storage.write_json("war_room_session.json", st)
    out = cycle_run()
    assert out["blocking_rule"] == "STALE_DAY_REJECTED"
    assert out["stale_data_status"] == "STALE"


def test_no_trade_board_uses_dynamic_universe_counts(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import app.war_room_os as wr

    monkeypatch.setattr(wr, "load_config", lambda: _cfg())
    monkeypatch.setattr(
        wr,
        "market_context",
        lambda _cfg: {
            "universe": {
                "source": "NSE_EQ_DYNAMIC",
                "degraded_universe_mode": False,
                "total_symbols_loaded": 30,
                "stale_data_status": "FRESH",
                "symbols": [f"S{i}" for i in range(30)],
            },
            "freshness": {
                "fresh_symbols_count": 15,
                "stale_symbols_count": 0,
                "missing_ltp_count": 15,
                "missing_candle_count": 30,
                "eligible_symbols_count": 15,
                "ltp_only_symbols_count": 0,
                "candle_ready_symbols_count": 0,
                "rejected_count": 15,
                "rejection_reasons": {"missing_ltp": 15},
                "data_freshness_reason": "PARTIAL_LTP_UNIVERSE",
            },
        },
    )
    prices = {f"S{i}": 100.0 + i for i in range(15)}
    storage.write_json("market_snapshots.json", [{"timestamp": "2026-05-26T00:00:00Z", "prices": prices}])
    out = wr._no_trade(
        {"session_id": "S1", "trading_date": "2026-05-26", "phase": "DISCOVERY_SCAN"},
        {"session": "OPEN"},
        "NO_TRADE",
        "CTO",
        "TEST_RULE",
        cycle_id="C1",
    )
    assert out["universe_source"] == "NSE_EQ_DYNAMIC"
    assert out["total_symbols_loaded"] == 30
    assert out["total_symbols_eligible"] == 15


def test_risk_compliance_scope_veto_precedence(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import app.war_room_os as wr

    monkeypatch.setattr(wr, "load_config", lambda: _cfg())
    monkeypatch.setattr(wr, "market_status", lambda: {"market_open": True, "session": "OPEN"})
    st = wr.session_start()
    common = {
        "verdict": "NO",
        "reason": "veto",
        "confidence": 1.0,
        "timestamp": "2026-05-25T00:00:00Z",
        "session_id": st["session_id"],
        "phase": "RISK_REVIEW",
    }

    agent_vote({"agent_name": "Risk Sovereign Agent", "agent_role": "risk", "vote_type": "risk_veto", **common})
    out1 = cycle_run()
    assert out1["blocking_rule"] == "RISK_VETO_PRECEDENCE"

    storage.write_json("war_room_votes.json", [])
    agent_vote({"agent_name": "Compliance & Kill Switch Agent", "agent_role": "compliance", "vote_type": "compliance_veto", **common})
    out2 = cycle_run()
    assert out2["blocking_rule"] == "COMPLIANCE_VETO_PRECEDENCE"

    storage.write_json("war_room_votes.json", [])
    agent_vote({"agent_name": "Instrument Scope Guard Agent", "agent_role": "scope-guard", "vote_type": "scope_veto", **common})
    out3 = cycle_run()
    assert out3["blocking_rule"] == "SCOPE_VETO_PRECEDENCE"


def test_decision_board_has_strong_fields(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import app.war_room_os as wr

    monkeypatch.setattr(wr, "load_config", lambda: _cfg())
    monkeypatch.setattr(wr, "market_status", lambda: {"market_open": False, "session": "CLOSED"})
    wr.session_start()
    out = cycle_run()
    board = decision_board()
    fields = [
        "reject_due_to",
        "blocking_agent",
        "blocking_rule",
        "no_trade_reason",
        "risk_status",
        "compliance_status",
        "scope_status",
        "stale_data_status",
        "DEGRADED_UNIVERSE_MODE",
        "universe_source",
        "total_symbols_loaded",
        "total_symbols_scanned",
        "total_symbols_eligible",
        "rejected_count",
        "rejection_reasons",
        "top_candidates",
    ]
    for f in fields:
        assert f in out
        assert f in board


def test_decision_board_hydrates_open_position(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import app.war_room_os as wr

    monkeypatch.setattr(wr, "load_config", lambda: _cfg())
    monkeypatch.setattr(wr, "market_status", lambda: {"market_open": True, "session": "OPEN"})
    storage.write_json("positions.json", [{"order_id": "PAPER-1", "symbol": "INFY", "direction": "SELL", "entry_price": 100.0, "stop_loss": 101.0, "target": 98.0, "quantity": 1, "pnl": 1.5, "status": "OPEN"}])
    storage.write_json("orders.json", [{"order_id": "PAPER-1", "symbol": "INFY", "status": "FILLED"}])
    storage.write_json("agent_bridge_candidates.json", [{"candidate_id": "C1", "strategy": "RANGE_BREAKOUT", "symbol": "INFY", "direction": "SELL", "status": "EXECUTED", "timestamp": "2026-05-26T00:00:00+00:00"}])

    board = decision_board()
    assert board["active_position"] is True
    assert board["final_decision"] == "POSITION_OPEN"
    assert board["linked_order_id"] == "PAPER-1"
    assert board["no_trade_reason"] is None


def test_paper_auto_approval_start_stop(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import app.war_room_os as wr

    monkeypatch.setattr(wr, "load_config", lambda: _cfg())
    start = paper_auto_approval_start()
    assert start["blocked"] is True
    assert paper_auto_approval_status()["enabled"] is False
    stop = paper_auto_approval_stop()
    assert stop["ok"] is True
    assert paper_auto_approval_status()["enabled"] is False


def test_pending_candidate_board_consistency(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import app.war_room_os as wr
    monkeypatch.setattr(wr, "load_config", lambda: _cfg())
    monkeypatch.setattr(wr, "market_status", lambda: {"market_open": True, "session": "OPEN"})
    storage.write_json("orders.json", [{"order_id": "OLD-1", "symbol": "INFY", "status": "CLOSED"}])
    storage.write_json(
        "agent_bridge_candidates.json",
        [{"candidate_id": "C-PEND", "symbol": "RELIANCE", "direction": "BUY", "strategy": "DEMO_MOMENTUM", "status": "PENDING", "timestamp": "2026-05-26T01:00:00+00:00"}],
    )
    board = decision_board()
    assert board["final_decision"] == "CANDIDATE_PENDING_APPROVAL"
    assert board["no_trade_reason"] is None
    assert board["blocking_rule"] == "APPROVAL_PENDING"
    assert board["candidate_id"] == "C-PEND"
    assert board["linked_order_id"] is None


def test_closed_order_not_linked_to_new_pending_candidate(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import app.war_room_os as wr
    monkeypatch.setattr(wr, "load_config", lambda: _cfg())
    monkeypatch.setattr(wr, "market_status", lambda: {"market_open": True, "session": "OPEN"})
    storage.write_json("orders.json", [{"order_id": "OLD-CLOSED", "symbol": "INFY", "status": "FILLED"}])
    storage.write_json("positions.json", [{"order_id": "OLD-CLOSED", "symbol": "INFY", "status": "CLOSED", "exit_reason": "STOP_LOSS"}])
    storage.write_json(
        "agent_bridge_candidates.json",
        [{"candidate_id": "C-NEW", "symbol": "RELIANCE", "direction": "BUY", "strategy": "DEMO_MOMENTUM", "status": "PENDING", "timestamp": "2026-05-26T01:00:00+00:00"}],
    )
    board = decision_board()
    assert board["candidate_id"] == "C-NEW"
    assert board["linked_order_id"] is None
    assert board["active_position"] is False
    assert board["current_open_position"] is None
    assert board["latest_order"]["order_id"] == "OLD-CLOSED"


def test_cycle_run_returns_contract_fields(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import app.war_room_os as wr
    monkeypatch.setattr(wr, "load_config", lambda: _cfg())
    monkeypatch.setattr(wr, "market_status", lambda: {"market_open": True, "session": "OPEN"})
    monkeypatch.setattr(
        wr,
        "strategy_intelligence_evaluate",
        lambda _payload: {
            "final_strategy_decision": "PROCEED",
            "selected_strategy": "DEMO_MOMENTUM",
            "selected_symbol": "RELIANCE",
            "selected_direction": "BUY",
            "strategy_score": 80.0,
            "selection_report": {"strategies_considered": [{"symbol": "RELIANCE", "final_strategy_score": 80.0}], "strategies_rejected": [], "universe_source": "NSE_EQ_DYNAMIC"},
            "universe": {"source": "NSE_EQ_DYNAMIC", "degraded_universe_mode": False, "total_symbols_loaded": 2},
        },
    )
    wr.session_start()
    out = cycle_run()
    for key in [
        "cycle_id",
        "session_id",
        "trading_date",
        "market_status",
        "universe_source",
        "total_symbols_loaded",
        "total_symbols_scanned",
        "fresh_symbols_count",
        "eligible_symbols_count",
        "missing_ltp_count",
        "missing_candle_count",
        "rejected_count",
        "rejection_reasons",
        "selected_strategy",
        "selected_symbol",
        "selected_direction",
        "candidate_id",
        "linked_order_id",
        "final_decision",
        "risk_status",
        "compliance_status",
        "scope_status",
        "active_position",
        "latest_order",
        "last_update_timestamp",
    ]:
        assert key in out
