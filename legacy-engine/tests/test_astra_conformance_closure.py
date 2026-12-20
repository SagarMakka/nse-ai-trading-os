from __future__ import annotations

import fcntl
import json
import sqlite3
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest


def _identity(revision: int = 4) -> dict[str, object]:
    return {
        "authority": "CANONICAL_SQLITE",
        "generation": "generation-1",
        "manifest_id": "manifest-1",
        "revision": revision,
    }


def test_readiness_storage_reads_are_passive_and_do_not_repair(monkeypatch, tmp_path):
    from app import storage

    monkeypatch.setattr(storage, "DATA", tmp_path)
    missing_name = "readiness_missing.json"
    corrupt_name = "readiness_corrupt.json"
    corrupt = tmp_path / corrupt_name
    corrupt.write_text("{bad json", encoding="utf-8")
    backup = tmp_path / "backups" / f"{corrupt_name}.bak"
    backup.parent.mkdir()
    backup.write_text('{"old": true}', encoding="utf-8")
    before = {p.relative_to(tmp_path): p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}

    with storage.read_only_state_context():
        assert storage.read_json(missing_name, {"missing": True}) == {"missing": True}
        assert storage.read_json(corrupt_name, {"corrupt": True}) == {"corrupt": True}
        assert storage.read_json(corrupt_name, {}) == {}

    after = {p.relative_to(tmp_path): p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}
    assert before == after
    assert not (tmp_path / missing_name).exists()
    assert not (tmp_path / ".locks" / f"{missing_name}.lock").exists()


def test_readiness_storage_lock_wait_is_bounded(monkeypatch, tmp_path):
    from app import storage

    monkeypatch.setattr(storage, "DATA", tmp_path)
    name = "locked_evidence.json"
    (tmp_path / name).write_text('{"ok": true}', encoding="utf-8")
    lock_path = tmp_path / ".locks" / f"{name}.lock"
    lock_path.parent.mkdir()
    with lock_path.open("w") as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        started = time.monotonic()
        with storage.read_only_state_context():
            with pytest.raises(storage.StateReadLockTimeout, match="STATE_READ_LOCK_TIMEOUT"):
                storage.read_json(name, {})
        elapsed = time.monotonic() - started
        fcntl.flock(lock.fileno(), fcntl.LOCK_UN)
    assert elapsed < 0.5


def test_daily_readiness_reports_bounded_evidence_lock_timeout(monkeypatch, tmp_path):
    import scripts.paper_architecture_cli as cli
    from app import storage

    state_root = tmp_path / "state"
    state_root.mkdir()
    monkeypatch.setattr(storage, "DATA", state_root)
    campaign = tmp_path / "campaign"
    monkeypatch.setattr(cli, "CAMPAIGN_ROOT", campaign)
    name = "locked_evidence.json"
    (state_root / name).write_text('{"ok": true}', encoding="utf-8")
    lock_path = state_root / ".locks" / f"{name}.lock"
    lock_path.parent.mkdir()

    with lock_path.open("w") as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        started = time.monotonic()
        monkeypatch.setattr(
            cli,
            "_daily_readiness_read",
            lambda _args: storage.read_json(name, {}),
        )
        report = cli.daily_readiness(SimpleNamespace(date="2026-09-25", execute=True))
        elapsed = time.monotonic() - started
        fcntl.flock(lock.fileno(), fcntl.LOCK_UN)

    assert elapsed < 0.5
    assert report["status"] == "BLOCKED"
    assert report["primary_blocker"] == "EVIDENCE_LOCK_TIMEOUT"
    assert report["runtime_started"] is False
    assert (campaign / "daily-readiness" / "2026-09-25" / "summary.json").is_file()


def test_readiness_storage_healthy_read_still_works(monkeypatch, tmp_path):
    from app import storage

    monkeypatch.setattr(storage, "DATA", tmp_path)
    (tmp_path / "healthy.json").write_text('{"ready": true}', encoding="utf-8")
    with storage.read_only_state_context():
        assert storage.read_json("healthy.json", {}) == {"ready": True}


