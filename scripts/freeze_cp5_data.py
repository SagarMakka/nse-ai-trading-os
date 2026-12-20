from pathlib import Path
import json
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from nse_v2.cp5_freeze import freeze


def main() -> int:
    workspace = ROOT.parent
    manifest, report = freeze(
        workspace / "data" / "raw",
        workspace / "data" / "processed" / "raw_1min",
        workspace / "manifests" / "historical-transfer-manifest.json",
        workspace / "manifests" / "cp5-ingest-manifest-v2.json",
        workspace / "reports" / "cp5-data-quality-report-v2.json",
    )
    print(json.dumps({"dataset_manifest_hash_v2": manifest["dataset_manifest_hash_v2"], "parquet_total_bytes": manifest["parquet_total_bytes"], "raw_total_rows": manifest["raw_total_rows"]}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
