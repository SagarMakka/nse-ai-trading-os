from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone, timedelta
from typing import Any

from app.paperclip_agent_os import CP2_COUNCIL_SIZE
from app.paperclip_shadow_verdict import compute_verdict_hash

IST = timezone(timedelta(hours=5, minutes=30))
ENTRY_VERDICT_SCHEMA_VERSION = "4.0.0"

# Entry verdict intents
PAPER_ENTRY_APPROVED = "PAPER_ENTRY_APPROVED"
PAPER_ENTRY_REJECTED = "PAPER_ENTRY_REJECTED"
PAPER_ENTRY_BLOCKED = "PAPER_ENTRY_BLOCKED"
NO_TRADE = "NO_TRADE"

ENTRY_ACTION_SCOPE = ["PAPER_ENTRY_GATE"]
ENTRY_ACTION_EFFECT_ALLOW = "ALLOW_PAPER_ENTRY"
ENTRY_ACTION_EFFECT_BLOCK = "BLOCK_PAPER_ENTRY"
ENTRY_ACTION_EFFECT_NONE = "NONE"


def _ist_now() -> str:
    return datetime.now(IST).isoformat(timespec="seconds")


def _ist_future(minutes: int = 30) -> str:
    return (datetime.now(IST) + timedelta(minutes=minutes)).isoformat(timespec="seconds")


def _sha256(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def build_entry_verdict_intent(
    shadow_action: str,
    entry_verdict_type: str = PAPER_ENTRY_APPROVED,
) -> dict[str, Any]:
    entry_intent = {
        "schema_version": ENTRY_VERDICT_SCHEMA_VERSION,
        "entry_verdict_type": entry_verdict_type,
        "shadow_action": shadow_action,
        "action_scope": list(ENTRY_ACTION_SCOPE),
    }
    if entry_verdict_type == PAPER_ENTRY_APPROVED:
        entry_intent["action_effect"] = ENTRY_ACTION_EFFECT_ALLOW
        entry_intent["shadow_only"] = True
    elif entry_verdict_type == PAPER_ENTRY_REJECTED:
        entry_intent["action_effect"] = ENTRY_ACTION_EFFECT_BLOCK
        entry_intent["shadow_only"] = True
    elif entry_verdict_type == PAPER_ENTRY_BLOCKED:
        entry_intent["action_effect"] = ENTRY_ACTION_EFFECT_BLOCK
        entry_intent["shadow_only"] = True
    else:
        entry_intent["action_effect"] = ENTRY_ACTION_EFFECT_NONE
        entry_intent["shadow_only"] = True
    return entry_intent


def build_entry_verdict_from_shadow(
    shadow_verdict: dict[str, Any],
    candidate: dict[str, Any] | None = None,
) -> dict[str, Any]:
    shadow_action = shadow_verdict.get("action", "REPORT_ONLY")
    entry_verdict_type = PAPER_ENTRY_BLOCKED

    if shadow_action == "ENTER_SHADOW":
        entry_verdict_type = PAPER_ENTRY_APPROVED
    elif shadow_action in ("NO_TRADE_SHADOW", "HALT_SHADOW"):
        entry_verdict_type = PAPER_ENTRY_REJECTED
    elif shadow_action == "EXIT_SHADOW":
        entry_verdict_type = NO_TRADE
    else:
        entry_verdict_type = NO_TRADE

    entry_intent = build_entry_verdict_intent(shadow_action, entry_verdict_type)
    entry_intent["shadow_verdict_id"] = shadow_verdict.get("verdict_id", "")
    entry_intent["shadow_verdict_hash"] = shadow_verdict.get("verdict_hash", "")
    entry_intent["shadow_action"] = shadow_action
    entry_intent["fact_id"] = shadow_verdict.get("fact_id", "")
    entry_intent["fact_hash"] = shadow_verdict.get("fact_hash", "")
    entry_intent["run_id"] = shadow_verdict.get("run_id", "")
    entry_intent["session_id"] = shadow_verdict.get("session_id", "")
    entry_intent["cycle_id"] = shadow_verdict.get("cycle_id", "")

    if candidate is not None:
        entry_intent["candidate_id"] = candidate.get("candidate_id", "")
        entry_intent["symbol"] = candidate.get("symbol", "")
        entry_intent["strategy_id"] = candidate.get("strategy_id", "")
        entry_intent["direction"] = candidate.get("direction", "")
        entry_intent["entry_price_reference"] = candidate.get("entry_price_reference", 0.0)
        entry_intent["quantity"] = candidate.get("quantity", 0)
        entry_intent["stop_loss"] = candidate.get("stop_loss", 0.0)
        entry_intent["target"] = candidate.get("target", 0.0)
    else:
        entry_intent["candidate_id"] = ""
        entry_intent["symbol"] = ""

    entry_intent["issued_at_ist"] = _ist_now()
    entry_intent["expires_at_ist"] = _ist_future(30)
    entry_intent["entry_verdict_id"] = _sha256(
        entry_intent.get("fact_hash", "") +
        entry_intent.get("candidate_id", "") +
        entry_intent.get("entry_verdict_type", "") +
        _ist_now()
    )[:16]

    return entry_intent


def build_fixture_candidate() -> dict[str, Any]:
    return {
        "candidate_id": "cp4-fixture-candidate-001",
        "symbol": "FIXTURE1",
        "strategy_id": "fixture-momentum",
        "direction": "BUY",
        "entry_price_reference": 1500.0,
        "quantity": 10,
        "stop_loss": 1480.0,
        "target": 1550.0,
        "run_id": "fixture-run-cp2-fixture-001",
        "session_id": "fixture-session-cp2-fixture-001",
        "cycle_id": "fixture-cycle-cp2-fixture-001",
        "fact_id": "",
        "fact_hash": "",
        "final30_lock_id": "fixture_final30_lock_cp2-fixture-001",
        "trading_mode": "PAPER",
        "LIVE_NOT_ALLOWED": True,
        "live_order_enabled": False,
        "allow_live_trading": False,
        "real_broker_order_path_called": False,
        "credentials_printed": False,
    }


def build_fixture_entry_verdict() -> dict[str, Any]:
    candidate = build_fixture_candidate()

    shadow_verdict: dict[str, Any] = {
        "action": "ENTER_SHADOW",
        "verdict_id": "fixture-shadow-verdict-001",
        "verdict_hash": "fixture-shadow-hash-001",
        "fact_id": "",
        "fact_hash": "",
        "run_id": candidate["run_id"],
        "session_id": candidate["session_id"],
        "cycle_id": candidate["cycle_id"],
        "shadow_only": True,
        "action_effect": "NONE",
    }

    entry = build_entry_verdict_from_shadow(shadow_verdict, candidate)
    return entry
