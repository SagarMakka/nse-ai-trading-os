from datetime import datetime, timezone


def safe_float(value, default=0.0):
    try:
        if value in {None, ""}:
            return default
        return float(value)
    except Exception:
        return default


def safe_str(value, default=""):
    if value is None:
        return default
    try:
        return str(value)
    except Exception:
        return default


def normalize_status(value):
    raw = str(value).strip().upper() if value is not None else ""
    if not raw:
        return ""
    return raw


def is_active_status(status):
    return normalize_status(status) in ("OPEN", "EXIT_PENDING", "PENDING_ENTRY")


def is_terminal_status(status):
    return normalize_status(status) in ("CLOSED", "FORCE_CLOSED", "REJECTED", "CANCELLED", "STALE_CLEARED")


def position_key(position):
    symbol = safe_str(position.get("symbol")).upper()
    direction = safe_str(position.get("direction") or position.get("side")).upper()
    strategy_id = position.get("strategy_id") or position.get("playbook") or position.get("strategy")
    if strategy_id:
        strategy_str = safe_str(strategy_id)
        return f"{symbol}|{direction}|{strategy_str}"
    return f"{symbol}|{direction}"


def _parse_ts(value):
    if value in {None, ""}:
        return None
    text = str(value).strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except Exception:
        return None
    if parsed.tzinfo is None:
        return None
    return parsed


def _age_seconds(ts_value, current_time_str):
    ts = _parse_ts(ts_value)
    if ts is None:
        return None
    ref = _parse_ts(current_time_str)
    if ref is None:
        return None
    return (ref - ts).total_seconds()


