from __future__ import annotations

from copy import deepcopy
from typing import Any

MODEL_VERSION = "CONTROLLED_INTRADAY_REPLACEMENT_V1"


def safe_float(value: Any, default: float | None = None) -> float | None:
    if value is None:
        return default
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def safe_str(value: Any, default: str = "") -> str:
    if value is None:
        return default
    try:
        return str(value)
    except Exception:
        return default


def safe_list(value: Any, default: list | None = None) -> list:
    if value is None:
        return default if default is not None else []
    if isinstance(value, list):
        return value
    return default if default is not None else []


def clamp_score(value: float, minimum: float = 0.0, maximum: float = 100.0) -> float:
    return max(minimum, min(maximum, float(value)))


def _pick_field(container: dict, *keys: str) -> Any:
    for k in keys:
        v = container.get(k)
        if v is not None:
            return v
    return None


def _public_recommendation_from_candidate_eval(eval_result: dict) -> dict:
    return {
        "candidate_symbol": eval_result.get("candidate_symbol"),
        "replace_symbol": eval_result.get("replace_symbol"),
        "replacement_score": eval_result.get("replacement_score"),
        "candidate_pulse_score": eval_result.get("candidate_pulse_score"),
        "removal_reason": eval_result.get("removal_reason"),
        "acceptance_reasons": eval_result.get("acceptance_reasons", []),
        "warnings": eval_result.get("warnings", []),
        "advisory_only": True,
    }


def build_policy(policy: dict | None = None) -> dict:
    defaults: dict[str, Any] = {
        "enabled": False,
        "max_override_slots": 3,
        "max_replacements_per_day": 3,
        "replacements_used_today": 0,
        "min_minutes_between_replacements": 30,
        "minutes_since_last_replacement": None,
        "min_pulse_score": 75.0,
        "min_liquidity_score": 60.0,
        "max_spread_bps": 35.0,
        "min_regime_confidence": 50.0,
        "allowed_regime_qualities": ["HIGH", "MEDIUM"],
        "require_evidence_board": False,
        "min_evidence_score": 50.0,
        "allow_stale_candidates": False,
        "allow_cache_fallback_candidates": False,
        "advisory_only": True,
    }
    result = deepcopy(defaults)
    if isinstance(policy, dict):
        for k, v in policy.items():
            if k in result and k != "advisory_only":
                if isinstance(v, (list, dict)):
                    result[k] = deepcopy(v)
                else:
                    result[k] = v
    result["advisory_only"] = True
    return result


def _normalize_position_like(items: Any, closed_markers: set[str]) -> list[dict]:
    result: list[dict] = []
    symbol_keys = ("symbol", "trading_symbol", "stock", "security", "instrument")
    status_keys = ("status", "state")
    if items is None:
        return result
    if isinstance(items, list):
        for item in items:
            if isinstance(item, dict):
                result.append(item)
        return result
    if isinstance(items, dict):
        if any(k in items for k in symbol_keys):
            result.append(items)
            return result
        for key, val in items.items():
            if isinstance(val, dict):
                result.append(val)
            else:
                result.append({"symbol": str(key), "status": str(val) if val is not None else None})
        return result
    return result


def extract_protected_symbols(
    current_positions: Any = None,
    pending_orders: Any = None,
) -> dict:
    closed_markers: set[str] = {"CLOSED", "EXITED", "FLAT", "SQUAREDOFF"}
    terminal_markers: set[str] = {"COMPLETE", "FILLED", "CANCELLED", "REJECTED", "EXPIRED"}
    symbol_keys = ("symbol", "trading_symbol", "stock", "security", "instrument")
    status_keys = ("status", "state")

    position_symbols: set[str] = set()
    order_symbols: set[str] = set()

    position_items = _normalize_position_like(current_positions, closed_markers)
    for item in position_items:
        sym = _pick_field(item, *symbol_keys)
        if not sym:
            continue
        status = _pick_field(item, *status_keys)
        status_upper = safe_str(status, "").upper()
        if status_upper in closed_markers:
            continue
        position_symbols.add(str(sym))

    order_items = _normalize_position_like(pending_orders, terminal_markers)
    for item in order_items:
        sym = _pick_field(item, *symbol_keys)
        if not sym:
            continue
        status = _pick_field(item, *status_keys)
        status_upper = safe_str(status, "").upper()
        if status_upper in terminal_markers:
            continue
        order_symbols.add(str(sym))

    protected: set[str] = position_symbols | order_symbols
    return {
        "position_symbols": sorted(position_symbols),
        "order_symbols": sorted(order_symbols),
        "protected_symbols": sorted(protected),
    }


