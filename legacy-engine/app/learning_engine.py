from __future__ import annotations

import hashlib
import json
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from app.candidate_normalizer import candidate_symbol, normalize_candidates
from app.config import Config, load_config
from app import storage
from app.storage import append_json, read_json, write_json
from app.history_retention import tail_jsonl_path
from app.war_room_os import eod_summary as war_room_eod_summary

SCHEMA_VERSION = "learning_event.v2"
LEARNING_RECORDS_FILE = "learning_records.json"
LEARNING_EVENTS_FILE = "learning_events.jsonl"
LEARNING_SCHEMA_FILE = "learning_schema_version.json"
LEARNING_CYCLE_REVIEW_FILE = "learning_cycle_review.jsonl"
LEARNING_REJECTED_CANDIDATES_FILE = "learning_rejected_candidates.jsonl"
LEARNING_MISSED_OPPORTUNITIES_FILE = "learning_missed_opportunities.json"
SYMBOL_SCORECARD_FILE = "learning_symbol_scorecard.json"
STRATEGY_SCORECARD_FILE = "learning_strategy_scorecard.json"
SYMBOL_STRATEGY_SCORECARD_FILE = "learning_symbol_strategy_scorecard.json"
REGIME_SCORECARD_FILE = "learning_regime_scorecard.json"
AGENT_SCORECARD_FILE = "learning_agent_scorecard.json"
SCANNER_SCORECARD_FILE = "learning_scanner_scorecard.json"
EXECUTION_SCORECARD_FILE = "learning_execution_scorecard.json"
REJECTED_REVIEW_FILE = "learning_rejected_review.json"
RECOMMENDATIONS_FILE = "learning_recommendations.json"
LEARNING_RUNS_FILE = "learning_runs.json"
LEARNING_APPLIED_FILE = "learning_applied_changes.json"
BROADCAST_FILE = "agent_learning_broadcast.json"
DAILY_BRIEFING_FILE = "agent_daily_briefing.json"
MEMORY_BUS_FILE = "agent_memory_bus.jsonl"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _data() -> Path:
    return storage.DATA


def _today() -> str:
    return datetime.now(timezone.utc).date().isoformat()


def _paper_only_guard(cfg: Config) -> str | None:
    if str(cfg.trading_mode).upper() != "PAPER":
        return "NO_TRADE"
    if bool(cfg.allow_live_trading) or bool(cfg.dhan_live_order_enabled):
        return "NO_TRADE"
    if str(getattr(cfg, "dhan_exchange_segment", "NSE_EQ")).upper() != "NSE_EQ":
        return "SCOPE_VIOLATION_NO_TRADE"
    if str(getattr(cfg, "dhan_product_type", "INTRADAY")).upper() != "INTRADAY":
        return "SCOPE_VIOLATION_NO_TRADE"
    return None


def _safe_num(v: Any, default: float = 0.0) -> float:
    try:
        return float(v)
    except Exception:
        return default


def _parse_dt(v: Any) -> datetime | None:
    if not v:
        return None
    try:
        parsed = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)
    except Exception:
        return None


def _date_of(row: dict[str, Any]) -> str:
    dt = _parse_dt(row.get("closed_at") or row.get("exit_time") or row.get("created_at") or row.get("opened_at"))
    return dt.date().isoformat() if dt else str(row.get("trading_date") or _today())


def _bucket_time(raw: Any) -> str:
    dt = _parse_dt(raw)
    if not dt:
        return "UNKNOWN"
    hour = dt.hour
    minute = dt.minute
    total = hour * 60 + minute
    if total < 4 * 60 + 15:
        return "PRE_OPEN_OR_EARLY"
    if total < 5 * 60:
        return "FIRST_30_MINUTES"
    if total < 7 * 60:
        return "MID_MORNING"
    if total < 8 * 60 + 30:
        return "LUNCH_SLOWDOWN"
    if total < 10 * 60:
        return "AFTERNOON"
    return "CLOSING_WINDOW"


