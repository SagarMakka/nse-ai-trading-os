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

FORBIDDEN_IMPORTS = frozenset({
    "app.reporting",
    "app.config",
    "app.storage",
    "dotenv",
    "app.dhan",
    "app.dhan_auth",
    "app.dhan_broker",
    "app.dhan_market_data",
    "app.broker_router",
    "app.paper_broker",
    "app.risk_engine",
    "app.state_guard",
    "app.runtime_guard",
    "app.final30_guard",
    "app.adaptive_universe",
    "app.universe_discovery",
    "app.alpha",
    "app.learning_engine",
    "app.strategy_lab",
    "app.strategy_intelligence",
    "app.execution_quality",
    "app.trade_quality",
    "app.provider_readiness",
    "app.data_provider",
    "app.runtime_schema",
    "app.runtime_contradictions",
})

FORBIDDEN_TERMS = frozenset({
    "open(",
    ".env",
    "read_json",
    "write_json",
    "os.environ",
    "load_dotenv",
    "load_config",
    "operator_daily_summary",
    "nse-start",
    "nse-paper-watch",
    "approve_trade",
    "execute_trade",
    "scan_universe",
    "scan_nse",
    "fetch_live",
    "provider_call",
    "api_call",
})

ALLOWED_APP_IMPORTS = frozenset()

MARKET_DATA_PLANE_EXISTING_ALLOWED_CHANGES = frozenset({
    "app/adaptive_universe.py",
    "app/canonical_market_data_plane.py",
    "app/config.py",
    "app/paper_architecture/validation_queue.py",
    "app/provider_readiness.py",
    "docs/DUAL_PROVIDER_CANONICAL_MARKET_DATA_PLANE.md",
    "scripts/nse_market_data_plane.py",
    "scripts/paper_architecture_cli.py",
    "tests/test_canonical_market_data_plane.py",
    "tests/test_paper_architecture.py",
})

PHASE5B_OPERATOR_REPORT_IMPORT = (
    "from app.phase5.phase4_payload_validator import "
    "validate_phase4_advisory_payload"
)

OPERATOR_REPORT_FORBIDDEN_IMPORTS = frozenset({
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
})

PHASE5B_ALLOWED_TEST_CHANGES = frozenset({
    "tests/test_operator_report.py",
    "tests/test_phase5_source_safety.py",
    "tests/test_phase4_batch_a_source_safety.py",
    "tests/test_phase4_batch_b_source_safety.py",
    "tests/test_phase4_batch_c_source_safety.py",
    "tests/test_phase4_batch_d_source_safety.py",
})

TEST002_CONTAINMENT_CORE_CHANGES = frozenset({
    "app/api_server.py",
    "pytest.ini",
    "scripts/status_summary.py",
    "tests/conftest.py",
    "tests/pytest_bootstrap/sitecustomize.py",
    "tests/pytest_bootstrap/pytest_cache_isolation.py",
    "tests/test_api_control_plane_security.py",
    "tests/test_api_executor_lifecycle.py",
    "tests/test_canonical_active_backup.py",
    "tests/test_morning_acceptance.py",
    "tests/test_nse67_operations.py",
    "tests/test_open_position_ws_runtime_wiring.py",
    "tests/test_paper_execution_integration_ip5.py",
    "tests/test_paper_session_loop_nse69.py",
    "tests/test_reporting_stale_state_contract.py",
    "tests/test_runtime_integration_operator_commands.py",
    "tests/test_runtime_truth_graph.py",
    "tests/test_restore_canonical_active_baseline.py",
    "tests/test_status_summary.py",
    "tests/test_status_summary_containment.py",
    "tests/test_pytest_cache_containment.py",
    "tests/test_pytest_process_containment.py",
    "tests/test_zerodha_auth_permanent_flow.py",
})
TEST003_LIFECYCLE_DETERMINISM_CHANGES = frozenset({
    "app/offline_acceptance.py",
    "app/position_monitor.py",
    "tests/test_dhan_live_tick_adapter.py",
    "tests/test_open_position_ws_runtime_wiring.py",
    "tests/test_phase4_batch_c_source_safety.py",
    "tests/test_phase4_batch_d_source_safety.py",
    "tests/test_test_lifecycle_determinism.py",
})
TEST002_MARKER_ADDITIONS = frozenset({
    "",
    "# TEST-002: each collected case in this module explicitly receives only these",
    "# validated child-command profiles; all other subprocess forms remain denied.",
    "import pytest as _pytest_containment",
    "pytestmark = _pytest_containment.mark.allow_subprocess('bash-syntax')",
    "pytestmark = _pytest_containment.mark.allow_subprocess('git')",
    "pytestmark = _pytest_containment.mark.allow_subprocess('git', 'python')",
    "pytestmark = _pytest_containment.mark.allow_subprocess('git', 'multiprocessing', 'python')",
    "pytestmark = _pytest_containment.mark.allow_subprocess('python')",
})


def _test002_subprocess_marker_change_is_narrow(path: str) -> bool:
    if not path.startswith("tests/"):
        return False
    result = subprocess.run(
        ["git", "diff", "--unified=0", "--", path],
        capture_output=True,
        text=True,
        cwd="/root/nse-trading-engine",
    )
    additions: list[str] = []
    for line in result.stdout.splitlines():
        if line.startswith(("+++", "---", "@@")):
            continue
        if line.startswith("-"):
            return False
        if line.startswith("+"):
            additions.append(line[1:])
    return bool(additions) and set(additions).issubset(TEST002_MARKER_ADDITIONS) and any(
        line.startswith("pytestmark = _pytest_containment.mark.allow_subprocess(")
        for line in additions
    )

# Checkpoint A is limited to current-day pulse ranking after fresh validation.
# This allowlist permits only the approved pulse/adaptive-universe test surface.
CHECKPOINT_A_ALLOWED_CHANGES = frozenset({
    "app/adaptive_universe.py",
    "app/phase4/current_day_pulse.py",
    "app/phase4/controlled_replacement.py",
    "tests/test_adaptive_universe.py",
    "tests/test_phase4_current_day_pulse.py",
    "tests/test_current_day_pulse_universe_integration.py",
    "tests/test_pulse_ranking.py",
    "tests/test_controlled_replacement_dry_run.py",
})

