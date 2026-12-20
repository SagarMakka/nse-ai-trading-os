import importlib.util
import json
import os
from datetime import datetime, date, time
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from nse_v5.dhan_packets import decode_subscription_request
from nse_v5.locking import exclusive_lock
from nse_v5.session import absolute_end_monotonic_ns, capture_phase, capture_should_stop, session_end


IST = ZoneInfo("Asia/Kolkata")


def test_old_21600_bug_is_reproduced():
    start_at_0900 = datetime(2026, 10, 15, 9, 0, tzinfo=IST)
    start_at_0915 = datetime(2026, 10, 15, 9, 15, tzinfo=IST)
    assert (start_at_0900.timestamp() + 21600) == datetime(2026, 10, 15, 15, 0, tzinfo=IST).timestamp()
    assert (start_at_0915.timestamp() + 21600) == datetime(2026, 10, 15, 15, 15, tzinfo=IST).timestamp()
    assert session_end(date(2026, 10, 15)).time() == time(15, 30)


def test_absolute_end_is_independent_of_preopen_start():
    end = absolute_end_monotonic_ns(
        date(2026, 10, 15),
        wall_now=datetime(2026, 10, 15, 9, 0, tzinfo=IST),
        monotonic_now_ns=1_000_000_000,
    )
    assert end == 1_000_000_000 + 23_400_000_000_000
    assert capture_phase(datetime(2026, 10, 15, 8, 45, tzinfo=IST)) == "PRE_OPEN"
    assert capture_phase(datetime(2026, 10, 15, 9, 15, tzinfo=IST)) == "ORDINARY"
    assert capture_phase(datetime(2026, 10, 15, 15, 30, tzinfo=IST)) == "CLOSE_BOUNDARY_REACHED"
    assert not capture_should_stop(date(2026, 10, 15), datetime(2026, 10, 15, 15, 29, 59, tzinfo=IST))
    assert capture_should_stop(date(2026, 10, 15), datetime(2026, 10, 15, 15, 30, tzinfo=IST))


@pytest.mark.skipif(os.name != "posix", reason="native singleton semantics certified on Linux target")
def test_duplicate_capture_lock_is_refused(tmp_path):
    path = tmp_path / "capture.lock"
    with exclusive_lock(path) as first:
        assert first is True
        with exclusive_lock(path) as second:
            assert second is False


def test_nifty_context_route_is_exact_and_read_only():
    program = json.loads(Path("config/v5_microstructure_program.json").read_text())
    context = program["context_subscriptions"]
    assert context == [{"name": "NIFTY 50", "exchange_segment": "IDX_I", "security_id": "13"}]
    payload = decode_subscription_request(request_code=21, segment="IDX_I", security_ids=["13"])
    assert payload == {
        "RequestCode": 21,
        "InstrumentCount": 1,
        "InstrumentList": [{"ExchangeSegment": "IDX_I", "SecurityId": "13"}],
    }


def test_prune_fails_closed_until_verified_marker(tmp_path):
    path = Path("scripts/v5_prune_verified_staging.py")
    spec = importlib.util.spec_from_file_location("v5_prune", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    session = tmp_path / "prospective" / "2026-10-15"
    (session / "canonical-v2").mkdir(parents=True)
    (session / "canonical-v2" / "FINALIZED").write_text("ok")
    (session / "capture-a").mkdir()
    with pytest.raises(ValueError, match="verification marker"):
        module.prune("2026-10-15", root=tmp_path / "prospective")
    (session / "BACKUP_VERIFIED_WINDOWS").write_text(
        json.dumps({"kind": "V5_BACKUP_VERIFIED", "session": "2026-10-15"})
    )
    result = module.prune("2026-10-15", root=tmp_path / "prospective")
    assert result["removed"] == ["capture-a"]
    assert (session / "canonical-v2" / "STAGING_PRUNED.json").exists()
