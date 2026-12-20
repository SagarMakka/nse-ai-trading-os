from enum import StrEnum


class Lifecycle(StrEnum):
    BOOTING = "BOOTING"
    RECOVERING = "RECOVERING"
    WAITING = "WAITING"
    RUNNING = "RUNNING"
    DEGRADED = "DEGRADED"
    NEEDS_AUTH = "NEEDS_AUTH"
    CLOSING = "CLOSING"
    STOPPED = "STOPPED"


TRANSITIONS = {
    Lifecycle.BOOTING: {Lifecycle.RECOVERING, Lifecycle.CLOSING},
    Lifecycle.RECOVERING: {Lifecycle.WAITING, Lifecycle.CLOSING},
    Lifecycle.WAITING: {Lifecycle.RUNNING, Lifecycle.DEGRADED, Lifecycle.NEEDS_AUTH, Lifecycle.CLOSING},
    Lifecycle.RUNNING: {Lifecycle.DEGRADED, Lifecycle.CLOSING},
    Lifecycle.DEGRADED: {Lifecycle.WAITING, Lifecycle.CLOSING},
    Lifecycle.NEEDS_AUTH: {Lifecycle.WAITING, Lifecycle.CLOSING},
    Lifecycle.CLOSING: {Lifecycle.STOPPED},
    Lifecycle.STOPPED: set(),
}


class FoundationError(RuntimeError):
    """A clear configuration, storage or ownership failure."""


class TemporaryProviderError(RuntimeError):
    """An ordinary fake-provider disconnection or temporary failure."""
