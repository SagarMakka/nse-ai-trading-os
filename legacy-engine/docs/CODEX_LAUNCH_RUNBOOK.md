# Codex Launch Runbook

Use the NSE launcher, not raw `codex`.

```bash
nse-codex
```

The launcher forces:

```bash
codex --cd /root/nse-trading-engine
```

Project root must be `/root/nse-trading-engine`. A runtime or Codex session under `/opt/paperclipai` is wrong-root and must be treated as blocked.

Fallback launcher:

```bash
scripts/nse_codex_launcher.sh
```

Do not edit credentials, `.env`, or live-trading flags from a launcher.
