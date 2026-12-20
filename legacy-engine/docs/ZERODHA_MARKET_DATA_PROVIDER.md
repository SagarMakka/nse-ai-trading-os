# Zerodha Backup Market Data Provider

## 1. Role

Zerodha Kite Connect is added only as a backup market-data provider behind
`MarketDataRouter`. Dhan remains broker/provider A. Zerodha is provider B for
bounded quotes, OHLC snapshots, historical candles, and optional LTP streaming.

## 2. Non-goals

This integration does not migrate broker execution, does not place Zerodha
orders, does not process order postbacks, and does not enable live trading.
All order placement remains on the existing PAPER-only guarded path.

## 3. Auth and token flow

The operator creates a Kite access token daily. The helper prints the Kite
login URL in the official Kite Connect format:
`https://kite.zerodha.com/connect/login?v=3&api_key=<api_key>`. The redirect
URL is the value registered in the Zerodha developer console and is not added
as a login URL query parameter.

After successful login, Zerodha redirects to the registered callback with a
short-lived `request_token` query parameter. Exchange it immediately. The
helper computes the checksum locally from `api_key + request_token +
api_secret`, posts it to `/session/token` with `X-Kite-Version: 3`, masks the
token in output, and stores it in the configured secrets location. The access
token expires at 6 AM the next day.

The helper loads only Zerodha-related keys from the project `.env` file. The
operator no longer needs to run `set -a`, `source .env`, or `set +a` before the
Zerodha setup commands.

Reliable manual flow:

1. Print guided safe-auth instructions and diagnostics:
   `env PYTHONPATH=. venv/bin/python scripts/zerodha_guided_auth.py --manual`
2. Write a fresh single-line Kite login URL to a file:
   `env PYTHONPATH=. venv/bin/python scripts/zerodha_token_setup.py --print-login-url-file /tmp/zerodha_login_url.txt`
3. Prefer `nse-zerodha-auth` so the server captures and exchanges the callback.
   If callback forwarding fails, use `nse-zerodha-auth --paste-redirect` and
   paste the final redirect URL into its hidden prompt.
4. Never place the one-time token in command arguments or shell history.
5. Refresh instruments:
   `env PYTHONPATH=. venv/bin/python scripts/zerodha_instruments_refresh.py`
6. Run preflight:
   `env PYTHONPATH=. venv/bin/python scripts/zerodha_preflight.py`

Useful auth helper options:

- `--print-login-url` prints only the clean login URL and exits.
- `--print-login-url-file /tmp/zerodha_login_url.txt` writes only the clean URL
  to a file so terminal wrapping cannot corrupt it.
- `--with-redirect-params KEY=VALUE` appends official Kite `redirect_params`.
  Repeat the option for multiple values. This is different from the registered
  redirect URL.
- `--paste-redirect` reads and validates the final redirect URL through hidden
  terminal input.
- `--manual` prints the operator steps.

Guided auth helper:

- `env PYTHONPATH=. venv/bin/python scripts/zerodha_guided_auth.py --manual`
- `env PYTHONPATH=. venv/bin/python scripts/zerodha_guided_auth.py --paste-redirect --complete`
- The guided helper never asks for, types, prints, or stores Zerodha password or
  TOTP. The operator enters those only on official `kite.zerodha.com`.

Optional local callback helper:

- `env PYTHONPATH=. venv/bin/python scripts/zerodha_local_callback_listener.py`
- Run it on the same machine as the browser because the registered redirect URL
  is `http://127.0.0.1:18765/zerodha/callback`.
- The browser page and local terminal report capture status only; token values
  are never displayed.
- Prefer `nse-zerodha-auth` so capture and exchange remain one server-side flow.
  Its fallback accepts the final redirect URL through hidden input.
- If the browser is on Windows and the repo is on the remote server, use
  `scripts/zerodha_callback_listener_windows.ps1` on Windows and follow
  `docs/ZERODHA_AUTH_WINDOWS_GUIDE.md`.

## 4. Instrument mapping

