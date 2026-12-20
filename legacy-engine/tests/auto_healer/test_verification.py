from datetime import datetime

from app.auto_healer_v2.schemas import HealCycleReport
from app.auto_healer_v2.severity import HealingMode
from app.auto_healer_v2.verification import report_has_safety


def test_report_safety_verification():
    report = HealCycleReport(
        run_id="RUN-20260611-test",
        timestamp=datetime.now(),
        mode=HealingMode.SAFE_AUTONOMOUS,
        market_state="CLOSED",
        trading_date="2026-06-11",
        paper_safety_confirmed=True,
        live_order_enabled=False,
        allow_live_trading=False,
        issues_detected=[],
        severity_summary={},
        root_cause_clusters=[],
        actions_planned=[],
        actions_executed=[],
        actions_skipped=[],
        verifications=[],
        escalations=[],
        false_positive_filter_count=0,
        next_safe_command=None,
        limitations=[],
    )
    assert report_has_safety(report) is True
