#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from app.symbol_ltp_freshness import event_time_source_allowed
from app.zerodha_market_data import ZERODHA_AUTH_REQUIRED as PROVIDER_AUTH_REQUIRED
from app.zerodha_instruments import bounded_zerodha_instrument_lookup
from app.provider_intelligence import record_zerodha_preflight_recovery
from app.zerodha_market_data import ZerodhaMarketDataProvider, zerodha_credentials, zerodha_market_data_enabled
from scripts.zerodha_token_setup import (
    PROJECT_ROOT,
    ZERODHA_LOGIN_SESSION_EXPIRED,
    ZERODHA_REQUEST_TOKEN_INVALID,
    load_zerodha_env,
    validate_profile,
    zerodha_cli_config_from_env,
)


ZERODHA_BACKUP_READY = "ZERODHA_BACKUP_READY"
ZERODHA_DISABLED = "ZERODHA_DISABLED"
ZERODHA_AUTH_REQUIRED = "ZERODHA_AUTH_REQUIRED"
ZERODHA_AUTH_EXPIRED = "ZERODHA_AUTH_EXPIRED"
ZERODHA_INSTRUMENTS_MISSING = "ZERODHA_INSTRUMENTS_MISSING"
ZERODHA_PROVIDER_PARTIAL = "ZERODHA_PROVIDER_PARTIAL"
ZERODHA_PROVIDER_DOWN = "ZERODHA_PROVIDER_DOWN"
IST = ZoneInfo("Asia/Kolkata")

_AMBIGUOUS_EVENT_SOURCES = {
    "",
    "FETCH_TIME",
    "PROVIDER_FETCH_TIME",
    "RECEIVED_TIME",
    "WEBSOCKET_TICK_INGEST_TIME",
    "INGEST_TIME",
}


def mask_secret(value: str | None) -> str:
    text = str(value or "")
    if not text:
        return ""
    if len(text) <= 8:
        return "***"
    return f"{text[:4]}...{text[-4:]}"


def _redact_report_value(value: Any, secrets: list[str]) -> Any:
    if isinstance(value, dict):
        return {key: _redact_report_value(item, secrets) for key, item in value.items()}
    if isinstance(value, list):
        return [_redact_report_value(item, secrets) for item in value]
    if not isinstance(value, str):
        return value
    text = value
    for secret in secrets:
        if secret:
            text = text.replace(secret, "***REDACTED***")
    text = re.sub(r"Authorization:\s*token\s+\S+", "Authorization: token ***REDACTED***", text, flags=re.IGNORECASE)
    text = re.sub(r"\btoken\s+[A-Za-z0-9_.-]+:[A-Za-z0-9_.-]+", "token ***REDACTED***", text)
    return text


def _finalize_report(report: dict[str, Any], creds: dict[str, str]) -> dict[str, Any]:
    secrets = [
        creds.get("api_secret", ""),
        creds.get("access_token", ""),
    ]
    return _redact_report_value(report, secrets)


def _parse_event_time(raw: Any) -> datetime | None:
    if isinstance(raw, datetime):
        return raw.astimezone(timezone.utc) if raw.tzinfo else raw.replace(tzinfo=timezone.utc)
    if raw in {None, ""}:
        return None
    try:
        parsed = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        return parsed.astimezone(timezone.utc) if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
    except Exception:
        return None


def _ltp_event_evidence(ltp: dict[str, Any], sample_symbol: str, cfg: Any) -> dict[str, Any]:
    row = ltp.get(sample_symbol.upper()) if isinstance(ltp, dict) else None
    row = row if isinstance(row, dict) else {}
    source = str(row.get("event_timestamp_source") or "").strip().lower()
    event_time = _parse_event_time(row.get("event_timestamp") or row.get("event_time"))
    received_time = _parse_event_time(
        row.get("received_timestamp") or row.get("received_at")
    )
    ambiguous = bool(row.get("event_timestamp_ambiguous")) or source.upper() in _AMBIGUOUS_EVENT_SOURCES
    now = datetime.now(timezone.utc)
    age_seconds = (now - event_time).total_seconds() if event_time else None
    ttl_seconds = max(1, int(getattr(cfg, "zerodha_ltp_stale_seconds", 5) or 5))
    if event_time is None:
        status = "EVENT_TIME_MISSING_NOT_TRADE_AUTHORIZING"
    elif ambiguous and bool(source):
        status = "FETCH_TIME_ONLY_NOT_TRADE_AUTHORIZING"
    elif not event_time_source_allowed(source):
        status = "EVENT_TIME_SOURCE_INVALID_NOT_TRADE_AUTHORIZING"
    elif received_time is None:
        status = "RECEIVED_TIME_MISSING_NOT_TRADE_AUTHORIZING"
    elif event_time > now:
        status = "FUTURE_EVENT_TIME_NOT_TRADE_AUTHORIZING"
    elif event_time.astimezone(IST).date() != now.astimezone(IST).date():
        status = "WRONG_TRADING_DAY_NOT_TRADE_AUTHORIZING"
    elif received_time > now:
        status = "FUTURE_RECEIVED_TIME_NOT_TRADE_AUTHORIZING"
    elif received_time < event_time:
        status = "RECEIVED_BEFORE_EVENT_NOT_TRADE_AUTHORIZING"
    elif age_seconds is None or age_seconds > ttl_seconds:
        status = "STALE_EVENT_TIME_NOT_TRADE_AUTHORIZING"
    else:
        status = "PROVIDER_EVENT_TIME_READY"
    return {
        "ltp_event_timestamp_present": event_time is not None,
        "ltp_received_timestamp_present": received_time is not None,
        "ltp_event_timestamp_source": source or "missing",
        "ltp_event_timestamp_ambiguous": ambiguous,
        "ltp_event_age_seconds": round(age_seconds, 3) if age_seconds is not None else None,
        "trade_event_evidence_ready": status == "PROVIDER_EVENT_TIME_READY",
        "trade_event_evidence_status": status,
    }


