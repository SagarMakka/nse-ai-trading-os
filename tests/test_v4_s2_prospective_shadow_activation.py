from datetime import date
from pathlib import Path

import pytest

from scripts.v4_s2_prospective_shadow import DIRS, manifest, regular_day, verify_contract


def test_frozen_identity_and_safety_contract():
    identity = verify_contract()
    assert identity["candidate_hash"] == "6b0c89cc186ac29ba31a06b414c985b2e921b3e8d75afcb49820c376b10270b5"
    assert identity["protocol_hash"] == "cf78aa79e475f3ddfb66a495a2ea4ccebd2334909accd29927b9b6808803f8d8"
    assert identity["git_clean"] is True


def test_session_calendar_boundary():
    assert regular_day(date(2026, 10, 14)) is True
    assert regular_day(date(2026, 10, 20)) is False
    assert regular_day(date(2026, 10, 17)) is False


def test_manifest_has_isolation_and_fail_closed_controls():
    identity = verify_contract()
    payload = manifest(date(2026, 10, 14), identity)
    assert set(DIRS) == {"raw", "signals", "cp3", "fills", "daily", "manifests", "incidents", "runtime"}
    assert payload["mode"] == "PROSPECTIVE_SHADOW"
    assert payload["read_only_market_data"] is True
    assert payload["simulated_fills_only"] is True
    assert payload["real_order_api"] is False
    assert payload["auto_entry"] is False
    assert payload["sealed_unseal_count"] == 0


def test_no_development_namespace_is_used():
    source = Path("scripts/v4_s2_prospective_shadow.py").read_text(encoding="utf-8")
    assert "data/processed" not in source
    assert "/var/lib/nse-v2" not in source

