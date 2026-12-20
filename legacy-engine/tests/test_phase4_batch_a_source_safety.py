from __future__ import annotations

# TEST-002: each collected case in this module explicitly receives only these
# validated child-command profiles; all other subprocess forms remain denied.
import pytest as _pytest_containment

pytestmark = _pytest_containment.mark.allow_subprocess('git')

import importlib
import inspect
import subprocess
import sys

import pytest


_MODULES_TO_CHECK = [
    "app.phase4.operator_intelligence",
    "app.phase4.playbook_intelligence",
    "app.phase4.report_composer",
]

_FORBIDDEN_TERMS = [
    "read_json",
    "write_json",
    'open(',
    ".env",
    "os.environ",
    "app.reporting",
    "app.config",
    "load_config",
    "load_dotenv",
    "dotenv",
    "app.storage",
    "app.dhan",
    "app.dhan_",
    "dhan",
    "Dhan",
    "DHAN",
    "provider_call",
    "api_call",
    "broker_router",
    "paper_broker",
    "risk_engine",
    "state_guard",
    "runtime_guard",
    "final30_intraday_replacement_enabled",
    "replacement_policy",
    "lock_final_30_for_today",
    "create_progressive_lock",
    "adaptive_universe",
    "final30_guard",
    "universe_discovery",
    "place_order",
    "send_order",
    "modify_order",
    "cancel_order",
    "approve_trade",
    "execute_trade",
    "scan_universe",
    "scan_nse",
    "fetch_live",
    "nse-start",
    "nse-paper-watch",
    "max_open_positions",
    "scripts.",
    "operator_daily_summary",
    "app.market_close_email_report",
    "app.agent_bridge",
    "app.main",
    "app.ai_trading_loop",
    "app.run_trading_cycle",
    "app.position_manager",
    "app.position_monitor",
]

_FORBIDDEN_RISK_RUNTIME = [
    "risk_engine",
    "state_guard",
    "runtime_guard",
    "final30",
    "adaptive_universe",
    "universe_discovery",
    "max_open_positions",
]

_ALLOWED_IMPORTS_BY_MODULE = {
    "app.phase4.operator_intelligence": {
        "from copy import deepcopy",
        "from typing import Any",
        "from __future__ import annotations",
    },
    "app.phase4.playbook_intelligence": {
        "from copy import deepcopy",
        "from typing import Any",
        "from __future__ import annotations",
    },
    "app.phase4.report_composer": {
        "from copy import deepcopy",
        "from typing import Any",
        "from __future__ import annotations",
        "from app.phase4.operator_intelligence import",
        "from app.phase4.playbook_intelligence import",
    },
}

_PHASE5B_OPERATOR_REPORT_IMPORT = (
    "from app.phase5.phase4_payload_validator import "
    "validate_phase4_advisory_payload"
)

_OPERATOR_REPORT_FORBIDDEN_IMPORTS = (
    "app.reporting",
    "app.config",
    "app.storage",
    "app.dhan",
    "app.provider",
    "app.broker",
    "app.risk",
    "app.runtime",
    "app.phase4",
    "scripts.",
)

# Checkpoint A is specifically scoped to current-day pulse ranking.
# Keep this allowlist narrow so Batch A still rejects unrelated Phase 4 edits.
CHECKPOINT_A_ALLOWED_EXISTING_PHASE4_CHANGES = frozenset({
    "app/phase4/current_day_pulse.py",
    "app/phase4/controlled_replacement.py",
})


def _get_module_source(name: str) -> str:
    mod = importlib.import_module(name)
    try:
        return inspect.getsource(mod)
    except (OSError, TypeError):
        return ""


def _operator_report_phase5b_import_is_narrow() -> bool:
    source = _get_module_source("app.operator_report")
    import_lines = [
        line.strip()
        for line in source.splitlines()
        if "app.phase5" in line
    ]
    if import_lines != [_PHASE5B_OPERATOR_REPORT_IMPORT]:
        return False
    return not any(term in source for term in _OPERATOR_REPORT_FORBIDDEN_IMPORTS)


