import json
from pathlib import Path

import pytest

from app.paperclip_execution_design_store import (
    read_latest_execution_authority_contract,
    read_latest_execution_design_decision,
    read_latest_execution_design_evidence,
    read_latest_execution_safety_contract,
    sanitize_execution_design_artifact,
    write_execution_authority_contract,
    write_execution_design_decision,
    write_execution_design_evidence,
    write_execution_safety_contract,
)

# ---------------------------------------------------------------------------
# sanitize_execution_design_artifact – sensitive key stripping
# ---------------------------------------------------------------------------

_SENSITIVE_KEYS = [
    "raw_nonce",
    "nonce",
    "signature",
    "secret",
    "token",
    "auth",
    "bearer",
    "access_token",
    "api_key",
    "capability_nonce",
    "client_id",
    "credential",
    "password",
    "private_key",
    "authorization",
    "authentication",
    ".env",
    "auth_header",
    "my_auth",
    "AUTH",
    "TOKEN",
    "SECRET",
    "Signature",
    "Raw_Nonce",
]


class TestSanitizeStripsSensitiveKeys:
    @pytest.mark.parametrize("key", _SENSITIVE_KEYS)
    def test_sensitive_key_is_stripped(self, key: str) -> None:
        artifact = {"safe_key": "hello", key: "should_be_removed"}
        result = sanitize_execution_design_artifact(artifact)
        assert key not in result
        assert result.get("safe_key") == "hello"

    def test_non_sensitive_keys_are_preserved(self) -> None:
        artifact = {"foo": "bar", "count": 42, "enabled": True}
        result = sanitize_execution_design_artifact(artifact)
        assert result == {"foo": "bar", "count": 42, "enabled": True}


# ---------------------------------------------------------------------------
# sanitize_execution_design_artifact – forced false flags
# ---------------------------------------------------------------------------

_FORCED_FALSE_FLAGS = [
    ("runtime_authority_enabled", False),
    ("paperclip_paper_execution_enabled", False),
    ("production_required_enabled", False),
    ("required_mode_enabled", False),
    ("blocking_enabled", False),
    ("enforcement_enabled", False),
    ("automatic_promotion_enabled", False),
    ("runtime_config_mutated", False),
    ("session_loop_wired", False),
    ("agent_bridge_modified", False),
    ("broker_path_modified", False),
    ("paperclip_can_execute_orders", False),
    ("paperclip_can_execute_exits", False),
    ("paperclip_can_execute_halts", False),
    ("order_execution_changed", False),
    ("exit_execution_changed", False),
    ("halt_execution_changed", False),
    ("broker_path_reached", False),
    ("order_executed", False),
    ("exit_executed", False),
    ("halt_executed", False),
    ("live_trading_enabled", False),
]


class TestSanitizeForcesFlagsFalse:
    @pytest.mark.parametrize("flag_name,expected", _FORCED_FALSE_FLAGS)
    def test_flag_forced_false(self, flag_name: str, expected: bool) -> None:
        artifact = {flag_name: True}
        result = sanitize_execution_design_artifact(artifact)
        assert result.get(flag_name) is expected

    @pytest.mark.parametrize("flag_name,expected", _FORCED_FALSE_FLAGS)
    def test_flag_forced_false_even_when_false(self, flag_name: str, expected: bool) -> None:
        artifact = {flag_name: False}
        result = sanitize_execution_design_artifact(artifact)
        assert result.get(flag_name) is expected

    @pytest.mark.parametrize("flag_name,expected", _FORCED_FALSE_FLAGS)
    def test_flag_not_present_is_not_added(self, flag_name: str, expected: bool) -> None:
        artifact: dict = {}
        result = sanitize_execution_design_artifact(artifact)
        assert flag_name not in result


# ---------------------------------------------------------------------------
# sanitize_execution_design_artifact – nested structures
# ---------------------------------------------------------------------------


