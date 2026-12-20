import argparse
from app.kill_switch import status, halt, resume

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["status", "halt", "resume"])
    parser.add_argument("--reason", default="Manual emergency halt")
    args = parser.parse_args()

    if args.command == "status":
        print(status())

    elif args.command == "halt":
        halt(args.reason)
        print("KILL_SWITCH_HALTED")
        print(status())

    elif args.command == "resume":
        resume()
        print("KILL_SWITCH_RESUMED")
        print(status())

if __name__ == "__main__":
    main()
