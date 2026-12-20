from __future__ import annotations

import hashlib
import json
import re
from copy import deepcopy
from datetime import datetime, timezone
from typing import Any


MUTATION_ENABLED_BY_DEFAULT = False

DEFAULT_REPLACEMENT_POLICY: dict[str, Any] = {
    "mutation_after_lock_enabled": False,
    "final30_intraday_replacement_enabled": False,
    "max_replacements_per_day": 0,
    "replacements_used_today": 0,
    "min_minutes_between_replacements": 30,
    "last_replacement_at": None,
    "dry_run_only": True,
    "min_score_delta": 10.0,
}

AUDIT_FILE = "final30_replacement_audit.json"
LOCK_FILE = "final_30_today.json"
LOCK_ARCHIVE_PREFIX = "final_30_locked_"
LOCK_ARCHIVE_SUFFIX = ".json"
SYMBOL_RE = re.compile(r"^[A-Z0-9&.-]{1,24}$")


def _safe_str(value: Any, default: str = "") -> str:
    if value is None:
        return default
    try:
        return str(value)
    except Exception:
        return default


def _safe_float(value: Any, default: float | None = None) -> float | None:
    if value is None:
        return default
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _safe_int(value: Any, default: int = 0) -> int:
    if value is None:
        return default
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _paper_only_safety_safe(safety: dict | None) -> tuple[bool, list[str]]:
    if not isinstance(safety, dict):
        return False, ["NO_PAPER_ONLY_SAFETY_BLOCK"]
    failures: list[str] = []
    checks: dict[str, Any] = {
        "LIVE_NOT_ALLOWED": True,
        "live_order_enabled": False,
        "allow_live_trading": False,
        "real_broker_order_path_called": False,
        "credentials_printed": False,
    }
    for key, expected in checks.items():
        actual = safety.get(key)
        if actual != expected:
            failures.append(f"{key}={actual!r}_EXPECTED_{expected!r}")
    if failures:
        return False, failures
    return True, []


def _build_mutation_policy(
    lock_payload: dict,
    policy_override: dict | None = None,
) -> dict:
    pol = deepcopy(DEFAULT_REPLACEMENT_POLICY)
    existing = lock_payload.get("replacement_policy", {})
    if isinstance(existing, dict):
        for k in pol:
            if k in existing:
                pol[k] = deepcopy(existing[k])
    if isinstance(policy_override, dict):
        for k, value in policy_override.items():
            if k not in pol:
                continue
            if k in {
                "mutation_after_lock_enabled",
                "final30_intraday_replacement_enabled",
                "dry_run_only",
            }:
                if bool(pol.get(k)) is True:
                    pol[k] = deepcopy(value)
                continue
            if k == "max_replacements_per_day":
                existing_max = _safe_int(pol.get(k), 0)
                override_max = _safe_int(value, existing_max)
                pol[k] = min(existing_max, override_max)
                continue
            pol[k] = deepcopy(value)
    return pol


def _check_cooldown(
    policy: dict,
    now: str | None = None,
) -> tuple[bool, str | None]:
    last_at = policy.get("last_replacement_at")
    if last_at is None:
        return True, None
    try:
        last = datetime.fromisoformat(last_at)
    except (TypeError, ValueError):
        return True, None
    current = datetime.fromisoformat(now) if now else datetime.now(timezone.utc)
    diff_minutes = (current - last).total_seconds() / 60.0
    min_minutes = _safe_int(policy.get("min_minutes_between_replacements"), 30)
    if diff_minutes < min_minutes:
        remaining = round(min_minutes - diff_minutes, 1)
        return False, f"COOLDOWN_ACTIVE_{remaining}_MIN_REMAINING"
    return True, None


def _candidate_fresh_ok(candidate: dict) -> bool:
    if bool(candidate.get("stale")):
        return False
    if bool(candidate.get("cache_fallback")):
        return False
    has_fresh_ltp = bool(candidate.get("fresh_ltp"))
    has_current_day_validated = bool(candidate.get("current_day_validated"))
    has_fresh_candle = bool(candidate.get("fresh_candle"))
    if not has_fresh_candle:
        return False
    if not (has_fresh_ltp or has_current_day_validated):
        return False
    return True