The instrument master is downloaded once per day when Zerodha is configured.
Only NSE equity rows are kept. The runtime cache maps `NSE:TRADINGSYMBOL` to
`instrument_token`. Display/status paths use bounded lookup for Final30 and
open-position symbols and never scan the full live universe.

## 5. REST LTP and OHLC

REST quote calls use `NSE:SYMBOL`. `/quote/ltp` provides bounded LTP fallback.
`/quote/ohlc` provides a bounded OHLC + LTP snapshot. Missing keys are treated
as missing data and recorded as provider warnings, not as a false green.
When Kite REST does not provide an exchange event timestamp, its fetch time is
recorded separately and marked ambiguous. That observation can prove provider
connectivity, but it cannot authorize an entry or normal exit.

## 6. Historical candles

Historical candles use `/instruments/historical/:instrument_token/:interval`
with `5minute` as the normal interval. Requests include `Authorization: token`
and `X-Kite-Version: 3`. The provider asks for exchange-session windows instead
of wall-clock after-hours windows, so post-market checks query the completed NSE
session instead of empty evening timestamps. Candles are converted from Kite's
`[timestamp, open, high, low, close, volume]` rows into the router candle
contract and selected only when current and fresh.

Preflight is allowed to validate the historical endpoint with the previous
completed weekday session if the current/session window returns no real
candles. This fallback is preflight-only and does not fake readiness: Zerodha is
marked connectivity-ready only when real candles are returned. The report's
`trade_authorizing_ready` field remains false unless LTP also carries fresh,
non-ambiguous provider event-time evidence. Final30 and the market-data router
remain the authorities for current-session trade readiness.

## 7. WebSocket LTP

The optional WebSocket path uses `wss://ws.kite.trade` with `api_key` and
`access_token`. It subscribes only to bounded instrument tokens: Final30,
open-position symbols, or another explicitly bounded operator list. LTP mode
is enough for fast open-position protection.

## 8. Router failover

The router remains the authority:

- Dhan fresh: select Dhan.
- Dhan stale/missing and Zerodha fresh with non-ambiguous provider event time:
  select Zerodha.
- Fetch-time-only Zerodha evidence: keep connectivity available but reject it
  for trade authorization.
- both stale/missing: return `TRUE_EXTERNAL_PROVIDER_BLOCKER` or a precise
  provider status.
- configured providers disagree beyond tolerance: block entry.

## 9. Provider disagreement

Dhan and Zerodha fresh LTP values are compared using the router disagreement
bps setting. Disagreement blocks new entries. Open-position monitoring remains
conservative and uses the stale-LTP fail-safe if no reliable fresh quote exists.

## 10. Open-position protection

For open PAPER positions, WebSocket-fresh Zerodha LTP can protect the monitor
when Dhan is stale. If Zerodha also goes stale, the existing PAPER fail-safe
blocks new entries and selects the official PAPER square-off action at the hard
threshold. Live broker paths remain disallowed.

## 11. Daily operator steps

1. Generate the Zerodha access token before market use.
2. Refresh Zerodha instruments if the cache is missing or stale.
3. Run Zerodha preflight.
4. Run the existing market-open validation/startup sequence only after all
   paper-runtime gates pass.

Exact commands without installed aliases:

- `env PYTHONPATH=. venv/bin/python scripts/zerodha_token_setup.py --print-login-url-file /tmp/zerodha_login_url.txt`
- `nse-zerodha-auth --paste-redirect --complete`
- `env PYTHONPATH=. venv/bin/python scripts/zerodha_guided_auth.py --paste-redirect --complete`
- `env PYTHONPATH=. venv/bin/python scripts/zerodha_instruments_refresh.py`
- `env PYTHONPATH=. venv/bin/python scripts/zerodha_preflight.py`

## 12. Security rules

No credential or token is printed. `ZERODHA_MARKET_DATA_ENABLED` defaults to
`false`. Missing config disables the provider or reports `ZERODHA_AUTH_REQUIRED`
without crashing startup. Runtime caches under `data/` are not committed.
