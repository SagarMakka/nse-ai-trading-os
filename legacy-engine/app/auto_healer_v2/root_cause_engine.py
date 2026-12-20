from __future__ import annotations

from app.auto_healer_v2.schemas import IssueType, NormalizedIssue, RootCauseCluster


class RootCauseEngine:
    def cluster(self, issues: list[NormalizedIssue]) -> list[RootCauseCluster]:
        by_type = {issue.issue_type for issue in issues}
        clusters: list[RootCauseCluster] = []

        def add(cluster_id: str, name: str, triggers: set[IssueType], actions: list[str], priority: int) -> None:
            contributing = [issue for issue in issues if issue.issue_type in triggers]
            if contributing:
                for issue in contributing:
                    issue.root_cause_cluster = cluster_id
                clusters.append(RootCauseCluster(cluster_id, name, contributing, actions, priority))

        add("ROOT-CONFIRMED_RISK_BREACH", "CONFIRMED_RISK_BREACH", {IssueType.RISK_CONFIRMED_SL_BREACH, IssueType.RISK_PREVIOUS_SESSION_EXCESS_LOSS}, ["HEAL_CONFIRMED_SL_BREACH"], 1)
        add("ROOT-STATE_CORRUPTION", "STATE_CORRUPTION", {IssueType.STATE_FILE_CORRUPT, IssueType.RUNTIME_ARTIFACT_STALE}, ["HEAL_STATE_FILE_CORRUPT"], 1)
        add("ROOT-SESSION_SUPERVISION_FAILURE", "SESSION_SUPERVISION_FAILURE", {IssueType.SESSION_CANONICAL_MISSING, IssueType.SESSION_TMUX_INACTIVE, IssueType.SESSION_CYCLE_STUCK, IssueType.SESSION_MONITOR_HEARTBEAT_STALE}, ["HEAL_SESSION_CYCLE_STUCK", "HEAL_CANONICAL_SESSION_MISSING"], 2)

        provider = {IssueType.PROVIDER_WARMING_UP, IssueType.PROVIDER_NOT_READY, IssueType.PROVIDER_STALE_CACHE, IssueType.PROVIDER_FRESH_LTP_TOO_LOW}
        final30 = {IssueType.FINAL30_MISSING, IssueType.FINAL30_COUNT_ZERO, IssueType.FINAL30_STALE, IssueType.FINAL30_CURRENT_DAY_VALIDATION_REQUIRED}
        if by_type & provider and by_type & final30:
            add("ROOT-CURRENT_DAY_VALIDATION_NOT_READY", "CURRENT_DAY_VALIDATION_NOT_READY", provider | final30, ["HEAL_PROVIDER_WARMUP", "HEAL_SCANNER_STALE_OR_MISSING_DATA", "HEAL_FINAL30_CURRENT_DAY_LOCK"], 2)
        else:
            add("ROOT-PROVIDER_ONLY_NOT_READY", "PROVIDER_ONLY_NOT_READY", provider | {IssueType.PROVIDER_FRESH_LTP_TOO_LOW, IssueType.PROVIDER_FRESH_CANDLE_TOO_LOW}, ["HEAL_PROVIDER_WARMUP"], 3)
            add("ROOT-FINAL30_ONLY_STALE", "FINAL30_ONLY_STALE", {IssueType.FINAL30_STALE, IssueType.FINAL30_INVALID, IssueType.FINAL30_PROGRESSIVE_LOCK_MISSING}, ["HEAL_FINAL30_CURRENT_DAY_LOCK"], 3)

        add("ROOT-SCANNER_DATA_GAP", "SCANNER_DATA_GAP", {IssueType.SCANNER_STALE_LTP_HIGH, IssueType.SCANNER_MISSING_LTP_HIGH, IssueType.SCANNER_RUNTIME_SCAN_ZERO, IssueType.SCANNER_NO_ELIGIBLE_SYMBOLS}, ["HEAL_SCANNER_STALE_OR_MISSING_DATA"], 3)
        add("ROOT-FALSE_POSITIVE_RISK", "FALSE_POSITIVE_RISK", {IssueType.RISK_FALSE_POSITIVE_SL_BREACH, IssueType.RISK_STALE_LOCK}, ["HEAL_FALSE_POSITIVE_SL_BREACH"], 3)
        add("ROOT-EOD_CLEANUP", "EOD_CLEANUP", {IssueType.RISK_EOD_RECONCILE_REQUIRED}, ["HEAL_CLEAN_EOD_STATE"], 3)
        add("ROOT-REPORTING_CONTRADICTION", "REPORTING_CONTRADICTION", {IssueType.REPORTING_CONTRADICTION}, ["HEAL_REPORTING_CONTRADICTION"], 3)
        return sorted(clusters, key=lambda c: c.priority)
