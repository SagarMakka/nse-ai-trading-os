import json

from scripts.process_dhan_boundary_observation import process


def test_empty_boundary_capture_is_non_economic_and_unproven(tmp_path):
    result = process(tmp_path)
    assert result["boundary_sample_count"] == 0
    assert result["every_trade_documented_guarantee"] == "UNVERIFIED_OR_NO_DOCUMENTED_GUARANTEE"
    assert result["live_first_trade_provability"] == "UNPROVEN"
    assert result["economic_test_run"] == "NO"


def test_processor_counts_semantics_only_rows(tmp_path):
    (tmp_path / "decoded-ticker.jsonl").write_text(
        json.dumps({"first_packet_equals_final_open": True, "ltt_before_boundary": False, "duplicate_ltt": False, "reconnect_affected": False, "missing_boundary": False}) + "\n"
        + json.dumps({"first_packet_equals_final_open": False, "ltt_before_boundary": True, "duplicate_ltt": True, "reconnect_affected": True, "missing_boundary": False}) + "\n",
        encoding="utf-8",
    )
    result = process(tmp_path)
    assert result["boundary_sample_count"] == 2
    assert result["first_packet_equals_final_open_count"] == 1
    assert result["ltt_before_boundary_count"] == 1
    assert result["duplicate_ltt_count"] == 1
    assert result["reconnect_affected_boundaries"] == 1
