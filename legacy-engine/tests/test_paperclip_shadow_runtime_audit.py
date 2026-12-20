from __future__ import annotations

from pathlib import Path
import sys
import json
import tempfile

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.storage import get_state_root

from app.paperclip_shadow_runtime_wiring import (
    PaperclipShadowRuntimeSettings,
    ShadowRuntimeWiringDecision,
    resolve_shadow_runtime_gate_config,
)
from app.paperclip_shadow_runtime_audit import (
    write_shadow_runtime_wiring_decision,
    write_shadow_runtime_gate_check,
    read_latest_shadow_runtime_wiring_decision,
    read_latest_shadow_runtime_gate_check,
    _sanitize_artifact,
    _shadow_dir,
    SHADOW_RUNTIME_DIR_REL,
)
from app.paperclip_fact_packet import build_fixture_fact_packet, compute_fact_hash
from app.paperclip_shadow_council import create_shadow_votes
from app.paperclip_shadow_verdict import aggregate_verdict
from app.paperclip_signature import FixtureHmacSigner
from app.paperclip_nonce_ledger import NonceLedger
from app.paperclip_verdict_protocol import build_signed_verdict
from app.paperclip_entry_verdict import build_entry_verdict_from_shadow, build_fixture_candidate, ENTRY_ACTION_SCOPE


def _fixture_context(seed: str = "cp7-audit") -> dict:
    fp = build_fixture_fact_packet(seed)
    fp["allowed_action_scope"] = list(ENTRY_ACTION_SCOPE)
    fp["fact_hash"] = compute_fact_hash(fp)
    votes = create_shadow_votes(fp)
    verdict = aggregate_verdict(fp, votes)
    verdict["action"] = "ENTER_SHADOW"
    verdict["action_effect"] = "NONE"
    cand = build_fixture_candidate()
    cand["fact_id"] = fp["fact_id"]
    cand["fact_hash"] = fp["fact_hash"]
    cand["run_id"] = fp["run_id"]
    cand["session_id"] = fp["session_id"]
    cand["cycle_id"] = fp["cycle_id"]
    cand["final30_lock_id"] = fp["final30_lock_id"]
    entry = build_entry_verdict_from_shadow(verdict, cand)
    for f in ("candidate_id", "symbol", "strategy_id", "direction", "entry_price_reference", "quantity", "stop_loss", "target"):
        verdict[f] = entry.get(f)
    verdict["action_effect"] = "ALLOW_PAPER_ENTRY"
    verdict["action_scope"] = list(ENTRY_ACTION_SCOPE)
    signer = FixtureHmacSigner()
    ledger = NonceLedger()
    signed = build_signed_verdict(verdict, fp, signer=signer, ledger=ledger)
    return {
        "candidate_record": {
            "candidate_id": cand.get("candidate_id"),
            "symbol": cand.get("symbol"),
            "strategy": cand.get("strategy_id"),
            "direction": cand.get("direction"),
            "entry_price": cand.get("entry_price_reference"),
            "quantity": cand.get("quantity"),
            "stop_loss": cand.get("stop_loss"),
            "target": cand.get("target"),
        },
        "run_id": fp.get("run_id"),
        "session_id": fp.get("session_id"),
        "cycle_id": fp.get("cycle_id"),
        "fact_id": fp.get("fact_id"),
        "fact_hash": fp.get("fact_hash"),
        "final30_lock_id": fp.get("final30_lock_id"),
        "final30_symbols": fp.get("final30_symbols"),
        "verdict_envelope": signed,
        "fact_packet": fp,
        "nonce_ledger_path": str(ledger._ledger_path),
        "trading_mode": "PAPER",
        "LIVE_NOT_ALLOWED": True,
        "live_order_enabled": False,
        "allow_live_trading": False,
        "real_broker_order_path_called": False,
        "credentials_printed": False,
    }


