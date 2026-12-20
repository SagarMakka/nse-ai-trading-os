from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any

from app import storage
from app.market_data_router import (
    BACKUP,
    CACHE,
    PRIMARY,
    PRICE_DISAGREEMENT_BLOCK_ENTRY,
    ROUTER_DISAGREEMENT,
    TRUE_EXTERNAL_PROVIDER_BLOCKER,
    evaluate_open_position_protection,
    MarketDataProvider,
    MarketDataRouter,
    MarketDataSource,
    market_data_router_report_to_dict,
)
from app.provider_intelligence import CANDLE, LTP, build_observation, record_provider_observations
from app.provider_reliability_scorecard import (
    PROVIDER_RELIABILITY_DEGRADED,
    PROVIDER_RELIABILITY_OK,
    build_provider_reliability_scorecard,
)


class StaticProvider(MarketDataProvider):
    def __init__(
        self,
        name: str,
        *,
        kind: str,
        priority: int,
        ltp: float | None = 100.0,
        ltp_age: int = 1,
        candle_age: int = 1,
        candle_count: int = 5,
    ) -> None:
        self.name = name
        self.ltp = ltp
        self.ltp_age = ltp_age
        self.candle_age = candle_age
        self.candle_count = candle_count
        self.source = MarketDataSource(name=name, kind=kind, priority=priority, health_status="OK")

    def get_ltp(self, symbols: list[str]) -> dict[str, Any]:
        if self.ltp is None:
            return {}
        ts = datetime.now(timezone.utc) - timedelta(seconds=self.ltp_age)
        return {
            symbol: {
                "symbol": symbol,
                "ltp": self.ltp,
                "event_timestamp": ts.isoformat(),
                "received_timestamp": (ts + timedelta(milliseconds=100)).isoformat(),
                "fetched_timestamp": (ts + timedelta(milliseconds=200)).isoformat(),
                "timestamp": ts.isoformat(),
                "event_timestamp_source": "provider_event_time",
                "event_timestamp_ambiguous": False,
                "source": self.name,
                "security_id": f"SEC-{symbol}",
            }
            for symbol in symbols
        }

    def get_candles(self, symbols: list[str], interval: str | None = None, lookback: int | None = None) -> dict[str, Any]:
        _ = interval, lookback
        latest = datetime.now(timezone.utc) - timedelta(minutes=1, seconds=self.candle_age)
        candles = [
            {
                "timestamp": (latest - timedelta(minutes=idx)).isoformat(),
                "interval": "1minute",
                "open": 100,
                "high": 101,
                "low": 99,
                "close": 100 + idx,
            }
            for idx in range(self.candle_count)
        ]
        return {symbol: {"symbol": symbol, "source": self.name, "interval": "1minute", "candles": candles} for symbol in symbols}


class RawProvider(MarketDataProvider):
    def __init__(
        self,
        name: str,
        *,
        kind: str = PRIMARY,
        priority: int = 10,
        ltp_row: dict[str, Any] | None = None,
        candle_row: dict[str, Any] | None = None,
    ) -> None:
        self.name = name
        self.ltp_row = ltp_row
        self.candle_row = candle_row
        self.source = MarketDataSource(name=name, kind=kind, priority=priority, health_status="OK")

    def get_ltp(self, symbols: list[str]) -> dict[str, Any]:
        if self.ltp_row is None:
            return {}
        return {symbol: {**self.ltp_row, "symbol": symbol, "source": self.name} for symbol in symbols}

    def get_candles(self, symbols: list[str], interval: str | None = None, lookback: int | None = None) -> dict[str, Any]:
        _ = interval, lookback
        if self.candle_row is None:
            return {}
        return {symbol: {**self.candle_row, "symbol": symbol, "source": self.name} for symbol in symbols}


class FailingProvider(MarketDataProvider):
    def __init__(self, name: str, *, kind: str = BACKUP, priority: int = 20) -> None:
        self.name = name
        self.source = MarketDataSource(name=name, kind=kind, priority=priority, health_status="OK")

    def get_ltp(self, symbols: list[str]) -> dict[str, Any]:
        _ = symbols
        raise RuntimeError("provider-wide outage")


class EmptyProviderWideFailure(MarketDataProvider):
    def __init__(self) -> None:
        self.source = MarketDataSource(
            name="zerodha",
            kind=BACKUP,
            priority=20,
            health_status="OK",
        )

    def get_ltp(self, symbols: list[str]) -> dict[str, Any]:
        _ = symbols
        self.source.health_status = "ZERODHA_RATE_LIMITED"
        return {}

    def get_candles(
        self,
        symbols: list[str],
        interval: str | None = None,
        lookback: int | None = None,
    ) -> dict[str, Any]:
        _ = symbols, interval, lookback
        self.source.health_status = "ZERODHA_RATE_LIMITED"
        return {}

    def get_candles(self, symbols: list[str], interval: str | None = None, lookback: int | None = None) -> dict[str, Any]:
        _ = symbols, interval, lookback
        raise RuntimeError("provider-wide outage")


