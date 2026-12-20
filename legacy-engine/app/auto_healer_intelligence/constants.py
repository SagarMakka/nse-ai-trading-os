import os
from pathlib import Path

from app import storage

PACKAGE_NAME = "auto_healer_intelligence"
DIAGNOSTICS_VERSION = "1.0.0"


def _reports_root() -> Path:
    isolated = any(
        str(os.getenv(name, "")).strip().lower() in {"1", "true", "yes", "on"}
        for name in (storage.TEST_MODE_ENV, storage.ISOLATION_REQUIRED_ENV)
    )
    if isolated:
        return storage.get_state_root() / "reports" / "auto_healer_intelligence"
    return Path("reports") / "auto_healer_intelligence"


REPORTS_ROOT = _reports_root()

DOCTOR_LATEST_PATH = REPORTS_ROOT / "doctor_latest.json"
PLAN_LATEST_PATH = REPORTS_ROOT / "plan_latest.json"
DAILY_REVIEW_LATEST_PATH = REPORTS_ROOT / "daily_review_latest.json"
RECOVERY_JOURNAL_PATH = REPORTS_ROOT / "recovery_journal.jsonl"
INCIDENT_MEMORY_PATH = REPORTS_ROOT / "incident_memory.jsonl"

MIN_CONFIDENCE_TO_EXECUTE_DEFAULT = 0.80
MAX_ACTIONS_PER_CYCLE_DEFAULT = 2
COOLDOWN_SECONDS_DEFAULT = 60

DHAN_TOKEN_EXPIRING_SOON_SECONDS = 30 * 60

ACTIVE_TICK_STALE_SECONDS_DEFAULT = 2.0
CACHE_STALE_THRESHOLD_HOURS = 4
SYMBOL_MASTER_STALE_THRESHOLD_DAYS = 7