# CP1-CP17 maintenance cleanup patch only. This exact set excludes runtime,
# broker, Agent Bridge, provider, risk, position, strategy, and session-loop files.
MAINTENANCE_CLEANUP_ALLOWED_CHANGES = frozenset({
    ".gitignore",
    "app/paperclip_paper_execution_adapter_policy.py",
    "app/paperclip_paper_execution_adapter_contract.py",
    "app/paperclip_paper_execution_adapter_store.py",
    "docs/PAPERCLIP_PAPER_EXECUTION_ADAPTER_CP16.md",
    "tests/test_paperclip_paper_execution_adapter_policy.py",
    "tests/test_paperclip_paper_execution_adapter_contract.py",
    "tests/test_paperclip_paper_execution_adapter_store.py",
    "tests/test_phase4_batch_c_source_safety.py",
    "tests/test_phase4_batch_d_source_safety.py",
})

FINAL30_LTP_REFRESH_ALLOWED_CHANGES = frozenset({
    "app/config.py",
    "app/auto_healer.py",
    "app/final30_hydration.py",
    "app/market_data_router.py",
    "app/paper_execution_integration.py",
    "app/paper_execution_lifecycle.py",
    "app/position_monitor.py",
    "app/provider_data_contract.py",
    "app/provider_readiness.py",
    "app/provider_reliability_scorecard.py",
    "app/recovery_playbooks.py",
    "app/runtime_integration_control_plane.py",
    "app/runtime_truth_graph.py",
    "app/startup_coordinator.py",
    "app/trade_data_readiness.py",
    "app/verified_final30_snapshot.py",
    "app/zerodha_instruments.py",
    "app/zerodha_market_data.py",
    "app/zerodha_ws_ltp.py",
    "docs/MARKET_DATA_ROUTER_DESIGN.md",
    "docs/ZERODHA_AUTH_WINDOWS_GUIDE.md",
    "docs/ZERODHA_MARKET_DATA_PROVIDER.md",
    "scripts/install_cli_wrappers.sh",
    "scripts/market_open_validation.py",
    "scripts/market_open_canary.py",
    "scripts/market_open_supervisor.py",
    "scripts/morning_start_now.py",
    "scripts/nse_zerodha_instruments_refresh.sh",
    "scripts/nse_zerodha_preflight.sh",
    "scripts/nse_zerodha_token_setup.sh",
    "scripts/paper_session_loop.py",
    "scripts/paper_eod_squareoff.py",
    "scripts/paper_watch.py",
    "scripts/status_summary.py",
    "scripts/zerodha_callback_listener_windows.ps1",
    "scripts/zerodha_guided_auth.py",
    "scripts/zerodha_instruments_refresh.py",
    "scripts/zerodha_local_callback_listener.py",
    "scripts/zerodha_preflight.py",
    "scripts/zerodha_token_setup.py",
    "tests/test_auto_healer_action_graph.py",
    "tests/test_config_safety.py",
    "tests/test_final30_trade_data_readiness.py",
    "tests/test_live_market_readiness.py",
    "tests/test_market_data_router.py",
    "tests/test_morning_acceptance.py",
    "tests/test_nse68_daily_start.py",
    "tests/test_paper_execution_integration_ip5.py",
    "tests/test_paper_watch.py",
    "tests/test_paper_session_loop_nse69.py",
    "tests/test_paperclip_shadow_runtime_wiring_integration.py",
    "tests/test_provider_data_contract.py",
    "tests/test_runtime_integration_control_plane.py",
    "tests/test_phase4_batch_c_source_safety.py",
    "tests/test_phase4_batch_d_source_safety.py",
    "tests/test_phase4_batch_a_source_safety.py",
    "tests/test_phase4_batch_b_source_safety.py",
    "tests/test_recovery_playbooks.py",
    "tests/test_runtime_integration_control_plane.py",
    "tests/test_runtime_truth_graph.py",
    "tests/test_startup_gates.py",
    "tests/test_startup_coordinator.py",
    "tests/test_verified_final30_snapshot.py",
    "tests/test_zerodha_guided_auth.py",
    "tests/test_zerodha_instruments.py",
    "tests/test_zerodha_market_data_provider.py",
    "tests/test_zerodha_preflight.py",
    "tests/test_zerodha_router_integration.py",
    "tests/test_zerodha_token_setup.py",
    "tests/test_zerodha_ws_ltp.py",
    "tests/test_phase4_batch_c_source_safety.py",
    "tests/test_phase4_batch_d_source_safety.py",
})

CANONICAL_FINAL30_TRUTH_ALLOWED_CHANGES = frozenset({
    "app/adaptive_universe.py",
    "app/auto_healer_intelligence/final30_doctor.py",
    "app/final30_hydration.py",
    "app/final30_mutation_service.py",
    "app/final30_replacement.py",
    "app/final30_truth.py",
    "app/recovery_playbooks.py",
    "app/runtime_truth_graph.py",
    "app/startup_coordinator.py",
    "app/trade_data_readiness.py",
    "app/universe_discovery.py",
    "app/verified_final30_snapshot.py",
    "scripts/market_open_validation.py",
    "scripts/paper_watch.py",
    "scripts/status_summary.py",
    "tests/test_final30_stale_readiness.py",
    "tests/test_final30_mutation_service.py",
    "tests/test_final30_trade_data_readiness.py",
    "tests/test_market_open_validation.py",
    "tests/test_paper_watch.py",
    "tests/test_phase4_batch_b_source_safety.py",
    "tests/test_phase4_batch_c_source_safety.py",
    "tests/test_phase4_batch_d_source_safety.py",
})

