import json
from pathlib import Path

from scripts.v4_route_b_forensic_audit import audit_result_manifest


def test_forensic_audit_confirms_repaired_common_invariants():
    result = audit_result_manifest()
    assert result["cost_expression_uses_entry_and_exit"] is False
    assert result["round_trip_cost_once_expression_present"] is True
    assert result["daily_loss_gate_code_present"] is True
    assert result["current_nav_sizing_code_present"] is True
    assert result["s3_pair_id_code_present"] is True


def test_original_route_result_remains_unchanged():
    manifest = json.loads((Path(__file__).parents[1] / "manifests/v4-route-b-result-manifest.json").read_text())
    assert manifest["route_b_result_hash"] == "66277c51aa5cfea143b86738cd641761cd783e8eeda69b2d29de8aa6330c4c93"
