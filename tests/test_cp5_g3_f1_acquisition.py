from datetime import date, datetime
import json

import pytest

from scripts import acquire_cp5_g3_f1 as acquisition


def _payload(timestamps):
    values = [1.0] * len(timestamps)
    return {"open": values, "high": values, "low": values, "close": values, "volume": values, "timestamp": timestamps}


def test_exact_chunk_plan_and_mappings():
    assert len(acquisition.chunk_plan()) == 20
    assert acquisition.SERIES["NIFTY50"]["security_id"] == "13"
    assert acquisition.SERIES["INDIA_VIX"]["security_id"] == "21"
    assert all(item["to_date"] <= "2026-07-09" for item in acquisition.chunk_plan())


def test_source_date_bound_and_timestamp_order_fail_closed():
    item = {"series": "NIFTY50", "security_id": "13", "from_date": "2026-07-09", "to_date": "2026-07-09"}
    with pytest.raises(RuntimeError):
        acquisition.validate_payload(item, _payload([1783646100]))
    with pytest.raises(RuntimeError):
        acquisition.validate_payload(item, _payload([1783597500, 1783597200]))


def test_duplicate_rows_are_reported_not_repaired():
    item = {"series": "NIFTY50", "security_id": "13", "from_date": "2024-06-03", "to_date": "2024-06-03"}
    payload = _payload([1717386300, 1717386300])
    result = acquisition.validate_payload(item, payload)
    assert result["duplicate_rows"] == 1
    assert result["row_count"] == 2


def test_verified_chunk_requires_file_size_hash_and_validation(monkeypatch, tmp_path):
    monkeypatch.setattr(acquisition, "RAW_ROOT", tmp_path)
    item = {"series": "NIFTY50", "from_date": "2024-06-03", "to_date": "2024-06-03", "state": "VERIFIED", "bytes": 3, "sha256": acquisition.sha256_bytes(b"abc"), "validation": {"schema_valid": True}}
    path = acquisition.raw_path(item)
    path.parent.mkdir(parents=True)
    path.write_bytes(b"abc")
    assert acquisition.existing_verified(item) is True
    path.write_bytes(b"bad")
    assert acquisition.existing_verified(item) is False


def test_common_eligibility_fails_when_one_series_is_missing_without_fill():
    day = date(2024, 6, 3)
    grid = acquisition.expected_grid(day, acquisition.MODEL_ELIGIBLE_SOURCE_END)
    all_stamps = set(grid)
    missing_one = all_stamps - {next(iter(all_stamps))}
    result = acquisition.common_eligibility_grid(all_stamps, missing_one, {day})
    assert result["total_common_eligible_timestamps"] == len(all_stamps) - 1
    assert result["total_ineligible_timestamps"] == 1
    assert result["ineligibility_reason_counts"]["india_vix_missing"] == 1


def test_live_parity_matrix_and_deterministic_manifest_identity():
    matrix = acquisition.live_parity_matrix()
    assert len(matrix) == 16
    assert {row["prospectively_recreatable"] for row in matrix} == {"YES"}
    payload = {"chunks": [{"path": "a", "sha256": "b"}], "quality": {"NIFTY50": {"rows": 1}}}
    assert acquisition.sha256_bytes(acquisition.canonical(payload)) == acquisition.sha256_bytes(acquisition.canonical(json.loads(json.dumps(payload))))


def test_protocol_forbids_forward_fill_interpolation_and_post_cutoff():
    config = json.loads((acquisition.CONFIG_PATH).read_text(encoding="utf-8"))
    policy = config["source_contract"]["missingness_policy"]
    assert "no forward fill" in policy
    assert "interpolation" in policy
    assert config["acquisition_protocol"]["post_cutoff_request"].endswith("2026-07-09")
