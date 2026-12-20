import hashlib
import json
from pathlib import Path


REPO = Path(__file__).parents[1]


def _canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False).encode()


def test_gateway_resumption_manifest_is_deterministic_and_preserves_predecessor():
    manifest = json.loads((REPO / "reports" / "cp5-g3-f2-options-semantics-manifest-v2.json").read_text(encoding="utf-8"))
    identity = manifest["canonical_identity"]
    assert hashlib.sha256(_canonical(identity)).hexdigest() == manifest["audit_hash"]
    assert identity["prior_audit_hash"] == "ef5b513f91029bec4f5695e2e36e70a8a1af5d97c4ca9d3fcafdc73b24f5e8c1"
    assert identity["prior_audit_commit"] == "5e6e8c0a038fa7568a71a021ef7278c4b280943d"
    assert identity["corrected_interim_classification"] == "INCONCLUSIVE_NETWORK_BLOCKED"
    assert identity["authenticated_rollingoption_probes_sent"] == 0
    assert identity["g3_f2_information_feasibility"] == "INCONCLUSIVE_NETWORK_BLOCKED"


def test_gateway_resumption_is_fail_safe():
    manifest = json.loads((REPO / "reports" / "cp5-g3-f2-options-semantics-manifest-v2.json").read_text(encoding="utf-8"))
    identity = manifest["canonical_identity"]
    assert identity["tcp_connectivity"] == "FAIL_TIMEOUT_OR_REFUSED"
    assert identity["ssh_batchmode_auth"] == "NOT_RUN_TCP_UNAVAILABLE"
    assert identity["dhan_profile_validation"] == "NOT_RUN_TCP_UNAVAILABLE"
    assert identity["sealed_final_state"] == "SEALED_LOCKED"
    assert identity["sealed_unseal_count"] == 0
    assert identity["sealed_economic_content_accessed"] is False
    assert identity["post_cutoff_data_used"] is False
    assert identity["vps_production_source_modified"] is False
    assert identity["vps_runtime_modified"] is False
    assert identity["real_order_api_invoked"] is False
