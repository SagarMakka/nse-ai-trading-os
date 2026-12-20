from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace
from datetime import datetime, timedelta, timezone

from app import storage
from app.market_data_router import ProviderHealth
from app.provider_intelligence import record_zerodha_preflight_recovery
from app.zerodha_instruments import save_zerodha_instruments_cache
from app.zerodha_market_data import ZerodhaMarketDataProvider
from scripts import zerodha_preflight as preflight_cli
from scripts.zerodha_preflight import (
    ZERODHA_AUTH_EXPIRED,
    ZERODHA_AUTH_REQUIRED,
    ZERODHA_BACKUP_READY,
    ZERODHA_DISABLED,
    ZERODHA_PROVIDER_PARTIAL,
    build_zerodha_preflight_report,
    format_report,
)


def _cfg(**overrides):
    base = {
        "zerodha_market_data_enabled": True,
        "zerodha_api_key": "kite-key-secret-ish",
        "zerodha_api_secret": "api-secret-value",
        "zerodha_access_token": "access-token-secret",
        "zerodha_redirect_url": "",
        "zerodha_use_websocket": True,
        "zerodha_use_rest_backup": True,
        "zerodha_ltp_stale_seconds": 5,
        "zerodha_candle_stale_seconds": 1800,
    }
    base.update(overrides)
    return SimpleNamespace(**base)


class FakeProvider:
    def get_ltp(self, symbols):
        now = datetime.now(timezone.utc).isoformat()
        return {
            symbols[0]: {
                "ltp": 100.0,
                "event_timestamp": now,
                "received_timestamp": now,
                "event_timestamp_source": "provider_event_time",
                "event_timestamp_ambiguous": False,
            }
        }

    def get_candles(self, symbols, interval=None, lookback=None):
        return {symbols[0]: {"candles": [{"close": 100.0}]}}

    def health(self):
        return ProviderHealth(name="zerodha", kind="BACKUP", status="ZERODHA_READY")


class ExpiredProvider:
    def get_ltp(self, symbols):
        return {}

    def get_candles(self, symbols, interval=None, lookback=None):
        return {}

    def health(self):
        return ProviderHealth(name="zerodha", kind="BACKUP", status="ZERODHA_AUTH_REQUIRED")


class LeakyProvider:
    def get_ltp(self, symbols):
        return {symbols[0]: {"ltp": 100.0}}

    def get_candles(self, symbols, interval=None, lookback=None):
        return {symbols[0]: {"candles": [{"close": 100.0}]}}

    def health(self):
        return ProviderHealth(
            name="zerodha",
            kind="BACKUP",
            status="ZERODHA_READY",
            last_error="Authorization: token kite-key-secret-ish:access-token-secret api-secret-value",
        )


def test_repo_zerodha_preflight_wrapper_is_executable() -> None:
    wrapper = Path("scripts/nse_zerodha_preflight.sh")

    assert wrapper.is_file()
    assert os.access(wrapper, os.X_OK)


def test_preflight_disabled() -> None:
    out = build_zerodha_preflight_report(_cfg(zerodha_market_data_enabled=False))

    assert out["status"] == ZERODHA_DISABLED
    assert out["enabled"] is False
    assert out["token_profile_status"] == "SKIPPED_DISABLED"


def test_preflight_enabled_missing_token_requires_auth() -> None:
    out = build_zerodha_preflight_report(_cfg(zerodha_access_token=""))

    assert out["status"] == ZERODHA_AUTH_REQUIRED
    assert out["api_key_present"] is True
    assert out["access_token_present"] is False
    assert out["token_profile_status"] == ZERODHA_AUTH_REQUIRED


def test_preflight_profile_check_maps_auth_expired() -> None:
    out = build_zerodha_preflight_report(
        _cfg(),
        profile_validator=lambda api_key, access_token: {"status": "ZERODHA_AUTH_REQUIRED"},
    )

    assert out["status"] == ZERODHA_AUTH_EXPIRED
    assert out["token_profile_status"] == "ZERODHA_AUTH_REQUIRED"


def test_preflight_existing_token_auth_failure_reports_expired() -> None:
    out = build_zerodha_preflight_report(
        _cfg(),
        provider_factory=lambda cfg: ExpiredProvider(),
        instrument_lookup=lambda symbols: {
            "status": "ZERODHA_INSTRUMENTS_READY",
            "mapping": {symbols[0].upper(): 408065},
            "missing": [],
            "cache_current": True,
        },
    )

    assert out["status"] == ZERODHA_AUTH_EXPIRED
    assert out["access_token_present"] is True
    assert out["ltp_check_status"] == "MISSING"
    assert out["candle_check_status"] == "MISSING"
    assert out["token_profile_status"] == "SKIPPED"


