import json

from app import storage
from app.storage import read_json, write_json
from app.journal import audit


def strict_entry_status() -> dict:
    """Return fail-closed kill-switch evidence for order authorization.

    ``status()`` retains its historical reporting compatibility.  Entry
    authorization must distinguish an explicitly resumed switch from a missing,
    unreadable, corrupt, or ambiguous file, so it reads the active state root
    without invoking storage recovery/default creation.
    """

    path = storage.get_state_root() / "kill_switch.json"
    if not path.exists():
        return {
            "ok": False,
            "halted": None,
            "status": "KILL_SWITCH_STATE_MISSING",
            "reason": "kill_switch.json is required for paper entry",
        }
    try:
        value = json.loads(path.read_text())
    except (OSError, ValueError, TypeError) as exc:
        return {
            "ok": False,
            "halted": None,
            "status": "KILL_SWITCH_STATE_CORRUPT",
            "reason": type(exc).__name__,
        }
    if not isinstance(value, dict) or type(value.get("halted")) is not bool:
        return {
            "ok": False,
            "halted": None,
            "status": "KILL_SWITCH_STATE_UNKNOWN",
            "reason": "halted must be an explicit boolean",
        }
    if value["halted"]:
        return {
            "ok": False,
            "halted": True,
            "status": "KILL_SWITCH_HALTED",
            "reason": str(value.get("reason") or "Kill switch active"),
        }
    return {
        "ok": True,
        "halted": False,
        "status": "KILL_SWITCH_READY",
        "reason": str(value.get("reason") or ""),
    }


def status():
    value = read_json("kill_switch.json", {"halted": False, "reason": ""})
    if not isinstance(value, dict):
        return {"halted": False, "reason": ""}
    return {
        "halted": bool(value.get("halted")),
        "reason": str(value.get("reason") or ""),
    }

def is_halted():
    return bool(status().get("halted"))

def halt(reason="Manual halt"):
    payload = {"halted": True, "reason": reason}
    write_json("kill_switch.json", payload)
    audit("KILL_SWITCH_HALTED", payload)

def resume():
    payload = {"halted": False, "reason": ""}
    write_json("kill_switch.json", payload)
    audit("KILL_SWITCH_RESUMED", payload)