def _valid_symbol(symbol: Any) -> bool:
    sym = _safe_str(symbol).strip()
    return bool(sym and SYMBOL_RE.fullmatch(sym))


def _allowed_lock_path(name: str) -> bool:
    if name == LOCK_FILE:
        return True
    return name.startswith(LOCK_ARCHIVE_PREFIX) and name.endswith(LOCK_ARCHIVE_SUFFIX)


def _compute_lock_hash(payload: dict) -> str:
    symbols = ",".join(str(s) for s in payload.get("symbols") or [])
    raw = f"{payload.get('date')}|{payload.get('status')}|{symbols}"
    return hashlib.sha256(raw.encode()).hexdigest()[:16]


def _build_mutated_lock(
    lock_payload: dict,
    replace_out: str,
    replace_in: str,
    pulse_candidates: list[dict] | None,
    pol: dict,
    now: str | None,
) -> dict:
    new_payload = deepcopy(lock_payload)
    ts = now if now else _utc_now()

    sym_list = new_payload.get("symbols", [])
    f30_list = new_payload.get("final_30_symbols", [])
    cand_list = new_payload.get("candidates", [])

    out_sym_idx = None
    for i, sym in enumerate(sym_list):
        if _safe_str(sym) == replace_out:
            out_sym_idx = i
            break

    out_f30_idx = None
    for i, sym in enumerate(f30_list):
        if _safe_str(sym) == replace_out:
            out_f30_idx = i
            break

    out_cand_idx = None
    for i, c in enumerate(cand_list):
        if _safe_str(c.get("symbol")) == replace_out:
            out_cand_idx = i
            break

    in_candidate = None
    if pulse_candidates:
        for c in pulse_candidates:
            if _safe_str(c.get("symbol")) == replace_in:
                in_candidate = deepcopy(c)
                break

    if in_candidate is None:
        in_candidate = {
            "symbol": replace_in,
            "fresh_ltp": True,
            "fresh_candle": True,
            "current_day_validated": True,
            "validation_source": "FINAL30_REPLACEMENT",
            "candidate_normalization_applied": True,
        }

    if out_sym_idx is not None:
        new_payload["symbols"][out_sym_idx] = replace_in
    if out_f30_idx is not None:
        new_payload["final_30_symbols"][out_f30_idx] = replace_in
    if out_cand_idx is not None:
        new_payload["candidates"][out_cand_idx] = in_candidate

    pol_copy = deepcopy(pol)
    pol_copy["replacements_used_today"] = _safe_int(pol.get("replacements_used_today"), 0) + 1
    pol_copy["last_replacement_at"] = ts
    pol_copy["last_replacement_out"] = replace_out
    pol_copy["last_replacement_in"] = replace_in
    pol_copy["cooldown_active"] = True
    new_payload["replacement_policy"] = pol_copy

    new_payload["updated_at"] = ts
    new_payload["last_replacement_at"] = ts
    new_payload["lock_hash"] = _compute_lock_hash(new_payload)

    return new_payload


