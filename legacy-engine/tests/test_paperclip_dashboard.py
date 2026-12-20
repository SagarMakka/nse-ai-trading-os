from __future__ import annotations

import json
import re
import sys
import tempfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.paperclip_dashboard import (
    _cp16_paper_execution_adapter_section,
    dashboard_html,
)
from app.storage import get_state_root


def _store_dir() -> Path:
    return get_state_root() / "paperclip_paper_execution_adapter"


def _clean_store():
    store_dir = _store_dir()
    if store_dir.exists():
        for f in store_dir.iterdir():
            f.unlink()
        store_dir.rmdir()


@pytest.fixture(autouse=True)
def ensure_clean_store():
    _clean_store()
    yield
    _clean_store()


def _write_artifact(filename: str, data: dict) -> Path:
    store_dir = _store_dir()
    store_dir.mkdir(parents=True, exist_ok=True)
    path = store_dir / filename
    path.write_text(json.dumps(data))
    return path


# ---------------------------------------------------------------------------
# CP16 section is display-only
# ---------------------------------------------------------------------------

class TestSectionIsDisplayOnly:
    def test_cp16_section_present_in_dashboard_html(self):
        html = dashboard_html()
        assert "paperclip_paper_execution_adapter_cp16" in html

    def test_cp16_section_label_present(self):
        html = dashboard_html()
        assert "Paperclip PAPER Execution Null Adapter CP16" in html

    def test_section_returns_dict_not_none(self):
        section = _cp16_paper_execution_adapter_section()
        assert isinstance(section, dict)


# ---------------------------------------------------------------------------
# Default enabled is FALSE
# ---------------------------------------------------------------------------

class TestDefaultEnabledFalse:
    def test_default_enabled_is_false_no_artifacts(self):
        section = _cp16_paper_execution_adapter_section()
        assert section.get("default_enabled") is False

    def test_default_enabled_is_false_with_contract(self):
        _write_artifact("latest_paper_execution_adapter_contract.json", {"status": "NULL_ADAPTER_READY", "mode": "NULL_ADAPTER_TEST_ONLY"})
        section = _cp16_paper_execution_adapter_section()
        assert section.get("default_enabled") is False

    def test_common_false_keys_all_false(self):
        section = _cp16_paper_execution_adapter_section()
        for key in [
            "runtime_authority_enabled",
            "paperclip_paper_execution_enabled",
            "paperclip_order_execution_enabled",
            "paper_order_execution_enabled",
            "live_order_execution_enabled",
            "production_required_enabled",
            "blocking_enabled",
            "required_mode_enabled",
            "enforcement_enabled",
            "automatic_promotion_enabled",
            "runtime_config_mutated",
            "session_loop_wired",
            "agent_bridge_execution_enabled",
            "agent_bridge_default_behavior_changed",
            "broker_path_modified",
            "broker_path_reached",
        ]:
            assert section.get(key) is False, f"{key} is not False"


# ---------------------------------------------------------------------------
# Fixture / null-adapter only
# ---------------------------------------------------------------------------

class TestFixtureNullAdapterOnly:
    def test_no_artifacts_shows_fixture_only(self):
        section = _cp16_paper_execution_adapter_section()
        assert section.get("fixture_only") is True
        assert section.get("null_adapter_only") is True

    def test_with_contract_keeps_fixture_only(self):
        _write_artifact("latest_paper_execution_adapter_contract.json", {"status": "NULL_ADAPTER_READY", "mode": "NULL_ADAPTER_TEST_ONLY"})
        section = _cp16_paper_execution_adapter_section()
        assert section.get("fixture_only") in (True, "TRUE")
        assert section.get("null_adapter_only") in (True, "TRUE")


# ---------------------------------------------------------------------------
# No paper/live execution claim
# ---------------------------------------------------------------------------

