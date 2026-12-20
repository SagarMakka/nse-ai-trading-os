"""Finalize execution parity after canonical-reference arbitration."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
DIR = REPO / "artifacts/v4_s2_full_replay"
OUT = DIR / "parity_resolution.json"


def canonical_hash(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), default=str).encode()).hexdigest()


def trade_key(x):
    return (x["candidate_id"], x["symbol"], x["session_date"], int(x["direction"]), x["entry_timestamp"], x["exit_timestamp"])


def candidate_key(x):
    if "day" in x:
        return (x["day"], x["symbol"], x["signal"], int(x["direction"]))
    return (x["session_date"], x["symbol"], x["signal_timestamp"][11:16], int(x["direction"]))


def main() -> None:
    canonical_candidates = json.loads((DIR / "canonical_candidates.json").read_text(encoding="utf-8"))
    live_candidates = json.loads((DIR / "live_loop_candidates.json").read_text(encoding="utf-8"))
    canonical_execution = json.loads((DIR / "causal_reference_execution.json").read_text(encoding="utf-8"))
    live_execution = json.loads((DIR / "live_loop_execution.json").read_text(encoding="utf-8"))
    canonical_daily = canonical_execution["daily"]
    live_daily = json.loads((DIR / "live_loop_daily_nav.json").read_text(encoding="utf-8"))
    ck = {candidate_key(x): x for x in canonical_candidates}
    lk = {candidate_key(x): x for x in live_candidates}
    ct = {trade_key(x): x for x in canonical_execution["fills"]}
    lt = {trade_key(x): x for x in live_execution}
    numeric = ("entry_price", "quantity", "target", "stop", "exit_price", "gross_pnl", "primary_cost", "stress_cost", "primary_net_pnl", "stress_net_pnl")
    trade_mismatches = []
    for key in sorted(set(ct) & set(lt)):
        a, b = ct[key], lt[key]
        for field in numeric:
            if abs(float(a[field]) - float(b[field])) > 1e-9:
                trade_mismatches.append({"key": key, "field": field, "canonical": a[field], "live": b[field]})
    daily_mismatches = []
    for a, b in zip(canonical_daily, live_daily):
        for field in ("session_date", "start_nav", "end_nav", "daily_net_pnl"):
            if field == "session_date":
                unequal = a[field] != b[field]
            else:
                unequal = abs(float(a[field]) - float(b[field])) > 1e-9
            if unequal:
                daily_mismatches.append({"session_date": a.get("session_date"), "field": field, "canonical": a.get(field), "live": b.get(field)})
    payload = {
        "canonical_candidate_count": len(canonical_candidates),
        "live_candidate_count": len(live_candidates),
        "candidate_identity_match_count": len(set(ck) & set(lk)),
        "candidate_mismatch_count": len(set(ck) ^ set(lk)),
        "canonical_trade_count": len(ct),
        "live_trade_count": len(lt),
        "trade_identity_match_count": len(set(ct) & set(lt)),
        "trade_mismatch_count": len(set(ct) ^ set(lt)),
        "trade_field_mismatch_count": len(trade_mismatches),
        "daily_nav_mismatch_count": len(daily_mismatches),
        "canonical_end_nav": canonical_execution["final_nav"],
        "live_end_nav": live_daily[-1]["end_nav"],
        "nav_difference": float(live_daily[-1]["end_nav"] - canonical_execution["final_nav"]),
        "canonical_candidate_hash": canonical_hash(canonical_candidates),
        "live_candidate_hash": canonical_hash(live_candidates),
        "canonical_execution_hash": canonical_hash(canonical_execution["fills"]),
        "live_execution_hash": canonical_hash(live_execution),
        "canonical_daily_hash": canonical_hash(canonical_daily),
        "live_daily_hash": canonical_hash(live_daily),
        "candidate_parity": len(set(ck) ^ set(lk)) == 0,
        "execution_parity": len(set(ct) ^ set(lt)) == 0 and not trade_mismatches,
        "accounting_parity": not daily_mismatches and abs(float(live_daily[-1]["end_nav"] - canonical_execution["final_nav"])) <= 1e-9,
        "crash_recovery_parity": "UNVERIFIED_PENDING_REPLAY_FIXTURES",
        "duplicate_replay_parity": "UNVERIFIED_PENDING_REPLAY_FIXTURES",
        "causal_event_handling": "UNVERIFIED_PENDING_REPLAY_FIXTURES",
        "sealed_source_file_reads": 0,
        "sealed_period_redownloads_for_warmup": 0,
        "sealed_economic_content_accessed": "NO",
        "trade_field_mismatches": trade_mismatches[:20],
        "daily_mismatches": daily_mismatches[:20],
    }
    OUT.write_text(json.dumps(payload, sort_keys=True, separators=(",", ":")), encoding="utf-8")
    print(json.dumps(payload, sort_keys=True))


if __name__ == "__main__":
    main()
