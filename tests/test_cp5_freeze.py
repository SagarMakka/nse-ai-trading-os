import gzip
import json
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path

import pyarrow.parquet as pq

from nse_v2.cp5_freeze import _gap_events, _parquet_from_jsonl, classify_calendar_day
from nse_v2.data_foundation import SESSION_END, SESSION_START, TIMEZONE


class CP5FreezeTests(unittest.TestCase):
    def test_calendar_classification_is_fail_closed_and_special_first(self):
        self.assertEqual(classify_calendar_day(date(2021, 7, 21), False), "OFFICIAL_NSE_HOLIDAY")
        self.assertEqual(classify_calendar_day(date(2024, 1, 22), False), "KNOWN_MARKET_CLOSURE")
        self.assertEqual(classify_calendar_day(date(2021, 8, 7), True), "SPECIAL_SESSION")
        self.assertEqual(classify_calendar_day(date(2021, 7, 2), False), "UNEXPLAINED_EXCHANGE_WIDE_ABSENCE")

    def test_gap_audit_distinguishes_isolated_and_consecutive(self):
        stamps = [
            datetime.fromisoformat("2026-01-02T09:16:00+05:30"),
            datetime.fromisoformat("2026-01-02T09:18:00+05:30"),
            datetime.fromisoformat("2026-01-02T09:22:00+05:30"),
        ]
        events = _gap_events(stamps, "AAA")
        self.assertEqual([event["missing_minutes"] for event in events], [1, 3])

    def test_timestamp_convention_is_explicit(self):
        self.assertEqual(SESSION_START.isoformat(), "09:16:00")
        self.assertEqual(SESSION_END.isoformat(), "15:30:00")
        stamp = datetime.fromisoformat("2026-01-02T09:16:00+05:30")
        self.assertEqual(stamp.utcoffset().total_seconds(), 19800)
        self.assertEqual(TIMEZONE, "Asia/Kolkata")

    def test_parquet_round_trip_schema_and_rows(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "AAA.jsonl.gz"
            record = {
                "symbol": "AAA",
                "timestamp": "2026-01-02T09:16:00+05:30",
                "open": 10.0,
                "high": 11.0,
                "low": 9.0,
                "close": 10.5,
                "volume": 100.0,
                "session_class": "REGULAR_SESSION_CANDIDATE",
            }
            with gzip.open(source, "wt", encoding="utf-8") as handle:
                handle.write(json.dumps(record, sort_keys=True) + "\n")
            target = root / "AAA.parquet"
            self.assertEqual(_parquet_from_jsonl(source, target), 1)
            table = pq.read_table(target)
            self.assertEqual(table.num_rows, 1)
            self.assertEqual(table.schema.names, ["symbol", "timestamp", "open", "high", "low", "close", "volume", "session_class"])
            self.assertEqual(str(table.schema.field("timestamp").type), "timestamp[us, tz=Asia/Kolkata]")


if __name__ == "__main__":
    unittest.main()
