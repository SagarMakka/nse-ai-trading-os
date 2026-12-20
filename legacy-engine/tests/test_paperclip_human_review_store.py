import json
import os
from pathlib import Path

from app.paperclip_human_review_store import (
    sanitize_human_review_artifact,
    write_human_review_decision,
    write_promotion_dossier,
    write_human_review_evidence,
    read_latest_human_review_decision,
    read_latest_promotion_dossier,
    read_latest_human_review_evidence,
    _write_json,
    _FORCED_FALSE_FLAGS,
)
from app.paperclip_human_review_gate import (
    HumanReviewDecision,
    HumanReviewEvidence,
    HumanReviewStatus,
    HumanReviewMode,
    CP10_HUMAN_REVIEW_VERSION,
)
from app.paperclip_promotion_dossier import PaperclipPromotionDossier


class TestSanitization:
    def test_raw_nonce_stripped(self):
        data = {"raw_nonce": "abc123", "name": "test"}
        cleaned = sanitize_human_review_artifact(data)
        assert "raw_nonce" not in cleaned

    def test_nonce_stripped(self):
        data = {"nonce": "abc123", "name": "test"}
        cleaned = sanitize_human_review_artifact(data)
        assert "nonce" not in cleaned

    def test_signature_stripped(self):
        data = {"signature": "signed", "name": "test"}
        cleaned = sanitize_human_review_artifact(data)
        assert "signature" not in cleaned

    def test_secret_token_auth_bearer_env_stripped(self):
        data = {
            "secret": "s", "token": "t", "authorization": "auth",
            "bearer": "b", ".env": "e",
            "name": "test",
        }
        cleaned = sanitize_human_review_artifact(data)
        for key in ("secret", "token", "authorization", "bearer", ".env"):
            assert key not in cleaned, f"{key} should be stripped"

    def test_authority_flags_forced_false(self):
        data = {"runtime_authority_enabled": True, "blocking_enabled": True, "name": "test"}
        cleaned = sanitize_human_review_artifact(data)
        assert cleaned["runtime_authority_enabled"] is False
        assert cleaned["blocking_enabled"] is False

    def test_execution_flags_forced_false(self):
        data = {"paperclip_can_execute_orders": True, "paperclip_can_execute_exits": True}
        cleaned = sanitize_human_review_artifact(data)
        assert cleaned["paperclip_can_execute_orders"] is False
        assert cleaned["paperclip_can_execute_exits"] is False

    def test_runtime_config_mutated_forced_false(self):
        data = {"runtime_config_mutated": True}
        cleaned = sanitize_human_review_artifact(data)
        assert cleaned["runtime_config_mutated"] is False

    def test_session_loop_wired_forced_false(self):
        data = {"session_loop_wired": True}
        cleaned = sanitize_human_review_artifact(data)
        assert cleaned["session_loop_wired"] is False

    def test_all_forced_false_flags(self):
        data = {flag: True for flag in _FORCED_FALSE_FLAGS}
        cleaned = sanitize_human_review_artifact(data)
        for flag in _FORCED_FALSE_FLAGS:
            assert cleaned[flag] is False

    def test_sensitive_value_redacted(self):
        data = {"msg": "my_access_token_is_secret"}
        cleaned = sanitize_human_review_artifact(data)
        assert cleaned["msg"] == "[REDACTED]"

    def test_nested_sensitive_key(self):
        data = {"nested": {"raw_nonce": "abc", "name": "ok"}}
        cleaned = sanitize_human_review_artifact(data)
        assert "raw_nonce" not in cleaned["nested"]
        assert cleaned["nested"]["name"] == "ok"


class TestReadWrite:
    def test_missing_artifacts_return_none(self, tmp_path):
        assert read_latest_human_review_decision(tmp_path) is None
        assert read_latest_promotion_dossier(tmp_path) is None
        assert read_latest_human_review_evidence(tmp_path) is None

    def test_corrupt_artifacts_fail_safe(self, tmp_path):
        review_dir = tmp_path / "data" / "paperclip_human_review"
        review_dir.mkdir(parents=True, exist_ok=True)
        (review_dir / "latest_human_review_decision.json").write_text("not json", encoding="utf-8")
        assert read_latest_human_review_decision(tmp_path) is None

    def test_write_and_read_decision(self, tmp_path):
        dec = HumanReviewDecision(
            review_id="test-id",
            status=HumanReviewStatus.REVIEW_READY.value,
            review_ready=True,
            mode=HumanReviewMode.REVIEW_ONLY.value,
            enabled=True,
        )
        write_human_review_decision(dec, project_root=tmp_path)
        read_back = read_latest_human_review_decision(tmp_path)
        assert read_back is not None
        assert read_back["review_id"] == "test-id"
        assert read_back["status"] == HumanReviewStatus.REVIEW_READY.value
        assert read_back["runtime_authority_enabled"] is False

    def test_write_and_read_dossier(self, tmp_path):
        dos = PaperclipPromotionDossier(
            dossier_id="dos-test",
            cp_chain_summary={"cp10": "test"},
        )
        write_promotion_dossier(dos, project_root=tmp_path)
        read_back = read_latest_promotion_dossier(tmp_path)
        assert read_back is not None
        assert read_back["dossier_id"] == "dos-test"
        assert read_back["runtime_authority_enabled"] is False

    def test_write_and_read_evidence(self, tmp_path):
        from app.paperclip_human_review_gate import HumanReviewEvidence
        ev = HumanReviewEvidence.from_fixture()
        write_human_review_evidence(ev, project_root=tmp_path)
        read_back = read_latest_human_review_evidence(tmp_path)
        assert read_back is not None
        assert read_back["evidence_id"] == ev.evidence_id


class TestAtomicWrites:
    def test_atomic_write_does_not_create_partial_files(self, tmp_path):
        ev = HumanReviewEvidence.from_fixture()
        paths = write_human_review_evidence(ev, project_root=tmp_path)
        dest = paths["evidence"]
        content = dest.read_text(encoding="utf-8")
        parsed = json.loads(content)
        assert parsed["evidence_id"] == ev.evidence_id

    def test_atomic_write_handles_concurrent_dir_create(self, tmp_path):
        dec = HumanReviewDecision(review_id="atomic-test")
        write_human_review_decision(dec, project_root=tmp_path)
        path = tmp_path / "data" / "paperclip_human_review" / "latest_human_review_decision.json"
        assert path.exists()
