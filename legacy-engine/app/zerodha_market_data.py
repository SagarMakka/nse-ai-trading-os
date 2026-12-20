from __future__ import annotations

import fcntl
import json
import os
import stat
import tempfile
import urllib.parse
import urllib.request
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from app import storage
from app.market_data_router import BACKUP, MarketDataProvider, MarketDataSource, ProviderHealth
from app.symbol_ltp_freshness import event_time_source_allowed
from app.zerodha_instruments import bare_symbol, lookup_zerodha_instrument_token, normalize_zerodha_symbol
from app.zerodha_ws_ltp import latest_zerodha_ws_ltp, zerodha_ws_health
from app.candle_evidence import candle_evidence


IST = ZoneInfo("Asia/Kolkata")
KITE_API_BASE = "https://api.kite.trade"
NSE_SESSION_OPEN = time(9, 15)
NSE_SESSION_CLOSE = time(15, 30)

ZERODHA_DISABLED = "ZERODHA_DISABLED"
ZERODHA_READY = "ZERODHA_READY"
ZERODHA_AUTH_REQUIRED = "ZERODHA_AUTH_REQUIRED"
ZERODHA_RATE_LIMITED = "ZERODHA_RATE_LIMITED"
ZERODHA_LTP_MISSING = "ZERODHA_LTP_MISSING"
ZERODHA_CANDLES_READY = "ZERODHA_CANDLES_READY"
ZERODHA_CANDLE_MISSING = "ZERODHA_CANDLE_MISSING"
ZERODHA_CANDLE_EMPTY = "ZERODHA_CANDLE_EMPTY"
ZERODHA_INSTRUMENT_TOKEN_MISSING = "ZERODHA_INSTRUMENT_TOKEN_MISSING"
ZERODHA_PROVIDER_ERROR = "ZERODHA_PROVIDER_ERROR"

ZERODHA_PROVIDER_BUDGET_FILE = "zerodha_provider_budget.json"
ZERODHA_PROVIDER_BUDGET_LOCK_FILE = "zerodha_provider_budget.lock"
ZERODHA_PROVIDER_BUDGET_SCHEMA_VERSION = 1
ZERODHA_PROVIDER_BUDGET_MAX_BYTES = 256 * 1024
_PROVIDER_WIDE_FAILURES = {
    ZERODHA_AUTH_REQUIRED,
    ZERODHA_RATE_LIMITED,
    ZERODHA_PROVIDER_ERROR,
}


class ZerodhaRequestBudgetExceeded(RuntimeError):
    """Raised before a request when the shared provider budget is unavailable."""


def _budget_unavailable() -> ZerodhaRequestBudgetExceeded:
    return ZerodhaRequestBudgetExceeded(
        "ZERODHA_RATE_LIMITED: shared provider budget unavailable"
    )


