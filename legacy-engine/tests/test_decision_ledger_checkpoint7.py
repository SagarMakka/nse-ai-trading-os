from app.decision_ledger import enrich_decision_summary


def test_no_trade_with_selected_candidates_has_canonical_decision_evidence():
    summary = {
        "type": "paper_session_cycle",
        "cycle": 7,
        "timestamp": "2026-06-08T09:30:00+00:00",
        "status": "PAPER_SESSION_NO_VALID_SETUP",
        "final_decision": "NO_TRADE",
        "no_trade_reason": "CONFIDENCE_BELOW_THRESHOLD",
        "strategy_status": "NO_TRADE",
        "agent_status": "NO_TRADE",
        "scanner_selected_candidates": ["INFY", "TCS"],
        "scanner_selected_candidates_count": 2,
        "score_components": {
            "symbol": "INFY",
            "direction": "BUY",
            "entry_price": 100,
            "stop_loss": 99,
            "target": 102,
            "confidence": 67,
            "strategy": "TEST_STRATEGY",
        },
        "required_confidence_threshold": 70,
    }

    out = enrich_decision_summary(summary)

    assert out["decision_trace_id"]
    assert out["decision_flow_status"] == "EVIDENCE_COMPLETE"
    assert out["decision_blocker_stage"] == "SCANNER_TO_STRATEGY"
    assert out["no_trade_reason"] == "CONFIDENCE_BELOW_THRESHOLD"
    assert out["symbol"] == "INFY"
    assert out["confidence_score"] == 67
    assert out["required_confidence_threshold"] == 70
    assert out["scanner_selected_candidates_count"] == 2


def test_no_trade_without_reason_is_marked_incomplete():
    out = enrich_decision_summary(
        {
            "cycle": 1,
            "status": "PAPER_SESSION_NO_VALID_SETUP",
            "final_decision": "NO_TRADE",
            "scanner_selected_candidates": ["INFY"],
            "scanner_selected_candidates_count": 1,
        }
    )

    assert out["decision_flow_status"] == "EVIDENCE_INCOMPLETE"
    assert "no_trade_reason" in out["decision_evidence_missing"]
    assert "agent_status" in out["decision_evidence_missing"]
