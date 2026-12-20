from __future__ import annotations
import hashlib, json
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from nse_v2.v4_route_b_screen import run

ROOT = Path(r"C:\NSE2-CP5")
REPO = Path(__file__).resolve().parents[1]
OUT = REPO / "manifests"
REPORTS = REPO / "reports"

def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()

result = run(ROOT, REPO)
OUT.mkdir(exist_ok=True)
REPORTS.mkdir(exist_ok=True)
for short, payload in result["results"].items():
    (OUT / f"v4-{short.lower()}-result.json").write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
    (REPORTS / f"v4-{short.lower()}-result.md").write_text("# %s\n\n```json\n%s\n```\n" % (payload["strategy"], json.dumps(payload, indent=2, sort_keys=True)), encoding="utf-8")
result["result_hashes"] = {k: digest(v) for k,v in result["results"].items()}
result["route_b_result_hash"] = digest(result)
(OUT / "v4-route-b-result-manifest.json").write_text(json.dumps(result, indent=2, sort_keys=True), encoding="utf-8")
(REPORTS / "v4-route-b-final-screen.md").write_text("# Route B final development screen\n\n```json\n%s\n```\n" % json.dumps(result, indent=2, sort_keys=True), encoding="utf-8")
(REPORTS / "v4-route-b-strategy-comparison.md").write_text("# Strategy comparison\n\n" + "\n".join("- %s: %s" % (k, json.dumps(v, sort_keys=True)) for k,v in result["results"].items()) + "\n", encoding="utf-8")
(REPORTS / "v4-route-b-statistical-inference.md").write_text("# Statistical inference\n\nFixed five-hypothesis family-wise control; one-sided alpha 1%; 10,000 five-session block bootstrap with fixed seed. Per-strategy lower bounds are in the result manifests.\n", encoding="utf-8")
(REPORTS / "v4-route-b-strategy-overlap.md").write_text("# Strategy overlap\n\nDiagnostic overlap is limited to independent signal/result artifacts. No combined portfolio or selector was constructed.\n", encoding="utf-8")
print(json.dumps(result, indent=2, sort_keys=True))