def test_preflight_ready_and_masks_secrets() -> None:
    out = build_zerodha_preflight_report(
        _cfg(),
        provider_factory=lambda cfg: FakeProvider(),
        instrument_lookup=lambda symbols: {
            "status": "ZERODHA_INSTRUMENTS_READY",
            "mapping": {symbols[0].upper(): 408065},
            "missing": [],
            "cache_current": True,
        },
    )
    text = format_report(out)

    assert out["status"] == ZERODHA_BACKUP_READY
    assert out["connectivity_ready"] is True
    assert out["trade_event_evidence_ready"] is True
    assert out["api_secret_printed"] is False
    assert out["access_token_printed"] is False
    assert out["token_profile_status"] == "SKIPPED"
    assert out["instruments_cache_status"] == "CURRENT"
    assert out["instruments_status"] == "CURRENT"
    assert out["ltp_check_status"] == "OK"
    assert out["candle_check_status"] == "OK"
    assert "access-token-secret" not in text
    assert "api_secret_printed: false" in text
    assert "websocket_config_status: ENABLED" in text
    assert "token_profile_status: SKIPPED" in text
    assert "ltp_check_status: OK" in text


def test_preflight_profile_ok_runs_provider_checks() -> None:
    out = build_zerodha_preflight_report(
        _cfg(),
        provider_factory=lambda cfg: FakeProvider(),
        profile_validator=lambda api_key, access_token: {"status": "ZERODHA_PROFILE_OK"},
        instrument_lookup=lambda symbols: {
            "status": "ZERODHA_INSTRUMENTS_READY",
            "mapping": {symbols[0].upper(): 408065},
            "missing": [],
            "cache_current": True,
        },
    )

    assert out["status"] == ZERODHA_BACKUP_READY
    assert out["connectivity_ready"] is True
    assert out["token_profile_status"] == "ZERODHA_PROFILE_OK"