def _validate_mutated_lock(
    old_payload: dict,
    new_payload: dict,
    replace_out: str,
    replace_in: str,
) -> dict:
    errors: list[str] = []

    old_symbols = old_payload.get("symbols", [])
    new_symbols = new_payload.get("symbols", [])
    old_f30 = old_payload.get("final_30_symbols", [])
    new_f30 = new_payload.get("final_30_symbols", [])
    new_candidates = new_payload.get("candidates", [])

    if len(new_symbols) != len(old_symbols):
        errors.append(f"SYMBOL_COUNT_MISMATCH: {len(new_symbols)} vs {len(old_symbols)}")
    if len(new_f30) != len(old_f30):
        errors.append(f"FINAL30_COUNT_MISMATCH: {len(new_f30)} vs {len(old_f30)}")
    if len(new_candidates) != len(old_payload.get("candidates", [])):
        errors.append(f"CANDIDATE_COUNT_MISMATCH: {len(new_candidates)} vs {len(old_payload.get('candidates', []))}")

    if len(new_symbols) != len(set(new_symbols)):
        errors.append("SYMBOLS_NOT_UNIQUE")
    if len(new_f30) != len(set(new_f30)):
        errors.append("FINAL30_SYMBOLS_NOT_UNIQUE")

    if replace_out not in old_symbols:
        errors.append(f"REPLACE_OUT_NOT_IN_OLD_SYMBOLS: {replace_out}")
    if replace_out not in old_f30:
        errors.append(f"REPLACE_OUT_NOT_IN_OLD_FINAL30: {replace_out}")
    if replace_in in old_symbols:
        errors.append(f"REPLACE_IN_ALREADY_IN_OLD_SYMBOLS: {replace_in}")
    if replace_in in old_f30:
        errors.append(f"REPLACE_IN_ALREADY_IN_OLD_FINAL30: {replace_in}")

    if replace_in not in new_symbols:
        errors.append(f"REPLACE_IN_NOT_IN_NEW_SYMBOLS: {replace_in}")
    if replace_out in new_symbols:
        errors.append(f"REPLACE_OUT_STILL_IN_NEW_SYMBOLS: {replace_out}")

    in_candidate = None
    for c in new_candidates:
        if _safe_str(c.get("symbol")) == replace_in:
            in_candidate = c
            break
    if in_candidate is None:
        errors.append(f"REPLACE_IN_CANDIDATE_MISSING: {replace_in}")
    elif not _candidate_fresh_ok(in_candidate):
        errors.append(f"REPLACE_IN_CANDIDATE_NOT_FRESH: {replace_in}")

    old_safety = old_payload.get("paper_only_safety")
    new_safety = new_payload.get("paper_only_safety")
    if old_safety != new_safety:
        errors.append("PAPER_ONLY_SAFETY_MODIFIED")

    return {
        "valid": len(errors) == 0,
        "errors": errors,
    }


def _write_audit_entry(
    old_payload: dict,
    new_payload: dict,
    plan: dict,
    pol: dict,
    gates: dict,
) -> None:
    from app.storage import read_json, write_json

    entry: dict[str, Any] = {
        "timestamp": _utc_now(),
        "event": "FINAL30_REPLACEMENT",
        "replace_out": _safe_str(plan.get("replace_out_symbol")),
        "replace_in": _safe_str(plan.get("replace_in_symbol")),
        "score_delta": plan.get("score_delta", 0.0),
        "old_symbols_count": len(old_payload.get("symbols", [])),
        "new_symbols_count": len(new_payload.get("symbols", [])),
        "replacements_used_today_before": _safe_int(pol.get("replacements_used_today"), 0),
        "replacements_used_today_after": _safe_int(pol.get("replacements_used_today"), 0) + 1,
        "gates_passed": all(gates.values()),
        "dry_run": False,
        "advisory_plan_decision": plan.get("decision"),
        "old_lock_hash": _safe_str(old_payload.get("lock_hash")),
        "new_lock_hash": _safe_str(new_payload.get("lock_hash")),
        "success": True,
    }

    existing = read_json(AUDIT_FILE, [])
    if not isinstance(existing, list):
        existing = []
    existing.append(entry)
    write_json(AUDIT_FILE, existing)