CANONICAL_PAPER_RUNTIME_LIFECYCLE_ALLOWED_CHANGES = frozenset({
    "app/autofix_engine.py",
    "app/offline_acceptance.py",
    "app/paper_auto_approval_state.py",
    "app/paper_session_control.py",
    "app/runtime_lifecycle_coordinator.py",
    "app/self_heal.py",
    "app/state_guard.py",
    "app/stale_auto_approval_neutralizer.py",
    "app/war_room_os.py",
    "scripts/daily_start.py",
    "scripts/live_console.py",
    "scripts/market_open_supervisor.py",
    "scripts/monday_market_validation.py",
    "scripts/morning_start_now.py",
    "scripts/operator_doctor.py",
    "scripts/paper_operator.py",
    "scripts/paper_session_loop.py",
    "tests/test_daily_start_morning_acceptance.py",
    "tests/test_dhan_rate_limit_resilience.py",
    "tests/test_nse68_daily_start.py",
    "tests/test_atomic_paper_transaction.py",
    "tests/test_paper_auto_approval_canonical.py",
    "tests/test_paper_broker_safety.py",
    "tests/test_paper_entry_allowed.py",
    "tests/test_paper_operator_commands.py",
    "tests/test_paperclip_shadow_runtime_wiring_integration.py",
    "tests/test_phase2e_execution_quality.py",
    "tests/test_runtime_lifecycle_coordinator.py",
    "tests/test_phase4_batch_a_source_safety.py",
    "tests/test_phase4_batch_b_source_safety.py",
    "tests/test_phase4_batch_c_source_safety.py",
    "tests/test_phase4_batch_d_source_safety.py",
})

STALE_AUTO_APPROVAL_NEUTRALIZER_ALLOWED_CHANGES = frozenset({
    "app/paper_auto_approval_state.py",
    "app/paper_runtime_lifecycle.py",
    "app/runtime_integration_control_plane.py",
    "app/stale_auto_approval_neutralizer.py",
    "app/startup_coordinator.py",
    "scripts/install_cli_wrappers.sh",
    "scripts/market_open_validation.py",
    "scripts/neutralize_stale_auto_approval.py",
    "scripts/nse_paper_neutralize_stale_approval.sh",
    "scripts/operator_doctor.py",
    "scripts/paper_watch.py",
    "tests/test_neutralize_stale_auto_approval.py",
    "tests/test_phase4_batch_c_source_safety.py",
    "tests/test_phase4_batch_d_source_safety.py",
})

ROUTER_SELECTED_EXIT_QUOTE_ALLOWED_CHANGES = frozenset({
    "app/market_data_router.py",
    "app/position_manager.py",
    "app/position_transition_owner.py",
    "app/zerodha_market_data.py",
    "app/zerodha_ws_ltp.py",
    "tests/test_exit_quote.py",
    "tests/test_phase4_batch_c_source_safety.py",
    "tests/test_phase4_batch_d_source_safety.py",
})

SECURED_API_CONTROL_PLANE_ALLOWED_CHANGES = frozenset({
    "app/api_server.py",
    "tests/test_api_control_plane_security.py",
    "tests/test_phase4_batch_b_source_safety.py",
    "tests/test_phase4_batch_c_source_safety.py",
    "tests/test_phase4_batch_d_source_safety.py",
})

BOUNDED_HISTORY_RELEASE_ALLOWED_CHANGES = frozenset({
    ".python-version",
    "app/api_server.py",
    "app/autofix_engine.py",
    "app/history_retention.py",
    "app/execution_state_reconciliation.py",
    "app/instruments.py",
    "app/learning_engine.py",
    "app/paperclip_dashboard.py",
    "app/storage.py",
    "app/strategy_intelligence.py",
    "app/war_room_os.py",
    "docs/OPERATIONAL_HISTORY_RETENTION.md",
    "docs/CANONICAL_RUNTIME_PERFORMANCE_BASELINE.md",
    "docs/PAPER_RUNTIME_OPERATOR_RUNBOOK.md",
    "docs/PROJECT_MASTER_HANDOFF.md",
    "docs/RELEASE_MANIFEST.json",
    "docs/STABILIZATION_PROGRESS_LOG.md",
    "docs/SUPERVISED_PAPER_BURN_IN_LOG.md",
    "docs/SUPERVISED_PAPER_BURN_IN_PLAN.md",
    "requirements.txt",
    "requirements-runtime.txt",
    "requirements-dev.txt",
    "requirements-lock.txt",
    "requirements-windows-build.txt",
    "scripts/compact_history.py",
    "scripts/reconcile_execution_state_readiness.py",
    "scripts/morning_start_now.py",
    "scripts/paper_status.py",
    "scripts/verify_release_manifest.py",
    "tests/test_history_retention_release.py",
    "tests/test_execution_state_reconciliation_readiness.py",
    "tests/test_phase4_batch_a_source_safety.py",
    "tests/test_phase4_batch_b_source_safety.py",
    "tests/test_phase4_batch_c_source_safety.py",
    "tests/test_phase4_batch_d_source_safety.py",
    "windows/zerodha_daily_auth_app/build_windows_app.ps1",
})

BACKUP_AUTHORITY_RECOVERY_ALLOWED_CHANGES = frozenset({
    "app/canonical_active_backup.py",
    "app/storage.py",
    "scripts/checkpoint_backup.py",
    "scripts/restore_canonical_active_baseline.py",
    "scripts/rollback_restore.py",
    "tests/test_canonical_active_backup.py",
    "tests/test_nse67_operations.py",
    "tests/test_restore_canonical_active_baseline.py",
    "tests/test_state_file_hardening.py",
})

CANONICAL_SQLITE_ACTIVATION_ALLOWED_CHANGES = frozenset({
    "app/canonical_execution_store.py",
    "app/execution_state_reconciliation.py",
    "scripts/activate_canonical_execution_store.py",
    "scripts/benchmark_canonical_runtime.py",
    "scripts/migrate_execution_lifecycle.py",
    "tests/test_canonical_execution_store.py",
    "tests/test_canonical_migration_accounting.py",
    "tests/test_canonical_operation_identity.py",
    "tests/test_canonical_active_backup.py",
    "tests/test_restore_canonical_active_baseline.py",
    "tests/test_paper_broker_entry_boundary.py",
    "tests/test_canonical_activation_recovery.py",
    "tests/test_execution_state_reconciliation_readiness.py",
    "tests/test_war_room_os.py",
    "tests/test_phase4_batch_a_source_safety.py",
    "tests/test_phase4_batch_b_source_safety.py",
    "tests/test_phase4_batch_c_source_safety.py",
    "tests/test_phase4_batch_d_source_safety.py",
})