def test_preflight_success_adds_recovery_observation_without_secrets(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(storage, "DATA", tmp_path)
    out = build_zerodha_preflight_report(
        _cfg(),
        provider_factory=lambda cfg: FakeProvider(),
        profile_validator=lambda api_key, access_token: {"status": "ZERODHA_PROFILE_OK"},
        instrument_lookup=lambda symbols: {
            "status": "ZERODHA_INSTRUMENTS_READY",
            "mapping": {symbols[0].upper(): 408065},
            "missing": [],
            "cache_current": True,
        },
    )

    history = record_zerodha_preflight_recovery(out)

    rows = history["observations"]
    assert out["status"] == ZERODHA_BACKUP_READY
    assert {row["data_type"] for row in rows} >= {"LTP", "CANDLE", "FINAL30"}
    assert all(row["provider_name"] == "zerodha" for row in rows)
    assert all(row["success"] is True for row in rows)
    assert "access-token-secret" not in str(rows)
    assert "api-secret-value" not in str(rows)
    assert "kite-key-secret-ish" not in str(rows)


def test_preflight_partial_does_not_create_fake_recovery_observations(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(storage, "DATA", tmp_path)
    out = {
        "status": ZERODHA_PROVIDER_PARTIAL,
        "token_profile_status": "ZERODHA_PROFILE_OK",
        "ltp_check_status": "OK",
        "candle_check_status": "MISSING",
        "sample_symbol": "INFY",
    }

    history = record_zerodha_preflight_recovery(out)

    assert history is None


def test_preflight_uses_last_completed_session_candle_fallback(monkeypatch, tmp_path) -> None:
    from datetime import datetime, timezone

    monkeypatch.setattr(storage, "DATA", tmp_path)
    storage.ensure()
    now = datetime(2026, 7, 6, 16, 0, tzinfo=timezone.utc)
    save_zerodha_instruments_cache(
        {"NSE:INFY": {"exchange": "NSE", "tradingsymbol": "INFY", "instrument_token": 408065}},
        now=now,
    )

    def fake_get(path, params=None, api_key=None, access_token=None, timeout=10):
        if path == "/quote/ltp":
            return {"status": "success", "data": {"NSE:INFY": {"instrument_token": 408065, "last_price": 1500.5}}}
        if path == "/instruments/historical/408065/5minute" and ("from", "2026-07-03 14:50:00") in (params or []):
            return {
                "status": "success",
                "data": {
                    "candles": [
                        ["2026-07-03T15:10:00+05:30", 100, 101, 99, 100.5, 1000],
                        ["2026-07-03T15:15:00+05:30", 101, 102, 100, 101.5, 1200],
                        ["2026-07-03T15:20:00+05:30", 102, 103, 101, 102.5, 1300],
                        ["2026-07-03T15:25:00+05:30", 103, 104, 102, 103.5, 1400],
                        ["2026-07-03T15:30:00+05:30", 104, 105, 103, 104.5, 1500],
                    ]
                },
            }
        return {"status": "success", "data": {"candles": []}}

    out = build_zerodha_preflight_report(
        _cfg(zerodha_use_websocket=False),
        provider_factory=lambda cfg: ZerodhaMarketDataProvider(cfg, http_get_json=fake_get, now_fn=lambda: now),
        instrument_lookup=lambda symbols: {
            "status": "ZERODHA_INSTRUMENTS_READY",
            "mapping": {symbols[0].upper(): 408065},
            "missing": [],
            "cache_current": True,
        },
        profile_validator=lambda api_key, access_token: {"status": "ZERODHA_PROFILE_OK"},
    )

    assert out["status"] == ZERODHA_BACKUP_READY
    assert out["connectivity_ready"] is True
    assert out["trade_event_evidence_ready"] is False
    assert out["trade_authorizing_ready"] is False
    assert out["token_profile_status"] == "ZERODHA_PROFILE_OK"
    assert out["instruments_status"] == "CURRENT"
    assert out["ltp_check_status"] == "OK"
    assert out["candle_check_status"] == "OK"


def test_preflight_does_not_mark_empty_candles_ready() -> None:
    class EmptyCandleProvider(FakeProvider):
        def get_candles(self, symbols, interval=None, lookback=None):
            return {}

        def get_preflight_candles(self, symbols, interval=None, lookback=None):
            return {}

        def health(self):
            return ProviderHealth(name="zerodha", kind="BACKUP", status="ZERODHA_CANDLE_EMPTY")

    out = build_zerodha_preflight_report(
        _cfg(),
        provider_factory=lambda cfg: EmptyCandleProvider(),
        instrument_lookup=lambda symbols: {
            "status": "ZERODHA_INSTRUMENTS_READY",
            "mapping": {symbols[0].upper(): 408065},
            "missing": [],
            "cache_current": True,
        },
    )

    assert out["status"] == ZERODHA_PROVIDER_PARTIAL
    assert out["ltp_check_status"] == "OK"
    assert out["candle_check_status"] == "MISSING"


def test_preflight_instrument_missing_reports_partial() -> None:
    out = build_zerodha_preflight_report(
        _cfg(),
        provider_factory=lambda cfg: FakeProvider(),
        instrument_lookup=lambda symbols: {
            "status": "ZERODHA_INSTRUMENT_TOKEN_MISSING",
            "mapping": {},
            "missing": symbols,
            "cache_current": False,
        },
    )

    assert out["status"] == ZERODHA_PROVIDER_PARTIAL
    assert out["instruments_cache_status"] == "MISSING_OR_STALE"


def test_preflight_redacts_secret_values_from_provider_health() -> None:
    out = build_zerodha_preflight_report(
        _cfg(),
        provider_factory=lambda cfg: LeakyProvider(),
        instrument_lookup=lambda symbols: {
            "status": "ZERODHA_INSTRUMENTS_READY",
            "mapping": {symbols[0].upper(): 408065},
            "missing": [],
            "cache_current": True,
        },
    )
    text = format_report(out)

    assert out["status"] == ZERODHA_BACKUP_READY
    assert out["connectivity_ready"] is True
    assert "access-token-secret" not in str(out)
    assert "api-secret-value" not in str(out)
    assert "Authorization: token kite-key-secret-ish:access-token-secret" not in str(out)
    assert "access-token-secret" not in text


def test_preflight_separates_fetch_time_connectivity_from_trade_event_evidence() -> None:
    class FetchTimeOnlyProvider(FakeProvider):
        def get_ltp(self, symbols):
            now = datetime.now(timezone.utc).isoformat()
            return {
                symbols[0]: {
                    "ltp": 100.0,
                    "event_timestamp": now,
                    "received_timestamp": now,
                    "event_timestamp_source": "provider_fetch_time",
                    "event_timestamp_ambiguous": True,
                }
            }

    out = build_zerodha_preflight_report(
        _cfg(),
        provider_factory=lambda cfg: FetchTimeOnlyProvider(),
        instrument_lookup=lambda symbols: {
            "status": "ZERODHA_INSTRUMENTS_READY",
            "mapping": {symbols[0].upper(): 408065},
            "missing": [],
            "cache_current": True,
        },
    )

    assert out["status"] == ZERODHA_BACKUP_READY
    assert out["connectivity_ready"] is True
    assert out["ltp_event_timestamp_source"] == "provider_fetch_time"
    assert out["ltp_event_timestamp_ambiguous"] is True
    assert out["trade_event_evidence_ready"] is False
    assert out["trade_event_evidence_status"] == "FETCH_TIME_ONLY_NOT_TRADE_AUTHORIZING"
    assert out["trade_authorizing_ready"] is False


def test_preflight_event_evidence_requires_receive_time() -> None:
    now = datetime.now(timezone.utc)

    out = preflight_cli._ltp_event_evidence(
        {
            "INFY": {
                "ltp": 100.0,
                "event_timestamp": (now - timedelta(seconds=1)).isoformat(),
                "event_timestamp_source": "PROVIDER_EVENT_TIME",
                "event_timestamp_ambiguous": False,
            }
        },
        "INFY",
        _cfg(),
    )

    assert out["trade_event_evidence_ready"] is False
    assert out["trade_event_evidence_status"] == "RECEIVED_TIME_MISSING_NOT_TRADE_AUTHORIZING"


def test_preflight_event_evidence_rejects_unapproved_source() -> None:
    now = datetime.now(timezone.utc)

    out = preflight_cli._ltp_event_evidence(
        {
            "INFY": {
                "ltp": 100.0,
                "event_timestamp": (now - timedelta(seconds=1)).isoformat(),
                "received_timestamp": now.isoformat(),
                "event_timestamp_source": "UNVERIFIED_PROVIDER_CLOCK",
                "event_timestamp_ambiguous": False,
            }
        },
        "INFY",
        _cfg(),
    )

    assert out["trade_event_evidence_ready"] is False
    assert out["trade_event_evidence_status"] == "EVENT_TIME_SOURCE_INVALID_NOT_TRADE_AUTHORIZING"


def test_preflight_event_evidence_rejects_receive_order_future_and_wrong_day() -> None:
    now = datetime.now(timezone.utc)
    base = {
        "ltp": 100.0,
        "event_timestamp": (now - timedelta(seconds=1)).isoformat(),
        "received_timestamp": now.isoformat(),
        "event_timestamp_source": "PROVIDER_EVENT_TIME",
        "event_timestamp_ambiguous": False,
    }

    before_event = preflight_cli._ltp_event_evidence(
        {"INFY": {**base, "received_timestamp": (now - timedelta(seconds=2)).isoformat()}},
        "INFY",
        _cfg(),
    )
    future_receive = preflight_cli._ltp_event_evidence(
        {"INFY": {**base, "received_timestamp": (now + timedelta(minutes=1)).isoformat()}},
        "INFY",
        _cfg(),
    )
    wrong_day = preflight_cli._ltp_event_evidence(
        {
            "INFY": {
                **base,
                "event_timestamp": (now - timedelta(days=1)).isoformat(),
                "received_timestamp": (now - timedelta(days=1) + timedelta(seconds=1)).isoformat(),
            }
        },
        "INFY",
        _cfg(),
    )

    assert before_event["trade_event_evidence_status"] == "RECEIVED_BEFORE_EVENT_NOT_TRADE_AUTHORIZING"
    assert future_receive["trade_event_evidence_status"] == "FUTURE_RECEIVED_TIME_NOT_TRADE_AUTHORIZING"
    assert wrong_day["trade_event_evidence_status"] == "WRONG_TRADING_DAY_NOT_TRADE_AUTHORIZING"


def test_preflight_recovery_does_not_record_fetch_time_only_ltp_as_fresh(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
) -> None:
    monkeypatch.setattr(storage, "DATA", tmp_path)
    report = {
        "status": ZERODHA_BACKUP_READY,
        "token_profile_status": "ZERODHA_PROFILE_OK",
        "ltp_check_status": "OK",
        "candle_check_status": "OK",
        "sample_symbol": "INFY",
        "trade_event_evidence_ready": False,
        "trade_event_evidence_status": "FETCH_TIME_ONLY_NOT_TRADE_AUTHORIZING",
    }

    history = record_zerodha_preflight_recovery(report)

    assert history is not None
    ltp = next(row for row in history["observations"] if row["data_type"] == "LTP")
    assert ltp["success"] is False
    assert ltp["fresh"] is False
    assert ltp["error_code"] == "LTP_EVENT_TIMESTAMP_AMBIGUOUS"


def test_preflight_cli_loads_env_file(monkeypatch, tmp_path, capsys) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text(
        "\n".join(
            [
                "ZERODHA_MARKET_DATA_ENABLED=false",
                "ZERODHA_API_KEY=kite-key",
                "ZERODHA_ACCESS_TOKEN=access-token",
            ]
        )
        + "\n"
    )
    monkeypatch.delenv("ZERODHA_MARKET_DATA_ENABLED", raising=False)
    monkeypatch.delenv("ZERODHA_API_KEY", raising=False)
    monkeypatch.delenv("ZERODHA_ACCESS_TOKEN", raising=False)

    rc = preflight_cli.main(["--env-file", str(env_file)])

    out = capsys.readouterr().out
    assert rc == 0
    assert "status: ZERODHA_DISABLED" in out
    assert "enabled: false" in out
    assert "kite-key" not in out
    assert "access-token" not in out
