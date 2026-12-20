from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import uuid4

from app.storage import read_json, write_json, append_json
from app.paper_broker import place_order as paper_order
from app.market_session import market_status
from app.risk_engine import daily_state, max_trades_per_day_for_mode, paper_trades_today
from app.daily_state_compat import daily_loss_breached
from app.paperclip_agent_bridge_gate import (
    PaperclipBridgeGateConfig,
    check_bridge_gate,
)

CANDIDATES_FILE = "agent_bridge_candidates.json"
AUDIT_FILE = "agent_bridge_audit.json"
ALLOWED_SEGMENT = "NSE_EQ"
ALLOWED_PRODUCT = "INTRADAY"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _to_iso(ts: datetime) -> str:
    return ts.isoformat()


def _from_iso(text: str | None) -> datetime | None:
    if not text:
        return None
    try:
        return datetime.fromisoformat(text)
    except Exception:
        return None


def _log(event: str, payload: dict) -> None:
    append_json(AUDIT_FILE, {"time": _to_iso(_now()), "event": event, "payload": payload})


def _load_candidates() -> list:
    data = read_json(CANDIDATES_FILE, [])
    return data if isinstance(data, list) else []


def _save_candidates(candidates: list) -> None:
    write_json(CANDIDATES_FILE, candidates)


def _durable_paper_order_for_candidate(candidate_id: str) -> dict | None:
    orders = read_json("orders.json", None)
    positions = read_json("positions.json", None)
    journal = read_json("paper_transaction_journal.json", None)
    if (
        not isinstance(orders, list)
        or not isinstance(positions, list)
        or not isinstance(journal, dict)
        or str(journal.get("status") or "").upper() != "COMMITTED"
        or str(journal.get("candidate_id") or "") != str(candidate_id or "")
    ):
        return None
    matches = [
        row
        for row in orders
        if isinstance(row, dict)
        and str(row.get("candidate_id") or "") == str(candidate_id or "")
        and str(row.get("mode") or "PAPER").upper() == "PAPER"
        and not bool(row.get("real_broker_order_path_called"))
        and not bool(row.get("credentials_printed"))
        and str(row.get("order_id") or "")
    ]
    if len(matches) != 1:
        return None

    order = matches[0]
    order_id = str(order.get("order_id") or "")
    transaction_id = str(order.get("transaction_id") or "")
    position_matches = [
        row
        for row in positions
        if isinstance(row, dict)
        and str(row.get("position_id") or row.get("order_id") or "") == order_id
        and str(row.get("candidate_id") or "") == str(candidate_id or "")
        and str(row.get("mode") or "").upper() == "PAPER"
        and str(row.get("status") or "").upper()
        in {"OPEN", "EXIT_PENDING", "CLOSED", "EXITED"}
        and not bool(row.get("real_broker_order_path_called"))
        and not bool(row.get("credentials_printed"))
    ]
    if len(position_matches) != 1 or not transaction_id:
        return None
    position = position_matches[0]
    if any(
        (
            str(record.get("transaction_id") or "") != transaction_id
            or str(record.get("symbol") or "").upper()
            != str(order.get("symbol") or "").upper()
            or str(record.get("direction") or "").upper()
            != str(order.get("direction") or "").upper()
        )
        for record in (order, position)
    ):
        return None
    if (
        str(journal.get("transaction_id") or "") != transaction_id
        or str(journal.get("order_id") or "") != order_id
        or str(journal.get("position_id") or "") != str(position.get("position_id") or "")
        or str(journal.get("symbol") or "").upper()
        != str(order.get("symbol") or "").upper()
        or str(journal.get("direction") or "").upper()
        != str(order.get("direction") or "").upper()
        or bool(journal.get("real_broker_order_path_called"))
        or bool(journal.get("credentials_printed"))
    ):
        return None
    return order


def _dry_run_bridge_context_log(context: dict | None) -> None:
    if context is None:
        return
    if (
        context.get("status") != "AUDIT_ATTACHED_DRY_RUN_CONTEXT_ONLY"
        or context.get("mode") != "AUDIT_ONLY"
        or context.get("audit_only") is not True
        or context.get("allowed_to_continue") is not True
    ):
        return
    try:
        _log("AGENT_BRIDGE_CP15_DRY_RUN_CONTEXT", {
            "context_id": context.get("context_id", ""),
            "status": context.get("status", ""),
            "mode": context.get("mode", ""),
            "audit_only": True,
            "allowed_to_continue": True,
            "cp14_envelope_id": context.get("cp14_envelope_id", ""),
            "symbol": context.get("symbol", ""),
            "side": context.get("side", ""),
        })
    except OSError:
        return