def _find_replacement_target(
    candidate_symbol: str,
    final30_symbols: list[str],
    protected_set: set[str],
    pulse: dict | None,
) -> str | None:
    final30 = [s for s in final30_symbols if s != candidate_symbol and s not in protected_set]
    if not final30:
        return None

    candidates_list = safe_list(pulse.get("pulse_candidates") if isinstance(pulse, dict) else None, [])
    final30_pulse: dict[str, float] = {}
    for c in candidates_list:
        s = safe_str(c.get("symbol"))
        if s and s in final30:
            score = safe_float(c.get("pulse_score"), None)
            if score is not None:
                final30_pulse[s] = score

    with_pulse = [(s, final30_pulse[s]) for s in final30 if s in final30_pulse]
    if with_pulse:
        with_pulse.sort(key=lambda x: (x[1], x[0]))
        return with_pulse[0][0]

    final30.sort(reverse=True)
    return final30[0]


def build_override_slots(
    pulse: dict | None = None,
    final30_symbols: list[str] | None = None,
    policy: dict | None = None,
) -> list[dict]:
    pol = build_policy(policy)
    max_slots = int(pol.get("max_override_slots", 3))
    final30 = set(safe_list(final30_symbols, []))
    candidates = safe_list(pulse.get("pulse_candidates") if isinstance(pulse, dict) else None, [])

    eligible: list[dict] = []
    for c in candidates:
        sym = safe_str(c.get("symbol"))
        if not sym:
            continue
        if sym in final30:
            continue
        eligible.append(c)

    eligible.sort(key=lambda x: (
        -(safe_float(x.get("pulse_score"), 0.0) or 0.0),
        safe_str(x.get("symbol")),
    ))

    slots: list[dict] = []
    for i, c in enumerate(eligible[:max_slots]):
        sym = safe_str(c.get("symbol"))
        ps = safe_float(c.get("pulse_score"), 0.0) or 0.0
        sector = safe_str(c.get("sector"))
        c_warnings = safe_list(c.get("warnings"))

        reasons: list[str] = []
        if ps >= 75.0:
            reasons.append("STRONG_PULSE_SCORE")
        vol_ratio = safe_float(c.get("volume_ratio"), None)
        if vol_ratio is not None and vol_ratio > 1.5:
            reasons.append("HIGH_VOLUME")
        liq = safe_float(c.get("liquidity_score"), None)
        if liq is not None and liq >= 60.0:
            reasons.append("GOOD_LIQUIDITY")
        spread = safe_float(c.get("spread_bps"), None)
        if spread is not None and spread <= 35.0:
            reasons.append("LOW_SPREAD")

        slot_warnings = [w for w in c_warnings if isinstance(w, str)]

        slots.append({
            "symbol": sym,
            "rank": i + 1,
            "pulse_score": ps,
            "sector": sector,
            "reasons": reasons,
            "warnings": slot_warnings,
            "advisory_only": True,
        })

    return slots


def _check_evidence_weak(
    evidence_board: dict | None,
    pol: dict,
) -> tuple[bool, str | None]:
    if not bool(pol.get("require_evidence_board")):
        return False, None
    if not isinstance(evidence_board, dict) or not evidence_board:
        return True, "EVIDENCE_BOARD_WEAK"
    eb_score = safe_float(
        _pick_field(evidence_board, "evidence_score", "score", "board_score"),
        None,
    )
    min_eb = safe_float(pol.get("min_evidence_score"), 50.0) or 50.0
    if eb_score is None:
        return True, "EVIDENCE_BOARD_WEAK"
    if eb_score < min_eb:
        return True, "EVIDENCE_BOARD_WEAK"
    eb_status = safe_str(evidence_board.get("status"), "").upper()
    if eb_status in ("LOW", "WEAK", "DATA_INSUFFICIENT", "BLOCKED", "FAIL", "FAILED"):
        return True, "EVIDENCE_BOARD_WEAK"
    return False, None


def _check_regime_blocked(
    regime: dict | None,
    pol: dict,
) -> tuple[bool, str | None]:
    regime_quality: str | None = None
    if isinstance(regime, dict):
        regime_quality = safe_str(regime.get("regime_quality") or regime.get("quality"))
    allowed_q = pol.get("allowed_regime_qualities", ["HIGH", "MEDIUM"])
    allowed_qualities = [safe_str(q).upper() for q in allowed_q] if isinstance(allowed_q, list) else ["HIGH", "MEDIUM"]
    if regime_quality and regime_quality.upper() not in allowed_qualities:
        return True, "REGIME_CONFLICT"
    if isinstance(regime, dict):
        regime_confidence = safe_float(regime.get("confidence") or regime.get("confidence_score"), None)
        min_conf = safe_float(pol.get("min_regime_confidence"), 50.0) or 50.0
        if regime_confidence is not None and regime_confidence < min_conf:
            return True, "REGIME_CONFIDENCE_BELOW_THRESHOLD"
    return False, None


