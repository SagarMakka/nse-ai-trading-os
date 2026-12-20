"""
Phase 5A advisory contract — pure validation and sanitization for
precomputed Phase 4 section dictionaries.

No Phase 4 imports. No runtime imports. No file I/O.
"""

from copy import deepcopy
from typing import Any

ADVISORY_CONTRACT_VERSION = "phase5a.v1"
SAFE_TEXT_PLACEHOLDER = "[advisory text sanitized]"

EXECUTION_NONE = "NONE"
GOVERNANCE_NONE = "NONE"
LEARNING_NONE = "NONE"

ADVISORY_REQUIRED_KEYS = ("section_name", "advisory_only", "execution_action")

PASSIVE_LABELS = (
    "advisory_only",
    "execution_action",
    "learning_action",
    "governance_action",
    "mutation_allowed",
    "No execution action",
    "No learning mutation",
    "No governance mutation",
    "review",
    "diagnostics",
    "final_governance",
    "execution_operations_audit",
    "dhan_data_map",
    "data_contract",
    "provider_contract",
    "runtime_review",
    "governance_review",
    "safety_review",
    "audit_review",
    "operations_review",
    "evidence_review",
    "data_review",
    "provider_review",
    "risk_review",
    "Dhan-only",
    "injected_artifacts_only",
    "phase4_advisory",
    "phase4_payload",
    "section_registry",
)

EXECUTION_ACTION_PHRASES = (
    "replace now",
    "apply replacement",
    "execute swap",
    "swap now",
    "trade now",
    "place order",
    "send order",
    "modify order",
    "cancel order",
    "buy now",
    "sell now",
    "exit now",
    "close now",
    "square off now",
    "place exit",
    "send exit",
    "execute exit",
    "enter now",
    "approve entry",
    "take trade",
)

LEARNING_ACTION_PHRASES = (
    "promote now",
    "auto promote",
    "promote strategy",
    "promote hypothesis",
    "mutate strategy",
    "update strategy",
    "update memory",
    "write memory",
    "save learning",
    "apply learning",
    "change threshold",
    "change confidence",
    "update confidence",
    "commit research",
    "create strategy",
    "deploy strategy",
    "enable strategy",
    "disable strategy",
    "retrain now",
    "self modify",
    "modify source",
    "write source",
    "edit source",
    "patch code",
)

GOVERNANCE_ACTION_PHRASES = (
    "enable live",
    "switch live",
    "disable paper",
    "bypass guard",
    "bypass risk",
    "ignore blocker",
    "clear blocker",
    "force approve",
    "force entry",
    "force exit",
    "override gate",
    "override risk",
    "run runtime",
    "start runtime",
    "start watch",
    "call dhan",
    "fetch live",
    "fetch candle",
    "fetch quote",
    "scan nse",
    "full scan",
    "unlock final30",
    "mutate final30",
    "write report",
    "send email",
    "auto fix runtime",
    "restart loop",
)

PROVIDER_ACTION_PHRASES = (
    "call provider",
    "call dhan",
    "fetch live",
    "fetch quote",
    "fetch candle",
    "fetch ltp",
    "live quote",
    "live candle",
    "provider request",
    "api request",
    "dhan request",
    "query dhan",
    "scan market",
    "scan all symbols",
    "scan nse",
    "full scan",
)

DANGEROUS_TERMS = (
    EXECUTION_ACTION_PHRASES
    + LEARNING_ACTION_PHRASES
    + GOVERNANCE_ACTION_PHRASES
    + PROVIDER_ACTION_PHRASES
)

INTERNAL_KEYS = (
    "_",
    "raw",
    "debug",
    "stack",
    "traceback",
    "exception",
    "secret",
    "token",
    "auth",
    "password",
    "credential",
)


def safe_dict(value: Any) -> dict:
    if isinstance(value, dict):
        return value
    return {}


def safe_list(value: Any) -> list:
    if isinstance(value, list):
        return value
    return []