def _gate_result_payload(gate_result) -> dict:
    return {
        "gate_mode": gate_result.gate_mode,
        "gate_status": gate_result.gate_status,
        "allowed": gate_result.allowed,
        "blockers": list(gate_result.blockers),
        "reason_codes": list(gate_result.reason_codes),
        "warnings": list(gate_result.warnings),
        "verdict_id": gate_result.verdict_id,
        "candidate_id": gate_result.candidate_id,
        "symbol": gate_result.symbol,
        "nonce_consumed": gate_result.nonce_consumed,
        "runtime_authority_enabled": False,
    }


def _expire_pending(candidates: list) -> bool:
    changed = False
    now = _now()
    for item in candidates:
        if item.get("status") != "PENDING":
            continue
        expiry = _from_iso(item.get("expiry_time"))
        if expiry and now > expiry:
            item["status"] = "EXPIRED"
            item["rejection_reason"] = "Pending candidate expired"
            changed = True
            _log("AGENT_BRIDGE_EXPIRED", {"candidate_id": item.get("candidate_id")})
    return changed


def _signature(candidate: dict) -> str:
    return "|".join(
        [
            str(candidate.get("symbol", "")),
            str(candidate.get("direction", "")),
            str(candidate.get("entry_price", "")),
            str(candidate.get("strategy", "")),
        ]
    )


def _pending_expiry_seconds(cfg=None) -> int:
    raw = getattr(cfg, "agent_bridge_pending_expiry_seconds", 60)
    try:
        value = int(raw)
    except Exception:
        value = 60
    return max(1, value)


def list_candidates() -> list:
    candidates = _load_candidates()
    if _expire_pending(candidates):
        _save_candidates(candidates)
    return candidates


def latest_candidate() -> dict | None:
    candidates = list_candidates()
    if not candidates:
        return None
    return sorted(candidates, key=lambda x: x.get("timestamp", ""))[-1]


def status_snapshot() -> dict:
    candidates = list_candidates()
    by_status = {}
    for item in candidates:
        status = item.get("status", "UNKNOWN")
        by_status[status] = by_status.get(status, 0) + 1
    return {
        "policy_default": "REJECT_UNLESS_APPROVED",
        "allowed_exchange_segment": ALLOWED_SEGMENT,
        "allowed_product_type": ALLOWED_PRODUCT,
        "pending_expiry_seconds": _pending_expiry_seconds(),
        "total_candidates": len(candidates),
        "counts": by_status,
        "latest_candidate_id": (latest_candidate() or {}).get("candidate_id"),
    }


def create_candidate(signal_candidate: dict, risk: dict, cfg, metadata: dict | None = None) -> dict:
    candidates = list_candidates()
    sig = _signature(signal_candidate)
    for existing in candidates:
        if existing.get("signature") == sig and existing.get("status") in {"PENDING", "APPROVED"}:
            _log(
                "AGENT_BRIDGE_DUPLICATE_BLOCKED",
                {"candidate_id": existing.get("candidate_id"), "signature": sig},
            )
            return {"blocked": True, "reason": "Duplicate candidate blocked", "existing_candidate_id": existing.get("candidate_id")}

    now = _now()
    metadata = metadata or {}
    record = {
        "candidate_id": f"CAND-{uuid4().hex[:12].upper()}",
        "timestamp": _to_iso(now),
        "symbol": signal_candidate.get("symbol"),
        "exchange_segment": str(getattr(cfg, "dhan_exchange_segment", "")).upper(),
        "product_type": str(getattr(cfg, "dhan_product_type", "")).upper(),
        "direction": signal_candidate.get("direction"),
        "strategy": signal_candidate.get("strategy", "UNKNOWN"),
        "strategy_grade": metadata.get("strategy_grade") or ("DEMO_ONLY" if signal_candidate.get("strategy") == "DEMO_MOMENTUM" else "STANDARD"),
        "origin": metadata.get("origin", "ENGINE"),
        "approval_required": bool(metadata.get("approval_required", True)),
        "entry_price": signal_candidate.get("entry_price"),
        "stop_loss": signal_candidate.get("stop_loss"),
        "target": signal_candidate.get("target"),
        "quantity": risk.get("quantity"),
        "risk_per_share": risk.get("risk_per_share"),
        "planned_rr": signal_candidate.get("rr", 0),
        "confidence": signal_candidate.get("confidence"),
        "change_pct": signal_candidate.get("change_pct"),
        "risk_summary": risk.get("reason"),
        "status": "PENDING",
        "approval_agent": None,
        "approval_reason": None,
        "rejection_reason": "Default reject-unless-approved policy",
        "expiry_time": _to_iso(now + timedelta(seconds=_pending_expiry_seconds(cfg))),
        "linked_order_id": None,
        "signature": sig,
    }
    candidates.append(record)
    _save_candidates(candidates)
    _log("AGENT_BRIDGE_CANDIDATE_CREATED", {"candidate_id": record["candidate_id"], "symbol": record.get("symbol")})
    return record