def _router(*providers: MarketDataProvider, disagreement_bps: float = 50) -> MarketDataRouter:
    return MarketDataRouter(
        list(providers),
        ltp_ttl_seconds=60,
        candle_ttl_seconds=300,
        exit_ltp_ttl_seconds=15,
        disagreement_bps=disagreement_bps,
        required_candle_count=5,
    )


def _router_at(now: datetime, *providers: MarketDataProvider) -> MarketDataRouter:
    return MarketDataRouter(
        list(providers),
        ltp_ttl_seconds=60,
        candle_ttl_seconds=300,
        exit_ltp_ttl_seconds=15,
        required_candle_count=5,
        now_fn=lambda: now,
    )


def test_fetch_or_receive_only_ltp_cannot_authorize_normal_exit() -> None:
    now = datetime(2026, 7, 14, 5, 0, tzinfo=timezone.utc)
    provider = RawProvider(
        "dhan",
        ltp_row={
            "ltp": 100,
            "timestamp": (now - timedelta(seconds=1)).isoformat(),
            "fetched_at": now.isoformat(),
            "event_timestamp_source": "provider_fetch_time",
        },
        candle_row={"candles": []},
    )

    report = _router_at(now, provider).build_report(["RELIANCE"], include_candles=False)
    exit_quote = report.symbols[0].exit_quote

    assert exit_quote.use_allowed_for_normal_exit is False
    assert exit_quote.use_allowed_for_emergency_exit is False
    assert exit_quote.rejection_reason == "LTP_EVENT_TIMESTAMP_AMBIGUOUS"
    assert report.ready_for_exit_monitor_count == 0


def test_pre_entry_ltp_cannot_mark_open_position_protected() -> None:
    now = datetime(2026, 7, 14, 5, 0, tzinfo=timezone.utc)
    event = now - timedelta(seconds=2)
    opened = now - timedelta(seconds=1)
    provider = RawProvider(
        "dhan",
        ltp_row={
            "ltp": 100,
            "event_timestamp": event.isoformat(),
            "received_timestamp": now.isoformat(),
            "event_timestamp_source": "provider_event_time",
        },
    )
    report = _router_at(now, provider).build_report(["RELIANCE"], include_candles=False)

    protection = evaluate_open_position_protection(
        [
            {
                "symbol": "RELIANCE",
                "mode": "PAPER",
                "status": "OPEN",
                "opened_at": opened.isoformat(),
                "stop_loss": 99,
                "target": 105,
            }
        ],
        report,
        cfg=SimpleNamespace(monitor_ltp_soft_stale_seconds=5, monitor_ltp_hard_stale_seconds=15),
    )

    assert protection["status"] == "SOFT_STALE_REFRESH"
    assert protection["positions"][0]["action"] == "MONITOR_LTP_REFRESH"
    assert protection["positions"][0]["protection_level"] == "TEMPORARILY_UNPROTECTED"
    assert protection["positions"][0]["reason"] == "LTP_EVENT_BEFORE_POSITION_OPEN"


def test_duplicate_incomplete_future_candles_do_not_count_as_entry_ready() -> None:
    now = datetime(2026, 7, 14, 5, 0, tzinfo=timezone.utc)
    forming = now
    duplicate_incomplete = {
        "timestamp": forming.isoformat(),
        "interval": "5minute",
        "open": 100,
        "high": 101,
        "low": 99,
        "close": 100,
    }
    provider = RawProvider(
        "dhan",
        ltp_row={
            "ltp": 100,
            "event_timestamp": (now - timedelta(seconds=1)).isoformat(),
            "received_timestamp": now.isoformat(),
            "event_timestamp_source": "provider_event_time",
        },
        candle_row={"interval": "5minute", "candles": [dict(duplicate_incomplete) for _ in range(5)]},
    )

    report = _router_at(now, provider).build_report(["RELIANCE"])
    row = report.symbols[0]

    assert row.candles_fresh is False
    assert row.usable_for_entry is False
    assert row.candles.stale_reason == "CANDLES_NO_DISTINCT_COMPLETED_BARS"
    assert report.ready_for_entry_count == 0


def test_provider_wide_failure_records_one_incident_not_per_symbol() -> None:
    router = _router(FailingProvider("zerodha"))

    report = router.build_report(["RELIANCE", "INFY", "TCS"])
    observations = router._provider_intelligence_observations

    assert report.data_router_status == TRUE_EXTERNAL_PROVIDER_BLOCKER
    provider_wide = [obs for obs in observations if obs.symbol == "__PROVIDER_WIDE__"]
    per_symbol_failures = [
        obs
        for obs in observations
        if obs.provider_name == "zerodha" and obs.symbol != "__PROVIDER_WIDE__" and obs.error_class == "PROVIDER_EXCEPTION"
    ]
    assert len(provider_wide) == 2
    assert per_symbol_failures == []


