from __future__ import annotations

import json
import stat
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app import storage


class _Response:
    def __init__(self, status_code: int, body: dict):
        self.status_code = status_code
        self._body = body

    def json(self) -> dict:
        return self._body

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP_{self.status_code}")


def _cfg(**overrides) -> SimpleNamespace:
    values = {
        "trading_mode": "PAPER",
        "allow_live_trading": False,
        "dhan_live_order_enabled": False,
        "data_provider": "DHAN",
        "dhan_client_id": "FAKE_CLIENT_ID_VALUE",
        "dhan_access_token": "FAKE.ACCESS.TOKEN",
        "dhan_exchange_segment": "NSE_EQ",
        "symbols": ["RELIANCE", "INFY"],
        "data_warmup_core_symbols": ["RELIANCE", "INFY"],
        "data_warmup_max_symbols_startup": 2,
        "min_core_candle_ready_symbols": 2,
        "min_core_eligible_symbols": 2,
        "candle_interval": "5minute",
        "data_warmup_full_universe_enabled": False,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def _active_canonical_state(monkeypatch, tmp_path) -> bytes:
    monkeypatch.setattr(storage, "DATA", tmp_path)
    storage.ensure()
    import app.instruments as instruments
    import app.universe as universe

    master = tmp_path / "dhan_api_scrip_master.csv"
    master.write_text(
        "SEM_EXM_EXCH_ID,SEM_SEGMENT,SEM_SMST_SECURITY_ID,SEM_TRADING_SYMBOL,"
        "SEM_INSTRUMENT_NAME,SEM_TOT_TRADED_QTY\n"
        "NSE,E,1001,RELIANCE-EQ,EQUITY,5000000\n"
        "NSE,E,1002,INFY-EQ,EQUITY,4000000\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(instruments, "MASTER_PATH", master)
    monkeypatch.setattr(universe, "MASTER_PATH", master)
    storage.write_json(
        storage.CANONICAL_EXECUTION_ACTIVATION_MARKER,
        {"status": "ACTIVE", "generation": "TEST-GENERATION"},
    )
    return (tmp_path / "audit_log.json").read_bytes()


def _mock_current_provider(monkeypatch) -> None:
    import app.dhan_market_data as dhan

    now = datetime.now(timezone.utc)
    event = (now - timedelta(seconds=1)).isoformat()
    monkeypatch.setattr(
        dhan,
        "calendar_status",
        lambda _segment="NSE_EQ": {
            "calendar_status": "MARKET_OPEN",
            "market_session_status": "MARKET_OPEN",
            "market_open": True,
        },
    )
    monkeypatch.setattr(
        dhan.requests,
        "post",
        lambda *args, **kwargs: _Response(
            200,
            {
                "status": "success",
                "data": {
                    "NSE_EQ": {
                        "1001": {"securityId": "1001", "last_price": 1200.0, "last_trade_time": event},
                        "1002": {"securityId": "1002", "last_price": 1500.0, "last_trade_time": event},
                    }
                },
            },
        ),
    )
    candles = {
        symbol: [
            {
                "timestamp": (now - timedelta(minutes=6 + (index * 5))).isoformat(),
                "interval": "5minute",
                "open": 100.0,
                "high": 101.0,
                "low": 99.0,
                "close": 100.5,
                "volume": 1000.0,
            }
            for index in range(5)
        ]
        for symbol in ("RELIANCE", "INFY")
    }
    monkeypatch.setattr(
        dhan,
        "get_dhan_intraday_candles",
        lambda symbols, cfg, **kwargs: {
            "provider_status": "OK",
            "candles": {symbol: candles[symbol] for symbol in symbols},
            "candle_count": len(symbols),
            "missing_symbols": [],
        },
    )


def _read_telemetry_rows(tmp_path) -> list[dict]:
    rows: list[dict] = []
    for name in (
        "provider_operational_telemetry.jsonl.1",
        "provider_operational_telemetry.jsonl",
    ):
        path = tmp_path / name
        if path.exists():
            rows.extend(
                json.loads(line)
                for line in path.read_text(encoding="utf-8").splitlines()
                if line.strip()
            )
    return rows


def test_active_canonical_core_warmup_uses_non_economic_telemetry(
    monkeypatch,
    tmp_path,
) -> None:
    audit_before = _active_canonical_state(monkeypatch, tmp_path)
    import app.dhan_market_data as dhan
    import app.provider_telemetry as telemetry

    dhan.reset_dhan_ltp_runtime_state()
    telemetry.reset_provider_telemetry_runtime_state()
    _mock_current_provider(monkeypatch)

    result = dhan.warmup_market_data(
        ["RELIANCE", "INFY"],
        _cfg(),
        max_symbols=2,
        dry_run=False,
        force=True,
        mode="core_only",
    )

    assert result["status"] == "CORE_DATA_READY"
    assert result["ltp_count"] == 2
    assert result["candle_count"] == 2
    assert result["usable_for_strategy"] is True
    assert storage.read_json("dhan_ltp_cache.json", {})["prices"] == {
        "INFY": 1500.0,
        "RELIANCE": 1200.0,
    }
    assert (tmp_path / "audit_log.json").read_bytes() == audit_before
    rows = _read_telemetry_rows(tmp_path)
    assert {row["event"] for row in rows} >= {
        "DHAN_LTP_REQUEST_BUNDLED",
        "DHAN_LTP_SNAPSHOT",
    }
    assert all(row["category"] == "PROVIDER_OPERATIONAL_NON_ECONOMIC" for row in rows)
    assert stat.S_IMODE((tmp_path / "provider_operational_telemetry.jsonl").stat().st_mode) == 0o600


def test_data_provider_sanity_telemetry_does_not_touch_execution_audit(
    monkeypatch,
    tmp_path,
) -> None:
    audit_before = _active_canonical_state(monkeypatch, tmp_path)
    import app.data_provider as provider
    import app.provider_telemetry as telemetry

    telemetry.reset_provider_telemetry_runtime_state()
    monkeypatch.setattr(
        provider,
        "get_dhan_ltp_snapshot",
        lambda symbols, cfg, force_refresh=False: {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "source": "DHAN_LTP",
            "prices": {symbol: 1200.0 for symbol in symbols},
            "provider_status": "OK",
            "requested_symbols_count": len(symbols),
            "returned_symbols_count": len(symbols),
        },
    )

    result = provider.get_snapshot(["RELIANCE"], force_refresh=True, cfg=_cfg())

    assert result["provider_status"] == "OK"
    assert result["sanity"]["valid"] is True
    assert (tmp_path / "audit_log.json").read_bytes() == audit_before
    rows = _read_telemetry_rows(tmp_path)
    assert rows[-1]["event"] == "DHAN_LTP_SANITY_PASSED"
    assert "prices" not in rows[-1]["payload"]


def test_data_provider_failure_telemetry_omits_exception_message(
    monkeypatch,
    tmp_path,
) -> None:
    audit_before = _active_canonical_state(monkeypatch, tmp_path)
    import app.data_provider as provider
    import app.provider_telemetry as telemetry

    telemetry.reset_provider_telemetry_runtime_state()
    monkeypatch.setattr(
        provider,
        "get_dhan_ltp_snapshot",
        lambda *args, **kwargs: (_ for _ in ()).throw(
            RuntimeError("UNLABELED_FAKE_SECRET_VALUE")
        ),
    )

    result = provider.get_snapshot(["RELIANCE"], force_refresh=True, cfg=_cfg())

    assert result["source"] == "DHAN_LTP"
    assert (tmp_path / "audit_log.json").read_bytes() == audit_before
    rows = _read_telemetry_rows(tmp_path)
    failure = next(row for row in rows if row["event"] == "DHAN_DATA_PROVIDER_FAILED")
    assert failure["payload"] == {"error_type": "RuntimeError"}
    assert "UNLABELED_FAKE_SECRET_VALUE" not in json.dumps(rows)


def test_provider_telemetry_redacts_secrets_omits_urls_and_rotates(
    monkeypatch,
    tmp_path,
) -> None:
    monkeypatch.setattr(storage, "DATA", tmp_path)
    storage.ensure()
    import app.provider_telemetry as telemetry

    telemetry.reset_provider_telemetry_runtime_state()
    monkeypatch.setattr(telemetry, "PROVIDER_TELEMETRY_MAX_BYTES", 900)
    for index in range(40):
        result = telemetry.record_provider_event(
            "TEST_PROVIDER_EVENT",
            {
                "sequence": index,
                "access_token": "FAKE_ACCESS_TOKEN_VALUE",
                "client_id": "FAKE_CLIENT_ID_VALUE",
                "Authorization": "Bearer FAKE_BEARER_VALUE",
                "nested": {"cookie": "FAKE_COOKIE_VALUE"},
                "message": (
                    "authorization=FAKE_INLINE_VALUE "
                    "https://provider.invalid/path?access_token=FAKE_URL_VALUE"
                ),
            },
        )
        assert result["status"] == "PROVIDER_TELEMETRY_RECORDED"

    active = tmp_path / "provider_operational_telemetry.jsonl"
    rotated = tmp_path / "provider_operational_telemetry.jsonl.1"
    assert active.exists()
    assert rotated.exists()
    assert active.stat().st_size <= telemetry.PROVIDER_TELEMETRY_MAX_BYTES
    assert rotated.stat().st_size <= telemetry.PROVIDER_TELEMETRY_MAX_BYTES
    combined = active.read_text(encoding="utf-8") + rotated.read_text(encoding="utf-8")
    for forbidden in (
        "FAKE_ACCESS_TOKEN_VALUE",
        "FAKE_CLIENT_ID_VALUE",
        "FAKE_BEARER_VALUE",
        "FAKE_COOKIE_VALUE",
        "FAKE_INLINE_VALUE",
        "FAKE_URL_VALUE",
    ):
        assert forbidden not in combined
    assert "<URL_REDACTED>" in combined
    assert "***REDACTED***" in combined
    assert stat.S_IMODE(active.stat().st_mode) == 0o600
    assert stat.S_IMODE(rotated.stat().st_mode) == 0o600


def test_telemetry_write_failure_warns_but_does_not_abort_cache_hydration(
    monkeypatch,
    tmp_path,
) -> None:
    _active_canonical_state(monkeypatch, tmp_path)
    import app.dhan_market_data as dhan
    import app.provider_telemetry as telemetry

    dhan.reset_dhan_ltp_runtime_state()
    telemetry.reset_provider_telemetry_runtime_state()
    _mock_current_provider(monkeypatch)
    monkeypatch.setattr(
        telemetry,
        "_append_provider_telemetry",
        lambda _row: (_ for _ in ()).throw(OSError("synthetic telemetry failure")),
    )

    with pytest.warns(telemetry.ProviderTelemetryWarning):
        result = dhan.warmup_market_data(
            ["RELIANCE", "INFY"],
            _cfg(),
            max_symbols=2,
            dry_run=False,
            force=True,
            mode="core_only",
        )

    assert result["status"] == "CORE_DATA_READY"
    assert len(storage.read_json("dhan_ltp_cache.json", {}).get("prices") or {}) == 2
    health = telemetry.provider_telemetry_health()
    assert health["write_failure_count"] >= 1
    assert health["last_warning"] == "PROVIDER_TELEMETRY_WRITE_FAILED:OSError"


def test_economic_execution_audit_projection_guard_is_unchanged(
    monkeypatch,
    tmp_path,
) -> None:
    audit_before = _active_canonical_state(monkeypatch, tmp_path)
    from app import journal

    with pytest.raises(
        storage.StateRootSafetyError,
        match="canonical execution projection is read-only",
    ):
        journal.audit("ECONOMIC_AUDIT_MUST_REMAIN_CANONICAL", {"position_id": "P1"})

    assert (tmp_path / "audit_log.json").read_bytes() == audit_before
