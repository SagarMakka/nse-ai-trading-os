from __future__ import annotations

import json

from app.auto_healer_v2.io import write_state
from app.auto_healer_v2.provider_recovery import HealProviderWarmup
from app.auto_healer_v2.state_repair import HealStateFileCorrupt
from app.auto_healer_v2.verification import verify_action


def test_provider_verification_fails_empty_state(context_factory, tmp_path):
    provider = tmp_path / "provider_state.json"
    write_state(provider, {})
    ctx = context_factory(state_files={"provider": provider})

    verification = verify_action("HEAL_PROVIDER_WARMUP", ctx)

    assert verification.passed is False
    assert "provider_state_present" in verification.failed_checks


def test_provider_action_does_not_verify_auth_failed(context_factory, tmp_path):
    provider = tmp_path / "provider_state.json"
    write_state(
        provider,
        {
            "trading_mode": "PAPER",
            "provider_status": "AUTH_FAILED",
            "provider_readiness_state": "PROVIDER_AUTH_FAILED",
            "fresh_ltp_count": 30,
            "fresh_candle_count": 30,
        },
    )
    ctx = context_factory(state_files={"provider": provider})

    verification = HealProviderWarmup(5).verify(ctx)

    assert verification.passed is False
    assert "provider_not_auth_failed" in verification.failed_checks


def test_state_repair_verification_fails_without_backup(context_factory, tmp_path):
    repaired = tmp_path / "bad.json"
    write_state(repaired, {"entries_blocked": True})
    ctx = context_factory(state_files={"bad": repaired})

    verification = HealStateFileCorrupt(5).verify(ctx)

    assert verification.passed is False
    assert "backup_exists" in verification.failed_checks


def test_state_repair_execute_creates_backup_audit_and_valid_json(context_factory, tmp_path):
    bad = tmp_path / "bad.json"
    bad.write_text("{bad")
    ctx = context_factory(state_files={"bad": bad})

    out = HealStateFileCorrupt(5).execute(ctx)

    assert out.status == "SUCCESS"
    assert out.verification_result and out.verification_result.passed is True
    assert json.loads(bad.read_text())["entries_blocked"] is True
    assert (ctx.config.state_dir / "auto_healer_state_repair_audit.json").exists()
    assert list((ctx.config.state_dir / "corrupted").glob("bad.json_*.json"))
