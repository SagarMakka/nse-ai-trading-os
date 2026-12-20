import os
from dataclasses import dataclass
from pathlib import Path
from dotenv import load_dotenv
from app.storage import read_json

ROOT = Path(__file__).resolve().parent.parent

def b(name, default=False):
    return str(os.getenv(name, str(default))).lower() in {"true", "1", "yes", "y", "on"}

def i(name, default):
    try:
        return int(os.getenv(name, default))
    except Exception:
        return default

def f(name, default):
    try:
        return float(os.getenv(name, default))
    except Exception:
        return default

@dataclass
class Config:
    trading_mode: str
    allow_live_trading: bool
    interval: int

    max_trades_per_day: int
    paper_max_trades_per_day: int
    max_open_positions: int
    paper_max_open_positions: int
    max_risk_per_trade: float
    max_daily_loss: float
    min_confidence: int
    min_rr: float

    symbols: list
    data_provider: str

    dhan_client_id: str
    dhan_access_token: str
    dhan_exchange_segment: str
    dhan_product_type: str
    dhan_order_type: str
    dhan_live_order_enabled: bool
    live_approval_code: str
    paper_auto_approval: bool
    paper_auto_approval_max_trades_per_day: int
    paper_auto_approval_max_open_positions: int
    paper_auto_approval_min_confidence: int
    paper_auto_approval_min_rr: float
    paper_auto_approval_allowed_strategies: list[str]
    paper_auto_approval_allowed_symbols: list[str]
    paper_auto_approval_block_if_decision_board_stale: bool
    paper_auto_approval_block_if_position_monitor_not_ready: bool
    data_warmup_mode: str
    data_warmup_core_symbols: list[str]
    data_warmup_max_symbols_startup: int
    data_warmup_full_universe_enabled: bool
    market_open_active_refresh_max_symbols: int
    min_core_eligible_symbols: int
    min_core_candle_ready_symbols: int
    candle_interval: str
    paper_scan_mode: str
    paper_scan_use_core_only: bool
    paper_scan_min_symbols: int
    paper_scan_max_symbols: int
    paper_scan_full_universe_enabled: bool
    paper_scan_rate_safe: bool
    paper_scan_core_symbols: list[str]
    nse_scanner_enabled: bool
    nse_scanner_final_count: int
    nse_scanner_stage1_max_symbols: int
    nse_scanner_stage2_max_symbols: int
    nse_scanner_min_price: float
    nse_scanner_max_price: float
    nse_scanner_min_turnover: float
    nse_scanner_max_spread_bps: float
    nse_scanner_min_candle_count: int
    nse_scanner_min_atr_pct: float
    nse_scanner_active_windows: str
    nse_scanner_slow_window: str
    nse_scanner_no_new_entry_after: str
    nse_no_new_entries_after_ist: str
    nse_force_exit_after_ist: str
    nse_market_close_ist: str
    eod_force_close_paper_positions: bool
    zerodha_market_data_enabled: bool
    zerodha_api_key: str
    zerodha_api_secret: str
    zerodha_access_token: str
    zerodha_redirect_url: str
    zerodha_provider_role: str
    zerodha_use_websocket: bool
    zerodha_use_rest_backup: bool
    zerodha_ltp_stale_seconds: int
    zerodha_candle_stale_seconds: int
    zerodha_candle_request_budget: int
    zerodha_ltp_min_interval_seconds: int
    zerodha_request_budget_per_minute: int
    zerodha_provider_cooldown_seconds: int
    zerodha_auth_callback_mode: str
    zerodha_public_redirect_url: str
    zerodha_auth_listen_host: str
    zerodha_auth_listen_port: int
    zerodha_auth_timeout_seconds: int
    zerodha_require_backup_ready: bool
    market_data_plane_enabled: bool
    market_data_plane_primary_provider: str
    market_data_plane_backup_provider: str
    market_data_plane_candidate_subscription_limit: int
    market_data_plane_provider_freshness_seconds: int
    market_data_plane_symbol_freshness_seconds: int
    market_data_plane_provider_health_check_interval_seconds: int
    market_data_plane_bootstrap_retry_limit: int
    market_data_plane_reconnect_backoff_seconds: int
    market_data_plane_resubscribe_retry_limit: int
    market_data_plane_failure_observation_seconds: int
    market_data_plane_consecutive_unhealthy_checks: int
    market_data_plane_recovery_healthy_seconds: int
    market_data_plane_minimum_lease_seconds: int
    market_data_plane_candle_boundary_preferred_switch: bool
    market_data_plane_emergency_immediate_failover: bool
    market_data_plane_provider_recovery_quarantine_seconds: int
    market_data_plane_divergence_threshold_bps: float
    market_data_plane_candle_finalization_grace_seconds: int
    market_data_plane_gap_repair_retry_limit: int
    market_data_plane_final30_freshness_sla_seconds: int
    market_data_plane_supervised_single_provider_degraded_allowed: bool
    market_data_plane_unattended_dual_provider_required: bool
    market_data_plane_raw_tape_retention_days: int
    market_data_plane_canonical_data_retention_days: int
    market_data_plane_provider_event_batch_size: int
    market_data_plane_min_trade_ready_final30: int
    market_data_plane_min_active_subscription_symbols: int
    market_data_plane_store_path: str

    def __repr__(self) -> str:
        fields = []
        sensitive = {
            "dhan_client_id",
            "dhan_access_token",
            "live_approval_code",
            "zerodha_api_secret",
            "zerodha_access_token",
        }
        for name in self.__dataclass_fields__:
            value = getattr(self, name)
            if name in sensitive:
                value = "***REDACTED***" if value else ""
            fields.append(f"{name}={value!r}")
        return f"{type(self).__name__}({', '.join(fields)})"