def _check_replacement_state_blocked(
    replacement_state: dict | None,
    pol: dict,
) -> tuple[bool, str | None]:
    rep_state = replacement_state or {}
    replacements_used = int(safe_float(rep_state.get("replacements_used_today"), 0.0) or 0)
    max_replacements = int(pol.get("max_replacements_per_day", 3))
    if replacements_used >= max_replacements:
        return True, "REPLACEMENT_LIMIT_REACHED"

    mins_since = safe_float(rep_state.get("minutes_since_last_replacement"), None)
    min_minutes = safe_float(pol.get("min_minutes_between_replacements"), 30.0) or 30.0
    if mins_since is not None and mins_since < min_minutes:
        return True, "REPLACEMENT_COOLDOWN_ACTIVE"

    if rep_state.get("cooldown_active"):
        return True, "REPLACEMENT_COOLDOWN_ACTIVE"

    return False, None


def evaluate_replacement_candidate(
    candidate: dict | None = None,
    final30_symbols: list[str] | None = None,
    protected_symbols: list[str] | None = None,
    regime: dict | None = None,
    evidence_board: dict | None = None,
    replacement_state: dict | None = None,
    policy: dict | None = None,
    pulse: dict | None = None,
) -> dict:
    pol = build_policy(policy)
    cand = candidate or {}

    sym = safe_str(cand.get("symbol"))
    if not sym:
        return {
            "accepted": False,
            "candidate_symbol": None,
            "replace_symbol": None,
            "replacement_score": 0.0,
            "candidate_pulse_score": 0.0,
            "removal_reason": "",
            "acceptance_reasons": [],
            "reasons": ["MISSING_SYMBOL"],
            "warnings": [],
            "blocked": True,
            "blocked_reason": "MISSING_SYMBOL",
            "advisory_only": True,
        }

    # --- Plan-level gates ---
    if not pol.get("enabled"):
        return {
            "accepted": False,
            "candidate_symbol": None,
            "replace_symbol": None,
            "replacement_score": 0.0,
            "candidate_pulse_score": 0.0,
            "removal_reason": "",
            "acceptance_reasons": [],
            "reasons": ["POLICY_DISABLED"],
            "warnings": [],
            "blocked": True,
            "blocked_reason": "POLICY_DISABLED",
            "advisory_only": True,
        }

    blocked, reason = _check_replacement_state_blocked(replacement_state, pol)
    if blocked:
        return {
            "accepted": False,
            "candidate_symbol": sym,
            "replace_symbol": None,
            "replacement_score": 0.0,
            "candidate_pulse_score": 0.0,
            "removal_reason": "",
            "acceptance_reasons": [],
            "reasons": [reason],
            "warnings": [],
            "blocked": True,
            "blocked_reason": reason,
            "advisory_only": True,
        }

    blocked, reason = _check_regime_blocked(regime, pol)
    if blocked:
        return {
            "accepted": False,
            "candidate_symbol": sym,
            "replace_symbol": None,
            "replacement_score": 0.0,
            "candidate_pulse_score": 0.0,
            "removal_reason": "",
            "acceptance_reasons": [],
            "reasons": [reason],
            "warnings": [],
            "blocked": True,
            "blocked_reason": reason,
            "advisory_only": True,
        }

    blocked, _ = _check_evidence_weak(evidence_board, pol)
    if blocked:
        return {
            "accepted": False,
            "candidate_symbol": sym,
            "replace_symbol": None,
            "replacement_score": 0.0,
            "candidate_pulse_score": 0.0,
            "removal_reason": "",
            "acceptance_reasons": [],
            "reasons": ["EVIDENCE_BOARD_WEAK"],
            "warnings": [],
            "blocked": True,
            "blocked_reason": "EVIDENCE_BOARD_WEAK",
            "advisory_only": True,
        }

    # --- Candidate-quality gates ---
    final30 = set(safe_list(final30_symbols, []))
    protected_set = set(safe_list(protected_symbols, []))
    c_warnings = safe_list(cand.get("warnings"))
    warnings = [w for w in c_warnings if isinstance(w, str)]

    if sym in final30:
        return {
            "accepted": False,
            "candidate_symbol": sym,
            "replace_symbol": None,
            "replacement_score": 0.0,
            "candidate_pulse_score": 0.0,
            "removal_reason": "",
            "acceptance_reasons": [],
            "reasons": ["DUPLICATE_FINAL30_SYMBOL"],
            "warnings": warnings,
            "blocked": True,
            "blocked_reason": "DUPLICATE_FINAL30_SYMBOL",
            "advisory_only": True,
        }

    is_stale = bool(cand.get("stale"))
    if is_stale and not pol.get("allow_stale_candidates"):
        return {
            "accepted": False,
            "candidate_symbol": sym,
            "replace_symbol": None,
            "replacement_score": 0.0,
            "candidate_pulse_score": 0.0,
            "removal_reason": "",
            "acceptance_reasons": [],
            "reasons": ["STALE_CANDIDATE"],
            "warnings": warnings,
            "blocked": True,
            "blocked_reason": "STALE_CANDIDATE",
            "advisory_only": True,
        }

    is_cache = bool(cand.get("cache_fallback"))
    if is_cache and not pol.get("allow_cache_fallback_candidates"):
        return {
            "accepted": False,
            "candidate_symbol": sym,
            "replace_symbol": None,
            "replacement_score": 0.0,
            "candidate_pulse_score": 0.0,
            "removal_reason": "",
            "acceptance_reasons": [],
            "reasons": ["CACHE_FALLBACK_CANDIDATE"],
            "warnings": warnings,
            "blocked": True,
            "blocked_reason": "CACHE_FALLBACK_CANDIDATE",
            "advisory_only": True,
        }

    pulse_score = safe_float(cand.get("pulse_score"), 0.0) or 0.0
    min_pulse = safe_float(pol.get("min_pulse_score"), 75.0) or 75.0
    if pulse_score < min_pulse:
        return {
            "accepted": False,
            "candidate_symbol": sym,
            "replace_symbol": None,
            "replacement_score": 0.0,
            "candidate_pulse_score": pulse_score,
            "removal_reason": "",
            "acceptance_reasons": [],
            "reasons": ["WEAK_PULSE_SCORE"],
            "warnings": warnings,
            "blocked": True,
            "blocked_reason": "WEAK_PULSE_SCORE",
            "advisory_only": True,
        }

    spread = safe_float(cand.get("spread_bps"), 0.0) or 0.0
    max_spread = safe_float(pol.get("max_spread_bps"), 35.0) or 35.0
    if spread > max_spread:
        return {
            "accepted": False,
            "candidate_symbol": sym,
            "replace_symbol": None,
            "replacement_score": 0.0,
            "candidate_pulse_score": pulse_score,
            "removal_reason": "",
            "acceptance_reasons": [],
            "reasons": ["HIGH_SPREAD"],
            "warnings": warnings,
            "blocked": True,
            "blocked_reason": "HIGH_SPREAD",
            "advisory_only": True,
        }

    liquidity = safe_float(cand.get("liquidity_score"), 0.0) or 0.0
    min_liq = safe_float(pol.get("min_liquidity_score"), 60.0) or 60.0
    if liquidity < min_liq:
        return {
            "accepted": False,
            "candidate_symbol": sym,
            "replace_symbol": None,
            "replacement_score": 0.0,
            "candidate_pulse_score": pulse_score,
            "removal_reason": "",
            "acceptance_reasons": [],
            "reasons": ["LOW_LIQUIDITY"],
            "warnings": warnings,
            "blocked": True,
            "blocked_reason": "LOW_LIQUIDITY",
            "advisory_only": True,
        }

    final30_list = safe_list(final30_symbols, [])
    replace_sym = _find_replacement_target(sym, final30_list, protected_set, pulse)

    if not replace_sym:
        return {
            "accepted": False,
            "candidate_symbol": sym,
            "replace_symbol": None,
            "replacement_score": 0.0,
            "candidate_pulse_score": pulse_score,
            "removal_reason": "",
            "acceptance_reasons": [],
            "reasons": ["NO_REPLACEABLE_FINAL30_SYMBOL"],
            "warnings": warnings,
            "blocked": True,
            "blocked_reason": "NO_REPLACEABLE_FINAL30_SYMBOL",
            "advisory_only": True,
        }

    reasons: list[str] = []
    reasons.append("PULSE_SCORE_OK")
    reasons.append("SPREAD_OK")
    reasons.append("LIQUIDITY_OK")
    if not is_stale:
        reasons.append("NOT_STALE")
    if not is_cache:
        reasons.append("NOT_CACHE_FALLBACK")
    reasons.append("REPLACEMENT_TARGET_AVAILABLE")

    replacement_score = clamp_score(pulse_score)

    return {
        "accepted": True,
        "candidate_symbol": sym,
        "replace_symbol": replace_sym,
        "replacement_score": replacement_score,
        "candidate_pulse_score": pulse_score,
        "removal_reason": f"REMOVE_{replace_sym}_FOR_REPLACEMENT",
        "acceptance_reasons": reasons,
        "reasons": reasons,
        "warnings": warnings,
        "blocked": False,
        "blocked_reason": None,
        "advisory_only": True,
    }