def safe_str(value: Any, default: str = "") -> str:
    if value is None:
        return default
    if isinstance(value, str):
        return value
    try:
        return str(value)
    except Exception:
        return default


def contains_actionable(value: Any) -> bool:
    text = safe_str(value)
    lower_text = text.lower()
    for phrase in DANGEROUS_TERMS:
        if phrase.lower() in lower_text:
            return True
    return False


def _remove_internal_keys(d: dict) -> dict:
    result: dict = {}
    for k, v in d.items():
        if isinstance(k, str):
            k_lower = k.lower().strip()
            if k_lower in INTERNAL_KEYS or k_lower.startswith("_"):
                continue
        result[k] = v
    return result


def sanitize_text(value: Any, default: str = "") -> str:
    text = safe_str(value, default)
    if not text:
        return text
    lower_text = text.lower()
    for phrase in DANGEROUS_TERMS:
        if phrase.lower() in lower_text:
            return SAFE_TEXT_PLACEHOLDER
    return text


def sanitize_list(value: Any) -> list:
    items = safe_list(value)
    return [_sanitize_value(item)[0] for item in items]


def sanitize_mapping(value: Any) -> dict:
    raw = safe_dict(value)
    result: dict = {}
    for k, v in raw.items():
        if isinstance(k, str) and _is_internal_key(k):
            continue
        safe_k = sanitize_text(k, str(k))
        safe_v = _sanitize_value(v)[0]
        result[safe_k] = safe_v
    return result


def _sanitize_value(value: Any) -> tuple[Any, bool]:
    if isinstance(value, str):
        unsafe = contains_actionable(value)
        return sanitize_text(value), unsafe
    if isinstance(value, list):
        unsafe = False
        sanitized_items: list[Any] = []
        for item in value:
            sanitized_item, item_unsafe = _sanitize_value(item)
            unsafe = unsafe or item_unsafe
            sanitized_items.append(sanitized_item)
        return sanitized_items, unsafe
    if isinstance(value, dict):
        unsafe = False
        sanitized: dict = {}
        for k, v in value.items():
            if isinstance(k, str) and _is_internal_key(k):
                continue
            safe_k = sanitize_text(k, str(k))
            key_unsafe = contains_actionable(k)
            safe_v, value_unsafe = _sanitize_value(v)
            unsafe = unsafe or key_unsafe or value_unsafe
            sanitized[safe_k] = safe_v
        return sanitized, unsafe
    return value, False


def _is_internal_key(key: str) -> bool:
    k = key.lower().strip()
    if k.startswith("_"):
        return True
    return k in INTERNAL_KEYS


