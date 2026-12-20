from datetime import datetime, timezone
import math
import json

import app.api_server as api


class _Obj:
    def __init__(self):
        self.action = "CANDIDATE_PENDING_APPROVAL"
        self.created_at = datetime(2026, 5, 26, tzinfo=timezone.utc)


def test_strategy_intelligence_evaluate_http_200_json_safe(monkeypatch):
    monkeypatch.setattr(
        api,
        "strategy_intelligence_evaluate",
        lambda _payload: {
            "final_strategy_decision": "CANDIDATE_FOUND",
            "selected_symbol": "HDFCBANK",
            "candidate": _Obj(),
            "score": float("nan"),
            "created_at": datetime(2026, 5, 26, tzinfo=timezone.utc),
        },
    )
    resp = api.paperclip_strategy_intelligence_eval(None)
    assert resp.status_code == 200
    body = json.loads(resp.body.decode("utf-8"))
    assert body["final_strategy_decision"] == "CANDIDATE_FOUND"
    assert body["candidate"]["action"] == "CANDIDATE_PENDING_APPROVAL"
    assert body["score"] is None
    assert isinstance(body["created_at"], str)


def test_war_room_cycle_run_http_200_candidate_pending(monkeypatch):
    monkeypatch.setattr(
        api,
        "cycle_run",
        lambda: {
            "final_decision": "NO_TRADE",
            "no_trade_reason": "WAITING_AGENT_DECISION_BRIDGE",
            "action": "CANDIDATE_PENDING_APPROVAL",
            "generated_at": datetime(2026, 5, 26, tzinfo=timezone.utc),
            "values": {1, 2, 3},
            "bad_number": math.inf,
        },
    )
    resp = api.paperclip_war_room_cycle_run()
    assert resp.status_code == 200
    body = json.loads(resp.body.decode("utf-8"))
    assert body["action"] == "CANDIDATE_PENDING_APPROVAL"
    assert body["bad_number"] is None
    assert sorted(body["values"]) == [1, 2, 3]
    assert isinstance(body["generated_at"], str)


def test_runtime_fingerprint_contains_auto_approval_routes():
    out = api.paperclip_runtime_fingerprint()
    assert out["paper_auto_approval_routes_present"] is True
    assert out["route_count"] > 0