def reload_env_from_disk(override: bool = True) -> Path:
    if b("NSE_TEST_MODE", False):
        configured = os.getenv("NSE_TEST_ENV_FILE", "").strip()
        if not configured:
            raise RuntimeError("NSE_TEST_MODE requires NSE_TEST_ENV_FILE")
        source = Path(configured).resolve()
        if source == (ROOT / ".env").resolve():
            raise RuntimeError("pytest may not load the repository production .env")
    else:
        source = ROOT / ".env"
    try:
        load_dotenv(source, override=override)
    except Exception:
        # Keep runtime/test startup resilient when .env is unreadable.
        pass
    return source


def load_config(reload_env: bool = False):
    reload_env_from_disk(override=reload_env)
    mode_state = read_json("mode_state.json", {"TRADING_MODE": os.getenv("TRADING_MODE", "PAPER")})
    mode = str(mode_state.get("TRADING_MODE", "PAPER")).upper()
    if mode not in {"PAPER", "LIVE"}:
        mode = "PAPER"

    symbols = [s.strip().upper() for s in os.getenv("SYMBOLS", "RELIANCE,INFY").split(",") if s.strip()]

    return Config(
        trading_mode=mode,
        allow_live_trading=b("ALLOW_LIVE_TRADING", False),
        interval=i("ENGINE_INTERVAL_SECONDS", 60),

        max_trades_per_day=i("MAX_TRADES_PER_DAY", 3),
        paper_max_trades_per_day=i("PAPER_MAX_TRADES_PER_DAY", 10),
        max_open_positions=i("MAX_OPEN_POSITIONS", 1),
        paper_max_open_positions=i("PAPER_MAX_OPEN_POSITIONS", 10),
        max_risk_per_trade=f("MAX_RISK_PER_TRADE", 500),
        max_daily_loss=f("MAX_DAILY_LOSS", 1500),
        min_confidence=i("MIN_CONFIDENCE", 70),
        min_rr=f("MIN_RR", 1.2),

        symbols=symbols,
        data_provider=os.getenv("DATA_PROVIDER", "DEMO").strip().upper(),

        dhan_client_id=os.getenv("DHAN_CLIENT_ID", "").strip(),
        dhan_access_token=os.getenv("DHAN_ACCESS_TOKEN", "").strip(),
        dhan_exchange_segment=os.getenv("DHAN_EXCHANGE_SEGMENT", "NSE_EQ").strip(),
        dhan_product_type=os.getenv("DHAN_PRODUCT_TYPE", "INTRADAY").strip(),
        dhan_order_type=os.getenv("DHAN_ORDER_TYPE", "MARKET").strip(),
        dhan_live_order_enabled=b("DHAN_LIVE_ORDER_ENABLED", False),
        live_approval_code=os.getenv("LIVE_APPROVAL_CODE", "").strip(),
        paper_auto_approval=b("PAPER_AUTO_APPROVAL", False),
        paper_auto_approval_max_trades_per_day=i("PAPER_AUTO_APPROVAL_MAX_TRADES_PER_DAY", i("MAX_TRADES_PER_DAY", 3)),
        paper_auto_approval_max_open_positions=i("PAPER_AUTO_APPROVAL_MAX_OPEN_POSITIONS", i("MAX_OPEN_POSITIONS", 1)),
        paper_auto_approval_min_confidence=i("PAPER_AUTO_APPROVAL_MIN_CONFIDENCE", i("MIN_CONFIDENCE", 70)),
        paper_auto_approval_min_rr=f("PAPER_AUTO_APPROVAL_MIN_RR", f("MIN_RR", 1.2)),
        paper_auto_approval_allowed_strategies=[s.strip().upper() for s in os.getenv("PAPER_AUTO_APPROVAL_ALLOWED_STRATEGIES", "").split(",") if s.strip()],
        paper_auto_approval_allowed_symbols=[s.strip().upper() for s in os.getenv("PAPER_AUTO_APPROVAL_ALLOWED_SYMBOLS", "").split(",") if s.strip()],
        paper_auto_approval_block_if_decision_board_stale=b("PAPER_AUTO_APPROVAL_BLOCK_IF_DECISION_BOARD_STALE", True),
        paper_auto_approval_block_if_position_monitor_not_ready=b("PAPER_AUTO_APPROVAL_BLOCK_IF_POSITION_MONITOR_NOT_READY", True),
        data_warmup_mode=os.getenv("DATA_WARMUP_MODE", "CORE_FIRST").strip().upper(),
        data_warmup_core_symbols=[s.strip().upper() for s in os.getenv("DATA_WARMUP_CORE_SYMBOLS", "RELIANCE,INFY,HDFCBANK,ICICIBANK,SBIN,TCS").split(",") if s.strip()],
        data_warmup_max_symbols_startup=i("DATA_WARMUP_MAX_SYMBOLS_STARTUP", 6),
        data_warmup_full_universe_enabled=b("DATA_WARMUP_FULL_UNIVERSE_ENABLED", False),
        market_open_active_refresh_max_symbols=i("MARKET_OPEN_ACTIVE_REFRESH_MAX_SYMBOLS", 250),
        min_core_eligible_symbols=i("MIN_CORE_ELIGIBLE_SYMBOLS", 3),
        min_core_candle_ready_symbols=i("MIN_CORE_CANDLE_READY_SYMBOLS", 3),
        candle_interval=os.getenv("DHAN_CANDLE_INTERVAL", os.getenv("CANDLE_INTERVAL", "5minute")).strip(),
        paper_scan_mode=os.getenv("PAPER_SCAN_MODE", "DYNAMIC_LIQUIDITY_RANKED").strip().upper(),
        paper_scan_use_core_only=b("PAPER_SCAN_USE_CORE_ONLY", False),
        paper_scan_min_symbols=i("PAPER_SCAN_MIN_SYMBOLS", 15),
        paper_scan_max_symbols=i("PAPER_SCAN_MAX_SYMBOLS", 50),
        paper_scan_full_universe_enabled=b("PAPER_SCAN_FULL_UNIVERSE_ENABLED", False),
        paper_scan_rate_safe=b("PAPER_SCAN_RATE_SAFE", True),
        paper_scan_core_symbols=[s.strip().upper() for s in os.getenv("PAPER_SCAN_CORE_SYMBOLS", "RELIANCE,INFY,HDFCBANK,ICICIBANK,SBIN,TCS").split(",") if s.strip()],
        nse_scanner_enabled=b("NSE_SCANNER_ENABLED", True),
        nse_scanner_final_count=i("NSE_SCANNER_FINAL_COUNT", 30),
        nse_scanner_stage1_max_symbols=i("NSE_SCANNER_STAGE1_MAX_SYMBOLS", 300),
        nse_scanner_stage2_max_symbols=i("NSE_SCANNER_STAGE2_MAX_SYMBOLS", 100),
        nse_scanner_min_price=f("NSE_SCANNER_MIN_PRICE", 50),
        nse_scanner_max_price=f("NSE_SCANNER_MAX_PRICE", 5000),
        nse_scanner_min_turnover=f("NSE_SCANNER_MIN_TURNOVER", 1000000),
        nse_scanner_max_spread_bps=f("NSE_SCANNER_MAX_SPREAD_BPS", 40),
        nse_scanner_min_candle_count=i("NSE_SCANNER_MIN_CANDLE_COUNT", 3),
        nse_scanner_min_atr_pct=f("NSE_SCANNER_MIN_ATR_PCT", 0.25),
        nse_scanner_active_windows=os.getenv("NSE_SCANNER_ACTIVE_WINDOWS", "09:20-11:30,13:30-14:45").strip(),
        nse_scanner_slow_window=os.getenv("NSE_SCANNER_SLOW_WINDOW", "11:30-13:30").strip(),
        nse_scanner_no_new_entry_after=os.getenv("NSE_SCANNER_NO_NEW_ENTRY_AFTER", "14:45").strip(),
        nse_no_new_entries_after_ist=os.getenv("NSE_NO_NEW_ENTRIES_AFTER_IST", "15:10").strip(),
        nse_force_exit_after_ist=os.getenv("NSE_FORCE_EXIT_AFTER_IST", "15:20").strip(),
        nse_market_close_ist=os.getenv("NSE_MARKET_CLOSE_IST", "15:30").strip(),
        eod_force_close_paper_positions=b("EOD_FORCE_CLOSE_PAPER_POSITIONS", True),
        zerodha_market_data_enabled=b("ZERODHA_MARKET_DATA_ENABLED", False),
        zerodha_api_key=os.getenv("ZERODHA_API_KEY", "").strip(),
        zerodha_api_secret=os.getenv("ZERODHA_API_SECRET", "").strip(),
        zerodha_access_token=os.getenv("ZERODHA_ACCESS_TOKEN", "").strip(),
        zerodha_redirect_url=os.getenv("ZERODHA_REDIRECT_URL", "").strip(),
        zerodha_provider_role=os.getenv("ZERODHA_PROVIDER_ROLE", "backup").strip().lower(),
        zerodha_use_websocket=b("ZERODHA_USE_WEBSOCKET", True),
        zerodha_use_rest_backup=b("ZERODHA_USE_REST_BACKUP", True),
        zerodha_ltp_stale_seconds=i("ZERODHA_LTP_STALE_SECONDS", 5),
        zerodha_candle_stale_seconds=i("ZERODHA_CANDLE_STALE_SECONDS", 1800),
        zerodha_candle_request_budget=i("ZERODHA_CANDLE_REQUEST_BUDGET", 25),
        zerodha_ltp_min_interval_seconds=i("ZERODHA_LTP_MIN_INTERVAL_SECONDS", 1),
        zerodha_request_budget_per_minute=i("ZERODHA_REQUEST_BUDGET_PER_MINUTE", 30),
        zerodha_provider_cooldown_seconds=i("ZERODHA_PROVIDER_COOLDOWN_SECONDS", 60),
        zerodha_auth_callback_mode=os.getenv("ZERODHA_AUTH_CALLBACK_MODE", "auto").strip().lower(),
        zerodha_public_redirect_url=os.getenv("ZERODHA_PUBLIC_REDIRECT_URL", "").strip(),
        zerodha_auth_listen_host=os.getenv("ZERODHA_AUTH_LISTEN_HOST", "127.0.0.1").strip(),
        zerodha_auth_listen_port=i("ZERODHA_AUTH_LISTEN_PORT", 18765),
        zerodha_auth_timeout_seconds=i("ZERODHA_AUTH_TIMEOUT_SECONDS", 240),
        zerodha_require_backup_ready=b("ZERODHA_REQUIRE_BACKUP_READY", False),
        market_data_plane_enabled=b("MARKET_DATA_PLANE_ENABLED", True),
        market_data_plane_primary_provider=os.getenv("MARKET_DATA_PLANE_PRIMARY_PROVIDER", "DHAN").strip().upper(),
        market_data_plane_backup_provider=os.getenv("MARKET_DATA_PLANE_BACKUP_PROVIDER", "ZERODHA").strip().upper(),
        market_data_plane_candidate_subscription_limit=i("MARKET_DATA_PLANE_CANDIDATE_SUBSCRIPTION_LIMIT", 450),
        market_data_plane_provider_freshness_seconds=i("MARKET_DATA_PLANE_PROVIDER_FRESHNESS_SECONDS", 15),
        market_data_plane_symbol_freshness_seconds=i("MARKET_DATA_PLANE_SYMBOL_FRESHNESS_SECONDS", 20),
        market_data_plane_provider_health_check_interval_seconds=i("MARKET_DATA_PLANE_PROVIDER_HEALTH_CHECK_INTERVAL_SECONDS", 2),
        market_data_plane_bootstrap_retry_limit=i("MARKET_DATA_PLANE_BOOTSTRAP_RETRY_LIMIT", 2),
        market_data_plane_reconnect_backoff_seconds=i("MARKET_DATA_PLANE_RECONNECT_BACKOFF_SECONDS", 3),
        market_data_plane_resubscribe_retry_limit=i("MARKET_DATA_PLANE_RESUBSCRIBE_RETRY_LIMIT", 3),
        market_data_plane_failure_observation_seconds=i("MARKET_DATA_PLANE_FAILURE_OBSERVATION_SECONDS", 10),
        market_data_plane_consecutive_unhealthy_checks=i("MARKET_DATA_PLANE_CONSECUTIVE_UNHEALTHY_CHECKS", 2),
        market_data_plane_recovery_healthy_seconds=i("MARKET_DATA_PLANE_RECOVERY_HEALTHY_SECONDS", 30),
        market_data_plane_minimum_lease_seconds=i("MARKET_DATA_PLANE_MINIMUM_LEASE_SECONDS", 30),
        market_data_plane_candle_boundary_preferred_switch=b("MARKET_DATA_PLANE_CANDLE_BOUNDARY_PREFERRED_SWITCH", True),
        market_data_plane_emergency_immediate_failover=b("MARKET_DATA_PLANE_EMERGENCY_IMMEDIATE_FAILOVER", True),
        market_data_plane_provider_recovery_quarantine_seconds=i("MARKET_DATA_PLANE_PROVIDER_RECOVERY_QUARANTINE_SECONDS", 60),
        market_data_plane_divergence_threshold_bps=f("MARKET_DATA_PLANE_DIVERGENCE_THRESHOLD_BPS", 35.0),
        market_data_plane_candle_finalization_grace_seconds=i("MARKET_DATA_PLANE_CANDLE_FINALIZATION_GRACE_SECONDS", 5),
        market_data_plane_gap_repair_retry_limit=i("MARKET_DATA_PLANE_GAP_REPAIR_RETRY_LIMIT", 2),
        market_data_plane_final30_freshness_sla_seconds=i("MARKET_DATA_PLANE_FINAL30_FRESHNESS_SLA_SECONDS", 20),
        market_data_plane_supervised_single_provider_degraded_allowed=b("MARKET_DATA_PLANE_SUPERVISED_SINGLE_PROVIDER_DEGRADED_ALLOWED", True),
        market_data_plane_unattended_dual_provider_required=b("MARKET_DATA_PLANE_UNATTENDED_DUAL_PROVIDER_REQUIRED", True),
        market_data_plane_raw_tape_retention_days=i("MARKET_DATA_PLANE_RAW_TAPE_RETENTION_DAYS", 7),
        market_data_plane_canonical_data_retention_days=i("MARKET_DATA_PLANE_CANONICAL_DATA_RETENTION_DAYS", 14),
        market_data_plane_provider_event_batch_size=i("MARKET_DATA_PLANE_PROVIDER_EVENT_BATCH_SIZE", 250),
        market_data_plane_min_trade_ready_final30=i("MARKET_DATA_PLANE_MIN_TRADE_READY_FINAL30", 20),
        market_data_plane_min_active_subscription_symbols=i("MARKET_DATA_PLANE_MIN_ACTIVE_SUBSCRIPTION_SYMBOLS", 20),
        market_data_plane_store_path=os.getenv("MARKET_DATA_PLANE_STORE_PATH", "canonical_market_data.sqlite").strip(),
    )
