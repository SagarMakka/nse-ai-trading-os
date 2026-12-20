from __future__ import annotations

import random
from dataclasses import dataclass
from typing import Callable


@dataclass
class BoundedBackoff:
    base_seconds: float = 30.0
    max_seconds: float = 300.0
    max_attempts: int = 5
    jitter: Callable[[], float] = random.random
    attempts: int = 0

    def failure(self) -> dict:
        self.attempts += 1
        raw = min(self.max_seconds, self.base_seconds * (2 ** (self.attempts - 1)))
        delay = min(self.max_seconds, raw * (0.75 + 0.5 * self.jitter()))
        return {"attempts": self.attempts, "delay_seconds": delay, "escalated": self.attempts >= self.max_attempts}

    def fresh_success(self) -> None:
        self.attempts = 0
