from __future__ import annotations

import fcntl
import hashlib
import json
from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime, timezone
from typing import Any, Iterator

from app import storage

CANONICAL_FINAL30_TRUTH_FILE = "final30_truth_today.json"
LEGACY_FINAL30_FILE = "final_30_today.json"
PROJECTION_DIVERGENCE_FILE = "final30_projection_divergence.json"
MUTATION_AUDIT_FILE = "final30_mutation_audit.json"
FINAL30_TARGET_COUNT = 30
# A same-day full lock is an authority boundary, not a preference.  Keep the
# historical names for audit decoding, but do not grant any automated mutation
# path replacement authority.
EXPLICIT_REPLACEMENT_REASONS: set[str] = set()


class Final30CasError(RuntimeError):
    """Raised when a Final30 mutation observes a stale generation/hash."""


class Final30ProjectionError(RuntimeError):
    """Raised when a committed canonical Final30 state cannot be projected."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _canonical_hash(payload: dict[str, Any]) -> str:
    clean = deepcopy(payload)
    for key in (
        "state_hash",
        "canonical_state_hash",
        "projection_state_hash",
        "updated_at",
        "freshness_checked_at",
    ):
        clean.pop(key, None)
    raw = json.dumps(clean, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _as_int(value: Any, default: int = 0) -> int:
    try:
        if value in {None, ""}:
            return default
        return int(value)
    except Exception:
        return default


def _symbols(values: Any) -> list[str]:
    out: list[str] = []
    raw = values if isinstance(values, list) else []
    for value in raw:
        symbol = str(value or "").upper().strip()
        if symbol and symbol not in out:
            out.append(symbol)
    return out


def _is_explicit_replacement(mutation_reason: str) -> bool:
    reason = str(mutation_reason or "").upper()
    return reason in EXPLICIT_REPLACEMENT_REASONS or reason.startswith("FINAL30_REPLACEMENT_")


def _locked_membership(payload: dict[str, Any]) -> list[str]:
    if str(payload.get("lock_status") or payload.get("final_30_lock_status") or "").upper() != "LOCKED":
        return []
    return _symbols(payload.get("symbols") or payload.get("final_30_symbols") or [])


def _membership_timestamp(payload: dict[str, Any]) -> str:
    return str(
        payload.get("locked_at")
        or payload.get("generated_at")
        or payload.get("created_at")
        or payload.get("updated_at")
        or _now()
    )


def _replacement_baseline(
    current_symbols: list[str],
    source: dict[str, Any],
    incoming: list[str],
) -> list[str]:
    if current_symbols:
        return list(current_symbols)
    baseline = list(incoming)
    replacement_rows = [
        row for row in (source.get("final30_replacement_audit") or []) if isinstance(row, dict)
    ]
    policy = source.get("replacement_policy") if isinstance(source.get("replacement_policy"), dict) else {}
    if policy.get("last_replacement_out") and policy.get("last_replacement_in"):
        replacement_rows.append(
            {
                "old_symbol": policy.get("last_replacement_out"),
                "new_symbol": policy.get("last_replacement_in"),
            }
        )
    if not replacement_rows:
        for row in source.get("candidates") or []:
            if isinstance(row, dict) and row.get("replacement_for") and row.get("symbol"):
                replacement_rows.append(
                    {"old_symbol": row.get("replacement_for"), "new_symbol": row.get("symbol")}
                )
    for row in reversed(replacement_rows):
        old_symbol = str(row.get("old_symbol") or row.get("replace_out") or "").upper().strip()
        new_symbol = str(row.get("new_symbol") or row.get("replace_in") or "").upper().strip()
        if old_symbol and new_symbol and new_symbol in baseline:
            baseline[baseline.index(new_symbol)] = old_symbol
    return _symbols(baseline)


def _apply_locked_membership_contract(
    committed: dict[str, Any],
    *,
    current: dict[str, Any],
    source_lock: dict[str, Any] | None,
    mutation_reason: str,
) -> dict[str, Any]:
    """Keep membership immutable after a full current-day lock.

    Readiness fields remain mutable, but no same-day path is allowed to alter
    the canonical member order or membership hash after the exact lock.
    """
    source = source_lock if isinstance(source_lock, dict) else {}
    incoming = _symbols(committed.get("symbols") or committed.get("final_30_symbols") or [])
    current_date = str(current.get("trading_date") or current.get("date") or "")
    incoming_date = str(committed.get("trading_date") or committed.get("date") or "")
    same_trading_date = bool(current_date and incoming_date and current_date == incoming_date)
    current_for_date = current if same_trading_date else {}
    current_symbols = _locked_membership(current_for_date)
    full_lock_exists = bool(
        current_symbols
        and len(current_symbols) == FINAL30_TARGET_COUNT
    )
    replacement = _is_explicit_replacement(mutation_reason)
    incoming_locked = str(
        committed.get("lock_status") or committed.get("final_30_lock_status") or ""
    ).upper() == "LOCKED"

    if not incoming_locked and not full_lock_exists:
        return committed
    if full_lock_exists and not replacement:
        committed["lock_status"] = "LOCKED"
        committed["final30_lock_status"] = "LOCKED"
        committed["final_30_lock_status"] = "LOCKED"

    if full_lock_exists and replacement:
        raise ValueError("FINAL30_LOCKED_MEMBERSHIP_IMMUTABLE")
    if full_lock_exists and incoming != current_symbols:
        incoming = list(current_symbols)
        warnings = list(committed.get("invariant_warnings") or [])
        warnings.append("FINAL30_LOCKED_MEMBERSHIP_PRESERVED")
        committed["invariant_warnings"] = list(dict.fromkeys(warnings))

    if incoming:
        committed["symbols"] = list(incoming)
        committed["final_30_symbols"] = list(incoming)
        committed["final30_symbols"] = list(incoming)
        committed["count"] = len(incoming)
        committed["final_30_count"] = len(incoming)
        committed["final30_count"] = len(incoming)

    initial_source = str(
        current_for_date.get("membership_source")
        or source.get("membership_source")
        or source.get("final_30_source")
        or source.get("source")
        or committed.get("source")
        or "UNKNOWN"
    )
    locked_at = str(
        current_for_date.get("locked_at")
        or source.get("locked_at")
        or _membership_timestamp(source or committed)
    )
    lineage = deepcopy(current_for_date.get("membership_lineage") or source.get("membership_lineage") or [])
    if not lineage:
        lineage.append(
            {
                "event": "FINAL30_LOCKED",
                "timestamp": locked_at,
                "source": initial_source,
                "symbols": list(baseline if replacement else current_symbols or incoming),
            }
        )
    committed["locked_at"] = locked_at
    committed["membership_source"] = initial_source
    committed["membership_lineage"] = lineage
    return committed


def _lock_file_for_date(date: str) -> str:
    return f"final_30_locked_{date}.json"


@contextmanager
def _service_lock() -> Iterator[None]:
    root = storage.get_state_root()
    lock_dir = root / ".locks"
    storage.assert_state_write_allowed(lock_dir)
    lock_dir.mkdir(parents=True, exist_ok=True)
    lock_path = lock_dir / "final30_mutation_service.lock"
    with lock_path.open("a+") as handle:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def _read_canonical() -> dict[str, Any]:
    raw = storage.read_json(CANONICAL_FINAL30_TRUTH_FILE, {}) or {}
    return raw if isinstance(raw, dict) else {}


def _read_divergence() -> dict[str, Any]:
    raw = storage.read_json(PROJECTION_DIVERGENCE_FILE, {}) or {}
    return raw if isinstance(raw, dict) else {}


def final30_projection_divergence_active(trading_date: str | None = None) -> bool:
    row = _read_divergence()
    if str(row.get("status") or "").upper() != "ACTIVE":
        return False
    if trading_date and row.get("trading_date") not in {None, trading_date}:
        return False
    return True


def _mark_projection_divergence(
    *,
    trading_date: str | None,
    generation: int,
    state_hash: str,
    failed_projection: str,
    error: Exception,
) -> None:
    payload = {
        "status": "ACTIVE",
        "block_new_orders": True,
        "reason": "FINAL30_PROJECTION_DIVERGENCE",
        "trading_date": trading_date,
        "canonical_generation": generation,
        "canonical_state_hash": state_hash,
        "failed_projection": failed_projection,
        "error_type": type(error).__name__,
        "error": str(error)[:240],
        "updated_at": _now(),
    }
    storage.write_json(PROJECTION_DIVERGENCE_FILE, payload)


def _clear_projection_divergence(*, trading_date: str | None, generation: int, state_hash: str) -> None:
    storage.write_json(
        PROJECTION_DIVERGENCE_FILE,
        {
            "status": "CLEAR",
            "block_new_orders": False,
            "reason": None,
            "trading_date": trading_date,
            "canonical_generation": generation,
            "canonical_state_hash": state_hash,
            "updated_at": _now(),
        },
    )


def _append_audit(event: dict[str, Any]) -> None:
    rows = storage.read_json(MUTATION_AUDIT_FILE, []) or []
    if not isinstance(rows, list):
        rows = []
    rows.append({**event, "timestamp": _now()})
    storage.write_json(MUTATION_AUDIT_FILE, rows[-500:])


def _assert_cas(
    current: dict[str, Any],
    *,
    expected_generation: int | None = None,
    expected_state_hash: str | None = None,
) -> None:
    if expected_generation is not None and _as_int(current.get("generation")) != expected_generation:
        raise Final30CasError(
            f"FINAL30_CAS_GENERATION_MISMATCH expected={expected_generation} actual={current.get('generation')}"
        )
    if expected_state_hash is not None and str(current.get("state_hash") or "") != expected_state_hash:
        raise Final30CasError("FINAL30_CAS_HASH_MISMATCH")


def _commit_canonical_and_project(
    data: dict[str, Any],
    *,
    source_lock: dict[str, Any] | None,
    write_legacy: bool,
    expected_generation: int | None,
    expected_state_hash: str | None,
    mutation_reason: str,
) -> dict[str, Any]:
    from app.final30_truth import legacy_lock_from_truth, truth_to_dict

    with _service_lock():
        current = _read_canonical()
        _assert_cas(current, expected_generation=expected_generation, expected_state_hash=expected_state_hash)
        generation = _as_int(current.get("generation")) + 1
        committed = truth_to_dict(data)
        committed = _apply_locked_membership_contract(
            committed,
            current=current,
            source_lock=source_lock,
            mutation_reason=mutation_reason,
        )
        committed["generation"] = generation
        committed["projection_generation"] = generation
        committed["mutation_reason"] = mutation_reason
        committed["updated_at"] = committed.get("updated_at") or _now()
        state_hash = _canonical_hash(committed)
        committed["state_hash"] = state_hash
        committed["canonical_state_hash"] = state_hash
        committed["projection_state_hash"] = state_hash

        storage.write_json(CANONICAL_FINAL30_TRUTH_FILE, committed)

        projected: list[str] = []
        if write_legacy:
            projection_base = {
                **(source_lock if isinstance(source_lock, dict) else {}),
                "locked_at": committed.get("locked_at"),
                "membership_source": committed.get("membership_source"),
                "membership_lineage": committed.get("membership_lineage"),
            }
            legacy = legacy_lock_from_truth(committed, base=projection_base)
            legacy.update(
                {
                    "canonical_generation": generation,
                    "canonical_state_hash": state_hash,
                    "projection_generation": generation,
                    "projection_source": CANONICAL_FINAL30_TRUTH_FILE,
                    "projection_generated_at": _now(),
                }
            )
            projection_names = [
                LEGACY_FINAL30_FILE,
                _lock_file_for_date(str(committed.get("trading_date"))),
            ]
            for name in projection_names:
                try:
                    storage.write_json(name, legacy)
                    projected.append(name)
                except Exception as exc:
                    _mark_projection_divergence(
                        trading_date=str(committed.get("trading_date") or ""),
                        generation=generation,
                        state_hash=state_hash,
                        failed_projection=name,
                        error=exc,
                    )
                    raise Final30ProjectionError(
                        f"FINAL30_PROJECTION_DIVERGENCE:{name}:{type(exc).__name__}"
                    ) from exc
            _clear_projection_divergence(
                trading_date=str(committed.get("trading_date") or ""),
                generation=generation,
                state_hash=state_hash,
            )

        _append_audit(
            {
                "event": "FINAL30_MUTATION_COMMITTED",
                "mutation_reason": mutation_reason,
                "generation": generation,
                "state_hash": state_hash,
                "projected_files": projected,
                "symbols": list(committed.get("symbols") or []),
            }
        )
        return committed


def commit_final30_truth(
    truth: dict[str, Any] | Any,
    *,
    source_lock: dict[str, Any] | None = None,
    write_legacy: bool = True,
    expected_generation: int | None = None,
    expected_state_hash: str | None = None,
    mutation_reason: str = "FINAL30_TRUTH_WRITE",
) -> dict[str, Any]:
    from app.final30_truth import truth_to_dict

    return _commit_canonical_and_project(
        truth_to_dict(truth),
        source_lock=source_lock,
        write_legacy=write_legacy,
        expected_generation=expected_generation,
        expected_state_hash=expected_state_hash,
        mutation_reason=mutation_reason,
    )


def commit_final30_lock_payload(
    lock_payload: dict[str, Any],
    *,
    cfg: Any | None = None,
    trade_data: dict[str, Any] | None = None,
    router_report: Any | None = None,
    source_name: str | None = None,
    write_legacy: bool = True,
    expected_generation: int | None = None,
    expected_state_hash: str | None = None,
    mutation_reason: str = "FINAL30_LOCK_MUTATION",
) -> dict[str, Any]:
    from app.final30_truth import build_final30_truth

    # R21.1: once a same-day exact Final30 is canonical LOCKED, subsequent
    # readiness/hydration refreshes must evaluate against that immutable
    # 30-symbol membership. A degraded incoming payload may contain only the
    # currently ready subset; that subset is readiness evidence, not a new
    # membership authority.
    effective_lock_payload = dict(lock_payload)
    incoming_membership = _symbols(
        lock_payload.get("final_30_symbols")
        or lock_payload.get("symbols")
        or lock_payload.get("final30_symbols")
        or []
    )
    membership_preserved = False
    current = _read_canonical()
    current_date = str(current.get("trading_date") or current.get("date") or "")
    incoming_date = str(lock_payload.get("date") or lock_payload.get("trading_date") or "")
    current_symbols = _locked_membership(current)

    if (
        current_date
        and incoming_date
        and current_date == incoming_date
        and len(current_symbols) == FINAL30_TARGET_COUNT
        and not _is_explicit_replacement(mutation_reason)
    ):
        membership_preserved = incoming_membership != current_symbols
        effective_lock_payload["symbols"] = list(current_symbols)
        effective_lock_payload["final_30_symbols"] = list(current_symbols)
        effective_lock_payload["final30_symbols"] = list(current_symbols)
        effective_lock_payload["count"] = FINAL30_TARGET_COUNT
        effective_lock_payload["final_30_count"] = FINAL30_TARGET_COUNT
        effective_lock_payload["final30_count"] = FINAL30_TARGET_COUNT
        effective_lock_payload["status"] = "FINAL30_LOCKED"
        effective_lock_payload["progressive_lock_status"] = "FINAL30_LOCKED"
        effective_lock_payload["final_30_lock_status"] = "LOCKED"

    truth = build_final30_truth(
        effective_lock_payload,
        cfg=cfg,
        trade_data=trade_data,
        router_report=router_report,
        source_name=source_name,
        trading_date=str(effective_lock_payload.get("date") or effective_lock_payload.get("trading_date") or "") or None,
    )

    if membership_preserved:
        warnings = list(getattr(truth, "invariant_warnings", []) or [])
        warnings.append("FINAL30_LOCKED_MEMBERSHIP_PRESERVED")
        truth.invariant_warnings = list(dict.fromkeys(warnings))

    return commit_final30_truth(
        truth,
        source_lock=lock_payload,
        write_legacy=write_legacy,
        expected_generation=expected_generation,
        expected_state_hash=expected_state_hash,
        mutation_reason=mutation_reason,
    )


def protected_final30_symbols() -> list[str]:
    protected: set[str] = set()
    positions = storage.read_json("positions.json", []) or []
    if isinstance(positions, list):
        for row in positions:
            if not isinstance(row, dict):
                continue
            status = str(row.get("status") or row.get("state") or "").upper()
            if status in {"CLOSED", "EXITED", "FLAT", "SQUAREDOFF"}:
                continue
            symbol = str(row.get("symbol") or row.get("trading_symbol") or "").upper().strip()
            if symbol:
                protected.add(symbol)
    orders = storage.read_json("orders.json", []) or []
    if isinstance(orders, list):
        for row in orders:
            if not isinstance(row, dict):
                continue
            status = str(row.get("status") or row.get("state") or "").upper()
            if status in {"COMPLETE", "FILLED", "CANCELLED", "REJECTED", "EXPIRED", "CLOSED"}:
                continue
            symbol = str(row.get("symbol") or row.get("trading_symbol") or "").upper().strip()
            if symbol:
                protected.add(symbol)
    return sorted(protected)


def _replacement_policy(lock_payload: dict[str, Any]) -> dict[str, Any]:
    policy = lock_payload.get("replacement_policy") if isinstance(lock_payload.get("replacement_policy"), dict) else {}
    return dict(policy or {})


def _replacement_cooldown_blocker(policy: dict[str, Any], now: datetime | None = None) -> str | None:
    raw = policy.get("last_replacement_at")
    if not raw:
        return None
    try:
        last = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        if last.tzinfo is None:
            last = last.replace(tzinfo=timezone.utc)
    except Exception:
        return None
    current = now or datetime.now(timezone.utc)
    min_minutes = _as_int(policy.get("min_minutes_between_replacements"), 30)
    elapsed = (current.astimezone(timezone.utc) - last.astimezone(timezone.utc)).total_seconds() / 60.0
    if elapsed < min_minutes:
        return f"REPLACEMENT_COOLDOWN_ACTIVE_{round(min_minutes - elapsed, 1)}_MIN_REMAINING"
    return None


def _assert_replacement_allowed(
    lock_payload: dict[str, Any],
    replacements: list[dict[str, Any]],
    *,
    protected_symbols: list[str] | None = None,
    max_replacements: int | None = None,
) -> None:
    if not replacements:
        return
    policy = _replacement_policy(lock_payload)
    blockers: list[str] = []
    if not bool(policy.get("mutation_after_lock_enabled")):
        blockers.append("MUTATION_AFTER_LOCK_DISABLED")
    if not bool(policy.get("final30_intraday_replacement_enabled")):
        blockers.append("FINAL30_INTRADAY_REPLACEMENT_DISABLED")
    if bool(policy.get("dry_run_only", False)):
        blockers.append("DRY_RUN_ONLY_POLICY_ACTIVE")
    used = _as_int(policy.get("replacements_used_today"))
    cap = max_replacements if max_replacements is not None else _as_int(policy.get("max_replacements_per_day"))
    if used + len(replacements) > cap:
        blockers.append(f"REPLACEMENT_CAP_EXCEEDED_{used + len(replacements)}_OF_{cap}")
    cooldown = _replacement_cooldown_blocker(policy)
    if cooldown:
        blockers.append(cooldown)
    protected = {str(s).upper().strip() for s in (protected_symbols or protected_final30_symbols()) if str(s).strip()}
    locked_symbols = _symbols(lock_payload.get("final_30_symbols") or lock_payload.get("symbols") or [])
    replacement_out: set[str] = set()
    replacement_in: set[str] = set()
    for row in replacements:
        old_symbol = str(row.get("old_symbol") or row.get("replace_out") or "").upper().strip()
        new_symbol = str(row.get("new_symbol") or row.get("replace_in") or "").upper().strip()
        if not old_symbol or old_symbol not in locked_symbols:
            blockers.append(f"REPLACE_OUT_NOT_LOCKED:{old_symbol or 'MISSING'}")
        if not new_symbol:
            blockers.append("REPLACE_IN_MISSING")
        if old_symbol in replacement_out:
            blockers.append(f"REPLACE_OUT_DUPLICATE:{old_symbol}")
        if new_symbol in replacement_in:
            blockers.append(f"REPLACE_IN_DUPLICATE:{new_symbol}")
        replacement_out.add(old_symbol)
        replacement_in.add(new_symbol)
        if old_symbol in protected:
            blockers.append(f"REPLACE_OUT_PROTECTED:{old_symbol}")
        if new_symbol in protected:
            blockers.append(f"REPLACE_IN_PROTECTED:{new_symbol}")
    retained = set(locked_symbols) - replacement_out
    for new_symbol in replacement_in:
        if new_symbol in retained:
            blockers.append(f"REPLACE_IN_ALREADY_LOCKED:{new_symbol}")
    if blockers:
        raise ValueError("FINAL30_REPLACEMENT_BLOCKED:" + ",".join(dict.fromkeys(blockers)))


def mutate_final30_replacements(
    lock_payload: dict[str, Any],
    replacements: list[dict[str, Any]],
    *,
    cfg: Any | None = None,
    protected_symbols: list[str] | None = None,
    max_replacements: int | None = None,
    source_name: str = "final30_mutation_service",
    mutation_reason: str = "FINAL30_REPLACEMENT",
) -> dict[str, Any]:
    _assert_replacement_allowed(
        lock_payload,
        replacements,
        protected_symbols=protected_symbols,
        max_replacements=max_replacements,
    )
    symbols = _symbols(lock_payload.get("final_30_symbols") or lock_payload.get("symbols") or [])
    candidates = deepcopy(lock_payload.get("candidates") if isinstance(lock_payload.get("candidates"), list) else [{"symbol": s} for s in symbols])
    candidate_by_symbol = {str(row.get("symbol") or "").upper(): row for row in candidates if isinstance(row, dict)}
    replacement_by_old = {str(row.get("old_symbol") or "").upper(): row for row in replacements}
    new_symbols = [str(replacement_by_old.get(symbol, {}).get("new_symbol", symbol)).upper() for symbol in symbols]
    new_candidates: list[dict[str, Any]] = []
    for idx, symbol in enumerate(symbols):
        replacement = replacement_by_old.get(symbol)
        if replacement:
            row = deepcopy(replacement.get("candidate") or {})
            row.update(
                {
                    "symbol": replacement["new_symbol"],
                    "rank": idx + 1,
                    "replacement_for": replacement["old_symbol"],
                    "replacement_reason": replacement.get("reason"),
                    "final_30_source": lock_payload.get("final_30_source") or lock_payload.get("source"),
                }
            )
            new_candidates.append(row)
        else:
            row = deepcopy(candidate_by_symbol.get(symbol) or {"symbol": symbol})
            row["rank"] = idx + 1
            new_candidates.append(row)
    policy = _replacement_policy(lock_payload)
    audit = list(lock_payload.get("final30_replacement_audit") or [])
    audit.extend(deepcopy(replacements))
    policy.update(
        {
            "replacements_used_today": _as_int(policy.get("replacements_used_today")) + len(replacements),
            "last_replacement_at": _now() if replacements else policy.get("last_replacement_at"),
            "replacement_scope": "ACTIVE_UNIVERSE_OR_PULSE_POOL_ONLY",
        }
    )
    updated = {
        **deepcopy(lock_payload),
        "last_updated_at": _now(),
        "symbols": new_symbols,
        "final_30_symbols": new_symbols,
        "candidates": new_candidates,
        "final_30_count": len(new_symbols),
        "symbol_count": len(new_symbols),
        "runtime_scan_symbols_count": len(new_symbols) if len(new_symbols) == 30 else 0,
        "final30_replacement_audit": audit,
        "replacement_policy": policy,
        "full_universe_discovery_ran_this_cycle": False,
    }
    return commit_final30_lock_payload(
        updated,
        cfg=cfg,
        source_name=source_name,
        write_legacy=True,
        mutation_reason=mutation_reason,
    )
