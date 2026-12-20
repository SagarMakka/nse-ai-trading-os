# Old Paperclip NSE Issue Board

The verified Paperclip home for the NSE issue board is:

```text
/home/paperclip/.paperclip
```

The temporary home below is not the NSE issue board and must never be used:

```text
/tmp/paperclip-dashboard-ui
```

The onboarding screen appeared because Paperclip was started with that fresh temporary home instead of the verified old PostgreSQL database. The guarded start command stops only a Paperclip process using the wrong home, quarantines that directory under `/var/tmp`, backs up the correct offline home before a start, refuses automatic migrations, disables agent heartbeats, and starts as user `paperclip` on port `13100`.

## Operator Commands

Start or verify the old issue board:

```bash
start-paperclip
```

Check status:

```bash
paperclip-old-status
```

Equivalent fallback:

```bash
paperclip-old-start
```

The optional `start paperclip` form is intentionally not installed because `/usr/local/bin/start` already exists. Use `start-paperclip` as the official command.

## Browser

```text
http://127.0.0.1:13100/NSE/issues
http://127.0.0.1:13100/NSE/issues/NSE-53
```

Do not run onboarding and do not point `PAPERCLIP_HOME` at `/tmp/paperclip-dashboard-ui`.