class TestNoPaperLiveExecution:
    def test_paper_order_execution_disabled_no_artifacts(self):
        section = _cp16_paper_execution_adapter_section()
        assert section.get("paper_order_execution") == "DISABLED"

    def test_live_order_execution_disabled_no_artifacts(self):
        section = _cp16_paper_execution_adapter_section()
        assert section.get("live_order_execution") == "DISABLED"

    def test_order_executed_false(self):
        section = _cp16_paper_execution_adapter_section()
        assert section.get("order_executed") is False

    def test_paperclip_can_execute_orders_false(self):
        section = _cp16_paper_execution_adapter_section()
        assert section.get("paperclip_can_execute_orders") is False

    def test_paperclip_can_execute_exits_false(self):
        section = _cp16_paper_execution_adapter_section()
        assert section.get("paperclip_can_execute_exits") is False

    def test_paperclip_can_execute_halts_false(self):
        section = _cp16_paper_execution_adapter_section()
        assert section.get("paperclip_can_execute_halts") is False

    def test_ready_means_cp17_rehearsal_only(self):
        section = _cp16_paper_execution_adapter_section()
        assert section.get("ready_means") == "CP17_FIXTURE_ONLY_REHEARSAL_DESIGN_ONLY"


# ---------------------------------------------------------------------------
# No broker payload claim
# ---------------------------------------------------------------------------

class TestNoBrokerPayload:
    def test_broker_payload_disabled_no_artifacts(self):
        section = _cp16_paper_execution_adapter_section()
        assert section.get("broker_payload") == "DISABLED"

    def test_broker_payload_created_false(self):
        section = _cp16_paper_execution_adapter_section()
        assert section.get("broker_payload_created") is False

    def test_broker_payload_allowed_false(self):
        section = _cp16_paper_execution_adapter_section()
        assert section.get("broker_payload_allowed") is False

    def test_broker_payload_submittable_false(self):
        section = _cp16_paper_execution_adapter_section()
        assert section.get("broker_payload_submittable") is False


# ---------------------------------------------------------------------------
# No order ticket claim
# ---------------------------------------------------------------------------

class TestNoOrderTicket:
    def test_order_ticket_disabled_no_artifacts(self):
        section = _cp16_paper_execution_adapter_section()
        assert section.get("order_ticket") == "DISABLED"

    def test_order_ticket_created_false(self):
        section = _cp16_paper_execution_adapter_section()
        assert section.get("order_ticket_created") is False

    def test_order_ticket_allowed_false(self):
        section = _cp16_paper_execution_adapter_section()
        assert section.get("order_ticket_allowed") is False

    def test_order_ticket_submittable_false(self):
        section = _cp16_paper_execution_adapter_section()
        assert section.get("order_ticket_submittable") is False


# ---------------------------------------------------------------------------
# No executable quantity/price/order-type claim
# ---------------------------------------------------------------------------

class TestNoExecutableFields:
    def test_executable_quantity_disabled_no_artifacts(self):
        section = _cp16_paper_execution_adapter_section()
        assert section.get("executable_quantity") == "DISABLED"

    def test_executable_price_disabled_no_artifacts(self):
        section = _cp16_paper_execution_adapter_section()
        assert section.get("executable_price") == "DISABLED"

    def test_order_type_disabled_no_artifacts(self):
        section = _cp16_paper_execution_adapter_section()
        assert section.get("order_type") == "DISABLED"


# ---------------------------------------------------------------------------
# No paper_broker / broker / Dhan / provider claim
# ---------------------------------------------------------------------------

class TestNoBrokerDhanProvider:
    def test_broker_call_disabled_no_artifacts(self):
        section = _cp16_paper_execution_adapter_section()
        assert section.get("broker_call") == "DISABLED"

    def test_paper_broker_call_disabled_no_artifacts(self):
        section = _cp16_paper_execution_adapter_section()
        assert section.get("paper_broker_call") == "DISABLED"

    def test_dhan_call_disabled_no_artifacts(self):
        section = _cp16_paper_execution_adapter_section()
        assert section.get("dhan_call") == "DISABLED"

    def test_provider_call_disabled_no_artifacts(self):
        section = _cp16_paper_execution_adapter_section()
        assert section.get("provider_call") == "DISABLED"

    def test_paper_broker_called_false(self):
        section = _cp16_paper_execution_adapter_section()
        assert section.get("paper_broker_called") is False

    def test_broker_called_false(self):
        section = _cp16_paper_execution_adapter_section()
        assert section.get("broker_called") is False

    def test_dhan_called_false(self):
        section = _cp16_paper_execution_adapter_section()
        assert section.get("dhan_called") is False

    def test_provider_called_false(self):
        section = _cp16_paper_execution_adapter_section()
        assert section.get("provider_called") is False

    def test_can_submit_to_broker_false(self):
        section = _cp16_paper_execution_adapter_section()
        assert section.get("can_submit_to_broker") is False

    def test_can_execute_order_false(self):
        section = _cp16_paper_execution_adapter_section()
        assert section.get("can_execute_order") is False


