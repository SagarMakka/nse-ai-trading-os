import argparse
import json
from app.config import load_config
from app.data_provider import DataProvider
from app.dhan_market_data import data_status
from app.storage import read_only_state_context


def main() -> int:
    parser = argparse.ArgumentParser(description="One-shot sanitized Dhan unified data diagnostic.")
    parser.add_argument("--force", action="store_true", help="Allow one guarded refresh if market open and cooldown clear.")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="Show safe metadata without calling Dhan (default).")
    mode.add_argument("--execute", action="store_true", help="Actually run the guarded warmup.")
    args = parser.parse_args()

    dry_run = not args.execute
    if dry_run:
        with read_only_state_context():
            return _run(args, dry_run=True)
    return _run(args, dry_run=False)


def _run(args: argparse.Namespace, *, dry_run: bool) -> int:
    cfg = load_config()
    provider = DataProvider(cfg)
    symbols = (getattr(cfg, "data_warmup_core_symbols", None) or cfg.symbols)[: getattr(cfg, "data_warmup_max_symbols_startup", 6)]
    status = data_status(
        cfg,
        persist_snapshot=not dry_run,
        mutate_provider_state=not dry_run,
    )
    if status.get("cooldown_active") and not dry_run:
        out = {"status": "PROVIDER_COOLDOWN_ACTIVE", "cooldown_remaining_seconds": status.get("cooldown_remaining_seconds")}
    else:
        out = provider.warmup_market_data(symbols, max_symbols=getattr(cfg, "data_warmup_max_symbols_startup", 6), dry_run=dry_run, force=args.force, mode="core_only")
    keys = [
        "status",
        "reason",
        "provider_status",
        "provider_block_reason",
        "provider_error_summary",
        "ltp_count",
        "candle_count",
        "core_ltp_ready_count",
        "core_candle_ready_count",
        "usable_for_strategy",
        "cooldown_active",
        "cooldown_remaining_seconds",
        "candle_request_summary",
        "candle_diagnostics",
    ]
    sanitized = {k: out.get(k) for k in keys}
    print(json.dumps(sanitized, indent=2, default=str))
    if dry_run:
        return 0
    return 0 if out.get("status") == "CORE_DATA_READY" and out.get("usable_for_strategy") is True else 2


if __name__ == "__main__":
    raise SystemExit(main())
