from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.paperclip_paper_execution_rehearsal_store import (
    REHEARSAL_DIR_REL,
    sanitize_rehearsal_artifact,
    write_rehearsal_policy,
    write_rehearsal_contract,
    write_rehearsal_harness,
    write_rehearsal_report,
    write_rehearsal_package,
    read_latest_rehearsal_policy,
    read_latest_rehearsal_contract,
    read_latest_rehearsal_harness,
    read_latest_rehearsal_report,
    read_latest_rehearsal_package,
)
from app.storage import get_state_root


def _clean_store():
    store_dir = get_state_root() / "paperclip_paper_execution_rehearsal"
    if store_dir.exists():
        for f in store_dir.iterdir():
            f.unlink()
        store_dir.rmdir()


@pytest.fixture(autouse=True)
def clean_store():
    _clean_store()
    yield
    _clean_store()


class TestSanitizerSensitiveKeys:
    def test_sanitizer_removes_dangerous_flags(self):
        data = {
            "can_execute_order": True,
            "runtime_authority_enabled": True,
            "broker_payload_created": True,
            "safe_key": "hello",
        }
        result = sanitize_rehearsal_artifact(data)
        assert result.get("can_execute_order") is False
        assert result.get("runtime_authority_enabled") is False
        assert result.get("broker_payload_created") is False
        assert result.get("safe_key") == "hello"

    def test_sanitizer_strips_sensitive_keys(self):
        data = {
            "secret_token": "abc123",
            "dhan_access_token": "secret",
            "safe_key": "keep",
        }
        result = sanitize_rehearsal_artifact(data)
        assert "secret_token" not in result
        assert "dhan_access_token" not in result
        assert result.get("safe_key") == "keep"

    def test_sanitizer_strips_forbidden_structures(self):
        data = {
            "broker_payload": {"qty": 10},
            "order_ticket": {"id": "123"},
            "paper_broker": "callable",
            "safe_key": "keep",
        }
        result = sanitize_rehearsal_artifact(data)
        assert "broker_payload" not in result
        assert "order_ticket" not in result
        assert "paper_broker" not in result
        assert result.get("safe_key") == "keep"

    def test_sanitizer_strips_order_actions_and_broker_provider_references(self):
        data = {
            "nested": {
                "place_order": {},
                "execute_order": {},
                "send_order": {},
                "broker_client": "unsafe",
                "provider_endpoint": "unsafe",
            }
        }
        assert sanitize_rehearsal_artifact(data) == {"nested": {}}

    def test_sanitizer_handles_nested_dicts(self):
        data = {
            "nested": {
                "can_execute_order": True,
                "inner": {"runtime_authority_enabled": True},
            }
        }
        result = sanitize_rehearsal_artifact(data)
        assert result["nested"].get("can_execute_order") is False
        assert result["nested"]["inner"].get("runtime_authority_enabled") is False

    def test_sanitizer_handles_lists(self):
        data = [{"can_execute_order": True}, "safe"]
        result = sanitize_rehearsal_artifact(data)
        assert result[0].get("can_execute_order") is False
        assert result[1] == "safe"

    def test_sanitizer_redacts_sensitive_strings(self):
        data = {"key": "my_dhan_access_token_value"}
        result = sanitize_rehearsal_artifact(data)
        assert result.get("key") == "[REDACTED]"


class TestWriteAndRead:
    def test_write_policy(self, tmp_path):
        path = write_rehearsal_policy({"version": "test"}, project_root=tmp_path)
        assert path.exists()
        assert path.parent.name == "paperclip_paper_execution_rehearsal"

    def test_write_contract(self, tmp_path):
        path = write_rehearsal_contract({"contract_id": "c1"}, project_root=tmp_path)
        assert path.exists()

    def test_write_harness(self, tmp_path):
        path = write_rehearsal_harness({"harness_id": "h1"}, project_root=tmp_path)
        assert path.exists()

    def test_write_report(self, tmp_path):
        path = write_rehearsal_report({"report_id": "r1"}, project_root=tmp_path)
        assert path.exists()

    def test_write_package(self, tmp_path):
        path = write_rehearsal_package(
            {"policy": True},
            {"contract": True},
            {"harness": True},
            {"report": True},
            project_root=tmp_path,
        )
        assert path.exists()

    def test_round_trip_policy(self, tmp_path):
        data = {"version": "cp17-v1", "enabled": False}
        write_rehearsal_policy(data, project_root=tmp_path)
        read = read_latest_rehearsal_policy(project_root=tmp_path)
        assert read is not None
        assert read.get("version") == "cp17-v1"

    def test_round_trip_contract(self, tmp_path):
        data = {"contract_id": "c1", "status": "READY"}
        write_rehearsal_contract(data, project_root=tmp_path)
        read = read_latest_rehearsal_contract(project_root=tmp_path)
        assert read is not None
        assert read.get("contract_id") == "c1"

    def test_round_trip_package(self, tmp_path):
        data = {
            "version": "cp17-v1",
            "policy": {"enabled": False},
            "contract": {"status": "ready"},
            "harness": {"result": "ok"},
            "report": {"status": "ready"},
        }
        write_rehearsal_package(
            data["policy"], data["contract"],
            data["harness"], data["report"],
            project_root=tmp_path,
        )
        read = read_latest_rehearsal_package(project_root=tmp_path)
        assert read is not None

    def test_read_nonexistent_returns_none(self, tmp_path):
        assert read_latest_rehearsal_policy(project_root=tmp_path) is None

    def test_read_corrupt_returns_none(self, tmp_path):
        store = tmp_path / REHEARSAL_DIR_REL
        store.mkdir(parents=True)
        (store / "latest_paper_execution_rehearsal_contract.json").write_text(
            "{not-json", encoding="utf-8"
        )
        assert read_latest_rehearsal_contract(project_root=tmp_path) is None

    def test_read_non_object_json_returns_none(self, tmp_path):
        store = tmp_path / REHEARSAL_DIR_REL
        store.mkdir(parents=True)
        (store / "latest_paper_execution_rehearsal_contract.json").write_text(
            "[]", encoding="utf-8"
        )
        assert read_latest_rehearsal_contract(project_root=tmp_path) is None


class TestSanitizerOnWrite:
    def test_write_forces_dangerous_flags_false(self, tmp_path):
        data = {"can_execute_order": True, "safe": "keep"}
        write_rehearsal_policy(data, project_root=tmp_path)
        read = read_latest_rehearsal_policy(project_root=tmp_path)
        assert read.get("can_execute_order") is False
        assert read.get("safe") == "keep"

    def test_write_strips_sensitive(self, tmp_path):
        data = {"secret_token": "abc", "visible": "yes"}
        write_rehearsal_policy(data, project_root=tmp_path)
        read = read_latest_rehearsal_policy(project_root=tmp_path)
        assert "secret_token" not in read
        assert read.get("visible") == "yes"
