import hashlib
import json
from pathlib import Path


REPO = Path(__file__).parents[1]


def _canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False).encode()


def _manifest():
    return json.loads((REPO / "reports" / "cp5-g3-f2-options-semantics-manifest-v3.json").read_text(encoding="utf-8"))


def test_v3_manifest_is_deterministic_and_preserves_firewall():
    manifest = _manifest()
    assert hashlib.sha256(_canonical(manifest["canonical_identity"])).hexdigest() == manifest["audit_hash"]
    identity = manifest["canonical_identity"]
    assert identity["underlying_security_id"] == 13
    assert identity["probe_execution_status"] == "AUTHENTICATED_READ_ONLY_STRUCTURAL_MATRIX"
    assert identity["authenticated_rollingoption_probes_sent"] == 564
    assert identity["post_cutoff_requests_sent"] == 0
    assert identity["schema_consistent"] is True
    assert identity["primary_code_0_failures"] == 144
    assert identity["g3_f2_information_feasibility"] == "PARTIAL"
    assert identity["research_grade_information_classes"] == []
    assert identity["sealed_final_state"] == "SEALED_LOCKED"
    assert identity["sealed_unseal_count"] == 0
    assert identity["sealed_economic_content_accessed"] is False
    assert identity["real_order_api_invoked"] is False


def test_v3_matrix_is_pre_cutoff_and_structural_only():
    identity = _manifest()["canonical_identity"]
    assert identity["pre_cutoff_end"] == "2026-07-09"
    assert identity["earliest_retrievable_pre_cutoff_date"] == "2021-10-11"
    assert identity["required_field_null_counts"] == 0
    assert identity["duplicate_timestamps"] == 0
    assert identity["historical_option_raw_timestamp_semantics"] == "INCONCLUSIVE"
    assert identity["historical_live_option_semantic_parity"] == "PARTIAL"