DAILY_ACCOUNTING_AUTHORITY_ALLOWED_CHANGES = frozenset({
    "app/canonical_execution_store.py",
    "app/daily_accounting.py",
    "app/position_manager.py",
    "app/risk_engine.py",
    "scripts/daily_start.py",
    "scripts/eod_paper_reconcile.py",
    "scripts/paper_clear_stale.py",
    "tests/test_canonical_execution_store.py",
    "tests/test_daily_accounting_authority.py",
    "tests/test_nse68_daily_start.py",
    "tests/test_paper_clear_stale.py",
    "tests/test_paperclip_runtime_gate_policy_integration.py",
    "tests/test_paperclip_shadow_runtime_wiring_integration.py",
    "tests/test_phase4_batch_a_source_safety.py",
    "tests/test_phase4_batch_b_source_safety.py",
    "tests/test_phase4_batch_c_source_safety.py",
    "tests/test_phase4_batch_d_source_safety.py",
})

EXEC_006_CANONICAL_CLOSE_ALLOWED_CHANGES = frozenset({
    "app/canonical_execution_store.py",
    "app/position_manager.py",
    "scripts/benchmark_canonical_runtime.py",
    "tests/test_benchmark_canonical_runtime.py",
    "tests/test_canonical_execution_store.py",
    "tests/test_phase4_batch_c_source_safety.py",
    "tests/test_phase4_batch_d_source_safety.py",
})

GENERATION_LIFECYCLE_ENTRY_ALLOWED_CHANGES = frozenset({
    "app/api_server.py",
    "app/burn_in_controller.py",
    "app/paper_auto_approval_state.py",
    "app/runtime_lifecycle_coordinator.py",
    "app/war_room_os.py",
    "docs/PRE_BURN_IN_RED_TEAM_AUDIT.md",
    "docs/PROJECT_MASTER_HANDOFF.md",
    "docs/STABILIZATION_PROGRESS_LOG.md",
    "tests/test_auto_approval_lifecycle.py",
    "tests/test_burn_in_controller.py",
    "tests/test_dhan_broker_hard_disable.py",
    "tests/test_nse68_daily_start.py",
    "tests/test_paper_auto_approval_canonical.py",
    "tests/test_paper_broker_entry_boundary.py",
    "tests/test_paper_entry_allowed.py",
    "tests/test_paper_session_loop_nse69.py",
    "tests/test_paperclip_reliability.py",
    "tests/test_runtime_lifecycle_coordinator.py",
    "tests/test_startup_gates.py",
    "tests/test_phase4_batch_b_source_safety.py",
    "tests/test_phase4_batch_c_source_safety.py",
    "tests/test_phase4_batch_d_source_safety.py",
})

MARKET_EVENT_PROVIDER_SAFETY_ALLOWED_CHANGES = frozenset({
    "app/adaptive_universe.py",
    "app/candle_evidence.py",
    "app/config.py",
    "app/dhan_live_tick_adapter.py",
    "app/dhan_market_data.py",
    "app/ltp_derived_candles.py",
    "app/main.py",
    "app/market_context.py",
    "app/market_data_router.py",
    "app/offline_acceptance.py",
    "app/open_position_fresh_data.py",
    "app/open_position_tick_feed.py",
    "app/phase4/current_day_pulse.py",
    "app/position_manager.py",
    "app/position_monitor.py",
    "app/position_transition_owner.py",
    "app/provider_data_contract.py",
    "app/provider_fallback_integration.py",
    "app/runtime_truth_graph.py",
    "app/strategy_intelligence.py",
    "app/symbol_ltp_freshness.py",
    "app/trade_data_readiness.py",
    "app/universe.py",
    "app/universe_scanner.py",
    "app/zerodha_market_data.py",
    "app/zerodha_ws_ltp.py",
    "docs/PRE_BURN_IN_RED_TEAM_AUDIT.md",
    "docs/PROJECT_MASTER_HANDOFF.md",
    "docs/STABILIZATION_PROGRESS_LOG.md",
    "scripts/market_open_canary.py",
    "scripts/morning_start_now.py",
    "scripts/paper_eod_squareoff.py",
    "scripts/paper_session_loop.py",
    "tests/test_eod_price_safety.py",
    "tests/test_exit_quote.py",
    "tests/test_final30_trade_data_readiness.py",
    "tests/test_final30_market_data_router_integration.py",
    "tests/test_intraday_equity_filter.py",
    "tests/test_ltp_derived_candles.py",
    "tests/test_live_market_readiness.py",
    "tests/test_market_data_freshness.py",
    "tests/test_market_data_router.py",
    "tests/test_market_data_router_failover.py",
    "tests/test_nse61_data_warmup.py",
    "tests/test_nse65_paper_scan.py",
    "tests/test_open_position_fresh_data.py",
    "tests/test_open_position_tick_feed.py",
    "tests/test_open_position_monitor_failsafe.py",
    "tests/test_paper_session_loop_nse69.py",
    "tests/test_paper_watch.py",
    "tests/test_pre_entry_protection_gate.py",
    "tests/test_phase4_current_day_pulse.py",
    "tests/test_phase2b1_cache_signal_freshness.py",
    "tests/test_phase2b2_same_candle_dedup.py",
    "tests/test_phase2c_volatility_sl_target.py",
    "tests/test_position_monitor_watchdog.py",
    "tests/test_position_cache_session_safety.py",
    "tests/test_preflight_guardian.py",
    "tests/test_position_transition_owner.py",
    "tests/test_provider_data_contract.py",
    "tests/test_provider_fallback_integration.py",
    "tests/test_provider_intelligence_router_policy.py",
    "tests/test_runtime_truth_graph.py",
    "tests/test_strategy_intelligence.py",
    "tests/test_universe.py",
    "tests/test_universe_discovery.py",
    "tests/test_universe_scanner.py",
    "tests/test_verified_final30_snapshot.py",
    "tests/test_zerodha_market_data_provider.py",
    "tests/test_zerodha_router_integration.py",
    "tests/test_phase4_batch_b_source_safety.py",
    "tests/test_phase4_batch_c_source_safety.py",
    "tests/test_phase4_batch_d_source_safety.py",
})

