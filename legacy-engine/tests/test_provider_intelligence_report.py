from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace

from app import storage
from app.provider_intelligence import CANDLE, LTP, build_observation, record_provider_observations
from scripts import provider_intelligence_report, status_summary
from scripts import paper_watch


def test_provider_intelligence_report_human(monkeypatch, tmp_path, capsys) -> None:
    monkeypatch.setattr(storage, "DATA", tmp_path)
    record_provider_observations([
        build_observation(
            provider_name="dhan",
            data_type=LTP,
            symbol="RELIANCE",
            success=True,
            fresh=True,
            timestamp=datetime(2026, 7, 1, 5, 0, tzinfo=timezone.utc),
        )
    ])

    rc = provider_intelligence_report.main(["--human", "--sessions", "1"])
    out = capsys.readouterr().out

    assert rc == 0
    assert "PROVIDER INTELLIGENCE" in out
    assert "selected_ltp_provider" in out


def test_provider_intelligence_report_json(monkeypatch, tmp_path, capsys) -> None:
    monkeypatch.setattr(storage, "DATA", tmp_path)

    rc = provider_intelligence_report.main(["--json"])
    out = capsys.readouterr().out

    assert rc == 0
    assert "provider_scores" in out
    assert "advisory_only" in out


def test_provider_intelligence_report_separates_active_and_historical_incidents(monkeypatch, tmp_path, capsys) -> None:
    monkeypatch.setattr(storage, "DATA", tmp_path)
    record_provider_observations([
        build_observation(
            provider_name="zerodha",
            data_type=CANDLE,
            symbol="INFY",
            success=False,
            fresh=False,
            missing=True,
            error_code="PROVIDER_AUTH_FAILED",
            timestamp=datetime(2026, 7, 1, 5, 0, tzinfo=timezone.utc),
        ),
        build_observation(
            provider_name="zerodha",
            data_type=CANDLE,
            symbol="INFY",
            success=True,
            fresh=True,
            timestamp=datetime(2026, 7, 2, 5, 0, tzinfo=timezone.utc),
        ),
    ])

    rc = provider_intelligence_report.main(["--human", "--sessions", "5"])
    out = capsys.readouterr().out

    assert rc == 0
    assert "status: PROVIDER_INTELLIGENCE_RECOVERED" in out
    assert "provider_degraded_reason: -" in out
    assert "operational_availability: RECOVERED" in out
    assert "low_score_is_historical_only: false" in out
    assert "recommendation_basis:" in out
    assert "CURRENT ACTIVE INCIDENTS\n- none" in out
    assert "HISTORICAL INCIDENTS" in out
    assert "PROVIDER_AUTH_ERROR" in out
    assert "recovered=['PROVIDER_AUTH_ERROR']" in out


def test_paper_watch_displays_provider_intelligence_fields() -> None:
    snapshot = {
        "current": {"timestamp": "2026-07-06T10:00:00+00:00"},
        "positions": {"open_positions_count": 0, "max_open_positions": 10, "items": []},
        "trades": {},
        "candidate": {},
        "scanner": {
            "provider_readiness_state": "CORE_DATA_READY",
            "router_status": "ROUTER_READY",
            "router_ready_for_entry_count": 1,
            "router_ready_for_exit_monitor_count": 1,
            "final_30_count": 1,
            "router_selected_ltp_sources": {"RELIANCE": "zerodha"},
            "router_selected_candle_sources": {"RELIANCE": "zerodha"},
            "router_provider_disagreement_count": 0,
            "router_provider_reliability_status": "PROVIDER_RELIABILITY_OK",
            "router_provider_demoted_reason": None,
            "router_backup_used_count": 1,
            "provider_intelligence_status": "PROVIDER_INTELLIGENCE_OK",
            "provider_intelligence_selected_ltp": "zerodha",
            "provider_intelligence_selected_candle": "zerodha",
            "provider_intelligence_action": "USE_BACKUP_PROVIDER",
            "provider_intelligence_operational_availability": "READY",
            "provider_intelligence_low_score_historical_only": False,
            "provider_intelligence_usable_as_backup_now": True,
            "provider_intelligence_usable_for_router_now": True,
        },
        "safety": {
            "trading_mode": "PAPER",
            "live_not_allowed": True,
            "live_order_enabled": False,
            "allow_live_trading": False,
            "real_broker_order_path_called": False,
            "credentials_printed": False,
        },
        "runtime": {"session_closed_clean": False},
        "auto_healer": {},
        "paper_entry_gate_report": {"safe": False, "blockers": ["TEST_BLOCK"]},
        "paper_entry_allowed_safe": False,
        "paper_entry_allowed_blockers": ["TEST_BLOCK"],
    }

    text = paper_watch.format_live_monitor(snapshot)

    assert "Provider intelligence:" in text
    assert "USE_BACKUP_PROVIDER" in text


def test_status_summary_exposes_provider_intelligence(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(status_summary, "DATA", tmp_path)
    monkeypatch.setattr(storage, "DATA", tmp_path)
    storage.write_json("final_30_today.json", {
        "date": "2026-07-08",
        "final_30_lock_status": "LOCKED",
        "final_30_count": 1,
        "final_30_symbols": ["RELIANCE"],
    })
    storage.write_json("dhan_market_snapshot.json", {
        "provider_status": "OK",
        "provider_readiness_state": "CORE_DATA_READY",
        "fresh_ltp_count": 1,
        "fresh_candle_count": 1,
    })
    record_provider_observations([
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
    ])

    out = status_summary._router_status_summary(SimpleNamespace())

    assert out["provider_intelligence_status"] in {
        "PROVIDER_INTELLIGENCE_OK",
        "PROVIDER_INTELLIGENCE_OBSERVE",
        "PROVIDER_INTELLIGENCE_RECOVERED",
    }
    assert out["selected_ltp_provider"] == "zerodha"
    assert out["provider_intelligence_operational_availability"] in {"READY", "UNKNOWN"}
    assert out["provider_intelligence_action"] is not None
