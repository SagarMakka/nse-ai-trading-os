import argparse
import json
from app.config import load_config
from app.dhan_market_data import get_dhan_intraday_candles, data_status
from app.storage import read_only_state_context


def main():
    parser = argparse.ArgumentParser(description="One-shot sanitized Dhan candle diagnostic.")
    parser.add_argument("--force", action="store_true", help="Allow one guarded candle refresh if market open and cooldown clear.")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="Build request metadata without calling Dhan (default).")
    mode.add_argument("--execute", action="store_true", help="Actually run the guarded diagnostic.")
    args = parser.parse_args()

    dry_run = not args.execute
    if dry_run:
        with read_only_state_context():
            return _run(args, dry_run=True)
    return _run(args, dry_run=False)


def _run(args: argparse.Namespace, *, dry_run: bool):
    cfg = load_config()
    symbols = (getattr(cfg, "data_warmup_core_symbols", None) or cfg.symbols)[: getattr(cfg, "data_warmup_max_symbols_startup", 6)]
    status = data_status(cfg)
    if status.get("cooldown_active") and not dry_run:
        print(json.dumps({"status": "PROVIDER_COOLDOWN_ACTIVE", "cooldown_remaining_seconds": status.get("cooldown_remaining_seconds")}, indent=2))
        return 0
    out = get_dhan_intraday_candles(symbols, cfg, interval=getattr(cfg, "candle_interval", "5minute"), force_refresh=args.force, dry_run=dry_run)
    print(json.dumps({k: out.get(k) for k in ["provider_status", "provider_failure_reason", "symbols_requested", "symbols_returned", "candle_count", "cooldown_active", "cooldown_remaining_seconds"]}, indent=2, default=str))
    return 0


if __name__ == "__main__":
    main()