def test_provider_wide_empty_status_records_one_incident_not_symbol_fanout() -> None:
    router = _router(EmptyProviderWideFailure())

    router.build_report(["RELIANCE", "INFY", "TCS"])
    observations = router._provider_intelligence_observations

    provider_wide = [obs for obs in observations if obs.symbol == "__PROVIDER_WIDE__"]
    per_symbol = [obs for obs in observations if obs.symbol != "__PROVIDER_WIDE__"]
    assert len(provider_wide) == 2
    assert per_symbol == []


def test_router_contract_exposes_per_symbol_freshness_fields() -> None:
    report = _router(StaticProvider("dhan", kind=PRIMARY, priority=10)).build_report(["RELIANCE"])
    row = report.symbols[0]
    payload = market_data_router_report_to_dict(report)["symbols"][0]

    assert row.ltp_fresh is True
    assert row.candle_fresh is True
    assert row.usable_for_entry is True
    assert row.usable_for_exit_monitor is True
    assert row.selected_ltp_source == "dhan"
    assert row.selected_candle_source == "dhan"
    assert row.provider_disagreement is False
    assert row.blocker is None
    assert payload["candle_fresh"] is True
    assert payload["candles_fresh"] is True


def test_both_providers_stale_reports_exact_external_provider_blocker() -> None:
    report = _router(
        StaticProvider("dhan", kind=PRIMARY, priority=10, ltp_age=600, candle_age=900),
        StaticProvider("backup", kind=BACKUP, priority=20, ltp_age=700, candle_age=1000),
    ).build_report(["RELIANCE"])

    assert report.data_router_status == TRUE_EXTERNAL_PROVIDER_BLOCKER
    assert TRUE_EXTERNAL_PROVIDER_BLOCKER in report.external_blockers
    assert report.ready_for_entry_count == 0
    assert report.fresh_ltp_count == 0
    assert report.fresh_candle_count == 0
    assert report.no_full_scan is True


def test_dhan_stale_without_backup_blocks_with_clear_blocker() -> None:
    report = _router(StaticProvider("dhan", kind=PRIMARY, priority=10, ltp_age=600, candle_age=900)).build_report(["RELIANCE"])

    assert report.data_router_status == TRUE_EXTERNAL_PROVIDER_BLOCKER
    assert TRUE_EXTERNAL_PROVIDER_BLOCKER in report.external_blockers
    assert report.ready_for_entry_count == 0
    assert report.fresh_ltp_count == 0
    assert "BACKUP_PROVIDER_NOT_CONFIGURED" in report.warnings
    assert report.provider_reliability_scorecard["ltp_stale_count"] == 1
    assert report.provider_reliability_scorecard["provider_reliability_status"] == PROVIDER_RELIABILITY_OK


def test_fresh_providers_that_disagree_too_much_block_entry() -> None:
    report = _router(
        StaticProvider("dhan", kind=PRIMARY, priority=10, ltp=100.0),
        StaticProvider("backup", kind=BACKUP, priority=20, ltp=102.0),
        disagreement_bps=50,
    ).build_report(["RELIANCE"])
    row = report.symbols[0]

    assert report.data_router_status == ROUTER_DISAGREEMENT
    assert report.provider_disagreement_count == 1
    assert row.provider_disagreement is True
    assert row.usable_for_entry is False
    assert row.blocker == PRICE_DISAGREEMENT_BLOCK_ENTRY


def test_provider_failure_increments_reliability_scorecard() -> None:
    scorecard = build_provider_reliability_scorecard(
        {
            "fresh_ltp_count": 0,
            "missing_ltp_count": 1,
            "stale_ltp_count": 0,
            "fresh_candle_count": 0,
            "missing_candle_count": 1,
            "stale_candle_count": 0,
            "next_action": "RUN_FINAL30_LTP_REFRESH",
            "provider_health": [
                {"name": "dhan", "kind": PRIMARY, "status": "AUTH_FAILED", "last_error": "token expired"},
            ],
            "selected_ltp_sources": {},
            "selected_candle_sources": {},
        }
    )

    assert scorecard["provider_auth_errors"] == 1
    assert scorecard["provider_reliability_status"] == PROVIDER_RELIABILITY_DEGRADED
    assert scorecard["provider_demoted_reason"] == "PROVIDER_AUTH_ERRORS"
    assert scorecard["final30_repair_events"] == 1


