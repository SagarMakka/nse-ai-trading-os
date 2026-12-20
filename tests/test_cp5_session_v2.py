import json
import unittest
from datetime import date, datetime, time
from pathlib import Path

from nse_v2.cp5_sealed import SEALED_ROOT_V2, SealedAccessError, assert_development_path, is_sealed_path
from nse_v2.cp5_session_v2 import (
    CAS_AUCTION_END,
    CAS_AUCTION_START,
    CAS_EFFECTIVE_DATE,
    COMMON_CANONICAL_END,
    COMMON_EXPECTED_BARS,
    HORIZONS_MINUTES,
    canonical_grid,
    expected_bars_for,
    is_cas_auction_timestamp,
    latest_common_decision_time,
    raw_grid,
    regime_for,
)


class CP5SessionV2Tests(unittest.TestCase):
    def test_cas_boundary_is_exact(self):
        self.assertEqual(regime_for(date(2026, 8, 2), True), "REGIME_PRE_CAS")
        self.assertEqual(regime_for(date(2026, 8, 3), True), "REGIME_CAS_ELIGIBLE")

    def test_cas_and_non_cas_expected_grids(self):
        self.assertEqual(expected_bars_for(date(2026, 7, 31), True), 375)
        self.assertEqual(expected_bars_for(CAS_EFFECTIVE_DATE, True), 360)
        self.assertEqual(expected_bars_for(CAS_EFFECTIVE_DATE, False), 375)
        self.assertEqual(len(raw_grid(CAS_EFFECTIVE_DATE, True)), 360)
        self.assertEqual(raw_grid(CAS_EFFECTIVE_DATE, True)[-1].time(), time(15, 14))
        self.assertEqual(canonical_grid(CAS_EFFECTIVE_DATE, True)[0].time(), time(9, 16))
        self.assertEqual(canonical_grid(CAS_EFFECTIVE_DATE, True)[-1].time(), COMMON_CANONICAL_END)

    def test_cas_auction_is_separate(self):
        self.assertTrue(is_cas_auction_timestamp(datetime(2026, 8, 3, 15, 15)))
        self.assertTrue(is_cas_auction_timestamp(datetime(2026, 8, 3, 15, 34)))
        self.assertFalse(is_cas_auction_timestamp(datetime(2026, 8, 3, 15, 35)))
        self.assertEqual(COMMON_EXPECTED_BARS, 360)
        self.assertEqual(CAS_AUCTION_START, time(15, 15))
        self.assertEqual(CAS_AUCTION_END, time(15, 35))

    def test_horizon_eligibility_cannot_cross_common_session_end(self):
        expected = {5: time(15, 10), 15: time(15, 0), 30: time(14, 45), 60: time(14, 15)}
        self.assertEqual(set(HORIZONS_MINUTES), set(expected))
        for horizon, latest in expected.items():
            self.assertEqual(latest_common_decision_time(horizon), latest)
            self.assertLessEqual((datetime.combine(date(2026, 8, 3), latest).minute), 59)

    def test_protocol_hash_is_deterministic(self):
        path = Path(__file__).resolve().parents[1] / "config" / "cp5_sealed_holdout_v2.json"
        config = json.loads(path.read_text(encoding="utf-8"))
        import hashlib
        canonical = json.dumps({k: v for k, v in config.items() if k != "protocol_hash"}, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()
        self.assertEqual(config["protocol_hash"], hashlib.sha256(canonical).hexdigest())

    def test_v2_sealed_root_is_blocked(self):
        self.assertTrue(is_sealed_path(SEALED_ROOT_V2 / "raw" / "future.json.gz"))
        with self.assertRaises(SealedAccessError):
            assert_development_path(SEALED_ROOT_V2 / "raw")


if __name__ == "__main__":
    unittest.main()
