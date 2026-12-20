# NSE Engine V2 operator guide

NSE Engine V2 runs one systemd-owned application process backed by one
canonical SQLite database. Production mode consumes real, read-only Dhan NSE
market data and performs local PAPER execution only. No real broker order can
be placed by this application.

## Authentication and service

The systemd unit runs the supervisor in the foreground with
`Restart=on-failure`. Dhan long-lived credentials are read from the root-owned
`/etc/nse-v2/dhan-auth.env` file. A validated access token is reused from the
protected `/var/lib/nse-v2/auth/dhan-token` cache when possible; expired or
invalid tokens are refreshed through the Dhan authentication flow. These paths
are managed outside the repository and must not be removed during source
cleanup.

Normal commands are:

```bash
nse start
nse status
nse stop
nse halt
nse resume
nse ml status
```

The production unit uses `/var/lib/nse-v2` as its state directory. A normal
start against an existing owner does not create another supervisor. The
application owns one SQLite database, one lock, and one control socket in that
directory.

## Status and readiness

`nse status` reports process, lifecycle, database, provider, session, recovery,
fresh-data, and paper-ledger state. With an open paper position, entries remain
blocked until the current session is open, Dhan is connected, a genuine fresh
quote is available, and the protective plan is healthy. A restart reconstructs
open paper exposure from SQLite before entry readiness can return.

`--json` selects the same status surface in machine-readable form. `halt` and
`resume` operate the durable emergency control. Do not unlink the owner lock,
replace the control socket, or modify the canonical database while the service
is running.

Intelligence starts in `SHADOW` mode. The local quant provider uses completed
5-minute candles and fresh Dhan evidence, records a strict structured
decision, and permits `NO_TRADE` without error. It loads a hashed model from
the external model directory and has no ledger or execution authority. The
model artifact is not economic state. `PAPER_AUTO` is an explicit controlled
mode and additionally requires an approved artifact; it still passes through
deterministic sizing, CP3 risk admission, and atomic protection.

## Paper economics

Paper proposals use deterministic risk admission and genuine provider quote
evidence. Entry plus atomic protection, exits, fills, charges, realized P&L,
quantity conservation, and reconciliation are recorded through `PaperLedger`
and SQLite. Paper exits never call a broker order API.

## Recovery

Provider and internal task failures use bounded retry backoff. Authentication
problems report `NEEDS_AUTH`; stale or disconnected market data and protection
failures report degraded readiness. systemd restarts the application after an
unexpected process death. On recovery, Dhan authentication/token reuse,
WebSocket subscription, quote freshness, and paper protection are restored
before new entries are allowed.

## Installation and tests

Python 3.11 or newer on Linux with local filesystem storage is required.

```bash
python3 -m venv .venv
.venv/bin/python -m pip install .
.venv/bin/python -m pip install '.[test]'
.venv/bin/python -m pytest
```

The test suite uses isolated temporary state, real subprocesses, local Unix
IPC, SQLite, deterministic fake providers, structured-output faults, and crash
recovery. Test controls are disabled during normal production operation. CP4
intelligence validation proves safe plumbing and temporal correctness; it does
not claim profitability or readiness for real capital. The local baseline's
offline report may correctly conclude that no edge is proven.
