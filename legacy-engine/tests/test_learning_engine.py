from types import SimpleNamespace

from app import storage
import app.learning_engine as le
import app.api_server as api


def _cfg(**kwargs):
    base = dict(
        trading_mode="PAPER",
        allow_live_trading=False,
        dhan_live_order_enabled=False,
        dhan_exchange_segment="NSE_EQ",
        dhan_product_type="INTRADAY",
    )
    base.update(kwargs)
    return SimpleNamespace(**base)


def _tmp_data(monkeypatch, tmp_path):
    monkeypatch.setattr(storage, "DATA", tmp_path)
    storage.ensure()


def test_learning_eod_run_and_endpoints(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    _tmp_data(monkeypatch, tmp_path)
    monkeypatch.setattr(le, "load_config", lambda: _cfg())

    le.write_json(
        "trade_journal.json",
        [
            {
                "trading_date": "2026-05-25",
                "session_id": "WR-1",
                "strategy": "DEMO_MOMENTUM",
                "symbol": "RELIANCE",
                "direction": "LONG",
                "candidate_id": "C1",
                "order_id": "P1",
                "entry_price": 100,
                "exit_price": 110,
                "quantity": 10,
                "pnl": 100.0,
                "planned_rr": 2.0,
            }
        ],
    )
    le.write_json(
        "agent_bridge_candidates.json",
        [
            {
                "candidate_id": "C2",
                "session_id": "WR-1",
                "strategy": "REVERSAL_TEST",
                "symbol": "INFY",
                "direction": "SHORT",
                "entry_price": 1500,
                "stop_loss": 1510,
                "target": 1480,
                "status": "REJECTED",
                "decision_reason": "risk veto",
            }
        ],
    )
    le.write_json(
        "war_room_votes.json",
        [
            {"agent_name": "Risk Sovereign Agent", "vote_type": "risk_veto", "confidence": 0.9},
            {"agent_name": "CTO", "vote_type": "approve", "confidence": 0.8},
        ],
    )

    out = le.eod_run()
    assert out["status"] == "OK"
    assert out["run"]["orders_placed"] == 0

    status = le.learning_status()
    assert status["paper_only"] is True
    assert status["live_trading_disabled"] is True

    strat = le.strategy_scorecard()
    assert len(strat["strategies"]) >= 1

    reg = le.regime_scorecard()
    assert "regimes" in reg

    agent = le.agent_scorecard()
    assert len(agent["agents"]) >= 1

    rej = le.rejected_candidate_review()
    assert rej["hindsight_only"] is True

    rec = le.recommendations()
    assert rec["sample_size_warning"] in {"LOW_CONFIDENCE", "CONSERVATIVE_ONLY", "NO_AGGRESSIVE_CHANGES", "NONE"}


def test_apply_recommendations_refuses_when_live_or_low_sample(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    _tmp_data(monkeypatch, tmp_path)

    monkeypatch.setattr(le, "load_config", lambda: _cfg(trading_mode="LIVE"))
    blocked = le.apply_paper_recommendations()
    assert blocked["status"] == "NO_TRADE"

    monkeypatch.setattr(le, "load_config", lambda: _cfg())
    le.write_json("learning_recommendations.json", {"sample_size": 2, "weights": []})
    insufficient = le.apply_paper_recommendations()
    assert insufficient["status"] == "INSUFFICIENT_DATA"


def test_api_learning_routes_and_eod_summary_learning_fields(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    _tmp_data(monkeypatch, tmp_path)
    monkeypatch.setattr(le, "load_config", lambda: _cfg())
    monkeypatch.setattr(api, "load_config", lambda: _cfg())

    le.write_json("trade_journal.json", [])
    le.eod_run()

    assert "learning_enabled" in api.paperclip_learning_status()
    assert "strategies" in api.paperclip_learning_strategy_scorecard()
    assert "regimes" in api.paperclip_learning_regime_scorecard()
    assert "agents" in api.paperclip_learning_agent_scorecard()
    assert "rows" in api.paperclip_learning_rejected_candidate_review()
    assert "final_recommendation" in api.paperclip_learning_recommendations()

    eod = api.paperclip_war_room_eod_summary()
    assert "learning_run_available" in eod
    assert "learning_recommendation_summary" in eod
    assert "next_session_strategy_bias" in eod


def test_cycle_review_normalizes_string_selected_candidates(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    _tmp_data(monkeypatch, tmp_path)
    le._write_jsonl(
        "paper_session_cycles.jsonl",
        [
            {
                "type": "paper_session_cycle",
                "cycle": 1,
                "timestamp": "2026-06-04T03:30:00+00:00",
                "scanner_selected_candidates": ["KAYA", {"symbol": "AURUM"}, None],
                "scanner_best_rejected_candidates": ["CONFIPET"],
                "final_decision": "NO_TRADE",
                "no_trade_reason": "DUPLICATE_OPEN_SYMBOL",
                "score_components": {"symbol": "KAYA", "score_gap": 2.0},
            }
        ],
    )

    reviews, rejected, missed = le.review_cycles("2026-06-04")
    assert reviews[0]["selected_candidates"] == ["KAYA", "AURUM"]
    assert reviews[0]["top_5_skipped_symbols"][0]["symbol"] == "KAYA"
    assert reviews[0]["rejected_candidates"] == [{"symbol": "CONFIPET", "candidate_normalization_applied": True}]
    assert rejected[0]["symbol"] == "KAYA"
    assert missed["rows"][0]["duplicate_open_symbol_caused_missed_diversification"] is True


def test_profit_but_invalid_and_overfitting_warning(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    _tmp_data(monkeypatch, tmp_path)
    monkeypatch.setattr(le, "load_config", lambda: _cfg())

    # Single symbol/day/strategy with unsafe-yet-profitable trade should trigger invalid-profit tagging and warnings.
    le.write_json(
        "trade_journal.json",
        [
            {
                "trading_date": "2026-05-25",
                "session_id": "WR-OVERFIT",
                "strategy": "DEMO_MOMENTUM",
                "symbol": "RELIANCE",
                "direction": "LONG",
                "candidate_id": "C-OF-1",
                "order_id": "P-OF-1",
                "entry_price": 100.0,
                "exit_price": 160.0,
                "quantity": 10,
                "pnl": 600.0,
                "planned_rr": 2.0,
                "paper_only_safety_status": "FAIL",
            }
        ],
    )
    le.write_json("agent_bridge_candidates.json", [])
    le.write_json("war_room_votes.json", [])

    out = le.eod_run()
    assert out["status"] == "OK"

    records = le.read_json("learning_records.json", [])
    assert records[0]["final_decision"] == "PROFIT_BUT_INVALID"

    rec = le.recommendations()
    assert "SMALL_SAMPLE_WARNING" in rec["overfitting_warnings"]
    assert "ONE_STOCK_BIAS_WARNING" in rec["overfitting_warnings"]
    assert rec["final_recommendation"] == "REVIEW_REQUIRED"


def test_manorama_pattern_recommendations_broadcast_and_strategy_lab(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    _tmp_data(monkeypatch, tmp_path)
    monkeypatch.setattr(le, "load_config", lambda: _cfg())

    positions = [
        {
            "order_id": "P1",
            "created_at": "2026-06-03T04:47:13+00:00",
            "opened_at": "2026-06-03T04:47:13+00:00",
            "mode": "PAPER",
            "symbol": "MANORAMA",
            "direction": "BUY",
            "entry_price": 1452.3,
            "stop_loss": 1445.04,
            "target": 1466.82,
            "quantity": 68,
            "strategy": "INTRADAY_MOMENTUM_CONTINUATION",
            "status": "CLOSED",
            "position_id": "P1",
            "exit_price": 1444.1,
            "exit_reason": "STOP_LOSS",
            "pnl": -557.6,
            "closed_at": "2026-06-03T05:38:14+00:00",
        },
        {
            "order_id": "P2",
            "created_at": "2026-06-03T06:28:54+00:00",
            "opened_at": "2026-06-03T06:28:54+00:00",
            "mode": "PAPER",
            "symbol": "MANORAMA",
            "direction": "BUY",
            "entry_price": 1450.0,
            "stop_loss": 1442.75,
            "target": 1464.5,
            "quantity": 68,
            "strategy": "INTRADAY_MOMENTUM_CONTINUATION",
            "status": "CLOSED",
            "position_id": "P2",
            "exit_price": 1442.4,
            "exit_reason": "STOP_LOSS",
            "pnl": -516.8,
            "closed_at": "2026-06-03T06:45:24+00:00",
        },
        {
            "order_id": "P3",
            "created_at": "2026-06-03T06:46:44+00:00",
            "opened_at": "2026-06-03T06:46:44+00:00",
            "mode": "PAPER",
            "symbol": "MANORAMA",
            "direction": "BUY",
            "entry_price": 1442.4,
            "stop_loss": 1435.19,
            "target": 1456.82,
            "quantity": 69,
            "strategy": "INTRADAY_MOMENTUM_CONTINUATION",
            "status": "CLOSED",
            "position_id": "P3",
            "exit_price": 1457.4,
            "exit_reason": "TARGET",
            "pnl": 1035.0,
            "closed_at": "2026-06-03T08:38:01+00:00",
        },
    ]
    le.write_json("positions.json", positions)
    le.write_json("orders.json", positions)
    (tmp_path / "paper_session_cycles.jsonl").write_text(
        "\n".join(
            [
                '{"type":"paper_session_cycle","cycle":1,"timestamp":"2026-06-03T04:47:00+00:00","final_decision":"POSITION_OPEN","paper_order_id":"P1","confidence_score":77,"required_confidence_threshold":70,"score_components":{"symbol":"MANORAMA","strategy":"INTRADAY_MOMENTUM_CONTINUATION","direction":"BUY","planned_rr":2.0,"final_strategy_score":57.42,"primary_failed_condition":"WEAK_SCORE"}}',
                '{"type":"paper_session_cycle","cycle":2,"timestamp":"2026-06-03T06:28:00+00:00","final_decision":"POSITION_OPEN","paper_order_id":"P2","confidence_score":77,"required_confidence_threshold":70,"score_components":{"symbol":"MANORAMA","strategy":"INTRADAY_MOMENTUM_CONTINUATION","direction":"BUY","planned_rr":2.0,"final_strategy_score":57.42,"primary_failed_condition":"WEAK_SCORE"}}',
                '{"type":"paper_session_cycle","cycle":3,"timestamp":"2026-06-03T06:46:00+00:00","final_decision":"POSITION_OPEN","paper_order_id":"P3","confidence_score":77,"required_confidence_threshold":70,"score_components":{"symbol":"MANORAMA","strategy":"INTRADAY_MOMENTUM_CONTINUATION","direction":"BUY","planned_rr":2.0,"final_strategy_score":57.42,"primary_failed_condition":"WEAK_SCORE"}}',
                '{"type":"paper_session_cycle","cycle":4,"timestamp":"2026-06-03T07:00:00+00:00","final_decision":"NO_TRADE","no_trade_reason":"Duplicate symbol position blocked","scanner_selected_candidates":["MANORAMA","INFY"],"best_rejected_candidate_symbol":"MANORAMA"}',
            ]
        )
        + "\n"
    )

    out = le.eod_run("2026-06-03")
    assert out["status"] == "OK"
    assert out["run"]["closed_trades_ingested"] == 3
    patterns = {p["pattern"]: p for p in out["patterns"]}
    assert patterns["TWO_STOP_LOSSES_THEN_TARGET_RECOVERY"]["same_symbol_trade_count"] == 3
    assert patterns["TWO_STOP_LOSSES_THEN_TARGET_RECOVERY"]["same_symbol_strategy_trade_count"] == 3
    assert patterns["TWO_STOP_LOSSES_THEN_TARGET_RECOVERY"]["stop_loss_count"] == 2
    assert patterns["TWO_STOP_LOSSES_THEN_TARGET_RECOVERY"]["target_count"] == 1
    assert patterns["TWO_STOP_LOSSES_THEN_TARGET_RECOVERY"]["net_pnl"] == -39.4
    assert patterns["TWO_STOP_LOSSES_THEN_TARGET_RECOVERY"]["diagnosis"] == "repeated_reentry_and_timing_risk"

    rec = le.recommendations()
    assert any(r["type"] == "SAME_SYMBOL_SAME_STRATEGY_COOLDOWN" for r in rec["recommendations"])
    assert any(r["type"] == "SAME_SYMBOL_SAME_STRATEGY_LOCKOUT_WATCHLIST" for r in rec["manual_review_required"])
    assert rec["applied_changes"] == []
    assert rec["rejected_due_to_insufficient_data"]

    broadcast = le.read_json("agent_learning_broadcast.json", {})
    recipients = {i["recipient_agent"] for i in broadcast["items"]}
    assert {"strategy", "risk", "scanner", "execution", "war_room", "operator"} <= recipients
    for item in broadcast["items"]:
        assert item["evidence"]
        assert item["expiry"]
        assert item["safety_level"] == "PAPER_ONLY_NO_BROKER"

    hypotheses = le.read_json("strategy_hypotheses.json", {})["hypotheses"]
    names = {h["name"] for h in hypotheses}
    assert "PULLBACK_CONFIRMED_MOMENTUM" in names
    assert "STOP_SWEEP_REVERSAL_RECOVERY" in names
    registry = le.read_json("strategy_registry.json", {})["strategies"]
    assert all(r["enabled_for_paper"] is False for r in registry)
    assert all(r["approval_required"] is True for r in registry)

    report = le.format_report(le.report("2026-06-03"))
    assert "PAPER LEARNING REPORT" in report
    assert "TWO_STOP_LOSSES_THEN_TARGET_RECOVERY" in report
    assert "LIVE_NOT_ALLOWED: true" in report