# ---------------------------------------------------------------------------
# No runtime authority claim
# ---------------------------------------------------------------------------

class TestNoRuntimeAuthority:
    def test_runtime_authority_disabled_no_artifacts(self):
        section = _cp16_paper_execution_adapter_section()
        assert section.get("runtime_authority") == "DISABLED"

    def test_runtime_authority_enabled_false(self):
        section = _cp16_paper_execution_adapter_section()
        assert section.get("runtime_authority_enabled") is False


# ---------------------------------------------------------------------------
# No REQUIRED / blocking / enforcement
# ---------------------------------------------------------------------------

class TestNoRequiredBlockingEnforcement:
    def test_required_mode_not_available(self):
        section = _cp16_paper_execution_adapter_section()
        assert section.get("required_mode") in ("NOT_AVAILABLE_IN_CP16", "DISABLED")

    def test_required_mode_enabled_false(self):
        section = _cp16_paper_execution_adapter_section()
        assert section.get("required_mode_enabled") is False

    def test_blocking_disabled(self):
        section = _cp16_paper_execution_adapter_section()
        assert section.get("blocking") == "DISABLED"

    def test_blocking_enabled_false(self):
        section = _cp16_paper_execution_adapter_section()
        assert section.get("blocking_enabled") is False

    def test_enforcement_disabled(self):
        section = _cp16_paper_execution_adapter_section()
        assert section.get("enforcement") == "DISABLED"

    def test_enforcement_enabled_false(self):
        section = _cp16_paper_execution_adapter_section()
        assert section.get("enforcement_enabled") is False

    def test_automatic_promotion_disabled(self):
        section = _cp16_paper_execution_adapter_section()
        assert section.get("automatic_promotion") == "DISABLED"

    def test_automatic_promotion_enabled_false(self):
        section = _cp16_paper_execution_adapter_section()
        assert section.get("automatic_promotion_enabled") is False


# ---------------------------------------------------------------------------
# No runtime config / session-loop wiring
# ---------------------------------------------------------------------------

class TestNoRuntimeConfigSessionLoop:
    def test_runtime_config_mutation_disabled(self):
        section = _cp16_paper_execution_adapter_section()
        assert section.get("runtime_config_mutation") == "DISABLED"

    def test_runtime_config_mutated_false(self):
        section = _cp16_paper_execution_adapter_section()
        assert section.get("runtime_config_mutated") is False

    def test_session_loop_wiring_disabled(self):
        section = _cp16_paper_execution_adapter_section()
        assert section.get("session_loop_wiring") == "DISABLED"

    def test_session_loop_wired_false(self):
        section = _cp16_paper_execution_adapter_section()
        assert section.get("session_loop_wired") is False


# ---------------------------------------------------------------------------
# No Agent Bridge change
# ---------------------------------------------------------------------------

class TestNoAgentBridgeChange:
    def test_agent_bridge_change_disabled(self):
        section = _cp16_paper_execution_adapter_section()
        assert section.get("agent_bridge_change") == "DISABLED"

    def test_agent_bridge_execution_enabled_false(self):
        section = _cp16_paper_execution_adapter_section()
        assert section.get("agent_bridge_execution_enabled") is False

    def test_agent_bridge_default_behavior_changed_false(self):
        section = _cp16_paper_execution_adapter_section()
        assert section.get("agent_bridge_default_behavior_changed") is False

    def test_broker_path_change_disabled(self):
        section = _cp16_paper_execution_adapter_section()
        assert section.get("broker_path_change") == "DISABLED"

    def test_broker_path_modified_false(self):
        section = _cp16_paper_execution_adapter_section()
        assert section.get("broker_path_modified") is False

    def test_broker_path_reached_false(self):
        section = _cp16_paper_execution_adapter_section()
        assert section.get("broker_path_reached") is False