def test_readiness_storage_rejects_oversized_domain_json_without_repair(monkeypatch, tmp_path):
    from app import storage

    monkeypatch.setattr(storage, "DATA", tmp_path)
    monkeypatch.setattr(storage, "READ_ONLY_JSON_MAX_BYTES", 16)
    path = tmp_path / "oversized.json"
    path.write_text('{"value":"' + ("x" * 32) + '"}', encoding="utf-8")
    before = path.read_bytes()
    with storage.read_only_state_context():
        assert storage.read_json(path.name, {"unavailable": True}) == {"unavailable": True}
    assert path.read_bytes() == before


def test_full_daily_readiness_path_uses_no_repair_or_provider_work(monkeypatch, tmp_path):
    import scripts.paper_architecture_cli as cli
    from app import storage
    import app.canonical_execution_store as execution_store
    import app.strategy_candle_data as strategy_candles
    import app.config as config

    state_root = tmp_path / "state"
    state_root.mkdir()
    campaign = tmp_path / "campaign"
    monkeypatch.setattr(storage, "DATA", state_root)
    monkeypatch.setattr(cli, "CAMPAIGN_ROOT", campaign)
    monkeypatch.setattr(cli, "SOURCE_FREEZE", campaign / "source-freeze.json")
    monkeypatch.setattr(cli, "validate_source_freeze", lambda _payload: {"ok": True, "blockers": []})
    monkeypatch.setattr(cli, "validate_market_date", lambda _date: {"ok": True, "blockers": []})
    monkeypatch.setattr(cli, "start_window", lambda _date: {"within_safe_start_window": True})
    monkeypatch.setattr(cli, "auth_status", lambda _date: {"prepared": True, "blockers": []})
    monkeypatch.setattr(cli, "runtime_source_digest", lambda: "test-digest")
    monkeypatch.setattr(execution_store, "execution_dependency_identity", lambda: None)
    monkeypatch.setattr(strategy_candles, "load_strategy_candle_cache", lambda *_a, **_k: {})
    monkeypatch.setattr(config, "load_config", lambda: SimpleNamespace(candle_interval="5minute"))
    monkeypatch.setattr(cli.subprocess, "run", lambda *_a, **_k: pytest.fail("subprocess reached readiness"))

    out = cli.daily_readiness(SimpleNamespace(date="2026-09-25", execute=True))
    assert out["status"] == "BLOCKED"
    assert out["runtime_started"] is False
    assert out["reconciliation_ready"] is False
    assert (campaign / "daily-readiness" / "2026-09-25" / "summary.json").is_file()
    assert list(state_root.iterdir()) == []


def _worker_snapshot(*, generation=7, status="CONNECTED", subscribed=4, reader=True):
    symbols = ["INFY", "TCS", "RELIANCE", "HDFCBANK"]
    return {
        "active": True,
        "owner_pid": 1234,
        "worker_authority_generation": generation,
        "active_subscription_symbol_count": 4,
        "active_subscription_symbols": symbols,
        "ingestion_queue": {
            "state": "MARKET_DATA_INGESTION_QUEUE_HEALTHY",
            "writer_thread_alive": True,
            "writer_queue_depth": 0,
            "writer_queue_high_watermark": 0,
            "queue_overflow_count": 0,
            "writer_error_count": 0,
            "blocker": None,
        },
        "providers": {
            "DHAN": {
            "status": status,
            "reader_running": reader,
            "subscribed": symbols[:subscribed],
            },
            "ZERODHA": {
                "status": "CONNECTED",
                "reader_running": True,
                "subscribed_count": 4,
                "subscribed_symbols": symbols,
            },
        },
    }


def _apply_worker_evidence(status, lease):
    from app.canonical_market_data_plane import (
        CanonicalMarketDataPlane,
        MarketDataPlanePolicy,
        _consume_current_worker_evidence,
    )

    policy = MarketDataPlanePolicy.from_config(None)
    plane = CanonicalMarketDataPlane(policy=policy)
    matches = _consume_current_worker_evidence(
        plane,
        status,
        lease,
        target_date="2026-09-25",
    )
    return plane, matches


def _active_lease(generation=7):
    return {
        "status": "ACTIVE",
        "generation": generation,
        "pid": 1234,
        "trading_date": "2026-09-25",
    }