def _validate_budget_state(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise _budget_unavailable()
    if raw.get("schema_version") != ZERODHA_PROVIDER_BUDGET_SCHEMA_VERSION:
        raise _budget_unavailable()
    if raw.get("provider") != "ZERODHA":
        raise _budget_unavailable()
    if _parse_budget_timestamp(raw.get("updated_at_utc")) is None:
        raise _budget_unavailable()
    cooldown = raw.get("cooldown_until_utc")
    if cooldown not in {None, ""} and _parse_budget_timestamp(cooldown) is None:
        raise _budget_unavailable()
    requests = raw.get("requests")
    if not isinstance(requests, list) or len(requests) > 10_000:
        raise _budget_unavailable()
    for item in requests:
        if not isinstance(item, dict):
            raise _budget_unavailable()
        if str(item.get("request_kind") or "") not in {
            "LTP",
            "OHLC",
            "HISTORICAL",
        }:
            raise _budget_unavailable()
        if _parse_budget_timestamp(item.get("requested_at_utc")) is None:
            raise _budget_unavailable()
    if raw.get("last_provider_status") is not None and not isinstance(
        raw.get("last_provider_status"), str
    ):
        raise _budget_unavailable()
    return raw


def _read_budget_state(path: Path) -> dict[str, Any]:
    flags = os.O_RDONLY
    if hasattr(os, "O_CLOEXEC"):
        flags |= os.O_CLOEXEC
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    try:
        fd = os.open(path, flags)
    except FileNotFoundError:
        return {}
    except OSError as exc:
        raise _budget_unavailable() from exc
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_size > ZERODHA_PROVIDER_BUDGET_MAX_BYTES:
            raise _budget_unavailable()
        chunks: list[bytes] = []
        remaining = ZERODHA_PROVIDER_BUDGET_MAX_BYTES + 1
        while remaining > 0:
            chunk = os.read(fd, min(65_536, remaining))
            if not chunk:
                break
            chunks.append(chunk)
            remaining -= len(chunk)
        payload = b"".join(chunks)
        if len(payload) > ZERODHA_PROVIDER_BUDGET_MAX_BYTES:
            raise _budget_unavailable()
        try:
            raw = json.loads(payload.decode("utf-8"))
        except (UnicodeError, ValueError, TypeError) as exc:
            raise _budget_unavailable() from exc
        return _validate_budget_state(raw)
    finally:
        os.close(fd)


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _cfg_bool(cfg: Any | None, attr: str, env_name: str, default: bool) -> bool:
    value = getattr(cfg, attr, None) if cfg is not None else None
    if value is None:
        value = os.getenv(env_name, str(default))
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in {"1", "true", "yes", "y", "on"}


def _cfg_int(cfg: Any | None, attr: str, env_name: str, default: int) -> int:
    value = getattr(cfg, attr, None) if cfg is not None else None
    if value is None:
        value = os.getenv(env_name, str(default))
    try:
        return int(value)
    except Exception:
        return default


def _cfg_str(cfg: Any | None, attr: str, env_name: str, default: str = "") -> str:
    value = getattr(cfg, attr, None) if cfg is not None else None
    if value is None:
        value = os.getenv(env_name, default)
    return str(value or "").strip()


def zerodha_market_data_enabled(cfg: Any | None = None) -> bool:
    return _cfg_bool(cfg, "zerodha_market_data_enabled", "ZERODHA_MARKET_DATA_ENABLED", False)


def zerodha_credentials(cfg: Any | None = None) -> dict[str, str]:
    return {
        "api_key": _cfg_str(cfg, "zerodha_api_key", "ZERODHA_API_KEY"),
        "api_secret": _cfg_str(cfg, "zerodha_api_secret", "ZERODHA_API_SECRET"),
        "access_token": _cfg_str(cfg, "zerodha_access_token", "ZERODHA_ACCESS_TOKEN"),
        "redirect_url": _cfg_str(cfg, "zerodha_redirect_url", "ZERODHA_REDIRECT_URL"),
    }


def _as_float(value: Any) -> float | None:
    try:
        if value in {None, ""}:
            return None
        return float(value)
    except Exception:
        return None


def _parse_kite_ts(raw: Any) -> datetime | None:
    if isinstance(raw, datetime):
        return raw.astimezone(timezone.utc) if raw.tzinfo else raw.replace(tzinfo=IST).astimezone(timezone.utc)
    if raw in {None, ""}:
        return None
    text = str(raw).strip()
    if len(text) >= 5 and (text[-5] in {"+", "-"}) and text[-3] != ":":
        text = f"{text[:-2]}:{text[-2:]}"
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=IST)
        return parsed.astimezone(timezone.utc)
    except Exception:
        return None


def _usable_websocket_event_row(row: Any, *, now: datetime) -> bool:
    if not isinstance(row, dict):
        return False
    event = _parse_kite_ts(row.get("event_timestamp"))
    received = _parse_kite_ts(row.get("received_timestamp"))
    if event is None or received is None:
        return False
    now_utc = now.astimezone(timezone.utc)
    return bool(
        str(row.get("raw_provider_status") or "") == "ZERODHA_WS_LTP"
        and event_time_source_allowed(row.get("event_timestamp_source"))
        and not bool(row.get("event_timestamp_ambiguous"))
        and event.astimezone(IST).date() == now_utc.astimezone(IST).date()
        and event <= now_utc
        and received <= now_utc
        and received >= event
    )


