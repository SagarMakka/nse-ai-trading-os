from app.auto_healer_v2.issue_classifier import IssueClassifier
from app.auto_healer_v2.root_cause_engine import RootCauseEngine


def test_provider_plus_final30_blockers_become_current_day_not_ready(healer_config_safe):
    issues = IssueClassifier(healer_config_safe).classify(blockers=["PROVIDER_WARMING_UP", "FINAL30_COUNT_0_BLOCK_NEW_ENTRIES", "NO_VALIDATED_LOCK"])
    cluster = next(c for c in RootCauseEngine().cluster(issues) if c.root_cause == "CURRENT_DAY_VALIDATION_NOT_READY")
    assert cluster.action_sequence == ["HEAL_PROVIDER_WARMUP", "HEAL_SCANNER_STALE_OR_MISSING_DATA", "HEAL_FINAL30_CURRENT_DAY_LOCK"]


def test_provider_ok_with_warming_blocker_is_contradiction(healer_config_safe):
    issues = IssueClassifier(healer_config_safe).classify({"provider": {"provider_status": "OK"}, "current_blockers": ["PROVIDER_WARMING_UP"]})
    assert any(issue.issue_type.value == "REPORTING_CONTRADICTION" for issue in issues)
