import json
from pathlib import Path


def test_repaired_v4_evidence_package_is_complete():
    root = Path(__file__).resolve().parents[1]
    audit = json.loads((root / "artifacts/v4_master/terminal_closure_forensic_audit.json").read_text(encoding="utf-8"))
    matrix = json.loads((root / "artifacts/v4_master/mechanism_hard_gate_matrix.json").read_text(encoding="utf-8"))
    prior = json.loads((root / "artifacts/v4_master/prior_research_5x9_matrix.json").read_text(encoding="utf-8"))
    firewall = json.loads((root / "artifacts/v4_master/economic_firewall_claim_ledger.json").read_text(encoding="utf-8"))
    structural = json.loads((root / "artifacts/v4_master/structural_gate_record.json").read_text(encoding="utf-8"))
    manifest = json.loads((root / "artifacts/v4_master/terminal_closure_certification_v2.json").read_text(encoding="utf-8"))
    assert audit["unique_mechanisms_count"] == 5
    assert matrix["completeness"] == "PASS" and len(matrix["records"]) == 5
    assert prior["completeness"] == "PASS" and prior["row_count"] == 5 and prior["column_count"] == 9
    assert firewall["ECONOMIC_FIREWALL_CLAIM_LEDGER"] == "PASS"
    assert len(firewall["claims"]) == 10 and all(item["STATUS"] == "NO" for item in firewall["claims"])
    assert structural["STRUCTURAL_GATE_RECORD_COMPLETENESS"] == "PASS"
    assert len(structural["records"]) == 5
    assert manifest["terminal_certification"] == "PASS"
    assert manifest["scientific_state_changed"] == "NO"
    assert manifest["original_closure"]["commit"] == "a857661a73671e075fa85c5238b680b716dfccd5"
