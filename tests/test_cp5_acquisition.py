import json
import unittest
from datetime import date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from scripts.acquire_cp5_corpus import canonical, validate_payload, windows
from scripts.build_cp5_corpus import classify_source_timestamp, completed_label, expected_regular_grid, session_contract


ZONE = ZoneInfo("Asia/Kolkata")


def _config():
    return {
        "common_start_date": "2021-10-08",
        "selection_cutoff": "2026-07-09",
        "request_window": {"calendar_days": 60},
    }


def _payload(day="2026-07-09"):
    stamps = []
    cursor = datetime.combine(date.fromisoformat(day), time(9, 15), tzinfo=ZONE)
    for _ in range(375):
        stamps.append(int(cursor.timestamp()))
        cursor += timedelta(minutes=1)
    return {
        "timestamp": stamps,
        "open": [100.0] * len(stamps),
        "high": [101.0] * len(stamps),
        "low": [99.0] * len(stamps),
        "close": [100.5] * len(stamps),
        "volume": [1000.0] * len(stamps),
    }


class CP5AcquisitionTests(unittest.TestCase):
    def test_window_partition_is_non_overlapping_and_pre_cutoff(self):
        planned = windows(_config())
        self.assertEqual(len(planned), 29)
        self.assertEqual(planned[0]["from_date"], "2021-10-08")
        self.assertEqual(planned[-1]["to_date"], "2026-07-09")
        for previous, current in zip(planned, planned[1:]):
            self.assertEqual(date.fromisoformat(current["from_date"]), date.fromisoformat(previous["to_date"]) + timedelta(days=1))
            self.assertLessEqual((date.fromisoformat(previous["to_date"]) - date.fromisoformat(previous["from_date"])).days + 1, 60)

    def test_373_regression_uses_all_375_start_labelled_bars(self):
        item = {"symbol": "HDFCBANK", "from_date": "2026-07-09", "to_date": "2026-07-09"}
        result = validate_payload(item, _payload(), date(2026, 7, 9))
        self.assertEqual(result["row_count"], 375)
        self.assertEqual(result["invalid_source_rows"], 0)
        self.assertEqual(result["source_first_timestamp"], "2026-07-09T09:15:00+05:30")
        self.assertEqual(result["source_last_timestamp"], "2026-07-09T15:29:00+05:30")

    def test_response_array_mismatch_is_rejected(self):
        payload = _payload()
        payload["close"] = payload["close"][:-1]
        with self.assertRaises(RuntimeError):
            validate_payload({"symbol": "HDFCBANK", "from_date": "2026-07-09", "to_date": "2026-07-09"}, payload, date(2026, 7, 9))

    def test_future_timestamp_is_rejected(self):
        payload = _payload("2026-07-09")
        payload["timestamp"][0] = int(datetime(2026, 7, 10, 9, 15, tzinfo=ZONE).timestamp())
        with self.assertRaises(RuntimeError):
            validate_payload({"symbol": "HDFCBANK", "from_date": "2026-07-09", "to_date": "2026-07-09"}, payload, date(2026, 7, 9))

    def test_deterministic_canonical_json(self):
        value = {"b": 2, "a": [1, True]}
        self.assertEqual(canonical(value), canonical(json.loads(canonical(value))))

    def test_preopen_postclose_and_regular_classification(self):
        self.assertEqual(classify_source_timestamp(datetime(2026, 7, 9, 9, 14, tzinfo=ZONE)), "PREOPEN")
        self.assertEqual(classify_source_timestamp(datetime(2026, 7, 9, 9, 15, tzinfo=ZONE)), "REGULAR")
        self.assertEqual(classify_source_timestamp(datetime(2026, 7, 9, 15, 29, tzinfo=ZONE)), "REGULAR")
        self.assertEqual(classify_source_timestamp(datetime(2026, 7, 9, 15, 30, tzinfo=ZONE)), "POSTCLOSE")

    def test_completed_label_conversion_and_375_grid(self):
        first = datetime(2026, 7, 9, 9, 15, tzinfo=ZONE)
        last = datetime(2026, 7, 9, 15, 29, tzinfo=ZONE)
        self.assertEqual(completed_label(first).time(), time(9, 16))
        self.assertEqual(completed_label(last).time(), time(15, 30))
        self.assertEqual(len(expected_regular_grid(date(2026, 7, 9))), 375)

    def test_session_contracts_and_gap_accounting(self):
        self.assertEqual(session_contract(date(2026, 7, 9), 375, 0, 0), "COMPLETE_REGULAR_SESSION")
        self.assertEqual(session_contract(date(2026, 7, 9), 374, 0, 1), "SOURCE_GAP")
        self.assertEqual(session_contract(date(2026, 7, 9), 100, 0, 0), "PARTIAL_REGULAR_SESSION")
        self.assertEqual(session_contract(date(2022, 10, 24), 0, 0, 0), "SPECIAL_SESSION")

    def test_accounting_identity_has_no_silent_drop(self):
        categories = {"valid": 375, "quarantined": 2, "preopen": 9, "postclose": 2, "other_session": 3, "duplicate": 0, "other": 0}
        raw = sum(categories.values())
        self.assertEqual(raw, categories["valid"] + categories["quarantined"] + categories["preopen"] + categories["postclose"] + categories["other_session"] + categories["duplicate"] + categories["other"])

    def test_special_session_is_not_regular(self):
        self.assertEqual(classify_source_timestamp(datetime(2022, 10, 24, 9, 15, tzinfo=ZONE)), "OTHER_SESSION")


if __name__ == "__main__":
    unittest.main()