def rank_replacement_candidates(candidates: list[dict] | None = None) -> list[dict]:
    cand_list = safe_list(candidates, [])
    accepted = [c for c in cand_list if isinstance(c, dict) and c.get("accepted")]
    accepted.sort(key=lambda x: (
        -(safe_float(x.get("replacement_score"), 0.0) or 0.0),
        safe_str(x.get("candidate_symbol")),
    ))
    return accepted


def _insufficient_result(policy: dict, reasons: list[str]) -> dict:
    return {
        "model_version": MODEL_VERSION,
        "status": "DATA_INSUFFICIENT",
        "override_slots": [],
        "replacement_recommendations": [],
        "blocked_symbols": [],
        "retained_symbols": [],
        "policy": policy,
        "warnings": list(reasons),
        "reasons": list(reasons),
        "advisory_only": True,
    }


def evaluate_controlled_replacement(
    final30_symbols: list[str] | None = None,
    current_positions: Any = None,
    pending_orders: Any = None,
    pulse: dict | None = None,
    regime: dict | None = None,
    evidence_board: dict | None = None,
    playbook_routes: Any = None,
    replacement_state: dict | None = None,
    policy: dict | None = None,
) -> dict:
    warnings: list[str] = []
    reasons: list[str] = []

    pol = build_policy(policy)

    final30 = safe_list(final30_symbols, [])
    if not final30:
        return _insufficient_result(pol, ["NO_FINAL30_SYMBOLS"])

    if not isinstance(pulse, dict):
        return _insufficient_result(pol, ["MISSING_PULSE_DATA"])

    pulse_candidates = safe_list(pulse.get("pulse_candidates"), [])
    if not pulse_candidates:
        return _insufficient_result(pol, ["NO_PULSE_CANDIDATES"])

    has_usable = False
    for c in pulse_candidates:
        if safe_str(c.get("symbol")):
            has_usable = True
            break
    if not has_usable:
        return _insufficient_result(pol, ["PULSE_CANDIDATES_MISSING_SYMBOLS"])

    protected_info = extract_protected_symbols(
        current_positions=current_positions,
        pending_orders=pending_orders,
    )
    protected_set = set(protected_info["protected_symbols"])

    override_slots = build_override_slots(
        pulse=pulse,
        final30_symbols=final30,
        policy=pol,
    )

    hard_blocked = False

    if not pol.get("enabled"):
        reasons.append("POLICY_DISABLED")
        hard_blocked = True
    else:
        blocked, reason = _check_replacement_state_blocked(replacement_state, pol)
        if blocked:
            reasons.append(reason)
            hard_blocked = True

        blocked, reason = _check_regime_blocked(regime, pol)
        if blocked:
            reasons.append(reason)
            hard_blocked = True

        blocked, _ = _check_evidence_weak(evidence_board, pol)
        if blocked:
            reasons.append("EVIDENCE_BOARD_WEAK")
            hard_blocked = True

    recommendations: list[dict] = []
    blocked_symbols: list[dict] = []

    # --- Deduplicate candidates deterministically ---
    seen_symbols: set[str] = set()
    deduped_candidates: list[dict] = []
    for c in pulse_candidates:
        sym = safe_str(c.get("symbol"))
        if not sym:
            deduped_candidates.append(c)
            continue
        if sym in seen_symbols:
            blocked_symbols.append({
                "symbol": sym,
                "reason": "DUPLICATE_CANDIDATE",
                "reasons": ["DUPLICATE_CANDIDATE"],
                "warnings": [w for w in safe_list(c.get("warnings")) if isinstance(w, str)],
                "advisory_only": True,
            })
            continue
        seen_symbols.add(sym)
        deduped_candidates.append(c)

    # --- Evaluate each deduped candidate ---
    for c in deduped_candidates:
        sym = safe_str(c.get("symbol"))
        if not sym:
            blocked_symbols.append({
                "symbol": "UNKNOWN",
                "reason": "MISSING_SYMBOL",
                "reasons": ["MISSING_SYMBOL"],
                "warnings": [],
                "advisory_only": True,
            })
            continue

        eval_result = evaluate_replacement_candidate(
            candidate=c,
            final30_symbols=final30,
            protected_symbols=protected_info["protected_symbols"],
            regime=regime,
            evidence_board=evidence_board,
            replacement_state=replacement_state,
            policy=pol,
            pulse=pulse,
        )

        if eval_result.get("accepted"):
            recommendations.append(_public_recommendation_from_candidate_eval(eval_result))
        else:
            blocked_symbols.append({
                "symbol": eval_result.get("candidate_symbol") or sym,
                "reason": eval_result.get("blocked_reason") or "BLOCKED",
                "reasons": eval_result.get("reasons", []),
                "warnings": eval_result.get("warnings", []),
                "advisory_only": True,
            })

    retained: list[dict] = []
    replaced_symbols = {r.get("replace_symbol") for r in recommendations}

    for sym in final30:
        is_protected = sym in protected_set
        if is_protected:
            retained.append({
                "symbol": sym,
                "reason": "OPEN_POSITION_PROTECTED",
                "protected": True,
                "advisory_only": True,
            })
        elif sym in replaced_symbols:
            continue
        else:
            retained.append({
                "symbol": sym,
                "reason": "RETAINED_NO_SAFE_REPLACEMENT_TARGET",
                "protected": False,
                "advisory_only": True,
            })

    added_retained_symbols: set[str] = {r["symbol"] for r in retained}
    for sym in protected_info["position_symbols"]:
        if sym not in added_retained_symbols:
            retained.append({
                "symbol": sym,
                "reason": "OPEN_POSITION_PROTECTED_OUTSIDE_FINAL30",
                "protected": True,
                "advisory_only": True,
            })
            added_retained_symbols.add(sym)
    for sym in protected_info["order_symbols"]:
        if sym not in added_retained_symbols:
            retained.append({
                "symbol": sym,
                "reason": "PENDING_ORDER_PROTECTED_OUTSIDE_FINAL30",
                "protected": True,
                "advisory_only": True,
            })
            added_retained_symbols.add(sym)

    retained.sort(key=lambda x: (not x["protected"], safe_str(x.get("symbol"))))

    # --- Determine final status ---
    if hard_blocked:
        status = "BLOCKED"
        recommendations = []
    elif recommendations:
        recommendations.sort(key=lambda x: (
            -(safe_float(x.get("replacement_score"), 0.0) or 0.0),
            safe_str(x.get("candidate_symbol")),
        ))
        status = "APPROVED_ADVISORY"
    else:
        status = "REJECTED"
        if "NO_QUALIFIED_CANDIDATES" not in reasons:
            reasons.append("NO_QUALIFIED_CANDIDATES")

    if isinstance(pulse, dict):
        for w in safe_list(pulse.get("warnings")):
            if isinstance(w, str) and w not in warnings:
                warnings.append(w)
    if isinstance(regime, dict):
        for w in safe_list(regime.get("warnings")):
            if isinstance(w, str) and w not in warnings:
                warnings.append(w)

    return {
        "model_version": MODEL_VERSION,
        "status": status,
        "override_slots": override_slots,
        "replacement_recommendations": recommendations,
        "blocked_symbols": blocked_symbols,
        "retained_symbols": retained,
        "policy": pol,
        "warnings": warnings,
        "reasons": reasons,
        "advisory_only": True,
    }


