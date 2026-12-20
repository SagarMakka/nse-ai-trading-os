from pathlib import Path
import json
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from nse_v2.data_foundation import ingest, write_outputs


def main() -> int:
    workspace = ROOT.parent
    manifest, report = ingest(
        workspace / "data" / "raw",
        workspace / "data" / "processed" / "raw_1min",
        workspace / "manifests" / "historical-transfer-manifest.json",
    )
    write_outputs(
        manifest,
        report,
        workspace / "manifests" / "cp5-ingest-manifest.json",
        workspace / "reports" / "cp5-data-quality-report.json",
    )
    print(json.dumps({
        "dataset_manifest_hash": manifest["dataset_manifest_hash"],
        "raw_total_rows": manifest["raw_total_rows"],
        "normalized_rows": manifest["normalized_rows"],
        "normalized_total_bytes": manifest["normalized_total_bytes"],
    }, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
