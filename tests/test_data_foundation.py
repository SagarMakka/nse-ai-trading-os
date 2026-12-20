import hashlib
import gzip
import json
import tempfile
import unittest
from pathlib import Path

from nse_v2.data_foundation import ingest, verify_transfer_manifest


HEADER = "symbol,date,time,open,high,low,close,volume\n"


def _write_fixture(root: Path, name: str, rows: str) -> Path:
    path = root / f"{name}.csv"
    path.write_text(HEADER + rows, encoding="utf-8", newline="")
    return path


class DataFoundationTests(unittest.TestCase):
    def test_ingest_is_deterministic_and_raw_is_immutable(self):
        with tempfile.TemporaryDirectory() as directory:
            tmp_path = Path(directory)
            raw = tmp_path / "raw"
            raw.mkdir()
            source = _write_fixture(raw, "AAA", "AAA,2026-01-02,09:16:00,10,11,9,10.5,100\nAAA,2026-01-02,09:17:00,10.5,11.5,10,11,110\n")
            before = hashlib.sha256(source.read_bytes()).hexdigest()
            first, first_report = ingest(raw, tmp_path / "out1")
            second, second_report = ingest(raw, tmp_path / "out2")
            self.assertEqual(first["dataset_manifest_hash"], second["dataset_manifest_hash"])
            self.assertEqual(first_report, second_report)
            self.assertEqual((tmp_path / "out1" / "AAA.jsonl.gz").read_bytes(), (tmp_path / "out2" / "AAA.jsonl.gz").read_bytes())
            self.assertEqual(hashlib.sha256(source.read_bytes()).hexdigest(), before)

    def test_invalid_rows_fail_closed_without_repair(self):
        with tempfile.TemporaryDirectory() as directory:
            tmp_path = Path(directory)
            raw = tmp_path / "raw"
            raw.mkdir()
            _write_fixture(raw, "AAA", "AAA,2026-01-02,09:16:00,10,8,9,10,100\nAAA,2026-01-02,09:17:00,10,11,9,10,-1\nAAA,2026-01-02,09:18:00,10,11,9,10,100\n")
            manifest, report = ingest(raw, tmp_path / "out")
            self.assertEqual(report["null_or_invalid_rows"], 2)
            self.assertEqual(report["error_categories"]["AAA"]["HIGH_BELOW_LOW"], 1)
            self.assertEqual(report["error_categories"]["AAA"]["NEGATIVE_VOLUME"], 1)
            self.assertEqual(manifest["normalized_rows"], 1)

    def test_duplicate_timestamp_policy_is_explicit(self):
        with tempfile.TemporaryDirectory() as directory:
            tmp_path = Path(directory)
            raw = tmp_path / "raw"
            raw.mkdir()
            _write_fixture(raw, "AAA", "AAA,2026-01-02,09:16:00,10,11,9,10,100\nAAA,2026-01-02,09:16:00,10,11,9,10,100\nAAA,2026-01-02,09:17:00,10,11,9,10,100\n")
            manifest, report = ingest(raw, tmp_path / "out")
            self.assertEqual(report["duplicate_rows"], 1)
            self.assertEqual(report["duplicate_timestamps"], 1)
            self.assertEqual(manifest["normalized_rows"], 1)
            self.assertEqual(manifest["duplicate_policy"], "exclude-all-rows-at-duplicated-timestamps")

    def test_malformed_schema_is_reported(self):
        with tempfile.TemporaryDirectory() as directory:
            tmp_path = Path(directory)
            raw = tmp_path / "raw"
            raw.mkdir()
            (raw / "AAA.csv").write_text("symbol,date,time,open\nAAA,2026-01-02,09:16:00,10\n", encoding="utf-8")
            manifest, report = ingest(raw, tmp_path / "out")
            self.assertEqual(report["null_or_invalid_rows"], 1)
            self.assertEqual(report["error_categories"]["AAA"]["UNEXPECTED_HEADER"], 1)
            self.assertEqual(manifest["normalized_rows"], 0)

    def test_transfer_hash_and_no_future_fields(self):
        with tempfile.TemporaryDirectory() as directory:
            tmp_path = Path(directory)
            raw = tmp_path / "raw"
            raw.mkdir()
            source = _write_fixture(raw, "AAA", "AAA,2026-01-02,09:16:00,10,11,9,10,100\n")
            digest = hashlib.sha256(source.read_bytes()).hexdigest()
            transfer = tmp_path / "transfer.json"
            transfer.write_text(json.dumps({"files": [{"local_path": "C:/data/AAA.csv", "source_path": "/source/AAA.csv", "bytes": source.stat().st_size, "sha256": digest}]}), encoding="utf-8")
            verified = verify_transfer_manifest(raw, transfer)
            self.assertTrue(verified[0]["verified"])
            ingest(raw, tmp_path / "out")
            with gzip.open(tmp_path / "out" / "AAA.jsonl.gz", "rt", encoding="utf-8") as handle:
                record = json.loads(handle.readline())
            self.assertEqual(record["session_class"], "REGULAR_SESSION_CANDIDATE")
            self.assertFalse(any("future" in key.lower() or "target" in key.lower() or "label" in key.lower() for key in record))


if __name__ == "__main__":
    unittest.main()
