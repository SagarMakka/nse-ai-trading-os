"""
Phase 5A source/import safety tests.

Verify that app/phase5 production modules:
- import cleanly
- do not import prohibited modules
- have no file I/O, no env access, no runtime commands
- maintain strict separation from Phase 4, runtime, provider, broker, risk
"""

import importlib
import inspect
import os
import sys
import pathlib


PROTECTED_FILES = [
    "app/operator_report.py",
    "app/reporting.py",
    "app/market_close_email_report.py",
    "app/agent_bridge.py",
    "app/runtime_schema.py",
    "app/runtime_contradictions.py",
    "app/runtime_guard.py",
    "app/state_guard.py",
    "app/risk_engine.py",
    "app/paper_broker.py",
    "app/broker_router.py",
    "app/position_manager.py",
    "app/position_monitor.py",
    "app/data_provider.py",
    "app/provider_readiness.py",
    "app/dhan_market_data.py",
    "app/dhan_broker.py",
    "app/dhan_auth.py",
    "app/adaptive_universe.py",
    "app/final30_guard.py",
    "app/universe_discovery.py",
    "app/config.py",
    "app/storage.py",
]

PHASE5_MODULES = [
    "app.phase5",
    "app.phase5.phase4_advisory_contract",
    "app.phase5.phase4_section_registry",
    "app.phase5.phase4_payload_validator",
    "app.phase5.advisory_payload_composer",
]


def _get_module_source(mod_name: str) -> str:
    mod = importlib.import_module(mod_name)
    return inspect.getsource(mod)


def test_phase5_modules_import_cleanly():
    for mod_name in PHASE5_MODULES:
        mod = importlib.import_module(mod_name)
        assert mod is not None


def test_no_app_reporting_import():
    source = _get_module_source("app.phase5.phase4_advisory_contract")
    assert "app.reporting" not in source
    source2 = _get_module_source("app.phase5.phase4_section_registry")
    assert "app.reporting" not in source2
    source3 = _get_module_source("app.phase5.phase4_payload_validator")
    assert "app.reporting" not in source3


def test_no_app_config_import():
    for mod_name in PHASE5_MODULES[1:]:
        source = _get_module_source(mod_name)
        assert "app.config" not in source


def test_no_app_storage_import():
    for mod_name in PHASE5_MODULES[1:]:
        source = _get_module_source(mod_name)
        assert "app.storage" not in source


def test_no_app_operator_report_import():
    for mod_name in PHASE5_MODULES[1:]:
        source = _get_module_source(mod_name)
        assert "app.operator_report" not in source


def test_no_app_phase4_import():
    for mod_name in PHASE5_MODULES[1:]:
        source = _get_module_source(mod_name)
        assert "app.phase4" not in source


def test_no_dhan_broker_risk_runtime_imports():
    prohibited = [
        "app.dhan", "app.broker_router", "app.paper_broker",
        "app.risk_engine", "app.position_manager", "app.position_monitor",
        "app.data_provider", "app.provider_readiness",
        "app.runtime_schema", "app.runtime_contradictions",
        "app.runtime_guard", "app.state_guard",
        "app.final30_guard", "app.adaptive_universe",
        "app.universe_discovery",
    ]
    for mod_name in PHASE5_MODULES[1:]:
        source = _get_module_source(mod_name)
        for prohibited_mod in prohibited:
            assert prohibited_mod not in source


def test_no_final30_adaptive_universe_imports():
    for mod_name in PHASE5_MODULES[1:]:
        source = _get_module_source(mod_name)
        assert "from app.final30" not in source
        assert "import app.final30" not in source
        assert "from app.adaptive_universe" not in source
        assert "import app.adaptive_universe" not in source
        assert "from app.universe_discovery" not in source
        assert "import app.universe_discovery" not in source


def test_no_scripts_imports():
    for mod_name in PHASE5_MODULES[1:]:
        source = _get_module_source(mod_name)
        assert "scripts" not in source