ZERODHA_CANDLE_READINESS_ALLOWED_CHANGES = frozenset({
    "app/zerodha_market_data.py",
    "docs/ZERODHA_MARKET_DATA_PROVIDER.md",
    "scripts/zerodha_preflight.py",
    "tests/test_dhan_market_data.py",
    "tests/test_zerodha_market_data_provider.py",
    "tests/test_zerodha_preflight.py",
    "tests/test_zerodha_router_integration.py",
    "tests/test_phase4_batch_c_source_safety.py",
    "tests/test_phase4_batch_d_source_safety.py",
})

PROVIDER_INTELLIGENCE_RECOVERY_ALLOWED_CHANGES = frozenset({
    "app/provider_intelligence.py",
    "scripts/provider_intelligence_report.py",
    "scripts/zerodha_preflight.py",
    "tests/test_provider_intelligence.py",
    "tests/test_provider_intelligence_report.py",
    "tests/test_zerodha_preflight.py",
    "tests/test_phase4_batch_a_source_safety.py",
    "tests/test_phase4_batch_b_source_safety.py",
    "tests/test_phase4_batch_c_source_safety.py",
    "tests/test_phase4_batch_d_source_safety.py",
})

ZERODHA_DAILY_AUTH_ASSISTANT_ALLOWED_CHANGES = frozenset({
    "app/config.py",
    "app/startup_coordinator.py",
    "docs/ZERODHA_AUTH_WINDOWS_GUIDE.md",
    "docs/ZERODHA_DAILY_AUTH_ASSISTANT.md",
    "docs/ZERODHA_MARKET_DATA_PROVIDER.md",
    "docs/ZERODHA_ONE_CLICK_DAILY_AUTH.md",
    "scripts/zerodha_auth_manager.py",
    "scripts/zerodha_callback_listener_windows.ps1",
    "scripts/zerodha_guided_auth.py",
    "scripts/zerodha_local_callback_listener.py",
    "tests/test_zerodha_auth_doctor.py",
    "tests/test_zerodha_auth_manager.py",
    "tests/test_zerodha_auth_permanent_flow.py",
    "tests/test_zerodha_auth_redirect_setup.py",
    "tests/test_zerodha_auth_startup_integration.py",
    "tests/test_zerodha_auth_stdin_exchange.py",
    "tests/test_zerodha_auth_windows_helper.py",
    "tests/test_zerodha_one_click_windows_installer.py",
    "tests/test_zerodha_guided_auth.py",
    "tests/test_zerodha_token_setup.py",
    "tests/test_phase4_batch_a_source_safety.py",
    "tests/test_phase4_batch_b_source_safety.py",
    "tests/test_phase4_batch_c_source_safety.py",
    "tests/test_phase4_batch_d_source_safety.py",
})

BOUNDED_STATUS_SUMMARY_ALLOWED_CHANGES = frozenset({
    "pytest.ini",
    "app/market_data_router.py",
    "app/provider_intelligence.py",
    "app/runtime_truth_graph.py",
    "app/trade_data_readiness.py",
    "scripts/daily_start.py",
    "scripts/runtime_truth.py",
    "scripts/status_summary.py",
    "tests/test_pytest_hang_guard.py",
    "tests/test_status_summary.py",
    "tests/test_provider_intelligence_report.py",
    "tests/test_provider_intelligence_storage.py",
    "tests/test_phase4_batch_a_source_safety.py",
    "tests/test_phase4_batch_b_source_safety.py",
    "tests/test_phase4_batch_c_source_safety.py",
    "tests/test_phase4_batch_d_source_safety.py",
})

P0_STALE_DATA_FRESHNESS_ALLOWED_CHANGES = frozenset({
    "app/dhan_market_data.py",
    "app/position_manager.py",
    "app/position_monitor.py",
    "app/provider_readiness.py",
    "app/symbol_ltp_freshness.py",
    "tests/test_dhan_market_data.py",
    "tests/test_live_market_readiness.py",
    "tests/test_open_position_fresh_data.py",
    "tests/test_open_position_tick_feed.py",
    "tests/test_open_position_ws_runtime_wiring.py",
    "tests/test_paper_session_loop_nse69.py",
    "tests/test_paperclip_runtime_gate_policy_integration.py",
    "tests/test_paperclip_shadow_runtime_wiring_integration.py",
    "tests/test_phase4_batch_b_source_safety.py",
    "tests/test_phase4_batch_c_source_safety.py",
    "tests/test_phase4_batch_d_source_safety.py",
    "tests/test_position_cache_session_safety.py",
    "tests/test_position_lifecycle.py",
    "tests/test_position_monitor_watchdog.py",
    "tests/test_provider_readiness.py",
})

LIVE_CONSOLE_DAILY_AUTOPILOT_ALLOWED_CHANGES = frozenset({
    "app/provider_intelligence.py",
    "scripts/install_cli_wrappers.sh",
    "scripts/status_summary.py",
    "tests/test_runtime_schema_validation.py",
    "tests/test_phase4_batch_c_source_safety.py",
    "tests/test_phase4_batch_d_source_safety.py",
})

PRESESSION_DHAN_READONLY_DIAGNOSTIC_ALLOWED_CHANGES = frozenset({
    "app/dhan_market_data.py",
    "scripts/dhan_ltp_once.py",
    "tests/test_state_root_isolation.py",
    "tests/test_phase4_batch_a_source_safety.py",
    "tests/test_phase4_batch_b_source_safety.py",
    "tests/test_phase4_batch_c_source_safety.py",
    "tests/test_phase4_batch_d_source_safety.py",
})

