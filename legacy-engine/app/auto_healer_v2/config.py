from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from app.storage import DATA


def _bool_env(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return str(raw).strip().lower() in {"1", "true", "yes", "on"}


def _int_env(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, default))
    except Exception:
        return default


@dataclass
class HealerConfig:
    auto_heal_mode: str = field(default_factory=lambda: os.environ.get("AUTO_HEAL_MODE", "SAFE_AUTONOMOUS"))
    allow_session_restart: bool = field(default_factory=lambda: _bool_env("AUTO_HEAL_ALLOW_SESSION_RESTART", True))
    allow_provider_validation: bool = field(default_factory=lambda: _bool_env("AUTO_HEAL_ALLOW_PROVIDER_VALIDATION", True))
    allow_final30_recovery: bool = field(default_factory=lambda: _bool_env("AUTO_HEAL_ALLOW_FINAL30_RECOVERY", True))
    allow_state_repair: bool = field(default_factory=lambda: _bool_env("AUTO_HEAL_ALLOW_STATE_REPAIR", True))
    allow_risk_lock_clear: bool = field(default_factory=lambda: _bool_env("AUTO_HEAL_ALLOW_RISK_LOCK_CLEAR", True))
    allow_strategy_cooldown: bool = field(default_factory=lambda: _bool_env("AUTO_HEAL_ALLOW_STRATEGY_COOLDOWN", True))
    allow_dhan_token_update: bool = False
    allow_broker_call: bool = False
    allow_full_universe_scan: bool = field(default_factory=lambda: _bool_env("AUTO_HEAL_ALLOW_FULL_UNIVERSE_SCAN", False))
    require_operator_for_source: bool = field(default_factory=lambda: _bool_env("AUTO_HEAL_REQUIRE_OPERATOR_FOR_SOURCE", True))
    max_action_timeout_seconds: int = field(default_factory=lambda: _int_env("AUTO_HEAL_MAX_ACTION_TIMEOUT_SECONDS", 30))
    max_retry_attempts: int = field(default_factory=lambda: _int_env("AUTO_HEAL_MAX_RETRY_ATTEMPTS", 3))
    api_budget_max_calls: int = field(default_factory=lambda: _int_env("AUTO_HEAL_API_BUDGET_MAX_CALLS", 10))
    corrupted_dir_max_mb: int = field(default_factory=lambda: _int_env("AUTO_HEAL_CORRUPTED_DIR_MAX_MB", 100))
    cooldown_duration_minutes: int = field(default_factory=lambda: _int_env("AUTO_HEAL_COOLDOWN_DURATION_MINUTES", 15))
    reports_root: Path = field(default_factory=lambda: Path("reports") / "auto_healer")
    state_dir: Path = field(default_factory=lambda: DATA)
    operator_mode: str = "normal"
    operator_approval_granted: bool = False
    minimum_fresh_ltp_threshold: int = 1
    minimum_fresh_candle_threshold: int = 1

    @classmethod
    def load(cls) -> "HealerConfig":
        cfg = cls()
        cfg.allow_dhan_token_update = False
        cfg.allow_broker_call = False
        return cfg