class TestSanitizeNested:
    def test_nested_dict_strips_sensitive_keys(self) -> None:
        artifact = {"outer": {"inner_secret": "value", "keep": 1}}
        result = sanitize_execution_design_artifact(artifact)
        assert "inner_secret" not in result["outer"]
        assert result["outer"]["keep"] == 1

    def test_list_strips_sensitive_keys_in_dicts(self) -> None:
        artifact = [{"safe": 1, "token": "x"}, {"safe": 2}]
        result = sanitize_execution_design_artifact(artifact)
        assert result == [{"safe": 1}, {"safe": 2}]

    def test_sensitive_string_value_is_redacted(self) -> None:
        artifact = {"key": "my_secret_token_here"}
        result = sanitize_execution_design_artifact(artifact)
        assert result == {"key": "[REDACTED]"}

    def test_sensitive_string_value_in_nested(self) -> None:
        artifact = {"nested": {"key": "contains_bearer_in_text"}}
        result = sanitize_execution_design_artifact(artifact)
        assert result == {"nested": {"key": "[REDACTED]"}}


# ---------------------------------------------------------------------------
# Read functions – missing / corrupt artifacts
# ---------------------------------------------------------------------------


class TestReadMissingArtifacts:
    def test_missing_decision_returns_none(self, tmp_path: Path) -> None:
        assert read_latest_execution_design_decision(tmp_path) is None

    def test_missing_authority_contract_returns_none(self, tmp_path: Path) -> None:
        assert read_latest_execution_authority_contract(tmp_path) is None

    def test_missing_safety_contract_returns_none(self, tmp_path: Path) -> None:
        assert read_latest_execution_safety_contract(tmp_path) is None

    def test_missing_evidence_returns_none(self, tmp_path: Path) -> None:
        assert read_latest_execution_design_evidence(tmp_path) is None


class TestReadCorruptArtifacts:
    @pytest.fixture
    def corrupt_dir(self, tmp_path: Path) -> Path:
        d = tmp_path / "data" / "paperclip_execution_design"
        d.mkdir(parents=True)
        return d

    def test_corrupt_decision_returns_none(self, corrupt_dir: Path) -> None:
        (corrupt_dir / "latest_execution_design_decision.json").write_text(
            "{invalid json}", encoding="utf-8"
        )
        assert read_latest_execution_design_decision(corrupt_dir.parent.parent) is None

    def test_corrupt_authority_returns_none(self, corrupt_dir: Path) -> None:
        (corrupt_dir / "latest_execution_authority_contract.json").write_text(
            "{invalid json}", encoding="utf-8"
        )
        assert read_latest_execution_authority_contract(corrupt_dir.parent.parent) is None

    def test_corrupt_safety_returns_none(self, corrupt_dir: Path) -> None:
        (corrupt_dir / "latest_execution_safety_contract.json").write_text(
            "{invalid json}", encoding="utf-8"
        )
        assert read_latest_execution_safety_contract(corrupt_dir.parent.parent) is None

    def test_corrupt_evidence_returns_none(self, corrupt_dir: Path) -> None:
        (corrupt_dir / "latest_execution_design_evidence.json").write_text(
            "{invalid json}", encoding="utf-8"
        )
        assert read_latest_execution_design_evidence(corrupt_dir.parent.parent) is None


# ---------------------------------------------------------------------------
# Atomic write
# ---------------------------------------------------------------------------


class TestAtomicWriteDecision:
    def test_writes_decision(self, tmp_path: Path) -> None:
        decision = {"action": "buy", "symbol": "RELIANCE"}
        result = write_execution_design_decision(decision, tmp_path)
        assert "decision" in result
        assert result["decision"].exists()
        data = json.loads(result["decision"].read_text(encoding="utf-8"))
        assert data["action"] == "buy"
        assert data["symbol"] == "RELIANCE"

    def test_decision_sanitized_on_write(self, tmp_path: Path) -> None:
        decision = {"action": "sell", "token": "should_not_appear"}
        result = write_execution_design_decision(decision, tmp_path)
        data = json.loads(result["decision"].read_text(encoding="utf-8"))
        assert "token" not in data
        assert data["action"] == "sell"