def create_synthetic_candidate(payload: dict, cfg) -> dict:
    if str(getattr(cfg, "trading_mode", "")).upper() != "PAPER":
        return {"blocked": True, "reason": "NO_TRADE: synthetic candidate creation allowed only in PAPER mode"}
    if bool(getattr(cfg, "allow_live_trading", False)) or bool(getattr(cfg, "dhan_live_order_enabled", False)):
        return {"blocked": True, "reason": "NO_TRADE: live flags must remain false"}

    exchange_segment = str(payload.get("exchange_segment", "")).upper()
    if exchange_segment != ALLOWED_SEGMENT:
        return {"blocked": True, "reason": "SCOPE_VIOLATION_NO_TRADE: exchange segment must be NSE_EQ"}

    product_type = str(payload.get("product_type", "")).upper()
    if product_type != ALLOWED_PRODUCT:
        return {"blocked": True, "reason": "SCOPE_VIOLATION_NO_TRADE: product type must be INTRADAY"}

    market = market_status()
    origin = str(payload.get("origin", "SYNTHETIC")).upper()
    strategy_grade = str(payload.get("strategy_grade", "TEST_ONLY")).upper()
    approval_required = bool(payload.get("approval_required", True))

    if origin == "PAPERCLIP_AGENT" or strategy_grade == "AGENT_PAPER_TEST":
        if not approval_required:
            return {"blocked": True, "reason": "NO_TRADE: approval_required must be true for agent-origin candidates"}
        if not market.get("market_open"):
            return {"blocked": True, "reason": "NO_TRADE: market is closed for agent-origin candidate creation"}
        if str(payload.get("symbol", "")).upper() not in [str(s).upper() for s in getattr(cfg, "symbols", [])]:
            return {"blocked": True, "reason": "NO_TRADE: symbol not in allowed universe"}
        if float(payload.get("planned_rr", 0) or 0) < float(getattr(cfg, "min_rr", 0)):
            return {"blocked": True, "reason": "NO_TRADE: reward:risk below configured minimum"}
        if int(payload.get("confidence", 0) or 0) < int(getattr(cfg, "min_confidence", 0)):
            return {"blocked": True, "reason": "NO_TRADE: signal confidence below threshold"}
        if abs(float(payload.get("change_pct", 0) or 0)) < 0.04:
            return {"blocked": True, "reason": "NO_TRADE: signal momentum too weak"}
        if any(p.get("status") == "OPEN" and str(p.get("symbol", "")).upper() == str(payload.get("symbol", "")).upper() for p in read_json("positions.json", [])):
            return {"blocked": True, "reason": "NO_TRADE: duplicate open position risk"}
        state = daily_state()
        paper_mode = str(getattr(cfg, "trading_mode", "")).upper() == "PAPER"
        trades_today = paper_trades_today(state) if paper_mode else int(state.get("trades", 0) or 0)
        if trades_today >= max_trades_per_day_for_mode(cfg):
            reason = "NO_TRADE: max paper trades/day breached" if paper_mode else "NO_TRADE: max trades/day breached"
            return {"blocked": True, "reason": reason}
        _breached, _diag = daily_loss_breached(state, getattr(cfg, "max_daily_loss", 0))
        if _breached:
            return {"blocked": True, "reason": "NO_TRADE: daily risk limit breached"}

    signal_candidate = {
        "symbol": payload.get("symbol"),
        "direction": payload.get("direction"),
        "strategy": payload.get("strategy"),
        "entry_price": payload.get("entry_price"),
        "stop_loss": payload.get("stop_loss"),
        "target": payload.get("target"),
        "rr": payload.get("planned_rr"),
        "confidence": payload.get("confidence"),
        "change_pct": payload.get("change_pct"),
    }
    risk = {
        "approved": True,
        "reason": payload.get("risk_summary"),
        "quantity": payload.get("quantity"),
        "risk_per_share": None,
    }
    created = create_candidate(
        signal_candidate,
        risk,
        cfg,
        metadata={
            "origin": origin,
            "strategy_grade": strategy_grade,
            "approval_required": approval_required,
        },
    )
    if created.get("blocked"):
        return created
    created["exchange_segment"] = exchange_segment
    created["product_type"] = product_type
    candidates = list_candidates()
    for idx, item in enumerate(candidates):
        if item.get("candidate_id") == created.get("candidate_id"):
            candidates[idx] = created
            break
    _save_candidates(candidates)
    _log("AGENT_BRIDGE_SYNTHETIC_CREATED", {"candidate_id": created.get("candidate_id"), "symbol": created.get("symbol")})
    return created


