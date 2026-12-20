from __future__ import annotations

import re
from collections import Counter
from typing import Any

BUCKETS = (
    "LIQUID_CORE",
    "VOLUME_LEADERS",
    "TURNOVER_LEADERS",
    "ATR_MOVERS",
    "PRICE_MOVERS",
    "BREAKOUTS",
    "UNUSUAL_RANGE",
    "PREVIOUS_FINAL30",
    "LEARNING_WATCHLIST",
    "SECTOR_CONTINUITY",
    "FALLBACK_LIQUID",
    "REJECTED_INTERESTING",
)

MIN_INTRADAY_EQUITY_PRICE = 20.0
MAX_INTRADAY_EQUITY_PRICE = 5000.0
MAX_INTRADAY_EQUITY_SPREAD_BPS = 100.0

INVALID_SYMBOL_PATTERNS: tuple[re.Pattern[str], ...] = tuple(
    re.compile(pattern)
    for pattern in (
        r"^SGB[A-Z0-9]*$",
        r".*ETF.*",
        r".*BEES.*",
        r".*LIQUID.*",
        r".*MONIFTY.*",
        r".*MOM50.*",
        r".*MOM100.*",
        r".*SENSEXETF.*",
        r".*NIFTYETF.*",
        r".*BANKETF.*",
        r".*GOLDETF.*",
        r".*SILVERETF.*",
        r".*BOND.*",
        r".*NCD.*",
        r".*TBILL.*",
        r".*SDL.*",
        r".*GSEC.*",
        r".*REIT.*",
        r".*INVIT.*",
        r".*(-RE|-RIGHTS|RIGHTS).*",
        r".*(-W|-WR|WARRANT).*",
        r".*(-PREF|PREFERENCE).*",
    )
)

INVALID_NAME_TOKENS = {
    "ETF",
    "EXCHANGE TRADED FUND",
    "SOVEREIGN GOLD BOND",
    "GOLD BOND",
    "LIQUID",
    "BEES",
    "INDEX FUND",
    "BOND",
    "DEBENTURE",
    "NCD",
    "TBILL",
    "TREASURY",
    "GSEC",
    "GOVERNMENT SECURITIES",
    "REIT",
    "INVIT",
    "RIGHTS",
    "WARRANT",
    "PREFERENCE",
}

_VALID_INSTRUMENTS = {"", "EQ", "EQUITY", "EQUITIES"}
_VALID_SEGMENTS = {"", "E", "EQ", "EQUITY", "NSE_EQ"}


def normalize_symbol(value: Any) -> str:
    return str(value or "").upper().replace("-EQ", "").strip()


def _basic_symbol_ok(symbol: str) -> bool:
    if not symbol or len(symbol) < 2 or len(symbol) > 20:
        return False
    if not symbol.isalnum() or symbol[0].isdigit():
        return False
    return any(ch.isalpha() for ch in symbol)


def _meta_value(meta: dict[str, Any] | None, names: tuple[str, ...]) -> str:
    if not isinstance(meta, dict):
        return ""
    for name in names:
        if name in meta and meta.get(name) not in {None, ""}:
            return str(meta.get(name) or "").upper().strip()
    return ""


def forbidden_intraday_symbol_reason(symbol: Any, instrument_meta: dict[str, Any] | None = None) -> str | None:
    normalized = normalize_symbol(symbol)
    if not _basic_symbol_ok(normalized):
        return "INVALID_SYMBOL_SHAPE"

    for pattern in INVALID_SYMBOL_PATTERNS:
        if pattern.fullmatch(normalized) or pattern.search(normalized):
            return "INVALID_INSTRUMENT_PATTERN"

    raw_symbol = _meta_value(instrument_meta, ("SEM_TRADING_SYMBOL", "TRADING_SYMBOL", "trading_symbol", "symbol"))
    custom_name = _meta_value(instrument_meta, ("SEM_CUSTOM_SYMBOL", "CUSTOM_SYMBOL", "DISPLAY_NAME", "symbol_name", "name"))
    instrument = _meta_value(instrument_meta, ("SEM_INSTRUMENT_NAME", "INSTRUMENT_NAME", "INSTRUMENT", "instrument"))
    segment = _meta_value(instrument_meta, ("SEM_SEGMENT", "SEGMENT", "segment", "exchange_segment"))
    exchange = _meta_value(instrument_meta, ("SEM_EXM_EXCH_ID", "EXCH_ID", "exchange"))

    if exchange and exchange != "NSE":
        return "NON_NSE_INSTRUMENT"
    if segment and segment not in _VALID_SEGMENTS:
        return "NON_EQUITY_SEGMENT"
    if instrument and instrument not in _VALID_INSTRUMENTS:
        return "NON_EQUITY_INSTRUMENT"

    joined = " ".join(v for v in (raw_symbol, custom_name, instrument) if v)
    if any(token in joined for token in INVALID_NAME_TOKENS):
        return "INVALID_INSTRUMENT_NAME"

    if any(token in raw_symbol for token in ("-BE", "-BZ", "-SM", "-ST", "-ETF", "-IV", "-GB", "-RR", "-RE", "-W", "-WR", "-PREF")):
        return "NON_STANDARD_NSE_SERIES"

    return None