def build_zerodha_preflight_report(
    cfg: Any,
    *,
    sample_symbol: str = "INFY",
    provider_factory: Any | None = None,
    instrument_lookup: Any | None = None,
    profile_validator: Any | None = None,
) -> dict[str, Any]:
    creds = zerodha_credentials(cfg)
    enabled = zerodha_market_data_enabled(cfg)
    websocket_enabled = bool(getattr(cfg, "zerodha_use_websocket", True))
    rest_enabled = bool(getattr(cfg, "zerodha_use_rest_backup", True))
    report: dict[str, Any] = {
        "status": ZERODHA_DISABLED if not enabled else ZERODHA_PROVIDER_DOWN,
        "enabled": enabled,
        "api_key_present": bool(creds["api_key"]),
        "access_token_present": bool(creds["access_token"]),
        "api_secret_printed": False,
        "access_token_printed": False,
        "websocket_enabled": websocket_enabled,
        "rest_backup_enabled": rest_enabled,
        "websocket_config_status": "ENABLED" if websocket_enabled else "DISABLED",
        "rest_backup_config_status": "ENABLED" if rest_enabled else "DISABLED",
        "token_profile_status": "-",
        "profile_check_status": "-",
        "instruments_cache_status": "-",
        "instruments_status": "-",
        "instrument_token_present": False,
        "ltp_check_status": "-",
        "candle_check_status": "-",
        "ltp_status": "-",
        "candle_status": "-",
        "sample_symbol": sample_symbol,
        "connectivity_ready": False,
        "ltp_event_timestamp_present": False,
        "ltp_event_timestamp_source": "missing",
        "ltp_event_timestamp_ambiguous": True,
        "ltp_event_age_seconds": None,
        "trade_event_evidence_ready": False,
        "trade_event_evidence_status": "EVENT_TIME_MISSING_NOT_TRADE_AUTHORIZING",
        "trade_authorizing_ready": False,
    }
    if not enabled:
        report["token_profile_status"] = "SKIPPED_DISABLED"
        report["profile_check_status"] = report["token_profile_status"]
        return _finalize_report(report, creds)
    if not creds["api_key"] or not creds["access_token"]:
        report["status"] = ZERODHA_AUTH_REQUIRED
        report["token_profile_status"] = ZERODHA_AUTH_REQUIRED
        report["profile_check_status"] = report["token_profile_status"]
        return _finalize_report(report, creds)

    validator = profile_validator if profile_validator is not None else (None if provider_factory else validate_profile)
    if validator is None:
        report["token_profile_status"] = "SKIPPED"
        report["profile_check_status"] = report["token_profile_status"]
    else:
        try:
            profile = validator(creds["api_key"], creds["access_token"])
        except Exception as exc:
            report["token_profile_status"] = ZERODHA_PROVIDER_DOWN
            report["profile_check_status"] = report["token_profile_status"]
            report["provider_error_type"] = type(exc).__name__
            return _finalize_report(report, creds)
        profile_status = str(profile.get("status") or ZERODHA_PROVIDER_DOWN)
        report["token_profile_status"] = profile_status
        report["profile_check_status"] = profile_status
        if profile_status in {PROVIDER_AUTH_REQUIRED, ZERODHA_LOGIN_SESSION_EXPIRED, ZERODHA_REQUEST_TOKEN_INVALID}:
            report["status"] = ZERODHA_AUTH_EXPIRED
            return _finalize_report(report, creds)
        if profile_status != "ZERODHA_PROFILE_OK":
            report["status"] = ZERODHA_PROVIDER_DOWN
            return _finalize_report(report, creds)

    lookup = instrument_lookup or bounded_zerodha_instrument_lookup
    instruments = lookup([sample_symbol])
    report["instruments_lookup_status"] = instruments.get("status")
    report["instruments_cache_status"] = "CURRENT" if instruments.get("cache_current") else "MISSING_OR_STALE"
    report["instrument_token_present"] = sample_symbol.upper() in (instruments.get("mapping") or {})
    report["instruments_status"] = (
        "CURRENT"
        if report["instruments_cache_status"] == "CURRENT" and report["instrument_token_present"]
        else instruments.get("status")
    )
    if not report["instrument_token_present"]:
        report["status"] = ZERODHA_PROVIDER_PARTIAL
        return _finalize_report(report, creds)

    try:
        provider = provider_factory(cfg) if provider_factory else ZerodhaMarketDataProvider(cfg)
        ltp = provider.get_ltp([sample_symbol])
        candle_fetch = getattr(provider, "get_preflight_candles", provider.get_candles)
        candles = candle_fetch([sample_symbol], interval="5minute", lookback=5)
        health = provider.health()
    except Exception as exc:
        report["status"] = ZERODHA_PROVIDER_DOWN
        report["provider_error_type"] = type(exc).__name__
        return _finalize_report(report, creds)
    report["ltp_status"] = "OK" if sample_symbol.upper() in ltp else "MISSING"
    report.update(_ltp_event_evidence(ltp, sample_symbol, cfg))
    report["candle_status"] = "OK" if sample_symbol.upper() in candles else "MISSING"
    report["ltp_check_status"] = report["ltp_status"]
    report["candle_check_status"] = report["candle_status"]
    report["provider_health"] = health.__dict__
    provider_data_connectivity = report["ltp_status"] == "OK" and report["candle_status"] == "OK"
    report["connectivity_ready"] = provider_data_connectivity
    report["trade_authorizing_ready"] = bool(
        provider_data_connectivity and report["trade_event_evidence_ready"]
    )
    if health.status == PROVIDER_AUTH_REQUIRED:
        report["status"] = ZERODHA_AUTH_EXPIRED
    elif provider_data_connectivity:
        report["status"] = ZERODHA_BACKUP_READY
    elif report["ltp_status"] == "OK" or report["candle_status"] == "OK":
        report["status"] = ZERODHA_PROVIDER_PARTIAL
    else:
        report["status"] = ZERODHA_PROVIDER_DOWN
    return _finalize_report(report, creds)


