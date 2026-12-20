import getpass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ENV_PATH = ROOT / ".env"

def update_env(key, value):
    lines = ENV_PATH.read_text().splitlines() if ENV_PATH.exists() else []
    out = []
    found = False

    for line in lines:
        if line.startswith(key + "="):
            out.append(f"{key}={value}")
            found = True
        else:
            out.append(line)

    if not found:
        out.append(f"{key}={value}")

    ENV_PATH.write_text("\n".join(out).strip() + "\n")

def main():
    print("DHAN CREDENTIAL SETUP")
    print("Do not share token screenshots publicly.")

    client_id = input("Enter DHAN_CLIENT_ID: ").strip()
    token = getpass.getpass("Enter DHAN_ACCESS_TOKEN hidden: ").strip()

    if not client_id or not token:
        print("ERROR: client id and token are required")
        return

    update_env("DHAN_CLIENT_ID", client_id)
    update_env("DHAN_ACCESS_TOKEN", token)

    print("DHAN_CREDENTIALS_SAVED")
    print("Token was not printed.")

if __name__ == "__main__":
    main()