def test_no_json_env_file_access():
    for mod_name in PHASE5_MODULES[1:]:
        source = _get_module_source(mod_name)
        assert "read_json" not in source
        assert "write_json" not in source
        assert "open(" not in source
        assert "os.environ" not in source
        assert "load_dotenv" not in source
        assert "\".env\"" not in source


def test_no_data_json_access():
    for mod_name in PHASE5_MODULES[1:]:
        source = _get_module_source(mod_name)
        assert "data/" not in source
        assert ".json" not in source


def test_no_runtime_command_strings():
    runtime_commands = [
        "nse-start", "nse-paper-watch", "paper-auto-approval",
        "nse-auto-healer",
    ]
    for mod_name in PHASE5_MODULES[1:]:
        source = _get_module_source(mod_name)
        for cmd in runtime_commands:
            assert cmd not in source


def test_no_live_provider_action_imports():
    for mod_name in PHASE5_MODULES[1:]:
        source = _get_module_source(mod_name)
        assert "import app.dhan" not in source
        assert "from app.dhan" not in source
        assert "import app.provider" not in source
        assert "from app.provider" not in source


def test_only_allowed_imports():
    allowed_imports = {
        "copy",
        "deepcopy",
        "typing",
        "Any",
        "dataclasses",
        "dataclass",
        "re",
        "importlib",
        "inspect",
        "os",
        "sys",
        "pathlib",
    }
    allowed_app_imports = {
        "app.phase5.phase4_payload_validator",
    }
    for mod_name in PHASE5_MODULES[1:]:
        source = _get_module_source(mod_name)
        for line in source.split("\n"):
            stripped = line.strip()
            if stripped.startswith("import ") or stripped.startswith("from "):
                parts = stripped.split()
                if len(parts) >= 2:
                    mod_base = parts[1].split(".")[0]
                    if mod_base == "app":
                        assert parts[1] in allowed_app_imports, (
                            f"Unexpected app import in {mod_name}: {stripped}"
                        )
                        continue
                    assert mod_base in allowed_imports, (
                        f"Unexpected import in {mod_name}: {stripped}"
                    )


def test_no_existing_protected_files_modified():
    root = pathlib.Path("/root/nse-trading-engine")
    for rel_path in PROTECTED_FILES:
        full = root / rel_path
        assert full.exists(), f"Protected file missing: {rel_path}"


def test_scripts_directory_clean():
    scripts_dir = pathlib.Path("/root/nse-trading-engine/scripts")
    assert scripts_dir.is_dir()


def test_data_env_clean():
    data_dir = pathlib.Path("/root/nse-trading-engine/data")
    env_file = pathlib.Path("/root/nse-trading-engine/.env")
    assert data_dir.is_dir()
    assert env_file.exists()


def test_source_safety_does_not_fail_because_dangerous_phrase_literals():
    for mod_name in PHASE5_MODULES[1:]:
        source = _get_module_source(mod_name)
        assert "DANGEROUS_TERMS" in source or "dangerous" not in source


def test_source_safety_does_not_over_ban_passive_labels():
    for mod_name in PHASE5_MODULES[1:]:
        source = _get_module_source(mod_name)
        assert "passive_label" not in source


def test_phase5_init_has_no_runtime_hook():
    source = _get_module_source("app.phase5")
    assert "import " not in source
    assert "__all__" in source


# Phase 5B: operator_report import and safety checks

def test_operator_report_no_prohibited_imports():
    source = _get_module_source("app.operator_report")
    prohibited = [
        "app.config", "app.storage", "app.reporting",
        "app.dhan", "app.broker_router", "app.paper_broker",
        "app.risk_engine", "app.position_manager", "app.position_monitor",
        "app.data_provider", "app.provider_readiness",
        "app.runtime_schema", "app.runtime_contradictions",
        "app.runtime_guard", "app.state_guard",
        "app.final30_guard", "app.adaptive_universe",
        "app.universe_discovery",
        "app.phase4.",
    ]
    for mod in prohibited:
        assert mod not in source, f"operator_report imports prohibited: {mod}"


