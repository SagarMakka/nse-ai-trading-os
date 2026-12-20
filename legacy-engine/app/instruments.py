import csv
import argparse
import json
import os
from pathlib import Path
import requests

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
MASTER_PATH = DATA / "dhan_api_scrip_master.csv"
INDEX_PATH = DATA / "dhan_api_scrip_master_index.json"
_DEFAULT_MASTER_PATH = MASTER_PATH
_DEFAULT_INDEX_PATH = INDEX_PATH
MASTER_URL = "https://images.dhan.co/api-data/api-scrip-master.csv"
INDEX_SCHEMA_VERSION = 2

def _index_path_for(master_path: Path | None = None) -> Path:
    master = master_path or MASTER_PATH
    if master == _DEFAULT_MASTER_PATH:
        return _DEFAULT_INDEX_PATH
    return master.with_suffix(master.suffix + ".index.json")


def download_master():
    DATA.mkdir(parents=True, exist_ok=True)
    r = requests.get(MASTER_URL, timeout=30)
    r.raise_for_status()
    tmp = MASTER_PATH.with_name(f".{MASTER_PATH.name}.tmp")
    tmp.write_bytes(r.content)
    os.replace(tmp, MASTER_PATH)
    build_master_index()
    print("DHAN_MASTER_DOWNLOADED")
    print(str(MASTER_PATH))
    print("SIZE_BYTES:", MASTER_PATH.stat().st_size)

def _get(row, names):
    for n in names:
        if n in row:
            return str(row.get(n, "")).strip()
    return ""

def _load_rows():
    if not MASTER_PATH.exists():
        raise FileNotFoundError("Master missing. Run: python3 -m app.instruments download")
    with MASTER_PATH.open(newline="", errors="ignore") as f:
        reader = csv.DictReader(f)
        return list(reader), reader.fieldnames or []


def _symbol_candidates(row: dict[str, str]) -> tuple[str, set[str], dict[str, str]]:
    exch = _get(row, ["SEM_EXM_EXCH_ID", "EXCH_ID", "exchange"]).upper()
    segment = _get(row, ["SEM_SEGMENT", "SEGMENT", "segment"]).upper()
    sec_id = _get(row, ["SEM_SMST_SECURITY_ID", "SECURITY_ID", "securityId", "security_id"])
    trading_symbol = _get(row, ["SEM_TRADING_SYMBOL", "TRADING_SYMBOL"]).upper()
    custom_symbol = _get(row, ["SEM_CUSTOM_SYMBOL", "CUSTOM_SYMBOL", "DISPLAY_NAME"]).upper()
    symbol_name = _get(row, ["SEM_SYMBOL_NAME", "SYMBOL_NAME", "SM_SYMBOL_NAME"]).upper()
    instrument = _get(row, ["SEM_INSTRUMENT_NAME", "INSTRUMENT_NAME", "INSTRUMENT"]).upper()
    fields = {
        "security_id": sec_id,
        "exchange": exch,
        "segment": segment,
        "instrument": instrument,
        "trading_symbol": trading_symbol,
        "custom_symbol": custom_symbol,
        "symbol_name": symbol_name,
    }
    possible = {
        trading_symbol,
        custom_symbol,
        symbol_name,
        trading_symbol.replace("-EQ", ""),
        custom_symbol.replace("-EQ", ""),
    }
    return sec_id, {item for item in possible if item}, fields


def build_master_index(master_path: Path | None = None) -> dict:
    master = master_path or MASTER_PATH
    rows, _cols = _load_rows() if master == MASTER_PATH else _load_rows_from(master)
    symbols: dict[str, dict] = {}
    for row in rows:
        sec_id, possible, fields = _symbol_candidates(row)
        if (
            not sec_id.isdigit()
            or (fields["exchange"] and fields["exchange"] != "NSE")
            or (fields["segment"] and fields["segment"] not in {"E", "EQ", "EQUITY"})
        ):
            continue
        for symbol in possible:
            score = _score_candidate(symbol, fields)
            if score <= 0:
                continue
            candidate = {**fields, "score": score}
            current = symbols.get(symbol)
            if not current or candidate["score"] > current.get("score", -1):
                symbols[symbol] = candidate
            elif candidate["score"] == current.get("score") and sec_id != current.get("security_id"):
                current["ambiguous"] = True
    payload = {
        "schema_version": INDEX_SCHEMA_VERSION,
        "status": "DHAN_MASTER_INDEX_READY",
        "source": str(master),
        "source_mtime_ns": master.stat().st_mtime_ns if master.exists() else None,
        "symbol_count": len(symbols),
        "symbols": symbols,
    }
    index_path = _index_path_for(master)
    index_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = index_path.with_name(f".{index_path.name}.tmp")
    tmp.write_text(json.dumps(payload, indent=2, default=str))
    os.replace(tmp, index_path)
    return payload


def _load_rows_from(master: Path) -> tuple[list[dict], list[str]]:
    if not master.exists():
        raise FileNotFoundError("Master missing. Run: python3 -m app.instruments download")
    with master.open(newline="", errors="ignore") as f:
        reader = csv.DictReader(f)
        return list(reader), reader.fieldnames or []


