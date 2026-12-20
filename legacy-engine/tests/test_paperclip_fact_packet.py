from __future__ import annotations

import hashlib
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.paperclip_fact_packet import (
    FactPacketBuilder,
    build_fixture_fact_packet,
    compute_fact_hash,
    FACT_PACKET_SCHEMA_VERSION,
    ALLOWED_ACTION_SCOPE,
    SOURCE,
)


def test_fixture_packet_has_required_fields():
    packet = build_fixture_fact_packet()
    required = {
        "schema_version", "fact_id", "fact_hash", "issued_at_ist",
        "expires_at_ist", "run_id", "session_id", "cycle_id",
        "market_phase", "final30_lock_id", "final30_lock_hash",
        "final30_symbols", "symbol_facts", "position_facts",
        "order_facts", "risk_limit_facts", "provider_readiness_facts",
        "runtime_blockers", "allowed_action_scope", "source",
    }
    assert required <= set(packet.keys()), f"Missing: {required - set(packet.keys())}"


def test_fixture_packet_source_and_scope():
    packet = build_fixture_fact_packet()
    assert packet["source"] == SOURCE
    assert packet["allowed_action_scope"] == ALLOWED_ACTION_SCOPE
    assert packet["schema_version"] == FACT_PACKET_SCHEMA_VERSION


def test_fixture_packet_has_no_secrets():
    packet = build_fixture_fact_packet()
    serialized = json.dumps(packet)
    for forbidden in ("access_token", "api_key", "authorization", "bearer",
                      "client_id", "dhan", "password", "secret", "token"):
        assert forbidden.lower() not in serialized.lower(), f"Found secret pattern: {forbidden}"


def test_fixture_packet_has_no_env_content():
    packet = build_fixture_fact_packet()
    serialized = json.dumps(packet)
    assert ".env" not in serialized
    assert "DHAN" not in serialized.upper() or all(
        p not in serialized.upper()
        for p in ("DHAN_ACCESS_TOKEN", "DHAN_CLIENT_ID")
    )


def test_fixture_packet_deterministic_hash():
    p1 = build_fixture_fact_packet("test-seed")
    p2 = build_fixture_fact_packet("test-seed")
    assert p1["fact_hash"] == p2["fact_hash"]
    assert p1["fact_id"] == p2["fact_id"]


def test_different_seed_different_hash():
    p1 = build_fixture_fact_packet("seed-a")
    p2 = build_fixture_fact_packet("seed-b")
    assert p1["fact_hash"] != p2["fact_hash"]


def test_final30_scope_preserved():
    packet = build_fixture_fact_packet()
    assert len(packet["final30_symbols"]) > 0
    assert packet["final30_symbols"] == ["FIXTURE1", "FIXTURE2", "FIXTURE3"]


def test_compute_fact_hash_deterministic():
    data = {"a": 1, "b": 2}
    h1 = compute_fact_hash(data)
    h2 = compute_fact_hash(data)
    assert h1 == h2


def test_compute_fact_hash_changes_with_data():
    h1 = compute_fact_hash({"a": 1})
    h2 = compute_fact_hash({"a": 2})
    assert h1 != h2


def test_builder_redacts_secrets():
    builder = FactPacketBuilder()
    packet = builder.build(
        run_id="test-run",
        session_id="test-session",
        cycle_id="test-cycle",
        market_phase="MARKET_OPEN",
        symbol_facts={
            "SYMBOL1": {
                "ltp": 100.0,
                "access_token": "should-be-redacted",
                "secret_key": "should-be-redacted",
            }
        },
    )
    serialized = json.dumps(packet)
    assert "should-be-redacted" not in serialized


def test_builder_redacts_dotenv_and_auth_header_shapes():
    packet = FactPacketBuilder().build(
        run_id="r", session_id="s", cycle_id="c", market_phase="MARKET_OPEN",
        final30_symbols=["INFY"],
        symbol_facts={"INFY": {".env": "PRIVATE=1", "auth_header": "private"}},
    )
    serialized = json.dumps(packet)
    assert ".env" not in serialized
    assert "PRIVATE=1" not in serialized
    assert "auth_header" not in serialized


def test_builder_drops_symbol_facts_outside_final30():
    packet = FactPacketBuilder().build(
        run_id="r", session_id="s", cycle_id="c", market_phase="MARKET_OPEN",
        final30_symbols=["INFY"],
        symbol_facts={"INFY": {"ltp": 1}, "OUTSIDE": {"ltp": 2}},
    )
    assert packet["symbol_facts"] == {"INFY": {"ltp": 1}}


def test_fact_hash_ignores_packet_transport_timestamps():
    packet = build_fixture_fact_packet("timestamp-seed")
    changed = dict(packet)
    changed["issued_at_ist"] = "2099-01-01T00:00:00+05:30"
    changed["expires_at_ist"] = "2099-01-01T00:05:00+05:30"
    assert compute_fact_hash(packet) == compute_fact_hash(changed)


def test_builder_final30_scope():
    builder = FactPacketBuilder()
    packet = builder.build(
        run_id="r1", session_id="s1", cycle_id="c1",
        market_phase="MARKET_OPEN",
        final30_symbols=["INFY", "TCS"],
    )
    assert packet["final30_symbols"] == ["INFY", "TCS"]


def test_packet_hash_equals_compute_fact_hash():
    packet = build_fixture_fact_packet()
    expected = compute_fact_hash(packet)
    assert packet["fact_hash"] == expected


def test_extra_fields_do_not_break_hash_contract():
    builder = FactPacketBuilder()
    p1 = builder.build(run_id="x", session_id="y", cycle_id="z", market_phase="M1")
    p2 = builder.build(run_id="x", session_id="y", cycle_id="z", market_phase="M1", runtime_blockers=["test"])
    assert p1["fact_hash"] != p2["fact_hash"]


def test_fact_id_is_deterministic():
    builder = FactPacketBuilder()
    p1 = builder.build(run_id="r1", session_id="s1", cycle_id="c1", market_phase="M1")
    p2 = builder.build(run_id="r1", session_id="s1", cycle_id="c1", market_phase="M1")
    assert p1["fact_id"] == p2["fact_id"]


def test_fact_id_differs_for_different_run():
    builder = FactPacketBuilder()
    p1 = builder.build(run_id="r1", session_id="s1", cycle_id="c1", market_phase="M1")
    p2 = builder.build(run_id="r2", session_id="s1", cycle_id="c1", market_phase="M1")
    assert p1["fact_id"] != p2["fact_id"]


def test_packet_does_not_contain_credentials_printed():
    packet = build_fixture_fact_packet()
    assert "credentials_printed" not in json.dumps(packet)