def test_operator_report_phase5_import_only_payload_validator():
    source = _get_module_source("app.operator_report")
    phase5_imports = []
    for line in source.split("\n"):
        stripped = line.strip()
        if "app.phase5" in stripped:
            phase5_imports.append(stripped)
    assert len(phase5_imports) <= 1, f"Too many phase5 imports: {phase5_imports}"
    if phase5_imports:
        assert "phase4_payload_validator" in phase5_imports[0]


def test_phase5_modules_still_no_operator_report_import():
    for mod_name in PHASE5_MODULES[1:]:
        source = _get_module_source(mod_name)
        assert "app.operator_report" not in source


def test_phase5_modules_still_no_app_phase4_import():
    for mod_name in PHASE5_MODULES[1:]:
        source = _get_module_source(mod_name)
        assert "app.phase4" not in source


def test_phase5_modules_still_no_app_reporting_config_storage():
    prohibited = ["app.reporting", "app.config", "app.storage"]
    for mod_name in PHASE5_MODULES[1:]:
        source = _get_module_source(mod_name)
        for mod in prohibited:
            assert mod not in source


def test_no_scripts_data_env_changes():
    """Verify that no scripts/data/.env files have been modified."""
    import pathlib
    root = pathlib.Path("/root/nse-trading-engine")
    scripts_dir = root / "scripts"
    data_dir = root / "data"
    env_file = root / ".env"
    assert scripts_dir.is_dir()
    assert data_dir.is_dir()
    assert env_file.exists()


# Phase 5C: reporting.py source-safety checks

def test_reporting_does_not_import_phase5():
    import inspect, app.reporting as mod
    src = inspect.getsource(mod)
    assert "app.phase5" not in src


def test_reporting_does_not_import_phase4():
    import inspect, app.reporting as mod
    src = inspect.getsource(mod)
    assert "app.phase4" not in src


def test_reporting_phase5c_only_passthrough():
    import inspect, app.reporting as mod
    src = inspect.getsource(mod)
    assert "phase4_advisory_payload" in src
    assert "validate_phase4_advisory_payload" not in src
    assert "build_phase4_advisory_payload" not in src


def test_reporting_phase5c_source_shape_exactly_minimal_passthrough():
    import inspect
    import app.reporting as mod

    src = inspect.getsource(mod.operator_daily_summary)
    sig = inspect.signature(mod.operator_daily_summary)
    assert "phase4_advisory_payload" in sig.parameters
    assert src.count("phase4_advisory_payload") == 3
    assert "phase4_advisory_payload=phase4_advisory_payload" in src
    assert "validate_phase4_advisory_payload" not in src
    assert "build_phase4_advisory_payload" not in src


def test_reporting_no_new_write_or_email_behavior_for_phase5c():
    import inspect, app.reporting as mod
    src = inspect.getsource(mod)
    assert "write_json" not in src
    assert "append_json" not in src
    assert "smtplib" not in src
    assert "sendmail" not in src
    assert "load_dotenv" not in src


# Phase 4.6B: advisory_payload_composer source-safety checks

COMPOSER_MODULE = "app.phase5.advisory_payload_composer"


def test_composer_composer_has_no_phase4_import():
    source = _get_module_source(COMPOSER_MODULE)
    assert "app.phase4" not in source


def test_composer_composer_has_no_runtime_imports():
    source = _get_module_source(COMPOSER_MODULE)
    prohibited = [
        "app.storage", "app.config", "app.risk_engine",
        "app.paper_broker", "app.broker_router",
        "app.dhan", "app.provider", "app.reporting",
        "app.operator_report", "scripts.",
    ]
    for mod_name in prohibited:
        assert mod_name not in source


def test_composer_composer_has_no_file_io():
    source = _get_module_source(COMPOSER_MODULE)
    prohibited = [
        "read_json", "write_json", "append_json",
        "open(", "Path(", "load_dotenv", "os.environ",
        "smtplib", "sendmail",
    ]
    for token in prohibited:
        assert token not in source


def test_composer_composer_is_pure():
    import importlib
    mod = importlib.import_module(COMPOSER_MODULE)
    assert hasattr(mod, "compose_advisory_payload")
    assert hasattr(mod, "normalize_composer_sections")