PROVIDER_TELEMETRY_CANONICAL_FENCE_ALLOWED_CHANGES = frozenset({
    "app/data_provider.py",
    "app/dhan_market_data.py",
    "app/provider_telemetry.py",
    "tests/test_provider_operational_telemetry.py",
    "tests/test_phase4_batch_b_source_safety.py",
    "tests/test_phase4_batch_c_source_safety.py",
    "tests/test_phase4_batch_d_source_safety.py",
})

FINAL_OFFLINE_MARKET_REPLAY_ALLOWED_CHANGES = frozenset({
    "docs/FINAL_OFFLINE_MARKET_REPLAY_REPORT.md",
    "tests/test_final_offline_market_replay.py",
})

FINAL_V4_READINESS_COMMAND_ALLOWED_CHANGES = frozenset({
    "app/adaptive_universe.py",
    "app/auto_healer.py",
    "app/decision_schemas.py",
    "app/dhan_market_data.py",
    "app/final30_guard.py",
    "app/morning_failure_matrix.py",
    "app/provider_intelligence.py",
    "app/recovery_playbooks.py",
    "app/runtime_checkpoint.py",
    "app/runtime_truth_command_unification.py",
    "app/universe_discovery.py",
    "docs/ADAPTIVE_UNIVERSE_RUNBOOK.md",
    "docs/MARKET_OPEN_OPERATIONS_RUNBOOK.md",
    "docs/PAPER_LIVE_READINESS_RUNBOOK.md",
    "docs/ZERODHA_AUTH_WINDOWS_GUIDE.md",
    "docs/ZERODHA_MARKET_DATA_PROVIDER.md",
    "scripts/daily_start.py",
    "scripts/dhan_data_once.py",
    "scripts/dhan_ltp_once.py",
    "scripts/live_console.py",
    "scripts/market_open_supervisor.py",
    "scripts/market_open_validation.py",
    "scripts/morning_proof.py",
    "scripts/paper_watch.py",
    "scripts/tomorrow_readiness.py",
    "scripts/zerodha_preflight.py",
    "tests/test_auto_healer.py",
    "tests/test_dhan_rate_limit_resilience.py",
    "tests/test_live_console.py",
    "tests/test_market_open_validation.py",
    "tests/test_neutralize_stale_auto_approval.py",
    "tests/test_nse68_daily_start.py",
    "tests/test_state_root_isolation.py",
    "tests/test_tomorrow_readiness.py",
    "tests/test_zerodha_preflight.py",
    "tests/test_phase4_batch_a_source_safety.py",
    "tests/test_phase4_batch_b_source_safety.py",
    "tests/test_phase4_batch_c_source_safety.py",
    "tests/test_phase4_batch_d_source_safety.py",
})

FINAL_ARCHITECTURE_CLOSEOUT_ALLOWED_CHANGES = frozenset({
    "app/dhan_market_data.py",
    "app/paper_architecture/phase6_provider_readiness.py",
    "app/paper_architecture/validation_queue.py",
    "app/paper_broker.py",
    "app/position_manager.py",
    "app/runtime_schema.py",
    "docs/FINAL_AUTONOMOUS_COMPLETION_PROGRAM.md",
    "docs/PROJECT_MASTER_HANDOFF.md",
    "docs/STABILIZATION_PROGRESS_LOG.md",
    "scripts/dhan_ltp_once.py",
    "scripts/install_cli_wrappers.sh",
    "scripts/market_open_validation.py",
    "scripts/paper_session_loop.py",
    "tests/test_atomic_paper_transaction.py",
    "tests/test_dhan_rate_limit_resilience.py",
    "tests/test_canonical_execution_store.py",
    "tests/test_eod_price_safety.py",
    "tests/test_market_event_authority_closure.py",
    "tests/test_market_open_validation.py",
    "tests/test_paper_architecture.py",
    "tests/test_paper_session_loop_nse69.py",
    "tests/test_phase4_batch_b_source_safety.py",
    "tests/test_phase4_batch_c_source_safety.py",
    "tests/test_phase4_batch_d_source_safety.py",
    "tests/test_runtime_schema_validation.py",
    "tests/test_state_root_isolation.py",
})

MODULE_PATHS = [
    "app.phase4.final_governance_intelligence",
    "app.phase4.execution_operations_audit_intelligence",
    "app.phase4.dhan_data_map_intelligence",
]


def _operator_report_phase5b_import_is_narrow() -> bool:
    mod = importlib.import_module("app.operator_report")
    source = inspect.getsource(mod)
    import_lines = [
        line.strip()
        for line in source.splitlines()
        if "app.phase5" in line
    ]
    if import_lines != [PHASE5B_OPERATOR_REPORT_IMPORT]:
        return False
    return not any(term in source for term in OPERATOR_REPORT_FORBIDDEN_IMPORTS)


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

