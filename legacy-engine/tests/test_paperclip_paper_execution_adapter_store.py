from __future__ import annotations

import json
import tempfile
from pathlib import Path

from app.paperclip_paper_execution_adapter_store import (
    sanitize_adapter_artifact,
    FORCED_FALSE_FLAGS,
    write_adapter_policy,
    write_adapter_contract,
    write_null_adapter,
    write_readiness_preview,
    write_adapter_package,
    read_latest_adapter_policy,
    read_latest_adapter_contract,
    read_latest_null_adapter,
    read_latest_readiness_preview,
    read_latest_adapter_package,
)
from app.paperclip_paper_execution_adapter_policy import (
    PaperclipPaperExecutionAdapterPolicy,
    DANGEROUS_FLAGS,
)


class TestSanitizer:
    def test_strips_order_action_keys_recursively(self):
        dangerous = {
            "nested": {
                key: {"value": "must-not-survive"}
                for key in (
                    "place_order", "execute_order", "send_order",
                    "market_order", "limit_order", "stop_loss_order",
                )
            }
        }
        assert sanitize_adapter_artifact(dangerous) == {"nested": {}}

    def test_dangerous_flags_forced_false(self):
        data = {flag: True for flag in list(DANGEROUS_FLAGS)[:5]}
        sanitized = sanitize_adapter_artifact(data)
        for flag in list(DANGEROUS_FLAGS)[:5]:
            assert sanitized[flag] is False, f"{flag} not forced false"

    def test_sensitive_keys_removed(self):
        data = {"secret": "abc123", "token": "xyz", "safe_key": "hello"}
        sanitized = sanitize_adapter_artifact(data)
        assert "secret" not in sanitized
        assert "token" not in sanitized
        assert sanitized["safe_key"] == "hello"

    def test_forbidden_structures_removed(self):
        data = {"broker_payload": {"data": 1}, "order_ticket": {"id": 2}, "safe": 3}
        sanitized = sanitize_adapter_artifact(data)
        assert "broker_payload" not in sanitized
        assert "order_ticket" not in sanitized
        assert sanitized["safe"] == 3

    def test_nested_sanitization(self):
        data = {
            "outer": {
                "runtime_authority_enabled": True,
                "inner": {"secret": "sensitive", "normal": "ok"},
            }
        }
        sanitized = sanitize_adapter_artifact(data)
        assert sanitized["outer"]["runtime_authority_enabled"] is False
        assert "secret" not in sanitized["outer"]["inner"]
        assert sanitized["outer"]["inner"]["normal"] == "ok"

    def test_sensitive_strings_redacted(self):
        data = {"key": "my_secret_token_value"}
        sanitized = sanitize_adapter_artifact(data)
        assert sanitized["key"] == "[REDACTED]"


class TestStoreReadWrite:
    def test_write_and_read_policy(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data = {"version": "cp16-v1", "enabled": False, "mode": "DISABLED"}
            path = write_adapter_policy(data, project_root=root)
            assert path.exists()
            read = read_latest_adapter_policy(project_root=root)
            assert read is not None
            assert read["version"] == "cp16-v1"

    def test_write_and_read_contract(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data = {"contract_id": "test-001", "status": "DISABLED_NOOP"}
            write_adapter_contract(data, project_root=root)
            read = read_latest_adapter_contract(project_root=root)
            assert read is not None
            assert read["contract_id"] == "test-001"

    def test_write_and_read_null_adapter(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data = {"adapter_id": "null-test", "result": "REFUSED_EXECUTION_BY_DESIGN"}
            write_null_adapter(data, project_root=root)
            read = read_latest_null_adapter(project_root=root)
            assert read is not None
            assert read["adapter_id"] == "null-test"

    def test_write_and_read_preview(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data = {"preview_id": "prev-test", "status": "PREVIEW_READY"}
            write_readiness_preview(data, project_root=root)
            read = read_latest_readiness_preview(project_root=root)
            assert read is not None
            assert read["preview_id"] == "prev-test"

    def test_write_and_read_package(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            policy = {"version": "cp16-v1"}
            contract = {"contract_id": "c-001"}
            null_adapter = {"adapter_id": "n-001"}
            preview = {"preview_id": "p-001"}
            write_adapter_package(policy, contract, null_adapter, preview, project_root=root)
            pkg = read_latest_adapter_package(project_root=root)
            assert pkg is not None
            assert pkg["contract"]["contract_id"] == "c-001"
            assert pkg["null_adapter"]["adapter_id"] == "n-001"

    def test_read_missing_returns_none(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            assert read_latest_adapter_policy(project_root=root) is None
            assert read_latest_adapter_contract(project_root=root) is None
            assert read_latest_null_adapter(project_root=root) is None
            assert read_latest_readiness_preview(project_root=root) is None
            assert read_latest_adapter_package(project_root=root) is None

    def test_read_corrupt_returns_none(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dd = root / "data" / "paperclip_paper_execution_adapter"
            dd.mkdir(parents=True)
            (dd / "latest_paper_execution_adapter_policy.json").write_text("not json")
            assert read_latest_adapter_policy(project_root=root) is None

    def test_read_non_object_json_returns_none(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dd = root / "data" / "paperclip_paper_execution_adapter"
            dd.mkdir(parents=True)
            (dd / "latest_paper_execution_adapter_contract.json").write_text("[]")
            assert read_latest_adapter_contract(project_root=root) is None