def test_current_worker_queue_and_provider_evidence_is_consumed():
    status = _worker_snapshot()
    plane, matches = _apply_worker_evidence(status, _active_lease())
    assert matches is True
    assert plane.required_worker_generation == 7
    assert plane._worker_queue_healthy(plane.ingestion_queue_status) is True
    assert plane.live_provider_connected["DHAN"] is True
    assert plane.live_provider_connected["ZERODHA"] is True


@pytest.mark.parametrize(
    "queue_patch",
    [
        {"state": "OVERFLOW", "queue_overflow_count": 1},
        {"writer_thread_alive": False},
        {"writer_error_count": 1},
        {"writer_queue_depth": 0, "oldest_queued_event_age_seconds": 21},
    ],
)
def test_fresh_retained_events_cannot_hide_queue_or_writer_failure(queue_patch):
    status = _worker_snapshot()
    status["ingestion_queue"].update(queue_patch)
    plane, matches = _apply_worker_evidence(status, _active_lease())
    assert matches is True
    assert plane._worker_queue_healthy(plane.ingestion_queue_status) is False


@pytest.mark.parametrize(
    "provider_patch",
    [
        {"status": "DISCONNECTED"},
        {"subscribed": ["INFY", "TCS"]},
        {"reader_running": False},
        {"last_error": "ConnectionResetError"},
    ],
)
def test_retained_events_cannot_hide_transport_or_subscription_loss(provider_patch):
    status = _worker_snapshot()
    status["providers"]["DHAN"].update(provider_patch)
    plane, matches = _apply_worker_evidence(status, _active_lease())
    assert matches is True
    assert plane.live_provider_connected["DHAN"] is False
    assert plane.live_provider_connected["ZERODHA"] is True


def test_current_provider_reader_failure_blocks_even_with_fresh_subscription():
    status = _worker_snapshot()
    status["providers"]["DHAN"]["reader_error_count"] = 1
    plane, matches = _apply_worker_evidence(status, _active_lease())
    assert matches is True
    assert plane.live_provider_connected["DHAN"] is False


def test_same_subscription_count_with_wrong_symbols_is_not_ready():
    status = _worker_snapshot()
    status["providers"]["DHAN"]["subscribed"] = ["INFY", "TCS", "RELIANCE", "WRONG"]
    plane, matches = _apply_worker_evidence(status, _active_lease())
    assert matches is True
    assert plane.live_provider_connected["DHAN"] is False


def test_old_worker_generation_cannot_override_current_lease():
    plane, matches = _apply_worker_evidence(_worker_snapshot(generation=6), _active_lease(7))
    assert matches is False
    assert plane.required_worker_generation is None
    assert plane._worker_queue_healthy(plane.ingestion_queue_status) is False
    assert plane.live_provider_connected == {"DHAN": False, "ZERODHA": False}


def test_store_latest_provider_event_is_filtered_by_worker_generation(tmp_path):
    from app.canonical_market_data_plane import CanonicalMarketDataStore, NormalizedProviderEvent

    store = CanonicalMarketDataStore(tmp_path / "plane.sqlite")
    store.initialize()
    now = datetime(2026, 9, 25, 4, 0, tzinfo=timezone.utc)

    def event(price):
        return NormalizedProviderEvent.from_quote(
            "INFY",
            "DHAN",
            {
                "last_price": price,
                "exchange_timestamp": now.isoformat(),
                "local_receive_timestamp": now.isoformat(),
                "sequence": int(price),
            },
        )

    store.append_raw_events([event(100)], worker_generation=6)
    store.append_raw_events([event(101)], worker_generation=7)
    latest = store.latest_provider_events(["INFY"], worker_generation=7)
    assert latest["DHAN"]["INFY"].last_price == 101
    assert "INFY" not in store.latest_provider_events(["INFY"], worker_generation=8)["DHAN"]


