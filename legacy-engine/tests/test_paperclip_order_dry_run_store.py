from __future__ import annotations

import json
import tempfile
from pathlib import Path

from app.paperclip_order_dry_run_store import (
    sanitize_dry_run_artifact,
    write_dry_run_envelope,
    write_dry_run_contract,
    write_dry_run_package,
    read_latest_dry_run_envelope,
    read_latest_dry_run_contract,
    read_latest_dry_run_package,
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
        sanitized = sanitize_dry_run_artifact(data)
        assert "safe_key" in sanitized
        assert "access_token" not in sanitized
        assert "api_key" not in sanitized
        assert "secret" not in sanitized
        assert "nonce" not in sanitized

    def test_sanitize_redacts_secret_values(self):
        data = {"key": "bearer abc123"}
        sanitized = sanitize_dry_run_artifact(data)
        assert sanitized["key"] == "[REDACTED]"

    def test_sanitize_redacts_env_values(self):
        data = {"key": "some .env content"}
        sanitized = sanitize_dry_run_artifact(data)
        assert sanitized["key"] == "[REDACTED]"

    def test_sanitize_forces_dangerous_flags_false(self):
        data = {
            "runtime_authority_enabled": True,
            "paperclip_paper_execution_enabled": True,
            "safe_flag": "keep_me",
        }
        sanitized = sanitize_dry_run_artifact(data)
        assert sanitized["runtime_authority_enabled"] is False
        assert sanitized["paperclip_paper_execution_enabled"] is False
        assert sanitized["safe_flag"] == "keep_me"

    def test_all_forced_flags_are_false_after_sanitize(self):
        data = {flag: True for flag in _FORCED_FALSE_FLAGS}
        sanitized = sanitize_dry_run_artifact(data)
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
        sanitized = sanitize_dry_run_artifact(data)
        inner = sanitized["level1"]["level2"]
        assert "secret" not in inner
        assert "authorization" not in inner
        assert inner["good"] == "keep"

    def test_sanitize_list(self):
        data = [{"secret": "x"}, {"token": "y"}]
        sanitized = sanitize_dry_run_artifact(data)
        assert "secret" not in sanitized[0]
        assert "token" not in sanitized[1]

    def test_sanitize_preserves_non_sensitive(self):
        data = {"normal_key": "normal_value", "count": 42, "active": False}
        sanitized = sanitize_dry_run_artifact(data)
        assert sanitized["normal_key"] == "normal_value"
        assert sanitized["count"] == 42
        assert sanitized["active"] is False

    def test_sanitize_strips_forbidden_order_structures_recursively(self):
        data = {
            "nested": {
                "broker_payload": {"symbol": "RELIANCE"},
                "order_ticket": {"quantity": 1},
                "order_type": "MARKET",
                "executable_quantity": 1,
                "executable_price": 100.0,
                "paper_broker_config": {},
                "submit_order": True,
                "broker_route": "paper",
            },
            "broker_payload_created": True,
        }
        sanitized = sanitize_dry_run_artifact(data)
        assert sanitized["nested"] == {}
        assert sanitized["broker_payload_created"] is False


class TestDryRunStoreReadWrite:
    def test_write_and_read_envelope(self, tmpdir):
        project_root = Path(tmpdir)
        class MockEnvelope:
            def to_dict(self):
                return {"envelope_id": "env-123", "mode": "DRY_RUN_ENVELOPE_ONLY"}
        paths = write_dry_run_envelope(MockEnvelope(), project_root=project_root)
        assert paths["envelope"].exists()
        read = read_latest_dry_run_envelope(project_root=project_root)
        assert read is not None
        assert read["envelope_id"] == "env-123"

    def test_write_and_read_contract(self, tmpdir):
        project_root = Path(tmpdir)
        class MockContract:
            def to_dict(self):
                return {"contract_id": "c-test", "scope": "PAPER_ORDER_DRY_RUN_ENVELOPE_ONLY"}
        paths = write_dry_run_contract(MockContract(), project_root=project_root)
        assert paths["contract"].exists()
        read = read_latest_dry_run_contract(project_root=project_root)
        assert read is not None
        assert read["contract_id"] == "c-test"

    def test_write_and_read_package(self, tmpdir):
        project_root = Path(tmpdir)
        class MockA:
            def to_dict(self):
                return {"envelope_id": "e1"}
        class MockB:
            def to_dict(self):
                return {"contract_id": "c1"}
        class MockC:
            def to_dict(self):
                return {"mode": "DRY_RUN_ENVELOPE_ONLY"}
        paths = write_dry_run_package(MockA(), MockB(), MockC(), project_root=project_root)
        assert paths["package"].exists()
        read = read_latest_dry_run_package(project_root=project_root)
        assert read is not None
        assert read["envelope"]["envelope_id"] == "e1"
        assert read["contract"]["contract_id"] == "c1"
        assert read["settings"]["mode"] == "DRY_RUN_ENVELOPE_ONLY"

    def test_read_nonexistent_returns_none(self):
        project_root = Path(tempfile.mkdtemp())
        assert read_latest_dry_run_envelope(project_root=project_root) is None
        assert read_latest_dry_run_contract(project_root=project_root) is None
        assert read_latest_dry_run_package(project_root=project_root) is None

    def test_write_sanitizes(self, tmpdir):
        project_root = Path(tmpdir)
        class MockEnvelope:
            def to_dict(self):
                return {
                    "envelope_id": "test",
                    "secret": "should_not_appear",
                    "runtime_authority_enabled": True,
                }
        write_dry_run_envelope(MockEnvelope(), project_root=project_root)
        raw = json.loads(
            (project_root / "data" / "paperclip_order_dry_run" / "latest_order_dry_run_envelope.json").read_text()
        )
        assert "secret" not in raw
        assert raw["runtime_authority_enabled"] is False

    def test_write_failure_does_not_enable_authority(self, tmpdir):
        project_root = Path(tmpdir)
        class BadEnvelope:
            def to_dict(self):
                return {"runtime_authority_enabled": True, "can_execute_order": True}
        write_dry_run_envelope(BadEnvelope(), project_root=project_root)
        raw = json.loads(
            (project_root / "data" / "paperclip_order_dry_run" / "latest_order_dry_run_envelope.json").read_text()
        )
        assert raw["runtime_authority_enabled"] is False
        assert raw["can_execute_order"] is False
