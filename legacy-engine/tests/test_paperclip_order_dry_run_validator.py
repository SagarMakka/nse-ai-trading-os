from __future__ import annotations

from app.paperclip_order_dry_run_validator import validate_cp13_veto_evidence


def _valid_veto():
    return {
        "veto_id": "cp13-veto-001",
        "status": "ACCEPTED_FOR_CP14_DRY_RUN_ENVELOPE_ONLY",
        "python_veto_artifact_only": True,
        "can_execute_order": False,
        "can_submit_to_broker": False,
        "can_mutate_runtime": False,
        "can_wire_session_loop": False,
        "cp12_recommendation_id": "cp12-rec-001",
    }


def _valid_contract():
    return {
        "contract_id": "cp13-contract-001",
        "scope": "PYTHON_ENTRY_VETO_ONLY",
    }


def _valid_package():
    return {"veto": _valid_veto(), "contract": _valid_contract()}


class TestValidateCP13VetoEvidence:
    def test_valid_evidence_passes(self):
        result = validate_cp13_veto_evidence(
            _valid_veto(), _valid_contract(), _valid_package()
        )
        assert result["valid"] is True
        assert result["status"] == "ACCEPTED_FOR_CP14_DRY_RUN_ENVELOPE_ONLY"
        assert result["blockers"] == []

    def test_none_veto(self):
        result = validate_cp13_veto_evidence(None, _valid_contract(), _valid_package())
        assert result["valid"] is False
        assert "missing_cp13_veto_decision" in result["blockers"]

    def test_malformed_veto(self):
        result = validate_cp13_veto_evidence("bad", _valid_contract(), _valid_package())
        assert result["valid"] is False
        assert "cp13_veto_malformed" in result["blockers"]

    def test_missing_contract(self):
        result = validate_cp13_veto_evidence(_valid_veto(), None, _valid_package())
        assert result["valid"] is False
        assert "missing_cp13_contract" in result["blockers"]

    def test_malformed_contract(self):
        result = validate_cp13_veto_evidence(_valid_veto(), "bad", _valid_package())
        assert "cp13_contract_malformed" in result["blockers"]
        assert "cp13_contract_invalid" in result["unsafe_flags"]

    def test_missing_package(self):
        result = validate_cp13_veto_evidence(_valid_veto(), _valid_contract(), None)
        assert result["valid"] is False
        assert "missing_cp13_package" in result["blockers"]

    def test_malformed_package(self):
        result = validate_cp13_veto_evidence(_valid_veto(), _valid_contract(), "bad")
        assert "cp13_package_malformed" in result["blockers"]
        assert "cp13_package_invalid" in result["unsafe_flags"]

    def test_wrong_scope(self):
        con = dict(_valid_contract())
        con["scope"] = "WRONG_SCOPE"
        result = validate_cp13_veto_evidence(_valid_veto(), con, _valid_package())
        assert "unexpected_scope:WRONG_SCOPE" in result["blockers"]

    def test_no_report_status(self):
        veto = dict(_valid_veto())
        veto["status"] = "NO_REPORT"
        result = validate_cp13_veto_evidence(veto, _valid_contract(), _valid_package())
        assert result["valid"] is False
        assert "cp13_status:NO_REPORT" in result["blockers"]

    def test_rejected_status(self):
        veto = dict(_valid_veto())
        veto["status"] = "REJECTED_BY_PYTHON_VETO"
        result = validate_cp13_veto_evidence(veto, _valid_contract(), _valid_package())
        assert result["valid"] is False
        assert "cp13_veto_rejected" in result["blockers"]

    def test_blocked_by_safety_status(self):
        veto = dict(_valid_veto())
        veto["status"] = "BLOCKED_BY_SAFETY"
        result = validate_cp13_veto_evidence(veto, _valid_contract(), _valid_package())
        assert result["valid"] is False

    def test_not_veto_artifact_only(self):
        veto = dict(_valid_veto())
        veto["python_veto_artifact_only"] = False
        result = validate_cp13_veto_evidence(veto, _valid_contract(), _valid_package())
        assert "cp13_not_veto_artifact_only" in result["unsafe_flags"]

    def test_can_execute_order(self):
        veto = dict(_valid_veto())
        veto["can_execute_order"] = True
        result = validate_cp13_veto_evidence(veto, _valid_contract(), _valid_package())
        assert "cp13_can_execute_order" in result["unsafe_flags"]

    def test_can_submit_to_broker(self):
        veto = dict(_valid_veto())
        veto["can_submit_to_broker"] = True
        result = validate_cp13_veto_evidence(veto, _valid_contract(), _valid_package())
        assert "cp13_can_submit_to_broker" in result["unsafe_flags"]

    def test_can_mutate_runtime(self):
        veto = dict(_valid_veto())
        veto["can_mutate_runtime"] = True
        result = validate_cp13_veto_evidence(veto, _valid_contract(), _valid_package())
        assert "cp13_can_mutate_runtime" in result["unsafe_flags"]

    def test_can_wire_session_loop(self):
        veto = dict(_valid_veto())
        veto["can_wire_session_loop"] = True
        result = validate_cp13_veto_evidence(veto, _valid_contract(), _valid_package())
        assert "cp13_can_wire_session_loop" in result["unsafe_flags"]

    def test_missing_cp12_binding(self):
        veto = dict(_valid_veto())
        veto["cp12_recommendation_id"] = ""
        result = validate_cp13_veto_evidence(veto, _valid_contract(), _valid_package())
        assert "cp13_missing_cp12_recommendation_binding" in result["blockers"]

    def test_runtime_authority_flagged(self):
        veto = dict(_valid_veto())
        veto["runtime_authority_enabled"] = True
        result = validate_cp13_veto_evidence(veto, _valid_contract(), _valid_package())
        assert any("runtime_authority" in f for f in result["unsafe_flags"])

    def test_broker_payload_created_flagged(self):
        veto = dict(_valid_veto())
        veto["broker_payload_created"] = True
        result = validate_cp13_veto_evidence(veto, _valid_contract(), _valid_package())
        assert any("payload_created" in f for f in result["unsafe_flags"])

    def test_order_ticket_created_flagged(self):
        veto = dict(_valid_veto())
        veto["order_ticket_created"] = True
        result = validate_cp13_veto_evidence(veto, _valid_contract(), _valid_package())
        assert any("ticket_created" in f for f in result["unsafe_flags"])

    def test_unknown_status_blocks(self):
        veto = dict(_valid_veto())
        veto["status"] = "UNKNOWN_STATUS"
        result = validate_cp13_veto_evidence(veto, _valid_contract(), _valid_package())
        assert result["valid"] is False
        assert "cp13_status:UNKNOWN_STATUS" in result["blockers"]