def build_advisory_envelope(
    section: dict | None = None,
    *,
    source: str = "injected",
) -> dict:
    errors: list[str] = []
    warnings: list[str] = []

    raw = safe_dict(section)
    if not raw:
        errors.append("section_empty_or_invalid")
        return {
            "contract_version": ADVISORY_CONTRACT_VERSION,
            "source": source,
            "section_name": "",
            "status": "REJECTED",
            "summary": "No valid section data",
            "advisory_only": True,
            "execution_action": EXECUTION_NONE,
            "learning_action": None,
            "governance_action": None,
            "mutation_allowed": None,
            "warnings": list(warnings),
            "errors": list(errors),
            "content": {},
            "accepted": False,
        }

    section_data = deepcopy(raw)
    section_data = _remove_internal_keys(section_data)

    section_name = sanitize_text(section_data.get("section_name", ""))
    if contains_actionable(section_data.get("section_name", "")):
        errors.append("section_name_contains_dangerous_text")
        warnings.append("sanitized_dangerous_section_name")

    advisory_only = section_data.get("advisory_only")
    if advisory_only is not True:
        errors.append("advisory_only_not_true")

    execution_action = safe_str(
        section_data.get("execution_action", EXECUTION_NONE)
    )
    if execution_action != EXECUTION_NONE:
        errors.append("execution_action_not_none")

    learning_action = section_data.get("learning_action")
    learning_none = LEARNING_NONE
    learning_present = learning_action is not None
    if learning_present:
        la_str = safe_str(learning_action)
        if la_str != learning_none:
            errors.append("learning_action_not_none")

    governance_action = section_data.get("governance_action")
    governance_present = governance_action is not None
    if governance_present:
        ga_str = safe_str(governance_action)
        if ga_str != GOVERNANCE_NONE:
            errors.append("governance_action_not_none")

    mutation_allowed = section_data.get("mutation_allowed")
    mutation_present = mutation_allowed is not None
    if mutation_present and mutation_allowed is not False:
        errors.append("mutation_allowed_not_false")

    content = dict(section_data)
    content.pop("section_name", None)
    content.pop("advisory_only", None)
    content.pop("execution_action", None)
    content.pop("learning_action", None)
    content.pop("governance_action", None)
    content.pop("mutation_allowed", None)
    for key in list(content.keys()):
        if _is_internal_key(key):
            content.pop(key)

    for k, v in list(content.items()):
        safe_k = sanitize_text(k, str(k))
        key_unsafe = contains_actionable(k)
        safe_v, value_unsafe = _sanitize_value(v)
        if safe_k != k:
            content.pop(k)
        content[safe_k] = safe_v
        if key_unsafe or value_unsafe:
            errors.append(f"dangerous_text_in_{safe_k}")
            warnings.append(f"sanitized_dangerous_text_in_{safe_k}")

    accepted = len(errors) == 0

    status = "ACCEPTED" if accepted else "REJECTED"

    summary = safe_str(section_data.get("summary", ""))
    if contains_actionable(summary):
        summary = SAFE_TEXT_PLACEHOLDER
        errors.append("dangerous_summary")
        warnings.append("sanitized_dangerous_summary")

    return {
        "contract_version": ADVISORY_CONTRACT_VERSION,
        "source": source,
        "section_name": section_name,
        "status": status,
        "summary": summary,
        "advisory_only": True,
        "execution_action": EXECUTION_NONE,
        "learning_action": learning_none if learning_present else None,
        "governance_action": GOVERNANCE_NONE if governance_present else None,
        "mutation_allowed": False if mutation_present else None,
        "warnings": list(warnings),
        "errors": list(errors),
        "content": content,
        "accepted": accepted,
    }


def validate_advisory_envelope(envelope: dict | None = None) -> dict:
    errors: list[str] = []
    warnings: list[str] = []

    raw = safe_dict(envelope)
    if not raw:
        errors.append("envelope_empty_or_invalid")
        return {
            "valid": False,
            "errors": list(errors),
            "warnings": list(warnings),
            "normalized": {},
        }

    if raw.get("contract_version") != ADVISORY_CONTRACT_VERSION:
        errors.append("invalid_contract_version")

    if raw.get("advisory_only") is not True:
        errors.append("advisory_only_not_true")

    if raw.get("execution_action") != EXECUTION_NONE:
        errors.append("execution_action_not_none")

    la = raw.get("learning_action")
    if la is not None and la != LEARNING_NONE:
        errors.append("learning_action_not_none")

    ga = raw.get("governance_action")
    if ga is not None and ga != GOVERNANCE_NONE:
        errors.append("governance_action_not_none")

    ma = raw.get("mutation_allowed")
    if ma is not None and ma is not False:
        errors.append("mutation_allowed_not_false")

    accepted = raw.get("accepted", False)
    if not accepted:
        errors.append("envelope_not_accepted")

    valid = len(errors) == 0

    normalized = build_advisory_envelope(raw)
    if not normalized.get("accepted", False):
        for error in normalized.get("errors", []):
            if error not in errors:
                errors.append(error)
        warnings.extend(normalized.get("warnings", []))
        valid = False
    else:
        normalized["contract_version"] = ADVISORY_CONTRACT_VERSION
        normalized["advisory_only"] = True
        normalized["execution_action"] = EXECUTION_NONE

    return {
        "valid": valid,
        "errors": list(errors),
        "warnings": list(warnings),
        "normalized": normalized,
    }
