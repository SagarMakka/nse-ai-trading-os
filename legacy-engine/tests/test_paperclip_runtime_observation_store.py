from __future__ import annotations

import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.paperclip_runtime_observation import (
    RuntimeObservationDecision,
    RuntimeObservationInput,
)
from app.paperclip_runtime_observation_store import (
    sanitize_observation_artifact,
    write_runtime_observation,
    read_latest_runtime_observation,
    read_latest_runtime_observation_report,
    read_latest_runtime_observation_events,
    _observation_dir,
    OBSERVATION_DIR_REL,
)


class TestSanitize:
    def test_authority_flags_forced_false(self) -> None:
        data = {
            "runtime_authority_enabled": True,
            "production_required_enabled": True,
            "blocking_enabled": True,
            "required_mode_enabled": True,
            "enforcement_enabled": True,
            "automatic_promotion_enabled": True,
            "paperclip_can_execute_orders": True,
            "paperclip_can_execute_exits": True,
            "paperclip_can_execute_halts": True,
            "order_execution_changed": True,
            "exit_execution_changed": True,
            "halt_execution_changed": True,
        }
        sanitized = sanitize_observation_artifact(data)
        for flag in data:
            assert sanitized[flag] is False, f"{flag} should be False"

    def test_sensitive_keys_removed(self) -> None:
        data = {
            "access_token": "secret123",
            "api_key": "key456",
            "authorization": "Bearer xyz",
            "bearer": "opaque-value",
            ".env.production": "hidden",
            "client_id": "client",
            "safe_field": "keep",
        }
        sanitized = sanitize_observation_artifact(data)
        assert "access_token" not in sanitized
        assert "api_key" not in sanitized
        assert "authorization" not in sanitized
        assert "bearer" not in sanitized
        assert ".env.production" not in sanitized
        assert "client_id" not in sanitized
        assert sanitized["safe_field"] == "keep"

    def test_sensitive_values_redacted(self) -> None:
        data = {"safe_key": "my-token-abc"}
        sanitized = sanitize_observation_artifact(data)
        assert sanitized["safe_key"] == "[REDACTED]"

    def test_nested_sanitization(self) -> None:
        data = {
            "nested": {
                "runtime_authority_enabled": True,
                "api_key": "secret",
                "inner": {
                    "paperclip_can_execute_orders": True,
                },
            }
        }
        sanitized = sanitize_observation_artifact(data)
        assert sanitized["nested"]["runtime_authority_enabled"] is False
        assert "api_key" not in sanitized["nested"]
        assert sanitized["nested"]["inner"]["paperclip_can_execute_orders"] is False

    def test_list_sanitization(self) -> None:
        data = [
            {"runtime_authority_enabled": True, "field": "value"},
            {"safe_key": "my-api-secret-456"},
        ]
        sanitized = sanitize_observation_artifact(data)
        assert sanitized[0]["runtime_authority_enabled"] is False
        assert sanitized[0]["field"] == "value"
        assert sanitized[1]["safe_key"] == "[REDACTED]"

    def test_nonce_signature_removed(self) -> None:
        data = {"raw_nonce": "abc", "signature": "def", "capability_nonce": "ghi"}
        sanitized = sanitize_observation_artifact(data)
        for key in ("raw_nonce", "signature", "capability_nonce"):
            assert key not in sanitized


