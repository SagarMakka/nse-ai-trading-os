from app.auto_healer_v2.io import read_state, write_state
from app.auto_healer_v2.reporting_recovery import HealReportingContradiction


def test_ready_plus_active_blocker_becomes_ready_with_warnings(context_factory, tmp_path):
    path = tmp_path / "reporting.json"
    write_state(path, {"contradictions": ["READY_FOR_MARKET_OPEN + P1 blocker"]})
    ctx = context_factory(state_files={"reporting": path})
    assert HealReportingContradiction(5).execute(ctx).status == "SUCCESS"
    assert read_state(path, {})["trading_status"] != "READY_FOR_MARKET_OPEN"
