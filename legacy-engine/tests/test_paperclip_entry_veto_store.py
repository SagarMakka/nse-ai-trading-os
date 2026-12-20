from __future__ import annotations

import json
import tempfile
from pathlib import Path

from app.paperclip_entry_veto_store import (
    sanitize_veto_artifact,
    write_veto,
    write_veto_contract,
    write_veto_package,
    read_latest_veto,
    read_latest_veto_contract,
    read_latest_veto_package,
    _FORCED_FALSE_FLAGS,
)


class TestSanitize:
    def test_sanitize_removes_secret_keys(self):
        data = {
            "safe_key": "safe_value",
            "access_token": "secret123",
            "api_key": "key456",
            "secret": "mysecret",
            "nonce": "abc123",
        }
        sanitized = sanitize_veto_artifact(data)
        assert "safe_key" in sanitized
        assert "access_token" not in sanitized
        assert "api_key" not in sanitized
        assert "secret" not in sanitized
        assert "nonce" not in sanitized

    def test_sanitize_redacts_secret_values(self):
        data = {"key": "bearer abc123"}
        sanitized = sanitize_veto_artifact(data)
        assert sanitized["key"] == "[REDACTED]"

    def test_sanitize_redacts_env_values(self):
        data = {"key": "some .env content"}
        sanitized = sanitize_veto_artifact(data)
        assert sanitized["key"] == "[REDACTED]"

    def test_sanitize_forces_dangerous_flags_false(self):
        data = {
            "runtime_authority_enabled": True,
            "paperclip_paper_execution_enabled": True,
            "safe_flag": "keep_me",
        }
        sanitized = sanitize_veto_artifact(data)
        assert sanitized["runtime_authority_enabled"] is False
        assert sanitized["paperclip_paper_execution_enabled"] is False
        assert sanitized["safe_flag"] == "keep_me"

    def test_all_forced_flags_are_false_after_sanitize(self):
        data = {flag: True for flag in _FORCED_FALSE_FLAGS}
        sanitized = sanitize_veto_artifact(data)
        for flag in _FORCED_FALSE_FLAGS:
            assert sanitized[flag] is False, f"{flag} should be False"

    def test_sanitize_recurses_nested(self):
        data = {
            "level1": {
                "level2": {
                    "secret": "hidden",
                    "authorization": "Bearer tok",
                    "good": "keep",
                }
            }
        }
        sanitized = sanitize_veto_artifact(data)
        inner = sanitized["level1"]["level2"]
        assert "secret" not in inner
        assert "authorization" not in inner
        assert inner["good"] == "keep"

    def test_sanitize_list(self):
        data = [{"secret": "x"}, {"token": "y"}]
        sanitized = sanitize_veto_artifact(data)
        assert "secret" not in sanitized[0]
        assert "token" not in sanitized[1]

    def test_sanitize_preserves_non_sensitive(self):
        data = {"normal_key": "normal_value", "count": 42, "active": False}
        sanitized = sanitize_veto_artifact(data)
        assert sanitized["normal_key"] == "normal_value"
        assert sanitized["count"] == 42
        assert sanitized["active"] is False


class TestVetoStoreReadWrite:
    def test_write_and_read_veto(self, tmpdir):
        project_root = Path(tmpdir)
        class MockVeto:
            def to_dict(self):
                return {"veto_id": "test-123", "status": "ACCEPTED"}
        paths = write_veto(MockVeto(), project_root=project_root)
        assert paths["veto"].exists()
        read = read_latest_veto(project_root=project_root)
        assert read is not None
        assert read["veto_id"] == "test-123"

    def test_write_and_read_contract(self, tmpdir):
        project_root = Path(tmpdir)
        class MockContract:
            def to_dict(self):
                return {"contract_id": "c-test", "scope": "PYTHON_ENTRY_VETO_ONLY"}
        paths = write_veto_contract(MockContract(), project_root=project_root)
        assert paths["contract"].exists()
        read = read_latest_veto_contract(project_root=project_root)
        assert read is not None
        assert read["contract_id"] == "c-test"

    def test_write_and_read_package(self, tmpdir):
        project_root = Path(tmpdir)
        class MockA:
            def to_dict(self):
                return {"veto_id": "v1"}
        class MockB:
            def to_dict(self):
                return {"contract_id": "c1"}
        class MockC:
            def to_dict(self):
                return {"mode": "VETO_ONLY"}
        paths = write_veto_package(MockA(), MockB(), MockC(), project_root=project_root)
        assert paths["package"].exists()
        read = read_latest_veto_package(project_root=project_root)
        assert read is not None
        assert read["veto"]["veto_id"] == "v1"
        assert read["contract"]["contract_id"] == "c1"
        assert read["settings"]["mode"] == "VETO_ONLY"

    def test_read_nonexistent_returns_none(self):
        project_root = Path(tempfile.mkdtemp())
        assert read_latest_veto(project_root=project_root) is None
        assert read_latest_veto_contract(project_root=project_root) is None
        assert read_latest_veto_package(project_root=project_root) is None

    def test_write_sanitizes(self, tmpdir):
        project_root = Path(tmpdir)
        class MockVeto:
            def to_dict(self):
                return {
                    "veto_id": "test",
                    "secret": "should_not_appear",
                    "runtime_authority_enabled": True,
                }
        write_veto(MockVeto(), project_root=project_root)
        raw = json.loads((project_root / "data" / "paperclip_entry_veto" / "latest_veto.json").read_text())
        assert "secret" not in raw
        assert raw["runtime_authority_enabled"] is False

    def test_write_failure_does_not_enable_authority(self, tmpdir):
        project_root = Path(tmpdir)
        class BadVeto:
            def to_dict(self):
                return {"runtime_authority_enabled": True, "can_execute_order": True}
        write_veto(BadVeto(), project_root=project_root)
        raw = json.loads((project_root / "data" / "paperclip_entry_veto" / "latest_veto.json").read_text())
        assert raw["runtime_authority_enabled"] is False
        assert raw["can_execute_order"] is False
