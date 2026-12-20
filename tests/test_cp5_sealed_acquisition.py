import json
import unittest
from pathlib import Path

from scripts.acquire_cp5_sealed import (
    SEALED_END,
    SEALED_START,
    structural_payload_summary,
    planned_windows,
)
from scripts.acquire_cp5_corpus import worker_source


class CP5SealedAcquisitionTests(unittest.TestCase):
    def test_windows_are_exactly_inside_frozen_bounds(self):
        windows = planned_windows()
        self.assertEqual(len(windows), 91)
        self.assertEqual(windows[0]["from_date"], "2026-07-10")
        self.assertEqual(windows[-1]["to_date"], "2026-10-08")
        self.assertTrue(all(SEALED_START.isoformat() <= item["from_date"] <= item["to_date"] <= SEALED_END.isoformat() for item in windows))

    def test_structural_summary_excludes_economic_values(self):
        item = {"symbol": "AAA", "from_date": "2026-07-10", "to_date": "2026-07-10"}
        payload = {
            "timestamp": [1783646100, 1783646160],
            "open": [1, 1], "high": [1, 1], "low": [1, 1], "close": [1, 1], "volume": [1, 1],
        }
        summary = structural_payload_summary(item, payload)
        self.assertEqual(summary["row_count"], 2)
        self.assertNotIn("open", summary)
        self.assertNotIn("close", summary)
        self.assertNotIn("volume", summary)

    def test_out_of_range_timestamp_is_rejected(self):
        item = {"symbol": "AAA", "from_date": "2026-07-10", "to_date": "2026-10-08"}
        payload = {"timestamp": [1783382400], "open": [1], "high": [1], "low": [1], "close": [1], "volume": [1]}
        with self.assertRaises(RuntimeError):
            structural_payload_summary(item, payload)

    def test_protocol_config_stays_design_compatible(self):
        path = Path(__file__).resolve().parents[1] / "config" / "cp5_sealed_holdout_v1.json"
        config = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(config["acquisition_protocol"]["status"], "DESIGN_ONLY_NOT_EXECUTED")
        self.assertEqual(config["sealed_start"], "2026-07-10")
        self.assertEqual(config["sealed_end"], "2026-10-08")

    def test_dhan_worker_requests_explicit_one_minute_interval(self):
        self.assertIn('"interval": "1"', worker_source())


if __name__ == "__main__":
    unittest.main()
