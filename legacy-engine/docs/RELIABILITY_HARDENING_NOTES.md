# Reliability Hardening Notes

Final hardening changes:
- Readiness now uses cached universe and cached market data instead of scanning the full Dhan master CSV.
- `/paperclip/paper-readiness` has a route-level timeout guard and returns `READINESS_ENDPOINT_TIMEOUT` with a next safe command if the cached path is slow.
- `status_summary.py` uses bounded API calls and fast local fallbacks.
- Universe refresh writes `data/dynamic_universe_cache.json`; readiness reads that cache first.
- `scripts/operator_doctor.py --paper` checks root, API health, readiness response time, caches, cooldown, auto-approval, positions, disk, and safety flags without placing orders or calling live paths.

No safety gates were loosened:
- PAPER mode remains required.
- Live order flags remain blocked.
- Dhan cooldown is not bypassed.
- Paper auto-approval remains stopped by default.
- Missing required data maps to precise data blockers.
- No setup maps to safe no-trade status.

External provider, network, market, and token failures cannot be eliminated. They are bounded, classified, and recoverable through the `next_safe_command` field.

## NSE-69 Session Loop Hardening

- Continuous PAPER scanning is isolated in `scripts/paper_session_loop.py`.
- A single active loop is enforced by `data/paper_session.lock`; stale locks are removed only when the recorded process is gone or the lock is too old.
- The loop checks project root, PAPER/live flags, calendar, provider/cooldown status, duplicate open paper positions, readiness, liquidity, strategy, agent pipeline, and position monitoring each cycle.
- Market-closed gating occurs before Dhan refresh calls.
- `NO_VALID_SETUP_BUT_SYSTEM_READY` and `NO_TRADE` are safe cycle outcomes and do not stop the loop.
- `CORE_LTP_ONLY`, stale/partial candles, provider errors, Dhan cooldown, and candle provider errors are logged as retry heartbeats and do not terminate the continuous session.
- Dhan 401 responses are classified as `DHAN_TOKEN_UNAUTHORIZED` and put the provider into cooldown so the engine does not spam invalid-token requests.
- Every cycle writes compact JSON to stdout and `data/paper_session_cycles.jsonl`.
- Candidate execution requires explicit same-process PAPER approval and still uses only the paper broker path.
- `data/paper_session_state.json` lets `status_summary.py` and `operator_doctor.py --paper` report session state without controlling the loop.
