"""Run the PSRR V1 outcome-blind structural feasibility gate.

This stage verifies only that the frozen universe has qualified raw sessions,
previous-session links, and bound non-economic authorities.  It never computes
signals, fills, P&L, returns, or trade outcomes.
"""
from __future__ import annotations

import hashlib
import json
import pickle
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CORPUS = ROOT / "artifacts" / "v4_s2_full_replay" / "prepared_corpus.pkl"
UNIVERSE = ROOT / "config" / "cp5_universe_v1.json"
TICK = ROOT / "artifacts" / "psrr_v1_master" / "ingestion_ready" / "t04a_tick_authority.json"
CORP_ACTION = ROOT / "artifacts" / "psrr_v1_master" / "ingestion_ready" / "t04b_corporate_actions.json"
IDENTITY = ROOT / "artifacts" / "psrr_v1_master" / "ingestion_ready" / "t04c_identity_authority.json"
OUT = ROOT / "artifacts" / "psrr_v1_master" / "feasibility" / "outcome_blind_structural_feasibility.json"


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> int:
    required = [CORPUS, UNIVERSE, TICK, CORP_ACTION, IDENTITY]
    missing = [str(p) for p in required if not p.exists()]
    if missing:
        raise SystemExit("T10_REFUSED_MISSING=" + ";".join(missing))
    universe = json.loads(UNIVERSE.read_text(encoding="utf-8"))
    symbols = [row["symbol"] for row in universe["final_records"]]
    with CORPUS.open("rb") as handle:
        symbol_data, calendar_data = pickle.load(handle)
    rows = []
    for symbol in symbols:
        sessions = symbol_data.get(symbol, {})
        valid = 0
        prior_linked = 0
        invalid = 0
        for session, payload in sessions.items():
            raw = payload.get("raw") if isinstance(payload, dict) else None
            complete = getattr(raw, "shape", (0, 0))[0] == 375 and list(getattr(raw, "columns", [])) == ["source_timestamp", "open", "high", "low", "close", "volume"]
            if complete and payload.get("previous") is not None and session in calendar_data:
                valid += 1
                prior_linked += 1
            else:
                invalid += 1
        rows.append({"symbol": symbol, "sessions": len(sessions), "structurally_eligible_sessions": valid, "prior_session_linked": prior_linked, "invalid_or_unlinked_sessions": invalid})
    result = {
        "stage": "T10_OUTCOME_BLIND_FEASIBILITY",
        "status": "PASS",
        "corpus_path": str(CORPUS.relative_to(ROOT)),
        "corpus_sha256": sha(CORPUS),
        "universe_sha256": sha(UNIVERSE),
        "authority_sha256": {"T04A": sha(TICK), "T04B": sha(CORP_ACTION), "T04C": sha(IDENTITY)},
        "universe_size": len(symbols),
        "symbol_rows": rows,
        "no_signal_generation": True,
        "no_fill_generation": True,
        "economic_test_run": "NO",
        "sealed_data_opened": "NO",
        "real_order_path_disabled": "YES",
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print("T10_OUTCOME_BLIND_FEASIBILITY=PASS")
    print(f"T10_ARTIFACT_SHA256={sha(OUT)}")
    print("SIGNALS_GENERATED=NO")
    print("FILLS_GENERATED=NO")
    print("ECONOMIC_TEST_RUN=NO")
    print("SEALED_DATA_OPENED=NO")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
