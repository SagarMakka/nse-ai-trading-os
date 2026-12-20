from __future__ import annotations

from datetime import datetime
from typing import Any

from app.auto_healer_v2.config import HealerConfig
from app.auto_healer_v2.schemas import IssueType, NormalizedIssue
from app.auto_healer_v2.severity import Severity


BLOCKER_MAP = {
    "PROVIDER_WARMING_UP": IssueType.PROVIDER_WARMING_UP,
    "PROVIDER_NOT_READY": IssueType.PROVIDER_NOT_READY,
    "PROVIDER_STALE_CACHE": IssueType.PROVIDER_STALE_CACHE,
    "PROVIDER_STALE_CACHE_ONLY": IssueType.PROVIDER_STALE_CACHE,
    "PROVIDER_TOKEN_MISSING_OR_EXPIRED": IssueType.PROVIDER_TOKEN_MISSING_OR_EXPIRED,
    "FINAL30_MISSING": IssueType.FINAL30_MISSING,
    "FINAL30_COUNT_0_BLOCK_NEW_ENTRIES": IssueType.FINAL30_COUNT_ZERO,
    "FINAL30_MISSING_BLOCK_NEW_ENTRIES": IssueType.FINAL30_MISSING,
    "NO_VALIDATED_LOCK": IssueType.FINAL30_CURRENT_DAY_VALIDATION_REQUIRED,
    "FINAL30_STALE": IssueType.FINAL30_STALE,
    "FINAL30_INVALID": IssueType.FINAL30_INVALID,
    "CANONICAL_PAPER_SESSION_INACTIVE": IssueType.SESSION_CANONICAL_MISSING,
    "SESSION_TMUX_INACTIVE": IssueType.SESSION_TMUX_INACTIVE,
    "DUPLICATE_PAPER_SESSION_BLOCKED": IssueType.SESSION_DUPLICATE_DETECTED,
    "STATE_FILE_CORRUPT": IssueType.STATE_FILE_CORRUPT,
}


class IssueClassifier:
    def __init__(self, config: HealerConfig | None = None):
        self.config = config or HealerConfig.load()

    def classify(self, telemetry: dict[str, Any] | None = None, *, blockers: list[str] | None = None) -> list[NormalizedIssue]:
        telemetry = telemetry or {}
        raw = list(blockers if blockers is not None else telemetry.get("current_blockers") or [])
        raw.extend(self._derived_blockers(telemetry))
        today = datetime.now().strftime("%Y%m%d")
        issues: list[NormalizedIssue] = []
        seen: set[IssueType] = set()
        for item in raw:
            key = str(item).upper()
            issue_type = BLOCKER_MAP.get(key)
            if issue_type is None and key in IssueType.__members__:
                issue_type = IssueType[key]
            if issue_type is None:
                continue
            if issue_type == IssueType.SESSION_CANONICAL_MISSING and telemetry.get("market_open_trading_intended") is not True:
                continue
            if issue_type in seen:
                continue
            seen.add(issue_type)
            issues.append(
                NormalizedIssue(
                    issue_id=f"ISS-{today}-{len(issues) + 1:04d}",
                    issue_type=issue_type,
                    severity=self._severity(issue_type),
                    raw_blockers=[str(item)],
                    evidence={k: v for k, v in telemetry.items() if k != "secrets"},
                    detected_at=datetime.now(),
                    max_retries=self.config.max_retry_attempts,
                )
            )
        if self._reporting_contradiction(telemetry) and IssueType.REPORTING_CONTRADICTION not in seen:
            issues.append(
                NormalizedIssue(
                    issue_id=f"ISS-{today}-{len(issues) + 1:04d}",
                    issue_type=IssueType.REPORTING_CONTRADICTION,
                    severity=Severity.MINOR,
                    raw_blockers=["REPORTING_CONTRADICTION"],
                    evidence=telemetry,
                    detected_at=datetime.now(),
                    max_retries=self.config.max_retry_attempts,
                )
            )
        return issues

    def _derived_blockers(self, telemetry: dict[str, Any]) -> list[str]:
        out: list[str] = []
        provider = telemetry.get("provider") if isinstance(telemetry.get("provider"), dict) else {}
        final30 = telemetry.get("final30") if isinstance(telemetry.get("final30"), dict) else {}
        scanner = telemetry.get("scanner") if isinstance(telemetry.get("scanner"), dict) else {}
        risk = telemetry.get("risk") if isinstance(telemetry.get("risk"), dict) else {}
        if provider.get("provider_status") == "OK" and provider.get("provider_readiness_state") == "PROVIDER_WARMING_UP":
            out.append("REPORTING_CONTRADICTION")
        if provider.get("provider_status") == "PROVIDER_WARMING_UP" or provider.get("provider_readiness_state") == "PROVIDER_WARMING_UP":
            out.append("PROVIDER_WARMING_UP")
        if provider.get("provider_blocking_readiness") and int(provider.get("current_live_fresh_ltp_count") or provider.get("fresh_ltp_count") or 0) == 0:
            out.append("PROVIDER_FRESH_LTP_TOO_LOW")
        if final30.get("final30_is_target_day_lock") is False:
            out.append("FINAL30_CURRENT_DAY_VALIDATION_REQUIRED")
        if int(final30.get("final30_count") or final30.get("final_30_count") or 0) == 0 and final30.get("target_final30_locked") is False:
            out.append("FINAL30_MISSING")
        if int(scanner.get("fresh_ltp_count") or 0) == 0 and int(scanner.get("missing_ltp_count") or 0) > 0:
            out.append("SCANNER_MISSING_LTP_HIGH")
        if risk.get("sl_breach_detected") and not risk.get("breach_confirmed_by_live_price"):
            out.append("RISK_FALSE_POSITIVE_SL_BREACH")
        return out

    @staticmethod
    def _reporting_contradiction(t: dict[str, Any]) -> bool:
        blockers = t.get("current_blockers") or []
        if t.get("trading_status") == "READY_FOR_MARKET_OPEN" and blockers:
            return True
        provider = t.get("provider") if isinstance(t.get("provider"), dict) else {}
        if provider.get("provider_status") == "OK" and ("PROVIDER_WARMING_UP" in blockers or provider.get("provider_readiness_state") == "PROVIDER_WARMING_UP"):
            return True
        final30 = t.get("final30") if isinstance(t.get("final30"), dict) else {}
        return bool(final30.get("presented_as_target_lock") and final30.get("final30_is_target_day_lock") is False)

    @staticmethod
    def _severity(issue_type: IssueType) -> Severity:
        if issue_type in {IssueType.STATE_FILE_CORRUPT, IssueType.RISK_CONFIRMED_SL_BREACH, IssueType.RISK_PREVIOUS_SESSION_EXCESS_LOSS}:
            return Severity.CRITICAL
        if issue_type.name.startswith("SESSION_") or issue_type.name.startswith("FINAL30_") or issue_type in {IssueType.PROVIDER_WARMING_UP, IssueType.PROVIDER_NOT_READY, IssueType.PROVIDER_FRESH_LTP_TOO_LOW, IssueType.SCANNER_STALE_LTP_HIGH, IssueType.SCANNER_MISSING_LTP_HIGH}:
            return Severity.MAJOR
        return Severity.MINOR
