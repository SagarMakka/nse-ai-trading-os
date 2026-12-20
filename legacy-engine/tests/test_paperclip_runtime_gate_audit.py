from __future__ import annotations

from pathlib import Path
import sys
import json
import tempfile
import os

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.storage import get_state_root

from app.paperclip_runtime_gate_policy import (
    RuntimeGatePolicyMode,
    resolve_runtime_gate_policy,
    RuntimeGatePolicyDecision,
)
from app.paperclip_runtime_gate_audit import (
    write_runtime_gate_policy_decision,
    write_runtime_gate_policy_check,
    read_latest_runtime_gate_policy_decision,
    read_latest_runtime_gate_policy_check,
    _sanitize_artifact,
    _gate_dir,
    RUNTIME_GATE_DIR_REL,
)


def test_sanitize_dict():
    raw = {"candidate_id": "C1", "signature": "abc123", "secret": "s3cr3t", "capability_nonce": "n0nc3", "symbol": "RELIANCE"}
    clean = _sanitize_artifact(raw)
    assert clean.get("candidate_id") == "C1"
    assert clean.get("symbol") == "RELIANCE"
    assert "signature" not in clean
    assert "secret" not in clean
    assert "capability_nonce" not in clean


def test_sanitize_nested():
    raw = {"inner": {"api_key": "abc", "nonce": "xyz", "value": "ok"}}
    clean = _sanitize_artifact(raw)
    assert clean["inner"].get("value") == "ok"
    assert "api_key" not in clean["inner"]
    assert "nonce" not in clean["inner"]


def test_sanitize_strings():
    raw = "this contains a secret token"
    assert _sanitize_artifact(raw) == "[REDACTED]"


def test_sanitize_normal_string():
    raw = "RELIANCE"
    assert _sanitize_artifact(raw) == raw


def test_sanitize_list():
    raw = [{"token": "abc"}, {"item": "ok"}]
    clean = _sanitize_artifact(raw)
    assert "token" not in clean[0]
    assert clean[1]["item"] == "ok"


def test_write_decision_creates_file():
    dec = RuntimeGatePolicyDecision.disabled_default()
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        path = write_runtime_gate_policy_decision(dec, project_root=root)
        assert path.exists()
        data = json.loads(path.read_text(encoding="utf-8"))
        assert data["mode"] == "DISABLED"
        assert data["runtime_authority_enabled"] is False


def test_write_check_creates_file():
    dec = RuntimeGatePolicyDecision.disabled_default()
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        path = write_runtime_gate_policy_check(dec, project_root=root)
        assert path.exists()
        data = json.loads(path.read_text(encoding="utf-8"))
        assert data["status"] == "DEFAULT_DISABLED"


def test_read_decision_none_when_missing():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        result = read_latest_runtime_gate_policy_decision(project_root=root)
        assert result is None


def test_read_check_none_when_missing():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        result = read_latest_runtime_gate_policy_check(project_root=root)
        assert result is None


def test_read_decision_after_write():
    dec = RuntimeGatePolicyDecision.disabled_default()
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        write_runtime_gate_policy_decision(dec, project_root=root)
        read = read_latest_runtime_gate_policy_decision(project_root=root)
        assert read is not None
        assert read["mode"] == "DISABLED"


def test_read_check_after_write():
    ctx = {"candidate_record": {"candidate_id": "C1", "symbol": "TCS"}, "run_id": "R1", "session_id": "S1", "cycle_id": "C1", "fact_id": "F1", "fact_hash": "H1", "final30_lock_id": "L1", "final30_symbols": ["TCS"], "verdict_envelope": {}, "fact_packet": {"run_id": "R1"}, "trading_mode": "PAPER", "LIVE_NOT_ALLOWED": True, "live_order_enabled": False, "allow_live_trading": False, "real_broker_order_path_called": False, "credentials_printed": False}
    dec = resolve_runtime_gate_policy(RuntimeGatePolicyMode.SHADOW_VALIDATE, context=ctx, fixture_mode=True)
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        write_runtime_gate_policy_check(dec, project_root=root)
        read = read_latest_runtime_gate_policy_check(project_root=root)
        assert read is not None
        assert read["status"] == "BLOCKED"


def test_write_decision_does_not_contain_sensitive_keys():
    ctx = {"candidate_record": {"candidate_id": "C1", "symbol": "TCS"}, "run_id": "R1", "session_id": "S1", "cycle_id": "C1", "fact_id": "F1", "fact_hash": "H1", "final30_lock_id": "L1", "final30_symbols": ["TCS"], "verdict_envelope": {"signature": "abc", "capability_nonce": "xyz"}, "fact_packet": {"run_id": "R1", "fact_hash": "H1"}, "trading_mode": "PAPER", "LIVE_NOT_ALLOWED": True, "live_order_enabled": False, "allow_live_trading": False, "real_broker_order_path_called": False, "credentials_printed": False}
    dec = resolve_runtime_gate_policy(RuntimeGatePolicyMode.SHADOW_VALIDATE, context=ctx, fixture_mode=True)
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        path = write_runtime_gate_policy_decision(dec, project_root=root)
        raw = path.read_text(encoding="utf-8")
        assert "signature" not in raw.lower() or "signature" not in raw
        assert "capability_nonce" not in raw


def test_gate_dir_default_returns_correct_relative():
    d = _gate_dir()
    assert d.name == "paperclip_runtime_gate"
    assert d.parent == get_state_root()


def test_gate_dir_create_makes_dir():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        d = _gate_dir(root, create=True)
        assert d.exists()
        assert d.is_dir()


def test_write_and_read_roundtrip_sanitized():
    dec = RuntimeGatePolicyDecision(
        mode="REQUIRED_TEST_ONLY",
        candidate_id="C1",
        symbol="TCS",
        nonce_ledger_path="/tmp/ledger.json",
    )
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        write_runtime_gate_policy_decision(dec, project_root=root)
        write_runtime_gate_policy_check(dec, project_root=root)
        d1 = read_latest_runtime_gate_policy_decision(project_root=root)
        d2 = read_latest_runtime_gate_policy_check(project_root=root)
        assert d1 is not None
        assert d2 is not None
        assert d1["candidate_id"] == "C1"
        assert d2["candidate_id"] == "C1"


def test_audit_never_contains_runtime_authority_enabled_true():
    dec = RuntimeGatePolicyDecision.disabled_default()
    assert dec.runtime_authority_enabled is False
    dec_dict = dec.to_dict()
    assert dec_dict["production_required_enabled"] is False
    assert dec_dict["runtime_authority_enabled"] is False


def test_sanitizer_forces_all_authority_flags_false():
    clean = _sanitize_artifact({
        "runtime_authority_enabled": True,
        "production_required_enabled": True,
        "paperclip_can_execute_orders": True,
        "paperclip_can_execute_exits": True,
        "paperclip_can_execute_halts": True,
    })
    assert not any(clean.values())


def test_atomic_writer_failure_does_not_create_authority_artifact(monkeypatch, tmp_path):
    import app.paperclip_runtime_gate_audit as audit
    destination = tmp_path / "data" / "paperclip_runtime_gate" / "latest_runtime_gate_policy_decision.json"

    def fail_replace(self, target):
        raise OSError("injected write failure")

    monkeypatch.setattr(Path, "replace", fail_replace)
    try:
        audit.write_runtime_gate_policy_decision(RuntimeGatePolicyDecision.disabled_default(), project_root=tmp_path)
    except OSError:
        pass
    else:
        raise AssertionError("write failure must propagate")
    assert destination.exists() is False
