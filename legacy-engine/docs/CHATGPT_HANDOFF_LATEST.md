# ChatGPT Handoff Latest

Project root: `/root/nse-trading-engine`

Hard stop:
- If the root is `/opt/paperclipai` or anything other than `/root/nse-trading-engine`, stop with `WRONG_PROJECT_ROOT_STOPPED`.

Daily operation:

```bash
nse-start
```

Current architecture:
- Startup refresh paths may rebuild universe and market-data caches once.
- Readiness/status paths use cache-first logic and must not scan the full NSE master CSV.
- Paper readiness is bounded and includes `elapsed_ms`, `data_source`, `cache_age_seconds`, `slow_sections`, `timed_out_sections`, `diagnostic_hints`, and `next_safe_command`.
- Operator doctor: `env PYTHONPATH=. venv/bin/python scripts/operator_doctor.py --paper`

Safety:
- PAPER mode only.
- Live trading disabled.
- No real broker order paths.
- No secrets in output.
- Paper auto-approval stopped by default.

Good no-trade status:
- `NO_VALID_SETUP_BUT_SYSTEM_READY`

Paper candidate status:
- `PAPER_ORDER_READY`; dry-run and explicit operator approval are still required.

NSE-69 continuous PAPER session:
- Script: `env PYTHONPATH=. venv/bin/python scripts/paper_session_loop.py --paper --interval-seconds 60`
- Tmux start: `nse-paper-start`
- Tmux stop: `nse-paper-stop`
- Log tail: `nse-paper-tail`
- Compact check: `nse-paper-check`
- Direct loop wrapper: `nse-paper-session --interval-seconds 60`
- Direct stop: `nse-paper-session --stop`
- Lock: `data/paper_session.lock`
- State: `data/paper_session_state.json`
- Heartbeats: `data/paper_session_cycles.jsonl`
- Status: `nse-paper-status`
- No-setup statuses continue scanning while market is open.
- Provider/candle/cache/cooldown retry states continue scanning and do not place trades.
- Valid candidates do not auto-execute unless the operator types `YES` at the PAPER-only approval prompt for that process.
- Paper auto-approval remains stopped by default.