def test_reconstructed_readiness_consumes_current_worker_queue_evidence(monkeypatch, tmp_path):
    import app.canonical_market_data_plane as plane_module
    from app.canonical_market_data_plane import CanonicalMarketDataStore, NormalizedProviderEvent
    from app.candle_evidence import IST

    store = CanonicalMarketDataStore(tmp_path / "plane.sqlite")
    store.initialize()
    observed = datetime(2026, 9, 25, 9, 40, tzinfo=IST).astimezone(timezone.utc)
    stamp = observed.isoformat()
    with store.connect() as conn:
        conn.execute(
            "INSERT INTO market_data_worker_authority(authority_key,trading_date,generation,lease_revision,status,pid,"
            "process_identity,process_start_time,executable,command_identity,heartbeat_at,expires_at,stop_intent,"
            "stop_reason,start_token,updated_at) VALUES(1,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            ("2026-09-25", 7, 1, "ACTIVE", 1234, "fixture-owner", "fixture-start", "python", "cmd", stamp,
             (observed + timedelta(seconds=30)).isoformat(), 0, None, "fixture-token", stamp),
        )
    for provider, price in (("DHAN", 100), ("ZERODHA", 101)):
        event = NormalizedProviderEvent.from_quote(
            "INFY",
            provider,
            {"last_price": price, "exchange_timestamp": stamp, "local_receive_timestamp": stamp},
        )
        store.append_raw_events([event], worker_generation=7)
        store.append_canonical_event(event, lease_generation=1, worker_generation=7)

    registry = {
        "status": "IDENTITY_REGISTRY_READY",
        "active_subscription_symbols": ["INFY"],
        "requested_symbol_count": 1,
        "identity_mapping_coverage": 1.0,
        "mappings": {"INFY": {"tradable": True, "mapping_validation_status": "VALID"}},
    }
    status = _worker_snapshot()
    status.update(
        active=True,
        market_data_plane_state="MARKET_DATA_READY",
        owner_pid=1234,
        trading_date="2026-09-25",
        heartbeat_fresh=True,
        active_subscription_symbol_count=1,
        active_subscription_symbols=["INFY"],
    )
    status["providers"]["DHAN"]["subscribed"] = ["INFY"]
    status["providers"]["ZERODHA"].update(subscribed_count=1, subscribed_symbols=["INFY"])
    monkeypatch.setattr(plane_module, "CanonicalMarketDataStore", lambda: store)
    monkeypatch.setattr(plane_module, "load_active_plane_status", lambda **_kwargs: status)
    monkeypatch.setattr(plane_module.InstrumentIdentityRegistry, "load_current", lambda **_kwargs: registry)

    healthy = plane_module.canonical_readiness_from_store(["INFY"], final30_symbols=["INFY"], now=observed)
    assert healthy["provider_ingestion_queue_healthy"] is True

    status["ingestion_queue"].update(state="MARKET_DATA_INGESTION_QUEUE_OVERFLOW", queue_overflow_count=1)
    degraded = plane_module.canonical_readiness_from_store(["INFY"], final30_symbols=["INFY"], now=observed)
    assert degraded["provider_ingestion_queue_healthy"] is False
    assert "BLOCKED_MARKET_DATA_INGESTION_QUEUE_OVERFLOW" in degraded["blockers"]


def test_existing_market_data_schema_migrates_worker_generation_additively(tmp_path):
    from app.canonical_market_data_plane import CanonicalMarketDataStore

    path = tmp_path / "legacy-plane.sqlite"
    with sqlite3.connect(path) as conn:
        conn.execute(
            "CREATE TABLE raw_provider_events(id INTEGER PRIMARY KEY,provider TEXT NOT NULL,canonical_symbol TEXT NOT NULL,"
            "exchange_timestamp TEXT NOT NULL,local_receive_timestamp TEXT NOT NULL,last_price REAL NOT NULL,"
            "cumulative_volume INTEGER,feed_session_id TEXT,connection_id TEXT,quality_flags TEXT NOT NULL,payload TEXT NOT NULL)"
        )
        conn.execute(
            "CREATE TABLE canonical_market_events(id INTEGER PRIMARY KEY,canonical_symbol TEXT NOT NULL,provider TEXT NOT NULL,"
            "lease_generation INTEGER NOT NULL,exchange_timestamp TEXT NOT NULL,local_receive_timestamp TEXT NOT NULL,"
            "last_price REAL NOT NULL,cumulative_volume INTEGER,mixed_provider_candle INTEGER NOT NULL DEFAULT 0,payload TEXT NOT NULL)"
        )

    store = CanonicalMarketDataStore(path)
    store.initialize()
    with store.read_connection() as conn:
        raw = {str(row["name"]) for row in conn.execute("PRAGMA table_info(raw_provider_events)")}
        canonical = {str(row["name"]) for row in conn.execute("PRAGMA table_info(canonical_market_events)")}
        raw_plan = conn.execute(
            "EXPLAIN QUERY PLAN SELECT * FROM raw_provider_events WHERE provider=? AND canonical_symbol=? "
            "AND worker_generation=? ORDER BY local_receive_timestamp DESC,id DESC LIMIT 1",
            ("DHAN", "INFY", 7),
        ).fetchall()
    assert "worker_generation" in raw
    assert "worker_generation" in canonical
    assert any("idx_raw_provider_generation_symbol_time" in str(tuple(row)) for row in raw_plan)


