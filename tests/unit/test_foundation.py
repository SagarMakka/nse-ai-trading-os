import asyncio
import sqlite3

import pytest

from nse_v2.adapters.fake import FakeProvider
from nse_v2.config import Config
from nse_v2.db import Database, TABLES
from nse_v2.supervisor import Supervisor
from nse_v2.types import FoundationError, Lifecycle, TemporaryProviderError


def test_fake_contract_is_deterministic_and_can_recover():
    async def scenario():
        adapter = FakeProvider(0.001)
        await adapter.connect()
        await adapter.subscribe(("B", "A", "A"))
        assert await adapter.next_event() == {"sequence": 1, "symbol": "A", "price_minor": 10001}
        await adapter.disconnect()
        with pytest.raises(TemporaryProviderError):
            await adapter.next_event()
        adapter.force_failure()
        with pytest.raises(TemporaryProviderError):
            await adapter.reconnect()
        adapter.force_recovery()
        await adapter.reconnect()
        await adapter.subscribe(("A",))
        assert (await adapter.next_event())["sequence"] == 2
    asyncio.run(scenario())


def test_lifecycle_rejects_invalid_transition(tmp_path):
    supervisor = Supervisor(Config(tmp_path))
    try:
        with pytest.raises(FoundationError, match="INVALID_LIFECYCLE"):
            supervisor.transition(Lifecycle.RUNNING)
        supervisor.transition(Lifecycle.RECOVERING)
        supervisor.transition(Lifecycle.WAITING)
        supervisor.transition(Lifecycle.RUNNING)
        supervisor.transition(Lifecycle.DEGRADED)
        supervisor.transition(Lifecycle.WAITING)
        supervisor.transition(Lifecycle.CLOSING)
        supervisor.transition(Lifecycle.STOPPED)
    finally:
        for handler in supervisor.logger.handlers:
            handler.close()


def test_four_tables_wal_foreign_keys_and_explicit_rollback(tmp_path):
    database = Database(Config(tmp_path))
    try:
        connection = database.connection
        assert {r[0] for r in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")} == TABLES
        assert connection.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        assert connection.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        with pytest.raises(RuntimeError):
            with database.transaction():
                connection.execute("UPDATE controls SET desired_running=1")
                raise RuntimeError("crash before commit")
        assert connection.execute("SELECT desired_running FROM controls").fetchone()[0] == 0
        with pytest.raises(sqlite3.IntegrityError):
            with database.transaction():
                connection.execute("INSERT INTO events VALUES(1,99,'now','TEST','bad reference')")
    finally:
        database.close()


def test_canonical_database_has_no_artificial_page_cap(tmp_path):
    database = Database(Config(tmp_path, db_max_pages=64))
    try:
        assert database.connection.execute("PRAGMA max_page_count").fetchone()[0] > 64
    finally:
        database.close()


@pytest.mark.parametrize("settings", [
    {"retry_limit": 0}, {"retry_base": 0}, {"event_interval": float("nan")},
    {"event_retention": 0}, {"session_retention": 0}, {"log_bytes": 0},
    {"connect_delay": float("inf")}, {"db_max_pages": 0},
])
def test_invalid_configuration_fails_before_start(tmp_path, settings):
    with pytest.raises(FoundationError):
        Config(tmp_path, **settings)


def test_legacy_state_directory_is_rejected():
    with pytest.raises(FoundationError, match="LEGACY"):
        Config(__import__("pathlib").Path("/root/nse-trading-engine/data"))