def test_repeated_stale_ltp_marks_provider_degraded() -> None:
    scorecard = build_provider_reliability_scorecard(
        {
            "fresh_ltp_count": 0,
            "missing_ltp_count": 0,
            "stale_ltp_count": 3,
            "fresh_candle_count": 3,
            "missing_candle_count": 0,
            "stale_candle_count": 0,
            "provider_health": [],
            "selected_ltp_sources": {},
            "selected_candle_sources": {},
        }
    )

    assert scorecard["provider_reliability_status"] == PROVIDER_RELIABILITY_DEGRADED
    assert scorecard["provider_demoted_reason"] == "REPEATED_STALE_LTP"


def test_backup_use_is_counted_in_provider_scorecard() -> None:
    report = _router(
        StaticProvider("dhan", kind=PRIMARY, priority=10, ltp_age=600, candle_age=1),
        StaticProvider("backup", kind=BACKUP, priority=20, ltp_age=1, candle_age=1),
    ).build_report(["RELIANCE"])

    assert report.symbols[0].selected_ltp_source == "backup"
    assert report.provider_reliability_scorecard["backup_used_count"] >= 1


def test_router_keeps_current_ready_zerodha_backup_eligible_after_old_low_score(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(storage, "DATA", tmp_path)
    record_provider_observations(
        [
            build_observation(
                provider_name="zerodha",
                data_type=LTP,
                symbol="RELIANCE",
                success=False,
                fresh=False,
                missing=True,
                error_code="PROVIDER_AUTH_FAILED",
                timestamp=datetime(2026, 7, 1, 5, 0, tzinfo=timezone.utc),
            ),
            *[
                build_observation(
                    provider_name="zerodha",
                    data_type=LTP,
                    symbol="RELIANCE",
                    success=False,
                    fresh=False,
                    missing=True,
                    timestamp=datetime(2026, 7, day, 5, 0, tzinfo=timezone.utc),
                )
                for day in (1, 1, 2, 2)
            ],
            build_observation(
                provider_name="zerodha",
                data_type=LTP,
                symbol="RELIANCE",
                success=True,
                fresh=True,
                timestamp=datetime(2026, 7, 8, 5, 0, tzinfo=timezone.utc),
            ),
            build_observation(
                provider_name="zerodha",
                data_type=CANDLE,
                symbol="RELIANCE",
                success=True,
                fresh=True,
                timestamp=datetime(2026, 7, 8, 5, 0, tzinfo=timezone.utc),
            ),
        ]
    )
    router = MarketDataRouter(
        [
            StaticProvider("dhan", kind=PRIMARY, priority=10, ltp_age=600, candle_age=1),
            StaticProvider("zerodha", kind=BACKUP, priority=20, ltp_age=1, candle_age=1),
        ],
        cfg=SimpleNamespace(provider_intelligence_min_observations=6, provider_intelligence_min_sessions=3),
        ltp_ttl_seconds=60,
        candle_ttl_seconds=300,
        exit_ltp_ttl_seconds=15,
        required_candle_count=5,
    )

    report = router.build_report(["RELIANCE"])
    summary = report.provider_intelligence_summary
    intelligence_report = summary["report"]
    zerodha_ltp = next(
        row for row in intelligence_report["provider_scores"]
        if row["provider_name"] == "zerodha" and row["data_type"] == LTP
    )

    assert report.symbols[0].selected_ltp_source == "zerodha"
    assert summary["recommended_operator_action"] != "DATA_PROVIDER_UNAVAILABLE"
    assert zerodha_ltp["recommended_role"] != "DISABLED"
    assert zerodha_ltp["low_score_is_historical_only"] is True
    assert zerodha_ltp["usable_for_router_now"] is True


def test_scorecard_is_advisory_unless_blocking_configured() -> None:
    report = {
        "fresh_ltp_count": 0,
        "missing_ltp_count": 0,
        "stale_ltp_count": 1,
        "fresh_candle_count": 1,
        "missing_candle_count": 0,
        "stale_candle_count": 0,
        "provider_health": [],
        "selected_ltp_sources": {},
        "selected_candle_sources": {},
    }
    advisory = build_provider_reliability_scorecard(
        report,
        cfg=SimpleNamespace(provider_reliability_stale_ltp_degrade_threshold=1, provider_reliability_blocking_enabled=False),
    )
    blocking = build_provider_reliability_scorecard(
        report,
        cfg=SimpleNamespace(provider_reliability_stale_ltp_degrade_threshold=1, provider_reliability_blocking_enabled=True),
    )

    assert advisory["provider_reliability_status"] == PROVIDER_RELIABILITY_DEGRADED
    assert advisory["advisory_only"] is True
    assert advisory["blocks_trading"] is False
    assert blocking["provider_reliability_status"] == PROVIDER_RELIABILITY_DEGRADED
    assert blocking["advisory_only"] is False
    assert blocking["blocks_trading"] is True
