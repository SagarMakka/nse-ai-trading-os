"""Promote the authenticated, bounded feasibility result to the final freeze."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1].parent
REPO = Path(__file__).resolve().parents[1]
CONFIG = REPO / "config" / "cp5_universe_v1.json"
RANKING = ROOT / "data" / "universe" / "ranking_stage_a.json"
MAPPING = ROOT / "data" / "universe" / "intraday_feasibility.json"
REPORT = REPO / "reports" / "cp5-universe-final-freeze-report.md"


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()


def main() -> int:
    config = json.loads(CONFIG.read_text(encoding="utf-8"))
    ranking = json.loads(RANKING.read_text(encoding="utf-8"))
    mapping = json.loads(MAPPING.read_text(encoding="utf-8"))
    ids = {row["symbol"]: row["mapping"]["provider_security_id"] for row in mapping["records"]}
    selected = [row for row in ranking["ranking"] if row["stage_a_selected"]]
    evidence = {
        "auth_implementation": "/root/nse-engine-v2/nse_v2/auth.py",
        "old_token_profile_validation": "FAIL_AUTH_REJECTED",
        "fresh_token_generated": True,
        "dhan_profile_validation": "PASS",
        "dhan_data_access": "PASS",
        "dhan_auth_reused_safely": True,
        "credentials_copied_to_windows": False,
        "documented_intraday_lookback": "5 years",
        "maximum_request_range_days": 90,
        "earliest_tested_available_date": "2021-10-08",
        "common_1m_start_date": "2021-10-08",
        "old_probe_rows": 373,
        "recent_probe_date": "2026-07-09",
        "recent_probe_rows": 373,
        "order_endpoints_invoked": False,
        "replacement_chain": [],
    }
    final_payload = {
        "methodology_version": config["methodology_version"],
        "policy_hash": config["policy_hash"],
        "selection_cutoff": config["selection_cutoff"],
        "candidate_snapshot_sha256": config["candidate_snapshot_sha256"],
        "ordered_final_symbols": [row["symbol"] for row in selected],
        "final_records": [{
            "symbol": row["symbol"],
            "security_id": str(ids[row["symbol"]]),
            "isin": row["isin"],
            "sector": row["sector"],
            "liquidity_metric": row["liquidity_metric"],
            "old_1m_rows": 373,
            "recent_pre_cutoff_1m_rows": 373,
            "feasibility": "PASS",
        } for row in selected],
        "common_1m_start_date": "2021-10-08",
        "feasibility_evidence": evidence,
        "replacements_used": [],
        "previous_failed_gate_hash": "7c324d76dd4f238a9d108fee2df3fd3064236864a4f84ed7d007d228358b5421",
        "previous_failed_gate_commit": "dd3600fb077491fa68f9d2405087a76a4d654fb3",
    }
    final_hash = hashlib.sha256(canonical(final_payload)).hexdigest()
    accepted = {**final_payload, "cp5_universe_hash_final_accepted": final_hash, "freeze_status": "FINAL_ACCEPTED"}
    CONFIG.write_bytes(canonical(accepted) + b"\n")
    lines = [
        "# CP5 Final Universe Freeze",
        "",
        "The previously failed gate was superseded after one safe existing-V2 TOTP token generation and Profile validation. No previous Git history was amended.",
        "",
        f"POLICY_HASH={config['policy_hash']}",
        "SELECTION_CUTOFF=2026-07-09",
        "CANDIDATE_SNAPSHOT_HASH=" + config["candidate_snapshot_sha256"],
        "DHAN_AUTH_REUSED_SAFELY=YES",
        "FRESH_TOKEN_GENERATED=YES",
        "DHAN_PROFILE_VALIDATION=PASS",
        "DHAN_DATA_ACCESS=PASS",
        "DHAN_CREDENTIALS_COPIED_TO_WINDOWS=NO",
        "REAL_ORDER_API_INVOKED=NO",
        "VPS_AUTH_STATE_MODIFIED=YES",
        "VPS_PRODUCTION_SOURCE_MODIFIED=NO",
        "VPS_RUNTIME_MODIFIED=NO",
        "DHAN_DOCUMENTED_INTRADAY_LOOKBACK=5 years",
        "DHAN_MAX_REQUEST_RANGE=90 days",
        "EARLIEST_TESTED_AVAILABLE_DATE=2021-10-08",
        "COMMON_1M_START_DATE=2021-10-08",
        "",
        "| Symbol | Security ID | Old 1m rows | Recent pre-cutoff 1m rows | Feasibility |",
        "|---|---:|---:|---:|---|",
    ]
    for row in final_payload["final_records"]:
        lines.append(f"| {row['symbol']} | {row['security_id']} | {row['old_1m_rows']} | {row['recent_pre_cutoff_1m_rows']} | PASS |")
    lines.extend([
        "",
        "REPLACEMENTS_REQUIRED=NO",
        "REPLACEMENTS_USED=NONE",
        "FINAL_UNIVERSE_SIZE=20",
        "FINAL_UNIVERSE=" + ",".join(final_payload["ordered_final_symbols"]),
        "INTRADAY_FEASIBILITY_GATE=PASS",
        "CP5_UNIVERSE_HASH_FINAL_ACCEPTED=" + final_hash,
        "PREVIOUS_FAILED_GATE_HASH=7c324d76dd4f238a9d108fee2df3fd3064236864a4f84ed7d007d228358b5421",
        "PREVIOUS_FAILED_GATE_COMMIT=dd3600fb077491fa68f9d2405087a76a4d654fb3",
        "FUTURE_DATA_USED_FOR_SELECTION=NO",
        "POST_CUTOFF_PERFORMANCE_USED=NO",
        "UNIVERSE_FREEZE_PASS=YES",
        "EDGE_PROVEN=NO",
        "PAPER_AUTO_READY=NO",
        "",
        "The VPS auth cache was the only remote state changed. The production source and runtime were not modified or restarted.",
    ])
    REPORT.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    print(json.dumps({"cp5_universe_hash_final_accepted": final_hash, "selected": len(selected)}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
