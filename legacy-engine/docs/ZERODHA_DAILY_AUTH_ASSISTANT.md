# Zerodha Daily Auth Assistant

Zerodha access tokens expire daily around 6 AM. The assistant renews the token
quickly; it does not remove the required daily user login and does not automate
password or TOTP entry.

## Preferred flow

One-time:

```bash
nse-zerodha-auth --prepare-permanent-windows-flow --server-host 192.0.2.10 --server-user root
```

Daily from the server's authenticated SSH/VS Code Remote SSH terminal:

```text
nse-zerodha-auth
```

When the browser runs on Windows, forward Windows loopback port 18765 to the
server's loopback port 18765 through VS Code Remote SSH, or use a local tunnel:
`ssh -N -L 18765:127.0.0.1:18765 root@SERVER`.

Expected final result:

```text
ZERODHA_BACKUP_READY
```

After that, continue with the normal PAPER readiness checks. This auth assistant
does not start runtime sessions.

The helper opens a clean browser profile on the official Kite login URL, listens
on:

```text
http://127.0.0.1:18765/zerodha/callback
```

and exchanges the captured `request_token` in the same server process. If the
callback cannot be delivered, use the same CLI's hidden-input fallback:

```bash
nse-zerodha-auth --paste-redirect --complete
```

## Redirect setup

Run:

```bash
nse-zerodha-auth --print-redirect-setup
```

Action required in Zerodha Developer Console:

```text
http://127.0.0.1:18765/zerodha/callback
```

Then verify `.env` manually contains:

```text
ZERODHA_AUTH_LISTEN_PORT=18765
ZERODHA_AUTH_CALLBACK_PATH=/zerodha/callback
ZERODHA_REDIRECT_URL=http://127.0.0.1:18765/zerodha/callback
```

Do not stage `.env`.

## Commands

```bash
nse-zerodha-auth --doctor
nse-zerodha-auth --print-redirect-setup
nse-zerodha-auth --windows-app-install-guide
nse-zerodha-auth --emit-windows-app-installer /tmp/install_zerodha_desktop_auth_app.ps1 --server-host 192.0.2.10 --server-user root --port 18765
nse-zerodha-auth --request-token-stdin --complete
```

Legacy Windows-helper compatibility mode remains available where needed:

```bash
nse-zerodha-auth --mode windows-helper
```

Do not place request tokens in command arguments or shell history.

## Startup behavior

If Dhan primary can run and Zerodha backup is optional, expired Zerodha auth is a
degraded backup warning:

```text
ZERODHA_AUTH_REQUIRED
next_action: run Desktop shortcut "Zerodha Daily Auth" or nse-zerodha-auth --prepare-permanent-windows-flow
```

If Zerodha backup readiness is required, startup blocks with the same exact
operator action. Data readiness gates are not weakened.

## Security boundary

Enter Zerodha password and TOTP only on official `kite.zerodha.com`. The scripts
never ask for, type, store, scrape, or automate those credentials. Server output
does not print request tokens, `api_secret`, access tokens, or authorization
headers. The final redirect URL fallback uses hidden terminal input and checks
its host, port, path, request token, and state when enabled.
