from __future__ import annotations

from app.auto_healer_v2.final30_recovery import HealFinal30CurrentDayLock
from app.auto_healer_v2.provider_recovery import HealProviderWarmup, HealScannerStaleOrMissingData
from app.auto_healer_v2.reporting_recovery import HealReportingContradiction
from app.auto_healer_v2.risk_recovery import HealConfirmedSlBreach, HealFalsePositiveSlBreach
from app.auto_healer_v2.session_recovery import HealCanonicalSessionMissing, HealSessionCycleStuck
from app.auto_healer_v2.state_repair import HealCleanEodState, HealStateFileCorrupt


ACTION_CLASSES = {
    "HEAL_PROVIDER_WARMUP": HealProviderWarmup,
    "HEAL_FINAL30_CURRENT_DAY_LOCK": HealFinal30CurrentDayLock,
    "HEAL_SCANNER_STALE_OR_MISSING_DATA": HealScannerStaleOrMissingData,
    "HEAL_SESSION_CYCLE_STUCK": HealSessionCycleStuck,
    "HEAL_CANONICAL_SESSION_MISSING": HealCanonicalSessionMissing,
    "HEAL_FALSE_POSITIVE_SL_BREACH": HealFalsePositiveSlBreach,
    "HEAL_CONFIRMED_SL_BREACH": HealConfirmedSlBreach,
    "HEAL_CLEAN_EOD_STATE": HealCleanEodState,
    "HEAL_REPORTING_CONTRADICTION": HealReportingContradiction,
    "HEAL_STATE_FILE_CORRUPT": HealStateFileCorrupt,
}


def build_action(action_id: str, timeout_seconds: int):
    cls = ACTION_CLASSES[action_id]
    return cls(timeout_seconds)
