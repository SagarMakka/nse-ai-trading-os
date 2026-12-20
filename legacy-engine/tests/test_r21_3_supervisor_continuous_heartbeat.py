from __future__ import annotations

import os
import time
from argparse import Namespace

import app.runtime_lifecycle_coordinator as lifecycle
import scripts.market_open_supervisor as supervisor


def _args() -> Namespace:
    return Namespace(
        once=False,
        preopen_sleep_seconds=1,
        session_watch_seconds=1,
        retry_sleep_seconds=1,
    )


def test_supervisor_heartbeat_continues_during_blocking_work(monkeypatch):
    heartbeats: list[float] = []
    releases: list[dict] = []

    monkeypatch.setattr(
        lifecycle,
        "SUPERVISOR_LEASE_TTL_SECONDS",
        0.18,
    )

    monkeypatch.setattr(
        lifecycle,
        "claim_supervisor_authority",
        lambda *, pid: {
            "ok": True,
            "status": "SUPERVISOR_AUTHORITY_CLAIMED",
            "lease": {"generation": 77, "pid": pid},
        },
    )

    def heartbeat(*, generation, pid):
        heartbeats.append(time.monotonic())
        return {
            "ok": True,
            "status": "SUPERVISOR_HEARTBEAT_OK",
            "lease": {
                "generation": generation,
                "pid": pid,
            },
        }

    monkeypatch.setattr(
        lifecycle,
        "heartbeat_supervisor_authority",
        heartbeat,
    )

    def release(*, generation, reason, pid):
        releases.append(
            {
                "generation": generation,
                "reason": reason,
                "pid": pid,
            }
        )
        return {
            "ok": True,
            "status": "SUPERVISOR_AUTHORITY_RELEASED",
        }

    monkeypatch.setattr(
        lifecycle,
        "release_supervisor_authority",
        release,
    )

    monkeypatch.setattr(
        supervisor,
        "_emit",
        lambda *a, **k: None,
    )

    def blocking_once(_args):
        # Longer than the simulated lease TTL.
        time.sleep(0.24)
        return {"phase": "SESSION_CLOSED_CLEAN"}

    monkeypatch.setattr(
        supervisor,
        "supervisor_once",
        blocking_once,
    )

    supervisor._SUPERVISOR_GENERATION = None

    rc = supervisor.run_supervisor(_args())

    assert rc == 0

    # One immediate heartbeat plus multiple independent renewals while
    # supervisor_once remained blocked.
    assert len(heartbeats) >= 3

    assert releases
    assert releases[-1]["generation"] == 77
    assert releases[-1]["pid"] == os.getpid()


def test_supervisor_heartbeat_loss_fails_closed(monkeypatch):
    calls = {"heartbeat": 0}
    emitted: list[tuple[str, object]] = []

    monkeypatch.setattr(
        lifecycle,
        "SUPERVISOR_LEASE_TTL_SECONDS",
        0.18,
    )

    monkeypatch.setattr(
        lifecycle,
        "claim_supervisor_authority",
        lambda *, pid: {
            "ok": True,
            "lease": {"generation": 88, "pid": pid},
        },
    )

    def heartbeat(*, generation, pid):
        calls["heartbeat"] += 1

        if calls["heartbeat"] >= 2:
            return {
                "ok": False,
                "status": "SIMULATED_AUTHORITY_LOSS",
            }

        return {
            "ok": True,
            "status": "SUPERVISOR_HEARTBEAT_OK",
        }

    monkeypatch.setattr(
        lifecycle,
        "heartbeat_supervisor_authority",
        heartbeat,
    )

    monkeypatch.setattr(
        lifecycle,
        "release_supervisor_authority",
        lambda **kwargs: {
            "ok": False,
            "status": "SIMULATED_AUTHORITY_LOSS",
        },
    )

    def emit(phase, **kwargs):
        emitted.append((phase, kwargs.get("status")))

    monkeypatch.setattr(supervisor, "_emit", emit)

    def blocking_once(_args):
        time.sleep(0.15)
        return {"phase": "FINAL30_MISSING"}

    monkeypatch.setattr(
        supervisor,
        "supervisor_once",
        blocking_once,
    )

    supervisor._SUPERVISOR_GENERATION = None

    rc = supervisor.run_supervisor(_args())

    assert rc == 1
    assert (
        "SUPERVISOR_AUTHORITY_LOST",
        "SIMULATED_AUTHORITY_LOSS",
    ) in emitted


def test_production_heartbeat_interval_is_safely_inside_ttl():
    interval = supervisor._supervisor_heartbeat_interval_seconds(180)

    assert interval == 30.0
    assert interval < 180
    assert interval <= 180 / 3
