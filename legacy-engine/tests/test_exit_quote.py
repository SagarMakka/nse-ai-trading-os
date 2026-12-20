from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any

import pytest

from app import storage
from app.market_data_router import (
    BACKUP,
    PRIMARY,
    ExitQuote,
    MarketDataProvider,
    MarketDataRouter,
    MarketDataSource,
    evaluate_open_position_protection,
)
from app.position_manager import update_positions


class QuoteProvider(MarketDataProvider):
    def __init__(
        self,
        name: str,
        *,
        kind: str,
        price: float | None,
        age: int | None,
        timestamp: bool = True,
        ambiguous: bool = False,
        raw_status: str = "OK",
    ):
        self.name = name
        self.price = price
        self.age = age
        self.timestamp = timestamp
        self.ambiguous = ambiguous
        self.now = datetime.now(timezone.utc)
        self.candle_calls = 0
        self.source = MarketDataSource(name=name, kind=kind, priority=10 if kind == PRIMARY else 20, health_status=raw_status)

    def get_ltp(self, symbols: list[str]) -> dict[str, Any]:
        if self.price is None:
            return {}
        row: dict[str, Any] = {"symbol": symbols[0], "ltp": self.price, "source": self.name}
        if self.timestamp:
            row["event_timestamp"] = (self.now - timedelta(seconds=self.age or 0)).isoformat()
            row["received_timestamp"] = self.now.isoformat()
            row["fetched_timestamp"] = self.now.isoformat()
            row["evidence_type"] = "LTP"
            row["event_timestamp_source"] = "PROVIDER_EVENT_TIME"
            row["event_timestamp_ambiguous"] = self.ambiguous
        return {symbol: {**row, "symbol": symbol} for symbol in symbols}

    def get_candles(self, symbols: list[str], interval: str | None = None, lookback: int | None = None) -> dict[str, Any]:
        self.candle_calls += 1
        return {}


def _cfg() -> SimpleNamespace:
    return SimpleNamespace(
        monitor_ltp_soft_stale_seconds=5,
        monitor_ltp_hard_stale_seconds=15,
        paper_stale_monitor_auto_squareoff=True,
        live_stale_monitor_auto_squareoff=False,
        trading_mode="PAPER",
        allow_live_trading=False,
        dhan_live_order_enabled=False,
    )


def _router(*providers: MarketDataProvider) -> MarketDataRouter:
    return MarketDataRouter(
        list(providers),
        cfg=_cfg(),
        ltp_ttl_seconds=60,
        candle_ttl_seconds=300,
        exit_ltp_ttl_seconds=15,
        now_fn=lambda: datetime.now(timezone.utc),
    )


