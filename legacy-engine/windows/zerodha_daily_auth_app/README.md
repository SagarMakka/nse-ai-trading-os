# Zerodha Daily Auth Windows App

This folder contains the standalone Windows desktop app for daily Zerodha
backup market-data auth. It replaces the daily PowerShell helper as the normal
operator experience.

Daily flow:

1. Double-click `Zerodha Daily Auth`.
2. The app verifies fixed callback port `18765`.
3. The app starts a local callback listener at
   `http://127.0.0.1:18765/zerodha/callback`.
4. The app opens a clean Edge/Chrome profile on the official minimal Kite URL.
5. The operator completes Zerodha login only on `kite.zerodha.com`.
6. The app captures `request_token` and sends it to the server over SSH stdin.
7. Success is shown only when the server returns `ZERODHA_BACKUP_READY`.

The callback port is fixed because Zerodha redirects only to the URL registered
in the Zerodha Developer Console. Do not switch to a random free port unless the
registered redirect URL and server config are also changed.

## Build EXE On Windows

```powershell
powershell -ExecutionPolicy Bypass -File .\build_windows_app.ps1
```

The script uses PyInstaller and writes `dist\ZerodhaDailyAuth.exe`.

## Script Mode

If an EXE is not available, the installer uses `pythonw.exe` to launch
`zerodha_daily_auth_app.py`.

## Security

- No broker API secret is embedded in the app.
- No access token is embedded in the app.
- `request_token` is sent through SSH stdin, not command-line arguments.
- Logs are redacted and stored under
  `%USERPROFILE%\NSE-Zerodha-Auth\logs\`.
- The PowerShell helper is kept only as fallback:
  `zerodha_daily_auth_fallback.ps1`.