class TestStore:
    def _make_decision(self) -> RuntimeObservationDecision:
        return RuntimeObservationDecision(
            observation_id="OBS-TEST",
            mode="SHADOW_OBSERVE",
            enabled=True,
            status="OBSERVED",
            candidate_id="C1",
            symbol="TCS",
            strategy_id="momentum",
            allowed_to_continue=True,
            would_block_if_enforced=False,
            should_generate_evaluation_event=True,
            should_write_artifact=True,
        )

    def test_write_and_read_decision(self, tmp_path: Path) -> None:
        dec = self._make_decision()
        result = write_runtime_observation(dec, project_root=tmp_path)
        assert "decision" in result
        assert result["decision"].exists()

        read_back = read_latest_runtime_observation(project_root=tmp_path)
        assert read_back is not None
        assert read_back["observation_id"] == "OBS-TEST"
        assert read_back["mode"] == "SHADOW_OBSERVE"
        assert read_back["runtime_authority_enabled"] is False

    def test_write_and_read_report(self, tmp_path: Path) -> None:
        dec = self._make_decision()
        write_runtime_observation(dec, project_root=tmp_path)
        report = read_latest_runtime_observation_report(project_root=tmp_path)
        assert report is not None
        assert report["observation_id"] == "OBS-TEST"
        assert report["status"] == "OBSERVED"
        assert report["runtime_authority_enabled"] is False
        assert report["production_required_enabled"] is False
        assert report["blocking_enabled"] is False
        assert report["enforcement_enabled"] is False
        assert report["automatic_promotion_enabled"] is False
        assert report["required_mode_enabled"] is False
        assert report["paperclip_can_execute_orders"] is False
        assert report["paperclip_can_execute_exits"] is False
        assert report["paperclip_can_execute_halts"] is False
        assert report["order_execution_changed"] is False
        assert report["exit_execution_changed"] is False
        assert report["halt_execution_changed"] is False

    def test_write_with_evaluation_events(self, tmp_path: Path) -> None:
        dec = self._make_decision()
        from app.paperclip_shadow_evaluation import normalize_shadow_event

        event = normalize_shadow_event({
            "event_id": "E1", "candidate_id": "C1", "fact_hash": "FH1",
            "final30_lock_id": "L1", "symbol": "TCS", "fact_id": "F1",
        })
        result = write_runtime_observation(
            dec, evaluation_events=[event], project_root=tmp_path,
        )
        assert result["events"].exists()
        report = read_latest_runtime_observation_report(project_root=tmp_path)
        assert report["evaluation_event_count"] == 1

    def test_write_with_governance(self, tmp_path: Path) -> None:
        dec = self._make_decision()
        from app.paperclip_promotion_governance import PromotionGovernanceDecision

        gov = PromotionGovernanceDecision(
            eligible=False, status="NOT_ELIGIBLE", confidence_score=0.0,
        )
        write_runtime_observation(dec, governance_decision=gov, project_root=tmp_path)
        report = read_latest_runtime_observation_report(project_root=tmp_path)
        assert report["governance_status"] == "NOT_ELIGIBLE"
        assert report["governance_eligible"] is False

    def test_read_returns_none_when_no_data(self, tmp_path: Path) -> None:
        assert read_latest_runtime_observation(project_root=tmp_path) is None
        assert read_latest_runtime_observation_report(project_root=tmp_path) is None
        assert read_latest_runtime_observation_events(project_root=tmp_path) is None

    def test_sanitized_in_store(self, tmp_path: Path) -> None:
        dec = self._make_decision()
        write_runtime_observation(dec, project_root=tmp_path)
        obs_dir = _observation_dir(tmp_path)
        decision_file = obs_dir / "latest_runtime_observation.json"
        data = json.loads(decision_file.read_text(encoding="utf-8"))
        assert data["runtime_authority_enabled"] is False
        assert data["production_required_enabled"] is False

    def test_observation_dir_constant(self) -> None:
        assert OBSERVATION_DIR_REL == "data/paperclip_runtime_observation"

    def test_write_with_input_and_event(self, tmp_path: Path) -> None:
        dec = self._make_decision()
        obs_input = RuntimeObservationInput(
            observation_id="OBS-TEST",
            run_id="R1",
            session_id="S1",
            cycle_id="C1",
            direction="BUY",
            final30_symbols=["TCS"],
        )
        from app.paperclip_shadow_evaluation import normalize_shadow_event

        event = normalize_shadow_event({
            "event_id": "E1", "candidate_id": "C1", "fact_hash": "FH1",
            "final30_lock_id": "L1", "symbol": "TCS", "fact_id": "F1",
        })
        result = write_runtime_observation(
            dec, observation_input=obs_input, evaluation_events=[event],
            project_root=tmp_path,
        )
        assert result["decision"].exists()
        assert result["report"].exists()
        assert result["events"].exists()
        events_data = json.loads(result["events"].read_text(encoding="utf-8"))
        assert len(events_data) == 1
        assert events_data[0]["event_id"] == "E1"
