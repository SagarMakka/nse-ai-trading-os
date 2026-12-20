from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class FailureEntry:
    code: int
    name: str
    detector: str
    severity: str
    repair: str
    fallback: str
    next_command: str
    test_coverage: bool = False


FAILURE_MATRIX: list[FailureEntry] = [
    FailureEntry(1, "PYTHONPATH missing", "sys.path check", "BLOCKER", "fix_pythonpath()", "manual export", "nse-start-now", True),
    FailureEntry(2, "venv missing", "os.path.exists(venv/bin/python)", "BLOCKER", "create venv", "nse-preflight", "nse-morning-autofix --apply"),
    FailureEntry(3, "dependency missing", "import check", "BLOCKER", "pip install", "pip install --user", "nse-morning-autofix --apply"),
    FailureEntry(4, "websocket-client missing", "import websocket", "BLOCKER", "pip install websocket-client", "manual install", "nse-morning-autofix --apply"),
    FailureEntry(5, "wrapper wrong path", "read wrapper content", "WARNING", "fix_wrapper_path()", "manual edit", "nse-morning-autofix --apply"),
    FailureEntry(6, "API not running", "port/pid check", "BLOCKER", "restart via enginectl.sh", "nse-start", "nse-start-now"),
    FailureEntry(7, "API wrong cwd", "proc cwd check", "BLOCKER", "restart from correct cwd", "manual restart", "nse-start-now"),
    FailureEntry(8, "API wrong module", "proc cmdline check", "BLOCKER", "restart with correct module", "manual restart", "nse-start-now"),
    FailureEntry(9, "API stale code", "fingerprint mismatch", "WARNING", "restart stale code", "manual restart", "nse-start-now"),
    FailureEntry(10, "API port occupied", "port check", "BLOCKER", "stop wrong process", "manual port kill", "nse-auto-healer --status"),
    FailureEntry(11, "route missing", "curl health endpoint", "BLOCKER", "restart engine", "manual start", "nse-start-now"),
    FailureEntry(12, "runtime fingerprint stale", "compare fingerprints", "WARNING", "regenerate fingerprint", "manual delete", "nse-morning-autofix --apply"),
    FailureEntry(13, "tmux missing", "which tmux", "BLOCKER", "apt install tmux", "manual install", "nse-morning-autofix --apply"),
    FailureEntry(14, "tmux duplicate session", "tmux list-sessions", "WARNING", "kill duplicate sessions", "manual kill", "nse-morning-autofix --apply"),
    FailureEntry(15, "stale tmux session", "session age check", "WARNING", "kill stale session", "manual kill", "nse-morning-autofix --apply"),
    FailureEntry(16, "stale pid file", "pid file with dead proc", "WARNING", "remove stale pid", "manual delete", "nse-morning-autofix --apply"),
    FailureEntry(17, "stale lock file", "lock file exists", "WARNING", "remove stale lock", "manual delete", "nse-morning-autofix --apply"),
    FailureEntry(18, "paper session stopped", "state status check", "BLOCKER", "start canon session", "nse-paper-start", "nse-start-now"),
    FailureEntry(19, "paper session old code", "code fingerprint", "WARNING", "stop/restart session", "nse-paper-stop && nse-paper-start", "nse-morning-autofix --apply"),
    FailureEntry(20, "paper session with open positions", "positions check", "WARNING", "keep running, don't restart", "monitor positions", "nse-paper-watch --once"),
    FailureEntry(21, "paper session with zero positions stopped", "state+positions", "INFO", "not a blocker", "allow clear", "nse-paper-start"),
    FailureEntry(22, "previous-day daily_state", "date mismatch", "INFO", "archive and reset", "manual", "nse-start-now"),
    FailureEntry(23, "previous-day paper_session_state", "date mismatch", "INFO", "archive and reset", "manual", "nse-start-now"),
    FailureEntry(24, "stale paper_session_cycles", "date check", "INFO", "archive JSONL", "manual", "nse-start-now"),
    FailureEntry(25, "stale decision ledger", "date check", "INFO", "archive ledger", "manual", "nse-start-now"),
    FailureEntry(26, "stale strategy reports", "date check", "INFO", "archive reports", "manual", "nse-start-now"),
    FailureEntry(27, "stale war-room session", "phase=PREOPEN_WAIT", "WARNING", "archive war room state", "manual", "nse-morning-autofix --apply"),
    FailureEntry(28, "stale war-room supervisor", "status=PREOPEN_WAIT", "WARNING", "archive supervisor state", "manual", "nse-morning-autofix --apply"),
    FailureEntry(29, "stale agent bridge", "agent registry blocked", "WARNING", "clear agent bridge state", "manual", "nse-morning-autofix --apply"),
    FailureEntry(30, "stale paper-auto-approval", "STOPPED state", "INFO", "neutralize in manual mode", "manual", "nse-morning-autofix --apply"),
    FailureEntry(31, "stale provider cooldown", "cooldown_active=true", "WARNING", "clear expired cooldown", "manual", "nse-morning-autofix --apply"),
    FailureEntry(32, "stale auth 401", "auth_state has 401", "WARNING", "clear after fresh success", "manual probe", "nse-provider-diagnose --final30 --no-secrets"),
    FailureEntry(33, "fresh token but stale failure", "token hash changed", "WARNING", "clear stale failure", "manual", "nse-morning-autofix --apply"),
    FailureEntry(34, "Dhan token missing", "env var check", "BLOCKER", "prompt for token", "manual input", "nse-start-now"),
    FailureEntry(35, "Dhan client id missing", "env var check", "BLOCKER", "prompt for client id", "manual input", "nse-start-now"),
    FailureEntry(36, "Dhan invalid auth", "LTP probe 401", "BLOCKER", "re-enter credentials", "manual update", "nse-start-now"),
    FailureEntry(37, "Dhan IP block", "LTP probe 403", "BLOCKER", "check IP whitelist", "Dhan console", "nse-provider-diagnose --final30 --no-secrets"),
    FailureEntry(38, "Dhan timeout", "request timeout", "WARNING", "retry with backoff", "wait and retry", "nse-market-open-validation --paper --hydrate-and-validate"),
    FailureEntry(39, "Dhan rate limit", "429 response", "WARNING", "backoff and retry", "wait for cooldown", "nse-market-open-validation --paper --hydrate-and-validate"),
    FailureEntry(40, "Dhan schema changed", "unexpected response", "WARNING", "check response format", "manual inspect", "nse-provider-diagnose --final30 --no-secrets"),
    FailureEntry(41, "Dhan security_id keyed LTP", "key not symbol", "WARNING", "normalize to symbol map", "manual", "nse-provider-diagnose --final30 --no-secrets"),
    FailureEntry(42, "Dhan partial payload", "fewer symbols returned", "WARNING", "retry missing symbols", "partial use", "nse-provider-diagnose --final30 --no-secrets"),
    FailureEntry(43, "Dhan market closed", "market_status=CLOSED", "INFO", "skip provider calls", "N/A", "nse-market-open-validation --paper --hydrate-and-validate"),
    FailureEntry(44, "Dhan premarket", "PRE_MARKET phase", "INFO", "wait for market open", "wait", "nse-market-open-validation --paper --hydrate-and-validate"),
    FailureEntry(45, "symbol master missing", "CSV not found", "BLOCKER", "download scrip master", "manual download", "nse-start-now"),
    FailureEntry(46, "symbol master stale", "CSV age >1 day", "WARNING", "re-download scrip master", "manual", "nse-morning-autofix --apply"),
    FailureEntry(47, "symbol master corrupt", "CSV parse failure", "BLOCKER", "re-download from backup", "manual", "nse-start-now"),
    FailureEntry(48, "CSV/JSON format mismatch", "parse error", "WARNING", "re-download correct format", "manual", "nse-start-now"),
    FailureEntry(49, "missing security ID", "no mapping", "WARNING", "update symbol mapping", "manual", "nse-provider-diagnose --final30"),
    FailureEntry(50, "wrong exchange segment", "segment mismatch", "WARNING", "filter to NSE_EQ", "manual", "nse-market-open-validation --paper --hydrate-and-validate"),
    FailureEntry(51, "symbol delisted/renamed", "no LTP data", "WARNING", "replace symbol in Final30", "manual", "nse-market-open-validation --paper --hydrate-and-validate"),
    FailureEntry(52, "corporate action causing abnormal price", "price deviation", "WARNING", "flag and monitor", "manual review", "nse-paper-watch --once"),
    FailureEntry(53, "Final30 missing", "no file found", "BLOCKER", "rebuild Final30", "running discovery", "nse-market-open-validation --paper --hydrate-and-validate"),
    FailureEntry(54, "Final30 previous-day file", "date mismatch", "INFO", "archive old file", "manual", "nse-start-now"),
    FailureEntry(55, "Final30 corrupt", "parse error", "WARNING", "rebuild from backup", "manual", "nse-morning-autofix --apply"),
    FailureEntry(56, "Final30 not locked", "status!=LOCKED", "BLOCKER", "run discovery", "manual", "nse-market-open-validation --paper --hydrate-and-validate"),
    FailureEntry(57, "Final30 fewer than 30", "count < 30", "BLOCKER", "expand universe", "manual", "nse-market-open-validation --paper --hydrate-and-validate"),
    FailureEntry(58, "Final30 duplicate symbols", "duplicate entries", "WARNING", "deduplicate", "manual", "nse-morning-autofix --apply"),
    FailureEntry(59, "Final30 missing LTP", "no price data", "BLOCKER", "hydrate provider", "manual", "nse-provider-diagnose --final30"),
    FailureEntry(60, "Final30 stale LTP", "data age > threshold", "WARNING", "refresh LTP", "manual", "nse-provider-diagnose --final30 --write-cache"),
    FailureEntry(61, "Final30 missing candles", "no candle data", "BLOCKER", "refresh candles", "manual", "nse-provider-diagnose --final30 --write-cache"),
    FailureEntry(62, "Final30 stale candles", "candle age > threshold", "WARNING", "refresh candles", "manual", "nse-provider-diagnose --final30 --write-cache"),
    FailureEntry(63, "broad universe stale LTP", "stale_ltp_count > 0", "INFO", "non-blocking with Final30 ready", "ignore", "nse-paper-watch --once"),
    FailureEntry(64, "active universe missing", "no active list", "WARNING", "build active universe", "manual", "nse-market-open-validation --paper --hydrate-and-validate"),
    FailureEntry(65, "active universe weak", "low quality score", "INFO", "non-blocking, fallback OK", "continue", "nse-paper-watch --once"),
    FailureEntry(66, "event source missing", "unavailable", "INFO", "non-blocking", "continue", "nse-paper-watch --once"),
    FailureEntry(67, "full scan attempted", "scan_count>30", "BLOCKER", "block full scan", "investigate", "STOP"),
    FailureEntry(68, "cache write permission issue", "write error", "WARNING", "fix permissions", "manual", "nse-morning-autofix --apply"),
    FailureEntry(69, "data dir missing", "dir not found", "BLOCKER", "create data dir", "manual", "nse-morning-autofix --apply"),
    FailureEntry(70, "log dir missing", "dir not found", "WARNING", "create log dir", "manual", "nse-morning-autofix --apply"),
    FailureEntry(71, "disk full", "free < threshold", "BLOCKER", "free disk space", "manual cleanup", "nse-auto-healer --status"),
    FailureEntry(72, "inode full", "inode count", "BLOCKER", "clean temp files", "manual cleanup", "nse-auto-healer --status"),
    FailureEntry(73, "corrupt JSON", "parse error", "WARNING", "rebuild from backup", "manual", "nse-morning-autofix --apply"),
    FailureEntry(74, "corrupt JSON no backup", "no backup", "BLOCKER", "fail closed, escalate", "manual rebuild", "STOP"),
    FailureEntry(75, "file permission denied", "access error", "BLOCKER", "fix permissions", "manual", "nse-morning-autofix --apply"),
    FailureEntry(76, "system date wrong", "date drift", "WARNING", "sync NTP", "manual", "nse-auto-healer --status"),
    FailureEntry(77, "timezone wrong", "not Asia/Kolkata", "WARNING", "set timezone", "manual", "nse-auto-healer --status"),
    FailureEntry(78, "market holiday", "calendar check", "INFO", "skip startup", "wait", "nse-start-now next morning"),
    FailureEntry(79, "special session", "calendar check", "INFO", "adjust schedule", "manual", "nse-market-open-validation --paper --hydrate-and-validate"),
    FailureEntry(80, "post-market", "market_status=CLOSED", "INFO", "reconcile and close", "wait", "nse-start-now next morning"),
    FailureEntry(81, "EOD no-entry window", "time > cutoff", "INFO", "block new entries", "monitor existing", "nse-paper-watch --once"),
    FailureEntry(82, "EOD squareoff not completed", "open positions remain", "WARNING", "force squareoff", "manual", "nse-paper-watch --once"),
    FailureEntry(83, "stale open position", "prev day position", "BLOCKER", "force close or archive", "manual", "nse-paper-watch --once"),
    FailureEntry(84, "positions/orders mismatch", "count mismatch", "WARNING", "reconcile", "manual review", "nse-auto-healer --status"),
    FailureEntry(85, "duplicate open position", "same symbol twice", "WARNING", "merge positions", "manual", "nse-paper-watch --once"),
    FailureEntry(86, "duplicate exit attempt", "close on closed pos", "WARNING", "block duplicate", "manual", "nse-paper-watch --once"),
    FailureEntry(87, "monitor heartbeat stale no positions", "no recent heartbeat", "INFO", "not a blocker", "ignore", "nse-paper-watch --once"),
    FailureEntry(88, "monitor heartbeat stale with open pos", "no recent heartbeat", "BLOCKER", "restart monitor", "manual", "nse-paper-watch --once"),
    FailureEntry(89, "active SL breach", "SL exceeded", "BLOCKER", "block new entries", "monitor positions", "nse-paper-watch --once"),
    FailureEntry(90, "historical SL false blocker", "previous day SL", "INFO", "convert to audit only", "ignore", "nse-paper-watch --once"),
    FailureEntry(91, "trade notional cap", "exceeds limit", "INFO", "no-trade this cycle", "wait", "nse-paper-watch --once"),
    FailureEntry(92, "weak score", "below threshold", "INFO", "no-trade this cycle", "wait", "nse-paper-watch --once"),
    FailureEntry(93, "low volume", "volume < threshold", "INFO", "no-trade this cycle", "wait", "nse-paper-watch --once"),
    FailureEntry(94, "change percent below threshold", "change < req", "INFO", "no-trade this cycle", "wait", "nse-paper-watch --once"),
    FailureEntry(95, "stale signal timestamp", "signal too old", "INFO", "no-trade this cycle", "wait", "nse-paper-watch --once"),
    FailureEntry(96, "no valid setup", "no candidate meeting criteria", "INFO", "ready to trade, no setup", "wait", "nse-paper-watch --once"),
    FailureEntry(97, "strategy registry corrupt", "parse error", "BLOCKER", "rebuild registry", "manual", "nse-auto-healer --status"),
    FailureEntry(98, "learning lockout stale", "lockout expired", "INFO", "auto-clear", "continue", "nse-paper-watch --once"),
    FailureEntry(99, "learning cooldown stale", "cooldown expired", "INFO", "auto-clear", "continue", "nse-paper-watch --once"),
    FailureEntry(100, "wrong trading mode", "not PAPER", "BLOCKER", "override to PAPER", "manual", "nse-start-now"),
    FailureEntry(101, "live flag true", "allow_live_trading=true", "BLOCKER", "set to false", "manual", "STOP"),
    FailureEntry(102, "real broker order path reachable", "path active", "BLOCKER", "disable broker path", "manual", "STOP"),
    FailureEntry(103, "credentials printed", "printed to log", "BLOCKER", "fix logging, rotate secrets", "manual", "STOP"),
    FailureEntry(104, "report generation failed", "report error", "WARNING", "retry report", "manual", "nse-market-open-validation --paper --hydrate-and-validate"),
    FailureEntry(105, "email/report failed", "send error", "INFO", "retry send", "manual", "nse-paper-watch --once"),
    FailureEntry(106, "report dir missing", "dir not found", "WARNING", "create report dir", "manual", "nse-morning-autofix --apply"),
    FailureEntry(107, "autosave failed", "write error", "WARNING", "retry write", "manual", "nse-paper-watch --once"),
    FailureEntry(108, "stale runtime contradiction", "false positive", "INFO", "sanitize and ignore", "auto-fix", "nse-morning-autofix --apply"),
    FailureEntry(109, "true runtime contradiction", "valid conflict", "BLOCKER", "resolve manually", "manual", "nse-auto-healer --status"),
    FailureEntry(110, "validation cache stale", "cache age > threshold", "WARNING", "force refresh", "manual", "nse-market-open-validation --paper --hydrate-and-validate"),
    FailureEntry(111, "validation hydration failed", "provider still not ready", "BLOCKER", "check Dhan connectivity", "manual", "nse-provider-diagnose --final30"),
    FailureEntry(112, "auto-healer report-only issue", "no action taken", "INFO", "monitor", "continue", "nse-paper-watch --once"),
    FailureEntry(113, "auto-healer playbook missing", "no handler", "WARNING", "add playbook", "manual dev", "nse-morning-autofix --apply"),
    FailureEntry(114, "auto-healer post-check failed", "post-check status!=OK", "WARNING", "re-run playbook", "manual", "nse-morning-autofix --apply"),
    FailureEntry(115, "auto-healer loop/frequency unsafe", "too frequent", "WARNING", "adjust interval", "manual config", "nse-morning-autofix --apply"),
    FailureEntry(116, "operator stopped current day", "operator stop flag", "INFO", "respect operator stop", "wait", "nse-paper-watch --once"),
    FailureEntry(117, "operator stopped previous day", "operator stop flag", "INFO", "clear stale stop", "manual", "nse-morning-autofix --apply"),
    FailureEntry(118, "network/DNS outage", "connectivity test", "BLOCKER", "fix network", "manual", "nse-auto-healer --status"),
    FailureEntry(119, "server CPU/memory pressure", "system resources", "WARNING", "investigate process", "manual", "nse-auto-healer --status"),
    FailureEntry(120, "NTP/time drift", "time sync status", "WARNING", "sync NTP", "manual", "nse-auto-healer --status"),
]


def lookup_failure(code: int) -> FailureEntry | None:
    for entry in FAILURE_MATRIX:
        if entry.code == code:
            return entry
    return None


def lookup_by_name(name: str) -> FailureEntry | None:
    for entry in FAILURE_MATRIX:
        if entry.name.lower() == name.lower():
            return entry
    return None


def search_failures(query: str) -> list[FailureEntry]:
    q = query.lower()
    return [e for e in FAILURE_MATRIX if q in e.name.lower() or q in e.detector.lower()]


def matrix_summary() -> dict:
    blockers = [e for e in FAILURE_MATRIX if e.severity == "BLOCKER"]
    warnings = [e for e in FAILURE_MATRIX if e.severity == "WARNING"]
    info = [e for e in FAILURE_MATRIX if e.severity == "INFO"]
    return {
        "total": len(FAILURE_MATRIX),
        "blockers": len(blockers),
        "warnings": len(warnings),
        "info": len(info),
        "test_coverage": sum(1 for e in FAILURE_MATRIX if e.test_coverage),
    }
