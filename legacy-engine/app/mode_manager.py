import argparse
import os
from dotenv import load_dotenv
from pathlib import Path
from app.storage import write_json, read_json
from app.journal import audit

ROOT = Path(__file__).resolve().parent.parent
if str(os.getenv("NSE_TEST_MODE", "")).strip().lower() in {"1", "true", "yes", "on"}:
    test_env = os.getenv("NSE_TEST_ENV_FILE", "").strip()
    if not test_env:
        raise RuntimeError("NSE_TEST_MODE requires NSE_TEST_ENV_FILE")
    load_dotenv(Path(test_env).resolve())
else:
    load_dotenv(ROOT / ".env")

def set_mode(mode, confirm=None):
    mode = mode.upper()

    if mode not in {"PAPER", "LIVE"}:
        raise ValueError("Mode must be PAPER or LIVE")

    if mode == "LIVE":
        approval_code = os.getenv("LIVE_APPROVAL_CODE", "").strip()

        if not approval_code:
            print("LIVE_BLOCKED: LIVE_APPROVAL_CODE is not set in .env")
            print("System remains PAPER.")
            write_json("mode_state.json", {"TRADING_MODE": "PAPER"})
            audit("LIVE_MODE_BLOCKED", {"reason": "LIVE_APPROVAL_CODE missing"})
            return

        if confirm != approval_code:
            print("LIVE_BLOCKED: confirmation code mismatch")
            print("System remains PAPER.")
            write_json("mode_state.json", {"TRADING_MODE": "PAPER"})
            audit("LIVE_MODE_BLOCKED", {"reason": "Confirmation code mismatch"})
            return

    write_json("mode_state.json", {"TRADING_MODE": mode})
    audit("TRADING_MODE_CHANGED", {"TRADING_MODE": mode})
    print(f"TRADING_MODE={mode}")

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["paper", "live", "status"])
    parser.add_argument("--confirm", default=None)
    args = parser.parse_args()

    if args.command == "paper":
        set_mode("PAPER")
    elif args.command == "live":
        set_mode("LIVE", confirm=args.confirm)
    else:
        print(read_json("mode_state.json", {"TRADING_MODE": "PAPER"}))

if __name__ == "__main__":
    main()