def _existing_change_allowed(path: str) -> bool:
    if path in CHECKPOINT_A_ALLOWED_CHANGES:
        return True
    if path in PHASE5B_ALLOWED_TEST_CHANGES:
        return True
    if path in TEST002_CONTAINMENT_CORE_CHANGES:
        return True
    if path in TEST003_LIFECYCLE_DETERMINISM_CHANGES:
        return True
    if _test002_subprocess_marker_change_is_narrow(path):
        return True
    if path == "app/reporting.py" and _reporting_phase5c_passthrough_is_narrow():
        return True
    if path == "app/operator_report.py" and _operator_report_phase5b_import_is_narrow():
        return True
    return path in (
        MAINTENANCE_CLEANUP_ALLOWED_CHANGES
        | FINAL30_LTP_REFRESH_ALLOWED_CHANGES
        | ZERODHA_CANDLE_READINESS_ALLOWED_CHANGES
        | PROVIDER_INTELLIGENCE_RECOVERY_ALLOWED_CHANGES
        | ZERODHA_DAILY_AUTH_ASSISTANT_ALLOWED_CHANGES
        | BOUNDED_STATUS_SUMMARY_ALLOWED_CHANGES
        | P0_STALE_DATA_FRESHNESS_ALLOWED_CHANGES
        | LIVE_CONSOLE_DAILY_AUTOPILOT_ALLOWED_CHANGES
        | PRESESSION_DHAN_READONLY_DIAGNOSTIC_ALLOWED_CHANGES
        | PROVIDER_TELEMETRY_CANONICAL_FENCE_ALLOWED_CHANGES
        | FINAL_OFFLINE_MARKET_REPLAY_ALLOWED_CHANGES
        | FINAL_V4_READINESS_COMMAND_ALLOWED_CHANGES
        | CANONICAL_FINAL30_TRUTH_ALLOWED_CHANGES
        | CANONICAL_PAPER_RUNTIME_LIFECYCLE_ALLOWED_CHANGES
        | STALE_AUTO_APPROVAL_NEUTRALIZER_ALLOWED_CHANGES
        | ROUTER_SELECTED_EXIT_QUOTE_ALLOWED_CHANGES
        | SECURED_API_CONTROL_PLANE_ALLOWED_CHANGES
        | BOUNDED_HISTORY_RELEASE_ALLOWED_CHANGES
        | BACKUP_AUTHORITY_RECOVERY_ALLOWED_CHANGES
        | CANONICAL_SQLITE_ACTIVATION_ALLOWED_CHANGES
        | DAILY_ACCOUNTING_AUTHORITY_ALLOWED_CHANGES
        | EXEC_006_CANONICAL_CLOSE_ALLOWED_CHANGES
        | GENERATION_LIFECYCLE_ENTRY_ALLOWED_CHANGES
        | MARKET_EVENT_PROVIDER_SAFETY_ALLOWED_CHANGES
        | FINAL_ARCHITECTURE_CLOSEOUT_ALLOWED_CHANGES
        | MARKET_DATA_PLANE_EXISTING_ALLOWED_CHANGES
    )

MODULE_PASSIVE_PHRASES = {
    "app.phase4.final_governance_intelligence": [
        "advisory_only", "execution_action", "governance_action",
        "mutation_allowed", "no execution action", "no governance mutation",
        "final_governance", "review",
    ],
    "app.phase4.execution_operations_audit_intelligence": [
        "advisory_only", "execution_action", "governance_action",
        "mutation_allowed", "no execution action", "no governance mutation",
        "execution_operations_audit", "review",
    ],
    "app.phase4.dhan_data_map_intelligence": [
        "advisory_only", "execution_action", "governance_action",
        "mutation_allowed", "no execution action", "no governance mutation",
        "dhan_data_map", "data_contract", "review",
    ],
}


def test_new_modules_import_cleanly():
    for mod_path in MODULE_PATHS:
        mod = importlib.import_module(mod_path)
        assert mod is not None
        assert hasattr(mod, "SECTION_NAME")
        assert hasattr(mod, "ADVISORY_ONLY")
        assert mod.ADVISORY_ONLY is True


def test_fresh_import_does_not_call_dotenv():
    for mod_path in MODULE_PATHS:
        mod = importlib.import_module(mod_path)
        source = inspect.getsource(mod)
        assert "load_dotenv" not in source
        assert "dotenv" not in source


def test_fresh_import_does_not_import_forbidden_modules():
    for mod_path in MODULE_PATHS:
        mod = importlib.import_module(mod_path)
        source = inspect.getsource(mod)
        for forbidden in FORBIDDEN_IMPORTS:
            imp_statement = f"import {forbidden}"
            from_statement = f"from {forbidden}"
            assert imp_statement not in source, (
                f"{mod_path} imports forbidden {forbidden}"
            )
            assert from_statement not in source, (
                f"{mod_path} imports forbidden {forbidden}"
            )


def test_source_has_no_read_json_write_json_open_env():
    for mod_path in MODULE_PATHS:
        mod = importlib.import_module(mod_path)
        source = inspect.getsource(mod)
        for term in FORBIDDEN_TERMS:
            if term == ".env":
                assert ".env" not in source
                continue
            if term == "open(":
                assert term not in source
                continue
            assert term not in source


def test_source_has_no_runtime_script_imports():
    for mod_path in MODULE_PATHS:
        mod = importlib.import_module(mod_path)
        source = inspect.getsource(mod)
        assert "scripts." not in source
        assert "scripts/" not in source


def test_allowed_imports_only():
    allowed_stdlib = frozenset({
        "copy",
        "typing",
    })
    for mod_path in MODULE_PATHS:
        mod = importlib.import_module(mod_path)
        source_lines = inspect.getsource(mod).split("\n")
        for line in source_lines:
            stripped = line.strip()
            if stripped.startswith("import ") or stripped.startswith("from "):
                if stripped.startswith("import "):
                    parts = stripped.split()
                    if len(parts) >= 2:
                        mod_name = parts[1].split(".")[0]
                    else:
                        continue
                else:
                    parts = stripped.split()
                    if len(parts) >= 2:
                        mod_name = parts[1].split(".")[0]
                    else:
                        continue
                if mod_name not in allowed_stdlib:
                    assert mod_name in allowed_stdlib, (
                        f"{mod_path}: unexpected import: {stripped}"
                    )


def test_no_existing_production_files_modified():
    result = subprocess.run(
        ["git", "diff", "--name-only"],
        capture_output=True, text=True, cwd="/root/nse-trading-engine",
    )
    changed_files = result.stdout.strip().split("\n") if result.stdout.strip() else []
    new_module_files = {
        "app/phase4/final_governance_intelligence.py",
        "app/phase4/execution_operations_audit_intelligence.py",
        "app/phase4/dhan_data_map_intelligence.py",
    }
    new_test_files = {
        "tests/test_phase4_final_governance_intelligence.py",
        "tests/test_phase4_execution_operations_audit_intelligence.py",
        "tests/test_phase4_dhan_data_map_intelligence.py",
        "tests/test_phase4_batch_d_source_safety.py",
    }
    existing_change = False
    for f in changed_files:
        if f.startswith("data/"):
            continue
        if _existing_change_allowed(f):
            continue
        if f in new_module_files or f in new_test_files:
            continue
        existing_change = True
    assert not existing_change, (
        f"Protected files modified: {changed_files}"
    )