def _position() -> dict[str, Any]:
    return {
        "mode": "PAPER",
        "source": "PAPER",
        "status": "OPEN",
        "symbol": "INFY",
        "order_id": "ORD-INFY",
        "direction": "BUY",
        "entry_price": 100.0,
        "stop_loss": 99.0,
        "target": 103.0,
        "quantity": 1,
        "opened_at": (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat(),
    }


def test_dhan_stale_zerodha_fresh_exit_quote_closes_stop(monkeypatch, tmp_path):
    monkeypatch.setattr(storage, "DATA", tmp_path)
    storage.ensure()
    router = _router(
        QuoteProvider("dhan", kind=PRIMARY, price=98.0, age=600),
        QuoteProvider("zerodha", kind=BACKUP, price=98.5, age=1),
    )
    report = router.build_report(["INFY"], include_candles=False)
    quote = report.symbols[0].exit_quote

    assert quote is not None
    assert quote.source == "zerodha"
    assert quote.use_allowed_for_normal_exit is True
    storage.write_json("positions.json", [_position()])
    storage.write_json("orders.json", [{"order_id": "ORD-INFY", "status": "FILLED", "mode": "PAPER"}])
    result = update_positions({}, exit_quotes={"INFY": quote})

    assert result["closed_positions"][0]["exit_reason"] == "STOP_LOSS_GAP"
    assert result["closed_positions"][0]["exit_price"] == 99.0
    assert result["closed_positions"][0]["exit_quote_source"] == "zerodha"
    assert result["closed_positions"][0]["exit_quote_event_timestamp"]
    assert result["closed_positions"][0]["exit_quote_evidence_id"] == quote.evidence_id
    order = storage.read_json("orders.json", [])[0]
    assert order["exit_quote_source"] == "zerodha"


def test_dhan_stale_zerodha_fresh_exit_quote_closes_target(monkeypatch, tmp_path):
    monkeypatch.setattr(storage, "DATA", tmp_path)
    storage.ensure()
    router = _router(
        QuoteProvider("dhan", kind=PRIMARY, price=104.0, age=600),
        QuoteProvider("zerodha", kind=BACKUP, price=104.0, age=1),
    )
    quote = router.build_report(["INFY"], include_candles=False).symbols[0].exit_quote
    storage.write_json("positions.json", [_position()])
    storage.write_json("orders.json", [{"order_id": "ORD-INFY", "status": "FILLED", "mode": "PAPER"}])

    result = update_positions({}, exit_quotes={"INFY": quote})

    assert result["closed_positions"][0]["exit_reason"] == "TARGET"
    assert result["closed_positions"][0]["exit_price"] == 103.0
    assert result["closed_positions"][0]["exit_quote_source"] == "zerodha"


def test_dhan_and_zerodha_fresh_consistent_preserves_primary_preference():
    quote = _router(
        QuoteProvider("dhan", kind=PRIMARY, price=100.0, age=1),
        QuoteProvider("zerodha", kind=BACKUP, price=100.0, age=1),
    ).build_report(["INFY"], include_candles=False).symbols[0].exit_quote

    assert quote.source == "dhan"
    assert quote.router_selection_reason == "PRIMARY_PROVIDER_SELECTED"
    assert quote.use_allowed_for_normal_exit is True


def test_dhan_fresh_zerodha_stale_uses_dhan():
    quote = _router(
        QuoteProvider("dhan", kind=PRIMARY, price=100.0, age=1),
        QuoteProvider("zerodha", kind=BACKUP, price=100.0, age=600),
    ).build_report(["INFY"], include_candles=False).symbols[0].exit_quote

    assert quote.source == "dhan"
    assert quote.use_allowed_for_normal_exit is True


def test_dhan_unavailable_zerodha_fresh_uses_backup():
    quote = _router(
        QuoteProvider("dhan", kind=PRIMARY, price=None, age=None),
        QuoteProvider("zerodha", kind=BACKUP, price=100.0, age=1),
    ).build_report(["INFY"], include_candles=False).symbols[0].exit_quote

    assert quote.source == "zerodha"
    assert quote.router_selection_reason == "BACKUP_PROVIDER_SELECTED"
    assert quote.use_allowed_for_normal_exit is True


def test_both_stale_and_missing_timestamp_exit_quotes_fail_safe():
    stale = _router(
        QuoteProvider("dhan", kind=PRIMARY, price=98.0, age=600),
        QuoteProvider("zerodha", kind=BACKUP, price=98.0, age=600),
    ).build_report(["INFY"], include_candles=False).symbols[0].exit_quote
    missing = _router(QuoteProvider("dhan", kind=PRIMARY, price=98.0, age=None, timestamp=False)).build_report(["INFY"], include_candles=False).symbols[0].exit_quote

    assert stale is not None and stale.use_allowed_for_normal_exit is False
    assert missing is not None and missing.use_allowed_for_normal_exit is False
    assert missing.rejection_reason == "LTP_EVENT_TIMESTAMP_MISSING"


def test_ambiguous_fetch_time_and_wrong_session_timestamps_block_normal_exit():
    ambiguous = _router(
        QuoteProvider("zerodha", kind=BACKUP, price=100.0, age=1, ambiguous=True),
    ).build_report(["INFY"], include_candles=False).symbols[0].exit_quote
    previous_session = _router(
        QuoteProvider("zerodha", kind=BACKUP, price=100.0, age=90_000),
    ).build_report(["INFY"], include_candles=False).symbols[0].exit_quote

    assert ambiguous.use_allowed_for_normal_exit is False
    assert ambiguous.rejection_reason == "LTP_EVENT_TIMESTAMP_AMBIGUOUS"
    assert previous_session.use_allowed_for_normal_exit is False


def test_future_timestamp_blocks_normal_exit():
    quote = _router(
        QuoteProvider("zerodha", kind=BACKUP, price=100.0, age=-120),
    ).build_report(["INFY"], include_candles=False).symbols[0].exit_quote

    assert quote.use_allowed_for_normal_exit is False
    assert quote.rejection_reason == "LTP_EVENT_TIMESTAMP_FUTURE"


def test_disagreement_does_not_select_a_normal_exit_quote():
    router = _router(
        QuoteProvider("dhan", kind=PRIMARY, price=100.0, age=1),
        QuoteProvider("zerodha", kind=BACKUP, price=102.0, age=1),
    )
    report = router.build_report(["INFY"], include_candles=False)
    row = report.symbols[0]
    protection = evaluate_open_position_protection([_position()], report, cfg=_cfg())

    assert row.exit_quote is not None
    assert row.exit_quote.use_allowed_for_normal_exit is False
    assert row.exit_quote.price is None
    assert protection["positions"][0]["action"] == "MONITOR_ATTENTION_REQUIRED"


def test_quote_only_report_does_not_call_historical_candles():
    provider = QuoteProvider("dhan", kind=PRIMARY, price=100.0, age=1)
    _router(provider).build_report(["INFY"], include_candles=False)

    assert provider.candle_calls == 0


def test_exit_quote_contract_has_event_and_received_timestamps():
    now = datetime.now(timezone.utc)
    quote = ExitQuote("INFY", 100.0, "zerodha", now, now, 1, True)

    payload = quote.as_dict()

    assert payload["symbol"] == "INFY"
    assert payload["event_timestamp"]
    assert payload["received_timestamp"]
    assert "fetched_timestamp" in payload
    assert "router_selection_reason" in payload
    assert "evidence_id" in payload


def test_normal_exit_owner_command_without_typed_quote_is_rejected(monkeypatch, tmp_path):
    monkeypatch.setattr(storage, "DATA", tmp_path)
    storage.ensure()
    storage.write_json("positions.json", [_position()])
    storage.write_json("orders.json", [{"order_id": "ORD-INFY", "status": "FILLED", "mode": "PAPER"}])

    from app.position_transition_owner import reserve_exit_pending

    out = reserve_exit_pending(order_id="ORD-INFY", reason="STOP_LOSS", exit_classification="NORMAL")

    assert out["ok"] is False
    assert out["status"] == "NORMAL_EXIT_QUOTE_EVIDENCE_REQUIRED"


def test_normal_exit_owner_accepts_typed_quote_and_preserves_evidence(monkeypatch, tmp_path):
    monkeypatch.setattr(storage, "DATA", tmp_path)
    storage.ensure()
    storage.write_json("positions.json", [_position()])
    storage.write_json("orders.json", [{"order_id": "ORD-INFY", "status": "FILLED", "mode": "PAPER"}])
    quote = _router(QuoteProvider("zerodha", kind=BACKUP, price=98.5, age=1)).build_report(["INFY"], include_candles=False).symbols[0].exit_quote

    from app.position_transition_owner import reserve_exit_pending

    out = reserve_exit_pending(
        order_id="ORD-INFY",
        reason="STOP_LOSS",
        exit_classification="NORMAL",
        exit_quote_evidence=quote.as_dict(),
    )

    assert out["ok"] is True
    stored = storage.read_json("positions.json", [])[0]
    assert stored["exit_quote_evidence_id"] == quote.evidence_id


def _valid_owner_exit_evidence(now: datetime) -> dict[str, Any]:
    event = now - timedelta(seconds=1)
    return {
        "symbol": "INFY",
        "price": 100.0,
        "source": "dhan",
        "evidence_type": "LTP",
        "event_timestamp": event.isoformat(),
        "received_timestamp": now.isoformat(),
        "event_timestamp_source": "PROVIDER_EVENT_TIME",
        "event_timestamp_ambiguous": False,
        "evidence_id": f"INFY:dhan:{event.isoformat()}",
        "freshness": True,
        "disagreement_status": "CONSENSUS_OK",
        "use_allowed_for_normal_exit": True,
    }


@pytest.mark.parametrize(
    ("updates", "expected_status"),
    [
        ({"price": float("nan")}, "NORMAL_EXIT_QUOTE_PRICE_INVALID"),
        ({"freshness": False}, "NORMAL_EXIT_QUOTE_NOT_FRESH"),
        (
            {"disagreement_status": "PRICE_DISAGREEMENT_BLOCK_ENTRY"},
            "NORMAL_EXIT_PROVIDER_DISAGREEMENT",
        ),
        ({"evidence_type": "OHLC"}, "NORMAL_EXIT_EVIDENCE_TYPE_INVALID"),
        (
            {"event_timestamp_source": "MISSING_EVENT_TIME_SOURCE"},
            "NORMAL_EXIT_EVENT_TIMESTAMP_SOURCE_INVALID",
        ),
    ],
)
def test_normal_exit_owner_independently_revalidates_typed_quote(
    updates,
    expected_status,
):
    from app.position_transition_owner import validate_normal_exit_quote_evidence

    now = datetime.now(timezone.utc)
    evidence = {**_valid_owner_exit_evidence(now), **updates}

    result = validate_normal_exit_quote_evidence(
        evidence,
        symbol="INFY",
        opened_at=now - timedelta(minutes=5),
        now=now,
    )

    assert result["ok"] is False
    assert result["status"] == expected_status


def test_normal_exit_owner_rejects_stale_and_pre_entry_evidence():
    from app.position_transition_owner import validate_normal_exit_quote_evidence

    now = datetime.now(timezone.utc)
    stale = _valid_owner_exit_evidence(now)
    stale["event_timestamp"] = (now - timedelta(seconds=16)).isoformat()
    pre_entry = _valid_owner_exit_evidence(now)

    stale_result = validate_normal_exit_quote_evidence(
        stale,
        symbol="INFY",
        opened_at=now - timedelta(minutes=5),
        now=now,
    )
    pre_entry_result = validate_normal_exit_quote_evidence(
        pre_entry,
        symbol="INFY",
        opened_at=now,
        now=now,
    )

    assert stale_result["status"] == "NORMAL_EXIT_QUOTE_STALE"
    assert pre_entry_result["status"] == "NORMAL_EXIT_EVENT_BEFORE_POSITION_OPEN"


def test_stop_reason_requires_typed_quote_even_without_explicit_classification(
    monkeypatch,
    tmp_path,
):
    monkeypatch.setattr(storage, "DATA", tmp_path)
    storage.ensure()
    storage.write_json("positions.json", [_position()])
    storage.write_json(
        "orders.json",
        [{"order_id": "ORD-INFY", "status": "FILLED", "mode": "PAPER"}],
    )
    from app.position_transition_owner import reserve_exit_pending

    out = reserve_exit_pending(order_id="ORD-INFY", reason="STOP_LOSS")

    assert out["ok"] is False
    assert out["status"] == "NORMAL_EXIT_QUOTE_EVIDENCE_REQUIRED"


def test_protection_report_distinguishes_zerodha_backup_and_invalid_lease():
    report = _router(
        QuoteProvider("dhan", kind=PRIMARY, price=100.0, age=600),
        QuoteProvider("zerodha", kind=BACKUP, price=100.0, age=1),
    ).build_report(["INFY"], include_candles=False)

    protected = evaluate_open_position_protection(
        [_position()],
        report,
        cfg=_cfg(),
        fast_monitor={"monitor_owner_ok": True, "status": "FAST_MONITOR_READY"},
    )
    blocked = evaluate_open_position_protection(
        [_position()],
        report,
        cfg=_cfg(),
        fast_monitor={"monitor_owner_ok": False, "monitor_owner_status": "MONITOR_OWNER_UNKNOWN"},
    )

    assert protected["status"] == "PROTECTED"
    assert protected["positions"][0]["protection_level"] == "PROTECTED_WITH_ZERODHA_BACKUP"
    assert blocked["status"] != "PROTECTED"