def reject_candidate(candidate_id: str, approval_agent: str, reason: str) -> dict:
    candidates = list_candidates()
    for item in candidates:
        if item.get("candidate_id") != candidate_id:
            continue
        if item.get("status") in {"EXECUTED", "EXPIRED", "REJECTED"}:
            return {"ok": False, "blocked": True, "reason": f"Cannot reject in {item.get('status')} state", "candidate": item}
        item["status"] = "REJECTED"
        item["approval_agent"] = approval_agent
        item["rejection_reason"] = reason or "Rejected by agent"
        _save_candidates(candidates)
        _log("AGENT_BRIDGE_REJECTED", {"candidate_id": candidate_id, "agent": approval_agent, "reason": item["rejection_reason"]})
        return {"ok": True, "candidate": item}
    return {"ok": False, "blocked": True, "reason": "Candidate not found"}


def approve_candidate_and_execute(
    candidate_id: str, approval_agent: str, reason: str, cfg, market: dict, risk_validator,
    gate_config: PaperclipBridgeGateConfig | None = None,
    dry_run_bridge_context: dict | None = None,
) -> dict:
    candidates = list_candidates()
    for item in candidates:
        if item.get("candidate_id") != candidate_id:
            continue

        if item.get("status") != "PENDING":
            return {"ok": False, "blocked": True, "reason": f"Candidate not pending: {item.get('status')}", "candidate": item}

        expiry = _from_iso(item.get("expiry_time"))
        if not expiry or _now() > expiry:
            item["status"] = "EXPIRED"
            _save_candidates(candidates)
            _log("AGENT_BRIDGE_APPROVE_BLOCKED_EXPIRED", {"candidate_id": candidate_id})
            return {"ok": False, "blocked": True, "reason": "Candidate expired", "candidate": item}

        if str(cfg.trading_mode).upper() != "PAPER":
            return {"ok": False, "blocked": True, "reason": "Execution allowed only in PAPER mode", "candidate": item}

        if bool(cfg.allow_live_trading) or bool(cfg.dhan_live_order_enabled):
            return {"ok": False, "blocked": True, "reason": "Live flags must be false for bridge execution", "candidate": item}

        if str(item.get("exchange_segment", "")).upper() != ALLOWED_SEGMENT:
            return {"ok": False, "blocked": True, "reason": "SCOPE_VIOLATION_NO_TRADE: exchange segment must be NSE_EQ", "candidate": item}

        if str(item.get("product_type", "")).upper() != ALLOWED_PRODUCT:
            return {"ok": False, "blocked": True, "reason": "SCOPE_VIOLATION_NO_TRADE: product type must be INTRADAY", "candidate": item}

        candidate_for_risk = {
            "candidate_id": item.get("candidate_id"),
            "symbol": item.get("symbol"),
            "direction": item.get("direction"),
            "strategy": item.get("strategy"),
            "entry_price": item.get("entry_price"),
            "stop_loss": item.get("stop_loss"),
            "target": item.get("target"),
            "confidence": item.get("confidence"),
            "rr": item.get("planned_rr"),
            "change_pct": item.get("change_pct"),
        }
        rerisk = risk_validator(candidate_for_risk, market, cfg)
        if not rerisk.get("approved"):
            item["status"] = "REJECTED"
            item["approval_agent"] = approval_agent
            item["rejection_reason"] = f"Rejected on re-risk: {rerisk.get('reason')}"
            _save_candidates(candidates)
            _log("AGENT_BRIDGE_RERISK_REJECTED", {"candidate_id": candidate_id, "reason": rerisk.get("reason")})
            return {"ok": False, "blocked": True, "reason": item["rejection_reason"], "candidate": item, "risk": rerisk}

        item["status"] = "APPROVED"
        item["approval_agent"] = approval_agent
        item["approval_reason"] = reason or "Approved by agent"

        gate_result = None
        _dry_run_bridge_context_log(dry_run_bridge_context)

        if gate_config is not None and gate_config.is_active():
            gate_result = check_bridge_gate(
                item,
                gate_config,
                execution_quantity=rerisk.get("quantity"),
                runtime_safety={
                    "trading_mode": str(cfg.trading_mode).upper(),
                    "LIVE_NOT_ALLOWED": getattr(cfg, "LIVE_NOT_ALLOWED", True),
                    "live_order_enabled": getattr(cfg, "live_order_enabled", cfg.dhan_live_order_enabled),
                    "allow_live_trading": bool(cfg.allow_live_trading),
                    "real_broker_order_path_called": getattr(cfg, "real_broker_order_path_called", False),
                    "credentials_printed": getattr(cfg, "credentials_printed", False),
                },
            )
            if not gate_result.should_continue:
                item["status"] = "REJECTED"
                item["rejection_reason"] = (
                    f"Paperclip entry gate blocked: "
                    f"{'; '.join(gate_result.blockers) if gate_result.blockers else 'gate verdict rejected'}"
                )
                _save_candidates(candidates)
                _log("AGENT_BRIDGE_ENTRY_GATE_BLOCKED", {
                    "candidate_id": candidate_id,
                    "gate_mode": gate_result.gate_mode,
                    "gate_status": gate_result.gate_status,
                    "blockers": gate_result.blockers,
                })
                return {
                    "ok": False, "blocked": True,
                    "reason": item["rejection_reason"],
                    "candidate": item,
                    "paperclip_gate_result": _gate_result_payload(gate_result),
                }
            _log("AGENT_BRIDGE_ENTRY_GATE_OBSERVED", {
                "candidate_id": candidate_id,
                "gate_mode": gate_result.gate_mode,
                "gate_status": gate_result.gate_status,
                "allowed": gate_result.allowed,
                "blockers": gate_result.blockers,
            })

        order_candidate = dict(candidate_for_risk)
        order = paper_order(order_candidate, rerisk)
        if order.get("blocked"):
            rejection_reason = order.get("entry_rejected_reason") or order.get("reason") or "PAPER_ORDER_ENTRY_PREFLIGHT_REJECTED"
            if rejection_reason == "DUPLICATE_CANDIDATE_ID":
                durable_order = _durable_paper_order_for_candidate(str(item.get("candidate_id") or ""))
                if durable_order is not None:
                    item["status"] = "EXECUTED"
                    item["linked_order_id"] = durable_order.get("order_id")
                    item["rejection_reason"] = None
                    item["idempotent_replay"] = True
                    _save_candidates(candidates)
                    _log(
                        "AGENT_BRIDGE_IDEMPOTENT_EXECUTION_RECONCILED",
                        {
                            "candidate_id": candidate_id,
                            "order_id": durable_order.get("order_id"),
                        },
                    )
                    return {
                        "ok": True,
                        "idempotent_replay": True,
                        "candidate": item,
                        "order": durable_order,
                        "risk": rerisk,
                    }
            item["status"] = "REJECTED"
            item["rejection_reason"] = rejection_reason
            _save_candidates(candidates)
            _log("AGENT_BRIDGE_PAPER_ORDER_PREFLIGHT_REJECTED", {"candidate_id": candidate_id, "reason": item["rejection_reason"]})
            response = {"ok": False, "blocked": True, "reason": item["rejection_reason"], "candidate": item, "order": order, "risk": rerisk}
            if gate_result is not None:
                response["paperclip_gate_result"] = _gate_result_payload(gate_result)
            return response
        order_id = order.get("order_id")

        if any(c.get("linked_order_id") == order_id for c in candidates if c.get("candidate_id") != candidate_id):
            item["status"] = "REJECTED"
            item["rejection_reason"] = "Duplicate linked order blocked"
            _save_candidates(candidates)
            _log("AGENT_BRIDGE_DUPLICATE_ORDER_BLOCKED", {"candidate_id": candidate_id, "order_id": order_id})
            return {"ok": False, "blocked": True, "reason": "Duplicate order blocked", "candidate": item}

        item["status"] = "EXECUTED"
        item["linked_order_id"] = order_id
        _save_candidates(candidates)
        _log("AGENT_BRIDGE_EXECUTED", {"candidate_id": candidate_id, "order_id": order_id, "agent": approval_agent})
        response = {"ok": True, "candidate": item, "order": order, "risk": rerisk}
        if gate_result is not None:
            response["paperclip_gate_result"] = _gate_result_payload(gate_result)
        return response

    return {"ok": False, "blocked": True, "reason": "Candidate not found"}


def audit_log() -> list:
    data = read_json(AUDIT_FILE, [])
    return data if isinstance(data, list) else []