class TestAtomicWriteAuthorityContract:
    def test_writes_contract(self, tmp_path: Path) -> None:
        contract = {"authority": "chief", "rules": ["r1"]}
        result = write_execution_authority_contract(contract, tmp_path)
        assert "contract" in result
        assert result["contract"].exists()
        data = json.loads(result["contract"].read_text(encoding="utf-8"))
        assert data["authority"] == "chief"

    def test_contract_sanitized(self, tmp_path: Path) -> None:
        contract = {"authority": "chief", "bearer": "xyz"}
        result = write_execution_authority_contract(contract, tmp_path)
        data = json.loads(result["contract"].read_text(encoding="utf-8"))
        assert "bearer" not in data


class TestAtomicWriteSafetyContract:
    def test_writes_safety_contract(self, tmp_path: Path) -> None:
        contract = {"max_loss": 0.05, "stop_loss": True}
        result = write_execution_safety_contract(contract, tmp_path)
        assert "safety_contract" in result
        assert result["safety_contract"].exists()
        data = json.loads(result["safety_contract"].read_text(encoding="utf-8"))
        assert data["max_loss"] == 0.05

    def test_safety_contract_sanitized(self, tmp_path: Path) -> None:
        contract = {"max_loss": 0.05, "secret": "shh"}
        result = write_execution_safety_contract(contract, tmp_path)
        data = json.loads(result["safety_contract"].read_text(encoding="utf-8"))
        assert "secret" not in data


class TestAtomicWriteEvidence:
    def test_writes_evidence(self, tmp_path: Path) -> None:
        evidence = {"event": "halt", "reason": "circuit_breaker"}
        result = write_execution_design_evidence(evidence, tmp_path)
        assert "evidence" in result
        assert result["evidence"].exists()
        data = json.loads(result["evidence"].read_text(encoding="utf-8"))
        assert data["event"] == "halt"

    def test_evidence_sanitized(self, tmp_path: Path) -> None:
        evidence = {"event": "halt", "nonce": 12345}
        result = write_execution_design_evidence(evidence, tmp_path)
        data = json.loads(result["evidence"].read_text(encoding="utf-8"))
        assert "nonce" not in data


# ---------------------------------------------------------------------------
# Write-then-read round trip
# ---------------------------------------------------------------------------


class TestRoundTrip:
    def test_decision_round_trip(self, tmp_path: Path) -> None:
        decision = {"action": "buy", "quantity": 100, "runtime_authority_enabled": True}
        write_execution_design_decision(decision, tmp_path)
        loaded = read_latest_execution_design_decision(tmp_path)
        assert loaded is not None
        assert loaded["action"] == "buy"
        assert loaded["quantity"] == 100
        assert loaded["runtime_authority_enabled"] is False

    def test_authority_contract_round_trip(self, tmp_path: Path) -> None:
        contract = {"authority": "admin", "level": 3}
        write_execution_authority_contract(contract, tmp_path)
        loaded = read_latest_execution_authority_contract(tmp_path)
        assert loaded is not None
        assert loaded["authority"] == "admin"
        assert loaded["level"] == 3

    def test_safety_contract_round_trip(self, tmp_path: Path) -> None:
        contract = {"max_drawdown": 0.1, "enforcement_enabled": True}
        write_execution_safety_contract(contract, tmp_path)
        loaded = read_latest_execution_safety_contract(tmp_path)
        assert loaded is not None
        assert loaded["max_drawdown"] == 0.1
        assert loaded["enforcement_enabled"] is False

    def test_evidence_round_trip(self, tmp_path: Path) -> None:
        evidence = {"event_id": 42, "description": "test"}
        write_execution_design_evidence(evidence, tmp_path)
        loaded = read_latest_execution_design_evidence(tmp_path)
        assert loaded is not None
        assert loaded["event_id"] == 42
        assert loaded["description"] == "test"