def evaluate_and_mutate_final30_replacement(
    *,
    lock_payload: dict | None = None,
    lock_path: str = "final_30_today.json",
    pulse_candidates: list[dict] | None = None,
    protected_symbols: list[str] | None = None,
    policy_override: dict | None = None,
    market_open: bool = False,
    eod_window_active: bool = True,
    kill_switch_active: bool = True,
    now: str | None = None,
    dry_run: bool = True,
) -> dict:
    if lock_payload is None:
        from app.storage import read_json

        lock_payload = read_json(lock_path, None)
        if lock_payload is None:
            return {
                "status": "LOCK_NOT_FOUND",
                "dry_run": dry_run,
                "reasons": ["LOCK_PAYLOAD_NOT_FOUND"],
                "gate_blockers": ["LOCK_PAYLOAD_NOT_FOUND"],
            }

    if not isinstance(lock_payload, dict):
        return {
            "status": "LOCK_NOT_FOUND",
            "dry_run": dry_run,
            "reasons": ["LOCK_PAYLOAD_INVALID"],
            "gate_blockers": ["LOCK_PAYLOAD_INVALID"],
        }

    pol = _build_mutation_policy(lock_payload, policy_override)

    from app.phase4.controlled_replacement import plan_controlled_replacement

    f30_rows = lock_payload.get("candidates", [])
    plan = plan_controlled_replacement(
        current_final30=f30_rows,
        pulse_candidates=pulse_candidates,
        protected_symbols=protected_symbols,
        policy=pol,
        now=now,
    )

    gates: dict[str, bool] = {}
    gate_blockers: list[str] = []

    gates["dry_run_false"] = not dry_run
    if dry_run:
        gate_blockers.append("DRY_RUN_TRUE")

    dry_run_only_disabled = not bool(pol.get("dry_run_only", True))
    gates["dry_run_only_disabled"] = dry_run_only_disabled
    if not dry_run_only_disabled:
        gate_blockers.append("DRY_RUN_ONLY_POLICY_ACTIVE")

    lock_path_allowed = _allowed_lock_path(lock_path)
    gates["lock_path_allowed"] = lock_path_allowed
    if not lock_path_allowed:
        gate_blockers.append(f"LOCK_PATH_NOT_ALLOWED_{lock_path}")

    mutation_enabled = bool(pol.get("mutation_after_lock_enabled"))
    gates["mutation_after_lock_enabled"] = mutation_enabled
    if not mutation_enabled:
        gate_blockers.append("MUTATION_AFTER_LOCK_DISABLED")

    replacement_enabled = bool(pol.get("final30_intraday_replacement_enabled"))
    gates["final30_intraday_replacement_enabled"] = replacement_enabled
    if not replacement_enabled:
        gate_blockers.append("FINAL30_INTRADAY_REPLACEMENT_DISABLED")

    safety = lock_payload.get("paper_only_safety")
    safety_safe, safety_failures = _paper_only_safety_safe(safety)
    gates["paper_only_safety_ok"] = safety_safe
    if not safety_safe:
        gate_blockers.extend(safety_failures)

    gates["market_open"] = bool(market_open)
    if not market_open:
        gate_blockers.append("MARKET_CLOSED")

    gates["eod_window_inactive"] = not bool(eod_window_active)
    if eod_window_active:
        gate_blockers.append("EOD_WINDOW_ACTIVE")

    gates["kill_switch_inactive"] = not bool(kill_switch_active)
    if kill_switch_active:
        gate_blockers.append("KILL_SWITCH_ACTIVE")

    used = _safe_int(pol.get("replacements_used_today"), 0)
    max_r = _safe_int(pol.get("max_replacements_per_day"), 0)
    cap_ok = used < max_r
    gates["cap_not_reached"] = cap_ok
    if not cap_ok:
        gate_blockers.append(f"REPLACEMENT_CAP_REACHED_{used}_OF_{max_r}")

    cooldown_ok, cooldown_reason = _check_cooldown(pol, now)
    gates["cooldown_elapsed"] = cooldown_ok
    if not cooldown_ok:
        gate_blockers.append(cooldown_reason or "COOLDOWN_ACTIVE")

    plan_decision = plan.get("decision", "BLOCKED")
    gates["plan_decision_ok"] = plan_decision == "REPLACEMENT_CANDIDATE_FOUND"
    if plan_decision != "REPLACEMENT_CANDIDATE_FOUND":
        gate_blockers.append(f"PLAN_DECISION_{plan_decision}")

    replace_out = plan.get("replace_out_symbol")
    replace_in = plan.get("replace_in_symbol")

    gates["replace_out_symbol_valid"] = _valid_symbol(replace_out)
    if replace_out and not gates["replace_out_symbol_valid"]:
        gate_blockers.append("REPLACE_OUT_SYMBOL_MALFORMED")

    gates["replace_in_symbol_valid"] = _valid_symbol(replace_in)
    if replace_in and not gates["replace_in_symbol_valid"]:
        gate_blockers.append("REPLACE_IN_SYMBOL_MALFORMED")

    gates["candidate_fresh"] = False
    gates["candidate_not_in_final30"] = False
    gates["candidate_not_protected"] = False
    gates["replace_out_not_protected"] = False
    gates["score_delta_ok"] = False

    if replace_in and pulse_candidates:
        in_candidate_data = None
        for c in pulse_candidates:
            if _safe_str(c.get("symbol")) == replace_in:
                in_candidate_data = c
                break
        if in_candidate_data is not None:
            candidate_fresh = _candidate_fresh_ok(in_candidate_data)
            gates["candidate_fresh"] = candidate_fresh
            if not candidate_fresh:
                gate_blockers.append("CANDIDATE_NOT_FRESH")

            f30_symbols_set = set(
                _safe_str(s) for s in lock_payload.get("final_30_symbols", [])
            )
            candidate_not_in_f30 = replace_in not in f30_symbols_set
            gates["candidate_not_in_final30"] = candidate_not_in_f30
            if not candidate_not_in_f30:
                gate_blockers.append("CANDIDATE_ALREADY_IN_FINAL30")

            protected = set(_safe_str(s) for s in (protected_symbols or []))
            candidate_not_protected = replace_in not in protected
            gates["candidate_not_protected"] = candidate_not_protected
            if not candidate_not_protected:
                gate_blockers.append("CANDIDATE_PROTECTED")

            replace_out_not_protected = replace_out not in protected
            gates["replace_out_not_protected"] = replace_out_not_protected
            if not replace_out_not_protected:
                gate_blockers.append("REPLACE_OUT_PROTECTED")

            score_delta = _safe_float(plan.get("score_delta"), 0.0) or 0.0
            min_delta = _safe_float(pol.get("min_score_delta"), 10.0) or 10.0
            delta_ok = score_delta >= min_delta
            gates["score_delta_ok"] = delta_ok
            if not delta_ok:
                gate_blockers.append(
                    f"SCORE_DELTA_{score_delta:.2f}_BELOW_MIN_{min_delta:.2f}"
                )
        else:
            gate_blockers.append("CANDIDATE_DATA_NOT_FOUND_IN_PULSE")
    elif replace_in and not pulse_candidates:
        gate_blockers.append("NO_PULSE_CANDIDATES_PROVIDED")

    all_gates_pass = all(gates.values())

    base_result: dict[str, Any] = {
        "status": "DRY_RUN" if dry_run else "BLOCKED",
        "dry_run": dry_run,
        "advisory_plan_decision": plan.get("decision"),
        "replace_out_symbol": replace_out,
        "replace_in_symbol": replace_in,
        "score_delta": plan.get("score_delta", 0.0),
        "gates": gates,
        "gate_blockers": gate_blockers,
        "plan": plan,
        "policy": pol,
        "write_success": False,
        "audit_write_success": None,
        "old_lock_hash": _safe_str(lock_payload.get("lock_hash")),
        "new_lock_hash": None,
    }

    if dry_run or not all_gates_pass:
        return base_result

    if not replace_out or not replace_in:
        base_result["status"] = "BLOCKED"
        base_result["gate_blockers"] = gate_blockers + (
            ["MISSING_REPLACE_OUT"] if not replace_out else []
        )
        base_result["gate_blockers"] = gate_blockers + (
            ["MISSING_REPLACE_IN"] if not replace_in else []
        )
        return base_result

    new_payload = _build_mutated_lock(
        lock_payload, replace_out, replace_in, pulse_candidates, pol, now,
    )

    validation = _validate_mutated_lock(
        lock_payload, new_payload, replace_out, replace_in,
    )
    if not validation["valid"]:
        base_result["status"] = "VALIDATION_FAILED"
        base_result["gate_blockers"] = gate_blockers + validation["errors"]
        base_result["new_payload"] = new_payload
        return base_result

    try:
        from app.final30_mutation_service import commit_final30_lock_payload

        commit_final30_lock_payload(
            new_payload,
            source_name="final30_replacement.evaluate_and_mutate_final30_replacement",
            write_legacy=True,
            mutation_reason="FINAL30_CONTROLLED_REPLACEMENT",
        )
    except Exception as exc:
        base_result["status"] = "LOCK_WRITE_FAILED"
        base_result["gate_blockers"] = gate_blockers + [f"LOCK_WRITE_FAILED_{exc}"]
        base_result["new_payload"] = new_payload
        return base_result

    base_result["write_success"] = True
    base_result["new_payload"] = new_payload
    base_result["new_lock_hash"] = _safe_str(new_payload.get("lock_hash"))

    try:
        _write_audit_entry(lock_payload, new_payload, plan, pol, gates)
        base_result["audit_write_success"] = True
    except Exception:
        base_result["audit_write_success"] = False

    base_result["status"] = "MUTATION_SUCCESS"
    return base_result