def test_missing_optional_queue_telemetry_does_not_invent_failure():
    from app.canonical_market_data_plane import CanonicalMarketDataPlane

    plane = CanonicalMarketDataPlane()
    assert plane._worker_queue_healthy({}) is None
    assert plane._worker_queue_healthy(None) is None


def test_missing_current_worker_queue_evidence_fails_closed_on_reconstruction():
    status = _worker_snapshot()
    status.pop("ingestion_queue")
    plane, matches = _apply_worker_evidence(status, _active_lease())
    assert matches is True
    assert plane._worker_queue_healthy(plane.ingestion_queue_status) is False


def test_strategy_progress_uses_real_canonical_five_minute_bars(monkeypatch, tmp_path):
    import app.strategy_candle_data as candle_data
    from app.canonical_market_data_plane import CanonicalMarketDataStore, CANDLE_COMPLETE
    from app.candle_evidence import IST

    store_path = tmp_path / "canonical_market_data.sqlite"
    store = CanonicalMarketDataStore(store_path)
    store.initialize()
    monkeypatch.setattr(candle_data, "CanonicalMarketDataStore", lambda: CanonicalMarketDataStore(store_path))
    base = datetime(2026, 9, 25, 9, 15, tzinfo=IST)

    def add(table, start, interval):
        stamp = start.astimezone(timezone.utc).isoformat()
        store.upsert_candle(
            table,
            {
                "symbol": "INFY",
                "bucket_start": stamp,
                "open": 100.0,
                "high": 101.0,
                "low": 99.0,
                "close": 100.5,
                "volume": 10,
                "tick_count": 1,
                "provider_provenance": ["DHAN"],
                "completion_state": CANDLE_COMPLETE,
                "data_quality_state": "VALID",
                "component_minutes": [],
                "interval": interval,
            },
        )

    for minute in range(5):
        add("candles_1m", base + timedelta(minutes=minute), "1minute")
    add("candles_5m", base, "5minute")
    at_open = datetime(2026, 9, 25, 9, 15, tzinfo=IST).astimezone(timezone.utc)
    before_any_completed_bar = candle_data.strategy_candle_progress(
        ["INFY"], interval="5minute", minimum_symbols=1, now=at_open
    )
    assert before_any_completed_bar["current_valid_candles"] == 0
    assert before_any_completed_bar["strategy_data_eligible"] is False
    observed = datetime(2026, 9, 25, 9, 21, tzinfo=IST).astimezone(timezone.utc)
    progress = candle_data.strategy_candle_progress(
        ["INFY"], interval="5minute", minimum_symbols=1, now=observed
    )
    assert progress["current_valid_candles"] == 1
    assert progress["required_candles"] == 5
    assert progress["strategy_data_eligible"] is False

    for index in range(1, 5):
        add("candles_5m", base + timedelta(minutes=5 * index), "5minute")
    observed = datetime(2026, 9, 25, 9, 41, tzinfo=IST).astimezone(timezone.utc)
    progress = candle_data.strategy_candle_progress(
        ["INFY"], interval="5minute", minimum_symbols=1, now=observed
    )
    assert progress["current_valid_candles"] == 5
    assert progress["strategy_data_eligible"] is True


