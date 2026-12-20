# Zerodha One-Click Daily Auth

Zerodha Kite Connect access tokens expire daily around 6 AM. That cannot be
made permanent safely or legitimately. This workflow makes the renewal fast; it
does not automate Zerodha login credentials or the one-time code.

## One-time setup

Use the dedicated callback URL:

```text
http://127.0.0.1:18765/zerodha/callback
```

In Zerodha Developer Console, update the app redirect URL to exactly that
value. The Kite login URL itself does not carry `redirect_url`, so the Console
value and `.env` must match.

On the server:

```bash
nse-zerodha-auth --prepare-permanent-windows-flow --server-host 192.0.2.10 --server-user root
```

Copy the generated installer to Windows and run it:

```powershell
scp root@192.0.2.10:/tmp/install_zerodha_desktop_auth_app.ps1 C:\Users\KRISHNA\Downloads\
powershell -ExecutionPolicy Bypass -File C:\Users\KRISHNA\Downloads\install_zerodha_desktop_auth_app.ps1
```

The installer creates:

- `%USERPROFILE%\NSE-Zerodha-Auth\config.json`
- `%USERPROFILE%\NSE-Zerodha-Auth\zerodha_daily_auth_app.py`
- `%USERPROFILE%\NSE-Zerodha-Auth\ZerodhaDailyAuth.exe` if a packaged EXE is supplied
- `%USERPROFILE%\NSE-Zerodha-Auth\zerodha_daily_auth_fallback.ps1`
- Desktop shortcut: `Zerodha Daily Auth.lnk`
- Start Menu shortcut under `NSE`

## Daily use — preferred one-command server flow

1. In the server's authenticated SSH/VS Code Remote SSH terminal, run:

```bash
nse-zerodha-auth
```

2. If using a Windows browser, forward local port `18765` to server
   `127.0.0.1:18765` using VS Code Remote SSH's Ports view, or open a local
   Windows terminal and run `ssh -N -L 18765:127.0.0.1:18765 root@SERVER`.
   The server callback remains bound to loopback only.
3. Open the printed official Kite login URL. Enter password and TOTP only on
   `kite.zerodha.com`.
4. The server CLI captures the callback, exchanges the one-time token once,
   stores it through the existing `.env` authority, refreshes instruments, and
   runs the existing preflight/profile validation. It never prints token
   values. Continue only after:

```text
ZERODHA_BACKUP_READY
```

Then run the normal PAPER readiness checks and follow the startup coordinator's
next action. The provider-intelligence report should show current Zerodha LTP
and candle availability as `READY` or `RECOVERED`; older auth or missing-data
incidents remain historical and must not appear as current active incidents.

```bash
env PYTHONPATH=. venv/bin/python scripts/provider_intelligence_report.py --human
```

## Security rules

- Do not automate Zerodha password or TOTP.
- Do not paste password or TOTP into the desktop app, PowerShell, or the server.
- Do not put a request token in command arguments, shell history, or logs.
- Do not print `api_secret`, access token, or authorization headers.
- Do not stage `.env` or `data/**`.
- This is PAPER market-data backup auth only; it does not call broker order paths.
- Keep `http://127.0.0.1:18765/zerodha/callback` fixed unless the Zerodha
  Developer Console redirect URL and server config are also changed.

## Troubleshooting

- Port occupied: the desktop app shows PID/process. It can stop stale helper
  instances automatically, prompts before stopping VS Code, and requires
  operator approval for unknown processes.
- SSH not configured: fix Windows SSH key/agent access to `root@SERVER`.
- Token expired: rerun the shortcut and complete Kite login immediately.
- No `request_token`: confirm the Zerodha Console redirect URL exactly matches
  `http://127.0.0.1:18765/zerodha/callback`.
- If callback forwarding is unavailable, run `nse-zerodha-auth --paste-redirect`
  and paste the final redirect URL into the hidden prompt. Do not copy only the
  token or put it in a command line.
- Browser stuck: close the temporary browser window and rerun the shortcut.
- Setup drift: run `nse-zerodha-auth --doctor` and
  `nse-zerodha-auth --print-redirect-setup`.
