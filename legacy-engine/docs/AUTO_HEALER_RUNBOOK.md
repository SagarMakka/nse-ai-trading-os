# PAPER Auto-Healer Runbook

The auto-healer is a PAPER-only operational supervisor. It never enables live trading, never calls broker order paths, and never prints credentials.

Run status:

```bash
nse-auto-healer --status
```

Run one recovery pass:

```bash
nse-auto-healer --once
```

Watch continuously:

```bash
nse-auto-healer --watch
```

Generate a sanitized incident report without healing:

```bash
nse-auto-healer --report-only
```

Health classes:

- `GREEN_READY`: all paper gates are ready.
- `YELLOW_SELF_HEALING`: a known recoverable issue has a deterministic playbook.
- `ORANGE_WAIT_RETRY`: external dependency is unavailable or market is not open; retry/backoff is scheduled.
- `RED_ESCALATE`: hard operational issue requiring operator or code fix.
- `BLACK_HALT`: critical safety issue; new entries stay blocked.

Implemented playbooks include premarket supervisor arming, provider warmup/backoff, stale cache quarantine, final30 discovery/resume, legacy runtime conflict cleanup, canonical paper session start, stale monitor check, EOD paper squareoff, stale operator stop handling, state corruption incident reporting, schema drift normalization status, and explicit paper auto-approval handling.

`HEAL_LEGACY_RUNTIME_CONFLICT` owns cleanup for old tmux/process state. It detects legacy `tradingengine`, duplicate `nse-paper-session*` variants, and repo-owned orphan loops for `paper_session_loop.py`, `market_open_supervisor.py`, `day_controller.py`, and `auto_healer_loop.py`. Cleanup runs only in PAPER mode with live orders disabled, no open paper positions, no pending exits, no active paper orders, no broker-order path call, no credential print event, and healthy or recovered runtime state files. If any gate fails, new entries stay blocked and the healer reports the exact blocker plus the next operator command.

Auto-healing is limited to deterministic operational actions. It does not modify source code during market hours. For unknown exceptions, syntax/import errors, corrupt state that cannot be recovered, live safety flag mismatches, Dhan auth/IP blocks, or monitor failures with open positions, it blocks new entries and writes a sanitized report under `reports/auto_healer_incident_*.md`.
