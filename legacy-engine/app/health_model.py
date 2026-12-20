from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class HealthClassification(str, Enum):
    GREEN_READY = "GREEN_READY"
    YELLOW_SELF_HEALING = "YELLOW_SELF_HEALING"
    ORANGE_WAIT_RETRY = "ORANGE_WAIT_RETRY"
    RED_ESCALATE = "RED_ESCALATE"
    BLACK_HALT = "BLACK_HALT"


class DayState(str, Enum):
    BOOTSTRAP = "BOOTSTRAP"
    PREMARKET_ARMED = "PREMARKET_ARMED"
    WAIT_FOR_MARKET_OPEN = "WAIT_FOR_MARKET_OPEN"
    MARKET_OPEN_DETECTED = "MARKET_OPEN_DETECTED"
    PROVIDER_WARMUP = "PROVIDER_WARMUP"
    PROVIDER_FRESH_ENOUGH = "PROVIDER_FRESH_ENOUGH"
    ADAPTIVE_UNIVERSE_DISCOVERY_RUNNING = "ADAPTIVE_UNIVERSE_DISCOVERY_RUNNING"
    ADAPTIVE_UNIVERSE_DISCOVERY_COMPLETE = "ADAPTIVE_UNIVERSE_DISCOVERY_COMPLETE"
    FULL_UNIVERSE_DISCOVERY_RUNNING = "FULL_UNIVERSE_DISCOVERY_RUNNING"
    FULL_UNIVERSE_DISCOVERY_COMPLETE = "FULL_UNIVERSE_DISCOVERY_COMPLETE"
    FINAL30_LOCKED = "FINAL30_LOCKED"
    PAPER_SESSION_STARTING = "PAPER_SESSION_STARTING"
    PAPER_SESSION_RUNNING = "PAPER_SESSION_RUNNING"
    FAST_MONITOR_RUNNING = "FAST_MONITOR_RUNNING"
    PAPER_ORDER_READY = "PAPER_ORDER_READY"
    PAPER_POSITION_MONITORING = "PAPER_POSITION_MONITORING"
    EOD_NO_NEW_ENTRIES = "EOD_NO_NEW_ENTRIES"
    EOD_FORCE_SQUAREOFF = "EOD_FORCE_SQUAREOFF"
    SESSION_CLOSED_CLEAN = "SESSION_CLOSED_CLEAN"
    NEXT_SESSION_READY = "NEXT_SESSION_READY"


PROVIDER_READY = "PROVIDER_FRESH_ENOUGH"
PROVIDER_WAIT_STATES = {
    "PROVIDER_NOT_READY",
    "PROVIDER_WARMING_UP",
    "PROVIDER_CACHE_ONLY",
    "PROVIDER_STALE_CACHE_ONLY",
    "PROVIDER_PARTIAL_FRESH",
    "PROVIDER_RATE_LIMITED",
}
PROVIDER_ESCALATE_STATES = {"PROVIDER_AUTH_FAILED", "PROVIDER_FAILED"}


@dataclass(frozen=True)
class PlaybookResult:
    name: str
    status: str
    action: str
    reason: str | None = None
    next_retry_time: str | None = None
    next_safe_command: str = "nse-auto-healer --status"
    manual_action_required: bool = False
    details: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "status": self.status,
            "action": self.action,
            "reason": self.reason,
            "next_retry_time": self.next_retry_time,
            "next_safe_command": self.next_safe_command,
            "manual_action_required": self.manual_action_required,
            "details": self.details,
        }
