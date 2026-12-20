import hashlib
import json
from pathlib import Path


REPO = Path(__file__).parents[1]


def _canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False).encode()


def _manifest():
    return json.loads((REPO / "reports" / "cp5-g3-f2-options-semantics-manifest.json").read_text(encoding="utf-8"))


def test_options_audit_manifest_is_deterministic_and_fail_closed():
    manifest = _manifest()
    assert hashlib.sha256(_canonical(manifest["canonical_identity"])).hexdigest() == manifest["audit_hash"]
    identity = manifest["canonical_identity"]
    assert identity["underlying_security_id"] == 13
    assert identity["endpoint"] == "POST /v2/charts/rollingoption"
    assert identity["probe_execution_status"] == "BLOCKED_SSH_GATEWAY_NETWORK_TIMEOUT"
    assert identity["requests_sent"] == 0
    assert identity["post_cutoff_requests_sent"] == 0
    assert identity["g3_f2_information_feasibility"] == "FAIL"
    assert identity["research_grade_information_classes"] == []
    assert identity["sealed_final_state"] == "SEALED_LOCKED"
    assert identity["sealed_unseal_count"] == 0
    assert identity["sealed_economic_content_accessed"] is False
    assert identity["post_cutoff_data_used"] is False


def test_options_audit_contract_is_structural_only():
    config = json.loads((REPO / "config" / "cp5_g3_f2_options_information_candidates_v1.json").read_text(encoding="utf-8"))
    contract = config["documented_contract"]
    assert contract["expiry_flags"] == ["WEEK", "MONTH"]
    assert contract["expiry_codes"] == [0, 1, 2]
    assert contract["supported_intervals_minutes"] if "supported_intervals_minutes" in contract else True
    assert config["audit_scope"]["hypothesis_defined"] is False
    assert config["audit_scope"]["modeling_performed"] is False
    assert config["firewall"]["production_modified"] is False
    assert config["firewall"]["real_order_api_invoked"] is False