# ---------------------------------------------------------------------------
# No exit / halt authority
# ---------------------------------------------------------------------------

class TestNoExitHaltAuthority:
    def test_exit_authority_disabled(self):
        section = _cp16_paper_execution_adapter_section()
        assert section.get("exit_authority") == "DISABLED"

    def test_exit_authority_enabled_false(self):
        section = _cp16_paper_execution_adapter_section()
        assert section.get("exit_authority_enabled") is False

    def test_halt_authority_disabled(self):
        section = _cp16_paper_execution_adapter_section()
        assert section.get("halt_authority") == "DISABLED"

    def test_halt_authority_enabled_false(self):
        section = _cp16_paper_execution_adapter_section()
        assert section.get("halt_authority_enabled") is False

    def test_live_trading_enabled_false(self):
        section = _cp16_paper_execution_adapter_section()
        assert section.get("live_trading_enabled") is False

    def test_exit_executed_false(self):
        section = _cp16_paper_execution_adapter_section()
        assert section.get("exit_executed") is False

    def test_halt_executed_false(self):
        section = _cp16_paper_execution_adapter_section()
        assert section.get("halt_executed") is False


# ---------------------------------------------------------------------------
# Ready means CP17 fixture-only rehearsal design only
# ---------------------------------------------------------------------------

class TestReadyMeans:
    def test_ready_means_constant(self):
        section = _cp16_paper_execution_adapter_section()
        assert section.get("ready_means") == "CP17_FIXTURE_ONLY_REHEARSAL_DESIGN_ONLY"

    def test_note_contains_rehearsal_message(self):
        section = _cp16_paper_execution_adapter_section()
        note = section.get("note", "")
        assert "CP16 is a test-only" in note
        assert "READY means CP17 fixture-only rehearsal" in note
        assert "No production runtime authority" in note
        assert "No order execution is enabled" in note
        assert "No broker payload is created" in note
        assert "No order ticket is created" in note
        assert "No broker call is made" in note
        assert "No Dhan call is made" in note

    def test_ready_with_contract_still_shows_rehearsal(self):
        _write_artifact("latest_paper_execution_adapter_contract.json", {
            "status": "NULL_ADAPTER_READY_FOR_CP17_FIXTURE_REHEARSAL_ONLY",
            "mode": "NULL_ADAPTER_TEST_ONLY",
            "contract_id": "c1",
        })
        _write_artifact("latest_paper_execution_null_adapter.json", {"result": "NULL_ADAPTER_READY"})
        _write_artifact("latest_paper_execution_readiness_preview.json", {"preview_id": "p1"})
        section = _cp16_paper_execution_adapter_section()
        assert section.get("ready_means") == "CP17_FIXTURE_ONLY_REHEARSAL_DESIGN_ONLY"


# ---------------------------------------------------------------------------
# Corrupt/malicious cached CP16 artifact cannot overclaim
# ---------------------------------------------------------------------------