def format_report(report: dict[str, Any]) -> str:
    lines = [
        f"status: {report.get('status')}",
        f"enabled: {str(report.get('enabled')).lower()}",
        f"api_key_present: {str(report.get('api_key_present')).lower()}",
        f"access_token_present: {str(report.get('access_token_present')).lower()}",
        f"token_profile_status: {report.get('token_profile_status', '-')}",
        f"websocket_config_status: {report.get('websocket_config_status')}",
        f"rest_backup_config_status: {report.get('rest_backup_config_status')}",
        f"instruments_cache_status: {report.get('instruments_cache_status', '-')}",
        f"instruments_status: {report.get('instruments_status', '-')}",
        f"ltp_check_status: {report.get('ltp_check_status', '-')}",
        f"candle_check_status: {report.get('candle_check_status', '-')}",
        f"connectivity_ready: {str(report.get('connectivity_ready')).lower()}",
        f"trade_event_evidence_status: {report.get('trade_event_evidence_status')}",
        f"trade_event_evidence_ready: {str(report.get('trade_event_evidence_ready')).lower()}",
        f"trade_authorizing_ready: {str(report.get('trade_authorizing_ready')).lower()}",
        "api_secret_printed: false",
        "access_token_printed: false",
    ]
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Check Zerodha backup market-data readiness.")
    parser.add_argument("--json", action="store_true", help="Print JSON output.")
    parser.add_argument("--symbol", default="INFY", help="Bounded sample NSE symbol.")
    parser.add_argument("--env-file", default=str(PROJECT_ROOT / ".env"), help="Zerodha env file to load.")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    load_zerodha_env(Path(args.env_file), override=False)
    report = build_zerodha_preflight_report(zerodha_cli_config_from_env(), sample_symbol=args.symbol.upper())
    record_zerodha_preflight_recovery(report)
    if args.json:
        print(json.dumps(report, indent=2, sort_keys=True))
    else:
        print(format_report(report))
    return 0 if report.get("status") in {ZERODHA_BACKUP_READY, ZERODHA_DISABLED} else 2


if __name__ == "__main__":
    raise SystemExit(main())
