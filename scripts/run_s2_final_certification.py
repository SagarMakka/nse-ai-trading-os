from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from nse_v2.v4_route_b_screen import (  # noqa: E402
    _candidate_signals,
    _execute,
    _metrics,
    _target_side_audit,
    assert_economic_access_allowed,
    load_corpus,
)


ROOT = Path(r"C:\NSE2-CP5")
REPO = Path(__file__).resolve().parents[1]
# Never overwrite the previously accepted 3,233-trade artifact.  This runner
# is now used only for the timestamp-unit-corrected recertification.
OUT = ROOT / "routeb_s2_timestampfixed_recertification.json"


def main() -> None:
    spec_hashes = assert_economic_access_allowed(REPO)
    frames, nifty, vix = load_corpus(ROOT)
    candidates = _candidate_signals(frames, nifty, vix, "S2")
    trades = _execute(frames, candidates, "S2")
    result = _metrics(trades, "S2", vix)
    result["signal_count"] = len(candidates)
    result["target_side_audit"] = _target_side_audit(frames, candidates, "S2")
    output = {"spec_hashes": spec_hashes, "result": result, "safety": {"sealed_access": False, "edge_proven": False, "paper_auto_ready": False, "auto_entry_hard_blocked": True, "real_order_path_disabled": True}}
    OUT.write_text(json.dumps(output, sort_keys=True, separators=(",", ":")), encoding="utf-8")
    print(json.dumps({"output": str(OUT), "trades": result["trades"], "active_sessions": result["active_sessions"], "corrected_lb": result["lower_bound_99_bps"]}, sort_keys=True))


if __name__ == "__main__":
    main()
