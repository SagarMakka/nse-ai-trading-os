from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any

from app.market_data_router import BACKUP, PRIMARY, MarketDataProvider, MarketDataRouter, MarketDataSource
from app.startup_coordinator import RepairAction, StartupEvidence, StartupState, decide_startup_state
from app.trade_data_readiness import FINAL30_NOT_TRADE_READY, FINAL30_TRADE_DATA_READY, NO_DATA_READY_CANDIDATES, final30_trade_data_status


class StaticProvider(MarketDataProvider):
    def __init__(
        self,
        name: str,
        *,
        kind: str,
        priority: int,
        ltp_age: int = 1,
        candle_age: int = 1,
        ltp: float = 100.0,
    ) -> None:
        self.name = name
        self.ltp_age = ltp_age
        self.candle_age = candle_age
        self.ltp = ltp
        self.source = MarketDataSource(name=name, kind=kind, priority=priority, health_status="OK")

    def get_ltp(self, symbols: list[str]) -> dict[str, Any]:
        ts = datetime.now(timezone.utc) - timedelta(seconds=self.ltp_age)
        return {
            symbol: {
                "symbol": symbol,
                "ltp": self.ltp,
                "event_timestamp": ts.isoformat(),
                "received_timestamp": datetime.now(timezone.utc).isoformat(),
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
            for idx in range(5)
        ]
        return {symbol: {"symbol": symbol, "source": self.name, "interval": "1minute", "candles": candles} for symbol in symbols}


def _cfg() -> SimpleNamespace:
    return SimpleNamespace(
        trading_mode="PAPER",
        allow_live_trading=False,
        dhan_live_order_enabled=False,
        min_trade_ready_final30=1,
        min_trade_ready_candle_count=5,
    )


def _router_report(dhan_age: int, backup_age: int):
    router = MarketDataRouter(
        [
            StaticProvider("dhan", kind=PRIMARY, priority=10, ltp_age=dhan_age, candle_age=dhan_age),
            StaticProvider("backup", kind=BACKUP, priority=20, ltp_age=backup_age, candle_age=backup_age),
        ],
        ltp_ttl_seconds=60,
        candle_ttl_seconds=300,
        exit_ltp_ttl_seconds=15,
        required_candle_count=5,
    )
    return router.build_report(["RELIANCE"])


def test_final30_stale_dhan_ltp_fresh_backup_can_pass_trade_data_ready() -> None:
    report = _router_report(dhan_age=900, backup_age=1)

    out = final30_trade_data_status(
        ["RELIANCE"],
        _cfg(),
        security_map={"RELIANCE": "123"},
        allow_security_lookup=False,
        router_report=report,
    )

    assert out["final30_trade_data_status"] == FINAL30_TRADE_DATA_READY
    assert out["trade_data_ready_count"] == 1
    assert out["market_data_router"]["selected_ltp_sources"] == {"RELIANCE": "backup"}
    assert out["market_data_router"]["selected_candle_sources"] == {"RELIANCE": "backup"}


def test_final30_all_providers_stale_has_no_fake_readiness() -> None:
    report = _router_report(dhan_age=900, backup_age=1000)

    out = final30_trade_data_status(
        ["RELIANCE"],
        _cfg(),
        security_map={"RELIANCE": "123"},
        allow_security_lookup=False,
        router_report=report,
    )

    assert out["final30_trade_data_status"] == FINAL30_NOT_TRADE_READY
    assert out["exact_blocker"] == NO_DATA_READY_CANDIDATES
    assert out["trade_data_ready_count"] == 0
    assert out["market_data_router"]["fresh_ltp_count"] == 0
    assert out["market_data_router"]["no_full_scan"] is True


def test_startup_coordinator_consumes_router_report_for_repair_selection() -> None:
    symbols = ["RELIANCE", *[f"R21_5_ROUTER_{i:02d}" for i in range(29)]]
    evidence = StartupEvidence(
        trading_date="2026-07-06",
        market_phase="MARKET_OPEN",
        market_open=True,
        live_not_allowed=True,
        live_order_enabled=False,
        allow_live_trading=False,
        real_broker_order_path_called=False,
        credentials_printed=False,
        provider_status="OK",
        provider_readiness_state="CORE_DATA_READY",
        fresh_ltp_count=29,
        fresh_candle_count=30,
        final30_lock_status="LOCKED",
        final30_freshness_class="CURRENT",
        final30_source_mode="CURRENT_SNAPSHOT",
        final30_can_greenlight_today=True,
        final30_count=30,
        final30_symbols=symbols,
        trade_data_ready_count=0,
        threshold=20,
        trade_data_status="FINAL30_NOT_TRADE_READY",
        trade_data_blocker=NO_DATA_READY_CANDIDATES,
        market_data_router={
            "data_router_status": "ROUTER_PARTIAL",
            "next_action": "RUN_FINAL30_LTP_REFRESH",
            "fresh_ltp_count": 0,
            "stale_ltp_count": 1,
            "missing_ltp_count": 0,
            "fresh_candle_count": 30,
        },
    )

    decision = decide_startup_state(evidence)

    assert decision.state == StartupState.FINAL30_TRADE_DATA_REPAIR_REQUIRED
    assert decision.repair_action == RepairAction.RUN_FINAL30_LTP_REFRESH
    assert decision.next_action == "RUN_FINAL30_LTP_REFRESH"


def test_auto_healer_uses_router_specific_repair(monkeypatch, tmp_path) -> None:
    symbols = ["RELIANCE", *[f"R21_5_HEALER_{i:02d}" for i in range(29)]]
    from app import storage
    import app.auto_healer as healer

    monkeypatch.setattr(storage, "DATA", tmp_path)
    monkeypatch.setattr("app.recovery_playbooks.safety_blockers", lambda: [])
    monkeypatch.setattr("app.auto_healer.safety_blockers", lambda: [])
    router = {
        "data_router_status": "ROUTER_PARTIAL",
        "next_action": "RUN_FINAL30_LTP_REFRESH",
        "fresh_ltp_count": 0,
        "stale_ltp_count": 1,
        "missing_ltp_count": 0,
        "fresh_candle_count": 30,
        "missing_candle_count": 0,
        "stale_candle_count": 0,
        "no_full_scan": True,
    }
    telemetry = {
        "market_open": True,
        "day_state": "FINAL30_DATA_PARTIAL",
        "provider": {
            "provider_status": "OK",
            "provider_readiness_state": "CORE_DATA_READY",
            "fresh_ltp_count": 29,
            "fresh_candle_count": 30,
            "market_data_router": router,
        },
        "final30": {
            "final_30_lock_status": "LOCKED",
            "final_30_count": 30,
            "final_30_symbols": symbols,
            "final30_trade_data_status": "FINAL30_NOT_TRADE_READY",
            "trade_data_ready_count": 0,
            "min_trade_ready_final30": 20,
            "exact_blocker": NO_DATA_READY_CANDIDATES,
            "market_data_router": router,
        },
        "adaptive_universe": {"active_universe_count": 30},
        "session": {"canonical_paper_session_active": False, "legacy_sessions_detected": [], "duplicate_sessions_detected": False},
        "fast_monitor": {"monitor_blocking_new_entries": False, "fast_monitor_status": "NO_OPEN_POSITIONS"},
        "open_positions_count": 0,
        "paper_auto_approval": {"paper_auto_approval": "STOPPED"},
        "safety": {
            "LIVE_NOT_ALLOWED": True,
            "live_order_enabled": False,
            "allow_live_trading": False,
            "real_broker_order_path_called": False,
            "credentials_printed": False,
        },
    }

    out = healer.build_status(
        no_heal=True,
        telemetry=telemetry,
        paper_entry_gate={"safe": False, "blockers": [NO_DATA_READY_CANDIDATES]},
    )

    assert out["playbook_selected"] == "HEAL_FINAL30_TRADE_DATA_PARTIAL"
    assert out["startup_coordinator"]["repair_action"] == "RUN_FINAL30_LTP_REFRESH"
    assert out["next_data_action"] == "RUN_FINAL30_LTP_REFRESH"
    assert out["playbook_result"]["action"] == "RUN_FINAL30_LTP_REFRESH"


def test_paper_watch_displays_bounded_router_status() -> None:
    import scripts.paper_watch as watch

    text = watch.format_dashboard(
        {
            "current": {},
            "positions": {},
            "trades": {},
            "candidate": {},
            "scanner": {
                "final_30_count": 1,
                "router_status": "ROUTER_PARTIAL",
                "router_next_action": "RUN_FINAL30_LTP_REFRESH",
                "router_ready_for_entry_count": 0,
                "router_ready_for_exit_monitor_count": 1,
                "router_provider_disagreement_count": 0,
                "router_selected_ltp_sources": {"RELIANCE": "backup"},
                "router_selected_candle_sources": {"RELIANCE": "backup"},
            },
            "safety": {},
            "runtime": {},
            "learning": {},
            "auto_healer": {},
        }
    )

    assert "router_status: ROUTER_PARTIAL" in text
    assert "router_next_action: RUN_FINAL30_LTP_REFRESH" in text
    assert "router_selected_ltp_sources: RELIANCE=backup" in text