def _pick_score(row: dict) -> float:
    """Extract the best available score from a row (composite_score > pulse_score > adaptive_score > 0)."""
    for key in ("composite_score", "pulse_score", "adaptive_score"):
        val = safe_float(row.get(key), None)
        if val is not None:
            return val
    return 0.0


def _is_fresh_validated(candidate: dict) -> bool:
    """Check if a pulse candidate is fresh-validated (not stale, not cache fallback)."""
    if bool(candidate.get("stale")):
        return False
    if bool(candidate.get("cache_fallback")):
        return False
    return True


def _build_dry_run_policy(policy: dict | None = None) -> dict:
    """Build the dry-run policy with safe defaults for Checkpoint C."""
    defaults: dict[str, Any] = {
        "enabled": False,
        "max_replacements_per_day": 0,
        "min_score_delta": 10.0,
        "cooldown_minutes": 30,
        "mutation_after_lock_enabled": False,
        "final30_intraday_replacement_enabled": False,
        "dry_run_only": True,
    }
    result = deepcopy(defaults)
    if isinstance(policy, dict):
        for k, v in policy.items():
            if k in result:
                if isinstance(v, (list, dict)):
                    result[k] = deepcopy(v)
                else:
                    result[k] = v
    result["mutation_after_lock_enabled"] = False
    result["final30_intraday_replacement_enabled"] = False
    result["dry_run_only"] = True
    return result


