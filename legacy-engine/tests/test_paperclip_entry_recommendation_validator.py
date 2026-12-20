from __future__ import annotations

from app.paperclip_entry_recommendation_validator import (
    validate_cp11_evidence,
)


class TestValidateCp11Evidence:
    def test_none_decision_returns_not_valid(self):
        result = validate_cp11_evidence(None, {}, {})
        assert result["valid"] is False
        assert "missing_cp11_decision" in result["blockers"]

    def test_non_dict_decision_returns_invalid_report(self):
        result = validate_cp11_evidence("bad", {}, {})
        assert result["status"] == "INVALID_REPORT"
        assert "cp11_decision_malformed" in result["blockers"]

    def test_dict_without_status_returns_no_report(self):
        result = validate_cp11_evidence({}, {"fixture": True}, {"fixture": True})
        assert result["status"] == "NO_REPORT"
        assert result["approved"] is False

    def test_missing_contract_adds_blocker(self):
        result = validate_cp11_evidence(
            {"status": "HUMAN_APPROVED_FOR_CP12_DESIGN_ONLY", "approved_for_cp12_design_only": True},
            None, {"fixture": True},
        )
        assert "missing_cp11_contract" in result["blockers"]
        assert result["valid"] is False

    def test_missing_safety_contract_adds_blocker(self):
        result = validate_cp11_evidence(
            {"status": "HUMAN_APPROVED_FOR_CP12_DESIGN_ONLY", "approved_for_cp12_design_only": True},
            {"fixture": True}, None,
        )
        assert "missing_cp11_safety_contract" in result["blockers"]
        assert result["valid"] is False

    def test_malformed_contract_adds_blocker(self):
        result = validate_cp11_evidence(
            {"status": "HUMAN_APPROVED_FOR_CP12_DESIGN_ONLY", "approved_for_cp12_design_only": True},
            "bad", {"fixture": True},
        )
        assert "cp11_contract_malformed" in result["blockers"]

    def test_no_report_status_not_approved(self):
        for s in ("NO_REPORT", "INVALID_REPORT", "DISABLED_NOOP"):
            result = validate_cp11_evidence(
                {"status": s}, {"fixture": True}, {"fixture": True},
            )
            assert result["approved"] is False

    def test_rejected_statuses_not_approved(self):
        for s in ("HUMAN_REVIEW_REJECTED", "INSUFFICIENT_EVIDENCE", "BLOCKED_BY_SAFETY", "BLOCKED_BY_INVALID_EVIDENCE"):
            result = validate_cp11_evidence(
                {"status": s}, {"fixture": True}, {"fixture": True},
            )
            assert result["approved"] is False

    def test_clean_approval_returns_valid(self):
        result = validate_cp11_evidence(
            {"status": "HUMAN_APPROVED_FOR_CP12_DESIGN_ONLY", "approved_for_cp12_design_only": True},
            {"fixture": True}, {"fixture": True},
        )
        assert result["valid"] is True
        assert result["approved"] is True

    def test_not_approved_returns_not_valid(self):
        result = validate_cp11_evidence(
            {"status": "HUMAN_APPROVED_FOR_CP12_DESIGN_ONLY", "approved_for_cp12_design_only": False},
            {"fixture": True}, {"fixture": True},
        )
        assert result["valid"] is False
        assert "cp11_not_approved_for_cp12" in result["blockers"]

    def test_non_approved_status_cannot_claim_approval(self):
        result = validate_cp11_evidence(
            {"status": "DESIGN_READY_FOR_HUMAN_REVIEW", "approved_for_cp12_design_only": True},
            {"fixture": True},
            {"fixture": True},
        )
        assert result["valid"] is False
        assert "cp11_status_not_approved_for_cp12" in result["blockers"]

    def test_unsafe_reason_code_detected(self):
        result = validate_cp11_evidence(
            {
                "status": "HUMAN_APPROVED_FOR_CP12_DESIGN_ONLY",
                "approved_for_cp12_design_only": True,
                "reason_codes": ["unsafe_flag_detected"],
            },
            {"fixture": True}, {"fixture": True},
        )
        assert result["valid"] is False