class TestCorruptArtifactCannotOverclaim:
    def test_default_enabled_stays_false_even_with_corrupt_artifact(self):
        _write_artifact("latest_paper_execution_adapter_contract.json", {"default_enabled": True, "mode": "LIVE_EXECUTION"})
        section = _cp16_paper_execution_adapter_section()
        assert section.get("default_enabled") is False

    def test_runtime_authority_stays_false_even_with_corrupt_artifact(self):
        _write_artifact("latest_paper_execution_null_adapter.json", {"runtime_authority_enabled": True})
        section = _cp16_paper_execution_adapter_section()
        assert section.get("runtime_authority_enabled") is False

    def test_order_execution_stays_false_even_with_corrupt_artifact(self):
        _write_artifact("latest_paper_execution_adapter_package.json", {"paperclip_can_execute_orders": True})
        section = _cp16_paper_execution_adapter_section()
        assert section.get("paperclip_can_execute_orders") is False

    def test_broker_payload_stays_false_even_with_corrupt_artifact(self):
        _write_artifact("latest_paper_execution_readiness_preview.json", {"broker_payload_created": True})
        section = _cp16_paper_execution_adapter_section()
        assert section.get("broker_payload_created") is False

    def test_order_ticket_stays_false_even_with_corrupt_artifact(self):
        _write_artifact("latest_paper_execution_adapter_contract.json", {"order_ticket_created": True})
        section = _cp16_paper_execution_adapter_section()
        assert section.get("order_ticket_created") is False

    def test_exit_halt_stays_false_even_with_corrupt_artifact(self):
        _write_artifact("latest_paper_execution_null_adapter.json", {"exit_executed": True, "halt_executed": True})
        section = _cp16_paper_execution_adapter_section()
        assert section.get("exit_executed") is False
        assert section.get("halt_executed") is False

    def test_live_trading_stays_false_even_with_corrupt_artifact(self):
        _write_artifact("latest_paper_execution_readiness_preview.json", {"live_trading_enabled": True})
        section = _cp16_paper_execution_adapter_section()
        assert section.get("live_trading_enabled") is False

    def test_agent_bridge_change_stays_false_with_corrupt_artifact(self):
        _write_artifact("latest_paper_execution_adapter_contract.json", {"agent_bridge_default_behavior_changed": True})
        section = _cp16_paper_execution_adapter_section()
        assert section.get("agent_bridge_default_behavior_changed") is False

    def test_corrupt_contract_cannot_overclaim_safety_flags(self):
        _write_artifact("latest_paper_execution_adapter_contract.json", {
            "status": "NULL_ADAPTER_READY_FOR_CP17_FIXTURE_REHEARSAL_ONLY",
            "mode": "NULL_ADAPTER_TEST_ONLY",
            "live_order_execution_enabled": True,
            "broker_payload_created": True,
            "default_enabled": True,
        })
        _write_artifact("latest_paper_execution_null_adapter.json", {"result": "NULL_ADAPTER_READY"})
        _write_artifact("latest_paper_execution_readiness_preview.json", {"preview_id": "p1"})
        section = _cp16_paper_execution_adapter_section()
        assert section.get("live_order_execution") == "DISABLED"
        assert section.get("broker_payload") == "DISABLED"
        assert section.get("default_enabled") is False
        assert section.get("can_execute_order") is False
        assert section.get("paperclip_can_execute_orders") is False

    def test_blocking_stays_disabled_even_with_corrupt_artifact(self):
        _write_artifact("latest_paper_execution_adapter_contract.json", {"blocking_enabled": True, "enforcement_enabled": True})
        section = _cp16_paper_execution_adapter_section()
        assert section.get("blocking_enabled") is False
        assert section.get("enforcement_enabled") is False

    def test_session_loop_stays_false_with_corrupt_artifact(self):
        _write_artifact("latest_paper_execution_null_adapter.json", {"session_loop_wired": True})
        section = _cp16_paper_execution_adapter_section()
        assert section.get("session_loop_wired") is False

    def test_broker_path_stays_false_with_corrupt_artifact(self):
        _write_artifact("latest_paper_execution_readiness_preview.json", {"broker_path_reached": True, "broker_path_modified": True})
        section = _cp16_paper_execution_adapter_section()
        assert section.get("broker_path_reached") is False
        assert section.get("broker_path_modified") is False

    def test_dhan_provider_calls_stay_false_with_corrupt_artifact(self):
        _write_artifact("latest_paper_execution_adapter_contract.json", {"dhan_called": True, "provider_called": True})
        section = _cp16_paper_execution_adapter_section()
        assert section.get("dhan_called") is False
        assert section.get("provider_called") is False

    def test_required_mode_stays_false_with_corrupt_artifact(self):
        _write_artifact("latest_paper_execution_null_adapter.json", {"required_mode_enabled": True, "automatic_promotion_enabled": True})
        section = _cp16_paper_execution_adapter_section()
        assert section.get("required_mode_enabled") is False
        assert section.get("automatic_promotion_enabled") is False
