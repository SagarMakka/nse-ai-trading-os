"""Independent structural oracle for the PSRR V1 T11 candidate ledger."""
from __future__ import annotations

import hashlib
import json
from collections import Counter, defaultdict
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LEDGER = ROOT / "artifacts/psrr_v1_master/canonical/candidate_ledger.json"
OUT = ROOT / "artifacts/psrr_v1_master/oracle/independent_candidate_oracle.json"


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> int:
    obj = json.loads(LEDGER.read_text(encoding="utf-8"))
    rows = obj["candidate_ledger"]
    seen: set[tuple[str, str]] = set()
    session_reserved: Counter[str] = Counter()
    failures: list[str] = []
    for row in rows:
        low, high = Decimal(row["range_low"]), Decimal(row["range_high"])
        o, h, l, c = (Decimal(row[k]) for k in ("signal_open", "signal_high", "signal_low", "signal_close"))
        buy = low < o < high and l < low and low < c < high
        sell = low < o < high and h > high and low < c < high
        if buy == sell:
            failures.append(f"direction:{row['symbol']}:{row['session']}:{row['completion_offset']}")
        expected = "BUY" if buy else "SELL"
        if row["direction"] != expected:
            failures.append(f"side:{row['symbol']}:{row['session']}:{row['completion_offset']}")
        key = (row["issuer"], row["session"])
        if key in seen:
            failures.append(f"duplicate_attempt:{key}")
        seen.add(key)
        if row["reservation"] == "RESERVED":
            session_reserved[row["session"]] += 1
    for session, count in session_reserved.items():
        if count > 3:
            failures.append(f"slot_overflow:{session}")
    result = {
        "stage": "T12_INDEPENDENT_ORACLE",
        "status": "PASS" if not failures else "FAIL",
        "input_sha256": sha(LEDGER),
        "candidate_count": len(rows),
        "reserved_count": sum(x["reservation"] == "RESERVED" for x in rows),
        "duplicate_issuer_session_count": len(rows) - len(seen),
        "failures": failures[:100],
        "economic_test_run": "NO",
        "sealed_data_opened": "NO",
        "real_order_path_disabled": "YES",
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"T12_INDEPENDENT_ORACLE={result['status']}")
    print(f"T12_ARTIFACT_SHA256={sha(OUT)}")
    print("ECONOMIC_TEST_RUN=NO")
    print("SEALED_DATA_OPENED=NO")
    return 0 if not failures else 1


if __name__ == "__main__":
    raise SystemExit(main())
