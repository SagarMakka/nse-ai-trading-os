import hashlib
import json
from pathlib import Path


REPO = Path(__file__).parents[1]
MANIFEST = REPO / "reports" / "cp5-g3-f2-options-semantics-manifest-v4.json"


def _canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False).encode()


def _manifest():
    return json.loads(MANIFEST.read_text(encoding="utf-8"))


def test_v4_manifest_identity_is_deterministic_and_firewalled():
    manifest = _manifest()
    assert hashlib.sha256(_canonical(manifest["canonical_identity"])).hexdigest() == manifest["audit_hash"]
    identity = manifest["canonical_identity"]
    assert identity["corrected_expiry_code_mapping"] == "1_NEAR__2_NEXT__3_FAR"
    assert identity["expiry_code_zero_policy"].startswith("INVALID_FOR_THIS_ENDPOINT")
    assert identity["dhan_profile_validation"] == "PASS"
    assert identity["dhan_auth_refresh_count"] == 0
    assert identity["schema_consistent"] is True
    assert identity["post_cutoff_requests_sent"] == 0
    assert identity["g3_f2_information_feasibility"] == "PARTIAL"
    assert identity["research_grade_information_classes"] == []
    assert identity["sealed_final_state"] == "SEALED_LOCKED"
    assert identity["sealed_unseal_count"] == 0
    assert identity["sealed_economic_content_accessed"] is False
    assert identity["real_order_api_invoked"] is False


def test_v4_structural_falsification_results_are_fail_closed():
    identity = _manifest()["canonical_identity"]
    timestamp = identity["timestamp_aggregation_test"]
    assert timestamp["start_match_count"] == 132
    assert timestamp["end_match_count"] == 0
    assert timestamp["conservative_lag_safety"] == "YES"
    atm = identity["atm_transition_test"]
    assert atm["transitions_tested"] == 89
    assert atm["early_transitions"] == 0
    assert atm["future_information_required"] == "INCONCLUSIVE"
    assert identity["expirycode_point_in_time_safe"] == "PARTIAL"
    assert identity["authoritative_nse_sample_calendar"].startswith("FAIL")
    assert identity["nse_contract_existence_parity"] == "UNVERIFIED"
    assert identity["nse_eod_oi_scale_parity"] == "UNVERIFIED"
    assert identity["nse_daily_volume_scale_parity"] == "UNVERIFIED"


def test_v4_scope_does_not_create_hypothesis_or_model():
    identity = _manifest()["canonical_identity"]
    assert identity["g3_f2_hypothesis_exists"] is False
    assert identity["g3_f2_model_exists"] is False
    assert identity["g3_f2_results_exist"] is False
    assert identity["pre_cutoff_end"] == "2026-07-09"
