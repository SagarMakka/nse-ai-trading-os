from datetime import datetime, timezone
from app.storage import append_json

SECRET_KEY_FRAGMENTS = ("token", "secret", "password", "authorization", "access-token", "clientid", "client_id", "dhanclientid")

def now():
    return datetime.now(timezone.utc).isoformat()


def sanitize_payload(value):
    if isinstance(value, dict):
        clean = {}
        for key, item in value.items():
            key_text = str(key).replace("_", "").lower()
            if any(fragment in key_text for fragment in SECRET_KEY_FRAGMENTS):
                clean[key] = "***REDACTED***" if item else item
            else:
                clean[key] = sanitize_payload(item)
        return clean
    if isinstance(value, list):
        return [sanitize_payload(item) for item in value]
    return value


def audit(event, payload):
    append_json("audit_log.json", {"time": now(), "event": event, "payload": sanitize_payload(payload)})

def trade(event, payload):
    append_json("trade_journal.json", {"time": now(), "event": event, "payload": sanitize_payload(payload)})
