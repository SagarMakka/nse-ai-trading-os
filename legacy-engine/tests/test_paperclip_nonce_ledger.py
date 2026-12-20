from __future__ import annotations

from pathlib import Path
import json
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.paperclip_nonce_ledger import (
    generate_capability_nonce,
    hash_nonce,
    NonceLedger,
)


def test_nonce_generated_with_sufficient_entropy():
    n1 = generate_capability_nonce()
    n2 = generate_capability_nonce()
    assert len(n1) >= 32
    assert n1 != n2


def test_nonce_hash_is_deterministic():
    raw = "test-nonce-value"
    h1 = hash_nonce(raw)
    h2 = hash_nonce(raw)
    assert h1 == h2


def test_nonce_hash_differs_for_different_nonces():
    h1 = hash_nonce("nonce-a")
    h2 = hash_nonce("nonce-b")
    assert h1 != h2


def test_ledger_stores_hash_not_raw_nonce(tmp_path):
    ledger = NonceLedger(ledger_path=tmp_path / "nonce_ledger.json")
    nonce = ledger.issue_nonce(
        run_id="r1", session_id="s1", cycle_id="c1",
        fact_hash="fh1", action_scope=["SHADOW_ONLY"],
    )
    assert "raw_nonce" in nonce
    assert "nonce_hash" in nonce
    assert nonce["nonce_hash"] == hash_nonce(nonce["raw_nonce"])


def test_issue_and_validate_nonce(tmp_path):
    ledger = NonceLedger(ledger_path=tmp_path / "nonce_ledger.json")
    nonce = ledger.issue_nonce(
        run_id="r1", session_id="s1", cycle_id="c1",
        fact_hash="fh1", action_scope=["SHADOW_ONLY"],
    )
    valid, reasons = ledger.validate_nonce(
        nonce,
        run_id="r1", session_id="s1", cycle_id="c1",
        fact_hash="fh1", expected_action_scope=["SHADOW_ONLY"],
    )
    assert valid is True
    assert reasons == []


def test_expired_nonce_rejected(tmp_path):
    ledger = NonceLedger(ledger_path=tmp_path / "nonce_ledger.json")
    nonce = ledger.issue_nonce(
        run_id="r1", session_id="s1", cycle_id="c1",
        fact_hash="fh1", action_scope=["SHADOW_ONLY"],
    )
    nonce["expires_at_ist"] = "2000-01-01T00:00:00+05:30"
    valid, reasons = ledger.validate_nonce(nonce)
    assert valid is False
    assert any("expired" in r for r in reasons)


def test_consumed_nonce_rejected(tmp_path):
    ledger = NonceLedger(ledger_path=tmp_path / "nonce_ledger.json")
    nonce = ledger.issue_nonce(
        run_id="r1", session_id="s1", cycle_id="c1",
        fact_hash="fh1", action_scope=["SHADOW_ONLY"],
    )
    ledger.consume_nonce(nonce["nonce_hash"])
    valid, reasons = ledger.validate_nonce(nonce)
    assert valid is False
    assert any("consumed" in r for r in reasons)


def test_consume_nonce_once(tmp_path):
    ledger = NonceLedger(ledger_path=tmp_path / "nonce_ledger.json")
    nonce = ledger.issue_nonce(
        run_id="r1", session_id="s1", cycle_id="c1",
        fact_hash="fh1", action_scope=["SHADOW_ONLY"],
    )
    assert ledger.consume_nonce(nonce["nonce_hash"]) is True
    assert ledger.consume_nonce(nonce["nonce_hash"]) is False


def test_is_consumed(tmp_path):
    ledger = NonceLedger(ledger_path=tmp_path / "nonce_ledger.json")
    nonce = ledger.issue_nonce(
        run_id="r1", session_id="s1", cycle_id="c1",
        fact_hash="fh1", action_scope=["SHADOW_ONLY"],
    )
    assert ledger.is_consumed(nonce["nonce_hash"]) is False
    ledger.consume_nonce(nonce["nonce_hash"])
    assert ledger.is_consumed(nonce["nonce_hash"]) is True