def _fingerprint(fields: dict[str, Any]) -> str:
    text = json.dumps(fields, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(text.encode()).hexdigest()[:24]


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    rows: list[dict[str, Any]] = []
    try:
        for line in path.read_text(errors="ignore").splitlines():
            if not line.strip().startswith("{"):
                continue
            try:
                row = json.loads(line)
            except Exception:
                continue
            if isinstance(row, dict):
                rows.append(row)
    except Exception:
        return []
    return rows


def _write_jsonl(name: str, rows: list[dict[str, Any]]) -> None:
    _data().mkdir(parents=True, exist_ok=True)
    path = _data() / name
    path.write_text("\n".join(json.dumps(r, separators=(",", ":"), default=str) for r in rows) + ("\n" if rows else ""))


def _cycles() -> list[dict[str, Any]]:
    rows = tail_jsonl_path(_data() / "paper_session_cycles.jsonl", limit=5_000)
    if rows:
        return [r for r in rows if r.get("type") == "paper_session_cycle"]
    log = Path("logs/paper_session.log")
    return [r for r in tail_jsonl_path(log, limit=5_000) if r.get("type") == "paper_session_cycle"]


def _cycle_for_order(order: dict[str, Any], cycles: list[dict[str, Any]]) -> dict[str, Any]:
    oid = order.get("order_id")
    if oid:
        for c in reversed(cycles):
            if c.get("paper_order_id") == oid:
                return c
    symbol = str(order.get("symbol") or "").upper()
    created = _parse_dt(order.get("created_at") or order.get("opened_at"))
    best: dict[str, Any] = {}
    best_delta = 10**12
    for c in cycles:
        score = c.get("score_components") if isinstance(c.get("score_components"), dict) else {}
        if symbol and str(score.get("symbol") or "").upper() != symbol:
            continue
        ts = _parse_dt(c.get("timestamp"))
        if created and ts:
            delta = abs((created - ts).total_seconds())
            if delta < best_delta:
                best = c
                best_delta = delta
    return best


def _planned_r(row: dict[str, Any]) -> float:
    risk = abs(_safe_num(row.get("entry_price")) - _safe_num(row.get("stop_loss")))
    qty = max(1.0, _safe_num(row.get("quantity"), 1.0))
    return risk * qty


def _learning_event_from_position(pos: dict[str, Any], order: dict[str, Any], cycle: dict[str, Any]) -> dict[str, Any]:
    merged = {**order, **pos}
    score = cycle.get("score_components") if isinstance(cycle.get("score_components"), dict) else {}
    entry_ts = merged.get("opened_at") or merged.get("created_at")
    exit_ts = merged.get("closed_at") or merged.get("exit_time")
    entry_dt = _parse_dt(entry_ts)
    exit_dt = _parse_dt(exit_ts)
    hold = int((exit_dt - entry_dt).total_seconds() / 60) if entry_dt and exit_dt else None
    pnl = _safe_num(merged.get("pnl"))
    r_value = _planned_r(merged)
    fp_fields = {
        "symbol": merged.get("symbol"),
        "strategy": merged.get("strategy"),
        "direction": merged.get("direction"),
        "entry_price": merged.get("entry_price"),
        "opened_at": entry_ts,
        "exit_time": exit_ts,
        "exit_reason": merged.get("exit_reason"),
        "order_id": merged.get("order_id"),
        "position_id": merged.get("position_id"),
    }
    event_id = _fingerprint(fp_fields)
    return {
        "learning_event_id": event_id,
        "fingerprint": event_id,
        "schema_version": SCHEMA_VERSION,
        "date": _date_of(merged),
        "symbol": merged.get("symbol"),
        "exchange_segment": score.get("exchange_segment") or merged.get("exchange_segment") or "NSE_EQ",
        "strategy": merged.get("strategy") or score.get("strategy"),
        "direction": merged.get("direction"),
        "entry_price": merged.get("entry_price"),
        "stop_loss": merged.get("stop_loss"),
        "target": merged.get("target"),
        "quantity": merged.get("quantity"),
        "exit_price": merged.get("exit_price"),
        "exit_reason": merged.get("exit_reason"),
        "pnl": pnl,
        "pnl_r": round(pnl / r_value, 4) if r_value else 0.0,
        "planned_rr": score.get("planned_rr") or merged.get("planned_rr"),
        "holding_time_minutes": hold,
        "entry_timestamp": entry_ts,
        "exit_timestamp": exit_ts,
        "confidence_score": cycle.get("confidence_score") if cycle.get("confidence_score") is not None else score.get("confidence"),
        "required_confidence_threshold": cycle.get("required_confidence_threshold"),
        "scanner_score": score.get("final_strategy_score"),
        "scanner_rank": None,
        "scanner_selected_candidates_count": cycle.get("scanner_selected_candidates_count"),
        "scanner_selected_candidates_snapshot": cycle.get("scanner_selected_candidates"),
        "regime_fit_score": score.get("regime_fit_score"),
        "signal_quality_score": score.get("signal_quality_score"),
        "liquidity_score": score.get("liquidity_score"),
        "risk_reward_score": score.get("risk_reward_score"),
        "spread_slippage_score": score.get("spread_slippage_score"),
        "data_freshness_score": score.get("data_freshness_score"),
        "learning_score": score.get("learning_score"),
        "paper_performance_score": score.get("paper_performance_score"),
        "overfitting_penalty": score.get("overfitting_penalty"),
        "primary_failed_condition": score.get("primary_failed_condition"),
        "risk_gate_reason": cycle.get("risk_gate_reason"),
        "candle_count": cycle.get("candle_count"),
        "atr_pct": score.get("atr_pct"),
        "trend_change_pct": score.get("change_pct"),
        "volume_spike": score.get("volume_spike"),
        "provider_status": cycle.get("provider_status") or cycle.get("scanner_provider_status"),
        "cache_age_seconds": cycle.get("scanner_cache_age_seconds"),
        "market_session_bucket": _bucket_time(entry_ts),
        "time_of_day_bucket": _bucket_time(entry_ts),
        "volatility_bucket": "UNKNOWN",
        "liquidity_bucket": "HIGH" if _safe_num(score.get("liquidity_score")) >= 70 else "LOW_OR_UNKNOWN",
        "strategy_version": score.get("strategy_version") or "v1",
        "agent_votes": cycle.get("agent_votes"),
        "war_room_decision": cycle.get("final_decision"),
        "order_id": merged.get("order_id"),
        "position_id": merged.get("position_id"),
        "candidate_status": "EXECUTED",
        "source_files_used": ["data/orders.json", "data/positions.json", "data/paper_session_cycles.jsonl", "logs/paper_session.log"],
    }


def ingest_closed_trades(target_date: str | None = None) -> list[dict[str, Any]]:
    positions = read_json("positions.json", []) or []
    orders = read_json("orders.json", []) or []
    order_by_id = {o.get("order_id"): o for o in orders if isinstance(o, dict)}
    cycles = _cycles()
    events: list[dict[str, Any]] = []
    seen: set[str] = set()
    for pos in positions:
        if not isinstance(pos, dict) or str(pos.get("mode", "PAPER")).upper() != "PAPER" or str(pos.get("status", "")).upper() != "CLOSED":
            continue
        if target_date and _date_of(pos) != target_date:
            continue
        event = _learning_event_from_position(pos, order_by_id.get(pos.get("order_id"), {}), _cycle_for_order(pos, cycles))
        if event["fingerprint"] not in seen:
            events.append(event)
            seen.add(event["fingerprint"])
    return events


def _legacy_events_from_journal(target_date: str | None = None) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    seen: set[str] = set()
    for row in read_json("trade_journal.json", []) or []:
        if not isinstance(row, dict):
            continue
        date = str(row.get("trading_date") or _today())
        if target_date and date != target_date:
            continue
        fp = _fingerprint(
            {
                "symbol": row.get("symbol"),
                "strategy": row.get("strategy"),
                "direction": row.get("direction"),
                "entry_price": row.get("entry_price"),
                "order_id": row.get("order_id"),
                "exit_reason": row.get("exit_reason"),
                "date": date,
            }
        )
        if fp in seen:
            continue
        seen.add(fp)
        pnl = _safe_num(row.get("pnl"))
        safety_status = str(row.get("paper_only_safety_status") or "PASS").upper()
        events.append(
            {
                "learning_event_id": fp,
                "fingerprint": fp,
                "schema_version": SCHEMA_VERSION,
                "date": date,
                "symbol": row.get("symbol"),
                "exchange_segment": "NSE_EQ",
                "strategy": row.get("strategy"),
                "direction": row.get("direction"),
                "entry_price": row.get("entry_price"),
                "stop_loss": row.get("stop_loss"),
                "target": row.get("target"),
                "quantity": row.get("quantity"),
                "exit_price": row.get("exit_price"),
                "exit_reason": row.get("exit_reason") or "UNKNOWN",
                "pnl": pnl,
                "pnl_r": _safe_num(row.get("rr_realized")),
                "planned_rr": row.get("planned_rr"),
                "holding_time_minutes": row.get("hold_time_minutes"),
                "entry_timestamp": row.get("entry_timestamp"),
                "exit_timestamp": row.get("exit_timestamp"),
                "confidence_score": row.get("confidence_score"),
                "required_confidence_threshold": row.get("required_confidence_threshold"),
                "candidate_status": "EXECUTED",
                "final_decision": "PROFIT_BUT_INVALID" if pnl > 0 and safety_status != "PASS" else "EXECUTED",
                "paper_only_safety_status": safety_status,
                "order_id": row.get("order_id"),
                "source_files_used": ["data/trade_journal.json"],
            }
        )
    return events


def review_cycles(target_date: str | None = None) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    reviews: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []
    missed_rows: list[dict[str, Any]] = []
    for c in _cycles():
        date = str(c.get("timestamp") or "")[:10]
        if target_date and date != target_date:
            continue
        score = c.get("score_components") if isinstance(c.get("score_components"), dict) else {}
        best = c.get("best_rejected_candidate") if isinstance(c.get("best_rejected_candidate"), dict) else score
        selected_rows = normalize_candidates(c.get("scanner_selected_candidates"))
        selected = [row["symbol"] for row in selected_rows]
        top_skipped = [{"symbol": row["symbol"], "reason": c.get("risk_gate_reason") or c.get("no_trade_reason") or row.get("skip_reason") or "NOT_TRADED"} for row in selected_rows[:5]]
        review = {
            "cycle_id": c.get("cycle"),
            "timestamp": c.get("timestamp"),
            "selected_candidates": selected,
            "best_candidate": best,
            "rejected_candidates": normalize_candidates(c.get("scanner_best_rejected_candidates")),
            "rejection_summary": c.get("rejection_summary") or c.get("strategy_rejection_summary") or c.get("scanner_rejection_summary"),
            "no_trade_reason": c.get("no_trade_reason"),
            "final_decision": c.get("final_decision"),
            "candidate_reached_proceed_stage": bool(c.get("candidate_reached_proceed_stage")),
            "best_rejected_candidate_symbol": c.get("best_rejected_candidate_symbol") or best.get("symbol") or candidate_symbol(best),
            "score_gap": best.get("score_gap"),
            "top_5_skipped_symbols": top_skipped,
            "would_have_hit_target": None,
            "would_have_hit_sl": None,
            "duplicate_open_symbol_caused_missed_diversification": "duplicate" in str(c.get("risk_gate_reason") or c.get("no_trade_reason") or "").lower(),
            "source_files_used": ["data/paper_session_cycles.jsonl", "logs/paper_session.log"],
        }
        reviews.append(review)
        if c.get("no_trade_reason") or c.get("risk_gate_reason") or c.get("best_rejected_candidate"):
            rejected.append(
                {
                    "timestamp": c.get("timestamp"),
                    "symbol": review["best_rejected_candidate_symbol"],
                    "reason": c.get("risk_gate_reason") or c.get("no_trade_reason") or best.get("reason"),
                    "primary_failed_condition": best.get("primary_failed_condition"),
                    "confidence_score": c.get("confidence_score") or best.get("confidence"),
                    "score_gap": best.get("score_gap"),
                    "hindsight_only": True,
                }
            )
        if selected and c.get("final_decision") in {"NO_TRADE", None}:
            missed_rows.append(review)
    return reviews, rejected, {"as_of": _now(), "date": target_date, "rows": missed_rows, "hindsight_only": True}


def detect_patterns(events: list[dict[str, Any]], cycle_reviews: list[dict[str, Any]]) -> list[dict[str, Any]]:
    patterns: list[dict[str, Any]] = []
    by_pair: dict[tuple[str, str, str], list[dict[str, Any]]] = defaultdict(list)
    by_symbol: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for e in events:
        by_pair[(str(e.get("symbol")), str(e.get("strategy")), str(e.get("direction")))].append(e)
        by_symbol[str(e.get("symbol"))].append(e)
    for (symbol, strategy, direction), rows in by_pair.items():
        rows = sorted(rows, key=lambda r: str(r.get("entry_timestamp") or ""))
        sl = [r for r in rows if str(r.get("exit_reason")).upper() == "STOP_LOSS"]
        tgt = [r for r in rows if str(r.get("exit_reason")).upper() == "TARGET"]
        net = round(sum(_safe_num(r.get("pnl")) for r in rows), 2)
        if len(rows) >= 2:
            patterns.append(
                {
                    "pattern_id": _fingerprint({"p": "REPEATED_PAIR", "symbol": symbol, "strategy": strategy, "direction": direction, "n": len(rows), "date": rows[-1].get("date")}),
                    "pattern": "REPEATED_SAME_SYMBOL_SAME_STRATEGY",
                    "symbol": symbol,
                    "strategy": strategy,
                    "direction": direction,
                    "same_symbol_trade_count": len(by_symbol[symbol]),
                    "same_symbol_strategy_trade_count": len(rows),
                    "stop_loss_count": len(sl),
                    "target_count": len(tgt),
                    "net_pnl": net,
                    "diagnosis": "repeated_reentry_and_timing_risk" if len(sl) else "repeated_focus_risk",
                    "evidence": [r.get("learning_event_id") for r in rows],
                }
            )
        seq = [str(r.get("exit_reason")).upper() for r in rows]
        if len(rows) >= 3 and seq[:3] == ["STOP_LOSS", "STOP_LOSS", "TARGET"]:
            patterns.append(
                {
                    "pattern_id": _fingerprint({"p": "TWO_SL_TARGET", "symbol": symbol, "strategy": strategy, "date": rows[0].get("date")}),
                    "pattern": "TWO_STOP_LOSSES_THEN_TARGET_RECOVERY",
                    "symbol": symbol,
                    "strategy": strategy,
                    "direction": direction,
                    "same_symbol_trade_count": len(by_symbol[symbol]),
                    "same_symbol_strategy_trade_count": len(rows),
                    "stop_loss_count": len(sl),
                    "target_count": len(tgt),
                    "net_pnl": net,
                    "diagnosis": "repeated_reentry_and_timing_risk",
                    "recommendation": "same-symbol same-strategy cooldown/lockout with sample-size guard",
                    "counterfactual": "first SL cooldown may have avoided second SL, but lockout after 2 SL may have also skipped later target; recommendation starts as watchlist/cooldown, not permanent global ban",
                    "evidence": [r.get("learning_event_id") for r in rows],
                }
            )
        if len(sl) >= 2:
            patterns.append(
                {
                    "pattern_id": _fingerprint({"p": "SL_CLUSTER", "symbol": symbol, "strategy": strategy, "date": rows[-1].get("date")}),
                    "pattern": "STOP_LOSS_CLUSTER",
                    "symbol": symbol,
                    "strategy": strategy,
                    "stop_loss_count": len(sl),
                    "net_pnl": net,
                    "diagnosis": "entry_timing_or_volatility_mismatch",
                    "evidence": [r.get("learning_event_id") for r in sl],
                }
            )
    duplicate_blocks = [r for r in cycle_reviews if "duplicate" in str(r.get("no_trade_reason") or "").lower() or r.get("duplicate_open_symbol_caused_missed_diversification")]
    if duplicate_blocks:
        patterns.append(
            {
                "pattern_id": _fingerprint({"p": "DUP_BLOCK", "n": len(duplicate_blocks), "last": duplicate_blocks[-1].get("timestamp")}),
                "pattern": "DUPLICATE_OPEN_SYMBOL_BLOCKS",
                "count": len(duplicate_blocks),
                "diagnosis": "next_best_candidate_rotation_needed",
                "evidence": [r.get("cycle_id") for r in duplicate_blocks[-10:]],
            }
        )
    return patterns


def _scorecards(events: list[dict[str, Any]], patterns: list[dict[str, Any]]) -> dict[str, Any]:
    def summarize(rows: list[dict[str, Any]]) -> dict[str, Any]:
        wins = [r for r in rows if _safe_num(r.get("pnl")) > 0]
        losses = [r for r in rows if _safe_num(r.get("pnl")) < 0]
        return {
            "trades": len(rows),
            "wins": len(wins),
            "losses": len(losses),
            "win_rate": round(len(wins) / len(rows), 4) if rows else 0.0,
            "net_pnl": round(sum(_safe_num(r.get("pnl")) for r in rows), 2),
            "avg_r": round(sum(_safe_num(r.get("pnl_r")) for r in rows) / len(rows), 4) if rows else 0.0,
            "stop_loss_rate": round(len([r for r in rows if r.get("exit_reason") == "STOP_LOSS"]) / len(rows), 4) if rows else 0.0,
            "target_rate": round(len([r for r in rows if r.get("exit_reason") == "TARGET"]) / len(rows), 4) if rows else 0.0,
            "last_trade_date": max([str(r.get("date")) for r in rows], default=None),
            "sample_confidence": "LOW" if len(rows) < 10 else "MEDIUM" if len(rows) < 30 else "HIGH",
        }

    symbol_rows = []
    for symbol in sorted({str(e.get("symbol")) for e in events}):
        rows = [e for e in events if str(e.get("symbol")) == symbol]
        symbol_rows.append({"symbol": symbol, **summarize(rows), "active_warning": any(p.get("symbol") == symbol for p in patterns)})
    strategy_rows = []
    for strategy in sorted({str(e.get("strategy")) for e in events}):
        rows = [e for e in events if str(e.get("strategy")) == strategy]
        modes = [p.get("pattern") for p in patterns if p.get("strategy") == strategy]
        strategy_rows.append({"strategy": strategy, **summarize(rows), "failure_modes": sorted(set(modes)), "recommended_status": "WATCHLIST" if modes else "ACTIVE_OBSERVE"})
    pair_rows = []
    for key in sorted({(str(e.get("symbol")), str(e.get("strategy")), str(e.get("direction"))) for e in events}):
        rows = [e for e in events if (str(e.get("symbol")), str(e.get("strategy")), str(e.get("direction"))) == key]
        repeated_sl = len([r for r in rows if r.get("exit_reason") == "STOP_LOSS"])
        pair_rows.append(
            {
                "symbol": key[0],
                "strategy": key[1],
                "direction": key[2],
                **summarize(rows),
                "repeated_sl_count": repeated_sl,
                "active_cooldown": repeated_sl >= 1 and len(rows) < 30,
                "active_lockout": repeated_sl >= 2 and len(rows) < 30,
                "adaptive_score_adjustment": 0,
                "expiry": (datetime.now(timezone.utc) + timedelta(days=1)).isoformat() if repeated_sl else None,
            }
        )
    scanner = {"as_of": _now(), "selected_candidate_quality": "INSUFFICIENT_HINDSIGHT_DATA", "missed_winners": 0, "false_positives": 0, "candidate_diversity_score": None}
    execution = {"as_of": _now(), "duplicate_skips": len([p for p in patterns if p.get("pattern") == "DUPLICATE_OPEN_SYMBOL_BLOCKS"]), "next_best_rotations": 0, "timing_quality": "WATCHLIST"}
    return {
        SYMBOL_SCORECARD_FILE: {"as_of": _now(), "symbols": symbol_rows},
        STRATEGY_SCORECARD_FILE: {"as_of": _now(), "strategies": strategy_rows},
        SYMBOL_STRATEGY_SCORECARD_FILE: {"as_of": _now(), "pairs": pair_rows},
        SCANNER_SCORECARD_FILE: scanner,
        EXECUTION_SCORECARD_FILE: execution,
        REGIME_SCORECARD_FILE: {"as_of": _now(), "regimes": [{"market_regime": "UNKNOWN", "sample_size": len(events), "confidence_adjustment": "LOW"}]},
        AGENT_SCORECARD_FILE: {"as_of": _now(), "agents": [{"agent": "LEARNING_AGENT", "recommendations_count": 0, "unsafe_recommendations_rejected": 0, "reliability_score": "EVIDENCE_ONLY"}]},
    }


def build_recommendations(patterns: list[dict[str, Any]], events: list[dict[str, Any]]) -> dict[str, Any]:
    recs: list[dict[str, Any]] = []
    applied: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []
    manual: list[dict[str, Any]] = []
    now = _now()
    for p in patterns:
        symbol = p.get("symbol")
        strategy = p.get("strategy")
        if p.get("pattern") == "STOP_LOSS_CLUSTER":
            item = {
                "recommendation_id": _fingerprint({"r": "cooldown", "pattern": p.get("pattern_id")}),
                "type": "SAME_SYMBOL_SAME_STRATEGY_COOLDOWN",
                "status": "RECOMMENDATION_ONLY",
                "symbol": symbol,
                "strategy": strategy,
                "reason": "1+ stop losses in same symbol-strategy pair",
                "rule": "cooldown 2 candles / 10 minutes after first STOP_LOSS; rotate to next-best candidate",
                "evidence": p.get("evidence"),
                "expiry": (datetime.now(timezone.utc) + timedelta(days=1)).isoformat(),
                "rollback": "delete recommendation or clear learning broadcast cooldown section",
                "safety_level": "PAPER_ONLY_REVIEW",
            }
            recs.append(item)
            manual.append(item)
        if p.get("pattern") == "TWO_STOP_LOSSES_THEN_TARGET_RECOVERY":
            item = {
                "recommendation_id": _fingerprint({"r": "lockout", "pattern": p.get("pattern_id")}),
                "type": "SAME_SYMBOL_SAME_STRATEGY_LOCKOUT_WATCHLIST",
                "status": "MANUAL_REVIEW_REQUIRED",
                "symbol": symbol,
                "strategy": strategy,
                "reason": "2 STOP_LOSS followed by TARGET recovery creates timing risk and overfit risk",
                "rule": "after 2 same-day STOP_LOSS lock pair for rest of session; continue to next-best candidate",
                "counterfactual": p.get("counterfactual"),
                "evidence": p.get("evidence"),
                "expiry": (datetime.now(timezone.utc) + timedelta(days=1)).isoformat(),
                "rollback": "remove lockout item from broadcast",
                "safety_level": "PAPER_ONLY_MANUAL_REVIEW",
            }
            recs.append(item)
            manual.append(item)
            rejected.append({**item, "rejected_reason": "insufficient sample for permanent score change"})
        if p.get("pattern") == "DUPLICATE_OPEN_SYMBOL_BLOCKS":
            item = {
                "recommendation_id": _fingerprint({"r": "next_best", "pattern": p.get("pattern_id")}),
                "type": "NEXT_BEST_CANDIDATE_ROTATION",
                "status": "RECOMMENDATION_ONLY",
                "reason": "duplicate-open-symbol blocks can hide valid alternatives",
                "rule": "when candidate is duplicate/open/cooldown blocked, evaluate next scanner candidate without bypassing risk gates",
                "evidence": p.get("evidence"),
                "expiry": (datetime.now(timezone.utc) + timedelta(days=2)).isoformat(),
                "rollback": "disable rotation recommendation",
                "safety_level": "PAPER_ONLY_REVIEW",
            }
            recs.append(item)
            manual.append(item)
    overfitting_warnings: list[str] = []
    if len(events) < 30:
        overfitting_warnings.append("SMALL_SAMPLE_WARNING")
    if events and len({str(e.get("symbol")) for e in events}) <= 1:
        overfitting_warnings.append("ONE_STOCK_BIAS_WARNING")
    if events and len({str(e.get("strategy")) for e in events}) <= 1:
        overfitting_warnings.append("STRATEGY_OVER_OPTIMIZATION_WARNING")
    final = "REVIEW_REQUIRED" if recs or overfitting_warnings else "INSUFFICIENT_DATA"
    return {
        "as_of": now,
        "sample_size": len(events),
        "final_recommendation": final,
        "recommendation_status": final,
        "confidence": "LOW_CONFIDENCE" if len(events) < 10 else "MEDIUM",
        "sample_size_warning": "LOW_CONFIDENCE" if len(events) < 10 else "CONSERVATIVE_ONLY" if len(events) < 30 else "NONE",
        "recommendations": recs,
        "applied_changes": applied,
        "rejected_due_to_insufficient_data": rejected,
        "manual_review_required": manual,
        "risk_notes": ["No risk gates changed", "No position sizing changed", "All learning is PAPER-only and evidence-gated"],
        "overfitting_warnings": overfitting_warnings,
        "weights": [],
    }


def _broadcast_items(recommendations: dict[str, Any], patterns: list[dict[str, Any]], hypotheses: list[dict[str, Any]], target_date: str | None) -> list[dict[str, Any]]:
    recipients = {
        "strategy": "strategy performance, timing warnings, and research-only hypotheses",
        "risk": "cooldown/lockout watchlist and concentration risk",
        "scanner": "candidate diversity and over-selection warnings",
        "execution": "duplicate skip and next-best rotation recommendation",
        "war_room": "daily learning summary and manual review queue",
        "operator": "human-readable summary and safety confirmation",
    }
    evidence = [p.get("pattern_id") for p in patterns]
    items = []
    for agent, summary in recipients.items():
        items.append(
            {
                "recipient_agent": agent,
                "priority": "HIGH" if agent in {"risk", "war_room", "operator"} and recommendations.get("manual_review_required") else "NORMAL",
                "learning_summary": summary,
                "evidence": evidence,
                "action_required": "manual review" if agent in {"war_room", "operator"} else "read-only advisory",
                "effective_scope": "PAPER_ONLY",
                "expiry": (datetime.now(timezone.utc) + timedelta(days=1)).isoformat(),
                "rollback": "remove this broadcast item or rerun nse-paper-learn after data correction",
                "safety_level": "PAPER_ONLY_NO_BROKER",
                "created_at": _now(),
                "date": target_date,
                "hypotheses": [h.get("hypothesis_id") for h in hypotheses],
            }
        )
    return items


def publish_broadcast(recommendations: dict[str, Any], patterns: list[dict[str, Any]], hypotheses: list[dict[str, Any]], target_date: str | None) -> dict[str, Any]:
    items = _broadcast_items(recommendations, patterns, hypotheses, target_date)
    payload = {
        "as_of": _now(),
        "date": target_date,
        "paper_only": True,
        "live_not_allowed": True,
        "items": items,
        "broadcast_status": "PUBLISHED",
        "safety_confirmation": _safety_confirmation(),
    }
    write_json(BROADCAST_FILE, payload)
    write_json(DAILY_BRIEFING_FILE, payload)
    bus_path = _data() / MEMORY_BUS_FILE
    _data().mkdir(parents=True, exist_ok=True)
    for item in items:
        with bus_path.open("a") as handle:
            handle.write(json.dumps(item, separators=(",", ":"), default=str) + "\n")
    return payload


def _safety_confirmation() -> dict[str, Any]:
    cfg = load_config()
    return {
        "trading_mode": str(cfg.trading_mode).upper(),
        "LIVE_NOT_ALLOWED": str(cfg.trading_mode).upper() == "PAPER" and not bool(cfg.allow_live_trading) and not bool(cfg.dhan_live_order_enabled),
        "live_order_enabled": bool(cfg.dhan_live_order_enabled),
        "allow_live_trading": bool(cfg.allow_live_trading),
        "paper_auto_approval": (read_json("war_room_paper_auto_approval.json", {}) or {}).get("status", "STOPPED"),
        "real_broker_order_path_called": False,
    }


def eod_run(date: str | None = None) -> dict[str, Any]:
    cfg = load_config()
    blocked = _paper_only_guard(cfg)
    if blocked:
        return {"status": blocked, "paper_only": True, "orders_placed": 0}
    target_date = date
    events = ingest_closed_trades(target_date)
    if not events:
        events = _legacy_events_from_journal(target_date)
    cycle_reviews, rejected, missed = review_cycles(target_date)
    patterns = detect_patterns(events, cycle_reviews)
    from app.strategy_lab import generate_hypotheses, run_research_backtests

    hypotheses = generate_hypotheses(patterns, events, target_date)
    backtest = run_research_backtests(hypotheses, events, target_date)
    scorecards = _scorecards(events, patterns)
    recommendations = build_recommendations(patterns, events)
    broadcast = publish_broadcast(recommendations, patterns, hypotheses, target_date)

    write_json(LEARNING_RECORDS_FILE, events)
    _write_jsonl(LEARNING_EVENTS_FILE, events)
    _write_jsonl(LEARNING_CYCLE_REVIEW_FILE, cycle_reviews)
    _write_jsonl(LEARNING_REJECTED_CANDIDATES_FILE, rejected)
    write_json(LEARNING_MISSED_OPPORTUNITIES_FILE, missed)
    write_json(LEARNING_SCHEMA_FILE, {"schema_version": SCHEMA_VERSION, "updated_at": _now()})
    for name, payload in scorecards.items():
        write_json(name, payload)
    write_json(REJECTED_REVIEW_FILE, {"as_of": _now(), "hindsight_only": True, "rows": rejected})
    write_json(RECOMMENDATIONS_FILE, recommendations)
    write_json("learning_patterns.json", {"as_of": _now(), "date": target_date, "patterns": patterns})
    run = {
        "ran_at": _now(),
        "date": target_date,
        "records": len(events),
        "closed_trades_ingested": len(events),
        "cycle_reviews": len(cycle_reviews),
        "rejected_candidates": len(rejected),
        "patterns": len(patterns),
        "hypotheses": len(hypotheses),
        "backtest_status": backtest.get("status"),
        "broadcast_items": len(broadcast.get("items", [])),
        "paper_only": True,
        "orders_placed": 0,
    }
    append_json(LEARNING_RUNS_FILE, run)
    return {"status": "OK", "learning_updated": True, "run": run, "patterns": patterns, "recommendations": recommendations, "hypotheses": hypotheses, "broadcast": broadcast}


def learning_status() -> dict[str, Any]:
    cfg = load_config()
    blocked = _paper_only_guard(cfg)
    runs = read_json(LEARNING_RUNS_FILE, [])
    records = read_json(LEARNING_RECORDS_FILE, [])
    rec = read_json(RECOMMENDATIONS_FILE, {})
    return {
        "learning_enabled": True,
        "paper_only": True,
        "live_trading_disabled": True,
        "total_sessions_analyzed": len({r.get("date") for r in records if r.get("date")}),
        "total_trades_analyzed": len(records),
        "total_candidates_analyzed": len(records) + len(read_json(REJECTED_REVIEW_FILE, {}).get("rows", [])),
        "last_learning_run_at": runs[-1].get("ran_at") if runs else None,
        "recommendation_ready": bool(rec.get("recommendations")) and not blocked,
        "data_quality_status": "INSUFFICIENT_DATA" if len(records) < 10 else "OK",
        "final_status": "NO_TRADE" if blocked else "OK",
        "scope_guard": blocked,
        "journal_entries": len(read_json("trade_journal.json", [])),
        "broadcast_status": (read_json(BROADCAST_FILE, {}) or {}).get("broadcast_status"),
    }


def strategy_scorecard() -> dict[str, Any]:
    return read_json(STRATEGY_SCORECARD_FILE, {"as_of": None, "strategies": []})


def regime_scorecard() -> dict[str, Any]:
    return read_json(REGIME_SCORECARD_FILE, {"as_of": None, "regimes": []})


def agent_scorecard() -> dict[str, Any]:
    return read_json(AGENT_SCORECARD_FILE, {"as_of": None, "agents": []})


def rejected_candidate_review() -> dict[str, Any]:
    return read_json(REJECTED_REVIEW_FILE, {"as_of": None, "hindsight_only": True, "rows": []})


def recommendations() -> dict[str, Any]:
    return read_json(RECOMMENDATIONS_FILE, {"as_of": None, "recommendations": [], "final_recommendation": "INSUFFICIENT_DATA", "weights": []})


def apply_paper_recommendations() -> dict[str, Any]:
    cfg = load_config()
    blocked = _paper_only_guard(cfg)
    if blocked:
        return {"status": blocked, "applied": False}
    rec = recommendations()
    if int(rec.get("sample_size") or 0) < 10:
        return {"status": "INSUFFICIENT_DATA", "applied": False, "reason": "minimum sample size not met"}
    return {"status": "MANUAL_REVIEW_REQUIRED", "applied": False, "reason": "learning recommendations are advisory; active rules require operator approval", "recommendations": rec.get("recommendations", [])}


def report(date: str | None = None) -> dict[str, Any]:
    records = read_json(LEARNING_RECORDS_FILE, [])
    if date:
        records = [r for r in records if r.get("date") == date]
    patterns = read_json("learning_patterns.json", {}).get("patterns", [])
    if date:
        patterns = [p for p in patterns if not p.get("date") or p.get("date") == date or True]
    rec = recommendations()
    hypotheses = read_json("strategy_hypotheses.json", {}).get("hypotheses", [])
    broadcast = read_json(BROADCAST_FILE, {})
    return {
        "date": date,
        "executive_summary": {
            "closed_trades": len(records),
            "net_pnl": round(sum(_safe_num(r.get("pnl")) for r in records), 2),
            "patterns_detected": [p.get("pattern") for p in patterns],
            "final_recommendation": rec.get("final_recommendation"),
        },
        "closed_trade_analysis": records,
        "missed_opportunity_analysis": read_json(LEARNING_MISSED_OPPORTUNITIES_FILE, {}),
        "rejected_candidate_analysis": rejected_candidate_review(),
        "per_symbol_learning": read_json(SYMBOL_SCORECARD_FILE, {}),
        "per_strategy_learning": strategy_scorecard(),
        "symbol_strategy_pair_learning": read_json(SYMBOL_STRATEGY_SCORECARD_FILE, {}),
        "risk_learning": [p for p in patterns if "STOP_LOSS" in str(p.get("pattern")) or "DUPLICATE" in str(p.get("pattern"))],
        "execution_learning": read_json(EXECUTION_SCORECARD_FILE, {}),
        "scanner_learning": read_json(SCANNER_SCORECARD_FILE, {}),
        "new_strategy_ideas_generated": hypotheses,
        "recommendations": rec,
        "applied_changes": read_json(LEARNING_APPLIED_FILE, []),
        "agent_broadcast_summary": broadcast,
        "safety_confirmation": _safety_confirmation(),
    }


def format_report(payload: dict[str, Any]) -> str:
    summary = payload.get("executive_summary", {})
    rec = payload.get("recommendations", {})
    patterns = summary.get("patterns_detected") or []
    lines = [
        "PAPER LEARNING REPORT",
        f"date: {payload.get('date') or 'ALL'}",
        "",
        "EXECUTIVE SUMMARY",
        f"closed_trades: {summary.get('closed_trades', 0)}",
        f"net_pnl: {summary.get('net_pnl', 0)}",
        f"patterns_detected: {', '.join(patterns) if patterns else '-'}",
        f"final_recommendation: {summary.get('final_recommendation')}",
        "",
        "RECOMMENDATIONS",
    ]
    for r in rec.get("recommendations", []):
        lines.append(f"- {r.get('type')}: {r.get('status')} | {r.get('reason')}")
    if not rec.get("recommendations"):
        lines.append("- none")
    lines.extend(["", "MANUAL REVIEW REQUIRED"])
    for r in rec.get("manual_review_required", []):
        lines.append(f"- {r.get('type')} for {r.get('symbol', '-')}/{r.get('strategy', '-')}")
    if not rec.get("manual_review_required"):
        lines.append("- none")
    lines.extend(["", "NEW STRATEGY IDEAS"])
    for h in payload.get("new_strategy_ideas_generated", []):
        lines.append(f"- {h.get('hypothesis_id')}: {h.get('name')} [{h.get('status')}]")
    if not payload.get("new_strategy_ideas_generated"):
        lines.append("- none")
    s = payload.get("safety_confirmation", {})
    lines.extend(
        [
            "",
            "SAFETY CONFIRMATION",
            f"trading_mode: {s.get('trading_mode')}",
            f"LIVE_NOT_ALLOWED: {str(s.get('LIVE_NOT_ALLOWED')).lower()}",
            f"live_order_enabled: {str(s.get('live_order_enabled')).lower()}",
            f"allow_live_trading: {str(s.get('allow_live_trading')).lower()}",
            f"paper_auto_approval: {s.get('paper_auto_approval')}",
            f"real_broker_order_path_called: {str(s.get('real_broker_order_path_called')).lower()}",
        ]
    )
    return "\n".join(lines)


def agent_brief(agent: str | None = None, date: str | None = None) -> dict[str, Any]:
    payload = read_json(BROADCAST_FILE, {"items": []})
    items = payload.get("items", [])
    if date:
        items = [i for i in items if i.get("date") == date or not i.get("date")]
    if agent:
        items = [i for i in items if str(i.get("recipient_agent", "")).lower() == agent.lower()]
    return {**payload, "items": items}


def format_agent_brief(payload: dict[str, Any]) -> str:
    lines = ["AGENT LEARNING BRIEF", f"date: {payload.get('date') or 'ALL'}", f"broadcast_status: {payload.get('broadcast_status')}", ""]
    for item in payload.get("items", []):
        lines.append(f"{str(item.get('recipient_agent')).upper()}")
        lines.append(f"priority: {item.get('priority')}")
        lines.append(f"summary: {item.get('learning_summary')}")
        lines.append(f"action_required: {item.get('action_required')}")
        lines.append(f"safety_level: {item.get('safety_level')}")
        lines.append("")
    if not payload.get("items"):
        lines.append("No agent brief items found.")
    return "\n".join(lines).rstrip()


def eod_summary_with_learning() -> dict[str, Any]:
    base = war_room_eod_summary()
    rec = recommendations()
    return {
        **base,
        "learning_run_available": bool(read_json(LEARNING_RUNS_FILE, [])),
        "learning_recommendation_summary": rec.get("final_recommendation", "INSUFFICIENT_DATA"),
        "best_strategy_today": None,
        "worst_strategy_today": None,
        "next_session_strategy_bias": "WATCHLIST_ONLY",
        "sample_size_warning": "LOW" if rec.get("sample_size", 0) < 30 else "OK",
    }
