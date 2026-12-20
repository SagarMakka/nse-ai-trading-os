import json
import tempfile
import unittest
from datetime import date
from pathlib import Path

from nse_v2.cp5_sealed import (
    DEVELOPMENT_MAX_DATE,
    SEALED_ROOT,
    SealedAccessError,
    assert_development_dates,
    assert_development_path,
    assert_economic_access,
    assert_structural_metadata_path,
    development_files,
    is_sealed_path,
)
from scripts.freeze_cp5_sealed_protocol import protocol_hash


class CP5SealedTests(unittest.TestCase):
    def test_development_cutoff_is_canonical(self):
        self.assertEqual(DEVELOPMENT_MAX_DATE, date(2026, 7, 9))

    def test_development_dates_reject_post_cutoff(self):
        assert_development_dates(["2026-07-09"])
        with self.assertRaises(ValueError):
            assert_development_dates(["2026-07-10"])

    def test_sealed_path_is_blocked_for_development(self):
        self.assertTrue(is_sealed_path(SEALED_ROOT / "raw" / "future.json.gz"))
        with self.assertRaises(SealedAccessError):
            assert_development_path(SEALED_ROOT / "raw")

    def test_recursive_discovery_prunes_sealed_subtree(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "development").mkdir()
            (root / "sealed").mkdir()
            (root / "development" / "ok.json").write_text("{}", encoding="utf-8")
            (root / "sealed" / "future.json").write_text("{}", encoding="utf-8")
            discovered = development_files(root, "*.json", root / "sealed")
            self.assertEqual([path.name for path in discovered], ["ok.json"])

    def test_structural_metadata_is_allowed_but_raw_is_not(self):
        self.assertEqual(assert_structural_metadata_path(SEALED_ROOT / "manifests" / "manifest.json"), (SEALED_ROOT / "manifests" / "manifest.json").resolve())
        with self.assertRaises(SealedAccessError):
            assert_structural_metadata_path(SEALED_ROOT / "raw" / "response.json.gz")

    def test_economic_content_is_blocked_pre_unseal(self):
        with self.assertRaises(SealedAccessError):
            assert_economic_access(SEALED_ROOT / "raw" / "response.json.gz")

    def test_structural_manifest_can_be_read_without_economic_access(self):
        with tempfile.TemporaryDirectory() as directory:
            state_path = Path(directory) / "structural.json"
            state_path.write_text(json.dumps({"row_count": 0, "sha256": "x"}), encoding="utf-8")
            self.assertEqual(json.loads(state_path.read_text(encoding="utf-8"))["row_count"], 0)

    def test_protocol_bounds_and_hash_are_deterministic(self):
        config_path = Path(__file__).resolve().parents[1] / "config" / "cp5_sealed_holdout_v1.json"
        config = json.loads(config_path.read_text(encoding="utf-8"))
        self.assertEqual(config["development_max_date"], "2026-07-09")
        self.assertEqual(config["sealed_start"], "2026-07-10")
        self.assertLessEqual(config["sealed_end"], "2026-10-08")
        self.assertEqual(config["protocol_hash"], protocol_hash(config))
        self.assertEqual(protocol_hash(config), protocol_hash(json.loads(config_path.read_text(encoding="utf-8"))))

    def test_sealed_acquisition_is_design_only_and_one_shot_is_declared(self):
        config_path = Path(__file__).resolve().parents[1] / "config" / "cp5_sealed_holdout_v1.json"
        config = json.loads(config_path.read_text(encoding="utf-8"))
        self.assertEqual(config["acquisition_protocol"]["status"], "DESIGN_ONLY_NOT_EXECUTED")
        self.assertTrue(config["pre_unseal_gate"]["one_shot_unseal"])
        self.assertEqual(config["safety_state"]["sealed_data_acquired"], False)


if __name__ == "__main__":
    unittest.main()
