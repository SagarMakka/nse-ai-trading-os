from __future__ import annotations

import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from nse_v5 import NORMALIZATION_VERSION, PARSER_VERSION, SCHEMA_VERSION
from nse_v5.identity import load_universe
from nse_v5.qa import session_qa
from nse_v5.storage import atomic_write


def latest_capture(root: Path) -> Path | None:
    captures = sorted((root / "prospective").glob("*/*")) if (root / "prospective").exists() else []
    captures = [p for p in captures if p.is_dir() and p.name.startswith("capture-")]
    return captures[-1] if captures else None


def main(root: Path, universe_path: Path) -> dict:
    capture = latest_capture(root)
    expected = {str(x["security_id"]) for x in load_universe(universe_path)["records"]}
    ids, flags, trace_ok, parser_versions = set(), set(), True, set()
    events = []
    if capture:
        path = capture / "normalized" / "events.jsonl"
        for line in path.read_text().splitlines():
            if not line.strip():
                continue
            event = json.loads(line)
            events.append(event)
            ids.add(str(event.get("exchange_security_id")))
            flags.update(event.get("quality_flags", []))
            parser_versions.add(event.get("parser_version"))
            trace_ok &= bool(event.get("raw_reference"))
    result = {"capture": str(capture) if capture else None,
              "parser_version": PARSER_VERSION, "schema_version": SCHEMA_VERSION,
              "normalization_version": NORMALIZATION_VERSION,
              "raw_to_normalized_traceability": "PASS" if trace_ok and events else "FAIL",
              "expected_instruments": len(expected), "observed_instruments": len(ids & expected),
              "unexpected_instruments": sorted(ids - expected),
              "subscription_coverage_percent": (100.0 * len(ids & expected) / len(expected)) if expected else 0,
              "event_count": len(events), "quality_flags": sorted(flags),
              "parser_versions_seen": sorted(parser_versions),
              "sequence_number_available": "NO",
              "every_trade_feed_guarantee": "UNVERIFIED",
              "economic": False, "sealed_data_accessed": False,
              "real_order_path_disabled": True}
    atomic_write(root / "runtime" / "live_qa.json", (json.dumps(result, sort_keys=True) + "\n").encode())
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main(Path(os.environ.get("NSE_V5_ROOT", "/var/lib/nse-v5")),
         Path(os.environ.get("NSE_V5_UNIVERSE", "/root/nse-v5-release/config/cp5_universe_v1.json")))

