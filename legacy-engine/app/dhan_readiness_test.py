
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