def _kite_get_json(
    path: str,
    *,
    params: list[tuple[str, str]] | None = None,
    api_key: str,
    access_token: str,
    timeout: int = 10,
) -> dict[str, Any]:
    query = urllib.parse.urlencode(params or [])
    url = f"{KITE_API_BASE}{path}"
    if query:
        url = f"{url}?{query}"
    request = urllib.request.Request(
        url,
        headers={
            "Authorization": f"token {api_key}:{access_token}",
            "X-Kite-Version": "3",
        },
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        payload = response.read().decode("utf-8")
    data = json.loads(payload)
    return data if isinstance(data, dict) else {}


def _map_error(exc: Exception) -> str:
    text = str(exc).upper()
    if any(term in text for term in ("403", "401", "AUTH", "TOKEN", "SESSION", "EXPIRED")):
        return ZERODHA_AUTH_REQUIRED
    if any(term in text for term in ("429", "RATE", "THROTTLE", "LIMIT")):
        return ZERODHA_RATE_LIMITED
    return ZERODHA_PROVIDER_ERROR


def _fsync_directory(path: Path) -> None:
    directory_fd = os.open(path, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
    try:
        os.fsync(directory_fd)
    finally:
        os.close(directory_fd)


def _atomic_write_budget(path: Path, payload: dict[str, Any]) -> None:
    storage.assert_state_write_allowed(path)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    encoded = json.dumps(payload, indent=2, sort_keys=True, default=str) + "\n"
    json.loads(encoded)
    fd, temp_name = tempfile.mkstemp(
        prefix=f".{path.name}.",
        suffix=".tmp",
        dir=str(path.parent),
    )
    temp_path = Path(temp_name)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(encoded)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_path, path)
        os.chmod(path, 0o600)
        _fsync_directory(path.parent)
    finally:
        if temp_path.exists():
            temp_path.unlink()


def _parse_budget_timestamp(value: Any) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            return parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)
    except Exception:
        return None


