import json
from pathlib import Path


def test_v4_forensic_audit_preserves_terminal_and_finds_evidence_defect():
    root = Path(__file__).resolve().parents[1]
    audit = json.loads((root / "artifacts" / "v4_master" / "terminal_closure_forensic_audit.json").read_text(encoding="utf-8"))
    assert audit["unique_mechanisms_count"] == 5
    assert len(set(audit["mechanism_ids"])) == 5
    assert audit["mechanism_council_protocol_compliance"] == "PASS"
    assert audit["terminal_closure_certification"] == "FAIL"
    assert audit["scientific_state_changed"] is False
    assert audit["economic_firewall_audit"]["sealed_data_opened"] is False
    assert all(item["economic_fields_examined"] is False for item in json.loads((root / "artifacts" / "v4_master" / "mechanism_council.json").read_text(encoding="utf-8"))["mechanisms"])
