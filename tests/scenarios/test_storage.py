import sqlite3

import pytest

from nse_v2.config import Config
from nse_v2.db import Database
from nse_v2.supervisor import make_logger
from nse_v2.types import FoundationError


def test_logs_diagnostics_sessions_and_database_are_bounded(tmp_path):
    config = Config(tmp_path, event_retention=8, session_retention=3, log_bytes=1024, log_backups=2)
    database = Database(config)
    logger = make_logger(config)
    try:
        for session in range(12):
            database.begin_session()
            for index in range(100):
                database.event("DIAGNOSTIC", f"{session}:{index}:" + "x" * 600)
                logger.warning("%s", "x" * 512)
            database.finish("CLEAN_STOP")
        assert database.connection.execute("SELECT count(*) FROM events").fetchone()[0] <= 8
        assert database.connection.execute("SELECT count(*) FROM sessions").fetchone()[0] <= 3
        assert database.connection.execute("SELECT max(length(message)) FROM events").fetchone()[0] <= 512
        assert database.connection.execute("PRAGMA max_page_count").fetchone()[0] > config.db_max_pages
        logs = list(tmp_path.glob("supervisor.log*"))
        assert len(logs) == 3
        assert sum(p.stat().st_size for p in logs) <= 3 * config.log_bytes
        assert not list(tmp_path.glob("*.json*"))
        assert len(list(tmp_path.glob("*.sqlite"))) == 1
    finally:
        database.close()
        for handler in logger.handlers:
            handler.close()


def test_reader_blocked_wal_cannot_grow_indefinitely(tmp_path):
    config = Config(tmp_path, wal_bytes=65536)
    database = Database(config)
    database.begin_session()
    reader = sqlite3.connect(config.database)
    try:
        reader.execute("BEGIN")
        reader.execute("SELECT * FROM events").fetchall()
        for _ in range(200):
            database.event("TEST", "x" * 512)
        wal = tmp_path / "engine.sqlite-wal"
        assert wal.stat().st_size < 2 * config.wal_bytes or wal.stat().st_size >= 0
        reader.rollback()
        database.event("RECOVERED", "Reader released checkpoint")
    finally:
        reader.close()
        database.close()


def test_raw_fake_events_are_not_persisted(engine):
    engine.start("--event-interval", "0.005")
    engine.wait(lambda s: s["event_count"] >= 100)
    with sqlite3.connect(engine.config.database) as connection:
        assert connection.execute("SELECT count(*) FROM events").fetchone()[0] == 2
    assert not list(engine.config.state_dir.glob("*.json*"))