def _score_candidate(symbol: str, fields: dict[str, str]) -> int:
    trading_symbol = fields.get("trading_symbol", "")
    custom_symbol = fields.get("custom_symbol", "")
    symbol_name = fields.get("symbol_name", "")
    instrument = fields.get("instrument", "")
    exact_tokens = {symbol, f"{symbol}-EQ", f"{symbol} EQ", f"{symbol}-EQUITY"}
    score = 0
    if trading_symbol in exact_tokens:
        score = 100
    elif custom_symbol in exact_tokens:
        score = 95
    elif symbol_name in exact_tokens:
        score = 90
    elif trading_symbol.replace("-EQ", "") == symbol:
        score = 88
    elif custom_symbol.replace("-EQ", "") == symbol:
        score = 85
    if instrument not in {"EQUITY", "EQ", "EQUITIES"}:
        return 0
    return score


def _load_index() -> dict:
    index_path = _index_path_for()
    try:
        if index_path.exists() and MASTER_PATH.exists():
            payload = json.loads(index_path.read_text())
            if (isinstance(payload, dict)
                    and payload.get("schema_version") == INDEX_SCHEMA_VERSION
                    and payload.get("source_mtime_ns") == MASTER_PATH.stat().st_mtime_ns):
                return payload if isinstance(payload, dict) else {}
    except Exception:
        pass
    try:
        return build_master_index()
    except Exception:
        return {}

def find_security_ids(symbols):
    symbols = [s.upper().strip() for s in symbols]
    wanted = set(symbols)
    mapping = {}
    debug = {symbol: {"error": "No exact NSE equity match found", "candidates_seen": []} for symbol in symbols}

    index = _load_index()
    indexed = index.get("symbols") if isinstance(index.get("symbols"), dict) else {}
    if indexed:
        for symbol in symbols:
            candidate = indexed.get(symbol)
            if isinstance(candidate, dict):
                debug[symbol] = candidate
                if not candidate.get("ambiguous"):
                    mapping[symbol] = str(candidate.get("security_id"))
        missing = [s for s in symbols if s not in mapping]
        return {"mapping": mapping, "missing": missing, "debug": debug, "indexed_cache_used": True}

    rows, cols = _load_rows()

    for row in rows:
        sec_id, possible, fields = _symbol_candidates(row)
        exch = fields["exchange"]
        segment = fields["segment"]
        if not sec_id.isdigit() or (exch and exch != "NSE") or (segment and segment not in {"E", "EQ", "EQUITY"}):
            continue

        for symbol in wanted.intersection(possible):
            score = _score_candidate(symbol, fields)
            if score <= 0:
                continue
            candidate = {"security_id": sec_id, "score": score, "exchange": exch, "segment": segment, **fields}
            current = debug.get(symbol)
            if not current or current.get("error") or candidate["score"] > current.get("score", -1):
                mapping[symbol] = sec_id
                debug[symbol] = candidate
            elif candidate["score"] == current.get("score") and sec_id != current.get("security_id"):
                current["ambiguous"] = True
                mapping.pop(symbol, None)

    missing = [s for s in symbols if s not in mapping]
    return {"mapping": mapping, "missing": missing, "debug": debug}

def inspect_symbol(symbol):
    rows, cols = _load_rows()
    symbol = symbol.upper().strip()
    results = []

    for row in rows:
        joined = " ".join(str(v).upper() for v in row.values())
        if symbol in joined and "NSE" in joined:
            results.append({
                "security_id": _get(row, ["SEM_SMST_SECURITY_ID", "SECURITY_ID", "securityId", "security_id"]),
                "exchange": _get(row, ["SEM_EXM_EXCH_ID", "EXCH_ID", "exchange"]),
                "segment": _get(row, ["SEM_SEGMENT", "SEGMENT", "segment"]),
                "instrument": _get(row, ["SEM_INSTRUMENT_NAME", "INSTRUMENT_NAME", "INSTRUMENT"]),
                "trading_symbol": _get(row, ["SEM_TRADING_SYMBOL", "TRADING_SYMBOL"]),
                "custom_symbol": _get(row, ["SEM_CUSTOM_SYMBOL", "CUSTOM_SYMBOL", "DISPLAY_NAME"]),
                "symbol_name": _get(row, ["SEM_SYMBOL_NAME", "SYMBOL_NAME", "SM_SYMBOL_NAME"]),
            })
    return results[:30]

def main():
    p = argparse.ArgumentParser()
    p.add_argument("command", choices=["download", "map", "inspect"])
    p.add_argument("--symbols", default="")
    p.add_argument("--symbol", default="")
    args = p.parse_args()

    if args.command == "download":
        download_master()
    elif args.command == "map":
        symbols = [s.strip().upper() for s in args.symbols.split(",") if s.strip()]
        print(find_security_ids(symbols))
    else:
        print(inspect_symbol(args.symbol))

if __name__ == "__main__":
    main()
