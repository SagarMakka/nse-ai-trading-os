import random
from datetime import datetime, timezone

from app.storage import read_json, write_json
from app import provider_telemetry
from app.config import load_config
from app.dhan_market_data import get_dhan_ltp_snapshot, get_dhan_intraday_candles, warmup_market_data
from app.data_sanity import validate_price_snapshot

BASE = {
    "RELIANCE": 1350,
    "INFY": 1450,
    "HDFCBANK": 1580,
    "ICICIBANK": 1120,
    "SBIN": 820,
    "TCS": 3900,
}


def _provider_snapshot_telemetry(snapshot):
    prices = snapshot.get("prices") if isinstance(snapshot.get("prices"), dict) else {}
    missing = snapshot.get("missing_symbols") if isinstance(snapshot.get("missing_symbols"), list) else []
    return {
        "source": snapshot.get("source"),
        "provider_status": snapshot.get("provider_status"),
        "provider_failure_reason": snapshot.get("provider_failure_reason"),
        "requested_symbols_count": snapshot.get("requested_symbols_count"),
        "returned_symbols_count": snapshot.get("returned_symbols_count") or len(prices),
        "missing_symbols_count": len(missing),
        "sanity": snapshot.get("sanity"),
    }


def _provider_audit(event, payload):
    return provider_telemetry.record_provider_event(event, payload)


class DataProvider:
    def __init__(self, cfg=None):
        self.cfg = cfg or load_config()

    def get_ltp_bundle(self, symbols, force_refresh: bool = False):
        if str(self.cfg.data_provider).upper() == "DHAN":
            return get_dhan_ltp_snapshot(symbols, self.cfg, force_refresh=force_refresh)
        return demo_snapshot(symbols)

    def get_intraday_candles(self, symbols, interval="5minute", force_refresh: bool = False, dry_run: bool = False):
        if str(self.cfg.data_provider).upper() != "DHAN":
            return {"provider_status": "NO_DATA", "provider_failure_reason": "DHAN_PROVIDER_NOT_SELECTED", "candles": {}, "candle_count": 0}
        return get_dhan_intraday_candles(symbols, self.cfg, interval=interval, force_refresh=force_refresh, dry_run=dry_run)

    def get_market_snapshot(self, symbols, force_refresh: bool = False):
        return get_snapshot(symbols, force_refresh=force_refresh, cfg=self.cfg)

    def warmup_market_data(self, symbols, max_symbols=None, dry_run: bool = False, force: bool = False, mode: str = "core_only"):
        if str(self.cfg.data_provider).upper() != "DHAN":
            return {"status": "DEMO_PROVIDER", "provider_status": "DEMO_PROVIDER", "usable_for_strategy": True}
        return warmup_market_data(symbols, self.cfg, max_symbols=max_symbols, dry_run=dry_run, force=force, mode=mode)

def demo_snapshot(symbols):
    snapshots = read_json("market_snapshots.json", [])
    last = snapshots[-1]["prices"] if snapshots else {}

    prices = {}
    for s in symbols:
        base = float(last.get(s, BASE.get(s, 1000)))
        prices[s] = round(max(1, base + random.uniform(-0.4, 0.5)), 2)

    snap = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "source": "DEMO_DATA",
        "prices": prices,
    }

    sanity = validate_price_snapshot(snap)
    snap["sanity"] = sanity

    snapshots.append(snap)
    write_json("market_snapshots.json", snapshots[-500:])
    _provider_audit("MARKET_SNAPSHOT", _provider_snapshot_telemetry(snap))
    return snap

def get_snapshot(symbols, force_refresh: bool = False, cfg=None):
    cfg = cfg or load_config()

    if cfg.data_provider == "DHAN":
        try:
            snap = get_dhan_ltp_snapshot(symbols, cfg, force_refresh=force_refresh)
            sanity = validate_price_snapshot(snap)
            snap["sanity"] = sanity

            if not sanity["valid"]:
                _provider_audit(
                    "DHAN_LTP_SANITY_FAILED",
                    _provider_snapshot_telemetry(snap),
                )
                if snap.get("provider_status") in {"RATE_LIMITED", "PROVIDER_ERROR", "STALE_CACHE", "NO_DATA", "EMPTY_CACHE", "MARKET_CLOSED", "ENTITLEMENT_EMPTY", "UNAUTHORIZED", "PARSER_ERROR"}:
                    return snap
                raise RuntimeError(f"Dhan LTP sanity failed: {sanity}")

            _provider_audit(
                "DHAN_LTP_SANITY_PASSED",
                _provider_snapshot_telemetry(snap),
            )

            return snap

        except Exception as e:
            _provider_audit(
                "DHAN_DATA_PROVIDER_FAILED",
                {"error_type": type(e).__name__},
            )

            if cfg.trading_mode == "LIVE":
                raise RuntimeError(f"LIVE mode blocked because Dhan data failed: {e}")

            now = datetime.now(timezone.utc).isoformat()
            snap = {
                "timestamp": now,
                "source": "DHAN_LTP",
                "prices": {},
                "provider_status": "PROVIDER_ERROR",
                "provider_failure_reason": str(e),
                "last_provider_success_at": None,
                "last_provider_error_at": now,
                "cache_age_seconds": None,
                "cache_ttl_seconds": None,
                "cooldown_until": None,
                "using_cached_data": False,
                "requested_symbols_count": len(symbols),
                "returned_symbols_count": 0,
                "missing_symbols": [str(s).upper() for s in symbols],
                "sanity": {"valid": False, "reason": str(e)},
            }
            snapshots = read_json("market_snapshots.json", [])
            snapshots.append(snap)
            write_json("market_snapshots.json", snapshots[-500:])
            return snap

    return demo_snapshot(symbols)
