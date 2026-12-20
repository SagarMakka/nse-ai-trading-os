# Paperclip System Audit

Primary audit endpoint:

```bash
curl -s http://127.0.0.1:8080/paperclip/self-heal/status
```

Related endpoints:

- `/paperclip/runtime/health`
- `/paperclip/startup-self-test`
- `/paperclip/issue-runner/status`
- `/paperclip/agents/health`
- `/paperclip/agents/decision-board`
- `/paperclip/state-audit`
- `/paperclip/loophole-scan`
- `/paperclip/production-readiness`

Paperclip issue runner states such as `CODEX_MANUAL_RESOLUTION` and `STALE_RECOVERY_CARD` are non-critical warnings when runtime and target-host verification pass. `RECOVERY_LOOP_DETECTED`, runtime mismatch, wrong root, active live flags, stale session, open positions, or provider blockers are trading blockers.

CMO and UI agents are non-trading agents. Strategy agents cannot execute orders. Risk and compliance agents can veto but cannot force a trade.
