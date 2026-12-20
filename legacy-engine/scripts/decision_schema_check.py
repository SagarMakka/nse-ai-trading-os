#!/usr/bin/env python3
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.runtime_truth_graph import collect_truth_graph, truth_graph_to_dict
from app.decision_schemas import (
    ALLOWED_CODES,
    ProviderDecision,
    Final30Decision,
    StrategyDecision,
    RiskDecision,
    AgentBridgeDecision,
    PaperOrderDecision,
    FastMonitorDecision,
    AutoHealerDecision,
    FinalRuntimeDecision,
    decision_to_dict,
    final_runtime_decision_from_runtime_truth,
)


def _read_json_read_only(name: str) -> dict[str, Any]:
    try:
        path = ROOT / "data" / name
        if not path.exists() or not path.is_file():
            return {}
        return json.loads(path.read_text()) or {}
    except Exception:
        return {}


def _read_list_json(name: str) -> list[Any]:
    try:
        path = ROOT / "data" / name
        if not path.exists() or not path.is_file():
            return []
        data = json.loads(path.read_text())
        return data if isinstance(data, list) else []
    except Exception:
        return []


def build_provider_decision() -> ProviderDecision:
    from app.decision_schemas import provider_decision_from_contract

    try:
        from app.provider_data_contract import build_provider_summary_contract, build_symbol_provider_contract_from_cache

        snap = _read_json_read_only("dhan_market_snapshot.json")
        ltp_cache = _read_json_read_only("dhan_ltp_cache.json")
        candle_cache = _read_json_read_only("dhan_candle_cache.json")
        lock = _read_json_read_only("final_30_today.json")
        if not lock:
            from app.verified_final30_snapshot import final_30_lock_status
            lock = final_30_lock_status()
        symbols = lock.get("final_30_symbols") or lock.get("symbols") or []
        contracts = []
        for s in symbols:
            c = build_symbol_provider_contract_from_cache(str(s), ltp_cache=ltp_cache, candle_cache=candle_cache)
            contracts.append(c)
        summary = build_provider_summary_contract(contracts, snap)
        return provider_decision_from_contract(summary, snap)
    except Exception as exc:
        return ProviderDecision(human_message=f"Error building provider decision: {exc}")


def build_final30_decision() -> Final30Decision:
    from app.decision_schemas import final30_decision_from_snapshot

    try:
        lock = _read_json_read_only("final_30_today.json")
        if not lock:
            from app.verified_final30_snapshot import final_30_lock_status
            lock = final_30_lock_status()
        return final30_decision_from_snapshot(raw_facts=lock)
    except Exception as exc:
        return Final30Decision(human_message=f"Error building Final30 decision: {exc}")


def build_strategy_decision() -> StrategyDecision:
    from app.decision_schemas import strategy_decision_from_candidate

    try:
        state = _read_json_read_only("paper_session_state.json")
        cycle = state.get("last_cycle") if isinstance(state.get("last_cycle"), dict) else {}
        return strategy_decision_from_candidate(cycle)
    except Exception as exc:
        return StrategyDecision(human_message=f"Error building strategy decision: {exc}")


def build_risk_decision() -> RiskDecision:
    from app.decision_schemas import risk_decision_from_risk_result

    try:
        from app.state_guard import paper_entry_allowed
        gate = paper_entry_allowed()
        approved = gate.get("safe") is True
        return risk_decision_from_risk_result(
            {"approved": approved, "blockers": gate.get("blockers") or []},
            approved=approved,
            reason="PAPER_ENTRY_GATE" if not approved else None,
        )
    except Exception as exc:
        return RiskDecision(human_message=f"Error building risk decision: {exc}")


def build_monitor_decision() -> FastMonitorDecision:
    from app.decision_schemas import fast_monitor_decision_from_status

    try:
        hb = _read_json_read_only("position_monitor_heartbeat.json")
        positions = _read_list_json("positions.json")
        open_positions = [
            p for p in positions
            if isinstance(p, dict) and str(p.get("status", "")).upper() == "OPEN"
        ]
        raw = {
            "fast_monitor_status": hb.get("status") or "unknown",
            "open_positions_count": len(open_positions),
            "fast_monitor_heartbeat_age_seconds": hb.get("timestamp"),
            "monitor_blocking_new_entries": hb.get("monitor_blocking_new_entries", False),
            "monitor_block_reason": hb.get("reason"),
        }
        return fast_monitor_decision_from_status(raw)
    except Exception as exc:
        return FastMonitorDecision(human_message=f"Error building monitor decision: {exc}")


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(description="NSE PAPER Typed Decision Schema Checker")
    parser.add_argument("--json", action="store_true", help="Output all decisions as JSON")
    parser.add_argument("--human", action="store_true", help="Output human-readable summary")

    args = parser.parse_args(argv or sys.argv[1:])

    provider_dec = build_provider_decision()
    final30_dec = build_final30_decision()
    strategy_dec = build_strategy_decision()
    risk_dec = build_risk_decision()
    monitor_dec = build_monitor_decision()

    truth_graph = collect_truth_graph()
    final_dec = final_runtime_decision_from_runtime_truth(
        graph=truth_graph,
        provider_dec=provider_dec,
        final30_dec=final30_dec,
        strategy_dec=strategy_dec,
        risk_dec=risk_dec,
        monitor_dec=monitor_dec,
    )

    if args.human or not args.json:
        lines: list[str] = []
        lines.append(f"Final:   {final_dec.status}  {final_dec.human_message}")
        lines.append(f"  verdict={final_dec.final_verdict}  can_trade={final_dec.can_trade_now}")
        lines.append(f"Provider: {provider_dec.status}  ready={provider_dec.provider_ready}  {provider_dec.human_message}")
        lines.append(f"Final30: {final30_dec.status}  locked={final30_dec.lock_status}  ready={final30_dec.trade_data_ready_count}/{final30_dec.min_trade_ready_count}")
        lines.append(f"Strategy: {strategy_dec.status}  {strategy_dec.strategy_status}  {strategy_dec.human_message}")
        lines.append(f"Risk:    {risk_dec.status}  {risk_dec.human_message}")
        lines.append(f"Monitor: {monitor_dec.status}  {monitor_dec.monitor_status}  open={monitor_dec.open_positions_count}")
        if final_dec.blockers:
            lines.append(f"Blockers: {'; '.join(final_dec.blockers[:5])}")
        print("\n".join(lines))

    if args.json:
        output = {
            "provider": decision_to_dict(provider_dec),
            "final30": decision_to_dict(final30_dec),
            "strategy": decision_to_dict(strategy_dec),
            "risk": decision_to_dict(risk_dec),
            "monitor": decision_to_dict(monitor_dec),
            "final": decision_to_dict(final_dec),
        }
        print(json.dumps(output, indent=2, default=str))

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
