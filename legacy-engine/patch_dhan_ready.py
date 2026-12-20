from pathlib import Path

ROOT = Path("/root/nse-trading-engine")
APP = ROOT / "app"

env_path = ROOT / ".env"
env = env_path.read_text()

extra_env = {
    "DATA_PROVIDER": "DEMO",
    "DHAN_EXCHANGE_SEGMENT": "NSE_EQ",
    "DHAN_PRODUCT_TYPE": "INTRADAY",
    "DHAN_ORDER_TYPE": "MARKET",
    "DHAN_LIVE_ORDER_ENABLED": "false",
}

existing = {line.split("=", 1)[0] for line in env.splitlines() if "=" in line}
for k, v in extra_env.items():
    if k not in existing:
        env += f"\n{k}={v}"
env_path.write_text(env.strip() + "\n")

(APP / "instruments.py").write_text(r'''
import csv
import argparse
from pathlib import Path
import requests

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
MASTER_PATH = DATA / "dhan_api_scrip_master.csv"
MASTER_URL = "https://images.dhan.co/api-data/api-scrip-master.csv"

def download_master():
    DATA.mkdir(parents=True, exist_ok=True)
    r = requests.get(MASTER_URL, timeout=30)
    r.raise_for_status()
    MASTER_PATH.write_bytes(r.content)
    print("DHAN_MASTER_DOWNLOADED")
    print(str(MASTER_PATH))
    print("SIZE_BYTES:", MASTER_PATH.stat().st_size)

def find_security_ids(symbols):
    if not MASTER_PATH.exists():
        raise FileNotFoundError("Master missing. Run: python3 -m app.instruments download")

    symbols = [s.upper().strip() for s in symbols]
    mapping = {}

    with MASTER_PATH.open(newline="", errors="ignore") as f:
        reader = csv.DictReader(f)
        rows = list(reader)
        cols = reader.fieldnames or []

    sec_cols = [c for c in cols if "SECURITY" in c.upper() and "ID" in c.upper()]
    sym_cols = [c for c in cols if "TRADING" in c.upper() or "SYMBOL" in c.upper() or "CUSTOM" in c.upper()]
    exch_cols = [c for c in cols if "EXCH" in c.upper()]
    seg_cols = [c for c in cols if "SEGMENT" in c.upper()]

    for symbol in symbols:
        for row in rows:
            text_values = " ".join(str(row.get(c, "")).upper() for c in sym_cols)
            exch_text = " ".join(str(row.get(c, "")).upper() for c in exch_cols)
            seg_text = " ".join(str(row.get(c, "")).upper() for c in seg_cols)

            if symbol not in text_values:
                continue
            if exch_cols and "NSE" not in exch_text:
                continue
            if seg_cols and ("E" not in seg_text and "EQ" not in seg_text):
                continue

            sec_id = None
            for c in sec_cols:
                value = str(row.get(c, "")).strip()
                if value.isdigit():
                    sec_id = value
                    break

            if sec_id:
                mapping[symbol] = sec_id
                break

    missing = [s for s in symbols if s not in mapping]
    return {"mapping": mapping, "missing": missing}

def main():
    p = argparse.ArgumentParser()
    p.add_argument("command", choices=["download", "map"])
    p.add_argument("--symbols", default="")
    args = p.parse_args()

    if args.command == "download":
        download_master()
    else:
        symbols = [s.strip().upper() for s in args.symbols.split(",") if s.strip()]
        print(find_security_ids(symbols))

if __name__ == "__main__":
    main()
''')

(APP / "dhan_readiness_test.py").write_text(r'''
from app.config import load_config
from app.instruments import find_security_ids

def main():
    cfg = load_config()

    print("CONFIG_CHECK:")
    print({
        "trading_mode": cfg.trading_mode,
        "symbols": cfg.symbols,
        "dhan_client_id_present": bool(cfg.dhan_client_id),
        "dhan_access_token_present": bool(cfg.dhan_access_token),
    })

    try:
        print("SYMBOL_MAP:")
        print(find_security_ids(cfg.symbols))
    except Exception as e:
        print("SYMBOL_MAP_ERROR:", str(e))

if __name__ == "__main__":
    main()
''')

print("DHAN_READY_PATCH_CREATED")
