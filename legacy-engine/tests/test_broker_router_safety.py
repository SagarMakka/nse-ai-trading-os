from __future__ import annotations

from types import SimpleNamespace


def _cfg(**overrides):
    base = {
        "trading_mode": "PAPER",
        "allow_live_trading": False,
        "dhan_live_order_enabled": False,
    }
    base.update(overrides)
    return SimpleNamespace(**base)


_CANDIDATE = {"symbol": "RELIANCE", "direction": "BUY", "entry_price": 2500, "stop_loss": 2480, "target": 2550, "strategy": "MOMENTUM"}
_RISK = {"quantity": 10, "risk_per_share": 20}


def _dummy_paper_order(candidate, risk):
    return {"mode": "PAPER", "symbol": candidate["symbol"], "status": "FILLED", "order_id": "PAPER-TEST"}


def _noop_audit(*a, **kw):
    pass


def test_broker_router_paper_mode_returns_paper_order(monkeypatch):
    import app.broker_router as router
    monkeypatch.setattr(router, "paper_order", _dummy_paper_order)
    monkeypatch.setattr(router, "audit", _noop_audit)

    out = router.place_order(_CANDIDATE, _RISK, _cfg(trading_mode="PAPER"))

    assert out["mode"] == "PAPER"
    assert out["status"] == "FILLED"


def test_broker_router_blocks_live_when_allow_live_trading_false(monkeypatch):
    import app.broker_router as router
    monkeypatch.setattr(router, "dhan_order", lambda c, r, cfg: {"blocked": False, "mode": "LIVE"})
    monkeypatch.setattr(router, "audit", _noop_audit)

    out = router.place_order(_CANDIDATE, _RISK, _cfg(trading_mode="LIVE", allow_live_trading=False, dhan_live_order_enabled=True))

    assert out["blocked"] is True
    assert out["reason"] == "LIVE_ROUTE_BLOCKED_BY_PAPER_SAFETY"


def test_broker_router_blocks_live_when_live_order_enabled_false(monkeypatch):
    import app.broker_router as router
    monkeypatch.setattr(router, "dhan_order", lambda c, r, cfg: {"blocked": False, "mode": "LIVE"})
    monkeypatch.setattr(router, "audit", _noop_audit)

    out = router.place_order(_CANDIDATE, _RISK, _cfg(trading_mode="LIVE", allow_live_trading=True, dhan_live_order_enabled=False))

    assert out["blocked"] is True
    assert out["reason"] == "LIVE_ROUTE_BLOCKED_BY_PAPER_SAFETY"


def test_broker_router_blocks_live_when_both_flags_false(monkeypatch):
    import app.broker_router as router
    monkeypatch.setattr(router, "dhan_order", lambda c, r, cfg: {"blocked": False, "mode": "LIVE"})
    monkeypatch.setattr(router, "audit", _noop_audit)

    out = router.place_order(_CANDIDATE, _RISK, _cfg(trading_mode="LIVE", allow_live_trading=False, dhan_live_order_enabled=False))

    assert out["blocked"] is True
    assert out["reason"] == "LIVE_ROUTE_BLOCKED_BY_PAPER_SAFETY"


def test_broker_router_does_not_call_dhan_in_paper_mode(monkeypatch):
    import app.broker_router as router
    dhan_called = []

    def track_dhan(c, r, cfg):
        dhan_called.append(True)
        return {}

    monkeypatch.setattr(router, "paper_order", _dummy_paper_order)
    monkeypatch.setattr(router, "dhan_order", track_dhan)
    monkeypatch.setattr(router, "audit", _noop_audit)

    router.place_order(_CANDIDATE, _RISK, _cfg(trading_mode="PAPER"))

    assert dhan_called == []


def test_broker_router_blocks_unknown_mode(monkeypatch):
    import app.broker_router as router
    monkeypatch.setattr(router, "paper_order", _dummy_paper_order)
    monkeypatch.setattr(router, "dhan_order", lambda c, r, cfg: {})
    monkeypatch.setattr(router, "audit", _noop_audit)

    out = router.place_order(_CANDIDATE, _RISK, _cfg(trading_mode="UNKNOWN"))

    assert out["blocked"] is True
    assert out["reason"] == "Unknown mode"
