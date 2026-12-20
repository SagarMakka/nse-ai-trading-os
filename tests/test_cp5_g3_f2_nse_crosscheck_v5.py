import hashlib
import json
from pathlib import Path


REPO = Path(__file__).parents[1]


def _canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False).encode()


def _manifest():
    return json.loads((REPO / "reports" / "cp5-g3-f2-nse-crosscheck-manifest-v5.json").read_text(encoding="utf-8"))


def test_v5_blocked_boundary_is_deterministic_and_fail_closed():
    manifest = _manifest()
    assert hashlib.sha256(_canonical(manifest["canonical_identity"])).hexdigest() == manifest["audit_hash"]
    identity = manifest["canonical_identity"]
    assert identity["nse_authoritative_record_retrieval"] == "BLOCKED"
    assert identity["authoritative_sample_expiry_calendar"] == "BLOCKED"
    assert identity["nse_contract_existence_parity"] == "UNVERIFIED"
    assert identity["nse_eod_oi_scale_parity"] == "UNVERIFIED"
    assert identity["nse_daily_volume_scale_parity"] == "UNVERIFIED"
    assert identity["g3_f2_information_feasibility"] == "PARTIAL"


def test_v5_does_not_convert_unqueried_samples_into_negative_matches():
    identity = _manifest()["canonical_identity"]
    assert identity["total_dhan_sample_contracts"] == 0
    assert identity["nse_exact_contract_matches"] == 0
    assert identity["nse_no_matches"] == 0
    assert identity["nse_ambiguous_multi_expiry_matches"] == 0
    assert identity["sample_dates_all_pre_cutoff"] is True
    assert identity["post_cutoff_data_used"] is False


def test_v5_preserves_firewall_and_no_model_scope():
    identity = _manifest()["canonical_identity"]
    assert identity["g3_f2_hypothesis_exists"] is False
    assert identity["g3_f2_model_exists"] is False
    assert identity["g3_f2_results_exist"] is False
    assert identity["sealed_final_state"] == "SEALED_LOCKED"
    assert identity["sealed_unseal_count"] == 0
    assert identity["sealed_economic_content_accessed"] is False
    assert identity["real_order_api_invoked"] is False
