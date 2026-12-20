from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from scripts.paper_session_loop import _final30_entry_authority_ready


def authority(*, ready=29, minimum=20, count=30, unique=True, date=None):
    today = datetime.now(ZoneInfo("Asia/Kolkata")).date()

    if date is None:
        date = today.isoformat()

    if unique:
        symbols = [f"TEST{i:02d}" for i in range(count)]
    else:
        symbols = ["TEST"] * count

    return {
        "preflight": {
            "date": date,
            "final_30_lock_status": "LOCKED",
            "final_30_count": count,
            "final_30_symbols": symbols,
            "final30_trade_data_status": "FINAL30_TRADE_DATA_READY",
            "trade_data_ready_count": ready,
            "min_trade_ready_final30": minimum,
            "exact_blocker": None,
        }
    }


def test_exact30_above_threshold_is_authoritative():
    assert _final30_entry_authority_ready(
        authority(ready=29, minimum=20)
    ) is True


def test_below_threshold_fails_closed():
    assert _final30_entry_authority_ready(
        authority(ready=19, minimum=20)
    ) is False


def test_non_exact_membership_fails_closed():
    assert _final30_entry_authority_ready(
        authority(count=29, ready=29)
    ) is False


def test_duplicate_membership_fails_closed():
    assert _final30_entry_authority_ready(
        authority(unique=False)
    ) is False


def test_prior_day_membership_fails_closed():
    yesterday = (
        datetime.now(ZoneInfo("Asia/Kolkata")).date()
        - timedelta(days=1)
    ).isoformat()

    assert _final30_entry_authority_ready(
        authority(date=yesterday)
    ) is False
