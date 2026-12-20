from app.auto_healer_v2 import cli
from app.auto_healer_v2.config import HealerConfig


SAFE = {"current_blockers": [], "safety": {"trading_mode": "PAPER", "live_order_enabled": False, "allow_live_trading": False}}


def _tmp_config(tmp_path):
    return HealerConfig(reports_root=tmp_path / "reports" / "auto_healer", state_dir=tmp_path / "data")


def test_plan_no_mutation(monkeypatch, tmp_path):
    monkeypatch.setattr(cli.HealerConfig, "load", lambda: _tmp_config(tmp_path))
    monkeypatch.setattr(cli, "collect_runtime_telemetry", lambda: {**SAFE, "current_blockers": ["PROVIDER_WARMING_UP"]})
    assert cli.main(["--plan"]) == 0
    assert not (tmp_path / "reports").exists()


def test_dry_run_no_mutation(monkeypatch, tmp_path):
    monkeypatch.setattr(cli.HealerConfig, "load", lambda: _tmp_config(tmp_path))
    monkeypatch.setattr(cli, "collect_runtime_telemetry", lambda: {**SAFE, "current_blockers": ["PROVIDER_WARMING_UP"]})
    assert cli.main(["--dry-run"]) == 0
    assert not (tmp_path / "reports").exists()


def test_dry_run_forces_report_writes_off(monkeypatch, tmp_path):
    monkeypatch.setattr(cli.HealerConfig, "load", lambda: _tmp_config(tmp_path))
    monkeypatch.setattr(cli, "collect_runtime_telemetry", lambda: SAFE)
    seen = {}

    class FakeOrchestrator:
        def __init__(self, _cfg):
            pass

        def run_heal_cycle(self, mode, **kwargs):
            seen.update(kwargs)
            return type("Report", (), {
                "run_id": "dry-run",
                "mode": mode,
                "issues_detected": [],
                "root_cause_clusters": [],
                "actions_planned": [],
                "actions_executed": [],
                "paper_safety_confirmed": True,
                "live_order_enabled": False,
                "allow_live_trading": False,
                "report_json_path": None,
                "report_markdown_path": None,
            })()

    monkeypatch.setattr(cli, "AutoHealerOrchestrator", FakeOrchestrator)

    assert cli.main(["--dry-run"]) == 0
    assert seen["dry_run"] is True
    assert seen["write_report"] is False


def test_once_only_safe_actions(monkeypatch, tmp_path):
    monkeypatch.setattr(cli.HealerConfig, "load", lambda: _tmp_config(tmp_path))
    monkeypatch.setattr(cli, "collect_runtime_telemetry", lambda: SAFE)
    assert cli.main(["--once"]) == 0


def test_once_is_not_silently_forced_to_dry_run(monkeypatch, tmp_path):
    monkeypatch.setattr(cli.HealerConfig, "load", lambda: _tmp_config(tmp_path))
    monkeypatch.setattr(cli, "collect_runtime_telemetry", lambda: SAFE)
    seen = {}

    class FakeOrchestrator:
        def __init__(self, _cfg):
            pass

        def run_heal_cycle(self, _mode, **kwargs):
            seen.update(kwargs)
            return type("Report", (), {
                "run_id": "test",
                "mode": type("Mode", (), {"value": "safe-autonomous"})(),
                "issues_detected": [],
                "root_cause_clusters": [],
                "actions_planned": [],
                "actions_executed": [],
                "paper_safety_confirmed": True,
                "live_order_enabled": False,
                "allow_live_trading": False,
                "report_json_path": None,
                "report_markdown_path": None,
            })()

    monkeypatch.setattr(cli, "AutoHealerOrchestrator", FakeOrchestrator)

    assert cli.main(["--once"]) == 0
    assert seen["dry_run"] is False
    assert seen["plan_only"] is False


def test_status_summarizes_correctly(monkeypatch, capsys, tmp_path):
    monkeypatch.setattr(cli.HealerConfig, "load", lambda: _tmp_config(tmp_path))
    monkeypatch.setattr(cli, "collect_runtime_telemetry", lambda: {**SAFE, "current_blockers": ["PROVIDER_WARMING_UP"]})
    assert cli.main(["--status"]) == 0
    assert "issues_detected:" in capsys.readouterr().out


def test_once_safety_gate_blocks_on_live_flag(monkeypatch, tmp_path):
    monkeypatch.setattr(cli.HealerConfig, "load", lambda: _tmp_config(tmp_path))
    monkeypatch.setattr(cli, "collect_runtime_telemetry", lambda: {"safety": {"trading_mode": "PAPER", "live_order_enabled": True, "allow_live_trading": False}})
    assert cli.main(["--once"]) == 1