def test_exec006_allowed_change_set_is_exact_and_narrow():
    assert EXEC_006_CANONICAL_CLOSE_ALLOWED_CHANGES == {
        "app/canonical_execution_store.py",
        "app/position_manager.py",
        "scripts/benchmark_canonical_runtime.py",
        "tests/test_benchmark_canonical_runtime.py",
        "tests/test_canonical_execution_store.py",
        "tests/test_phase4_batch_c_source_safety.py",
        "tests/test_phase4_batch_d_source_safety.py",
    }
    assert "tests/test_canonical_close_semantics_exec006.py" not in EXEC_006_CANONICAL_CLOSE_ALLOWED_CHANGES
    assert not any(
        path.endswith("/**") or path in {"app/**", "scripts/**", "tests/**"} or path.startswith("data/")
        for path in EXEC_006_CANONICAL_CLOSE_ALLOWED_CHANGES
    )


@pytest.mark.parametrize(
    "path",
    sorted(EXEC_006_CANONICAL_CLOSE_ALLOWED_CHANGES),
)
def test_exec006_exact_intended_existing_file_set_is_allowed(path: str):
    assert _existing_change_allowed(path)


@pytest.mark.parametrize(
    "path",
    [
        "app/unexpected_exec006_file.py",
        "scripts/unexpected_exec006_script.py",
        "tests/test_unexpected_exec006_existing.py",
        "data/orders.json",
        "app/**",
        "scripts/**",
        "tests/**",
    ],
)
def test_exec006_extra_or_wildcard_source_allowances_are_rejected(path: str):
    assert not _existing_change_allowed(path)


def test_scripts_directory_no_diff():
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
        "scripts/market_open_canary.py",
        "scripts/market_open_validation.py",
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
        "scripts/paper_eod_squareoff.py",
        "scripts/paper_session_loop.py",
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


def test_data_and_env_clean():
    result = subprocess.run(
        ["git", "diff", "--cached", "--name-only", "--", "data/"],
        capture_output=True, text=True, cwd="/root/nse-trading-engine",
    )
    assert result.stdout.strip() == "", "data/ directory has staged files"
    result2 = subprocess.run(
        ["git", "diff", "--cached", "--name-only", "--", ".env", ".env.*"],
        capture_output=True, text=True, cwd="/root/nse-trading-engine",
    )
    assert result2.stdout.strip() == "", ".env or .env.* has staged files"


def test_sanitizer_phrase_literals_not_falsely_detected():
    for mod_path in MODULE_PATHS:
        mod = importlib.import_module(mod_path)
        source = inspect.getsource(mod)
        lower_source = source.lower()
        expected_phrases = MODULE_PASSIVE_PHRASES.get(mod_path, [])
        for phrase in expected_phrases:
            assert phrase.lower() in lower_source, (
                f"{mod_path} missing expected passive label reference: {phrase}"
            )


def test_passive_labels_not_over_banned_by_tests():
    for phrases in MODULE_PASSIVE_PHRASES.values():
        for phrase in phrases:
            assert phrase, "empty phrase in PASSIVE_PHRASES"


def test_each_module_has_required_globals():
    for mod_path in MODULE_PATHS:
        mod = importlib.import_module(mod_path)
        assert hasattr(mod, "SECTION_NAME")
        assert hasattr(mod, "ADVISORY_ONLY")
        assert mod.ADVISORY_ONLY is True
        assert hasattr(mod, "_ACTIONABLE_TERMS")
        assert hasattr(mod, "_LEARNING_ACTIONABLE_TERMS")
        assert hasattr(mod, "_GOVERNANCE_ACTIONABLE_TERMS")
        assert hasattr(mod, "_PROVIDER_ACTIONABLE_TERMS")
        assert hasattr(mod, "safe_dict")
        assert hasattr(mod, "safe_list")
        assert hasattr(mod, "safe_str")


def test_each_module_has_public_build_function():
    import app.phase4.final_governance_intelligence as fgi
    import app.phase4.execution_operations_audit_intelligence as eoai
    import app.phase4.dhan_data_map_intelligence as ddmi

    assert hasattr(fgi, "build_final_governance_intelligence")
    assert hasattr(fgi, "summarize_final_governance_intelligence")
    assert hasattr(eoai, "build_execution_operations_audit_intelligence")
    assert hasattr(eoai, "summarize_execution_operations_audit_intelligence")
    assert hasattr(ddmi, "build_dhan_data_map_intelligence")
    assert hasattr(ddmi, "summarize_dhan_data_map_intelligence")


def test_each_module_exposes_advisory_only_true():
    for mod_path in MODULE_PATHS:
        mod = importlib.import_module(mod_path)
        assert mod.ADVISORY_ONLY is True


def test_no_future_annotations_in_source():
    for mod_path in MODULE_PATHS:
        mod = importlib.import_module(mod_path)
        source = inspect.getsource(mod)
        assert "from __future__ import annotations" not in source


def test_no_runtime_schema_or_runtime_contradictions_reference():
    for mod_path in MODULE_PATHS:
        mod = importlib.import_module(mod_path)
        source = inspect.getsource(mod)
        assert "runtime_schema" not in source
        assert "runtime_contradictions" not in source
        lines = source.split("\n")
        for line in lines:
            stripped = line.strip()
            if stripped.startswith("#") or stripped.startswith('"""') or stripped.startswith("'''"):
                continue
            if "execution_quality" in stripped and "execution_quality: dict | None = None" not in stripped:
                if mod_path != "app.phase4.execution_operations_audit_intelligence":
                    pass
            if mod_path != "app.phase4.execution_operations_audit_intelligence":
                assert "execution_quality" not in stripped, (
                    f"{mod_path} contains execution_quality reference: {stripped}"
                )


def test_dhan_only_passive_label_not_falsely_treated_as_forbidden():
    mod_path = "app.phase4.dhan_data_map_intelligence"
    mod = importlib.import_module(mod_path)
    source = inspect.getsource(mod)
    assert "Dhan-only" in source or "DHAN" in source
