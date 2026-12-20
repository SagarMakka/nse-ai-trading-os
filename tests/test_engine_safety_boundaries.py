import json
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from nse_v2.calendar import CAS_EFFECTIVE_DATE, ExchangeClock, SessionState, session_state_for
from nse_v2.config import Config
from nse_v2.release_gate import REQUIRED_FIELDS, evaluate_alpha_release
from nse_v2.freshness import FreshnessState, classify_freshness


def test_release_gate_is_fail_closed_for_missing_malformed_and_unproven(tmp_path):
    missing = evaluate_alpha_release(tmp_path / "missing.json")
    assert missing["entry_allowed"] is False
    path = tmp_path / "release.json"
    path.write_text("{}", encoding="utf-8")
    assert evaluate_alpha_release(path)["reason"] == "MALFORMED_ALPHA_RELEASE"
    path.write_text(json.dumps({field: (False if field == "edge_proven" else "x" * 64) for field in REQUIRED_FIELDS}), encoding="utf-8")
    assert evaluate_alpha_release(path)["reason"] == "EDGE_NOT_PROVEN"


def test_release_gate_requires_one_sealed_release_and_all_hashes(tmp_path):
    path = tmp_path / "release.json"
    payload = {field: (True if field == "edge_proven" else "a" * 64) for field in REQUIRED_FIELDS}
    payload["sealed_unseal_count"] = 1
    path.write_text(json.dumps(payload), encoding="utf-8")
    assert evaluate_alpha_release(path)["entry_allowed"] is True


def test_cas_session_states_fail_closed_for_entries():
    assert session_state_for(datetime(2026, 8, 3, 9, 14), is_trading_day=True) == SessionState.PRE_OPEN
    assert session_state_for(datetime(2026, 8, 3, 10, 0), is_trading_day=True) == SessionState.CONTINUOUS
    assert session_state_for(datetime(2026, 8, 3, 15, 15), is_trading_day=True) == SessionState.CLOSING_AUCTION
    assert session_state_for(datetime(2026, 8, 3, 15, 35), is_trading_day=True) == SessionState.POST_MARKET
    assert session_state_for(datetime(2026, 8, 2, 10, 0), is_trading_day=False) == SessionState.CLOSED
    assert CAS_EFFECTIVE_DATE.isoformat() == "2026-08-03"


def test_exchange_clock_exposes_cas_state():
    snapshot = ExchangeClock(lambda: datetime(2026, 8, 3, 9, 45, tzinfo=ZoneInfo("Asia/Kolkata"))).snapshot()
    assert snapshot.session_state == SessionState.CONTINUOUS
    assert snapshot.continuous_entry_allowed is True
    auction = ExchangeClock(lambda: datetime(2026, 8, 3, 10, 0, tzinfo=ZoneInfo("Asia/Kolkata"))).snapshot()
    assert auction.cas_eligible is True


def test_config_rejects_invalid_operation_mode(tmp_path):
    try:
        Config(Path("C:/nse2-safety-state"), operation_mode="LIVE")
    except Exception as exc:
        assert "INVALID_OPERATION_MODE" in str(exc)
    else:
        raise AssertionError("LIVE mode must be rejected")


def test_freshness_contract_is_fail_closed():
    from datetime import datetime, timedelta, timezone
    now = datetime.now(timezone.utc)
    assert classify_freshness(None, now, 10) is FreshnessState.MISSING
    assert classify_freshness(now + timedelta(seconds=1), now, 10) is FreshnessState.FUTURE_TIMESTAMP
    assert classify_freshness(now - timedelta(seconds=11), now, 10) is FreshnessState.STALE
    assert classify_freshness(now, now, 10, session_valid=False) is FreshnessState.OUT_OF_SESSION
    assert classify_freshness(now, now, 10) is FreshnessState.CURRENT
