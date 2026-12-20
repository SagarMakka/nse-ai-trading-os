from __future__ import annotations

import json
import sys
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from nse_v2.v4_route_b_screen import run

ROOT = Path(r"C:\NSE2-CP5")
REPO = Path(__file__).resolve().parents[1]
OUT = ROOT / "routeb_repaired_checkpoint.json"
FINAL = ROOT / "routeb_repaired_run.json"
ERROR = ROOT / "routeb_repaired_error.log"

try:
    result = run(ROOT, REPO, OUT)
    tmp = FINAL.with_suffix(".tmp")
    tmp.write_text(json.dumps(result, sort_keys=True, separators=(",", ":")), encoding="utf-8")
    tmp.replace(FINAL)
except BaseException:
    ERROR.write_text(traceback.format_exc(), encoding="utf-8")
    raise
