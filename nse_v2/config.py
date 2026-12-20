import os
from dataclasses import dataclass
from pathlib import Path

from .types import FoundationError


@dataclass(frozen=True)
class Config:
    state_dir: Path
    event_interval: float = 0.1
    connect_delay: float = 0.0
    fake_failures: int = 0
    retry_limit: int = 5
    retry_base: float = 0.05
    retry_max: float = 1.0
    retry_window: float = 60.0
    event_retention: int = 256
    session_retention: int = 32
    log_bytes: int = 65_536
    log_backups: int = 3
    wal_bytes: int = 262_144
    db_max_pages: int | None = 512  # deprecated compatibility knob; never applied to SQLite
    disk_free_floor_bytes: int = 64 * 1024 * 1024
    provider: str = "fake"
    quote_max_age: float = 10.0
    universe: tuple[str, ...] = ("RELIANCE", "TCS", "INFY", "HDFCBANK", "ICICIBANK")
    test_controls: bool = False
    intelligence_mode: str = "SHADOW"
    intelligence_provider: str = "local_quant"
    intelligence_model: str = "local-quant-ridge-v1"
    intelligence_artifact_path: Path = Path("/var/lib/nse-v2/models/local-quant-ridge-v1.json")
    intelligence_timeout: float = 20.0
    intelligence_max_staleness: float = 30.0
    intelligence_max_calls: int = 78
    intelligence_max_retries: int = 1
    intelligence_cooldown_cycles: int = 3
    operation_mode: str = "OBSERVE"
    alpha_release_manifest_path: Path = Path("/etc/nse-v2/alpha_release_manifest.json")
    research_status_path: Path = Path("/etc/nse-v2/research_status.json")

    def __post_init__(self):
        root = self.state_dir.expanduser().resolve()
        legacy = Path("/root/nse-trading-engine")
        if root == legacy or legacy in root.parents:
            raise FoundationError("STATE_DIR_MUST_NOT_BE_LEGACY_REPOSITORY")
        if root == Path(root.anchor) or root == Path("/tmp"):
            raise FoundationError("STATE_DIR_MUST_BE_A_DEDICATED_DIRECTORY")
        if len(os.fsencode(root / "control.sock")) >= 104:
            raise FoundationError("STATE_DIR_TOO_LONG_FOR_LOCAL_SOCKET")
        object.__setattr__(self, "state_dir", root)
        if self.database.is_symlink():
            raise FoundationError("DATABASE_PATH_MUST_NOT_BE_A_SYMLINK")
        for name in ("event_interval", "retry_base", "retry_max", "retry_window"):
            value = getattr(self, name)
            if not 0.001 <= value <= 3600:
                raise FoundationError(f"INVALID_{name.upper()}")
        if not 0 <= self.connect_delay <= 30 or not 0 <= self.fake_failures <= 1000:
            raise FoundationError("INVALID_FAKE_PROVIDER_CONFIGURATION")
        if not 1 <= self.retry_limit <= 20 or self.retry_max < self.retry_base:
            raise FoundationError("INVALID_RETRY_POLICY")
        if not 4 <= self.event_retention <= 4096 or not 1 <= self.session_retention <= 128:
            raise FoundationError("INVALID_RETENTION")
        if not 1024 <= self.log_bytes <= 1_048_576 or not 1 <= self.log_backups <= 8:
            raise FoundationError("INVALID_LOG_LIMIT")
        if not 65_536 <= self.wal_bytes <= 4_194_304 or self.disk_free_floor_bytes < 0:
            raise FoundationError("INVALID_DATABASE_LIMIT")
        if self.db_max_pages is not None and self.db_max_pages < 64:
            raise FoundationError("INVALID_DATABASE_LIMIT")
        if self.provider not in {"fake", "dhan"} or not 0.1 <= self.quote_max_age <= 86_400:
            raise FoundationError("INVALID_MARKET_DATA_CONFIGURATION")
        if self.intelligence_mode not in {"SHADOW", "PAPER_AUTO"}:
            raise FoundationError("INVALID_INTELLIGENCE_MODE")
        if self.operation_mode not in {"OBSERVE", "REPLAY", "PAPER"}:
            raise FoundationError("INVALID_OPERATION_MODE")
        if self.alpha_release_manifest_path.is_symlink():
            raise FoundationError("ALPHA_RELEASE_MANIFEST_MUST_NOT_BE_SYMLINK")
        if self.research_status_path.is_symlink():
            raise FoundationError("RESEARCH_STATUS_MUST_NOT_BE_SYMLINK")
        if self.intelligence_provider not in {"fake", "local_quant"}:
            raise FoundationError("INVALID_INTELLIGENCE_PROVIDER")
        if not self.intelligence_model or "\n" in self.intelligence_model:
            raise FoundationError("INVALID_INTELLIGENCE_MODEL")
        if not 1 <= self.intelligence_timeout <= 120:
            raise FoundationError("INVALID_INTELLIGENCE_TIMEOUT")
        if not 1 <= self.intelligence_max_staleness <= 300:
            raise FoundationError("INVALID_INTELLIGENCE_STALENESS")
        if not 1 <= self.intelligence_max_calls <= 1000:
            raise FoundationError("INVALID_INTELLIGENCE_CALL_LIMIT")
        if not 0 <= self.intelligence_max_retries <= 2:
            raise FoundationError("INVALID_INTELLIGENCE_RETRIES")
        if not 1 <= self.intelligence_cooldown_cycles <= 20:
            raise FoundationError("INVALID_INTELLIGENCE_COOLDOWN")

    @classmethod
    def default_dir(cls) -> Path:
        if Path("/var/lib/nse-v2").exists():
            return Path("/var/lib/nse-v2")
        base = Path(os.environ.get("XDG_STATE_HOME", str(Path.home() / ".local/state")))
        return base / "nse-v2"

    @property
    def database(self) -> Path:
        return self.state_dir / "engine.sqlite"

    @property
    def lock(self) -> Path:
        return self.state_dir / "owner.lock"

    @property
    def socket(self) -> Path:
        return self.state_dir / "control.sock"
