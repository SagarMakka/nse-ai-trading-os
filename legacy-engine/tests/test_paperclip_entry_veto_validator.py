from __future__ import annotations

from app.paperclip_entry_veto_validator import validate_cp12_evidence


class TestValidateCP12Evidence:
    def test_none_recommendation(self):
        result = validate_cp12_evidence(None, {}, {})
        assert result["valid"] is False
        assert "missing_cp12_recommendation" in result["blockers"]

    def test_malformed_recommendation(self):
        result = validate_cp12_evidence("bad", {}, {})
        assert result["valid"] is False
        assert "cp12_recommendation_malformed" in result["blockers"]

    def test_missing_contract(self):
        result = validate_cp12_evidence(
            {"status": "RECOMMENDATION_READY_FOR_PYTHON_VETO", "python_veto_required": True},
            None,
            {},
        )
        assert "missing_cp12_contract" in result["blockers"]

    def test_missing_package(self):
        result = validate_cp12_evidence(
            {"status": "RECOMMENDATION_READY_FOR_PYTHON_VETO", "python_veto_required": True},
            {"scope": "PAPER_ENTRY_RECOMMENDATION_ONLY"},
            None,
        )
        assert "missing_cp12_package" in result["blockers"]

    def test_no_report_status(self):
        result = validate_cp12_evidence(
            {"status": "NO_REPORT"},
            {"scope": "PAPER_ENTRY_RECOMMENDATION_ONLY"},
            {},
        )
        assert result["valid"] is False

    def test_disabled_noop_status(self):
        result = validate_cp12_evidence(
            {"status": "DISABLED_NOOP"},
            {"scope": "PAPER_ENTRY_RECOMMENDATION_ONLY"},
            {},
        )
        assert result["valid"] is False

    def test_blocked_by_cp11_status(self):
        result = validate_cp12_evidence(
            {"status": "BLOCKED_BY_CP11"},
            {"scope": "PAPER_ENTRY_RECOMMENDATION_ONLY"},
            {},
        )
        assert result["valid"] is False

    def test_recommendation_rejected_status(self):
        result = validate_cp12_evidence(
            {"status": "RECOMMENDATION_REJECTED"},
            {"scope": "PAPER_ENTRY_RECOMMENDATION_ONLY"},
            {},
        )
        assert result["valid"] is False
        assert "cp12_recommendation_rejected" in result["blockers"]

    def test_missing_python_veto_flag(self):
        result = validate_cp12_evidence(
            {"status": "RECOMMENDATION_READY_FOR_PYTHON_VETO", "python_veto_required": False},
            {"scope": "PAPER_ENTRY_RECOMMENDATION_ONLY"},
            {"recommendation": {}, "contract": {}},
        )
        assert result["valid"] is False
        assert "cp12_missing_python_veto_marker" in result["unsafe_flags"]

    def test_cp12_can_execute_order_flagged(self):
        result = validate_cp12_evidence(
            {
                "status": "RECOMMENDATION_READY_FOR_PYTHON_VETO",
                "python_veto_required": True,
                "can_execute_order": True,
            },
            {"scope": "PAPER_ENTRY_RECOMMENDATION_ONLY"},
            {"recommendation": {}, "contract": {}},
        )
        assert "cp12_can_execute_order" in result["unsafe_flags"]
        assert result["valid"] is False

    def test_cp12_can_submit_to_broker_flagged(self):
        result = validate_cp12_evidence(
            {
                "status": "RECOMMENDATION_READY_FOR_PYTHON_VETO",
                "python_veto_required": True,
                "can_submit_to_broker": True,
            },
            {"scope": "PAPER_ENTRY_RECOMMENDATION_ONLY"},
            {"recommendation": {}, "contract": {}},
        )
        assert "cp12_can_submit_to_broker" in result["unsafe_flags"]

    def test_cp12_can_mutate_runtime_flagged(self):
        result = validate_cp12_evidence(
            {
                "status": "RECOMMENDATION_READY_FOR_PYTHON_VETO",
                "python_veto_required": True,
                "can_mutate_runtime": True,
            },
            {"scope": "PAPER_ENTRY_RECOMMENDATION_ONLY"},
            {"recommendation": {}, "contract": {}},
        )
        assert "cp12_can_mutate_runtime" in result["unsafe_flags"]

    def test_cp12_can_wire_session_loop_flagged(self):
        result = validate_cp12_evidence(
            {
                "status": "RECOMMENDATION_READY_FOR_PYTHON_VETO",
                "python_veto_required": True,
                "can_wire_session_loop": True,
            },
            {"scope": "PAPER_ENTRY_RECOMMENDATION_ONLY"},
            {"recommendation": {}, "contract": {}},
        )
        assert "cp12_can_wire_session_loop" in result["unsafe_flags"]

    def test_cp12_unsafe_runtime_authority_flagged(self):
        result = validate_cp12_evidence(
            {
                "status": "RECOMMENDATION_READY_FOR_PYTHON_VETO",
                "python_veto_required": True,
                "runtime_authority_enabled": True,
            },
            {"scope": "PAPER_ENTRY_RECOMMENDATION_ONLY"},
            {"recommendation": {}, "contract": {}},
        )
        assert any("runtime_authority" in f for f in result["unsafe_flags"])

    def test_unexpected_scope(self):
        result = validate_cp12_evidence(
            {"status": "RECOMMENDATION_READY_FOR_PYTHON_VETO", "python_veto_required": True},
            {"scope": "SOMETHING_ELSE"},
            {"recommendation": {}, "contract": {}},
        )
        assert "unexpected_scope:SOMETHING_ELSE" in result["blockers"]

    def test_clean_evidence_valid(self):
        result = validate_cp12_evidence(
            {
                "status": "RECOMMENDATION_READY_FOR_PYTHON_VETO",
                "python_veto_required": True,
                "can_execute_order": False,
                "can_submit_to_broker": False,
                "can_mutate_runtime": False,
                "can_wire_session_loop": False,
            },
            {"scope": "PAPER_ENTRY_RECOMMENDATION_ONLY"},
            {"recommendation": {}, "contract": {}},
        )
        assert result["valid"] is True
        assert result["status"] == "RECOMMENDATION_READY_FOR_PYTHON_VETO"

    def test_malformed_contract_flagged(self):
        result = validate_cp12_evidence(
            {"status": "RECOMMENDATION_READY_FOR_PYTHON_VETO", "python_veto_required": True},
            "bad_contract",
            {},
        )
        assert "cp12_contract_malformed" in result["blockers"]
        assert "cp12_contract_invalid" in result["unsafe_flags"]

    def test_malformed_package_flagged(self):
        result = validate_cp12_evidence(
            {"status": "RECOMMENDATION_READY_FOR_PYTHON_VETO", "python_veto_required": True},
            {"scope": "PAPER_ENTRY_RECOMMENDATION_ONLY"},
            "bad_package",
        )
        assert "cp12_package_malformed" in result["blockers"]
        assert "cp12_package_invalid" in result["unsafe_flags"]
