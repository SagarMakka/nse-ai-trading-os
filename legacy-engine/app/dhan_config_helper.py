import argparse
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ENV_PATH = ROOT / ".env"

SENSITIVE_KEYS = {
    "DHAN_CLIENT_ID",
    "DHAN_ACCESS_TOKEN",
}

def load_env_lines():
    if not ENV_PATH.exists():
        return []
    return ENV_PATH.read_text().splitlines()

def save_env_value(key, value):
    lines = load_env_lines()
    updated = False
    new_lines = []

    for line in lines:
        if line.startswith(key + "="):
            new_lines.append(f"{key}={value}")
            updated = True
        else:
            new_lines.append(line)

    if not updated:
        new_lines.append(f"{key}={value}")

    ENV_PATH.write_text("\n".join(new_lines).strip() + "\n")

def show_safe_env():
    lines = load_env_lines()
    for line in lines:
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        if key in SENSITIVE_KEYS and value:
            print(f"{key}=***SET***")
        else:
            print(line)

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["show", "set-client-id", "set-token", "set-data-demo", "set-data-dhan"])
    parser.add_argument("--value", default="")
    args = parser.parse_args()

    if args.command == "show":
        show_safe_env()

    elif args.command == "set-client-id":
        if not args.value.strip():
            print("ERROR: --value required")
            return
        save_env_value("DHAN_CLIENT_ID", args.value.strip())
        print("DHAN_CLIENT_ID_SET")

    elif args.command == "set-token":
        if not args.value.strip():
            print("ERROR: --value required")
            return
        save_env_value("DHAN_ACCESS_TOKEN", args.value.strip())
        print("DHAN_ACCESS_TOKEN_SET")

    elif args.command == "set-data-demo":
        save_env_value("DATA_PROVIDER", "DEMO")
        print("DATA_PROVIDER=DEMO")

    elif args.command == "set-data-dhan":
        save_env_value("DATA_PROVIDER", "DHAN")
        print("DATA_PROVIDER=DHAN")

if __name__ == "__main__":
    main()
