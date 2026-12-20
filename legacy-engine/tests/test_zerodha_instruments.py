from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace

from app import storage
from scripts import zerodha_instruments_refresh as refresh_cli
from app.zerodha_instruments import (
    bounded_zerodha_instrument_lookup,
    lookup_zerodha_instrument_token,
    parse_zerodha_instruments_csv,
    refresh_zerodha_instruments,
    save_zerodha_instruments_cache,
)


CSV_TEXT = """instrument_token,exchange_token,tradingsymbol,name,last_price,expiry,strike,tick_size,lot_size,instrument_type,segment,exchange
408065,1594,INFY,INFOSYS,0,,0,0.05,1,EQ,NSE,NSE
12345,1,NIFTY24JULFUT,NIFTY,0,2026-07-30,0,0.05,50,FUT,NFO,NFO
"""


def test_parse_zerodha_instruments_filters_nse_eq() -> None:
    rows = parse_zerodha_instruments_csv(CSV_TEXT)

    assert rows["NSE:INFY"]["instrument_token"] == 408065
    assert "NFO:NIFTY24JULFUT" not in rows


def test_instrument_mapping_nse_infy_to_token(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(storage, "DATA", tmp_path)
    storage.ensure()
    save_zerodha_instruments_cache(
        {"NSE:INFY": {"exchange": "NSE", "tradingsymbol": "INFY", "instrument_token": 408065}},
        now=datetime(2026, 7, 6, tzinfo=timezone.utc),
    )

    assert lookup_zerodha_instrument_token("INFY") == 408065
    assert bounded_zerodha_instrument_lookup(["INFY"])["mapping"] == {"INFY": 408065}


def test_refresh_disabled_returns_disabled_without_network() -> None:
    out = refresh_zerodha_instruments(SimpleNamespace(zerodha_market_data_enabled=False))

    assert out["status"] == "ZERODHA_DISABLED"


def test_refresh_downloads_and_stores_nse_eq(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(storage, "DATA", tmp_path)
    storage.ensure()

    out = refresh_zerodha_instruments(
        SimpleNamespace(zerodha_market_data_enabled=True),
        http_get=lambda url, headers=None, timeout=30: CSV_TEXT,
        now=datetime(2026, 7, 6, tzinfo=timezone.utc),
    )

    assert out["status"] == "ZERODHA_INSTRUMENTS_READY"
    assert out["instrument_count"] == 1
    assert lookup_zerodha_instrument_token("NSE:INFY") == 408065


def test_instruments_refresh_cli_loads_env_file(monkeypatch, tmp_path, capsys) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text("ZERODHA_MARKET_DATA_ENABLED=true\n")
    monkeypatch.delenv("ZERODHA_MARKET_DATA_ENABLED", raising=False)

    def fake_refresh(cfg):
        assert cfg.zerodha_market_data_enabled is True
        return {
            "status": "ZERODHA_INSTRUMENTS_READY",
            "instrument_count": 1,
            "cache_file": "zerodha_instruments_nse_eq.json",
        }

    monkeypatch.setattr(refresh_cli, "refresh_zerodha_instruments", fake_refresh)

    rc = refresh_cli.main(["--env-file", str(env_file)])

    out = capsys.readouterr().out
    assert rc == 0
    assert "status: ZERODHA_INSTRUMENTS_READY" in out
    assert "api_secret_printed=false" in out
    assert "access_token_printed=false" in out
