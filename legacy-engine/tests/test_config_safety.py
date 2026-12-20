from __future__ import annotations

import importlib
import sys


def _fresh_config_module(monkeypatch, load_calls):
    sys.modules.pop("app.config", None)

    def fake_load_dotenv(*args, **kwargs):
        load_calls.append((args, kwargs))
        return True

    monkeypatch.setattr("dotenv.load_dotenv", fake_load_dotenv)
    return importlib.import_module("app.config")


def test_importing_config_does_not_call_load_dotenv(monkeypatch):
    calls = []

    _fresh_config_module(monkeypatch, calls)

    assert calls == []


def test_load_config_calls_lazy_dotenv_loader(monkeypatch):
    calls = []
    mod = _fresh_config_module(monkeypatch, calls)
    monkeypatch.setattr(mod, "read_json", lambda name, default: default)

    cfg = mod.load_config()

    assert cfg.trading_mode == "PAPER"
    assert len(calls) == 1
    assert calls[0][1] == {"override": False}


def test_reload_env_keeps_backward_compatible_override_true(monkeypatch):
    calls = []
    mod = _fresh_config_module(monkeypatch, calls)
    monkeypatch.setattr(mod, "read_json", lambda name, default: default)

    mod.load_config(reload_env=True)

    assert calls[0][1] == {"override": True}


def test_config_repr_masks_credentials(monkeypatch):
    calls = []
    mod = _fresh_config_module(monkeypatch, calls)
    monkeypatch.setattr(mod, "read_json", lambda name, default: default)
    monkeypatch.setenv("DHAN_CLIENT_ID", "client-secret")
    monkeypatch.setenv("DHAN_ACCESS_TOKEN", "token-secret")
    monkeypatch.setenv("LIVE_APPROVAL_CODE", "approval-secret")
    monkeypatch.setenv("ZERODHA_API_SECRET", "kite-secret")
    monkeypatch.setenv("ZERODHA_ACCESS_TOKEN", "kite-token-secret")

    text = repr(mod.load_config())

    assert "client-secret" not in text
    assert "token-secret" not in text
    assert "approval-secret" not in text
    assert "kite-secret" not in text
    assert "kite-token-secret" not in text
    assert text.count("***REDACTED***") >= 5


def test_invalid_env_parse_behavior_remains_default(monkeypatch):
    calls = []
    mod = _fresh_config_module(monkeypatch, calls)
    monkeypatch.setattr(mod, "read_json", lambda name, default: default)
    monkeypatch.setenv("MAX_TRADES_PER_DAY", "not-an-int")
    monkeypatch.setenv("MIN_RR", "not-a-float")
    monkeypatch.setenv("ALLOW_LIVE_TRADING", "false")

    cfg = mod.load_config()

    assert cfg.max_trades_per_day == 3
    assert cfg.min_rr == 1.2
    assert cfg.allow_live_trading is False