def test_run_id_mismatch_rejected(tmp_path):
    ledger = NonceLedger(ledger_path=tmp_path / "nonce_ledger.json")
    nonce = ledger.issue_nonce(
        run_id="r1", session_id="s1", cycle_id="c1",
        fact_hash="fh1", action_scope=["SHADOW_ONLY"],
    )
    valid, reasons = ledger.validate_nonce(nonce, run_id="r2")
    assert valid is False
    assert any("run_id mismatch" in r for r in reasons)


def test_scope_mismatch_rejected(tmp_path):
    ledger = NonceLedger(ledger_path=tmp_path / "nonce_ledger.json")
    nonce = ledger.issue_nonce(
        run_id="r1", session_id="s1", cycle_id="c1",
        fact_hash="fh1", action_scope=["SHADOW_ONLY"],
    )
    valid, reasons = ledger.validate_nonce(nonce, expected_action_scope=["LIVE"])
    assert valid is False
    assert any("action_scope mismatch" in r for r in reasons)


def test_ledger_persists_across_reload(tmp_path):
    ledger_path = tmp_path / "nonce_ledger.json"
    ledger1 = NonceLedger(ledger_path=ledger_path)
    nonce = ledger1.issue_nonce(
        run_id="r1", session_id="s1", cycle_id="c1",
        fact_hash="fh1", action_scope=["SHADOW_ONLY"],
    )
    ledger1.consume_nonce(nonce["nonce_hash"])

    ledger2 = NonceLedger(ledger_path=ledger_path)
    assert ledger2.is_consumed(nonce["nonce_hash"]) is True


def test_missing_nonce_hash_rejected(tmp_path):
    ledger = NonceLedger(ledger_path=tmp_path / "nonce_ledger.json")
    valid, reasons = ledger.validate_nonce({"nonce_hash": ""})
    assert valid is False


def test_nonce_entropy_is_64_hex_chars():
    nonce = generate_capability_nonce()
    assert len(nonce) == 64
    assert all(c in "0123456789abcdef" for c in nonce)


def test_invalid_and_naive_nonce_timestamps_rejected(tmp_path):
    ledger = NonceLedger(ledger_path=tmp_path / "nonce_ledger.json")
    nonce = ledger.issue_nonce(
        run_id="r1", session_id="s1", cycle_id="c1",
        fact_hash="fh1", action_scope=["SHADOW_ONLY"],
    )
    nonce["expires_at_ist"] = "not-a-timestamp"
    assert ledger.validate_nonce(nonce)[0] is False
    nonce["expires_at_ist"] = "2099-01-01T00:00:00"
    assert ledger.validate_nonce(nonce)[0] is False


def test_failed_consume_preserves_disk_and_memory(monkeypatch, tmp_path):
    ledger_path = tmp_path / "nonce_ledger.json"
    ledger_path.write_text(json.dumps({"consumed_nonces": {"existing": {}}}), encoding="utf-8")
    before = ledger_path.read_bytes()
    ledger = NonceLedger(ledger_path=ledger_path)

    def fail_save():
        raise OSError("injected write failure")

    monkeypatch.setattr(ledger, "_save", fail_save)
    try:
        ledger.consume_nonce("new-nonce-hash")
    except OSError:
        pass
    else:
        raise AssertionError("consume should propagate persistence failure")

    assert ledger_path.read_bytes() == before
    assert ledger.is_consumed("existing") is True
    assert ledger.is_consumed("new-nonce-hash") is False


def test_corrupt_ledger_fails_closed_without_overwrite(tmp_path):
    ledger_path = tmp_path / "nonce_ledger.json"
    ledger_path.write_text("not-json", encoding="utf-8")
    ledger = NonceLedger(ledger_path=ledger_path)
    nonce = ledger.issue_nonce(
        run_id="r1", session_id="s1", cycle_id="c1",
        fact_hash="fh1", action_scope=["SHADOW_ONLY"],
    )
    valid, reasons = ledger.validate_nonce(nonce)
    assert valid is False
    assert any("corrupt" in reason for reason in reasons)
    try:
        ledger.consume_nonce(nonce["nonce_hash"])
    except OSError:
        pass
    else:
        raise AssertionError("corrupt ledger must fail closed")
    assert ledger_path.read_text(encoding="utf-8") == "not-json"
