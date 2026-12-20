"""Recompute frozen S2 development gates from the causal canonical ledger."""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from nse_v2.v4_route_b_screen import _metrics  # noqa: E402

ROOT = Path(r"C:\NSE2-CP5")
REPO = Path(__file__).resolve().parents[1]
SOURCE = REPO / "artifacts/v4_s2_full_replay/causal_reference_execution.json"
OUT = ROOT / "routeb_s2_causal_recertification.json"


def main() -> None:
    source = json.loads(SOURCE.read_text(encoding="utf-8"))
    trades = []
    for fill in source["fills"]:
        trades.append({
            "day": fill["session_date"],
            "symbol": fill["symbol"],
            "direction": fill["direction"],
            "direction_name": "LONG" if fill["direction"] > 0 else "SHORT",
            "entry": fill["entry_price"],
            "exit": fill["exit_price"],
            "entry_ts": fill["entry_timestamp"],
            "exit_ts": fill["exit_timestamp"],
            "qty": fill["quantity"],
            "target": fill["target"],
            "stop": fill["stop"],
            "gross": fill["gross_pnl"],
            "cost_primary": fill["primary_cost"],
            "cost_stress": fill["stress_cost"],
            "primary": fill["primary_net_pnl"],
            "stress": fill["stress_net_pnl"],
            "notional": fill["entry_price"] * fill["quantity"],
            "reason": fill["exit_reason"],
            "strategy": "S2",
            "start_nav_at_entry": fill["start_nav"],
            "candidate_id": fill["candidate_id"],
        })
    result = _metrics(trades, "S2", {})
    result["signal_count"] = 4459
    result["canonical_execution_source"] = str(SOURCE)
    result["sealed_access"] = False
    result["edge_proven"] = False
    result["paper_auto_ready"] = False
    result["auto_entry_hard_blocked"] = True
    result["real_order_path_disabled"] = True
    OUT.write_text(json.dumps({"result": result, "safety": {"sealed_access": False, "edge_proven": False, "paper_auto_ready": False, "auto_entry_hard_blocked": True, "real_order_path_disabled": True}}, sort_keys=True, separators=(",", ":")), encoding="utf-8")
    print(json.dumps({k: result[k] for k in ("trades", "active_sessions", "unique_issuers", "primary_net_bps", "stress_net_bps", "pf", "positive_blocks", "max_drawdown", "lower_bound_99_bps", "lower_bound_99_20_session_bps", "final_nav", "status")}, sort_keys=True))


if __name__ == "__main__":
    main()