class TestSanitization:
    def test_sanitize_dict_removes_sensitive_keys(self):
        raw = {"candidate_id": "C1", "signature": "abc123", "secret": "s3cr3t", "capability_nonce": "n0nc3", "symbol": "RELIANCE"}
        clean = _sanitize_artifact(raw)
        assert clean.get("candidate_id") == "C1"
        assert clean.get("symbol") == "RELIANCE"
        assert "signature" not in clean
        assert "secret" not in clean
        assert "capability_nonce" not in clean

    def test_sanitize_removes_nonce(self):
        raw = {"inner": {"nonce": "xyz", "value": "ok"}}
        clean = _sanitize_artifact(raw)
        assert "nonce" not in clean["inner"]
        assert clean["inner"]["value"] == "ok"

    def test_sanitize_force_false_authority_flags(self):
        raw = {
            "runtime_authority_enabled": True,
            "production_required_enabled": True,
            "paperclip_can_execute_orders": True,
            "paperclip_can_execute_exits": True,
            "paperclip_can_execute_halts": True,
            "blocking_enabled": True,
            "required_mode_enabled": True,
        }
        clean = _sanitize_artifact(raw)
        assert clean["runtime_authority_enabled"] is False
        assert clean["production_required_enabled"] is False
        assert clean["paperclip_can_execute_orders"] is False
        assert clean["paperclip_can_execute_exits"] is False
        assert clean["paperclip_can_execute_halts"] is False
        assert clean["blocking_enabled"] is False
        assert clean["required_mode_enabled"] is False


class TestWriteRead:
    def test_write_decision_creates_file(self):
        dec = ShadowRuntimeWiringDecision.disabled_default()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = write_shadow_runtime_wiring_decision(dec, project_root=root)
            assert path.exists()
            data = json.loads(path.read_text(encoding="utf-8"))
            assert data["mode"] == "DISABLED"
            assert data["runtime_authority_enabled"] is False

    def test_write_check_creates_file(self):
        dec = ShadowRuntimeWiringDecision.disabled_default()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = write_shadow_runtime_gate_check(dec, project_root=root)
            assert path.exists()
            data = json.loads(path.read_text(encoding="utf-8"))
            assert data["status"] == "DEFAULT_DISABLED"

    def test_read_decision_none_when_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = read_latest_shadow_runtime_wiring_decision(project_root=Path(tmp))
            assert result is None

    def test_read_check_none_when_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = read_latest_shadow_runtime_gate_check(project_root=Path(tmp))
            assert result is None

    def test_roundtrip(self):
        ctx = _fixture_context("cp7-audit-rt")
        settings = PaperclipShadowRuntimeSettings(enabled=True, mode="SHADOW_VALIDATE")
        dec = resolve_shadow_runtime_gate_config(settings, context=ctx)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_shadow_runtime_wiring_decision(dec, project_root=root)
            write_shadow_runtime_gate_check(dec, project_root=root)
            d1 = read_latest_shadow_runtime_wiring_decision(project_root=root)
            d2 = read_latest_shadow_runtime_gate_check(project_root=root)
            assert d1 is not None
            assert d2 is not None
            assert d1["status"] == "RESOLVED_SHADOW"
            assert d1["runtime_authority_enabled"] is False

    def test_artifact_sanitized_no_sensitive(self):
        ctx = _fixture_context("cp7-audit-san")
        settings = PaperclipShadowRuntimeSettings(enabled=True, mode="SHADOW_VALIDATE")
        dec = resolve_shadow_runtime_gate_config(settings, context=ctx)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = write_shadow_runtime_wiring_decision(dec, project_root=root)
            raw = path.read_text(encoding="utf-8")
            assert "signature" not in raw.lower()
            assert "nonce" not in raw or "nonce_ledger" in raw or "nonce_consumed" in raw


class TestDirectory:
    def test_dir_default_returns_correct_relative(self):
        d = _shadow_dir()
        assert d.name == "paperclip_shadow_runtime"
        assert d.parent == get_state_root()

    def test_dir_create_makes_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            d = _shadow_dir(root, create=True)
            assert d.exists()
