from __future__ import annotations

import json
import tempfile
from pathlib import Path

from app.paperclip_entry_recommendation_store import (
    sanitize_entry_recommendation_artifact,
    write_entry_recommendation,
    write_entry_recommendation_contract,
    write_entry_recommendation_package,
    read_latest_entry_recommendation,
    read_latest_entry_recommendation_contract,
    read_latest_entry_recommendation_package,
)
from app.paperclip_entry_recommendation import (
    PaperclipEntryRecommendation,
    PaperclipEntryRecommendationSettings,
)
from app.paperclip_entry_recommendation_contract import (
    build_recommendation_contract,
    DANGEROUS_FLAGS,
)


class TestSanitizeEntryRecommendationArtifact:
    def test_raw_nonce_stripped(self):
        data = {"raw_nonce": "sensitive", "key": "value"}
        sanitized = sanitize_entry_recommendation_artifact(data)
        assert "raw_nonce" not in sanitized

    def test_nonce_stripped(self):
        data = {"nonce": "sensitive"}
        sanitized = sanitize_entry_recommendation_artifact(data)
        assert "nonce" not in sanitized

    def test_signature_stripped(self):
        data = {"signature": "sensitive"}
        sanitized = sanitize_entry_recommendation_artifact(data)
        assert "signature" not in sanitized

    def test_secret_token_stripped(self):
        data = {"secret_token": "sensitive"}
        sanitized = sanitize_entry_recommendation_artifact(data)
        assert "secret_token" not in sanitized

    def test_auth_stripped(self):
        data = {"authorization": "Bearer token123"}
        sanitized = sanitize_entry_recommendation_artifact(data)
        assert "authorization" not in sanitized

    def test_bearer_stripped(self):
        data = {"bearer": "token123"}
        sanitized = sanitize_entry_recommendation_artifact(data)
        assert "bearer" not in sanitized

    def test_env_stripped(self):
        data = {".env": "content"}
        sanitized = sanitize_entry_recommendation_artifact(data)
        assert ".env" not in sanitized

    def test_dhan_fields_stripped(self):
        data = {"dhan_access_token": "secret", "dhan_client_id": "secret"}
        sanitized = sanitize_entry_recommendation_artifact(data)
        assert "dhan_access_token" not in sanitized
        assert "dhan_client_id" not in sanitized

    def test_all_dangerous_flags_force_false(self):
        data = {flag: True for flag in DANGEROUS_FLAGS}
        data["key"] = "value"
        sanitized = sanitize_entry_recommendation_artifact(data)
        for flag in DANGEROUS_FLAGS:
            assert sanitized[flag] is False, f"{flag} should be False"
        assert sanitized["key"] == "value"

    def test_paperclip_entry_recommendation_enabled_preserved(self):
        data = {"paperclip_entry_recommendation_enabled": True, "runtime_authority_enabled": True}
        sanitized = sanitize_entry_recommendation_artifact(data)
        assert sanitized.get("paperclip_entry_recommendation_enabled") is True
        assert sanitized["runtime_authority_enabled"] is False


class TestWriteReadEntryRecommendation:
    def test_write_read_recommendation(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            rec = PaperclipEntryRecommendation(recommendation_id="test-rec-1")
            paths = write_entry_recommendation(rec, project_root=root)
            assert paths["recommendation"].exists()
            read_back = read_latest_entry_recommendation(project_root=root)
            assert read_back is not None
            assert read_back["recommendation_id"] == "test-rec-1"

    def test_write_read_contract(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            contract = build_recommendation_contract()
            paths = write_entry_recommendation_contract(contract, project_root=root)
            assert paths["contract"].exists()
            read_back = read_latest_entry_recommendation_contract(project_root=root)
            assert read_back is not None
            assert "contract_id" in read_back

    def test_write_read_package(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            rec = PaperclipEntryRecommendation(recommendation_id="pkg-rec")
            contract = build_recommendation_contract()
            settings = PaperclipEntryRecommendationSettings(enabled=True, mode="RECOMMENDATION_ONLY")
            paths = write_entry_recommendation_package(rec, contract, settings, project_root=root)
            assert paths["package"].exists()
            read_back = read_latest_entry_recommendation_package(project_root=root)
            assert read_back is not None
            assert "recommendation" in read_back
            assert "contract" in read_back
            assert "settings" in read_back

    def test_missing_artifact_returns_none(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            assert read_latest_entry_recommendation(project_root=root) is None
            assert read_latest_entry_recommendation_contract(project_root=root) is None
            assert read_latest_entry_recommendation_package(project_root=root) is None

    def test_corrupt_artifact_returns_none(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            d = root / "data" / "paperclip_entry_recommendation"
            d.mkdir(parents=True)
            (d / "latest_entry_recommendation.json").write_text("not-json")
            assert read_latest_entry_recommendation(project_root=root) is None

    def test_atomic_write_no_partial_artifact(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            rec = PaperclipEntryRecommendation(recommendation_id="atomic-test")
            paths = write_entry_recommendation(rec, project_root=root)
            assert paths["recommendation"].exists()
            raw = json.loads(paths["recommendation"].read_text())
            assert raw["recommendation_id"] == "atomic-test"
