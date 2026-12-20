"""Independent, non-economic Route B forensic checks.

This module deliberately does not import the execution functions.  It audits
the frozen result manifests and source text for arithmetic and contract-level
properties, and refuses sealed paths.
"""
from __future__ import annotations

import ast
import hashlib
import json
import re
from pathlib import Path


REPO = Path(__file__).resolve().parents[1]
RESULT = REPO / "manifests/v4-route-b-result-manifest.json"
ENGINE = REPO / "nse_v2/v4_route_b_screen.py"
NAV0 = 1_000_000.0


def digest(value: object) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def audit_result_manifest() -> dict:
    if any(p.lower() == "sealed" for p in REPO.resolve().parts):
        raise RuntimeError("sealed path is forbidden")
    payload = json.loads(RESULT.read_text(encoding="utf-8"))
    findings: dict[str, object] = {}
    source = ENGINE.read_text(encoding="utf-8")
    findings["sealed_reference_absent"] = "sealed" not in source.lower().replace("sealed_access", "")
    findings["cost_expression_uses_entry_and_exit"] = ".002*(abs(entry*qty)+abs(exit_price*qty))" in source
    findings["round_trip_cost_once_expression_present"] = ".002*abs(entry*qty)" in source
    findings["daily_loss_gate_code_present"] = "day_loss" in source.lower()
    findings["current_nav_sizing_code_present"] = "current_nav" in source.lower()
    findings["s3_pair_id_code_present"] = "pair_id" in source.lower()

    per_strategy = {}
    for short, value in payload["results"].items():
        daily = [float(x) for x in value.get("daily_pnl", {}).values()]
        nav = NAV0
        peak = NAV0
        minimum_nav = NAV0
        max_dd = 0.0
        for p in daily:
            nav += p
            peak = max(peak, nav)
            minimum_nav = min(minimum_nav, nav)
            max_dd = min(max_dd, nav / peak - 1.0)
        gross = float(value.get("gross_expectancy_bps", 0.0))
        primary = float(value.get("primary_net_bps", 0.0))
        per_strategy[short] = {
            "reported_cost_bps": gross - primary,
            "ending_nav": NAV0 + sum(daily),
            "minimum_nav": minimum_nav,
            "actual_max_drawdown_magnitude": -max_dd,
            "daily_loss_threshold_breaches_at_7500_rupees": sum(p <= -7500.0 for p in daily),
            "reported_pf": value.get("pf"),
            "reported_trade_count": value.get("trade_count", value.get("trades")),
        }
    findings["strategies"] = per_strategy
    findings["manifest_route_hash"] = payload.get("route_b_result_hash")
    findings["manifest_strategy_hashes"] = payload.get("result_hashes", {})
    findings["audit_hash"] = digest(findings)
    return findings


if __name__ == "__main__":
    print(json.dumps(audit_result_manifest(), indent=2, sort_keys=True))
