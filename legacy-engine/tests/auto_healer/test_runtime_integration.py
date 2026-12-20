from app.auto_healer_v2.config import HealerConfig
from app.auto_healer_v2.issue_classifier import IssueClassifier
from app.auto_healer_v2.recovery_orchestrator import AutoHealerOrchestrator
from app.auto_healer_v2.root_cause_engine import RootCauseEngine
from app.auto_healer_v2.runtime_telemetry import normalize_runtime_telemetry
from app.auto_healer_v2.severity import HealingMode


def _phase1_runtime():
    return normalize_runtime_telemetry(
        {
            "market_open": True,
            "provider": {
                "provider_status": "PROVIDER_WARMING_UP",
                "provider_readiness_state": "PROVIDER_WARMING_UP",
                "fresh_ltp_count": 0,
                "missing_ltp_count": 46,
                "stale_ltp_count": 49,
            },
            "final30": {"final_30_lock_status": "MISSING", "final_30_count": 0, "runtime_scan_symbols_count": 0},
            "adaptive_universe": {"validated_symbol_count": 0, "progressive_lock_status": "MISSING", "exact_blocker": "NO_VALIDATED_LOCK"},
            "session": {"canonical_paper_session_active": False, "duplicate_sessions_detected": False},
            "safety": {"trading_mode": "PAPER", "live_order_enabled": False, "allow_live_trading": False},
        }
    )


def test_runtime_provider_final30_blockers_plan_current_day_cluster(healer_config_safe):
    telemetry = _phase1_runtime()
    issues = IssueClassifier(healer_config_safe).classify(telemetry, blockers=telemetry["current_blockers"])
    clusters = RootCauseEngine().cluster(issues)
    assert len(issues) >= 3
    assert any(c.cluster_id == "ROOT-CURRENT_DAY_VALIDATION_NOT_READY" for c in clusters)
    report = AutoHealerOrchestrator(healer_config_safe).run_heal_cycle(HealingMode.SAFE_AUTONOMOUS, telemetry=telemetry, plan_only=True, write_report=False)
    assert "HEAL_PROVIDER_WARMUP" in report.actions_planned
    assert "HEAL_SCANNER_STALE_OR_MISSING_DATA" in report.actions_planned
    assert "HEAL_FINAL30_CURRENT_DAY_LOCK" in report.actions_planned


def test_repair_only_session_approval_does_not_hide_provider_final30(healer_config_safe):
    healer_config_safe.operator_mode = "repair-only"
    telemetry = _phase1_runtime()
    report = AutoHealerOrchestrator(healer_config_safe).run_heal_cycle(HealingMode.SAFE_AUTONOMOUS, telemetry=telemetry, write_report=False)
    assert any(row.action_id == "HEAL_CANONICAL_SESSION_MISSING" and row.status in {"AWAITING_APPROVAL", "SKIPPED_REPAIR_ONLY"} for row in report.actions_executed)
    assert any(issue.issue_type.value == "PROVIDER_WARMING_UP" for issue in report.issues_detected)
    assert any(issue.issue_type.value == "FINAL30_MISSING" for issue in report.issues_detected)


def test_provider_warming_blocking_not_only_reporting_contradiction(healer_config_safe):
    telemetry = normalize_runtime_telemetry(
        {
            "market_open": True,
            "provider": {"provider_status": "PROVIDER_WARMING_UP", "provider_readiness_state": "PROVIDER_WARMING_UP", "fresh_ltp_count": 0},
            "final30": {"final_30_lock_status": "LOCKED", "final_30_count": 30},
            "adaptive_universe": {"validated_symbol_count": 30},
            "session": {"canonical_paper_session_active": True},
            "safety": {"trading_mode": "PAPER", "live_order_enabled": False, "allow_live_trading": False},
        }
    )
    issues = IssueClassifier(healer_config_safe).classify(telemetry, blockers=telemetry["current_blockers"])
    assert any(issue.issue_type.value == "PROVIDER_WARMING_UP" for issue in issues)
    assert not all(issue.issue_type.value == "REPORTING_CONTRADICTION" for issue in issues)


def test_once_output_has_no_plain_skipped(monkeypatch, tmp_path, capsys):
    from app.auto_healer_v2 import cli

    monkeypatch.setattr(cli.HealerConfig, "load", lambda: HealerConfig(reports_root=tmp_path / "reports", state_dir=tmp_path / "data"))
    monkeypatch.setattr(cli, "collect_runtime_telemetry", _phase1_runtime)
    assert cli.main(["--once"]) == 0
    out = capsys.readouterr().out
    assert "=SKIPPED," not in out
    assert "=SKIPPED\n" not in out
    assert "SKIPPED_" in out or "AWAITING" in out
