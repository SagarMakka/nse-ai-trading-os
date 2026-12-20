#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
from pathlib import Path

from app.zerodha_instruments import refresh_zerodha_instruments
from scripts.zerodha_token_setup import PROJECT_ROOT, load_zerodha_env, zerodha_cli_config_from_env


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Refresh the Zerodha NSE EQ instrument cache.")
    parser.add_argument("--json", action="store_true", help="Print JSON output.")
    parser.add_argument("--env-file", default=str(PROJECT_ROOT / ".env"), help="Zerodha env file to load.")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    load_zerodha_env(Path(args.env_file), override=False)
    report = refresh_zerodha_instruments(zerodha_cli_config_from_env())
    if args.json:
        print(json.dumps(report, indent=2, sort_keys=True))
    else:
        print(f"status: {report.get('status')}")
        print(f"instrument_count: {report.get('instrument_count')}")
        print(f"cache_file: {report.get('cache_file')}")
        print("api_secret_printed=false")
        print("access_token_printed=false")
    return 0 if report.get("status") in {"ZERODHA_DISABLED", "ZERODHA_INSTRUMENTS_READY"} else 2


if __name__ == "__main__":
    raise SystemExit(main())