def plan_controlled_replacement(
    current_final30: list[dict] | None = None,
    pulse_candidates: list[dict] | None = None,
    protected_symbols: list[str] | None = None,
    policy: dict | None = None,
    now: Any = None,
) -> dict:
    """
    Pure dry-run replacement planner for Checkpoint C.

    Accepts injected Final30 rows, pulse candidates, protected symbols, and policy.
    Returns an advisory-only dry-run plan with no mutation, no file I/O, no side effects.

    Return shape:
        advisory_only: true
        execution_action: "NONE"
        apply_allowed: false
        mutation_after_lock_enabled: false
        final30_intraday_replacement_enabled: false
        decision: "NO_REPLACEMENT" / "REPLACEMENT_CANDIDATE_FOUND" / "BLOCKED"
        replace_out_symbol: str or None
        replace_in_symbol: str or None
        score_delta: float
        reasons: list[str]
        blockers: list[str]
        audit_notes: list[str]
        candidate_evidence: dict
        protected_symbols: list[str]
        policy_snapshot: dict
    """
    pol = _build_dry_run_policy(policy)

    audit_notes: list[str] = []
    reasons: list[str] = []
    blockers: list[str] = []

    # --- Validate inputs ---
    f30 = safe_list(current_final30, [])
    candidates = safe_list(pulse_candidates, [])
    protected = set(safe_list(protected_symbols, []))

    if not f30:
        return {
            "advisory_only": True,
            "execution_action": "NONE",
            "apply_allowed": False,
            "mutation_after_lock_enabled": pol["mutation_after_lock_enabled"],
            "final30_intraday_replacement_enabled": pol["final30_intraday_replacement_enabled"],
            "decision": "BLOCKED",
            "replace_out_symbol": None,
            "replace_in_symbol": None,
            "score_delta": 0.0,
            "reasons": ["NO_FINAL30_SYMBOLS"],
            "blockers": ["NO_FINAL30_SYMBOLS"],
            "audit_notes": ["No Final30 symbols provided for replacement planning"],
            "candidate_evidence": {},
            "protected_symbols": sorted(protected),
            "policy_snapshot": pol,
        }

    if not candidates:
        return {
            "advisory_only": True,
            "execution_action": "NONE",
            "apply_allowed": False,
            "mutation_after_lock_enabled": pol["mutation_after_lock_enabled"],
            "final30_intraday_replacement_enabled": pol["final30_intraday_replacement_enabled"],
            "decision": "NO_REPLACEMENT",
            "replace_out_symbol": None,
            "replace_in_symbol": None,
            "score_delta": 0.0,
            "reasons": ["NO_PULSE_CANDIDATES"],
            "blockers": [],
            "audit_notes": ["No pulse candidates available for evaluation"],
            "candidate_evidence": {},
            "protected_symbols": sorted(protected),
            "policy_snapshot": pol,
        }

    # --- Build lookup: Final30 symbol -> row ---
    f30_by_symbol: dict[str, dict] = {}
    f30_symbols_found: list[str] = []
    for row in f30:
        sym = safe_str(row.get("symbol"))
        if sym:
            f30_by_symbol[sym] = row
            f30_symbols_found.append(sym)

    if not f30_symbols_found:
        return {
            "advisory_only": True,
            "execution_action": "NONE",
            "apply_allowed": False,
            "mutation_after_lock_enabled": pol["mutation_after_lock_enabled"],
            "final30_intraday_replacement_enabled": pol["final30_intraday_replacement_enabled"],
            "decision": "BLOCKED",
            "replace_out_symbol": None,
            "replace_in_symbol": None,
            "score_delta": 0.0,
            "reasons": ["FINAL30_SYMBOLS_MISSING_SYMBOL_FIELD"],
            "blockers": ["FINAL30_SYMBOLS_MISSING_SYMBOL_FIELD"],
            "audit_notes": ["Final30 rows have no symbol field"],
            "candidate_evidence": {},
            "protected_symbols": sorted(protected),
            "policy_snapshot": pol,
        }

    f30_symbol_set = set(f30_symbols_found)

    # --- Find weakest unprotected Final30 symbol ---
    weakest_sym: str | None = None
    weakest_score: float = float("inf")
    for sym, row in f30_by_symbol.items():
        if sym in protected:
            continue
        score = _pick_score(row)
        if score < weakest_score:
            weakest_score = score
            weakest_sym = sym

    if weakest_sym is None:
        return {
            "advisory_only": True,
            "execution_action": "NONE",
            "apply_allowed": False,
            "mutation_after_lock_enabled": pol["mutation_after_lock_enabled"],
            "final30_intraday_replacement_enabled": pol["final30_intraday_replacement_enabled"],
            "decision": "BLOCKED",
            "replace_out_symbol": None,
            "replace_in_symbol": None,
            "score_delta": 0.0,
            "reasons": ["ALL_FINAL30_PROTECTED"],
            "blockers": ["ALL_FINAL30_PROTECTED"],
            "audit_notes": ["All Final30 symbols are protected by open positions; no replacement target available"],
            "candidate_evidence": {},
            "protected_symbols": sorted(protected),
            "policy_snapshot": pol,
        }

    # --- Build override slots: fresh-validated candidates not in Final30, not protected ---
    eligible: list[dict] = []
    for c in candidates:
        sym = safe_str(c.get("symbol"))
        if not sym:
            continue
        if sym in f30_symbol_set:
            continue
        if sym in protected:
            continue
        if not _is_fresh_validated(c):
            continue
        score = _pick_score(c)
        if score <= 0.0:
            continue
        eligible.append(c)

    if not eligible:
        return {
            "advisory_only": True,
            "execution_action": "NONE",
            "apply_allowed": False,
            "mutation_after_lock_enabled": pol["mutation_after_lock_enabled"],
            "final30_intraday_replacement_enabled": pol["final30_intraday_replacement_enabled"],
            "decision": "NO_REPLACEMENT",
            "replace_out_symbol": None,
            "replace_in_symbol": None,
            "score_delta": 0.0,
            "reasons": ["NO_ELIGIBLE_CANDIDATES"],
            "blockers": [],
            "audit_notes": ["No eligible candidates after filtering by freshness, uniqueness, and protection"],
            "candidate_evidence": {},
            "protected_symbols": sorted(protected),
            "policy_snapshot": pol,
        }

    # --- Sort eligible by score descending, pick the strongest ---
    eligible.sort(key=lambda x: (-_pick_score(x), safe_str(x.get("symbol"))))
    best_candidate = eligible[0]
    best_sym = safe_str(best_candidate.get("symbol"))
    best_score = _pick_score(best_candidate)

    score_delta = best_score - weakest_score
    min_delta = safe_float(pol.get("min_score_delta"), 10.0) or 10.0

    # --- Check if score delta meets threshold ---
    if score_delta < min_delta:
        return {
            "advisory_only": True,
            "execution_action": "NONE",
            "apply_allowed": False,
            "mutation_after_lock_enabled": pol["mutation_after_lock_enabled"],
            "final30_intraday_replacement_enabled": pol["final30_intraday_replacement_enabled"],
            "decision": "NO_REPLACEMENT",
            "replace_out_symbol": weakest_sym,
            "replace_in_symbol": best_sym,
            "score_delta": round(score_delta, 4),
            "reasons": ["SCORE_DELTA_BELOW_THRESHOLD"],
            "blockers": [f"SCORE_DELTA_{score_delta:.2f}_BELOW_MIN_{min_delta:.2f}"],
            "audit_notes": [
                f"Weakest Final30 symbol {weakest_sym} score={weakest_score:.2f}, "
                f"best candidate {best_sym} score={best_score:.2f}, "
                f"delta={score_delta:.2f} < min_delta={min_delta:.2f}"
            ],
            "candidate_evidence": {
                "weakest_symbol": weakest_sym,
                "weakest_score": round(weakest_score, 4),
                "best_candidate_symbol": best_sym,
                "best_candidate_score": round(best_score, 4),
                "candidate_not_stale": not bool(best_candidate.get("stale")),
                "candidate_not_cache_fallback": not bool(best_candidate.get("cache_fallback")),
            },
            "protected_symbols": sorted(protected),
            "policy_snapshot": pol,
        }

    # --- Policy-level gates (blockers only, not decision-changing) ---
    if not pol.get("enabled"):
        blockers.append("POLICY_DISABLED")
    if pol.get("max_replacements_per_day", 0) <= 0:
        bkey = "MAX_REPLACEMENTS_PER_DAY_ZERO"
        if not any(b.startswith("MAX_REPLACEMENTS") for b in blockers):
            blockers.append(bkey)
    if not pol.get("mutation_after_lock_enabled"):
        blockers.append("MUTATION_AFTER_LOCK_DISABLED")

    audit_notes.append(
        f"Plan: replace {weakest_sym} (score={weakest_score:.2f}) with "
        f"{best_sym} (score={best_score:.2f}), delta={score_delta:.2f}"
    )

    decision = "REPLACEMENT_CANDIDATE_FOUND"
    reasons.append("REPLACEMENT_CANDIDATE_FOUND")
    if blockers:
        reasons.extend(blockers)

    # --- Build candidate evidence for audit ---
    candidate_evidence = {
        "weakest_symbol": weakest_sym,
        "weakest_score": round(weakest_score, 4),
        "best_candidate_symbol": best_sym,
        "best_candidate_score": round(best_score, 4),
        "score_delta": round(score_delta, 4),
        "candidate_not_stale": not bool(best_candidate.get("stale")),
        "candidate_not_cache_fallback": not bool(best_candidate.get("cache_fallback")),
        "candidate_not_in_final30": best_sym not in f30_symbol_set,
        "candidate_not_protected": best_sym not in protected,
        "weakest_not_protected": weakest_sym not in protected,
        "eligible_candidate_count": len(eligible),
    }

    return {
        "advisory_only": True,
        "execution_action": "NONE",
        "apply_allowed": False,
        "mutation_after_lock_enabled": pol["mutation_after_lock_enabled"],
        "final30_intraday_replacement_enabled": pol["final30_intraday_replacement_enabled"],
        "decision": decision,
        "replace_out_symbol": weakest_sym,
        "replace_in_symbol": best_sym,
        "score_delta": round(score_delta, 4),
        "reasons": reasons,
        "blockers": blockers,
        "audit_notes": audit_notes,
        "candidate_evidence": candidate_evidence,
        "protected_symbols": sorted(protected),
        "policy_snapshot": pol,
    }