def test_execution_dependency_identity_tracks_canonical_revision(tmp_path):
    from app.canonical_execution_store import execution_dependency_identity
    from app.paper_architecture.phase6_provider_readiness import validate_reconciliation_evidence

    root = tmp_path / "state"
    root.mkdir()
    marker = {
        "status": "ACTIVE",
        "generation": "generation-1",
        "manifest_id": "manifest-1",
    }
    (root / "execution_lifecycle_activation.json").write_text(json.dumps(marker), encoding="utf-8")
    database = root / "execution_lifecycle.sqlite"
    with sqlite3.connect(database) as conn:
        conn.execute("CREATE TABLE metadata(key TEXT PRIMARY KEY,value_json TEXT NOT NULL)")
        conn.execute("INSERT INTO metadata VALUES('activation',?)", (json.dumps(marker),))
        conn.execute("INSERT INTO metadata VALUES('canonical_revision',?)", (json.dumps({"value": 4}),))

    identity_x = execution_dependency_identity(root)
    assert identity_x == _identity(4)
    assert execution_dependency_identity(root) == identity_x
    report = {
        "primary_verdict": "READY_CANONICAL_ACTIVE",
        "issue_codes": [],
        "execution_dependency_identity": identity_x,
        "phase6_evidence": {
            "target_session_date": "2026-09-25",
            "runtime_source_digest": "digest",
            "created_at_utc": "2026-09-25T03:00:00Z",
        },
    }
    observed = datetime(2026, 9, 25, 3, 1, tzinfo=timezone.utc)
    assert validate_reconciliation_evidence(
        report,
        target_date="2026-09-25",
        expected_digest="digest",
        current_execution_identity=identity_x,
        now=observed,
    )["ok"] is True

    with sqlite3.connect(database) as conn:
        conn.execute(
            "UPDATE metadata SET value_json=? WHERE key='canonical_revision'",
            (json.dumps({"value": 5}),),
        )
    identity_y = execution_dependency_identity(root)
    assert identity_y == _identity(5)
    result = validate_reconciliation_evidence(
        report,
        target_date="2026-09-25",
        expected_digest="digest",
        current_execution_identity=identity_y,
        now=observed,
    )
    assert result["ok"] is False
    assert "RECONCILIATION_EXECUTION_DEPENDENCY_CHANGED" in result["blockers"]
    report["execution_dependency_identity"] = identity_y
    assert validate_reconciliation_evidence(
        report,
        target_date="2026-09-25",
        expected_digest="digest",
        current_execution_identity=identity_y,
        now=observed,
    )["ok"] is True
    assert validate_reconciliation_evidence(
        report,
        target_date="2026-09-25",
        expected_digest="digest",
        current_execution_identity=None,
        now=observed,
    )["ok"] is False


def test_supervised_start_rechecks_current_execution_identity(monkeypatch, tmp_path):
    import scripts.paper_architecture_cli as cli
    import app.canonical_execution_store as execution_store

    campaign = tmp_path / "campaign"
    readiness_root = campaign / "daily-readiness" / "2026-09-25"
    readiness_root.mkdir(parents=True)
    report_path = readiness_root / "reconciliation-report.json"
    report_path.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(cli, "CAMPAIGN_ROOT", campaign)
    monkeypatch.setattr(cli, "runtime_source_digest", lambda: "digest")
    monkeypatch.setattr(
        cli,
        "validate_live_readiness_evidence",
        lambda *_args, **_kwargs: {"ok": True, "blockers": []},
    )
    current_identity = _identity(5)
    monkeypatch.setattr(execution_store, "execution_dependency_identity", lambda: current_identity)
    seen = {}

    def validate(_payload, **kwargs):
        seen["identity"] = kwargs["current_execution_identity"]
        return {"ok": False, "blockers": ["RECONCILIATION_EXECUTION_DEPENDENCY_CHANGED"]}

    monkeypatch.setattr(cli, "validate_reconciliation_evidence", validate)
    monkeypatch.setattr(
        cli,
        "read_json",
        lambda path, *_args, **_kwargs: (
            {
                "reconciliation_report_path": str(report_path),
                "reconciliation_report_sha256": cli.sha256_file(report_path),
            }
            if Path(path).name == "summary.json"
            else {"execution_dependency_identity": _identity(4)}
        ),
    )
    args = SimpleNamespace(
        command="daily-start",
        date="2026-09-25",
        session_number=1,
        confirm_present_and_monitoring=True,
        confirm_emergency_stop_ready=True,
        execute=False,
    )
    with pytest.raises(cli.ArchitectureError, match="RECONCILIATION_EXECUTION_DEPENDENCY_CHANGED"):
        cli.supervised_start(args)
    assert seen["identity"] == current_identity
