# Zerodha Auth From A Windows Browser

This guide is for the common setup where the repo runs on the server and the
browser runs on a Windows laptop. The daily target is 30-60 seconds after the
one-time setup.

## One-time setup

1. Set the Zerodha Developer Console redirect URL exactly:

```text
http://127.0.0.1:18765/zerodha/callback
```

2. On the server, generate the installer:

```bash
nse-zerodha-auth --prepare-permanent-windows-flow --server-host 192.0.2.10 --server-user root
```

3. Copy it to Windows:

```powershell
scp root@192.0.2.10:/tmp/install_zerodha_desktop_auth_app.ps1 C:\Users\KRISHNA\Downloads\
```

4. Install:

```powershell
powershell -ExecutionPolicy Bypass -File C:\Users\KRISHNA\Downloads\install_zerodha_desktop_auth_app.ps1
```

The installer creates `%USERPROFILE%\NSE-Zerodha-Auth\config.json`, the desktop
app script or packaged EXE, a fallback helper, a Desktop shortcut named
`Zerodha Daily Auth`, and a Start Menu shortcut. It stores no server password
and relies on existing SSH key/agent/password entry.

## Daily flow — preferred server-side CLI

1. In the server's authenticated SSH/VS Code Remote SSH terminal, run:

```bash
nse-zerodha-auth
```

2. Forward Windows loopback port `18765` to server `127.0.0.1:18765` using
   VS Code Remote SSH's Ports view, or from Windows use:
   `ssh -N -L 18765:127.0.0.1:18765 root@SERVER`.
3. Open the CLI's official Kite login URL and enter password/TOTP only on
   `kite.zerodha.com`.
4. The one-shot server listener accepts only its configured callback path and
   exchanges the request token in memory. If the callback cannot be delivered,
   use `nse-zerodha-auth --paste-redirect`; paste the final redirect URL into
   hidden input.

The legacy Windows desktop helper remains an optional compatibility path. It
listens only on Windows loopback and pipes the token to the existing server
authority over SSH stdin; it never prints the token.

The registered URI remains:

```text
http://127.0.0.1:18765/zerodha/callback
```

Success is shown only when server output contains:

```text
ZERODHA_BACKUP_READY
```

Then continue the normal PAPER readiness checks. This auth flow does not start
runtime sessions. `ZERODHA_BACKUP_READY` at this step confirms the supported
authentication/connectivity workflow; it does not replace current-session
provider-event, Final30, disagreement, or canonical reconciliation gates.

## Troubleshooting

- Port occupied: the app prints the owner process. It can stop a stale helper,
  prompts before stopping VS Code, and does not blindly stop unknown processes.
- SSH not configured: verify `ssh root@SERVER` works from Windows.
- Token expired: rerun the shortcut and complete login immediately.
- No request token: verify the Zerodha Console redirect URL and `.env` both use
  `http://127.0.0.1:18765/zerodha/callback`.
- Browser stuck: close the temporary profile window and rerun the shortcut.
- Setup drift: run `nse-zerodha-auth --doctor` and
  `nse-zerodha-auth --print-redirect-setup`.

## Security

The helper does not automate Zerodha password or TOTP, does not store SSH
passwords, and does not print request tokens, API secret, access token, or
authorization headers. The preferred one-command flow keeps the exchange on
the server; the legacy Windows helper sends its token over SSH stdin rather
than command arguments.