def lifecycle_diagnostics(
    positions=None,
    orders=None,
    journal=None,
    current_time=None,
    stale_open_seconds=21600,
    stale_exit_pending_seconds=3600,
):
    positions = positions if isinstance(positions, list) else []
    orders = orders if isinstance(orders, list) else []
    journal = journal if isinstance(journal, dict) else {}

    checks = {
        "orphan_positions": [],
        "orphan_orders": [],
        "duplicate_active_positions": [],
        "duplicate_closed_positions": [],
        "stale_open_positions": [],
        "stale_exit_pending_positions": [],
        "pending_journal_entries": [],
        "journal_inconsistencies": [],
        "charges_double_count_risk": [],
        "daily_state_double_update_risk": False,
    }
    reasons = []

    warning_count = 0
    blocking_count = 0
    active_count = 0
    terminal_count = 0
    for p in positions:
        if not isinstance(p, dict):
            continue
        s = normalize_status(p.get("status"))
        if is_active_status(s):
            active_count += 1
        elif is_terminal_status(s):
            terminal_count += 1

    order_id_set = set()
    for o in orders:
        oid = o.get("order_id") if isinstance(o, dict) else None
        if oid is not None:
            order_id_set.add(str(oid))

    position_id_set = set()
    for p in positions:
        if not isinstance(p, dict):
            continue
        pid = p.get("position_id") or p.get("order_id")
        if pid is not None:
            pid_str = str(pid)
            position_id_set.add(pid_str)

    # 1. orphan_positions
    for p in positions:
        if not isinstance(p, dict):
            continue
        status = normalize_status(p.get("status"))
        if not is_active_status(status):
            continue
        oid = p.get("order_id")
        if oid is not None and str(oid) not in order_id_set:
            entry = {
                "position_id": p.get("position_id"),
                "order_id": oid,
                "symbol": p.get("symbol"),
                "status": status,
            }
            checks["orphan_positions"].append(entry)
            reasons.append(f"orphan_position:order_id={oid} not in orders")
            blocking_count += 1

    # 2. orphan_orders
    for o in orders:
        if not isinstance(o, dict):
            continue
        pos_id = o.get("position_id")
        ord_id = o.get("order_id")
        has_id = pos_id is not None or ord_id is not None
        if not has_id:
            continue
        pid_to_check = str(pos_id) if pos_id is not None else str(ord_id)
        if pid_to_check not in position_id_set:
            entry = {
                "order_id": o.get("order_id"),
                "position_id": o.get("position_id"),
                "symbol": o.get("symbol"),
            }
            checks["orphan_orders"].append(entry)
            reasons.append(f"orphan_order:order_id={o.get('order_id')} without matching position")
            warning_count += 1

    # 3. duplicate_active_positions
    active_by_key = {}
    for p in positions:
        if not isinstance(p, dict):
            continue
        status = normalize_status(p.get("status"))
        if not is_active_status(status):
            continue
        key = position_key(p)
        if key not in active_by_key:
            active_by_key[key] = []
        active_by_key[key].append({
            "position_id": p.get("position_id"),
            "order_id": p.get("order_id"),
            "symbol": p.get("symbol"),
            "direction": p.get("direction"),
            "strategy_id": p.get("strategy_id") or p.get("playbook") or p.get("strategy"),
            "status": status,
        })
    for key, entries in active_by_key.items():
        if len(entries) > 1:
            checks["duplicate_active_positions"].append({
                "key": key,
                "count": len(entries),
                "entries": entries,
            })
            reasons.append(f"duplicate_active_positions:key={key} count={len(entries)}")
            blocking_count += 1

    # 4. duplicate_closed_positions
    terminal_by_pid = {}
    for p in positions:
        if not isinstance(p, dict):
            continue
        status = normalize_status(p.get("status"))
        if not is_terminal_status(status):
            continue
        pid = p.get("position_id")
        if pid is None:
            pid = p.get("order_id")
        if pid is None:
            continue
        pid_str = str(pid)
        if pid_str not in terminal_by_pid:
            terminal_by_pid[pid_str] = []
        terminal_by_pid[pid_str].append({
            "position_id": p.get("position_id"),
            "order_id": p.get("order_id"),
            "symbol": p.get("symbol"),
            "status": status,
            "closed_at": p.get("closed_at"),
            "exit_time": p.get("exit_time"),
        })
    for pid, entries in terminal_by_pid.items():
        close_times = set()
        for e in entries:
            ct = e.get("closed_at") or e.get("exit_time")
            if ct is not None:
                close_times.add(str(ct))
        if len(close_times) > 1:
            checks["duplicate_closed_positions"].append({
                "position_id": pid,
                "count": len(entries),
                "unique_close_times": sorted(close_times),
                "entries": entries,
            })
            reasons.append(f"duplicate_closed_positions:pid={pid} count={len(entries)} close_times={close_times}")
            warning_count += 1

    # 5. stale_open_positions
    for p in positions:
        if not isinstance(p, dict):
            continue
        status = normalize_status(p.get("status"))
        if status != "OPEN":
            continue
        opened = p.get("opened_at") or p.get("created_at") or p.get("entry_time")
        if opened is None:
            continue
        age = _age_seconds(opened, current_time) if current_time else None
        if age is None:
            continue
        if age > stale_open_seconds:
            checks["stale_open_positions"].append({
                "position_id": p.get("position_id"),
                "order_id": p.get("order_id"),
                "symbol": p.get("symbol"),
                "opened_at": opened,
                "age_seconds": round(age, 1),
                "threshold_seconds": stale_open_seconds,
            })
            reasons.append(f"stale_open:order_id={p.get('order_id')} age={round(age, 1)}s > {stale_open_seconds}s")
            blocking_count += 1

    # 6. stale_exit_pending_positions
    for p in positions:
        if not isinstance(p, dict):
            continue
        status = normalize_status(p.get("status"))
        if status != "EXIT_PENDING":
            continue
        ref_ts = p.get("updated_at") or p.get("exit_requested_at")
        if ref_ts is None:
            continue
        age = _age_seconds(ref_ts, current_time) if current_time else None
        if age is None:
            continue
        if age > stale_exit_pending_seconds:
            checks["stale_exit_pending_positions"].append({
                "position_id": p.get("position_id"),
                "order_id": p.get("order_id"),
                "symbol": p.get("symbol"),
                "ref_timestamp": ref_ts,
                "age_seconds": round(age, 1),
                "threshold_seconds": stale_exit_pending_seconds,
            })
            reasons.append(f"stale_exit_pending:order_id={p.get('order_id')} age={round(age, 1)}s > {stale_exit_pending_seconds}s")
            warning_count += 1

    # 7. pending_journal_entries
    if isinstance(journal, dict):
        for key, entry in journal.items():
            if not isinstance(entry, dict):
                continue
            entry_status = normalize_status(entry.get("status"))
            if entry_status in ("PENDING",):
                checks["pending_journal_entries"].append({
                    "journal_key": key,
                    "status": entry_status,
                    "order_id": entry.get("order_id"),
                    "position_id": entry.get("position_id"),
                })
                reasons.append(f"pending_journal:key={key} status={entry_status}")
                blocking_count += 1

    # 8. journal_inconsistencies
    if isinstance(journal, dict):
        for key, entry in journal.items():
            if not isinstance(entry, dict):
                continue
            entry_status = normalize_status(entry.get("status"))
            if entry_status != "COMMITTED":
                continue
            ref_oid = entry.get("order_id")
            ref_pid = entry.get("position_id")
            missing = []
            if ref_oid is not None and str(ref_oid) not in order_id_set:
                missing.append(f"order_id={ref_oid}")
            if ref_pid is not None and str(ref_pid) not in position_id_set and ref_pid != ref_oid:
                missing.append(f"position_id={ref_pid}")
            if missing:
                checks["journal_inconsistencies"].append({
                    "journal_key": key,
                    "order_id": ref_oid,
                    "position_id": ref_pid,
                    "missing": missing,
                })
                reasons.append(f"journal_inconsistency:key={key} missing {', '.join(missing)}")
                blocking_count += 1

    # 9. charges_double_count_risk
    charge_keys_seen = {}
    for p in positions:
        if not isinstance(p, dict):
            continue
        pid = p.get("position_id") or p.get("order_id")
        if pid is None:
            continue
        pid_str = str(pid)
        has_charges = p.get("charges_model_version") is not None or p.get("paper_charges") is not None
        if not has_charges:
            continue
        if pid_str not in charge_keys_seen:
            charge_keys_seen[pid_str] = []
        charge_keys_seen[pid_str].append({
            "position_id": p.get("position_id"),
            "order_id": p.get("order_id"),
            "symbol": p.get("symbol"),
            "charges_model_version": p.get("charges_model_version"),
            "paper_charges": p.get("paper_charges"),
            "status": p.get("status"),
        })
    for pid_str, entries in charge_keys_seen.items():
        if len(entries) > 1:
            checks["charges_double_count_risk"].append({
                "key": pid_str,
                "count": len(entries),
                "entries": entries,
            })
            reasons.append(f"charges_double_count:pid={pid_str} count={len(entries)}")
            warning_count += 1

    # 10. daily_state_double_update_risk
    if checks["duplicate_closed_positions"] or checks["charges_double_count_risk"]:
        checks["daily_state_double_update_risk"] = True

    status = "OK"
    if blocking_count > 0:
        status = "BLOCKING"
    elif warning_count > 0:
        status = "WARNING"

    return {
        "healthy": status == "OK",
        "status": status,
        "checks": checks,
        "summary": {
            "positions_count": len(positions),
            "orders_count": len(orders),
            "active_count": active_count,
            "terminal_count": terminal_count,
            "warning_count": warning_count,
            "blocking_count": blocking_count,
        },
        "reasons": reasons,
    }