class ZerodhaMarketDataProvider(MarketDataProvider):
    name = "zerodha"

    def __init__(
        self,
        cfg: Any | None = None,
        *,
        enabled: bool | None = None,
        priority: int = 85,
        http_get_json: Any | None = None,
        now_fn: Any | None = None,
    ) -> None:
        self.cfg = cfg
        self.enabled = zerodha_market_data_enabled(cfg) if enabled is None else bool(enabled)
        self.api_key = _cfg_str(cfg, "zerodha_api_key", "ZERODHA_API_KEY")
        self.access_token = _cfg_str(cfg, "zerodha_access_token", "ZERODHA_ACCESS_TOKEN")
        self.use_websocket = _cfg_bool(cfg, "zerodha_use_websocket", "ZERODHA_USE_WEBSOCKET", True)
        self.use_rest_backup = _cfg_bool(cfg, "zerodha_use_rest_backup", "ZERODHA_USE_REST_BACKUP", True)
        self.ltp_stale_seconds = max(1, _cfg_int(cfg, "zerodha_ltp_stale_seconds", "ZERODHA_LTP_STALE_SECONDS", 5))
        self.candle_stale_seconds = max(60, _cfg_int(cfg, "zerodha_candle_stale_seconds", "ZERODHA_CANDLE_STALE_SECONDS", 1800))
        self.candle_request_budget = max(1, _cfg_int(cfg, "zerodha_candle_request_budget", "ZERODHA_CANDLE_REQUEST_BUDGET", 25))
        self.ltp_min_interval_seconds = max(
            0,
            _cfg_int(
                cfg,
                "zerodha_ltp_min_interval_seconds",
                "ZERODHA_LTP_MIN_INTERVAL_SECONDS",
                1,
            ),
        )
        self.request_budget_per_minute = max(
            1,
            _cfg_int(
                cfg,
                "zerodha_request_budget_per_minute",
                "ZERODHA_REQUEST_BUDGET_PER_MINUTE",
                30,
            ),
        )
        self.provider_cooldown_seconds = max(
            1,
            _cfg_int(
                cfg,
                "zerodha_provider_cooldown_seconds",
                "ZERODHA_PROVIDER_COOLDOWN_SECONDS",
                60,
            ),
        )
        self._http_get_json = http_get_json or _kite_get_json
        self._now_fn = now_fn or _utc_now
        self.source = MarketDataSource(
            name=self.name,
            kind=BACKUP,
            priority=priority,
            enabled=self.enabled,
            supports_ltp=True,
            supports_candles=True,
            supports_streaming=self.use_websocket,
            health_status="ENABLED" if self.enabled else ZERODHA_DISABLED,
        )
        self._last_status = self.source.health_status
        self._last_error: str | None = None
        self._last_success_at: str | None = None

    def _now(self) -> datetime:
        return self._now_fn()

    def _record(self, status: str, *, error: Any = None, success: bool = False) -> None:
        self._last_status = status
        self._last_error = str(error)[:180] if error else None
        if success:
            self._last_success_at = self._now().isoformat()
        self.source.health_status = status
        self.source.last_error = self._last_error
        self.source.last_success_at = self._last_success_at

    def _auth_ready(self) -> bool:
        if not self.enabled:
            self._record(ZERODHA_DISABLED)
            return False
        if not self.api_key or not self.access_token:
            self._record(ZERODHA_AUTH_REQUIRED, error="api_key_or_access_token_missing")
            return False
        return True

    def _budget_paths(self) -> tuple[Path, Path]:
        root = storage.get_state_root()
        return (
            root / ZERODHA_PROVIDER_BUDGET_FILE,
            root / ".locks" / ZERODHA_PROVIDER_BUDGET_LOCK_FILE,
        )

    def _mutate_shared_budget(self, mutator: Any) -> Any:
        budget_path, lock_path = self._budget_paths()
        for path in (budget_path.parent, budget_path, lock_path.parent, lock_path):
            storage.assert_state_write_allowed(path)
        if budget_path.is_symlink() or lock_path.is_symlink() or lock_path.parent.is_symlink():
            raise _budget_unavailable()
        budget_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        lock_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        if not lock_path.parent.is_dir() or lock_path.parent.is_symlink():
            raise _budget_unavailable()
        os.chmod(lock_path.parent, 0o700)
        flags = os.O_CREAT | os.O_RDWR
        if hasattr(os, "O_CLOEXEC"):
            flags |= os.O_CLOEXEC
        if hasattr(os, "O_NOFOLLOW"):
            flags |= os.O_NOFOLLOW
        try:
            lock_fd = os.open(lock_path, flags, 0o600)
        except OSError as exc:
            raise _budget_unavailable() from exc
        try:
            if not stat.S_ISREG(os.fstat(lock_fd).st_mode):
                raise _budget_unavailable()
            os.fchmod(lock_fd, 0o600)
            fcntl.flock(lock_fd, fcntl.LOCK_EX)
            state = _read_budget_state(budget_path)
            result = mutator(state)
            _atomic_write_budget(budget_path, state)
            return result
        finally:
            try:
                fcntl.flock(lock_fd, fcntl.LOCK_UN)
            finally:
                os.close(lock_fd)

    def _reserve_request(self, request_kind: str) -> None:
        now = self._now().astimezone(timezone.utc)

        def reserve(state: dict[str, Any]) -> None:
            cutoff = now - timedelta(minutes=1)
            recent: list[dict[str, str]] = []
            for item in state.get("requests", []):
                if not isinstance(item, dict):
                    continue
                requested_at = _parse_budget_timestamp(item.get("requested_at_utc"))
                if requested_at is None or requested_at < cutoff:
                    continue
                recent.append(
                    {
                        "request_kind": str(item.get("request_kind") or "UNKNOWN")[:32],
                        "requested_at_utc": requested_at.isoformat(),
                    }
                )

            cooldown_until = _parse_budget_timestamp(state.get("cooldown_until_utc"))
            if cooldown_until is not None and now < cooldown_until:
                raise ZerodhaRequestBudgetExceeded(
                    "ZERODHA_RATE_LIMITED: shared provider cooldown active"
                )

            if request_kind == "LTP" and self.ltp_min_interval_seconds:
                ltp_times = [
                    _parse_budget_timestamp(item.get("requested_at_utc"))
                    for item in recent
                    if item.get("request_kind") == "LTP"
                ]
                last_ltp = max((value for value in ltp_times if value is not None), default=None)
                if last_ltp is not None and (now - last_ltp).total_seconds() < self.ltp_min_interval_seconds:
                    raise ZerodhaRequestBudgetExceeded(
                        "ZERODHA_RATE_LIMITED: shared LTP minimum interval active"
                    )

            if len(recent) >= self.request_budget_per_minute:
                raise ZerodhaRequestBudgetExceeded(
                    "ZERODHA_RATE_LIMITED: shared minute request budget exhausted"
                )

            recent.append(
                {
                    "request_kind": request_kind,
                    "requested_at_utc": now.isoformat(),
                }
            )
            last_provider_status = str(state.get("last_provider_status") or "")
            state.clear()
            state.update(
                {
                    "schema_version": ZERODHA_PROVIDER_BUDGET_SCHEMA_VERSION,
                    "provider": "ZERODHA",
                    "updated_at_utc": now.isoformat(),
                    "cooldown_until_utc": (
                        cooldown_until.isoformat()
                        if cooldown_until is not None and cooldown_until > now
                        else None
                    ),
                    "last_provider_status": last_provider_status,
                    "requests": recent,
                }
            )

        self._mutate_shared_budget(reserve)

    def _record_provider_cooldown(self, status: str) -> None:
        if status not in _PROVIDER_WIDE_FAILURES:
            return
        now = self._now().astimezone(timezone.utc)

        def record(state: dict[str, Any]) -> None:
            state.update(
                {
                    "schema_version": ZERODHA_PROVIDER_BUDGET_SCHEMA_VERSION,
                    "provider": "ZERODHA",
                    "updated_at_utc": now.isoformat(),
                    "last_provider_status": status,
                    "cooldown_until_utc": (
                        now + timedelta(seconds=self.provider_cooldown_seconds)
                    ).isoformat(),
                }
            )
            if not isinstance(state.get("requests"), list):
                state["requests"] = []

        try:
            self._mutate_shared_budget(record)
        except Exception:
            # The original provider failure remains authoritative. Budget-state
            # persistence must never turn it into a fabricated success.
            return

    def _get_json(self, path: str, params: list[tuple[str, str]] | None = None) -> dict[str, Any]:
        request_kind = (
            "LTP"
            if path == "/quote/ltp"
            else "OHLC"
            if path == "/quote/ohlc"
            else "HISTORICAL"
        )
        self._reserve_request(request_kind)
        try:
            return self._http_get_json(
                path,
                params=params,
                api_key=self.api_key,
                access_token=self.access_token,
                timeout=10,
            )
        except ZerodhaRequestBudgetExceeded:
            raise
        except Exception as exc:
            self._record_provider_cooldown(_map_error(exc))
            raise

    def _quote_params(self, symbols: list[str]) -> list[tuple[str, str]]:
        return [("i", normalize_zerodha_symbol(symbol)) for symbol in symbols if bare_symbol(symbol)]

    def get_ltp(self, symbols: list[str]) -> dict[str, Any]:
        normalized = [bare_symbol(symbol) for symbol in symbols if bare_symbol(symbol)]
        if not self.enabled:
            self._record(ZERODHA_DISABLED)
            return {}
        out: dict[str, Any] = {}
        if self.use_websocket:
            ws_rows = latest_zerodha_ws_ltp(normalized, stale_seconds=self.ltp_stale_seconds, now=self._now())
            out.update(ws_rows)
            if ws_rows:
                health = zerodha_ws_health(stale_seconds=self.ltp_stale_seconds, now=self._now())
                if health.get("status") == "ZERODHA_WS_READY":
                    self._record("ZERODHA_WS_READY", success=True)
                else:
                    self._record(str(health.get("status") or "ZERODHA_WS_STALE"))
        fresh_ws_symbols = {
            symbol
            for symbol, row in out.items()
            if _usable_websocket_event_row(row, now=self._now())
        }
        rest_symbols = [symbol for symbol in normalized if symbol not in fresh_ws_symbols]
        if not rest_symbols or not self.use_rest_backup:
            if out:
                return out
            if not self._auth_ready():
                return {}
            self._record(ZERODHA_LTP_MISSING, error="rest_backup_disabled_or_ws_empty")
            return {}
        if not self._auth_ready():
            return out
        try:
            payload = self._get_json("/quote/ltp", self._quote_params(rest_symbols))
            data = payload.get("data") if isinstance(payload.get("data"), dict) else {}
            fetched_at = self._now().isoformat()
            returned = 0
            for symbol in rest_symbols:
                key = normalize_zerodha_symbol(symbol)
                row = data.get(key) if isinstance(data.get(key), dict) else {}
                price = _as_float(row.get("last_price") or row.get("ltp"))
                if price is None:
                    continue
                explicit_event_ts = _parse_kite_ts(
                    row.get("event_timestamp")
                    or row.get("event_time")
                    or row.get("last_trade_time")
                    or row.get("last_traded_time")
                    or row.get("exchange_timestamp")
                )
                event_ts = explicit_event_ts.isoformat() if explicit_event_ts else None
                out[symbol] = {
                    "symbol": symbol,
                    "ltp": price,
                    "event_timestamp": event_ts,
                    "received_timestamp": fetched_at,
                    "fetched_timestamp": fetched_at,
                    "timestamp": event_ts,
                    "evidence_type": "LTP",
                    "event_timestamp_source": "PROVIDER_EVENT_TIME" if explicit_event_ts else "MISSING_EVENT_TIME_SOURCE",
                    "event_timestamp_ambiguous": explicit_event_ts is None,
                    "source": self.source.name,
                    "security_id": str(row.get("instrument_token") or ""),
                    "raw_provider_status": ZERODHA_READY,
                }
                returned += 1
            self._record(ZERODHA_READY if returned else ZERODHA_LTP_MISSING, success=bool(returned))
            return out
        except Exception as exc:
            self._record(_map_error(exc), error=type(exc).__name__)
            return out

    def get_ohlc(self, symbols: list[str]) -> dict[str, Any]:
        normalized = [bare_symbol(symbol) for symbol in symbols if bare_symbol(symbol)]
        if not self._auth_ready() or not self.use_rest_backup:
            return {}
        try:
            payload = self._get_json("/quote/ohlc", self._quote_params(normalized))
            data = payload.get("data") if isinstance(payload.get("data"), dict) else {}
            fetched_at = self._now().isoformat()
            out: dict[str, Any] = {}
            for symbol in normalized:
                key = normalize_zerodha_symbol(symbol)
                row = data.get(key) if isinstance(data.get(key), dict) else {}
                price = _as_float(row.get("last_price") or row.get("ltp"))
                if price is None:
                    continue
                out[symbol] = {
                    "symbol": symbol,
                    "ltp": price,
                    "event_timestamp": None,
                    "received_timestamp": fetched_at,
                    "fetched_timestamp": fetched_at,
                    "timestamp": None,
                    "evidence_type": "OHLC",
                    "event_timestamp_source": "MISSING_EVENT_TIME_SOURCE",
                    "event_timestamp_ambiguous": True,
                    "source": self.source.name,
                    "security_id": str(row.get("instrument_token") or ""),
                    "raw_provider_status": "ZERODHA_OHLC_READY",
                    "ohlc": row.get("ohlc") if isinstance(row.get("ohlc"), dict) else {},
                }
            self._record("ZERODHA_OHLC_READY" if out else ZERODHA_LTP_MISSING, success=bool(out))
            return out
        except Exception as exc:
            self._record(_map_error(exc), error=type(exc).__name__)
            return {}

    def map_symbol_to_instrument_token(self, symbol: str) -> int | None:
        token = lookup_zerodha_instrument_token(symbol)
        if token is None:
            self._record(ZERODHA_INSTRUMENT_TOKEN_MISSING, error=bare_symbol(symbol))
        return token

    def _historical_params(self, lookback: int | None) -> list[tuple[str, str]]:
        now = self._now().astimezone(IST)
        open_dt = datetime.combine(now.date(), NSE_SESSION_OPEN, tzinfo=IST)
        close_dt = datetime.combine(now.date(), NSE_SESSION_CLOSE, tzinfo=IST)
        if now > close_dt:
            end = close_dt
        else:
            end = now
        bars = max(5, int(lookback or 30))
        start = end - timedelta(minutes=bars * 5 + 15)
        if end >= open_dt:
            start = max(open_dt, start)
        return [
            ("from", start.strftime("%Y-%m-%d %H:%M:%S")),
            ("to", end.strftime("%Y-%m-%d %H:%M:%S")),
        ]

    def _historical_params_for_session(self, session_date: date, lookback: int | None) -> list[tuple[str, str]]:
        bars = max(5, int(lookback or 30))
        open_dt = datetime.combine(session_date, NSE_SESSION_OPEN, tzinfo=IST)
        end = datetime.combine(session_date, NSE_SESSION_CLOSE, tzinfo=IST)
        start = max(open_dt, end - timedelta(minutes=bars * 5 + 15))
        return [
            ("from", start.strftime("%Y-%m-%d %H:%M:%S")),
            ("to", end.strftime("%Y-%m-%d %H:%M:%S")),
        ]

    def _preflight_historical_param_sets(self, lookback: int | None) -> list[list[tuple[str, str]]]:
        windows = [self._historical_params(lookback)]
        seen = {tuple(windows[0])}
        candidate = self._now().astimezone(IST).date() - timedelta(days=1)
        while len(windows) < 6:
            if candidate.weekday() < 5:
                params = self._historical_params_for_session(candidate, lookback)
                key = tuple(params)
                if key not in seen:
                    windows.append(params)
                    seen.add(key)
            candidate -= timedelta(days=1)
        return windows

    def _normalize_candle_rows(self, rows: Any, *, interval: str | None = None, received_at: datetime | None = None) -> list[dict[str, Any]]:
        candles: list[dict[str, Any]] = []
        if not isinstance(rows, list):
            return candles
        for row in rows:
            if isinstance(row, dict):
                ts = _parse_kite_ts(row.get("date") or row.get("timestamp") or row.get("time"))
                close = _as_float(row.get("close"))
                open_ = _as_float(row.get("open"))
                high = _as_float(row.get("high"))
                low = _as_float(row.get("low"))
                volume = _as_float(row.get("volume"))
            elif isinstance(row, list) and len(row) >= 5:
                ts = _parse_kite_ts(row[0])
                open_ = _as_float(row[1])
                high = _as_float(row[2])
                low = _as_float(row[3])
                close = _as_float(row[4])
                volume = _as_float(row[5]) if len(row) > 5 else None
            else:
                continue
            if ts is None or close is None:
                continue
            candle = {
                    "timestamp": ts.isoformat(),
                    "open": open_,
                    "high": high,
                    "low": low,
                    "close": close,
                    "volume": volume,
                }
            evidence = candle_evidence(candle, {"interval": interval, "received_at": received_at or self._now()}, interval=interval, source="ZERODHA")
            candle.update(evidence.as_dict())
            candles.append(candle)
        return candles

    def _fetch_historical_candles(
        self,
        *,
        token: int,
        interval: str,
        params: list[tuple[str, str]],
    ) -> list[dict[str, Any]]:
        payload = self._get_json(f"/instruments/historical/{token}/{interval}", params)
        data = payload.get("data") if isinstance(payload.get("data"), dict) else {}
        return self._normalize_candle_rows(data.get("candles"), interval=interval)

    def get_candles(self, symbols: list[str], interval: str | None = None, lookback: int | None = None) -> dict[str, Any]:
        normalized = [bare_symbol(symbol) for symbol in symbols if bare_symbol(symbol)]
        if not self._auth_ready() or not self.use_rest_backup:
            return {}
        out: dict[str, Any] = {}
        missing_tokens: list[str] = []
        empty_symbols: list[str] = []
        error_statuses: list[str] = []
        request_count = 0
        for symbol in normalized:
            token = self.map_symbol_to_instrument_token(symbol)
            if token is None:
                missing_tokens.append(symbol)
                continue
            if request_count >= self.candle_request_budget:
                error_statuses.append(ZERODHA_RATE_LIMITED)
                self._record(ZERODHA_RATE_LIMITED, error="zerodha_candle_request_budget_exhausted")
                break
            try:
                request_count += 1
                candles = self._fetch_historical_candles(
                    token=token,
                    interval=interval or "5minute",
                    params=self._historical_params(lookback),
                )
                if not candles:
                    empty_symbols.append(symbol)
                    continue
                out[symbol] = {
                    "symbol": symbol,
                    "source": self.source.name,
                    "timestamp": self._now().isoformat(),
                    "provider_status": ZERODHA_CANDLES_READY,
                    "candles": candles,
                }
            except Exception as exc:
                status = _map_error(exc)
                error_statuses.append(status)
                self._record(status, error=type(exc).__name__)
                if status in _PROVIDER_WIDE_FAILURES:
                    break
        if out:
            self._record(ZERODHA_CANDLES_READY, success=True)
        elif missing_tokens:
            self._record(ZERODHA_INSTRUMENT_TOKEN_MISSING, error=",".join(missing_tokens[:5]))
        elif error_statuses:
            self._record(error_statuses[-1])
        elif empty_symbols:
            self._record(ZERODHA_CANDLE_EMPTY, error=",".join(empty_symbols[:5]))
        else:
            self._record(ZERODHA_CANDLE_MISSING)
        return out

    def get_preflight_candles(self, symbols: list[str], interval: str | None = None, lookback: int | None = None) -> dict[str, Any]:
        normalized = [bare_symbol(symbol) for symbol in symbols if bare_symbol(symbol)]
        if not self._auth_ready() or not self.use_rest_backup:
            return {}
        out: dict[str, Any] = {}
        missing_tokens: list[str] = []
        empty_symbols: list[str] = []
        error_statuses: list[str] = []
        windows = self._preflight_historical_param_sets(lookback)
        request_count = 0
        provider_wide_blocked = False
        for symbol in normalized:
            token = self.map_symbol_to_instrument_token(symbol)
            if token is None:
                missing_tokens.append(symbol)
                continue
            symbol_had_empty = False
            for window_idx, params in enumerate(windows):
                if request_count >= self.candle_request_budget:
                    error_statuses.append(ZERODHA_RATE_LIMITED)
                    self._record(ZERODHA_RATE_LIMITED, error="zerodha_candle_request_budget_exhausted")
                    break
                try:
                    request_count += 1
                    candles = self._fetch_historical_candles(
                        token=token,
                        interval=interval or "5minute",
                        params=params,
                    )
                except Exception as exc:
                    status = _map_error(exc)
                    error_statuses.append(status)
                    self._record(status, error=type(exc).__name__)
                    if status in _PROVIDER_WIDE_FAILURES:
                        provider_wide_blocked = True
                    break
                if not candles:
                    symbol_had_empty = True
                    continue
                out[symbol] = {
                    "symbol": symbol,
                    "source": self.source.name,
                    "timestamp": self._now().isoformat(),
                    "provider_status": ZERODHA_CANDLES_READY,
                    "preflight_fallback_used": window_idx > 0,
                    "candles": candles,
                }
                break
            if symbol not in out and symbol_had_empty:
                empty_symbols.append(symbol)
            if provider_wide_blocked:
                break
        if out:
            self._record(ZERODHA_CANDLES_READY, success=True)
        elif missing_tokens:
            self._record(ZERODHA_INSTRUMENT_TOKEN_MISSING, error=",".join(missing_tokens[:5]))
        elif error_statuses:
            self._record(error_statuses[-1])
        elif empty_symbols:
            self._record(ZERODHA_CANDLE_EMPTY, error=",".join(empty_symbols[:5]))
        else:
            self._record(ZERODHA_CANDLE_MISSING)
        return out

    def health(self) -> ProviderHealth:
        return ProviderHealth(
            name=self.source.name,
            kind=self.source.kind,
            status=self._last_status,
            last_success_at=self._last_success_at,
            last_error=self._last_error,
            enabled=self.source.enabled,
        )