def summarize_replacement_plan(plan: dict) -> str:
    if not isinstance(plan, dict):
        return "CONTROLLED_REPLACEMENT: no plan data"
    status = safe_str(plan.get("status"), "?")
    recs = safe_list(plan.get("replacement_recommendations"), [])
    blocked = safe_list(plan.get("blocked_symbols"), [])
    retained = safe_list(plan.get("retained_symbols"), [])
    override_count = len(safe_list(plan.get("override_slots"), []))
    rec_count = len(recs)
    blocked_count = len(blocked)
    retained_count = len(retained)

    top_recs = ""
    if recs:
        top_parts: list[str] = []
        for r in recs[:3]:
            cs = safe_str(r.get("candidate_symbol"), "?")
            rs = safe_str(r.get("replace_symbol"), "?")
            s = f"{cs}->{rs}"
            score = r.get("replacement_score")
            if isinstance(score, (int, float)):
                s += f"({score:.1f})"
            top_parts.append(s)
        top_recs = " Recs: " + ", ".join(top_parts)

    warns = safe_list(plan.get("warnings"))
    warn_str = f" Warnings: {'; '.join(warns)}" if warns else ""
    return (
        f"Replacement Status: {status}"
        f" Slots: {override_count}"
        f" Replacements: {rec_count}"
        f" Blocked: {blocked_count}"
        f" Retained: {retained_count}"
        f"{top_recs}{warn_str}"
    )
