from app.auto_healer_v2.provider_recovery import HealProviderWarmup
from app.auto_healer_v2.recovery_orchestrator import AutoHealerOrchestrator
from app.auto_healer_v2.severity import HealingMode


def test_same_heal_twice_no_duplicate_actions(healer_config_safe):
    telemetry = {"current_blockers": ["PROVIDER_WARMING_UP"], "safety": {"trading_mode": "PAPER", "live_order_enabled": False, "allow_live_trading": False}}
    first = AutoHealerOrchestrator(healer_config_safe).run_heal_cycle(HealingMode.OBSERVE_ONLY, telemetry=telemetry, plan_only=True)
    second = AutoHealerOrchestrator(healer_config_safe).run_heal_cycle(HealingMode.OBSERVE_ONLY, telemetry=telemetry, plan_only=True)
    assert first.actions_planned.count("HEAL_PROVIDER_WARMUP") <= 1
    assert second.actions_planned.count("HEAL_PROVIDER_WARMUP") <= 1


def test_max_retry_triggers_escalation(healer_config_safe, context_factory):
    ctx = context_factory()
    ctx.action_attempt_counts["HEAL_PROVIDER_WARMUP"] = healer_config_safe.max_retry_attempts
    assert HealProviderWarmup(5).escalate(ctx, "max retries exceeded").reason == "max retries exceeded"