def _reporting_phase5c_passthrough_is_narrow() -> bool:
    import app.reporting as reporting

    source = inspect.getsource(reporting.operator_daily_summary)
    signature = inspect.signature(reporting.operator_daily_summary)
    return (
        "phase4_advisory_payload" in signature.parameters
        and source.count("phase4_advisory_payload") == 3
        and "phase4_advisory_payload=phase4_advisory_payload" in source
        and "validate_phase4_advisory_payload" not in source
        and "build_phase4_advisory_payload" not in source
    )


def test_new_modules_import_cleanly():
    for mod_name in _MODULES_TO_CHECK:
        if mod_name in sys.modules:
            del sys.modules[mod_name]
        mod = importlib.import_module(mod_name)
        assert mod is not None


def test_fresh_import_does_not_call_dotenv():
    for mod_name in _MODULES_TO_CHECK:
        if mod_name in sys.modules:
            del sys.modules[mod_name]
        source = _get_module_source(mod_name)
        assert "load_dotenv" not in source, f"{mod_name} references load_dotenv"


def test_fresh_import_does_not_import_app_reporting():
    for mod_name in _MODULES_TO_CHECK:
        if mod_name in sys.modules:
            del sys.modules[mod_name]
        source = _get_module_source(mod_name)
        assert "app.reporting" not in source, f"{mod_name} references app.reporting"


def test_fresh_import_does_not_import_app_config():
    for mod_name in _MODULES_TO_CHECK:
        if mod_name in sys.modules:
            del sys.modules[mod_name]
        source = _get_module_source(mod_name)
        assert "app.config" not in source, f"{mod_name} references app.config"


def test_fresh_import_does_not_import_app_storage():
    for mod_name in _MODULES_TO_CHECK:
        if mod_name in sys.modules:
            del sys.modules[mod_name]
        source = _get_module_source(mod_name)
        assert "app.storage" not in source, f"{mod_name} references app.storage"


def test_fresh_import_does_not_import_dhan_provider_broker():
    broker_terms = ["app.dhan", "broker_router", "paper_broker"]
    for mod_name in _MODULES_TO_CHECK:
        if mod_name in sys.modules:
            del sys.modules[mod_name]
        source = _get_module_source(mod_name)
        for term in broker_terms:
            assert term not in source, f"{mod_name} references {term}"


def test_source_has_no_read_json_write_json_open_env():
    forbidden = ["read_json", "write_json", "open(", "os.environ", ".env"]
    for mod_name in _MODULES_TO_CHECK:
        if mod_name in sys.modules:
            del sys.modules[mod_name]
        source = _get_module_source(mod_name)
        for term in forbidden:
            assert term not in source, f"{mod_name} contains '{term}'"


def test_source_has_no_risk_order_runtime_final30_adaptive_universe():
    for mod_name in _MODULES_TO_CHECK:
        if mod_name in sys.modules:
            del sys.modules[mod_name]
        source = _get_module_source(mod_name)
        for term in _FORBIDDEN_RISK_RUNTIME:
            if term in source and term not in ("final30",):
                pytest.fail(f"{mod_name} contains '{term}'")
            elif term == "final30":
                assert "final30_intraday_replacement_enabled" not in source
                assert "lock_final_30_for_today" not in source
                assert "create_progressive_lock" not in source


def test_source_has_no_runtime_script_imports():
    script_terms = ["scripts.", "from scripts", "import scripts"]
    for mod_name in _MODULES_TO_CHECK:
        if mod_name in sys.modules:
            del sys.modules[mod_name]
        source = _get_module_source(mod_name)
        for term in script_terms:
            assert term not in source, f"{mod_name} references {term}"


def test_allowed_imports_only_per_module():
    for mod_name, allowed in _ALLOWED_IMPORTS_BY_MODULE.items():
        if mod_name in sys.modules:
            del sys.modules[mod_name]
        mod = importlib.import_module(mod_name)
        source = _get_module_source(mod_name)
        for line in source.splitlines():
            stripped = line.strip()
            if stripped.startswith("import ") or stripped.startswith("from "):
                if stripped.startswith("from __future__"):
                    continue
                if stripped == "from __future__ import annotations":
                    continue
                found_allowed = False
                for allowed_term in allowed:
                    if allowed_term in stripped:
                        found_allowed = True
                        break
                assert found_allowed, (
                    f"{mod_name} has import line '{stripped}' "
                    f"which is not in allowed set {allowed}"
                )


