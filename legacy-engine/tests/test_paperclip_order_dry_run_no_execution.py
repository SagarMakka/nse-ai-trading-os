from __future__ import annotations

import json
import tempfile
from pathlib import Path

from app.paperclip_order_dry_run_envelope import (
    PaperclipOrderDryRunSettings,
    PaperclipOrderDryRunEvidence,
    OrderDryRunMode,
    OrderDryRunStatus,
    run_dry_run_envelope,
    DANGEROUS_FLAGS,
)
from app.paperclip_order_dry_run_contract import (
    build_dry_run_contract,
    NON_EXECUTION_STATEMENT,
)
from app.paperclip_order_dry_run_store import (
    write_dry_run_envelope,
    read_latest_dry_run_envelope,
    sanitize_dry_run_artifact,
)


class TestNoExecutionGuarantee:
    def test_envelope_never_sets_execution_flags(self):
        ev = PaperclipOrderDryRunEvidence.from_fixture()
        s = PaperclipOrderDryRunSettings(enabled=True, mode=OrderDryRunMode.DRY_RUN_ENVELOPE_ONLY.value)
        envelope = run_dry_run_envelope(ev, settings=s)
        assert envelope.can_execute_order is False
        assert envelope.can_submit_to_broker is False
        assert envelope.order_executed is False
        assert envelope.paper_broker_called is False
        assert envelope.order_type_present is False
        assert envelope.executable_quantity_present is False
        assert envelope.executable_price_present is False

    def test_contract_never_enables_execution(self):
        contract = build_dry_run_contract()
        assert contract.can_execute_order is False
        assert contract.can_submit_to_broker is False
        assert contract.paper_broker_called is False
        assert contract.broker_payload_created is False
        assert contract.order_ticket_created is False
        assert contract.runtime_authority_enabled is False

    def test_non_execution_statement_in_contract(self):
        contract = build_dry_run_contract()
        assert "does not enable runtime authority" in contract.non_execution_statement
        assert "does not enable order execution" in contract.non_execution_statement
        assert "does not call paper_broker" in contract.non_execution_statement
        assert "does not call broker" in contract.non_execution_statement
        assert "does not call Dhan" in contract.non_execution_statement
        assert contract.non_execution_statement == NON_EXECUTION_STATEMENT

    def test_envelope_always_non_executing(self):
        ev = PaperclipOrderDryRunEvidence.from_fixture()
        s = PaperclipOrderDryRunSettings(enabled=True, mode=OrderDryRunMode.DRY_RUN_ENVELOPE_ONLY.value)
        envelope = run_dry_run_envelope(ev, settings=s)
        assert envelope.non_executing is True
        assert envelope.non_submittable is True

    def test_all_dangerous_flags_forced_false_in_envelope(self):
        ev = PaperclipOrderDryRunEvidence.from_fixture()
        s = PaperclipOrderDryRunSettings(enabled=True, mode=OrderDryRunMode.DRY_RUN_ENVELOPE_ONLY.value)
        envelope = run_dry_run_envelope(ev, settings=s)
        for flag in DANGEROUS_FLAGS:
            assert getattr(envelope, flag, False) is False, f"{flag} should be False"

    def test_all_dangerous_flags_forced_false_in_to_dict(self):
        ev = PaperclipOrderDryRunEvidence.from_fixture()
        s = PaperclipOrderDryRunSettings(enabled=True, mode=OrderDryRunMode.DRY_RUN_ENVELOPE_ONLY.value)
        envelope = run_dry_run_envelope(ev, settings=s)
        d = envelope.to_dict()
        for flag in DANGEROUS_FLAGS:
            assert d.get(flag, False) is False, f"{flag} should be False in to_dict"

    def test_sanitizer_forces_all_dangerous_flags_false(self):
        data = {flag: True for flag in DANGEROUS_FLAGS}
        data["safe"] = "keep"
        sanitized = sanitize_dry_run_artifact(data)
        for flag in DANGEROUS_FLAGS:
            assert sanitized[flag] is False, f"{flag} should be False after sanitize"
        assert sanitized["safe"] == "keep"

    def test_written_envelope_never_has_dangerous_flags(self, tmpdir):
        project_root = Path(tmpdir)
        ev = PaperclipOrderDryRunEvidence.from_fixture()
        s = PaperclipOrderDryRunSettings(enabled=True, mode=OrderDryRunMode.DRY_RUN_ENVELOPE_ONLY.value, write_artifacts=False)
        envelope = run_dry_run_envelope(ev, settings=s)
        write_dry_run_envelope(envelope, project_root=project_root)
        written = read_latest_dry_run_envelope(project_root=project_root)
        assert written is not None
        for flag in DANGEROUS_FLAGS:
            assert written.get(flag, False) is False, f"{flag} should be False in written file"

    def test_post_init_forces_safety(self):
        from app.paperclip_order_dry_run_envelope import PaperclipOrderDryRunEnvelope
        e = PaperclipOrderDryRunEnvelope(
            can_execute_order=True,
            broker_payload_created=True,
            order_ticket_created=True,
            paper_broker_called=True,
        )
        assert e.can_execute_order is False
        assert e.broker_payload_created is False
        assert e.order_ticket_created is False
        assert e.paper_broker_called is False

    def test_legacy_41_ignored_for_authority(self):
        ev = PaperclipOrderDryRunEvidence.from_fixture()
        assert ev.is_legacy_41_safe() is True
        assert ev.legacy_41_status == "IGNORED_FOR_RUNTIME_AUTHORITY"

    def test_no_dhan_calls(self):
        ev = PaperclipOrderDryRunEvidence.from_fixture()
        s = PaperclipOrderDryRunSettings(enabled=True, mode=OrderDryRunMode.DRY_RUN_ENVELOPE_ONLY.value)
        envelope = run_dry_run_envelope(ev, settings=s)
        assert envelope.paper_broker_called is False
        assert "Dhan" not in str(envelope.to_dict())
