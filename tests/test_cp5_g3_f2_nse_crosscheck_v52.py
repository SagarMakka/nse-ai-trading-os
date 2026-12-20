import hashlib
import json
import zipfile
from pathlib import Path

from nse_v2.cp5_g3_f2_nse_crosscheck import (
    ORIGINAL_SAMPLE_DATE,
    REPLACEMENT_SAMPLE_DATE,
    SAMPLE_DATE_CORRECTION_RULE,
    canonical_json,
    identity_hash,
    probe_summary,
    read_official_archive,
)


REPO = Path(__file__).parents[1]


def test_holiday_correction_is_fixed_and_nonadaptive():
    config = json.loads((REPO / "config" / "cp5_g3_f2_nse_crosscheck_v52.json").read_text())
    assert ORIGINAL_SAMPLE_DATE == "2024-06-17"
    assert REPLACEMENT_SAMPLE_DATE == "2024-06-18"
    assert SAMPLE_DATE_CORRECTION_RULE == "FIRST_SUBSEQUENT_REGULAR_FO_TRADING_DAY"
    assert config["sample_date_correction_adaptive"] is False
    assert config["economic_information_used_to_select_replacement"] is False


def test_probe_summary_counts_only_structural_statuses():
    summary = probe_summary([{"items": [{"status": 200, "rows": 1}, {"status": 429, "rows": 0, "refreshed": False}]}])
    assert summary == {"attempted": 2, "successful": 1, "rate_limited": 1, "auth_refreshes": 0}


def test_archive_parser_uses_named_columns_and_filters_nifty_options(tmp_path):
    csv_text = (
        "INSTRUMENT,SYMBOL,EXPIRY_DT,STRIKE_PR,OPTION_TYP,OPEN,HIGH,LOW,CLOSE,SETTLE_PR,CONTRACTS,OPEN_INT,TIMESTAMP\n"
        "OPTIDX,NIFTY,18-JUN-2024,23500,CE,1,2,1,2,2,10,20,18-JUN-2024\n"
        "FUTIDX,NIFTY,18-JUN-2024,0,XX,1,2,1,2,2,10,20,18-JUN-2024\n"
    )
    path = tmp_path / "2024-06-18_FO_Bhavcopy.zip"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("fo18JUN2024bhav.csv", csv_text)
    result = read_official_archive(path, "18-JUN-2024")
    assert result["source_format"] == "LEGACY_BHAVCOPY"
    assert result["nifty_option_rows"] == 1


def test_identity_hash_is_canonical_and_deterministic():
    value = {"b": 2, "a": [True, "x"]}
    assert identity_hash(value) == hashlib.sha256(canonical_json(value)).hexdigest()
    assert identity_hash(value) == identity_hash({"a": [True, "x"], "b": 2})


def test_v52_manifest_identity_is_self_hashing_and_complete():
    manifest = json.loads((REPO / "reports" / "cp5-g3-f2-nse-crosscheck-manifest-v52.json").read_text())
    assert identity_hash(manifest["canonical_identity"]) == manifest["audit_hash"]
    assert manifest["canonical_identity"]["sample_dates"] == [
        "2022-06-15", "2023-06-15", "2024-06-18", "2025-06-16", "2026-07-06"
    ]
    assert manifest["canonical_identity"]["total_dhan_sample_contracts"] == 60
    assert manifest["canonical_identity"]["g3_f2_information_feasibility"] == "PARTIAL"