def test_no_existing_protected_files_modified():
    import subprocess
    result = subprocess.run(
        ["git", "diff", "--name-only"],
        capture_output=True, text=True, cwd="/root/nse-trading-engine",
    )
    changed = result.stdout.strip().splitlines()
    changed = [f for f in changed if f]
    new_files = [f for f in changed if f.startswith("app/phase4/") or f.startswith("tests/")]
    protected = [
        "app/reporting.py",
        "app/operator_report.py",
        "app/market_close_email_report.py",
        "app/agent_bridge.py",
    ]
    for f in changed:
        if f == "app/reporting.py" and _reporting_phase5c_passthrough_is_narrow():
            continue
        if f == "app/operator_report.py" and _operator_report_phase5b_import_is_narrow():
            continue
        if f in protected:
            pytest.fail(f"Protected file modified: {f}")
    existing_phase4 = [
        "app/phase4/replacement_runtime_report_preview.py",
        "app/phase4/replacement_operator_bridge.py",
        "app/phase4/replacement_report.py",
        "app/phase4/controlled_replacement.py",
        "app/phase4/current_day_pulse.py",
        "app/phase4/market_regime.py",
        "app/phase4/evidence_board.py",
        "app/phase4/playbook_router.py",
        "app/phase4/playbook_governance.py",
    ]
    for f in changed:
        if f in CHECKPOINT_A_ALLOWED_EXISTING_PHASE4_CHANGES:
            continue
        if f in existing_phase4:
            pytest.fail(f"Existing phase4 file modified: {f}")


def test_scripts_directory_has_no_diff():
    import subprocess
    result = subprocess.run(
        ["git", "diff", "--name-only", "--", "scripts/"],
        capture_output=True, text=True, cwd="/root/nse-trading-engine",
    )
    approved = {
        "scripts/install_cli_wrappers.sh",
        "scripts/daily_start.py",
        "scripts/dhan_data_once.py",
        "scripts/dhan_ltp_once.py",
        "scripts/live_console.py",
        "scripts/nse_market_data_plane.py",
        "scripts/paper_architecture_cli.py",
            "scripts/market_open_validation.py",
            "scripts/market_open_canary.py",
            "scripts/market_open_supervisor.py",
        "scripts/monday_market_validation.py",
        "scripts/morning_proof.py",
        "scripts/morning_start_now.py",
        "scripts/tomorrow_readiness.py",
        "scripts/nse_zerodha_instruments_refresh.sh",
        "scripts/nse_zerodha_preflight.sh",
        "scripts/nse_zerodha_token_setup.sh",
        "scripts/operator_doctor.py",
        "scripts/compact_history.py",
            "scripts/activate_canonical_execution_store.py",
            "scripts/benchmark_canonical_runtime.py",
            "scripts/checkpoint_backup.py",
            "scripts/migrate_execution_lifecycle.py",
            "scripts/restore_canonical_active_baseline.py",
            "scripts/rollback_restore.py",
        "scripts/eod_paper_reconcile.py",
        "scripts/paper_clear_stale.py",
        "scripts/paper_operator.py",
        "scripts/paper_status.py",
            "scripts/paper_session_loop.py",
            "scripts/paper_eod_squareoff.py",
        "scripts/paper_watch.py",
        "scripts/provider_intelligence_report.py",
        "scripts/reconcile_execution_state_readiness.py",
        "scripts/runtime_truth.py",
        "scripts/status_summary.py",
        "scripts/verify_release_manifest.py",
        "scripts/zerodha_auth_manager.py",
        "scripts/zerodha_callback_listener_windows.ps1",
        "scripts/zerodha_guided_auth.py",
        "scripts/zerodha_instruments_refresh.py",
        "scripts/zerodha_local_callback_listener.py",
        "scripts/zerodha_preflight.py",
        "scripts/zerodha_token_setup.py",
    }
    changed = result.stdout.strip().splitlines() if result.stdout.strip() else []
    unexpected = [path for path in changed if path not in approved]
    assert not unexpected, f"Scripts directory has unapproved changes: {unexpected}"


def test_data_env_clean():
    import subprocess
    for path in ["data/", ".env"]:
        result = subprocess.run(
            ["git", "diff", "--cached", "--name-only", "--", path, ".env.*"],
            capture_output=True, text=True, cwd="/root/nse-trading-engine",
        )
        assert result.stdout.strip() == "", f"{path} is staged: {result.stdout.strip()}"