def intraday_equity_rejection_reasons(
    symbol: Any,
    instrument_meta: dict[str, Any] | None = None,
    *,
    ltp: Any | None = None,
    min_price: float = MIN_INTRADAY_EQUITY_PRICE,
    max_price: float = MAX_INTRADAY_EQUITY_PRICE,
    turnover: Any | None = None,
    min_turnover: float | None = None,
    spread_bps: Any | None = None,
    max_spread_bps: float = MAX_INTRADAY_EQUITY_SPREAD_BPS,
    require_security_id: bool = False,
) -> list[str]:
    reasons: list[str] = []
    normalized = normalize_symbol(symbol)

    base_reason = forbidden_intraday_symbol_reason(normalized, instrument_meta)
    if base_reason:
        reasons.append(base_reason)

    if require_security_id:
        sec_id = _meta_value(instrument_meta, ("SEM_SMST_SECURITY_ID", "SECURITY_ID", "securityId", "security_id"))
        if not sec_id.isdigit():
            reasons.append("SECURITY_ID_MISSING")

    if ltp not in {None, ""}:
        try:
            px = float(ltp)
            if px < float(min_price) or px > float(max_price):
                reasons.append("PRICE_OUT_OF_RANGE")
        except Exception:
            reasons.append("INVALID_LTP")

    if min_turnover is not None:
        if turnover in {None, "", 0, 0.0}:
            reasons.append("TURNOVER_UNAVAILABLE")
        else:
            try:
                if float(turnover) < float(min_turnover):
                    reasons.append("LOW_TURNOVER")
            except Exception:
                reasons.append("TURNOVER_UNAVAILABLE")

    if spread_bps not in {None, ""}:
        try:
            if float(spread_bps) > float(max_spread_bps):
                reasons.append("SPREAD_TOO_WIDE")
        except Exception:
            reasons.append("SPREAD_UNKNOWN")

    return reasons


def is_valid_intraday_equity_symbol(symbol: Any, instrument_meta: dict[str, Any] | None = None, **kwargs: Any) -> bool:
    return not intraday_equity_rejection_reasons(symbol, instrument_meta, **kwargs)


def valid_nse_eq_symbol(value: Any) -> bool:
    return is_valid_intraday_equity_symbol(value)


def source_weight(bucket: str) -> float:
    return {
        "LIQUID_CORE": 32.0,
        "VOLUME_LEADERS": 30.0,
        "TURNOVER_LEADERS": 30.0,
        "ATR_MOVERS": 24.0,
        "PRICE_MOVERS": 22.0,
        "BREAKOUTS": 24.0,
        "UNUSUAL_RANGE": 20.0,
        "PREVIOUS_FINAL30": 18.0,
        "LEARNING_WATCHLIST": 20.0,
        "SECTOR_CONTINUITY": 15.0,
        "FALLBACK_LIQUID": 12.0,
        "REJECTED_INTERESTING": 10.0,
    }.get(str(bucket), 5.0)


def bucket_breakdown(rows: list[dict[str, Any]]) -> dict[str, int]:
    counts: Counter[str] = Counter()
    for row in rows:
        for bucket in row.get("source_buckets") or []:
            counts[str(bucket)] += 1
    return dict(sorted(counts.items()))


def bucket_diversity_ok(rows: list[dict[str, Any]], *, max_single_bucket_share: float = 0.72, min_buckets: int = 3) -> bool:
    if not rows:
        return False
    breakdown = bucket_breakdown(rows)
    if len([b for b, c in breakdown.items() if c > 0]) < min_buckets:
        return False
    dominant = max(breakdown.values() or [0])
    return (dominant / max(1, len(rows))) <= max_single_bucket_share
