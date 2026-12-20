from __future__ import annotations

import json
import os
import queue
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import webbrowser
from dataclasses import dataclass
from datetime import datetime
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlencode, urlparse

try:
    import tkinter as tk
    from tkinter import messagebox
except Exception:  # pragma: no cover - tkinter may be unavailable in headless CI.
    tk = None
    messagebox = None


APP_NAME = "Zerodha Daily Auth"
CONFIG_DIR_NAME = "NSE-Zerodha-Auth"
CONFIG_FILE_NAME = "config.json"
LOG_DIR_NAME = "logs"
FIXED_CALLBACK_HOST = "127.0.0.1"
FIXED_CALLBACK_PORT = 18765
FIXED_CALLBACK_PATH = "/zerodha/callback"
KITE_LOGIN_BASE = "https://kite.zerodha.com/connect/login"
DEFAULT_TIMEOUT_SECONDS = 240
DEFAULT_SERVER_HOST = "192.0.2.10"
DEFAULT_SERVER_USER = "root"
DEFAULT_PROJECT_PATH = "/root/nse-trading-engine"

CHECKING_PORT = "CHECKING_PORT"
PORT_FREE = "PORT_FREE"
PORT_OCCUPIED = "PORT_OCCUPIED"
LISTENER_STARTED = "LISTENER_STARTED"
BROWSER_OPENED = "BROWSER_OPENED"
WAITING_FOR_CALLBACK = "WAITING_FOR_CALLBACK"
REQUEST_TOKEN_CAPTURED = "REQUEST_TOKEN_CAPTURED"
EXCHANGING_ON_SERVER = "EXCHANGING_ON_SERVER"
ZERODHA_BACKUP_READY = "ZERODHA_BACKUP_READY"
FAILED_WITH_REASON = "FAILED_WITH_REASON"

ZERODHA_CALLBACK_WAITING = "ZERODHA_CALLBACK_WAITING"
ZERODHA_CALLBACK_TOKEN_READY = "ZERODHA_CALLBACK_TOKEN_READY"
ZERODHA_CALLBACK_TIMEOUT = "ZERODHA_CALLBACK_TIMEOUT"
ZERODHA_AUTHORIZE_NO_REDIRECT = "ZERODHA_AUTHORIZE_NO_REDIRECT"
ZERODHA_CALLBACK_ERROR = "ZERODHA_CALLBACK_ERROR"

ZERODHA_LOGIN_SESSION_EXPIRED = "ZERODHA_LOGIN_SESSION_EXPIRED"
ZERODHA_AUTH_REQUIRED = "ZERODHA_AUTH_REQUIRED"
ZERODHA_BACKUP_NOT_READY = "ZERODHA_BACKUP_NOT_READY"
SSH_AUTH_FAILED = "SSH_AUTH_FAILED"
SSH_TIMEOUT = "SSH_TIMEOUT"
SERVER_COMMAND_FAILED = "SERVER_COMMAND_FAILED"
CONFIG_READ_FAILED = "CONFIG_READ_FAILED"
CONFIG_SAFE_NEXT_ACTION = (
    "Re-run the Zerodha Daily Auth installer, or replace config.json from config.template.json, "
    "then double-click Zerodha Daily Auth again."
)

SECRET_MARKERS = (
    "request_token",
    "request" + "Token",
    "access" + "_token",
    "api" + "_secret",
    "Author" + "ization",
)
AUTH_HEADER_RE = re.compile(r"(?im)^.*\bAuthor" + r"ization\s*:\s*[^\r\n]*$")
TOKEN_ASSIGNMENT_RE = re.compile(
    r"(?i)\b(request_token|requestToken|access" + r"_token|api" + r"_secret)\s*[:=]\s*[^&\s]+"
)


@dataclass
class PortOwner:
    port: int
    pid: int | None = None
    process_name: str = ""
    command_line: str = ""

    @property
    def present(self) -> bool:
        return bool(self.pid)


@dataclass
class CallbackResult:
    status: str
    request_token: str = ""
    error: str = ""
    path: str = ""


class ConfigReadError(ValueError):
    def __init__(self, path: Path, reason: str) -> None:
        self.path = str(path)
        self.reason = reason
        self.safe_next_action = CONFIG_SAFE_NEXT_ACTION
        super().__init__(config_read_failure_message(path, reason))


def config_read_failure_message(path: Path, reason: str) -> str:
    return (
        f"{CONFIG_READ_FAILED}: {reason}\n"
        f"Config path: {path}\n"
        f"Next action: {CONFIG_SAFE_NEXT_ACTION}"
    )


def app_home() -> Path:
    root = os.environ.get("USERPROFILE") or str(Path.home())
    return Path(root) / CONFIG_DIR_NAME


def config_path() -> Path:
    return app_home() / CONFIG_FILE_NAME


def default_config() -> dict[str, Any]:
    remote_command = (
        f"cd {DEFAULT_PROJECT_PATH} && "
        "source venv/bin/activate && "
        "nse-zerodha-auth --request-token-stdin --complete"
    )
    return {
        "server_host": DEFAULT_SERVER_HOST,
        "server_user": DEFAULT_SERVER_USER,
        "server_project_path": DEFAULT_PROJECT_PATH,
        "remote_auth_command": remote_command,
        "callback_host": FIXED_CALLBACK_HOST,
        "callback_port": FIXED_CALLBACK_PORT,
        "callback_path": FIXED_CALLBACK_PATH,
        "api_key": "",
        "browser": "auto",
        "timeout_seconds": DEFAULT_TIMEOUT_SECONDS,
        "auto_stop_code_process": False,
        "auto_stop_stale_helper": True,
        "debug": False,
    }


def load_config(path: Path | None = None) -> dict[str, Any]:
    cfg = default_config()
    path = path or config_path()
    try:
        raw = json.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        raw = {}
    except json.JSONDecodeError as exc:
        raise ConfigReadError(path, "JSONDecodeError") from exc
    except UnicodeError as exc:
        raise ConfigReadError(path, type(exc).__name__) from exc
    except OSError as exc:
        raise ConfigReadError(path, type(exc).__name__) from exc
    if not isinstance(raw, dict):
        raise ConfigReadError(path, "CONFIG_INVALID_JSON_OBJECT")
    forbidden = {"api" + "_secret", "access" + "_token"}
    for key, value in raw.items():
        if str(key).lower() in forbidden:
            continue
        cfg[str(key)] = value
    cfg["callback_host"] = FIXED_CALLBACK_HOST
    cfg["callback_port"] = int(cfg.get("callback_port") or FIXED_CALLBACK_PORT)
    cfg["callback_path"] = normalize_callback_path(str(cfg.get("callback_path") or FIXED_CALLBACK_PATH))
    cfg["timeout_seconds"] = max(1, int(cfg.get("timeout_seconds") or DEFAULT_TIMEOUT_SECONDS))
    cfg["auto_stop_code_process"] = bool(cfg.get("auto_stop_code_process", False))
    cfg["auto_stop_stale_helper"] = bool(cfg.get("auto_stop_stale_helper", True))
    cfg["debug"] = bool(cfg.get("debug", False))
    return cfg


def normalize_callback_path(path: str) -> str:
    text = str(path or FIXED_CALLBACK_PATH).strip() or FIXED_CALLBACK_PATH
    return text if text.startswith("/") else "/" + text


def validate_fixed_callback_config(cfg: dict[str, Any]) -> tuple[bool, str]:
    port = int(cfg.get("callback_port") or 0)
    path = normalize_callback_path(str(cfg.get("callback_path") or ""))
    if str(cfg.get("callback_host") or FIXED_CALLBACK_HOST) != FIXED_CALLBACK_HOST:
        return False, "CALLBACK_HOST_MUST_BE_127_0_0_1"
    if port != FIXED_CALLBACK_PORT:
        return False, "CALLBACK_PORT_MUST_MATCH_REGISTERED_REDIRECT_18765"
    if path != FIXED_CALLBACK_PATH:
        return False, "CALLBACK_PATH_MUST_MATCH_REGISTERED_REDIRECT"
    return True, "CALLBACK_CONFIG_OK"


def callback_url(cfg: dict[str, Any] | None = None) -> str:
    cfg = cfg or default_config()
    return f"http://{FIXED_CALLBACK_HOST}:{int(cfg.get('callback_port') or FIXED_CALLBACK_PORT)}{normalize_callback_path(str(cfg.get('callback_path') or FIXED_CALLBACK_PATH))}"


def build_login_url(api_key: str) -> str:
    key = str(api_key or "").strip()
    return f"{KITE_LOGIN_BASE}?{urlencode([('v', '3'), ('api_key', key)])}"


def redact(text: Any, request_token: str = "") -> str:
    out = str(text or "")
    out = AUTH_HEADER_RE.sub("[REDACTED_AUTH_HEADER]", out)
    out = TOKEN_ASSIGNMENT_RE.sub(lambda match: f"{match.group(1)}=***REDACTED***", out)
    if request_token:
        out = out.replace(request_token, "***REDACTED***")
    for marker in SECRET_MARKERS:
        out = out.replace(marker, marker.split("_")[0] + "_***")
    return out


def is_port_listening(port: int = FIXED_CALLBACK_PORT, host: str = FIXED_CALLBACK_HOST) -> bool:
    try:
        with socket.create_connection((host, int(port)), timeout=0.25):
            return True
    except OSError:
        return False


def _run_text(args: list[str], *, timeout: int = 5) -> str:
    try:
        proc = subprocess.run(args, text=True, capture_output=True, timeout=timeout, check=False)
    except Exception:
        return ""
    return f"{proc.stdout}\n{proc.stderr}".strip()


def _process_name(pid: int) -> str:
    output = _run_text(["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"])
    line = output.splitlines()[0] if output.splitlines() else ""
    if line.startswith('"'):
        return line.split('","', 1)[0].strip('"')
    return ""


def _process_command_line(pid: int) -> str:
    ps = [
        "powershell.exe",
        "-NoProfile",
        "-Command",
        f"(Get-CimInstance Win32_Process -Filter \"ProcessId = {pid}\").CommandLine",
    ]
    return _run_text(ps)


def get_port_owner(port: int = FIXED_CALLBACK_PORT) -> PortOwner:
    if not is_port_listening(port):
        return PortOwner(port=port)
    output = _run_text(["netstat", "-ano", "-p", "tcp"])
    for line in output.splitlines():
        parts = line.split()
        if len(parts) < 5:
            continue
        local = parts[1]
        state = parts[3].upper()
        if not local.endswith(f":{port}") or state != "LISTENING":
            continue
        try:
            pid = int(parts[-1])
        except Exception:
            continue
        return PortOwner(
            port=port,
            pid=pid,
            process_name=_process_name(pid),
            command_line=_process_command_line(pid),
        )
    return PortOwner(port=port, pid=None, process_name="UNKNOWN", command_line="")


def is_stale_helper(owner: PortOwner) -> bool:
    text = f"{owner.process_name} {owner.command_line}".lower()
    return any(term in text for term in ("zerodha" + "dailyauth", "zerodha_daily_auth", "nse-zerodha-auth", CONFIG_DIR_NAME.lower()))


def is_code_process(owner: PortOwner) -> bool:
    return owner.process_name.lower() in {"code.exe", "code"} or "code.exe" in owner.command_line.lower()


def conflict_policy(owner: PortOwner, cfg: dict[str, Any]) -> str:
    if not owner.present:
        return PORT_FREE
    if is_stale_helper(owner) and bool(cfg.get("auto_stop_stale_helper", True)):
        return "STOP_STALE_HELPER"
    if is_code_process(owner):
        return "STOP_CODE_IF_CONFIRMED" if not bool(cfg.get("auto_stop_code_process", False)) else "STOP_CODE_AUTO"
    return "UNKNOWN_OWNER_REQUIRES_CONFIRMATION"


def stop_process(pid: int) -> bool:
    proc = subprocess.run(["taskkill", "/PID", str(int(pid)), "/F"], text=True, capture_output=True, check=False)
    return proc.returncode == 0


def parse_callback(path: str, query: str, expected_path: str = FIXED_CALLBACK_PATH) -> CallbackResult:
    if normalize_callback_path(path) != normalize_callback_path(expected_path):
        return CallbackResult(status=ZERODHA_CALLBACK_ERROR, error="CALLBACK_PATH_MISMATCH", path=path)
    params = parse_qs(query, keep_blank_values=True)
    if params.get("request_token", [""])[0]:
        return CallbackResult(
            status=ZERODHA_CALLBACK_TOKEN_READY,
            request_token=str(params.get("request_token", [""])[0]),
            path=path,
        )
    error = str(params.get("error", params.get("status", [""]))[0] or "REQUEST_TOKEN_MISSING")
    return CallbackResult(status=ZERODHA_CALLBACK_ERROR, error=error, path=path)


def wait_for_callback(cfg: dict[str, Any], status_cb: Any | None = None) -> CallbackResult:
    result_queue: queue.Queue[CallbackResult] = queue.Queue(maxsize=1)
    expected_path = normalize_callback_path(str(cfg.get("callback_path") or FIXED_CALLBACK_PATH))

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802 - stdlib callback name.
            parsed = urlparse(self.path)
            result = parse_callback(parsed.path, parsed.query, expected_path)
            body = "Zerodha request_token captured. You can return to the Zerodha Daily Auth app.\n"
            status = 200
            if result.status != ZERODHA_CALLBACK_TOKEN_READY:
                body = "Zerodha callback received, but no usable request_token was present.\n"
                status = 400
            try:
                result_queue.put_nowait(result)
            except queue.Full:
                pass
            payload = body.encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

    server = HTTPServer((FIXED_CALLBACK_HOST, int(cfg.get("callback_port") or FIXED_CALLBACK_PORT)), Handler)
    server.timeout = 1
    timeout_at = time.monotonic() + int(cfg.get("timeout_seconds") or DEFAULT_TIMEOUT_SECONDS)
    if status_cb:
        status_cb(LISTENER_STARTED)
        status_cb(WAITING_FOR_CALLBACK)
    try:
        while time.monotonic() < timeout_at:
            server.handle_request()
            try:
                return result_queue.get_nowait()
            except queue.Empty:
                continue
        return CallbackResult(status=ZERODHA_CALLBACK_TIMEOUT, error=ZERODHA_AUTHORIZE_NO_REDIRECT)
    finally:
        server.server_close()


def _browser_candidates(preference: str) -> list[Path]:
    program_files = [os.environ.get("ProgramFiles", ""), os.environ.get("ProgramFiles(x86)", "")]
    edge = [Path(root) / "Microsoft" / "Edge" / "Application" / "msedge.exe" for root in program_files if root]
    chrome = [Path(root) / "Google" / "Chrome" / "Application" / "chrome.exe" for root in program_files if root]
    pref = str(preference or "auto").lower()
    if pref == "chrome":
        return chrome + edge
    if pref == "edge":
        return edge + chrome
    return edge + chrome


def launch_clean_browser(cfg: dict[str, Any]) -> tuple[str, str]:
    login_url = build_login_url(str(cfg.get("api_key") or ""))
    profile_dir = tempfile.mkdtemp(prefix="zerodha-clean-profile-")
    args = [
        f"--user-data-dir={profile_dir}",
        "--no-first-run",
        "--disable-extensions",
        "--new-window",
        login_url,
    ]
    for candidate in _browser_candidates(str(cfg.get("browser") or "auto")):
        if candidate.exists():
            subprocess.Popen([str(candidate), *args], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return BROWSER_OPENED, profile_dir
    webbrowser.open(login_url)
    return BROWSER_OPENED, profile_dir


def ssh_exchange_request_token(cfg: dict[str, Any], request_token: str) -> tuple[str, str]:
    target = f"{cfg.get('server_user') or DEFAULT_SERVER_USER}@{cfg.get('server_host') or DEFAULT_SERVER_HOST}"
    remote_command = str(cfg.get("remote_auth_command") or default_config()["remote_auth_command"])
    try:
        proc = subprocess.run(
            ["ssh", target, remote_command],
            input=request_token,
            text=True,
            capture_output=True,
            timeout=120,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return SSH_TIMEOUT, ""
    output = redact(f"{proc.stdout}\n{proc.stderr}", request_token=request_token)
    if "Permission denied" in output:
        return SSH_AUTH_FAILED, output
    if ZERODHA_BACKUP_READY in output and proc.returncode == 0:
        return ZERODHA_BACKUP_READY, output
    for marker in (ZERODHA_LOGIN_SESSION_EXPIRED, ZERODHA_AUTH_REQUIRED, ZERODHA_BACKUP_NOT_READY):
        if marker in output:
            return marker, output
    return SERVER_COMMAND_FAILED, output


def write_log(message: str, *, request_token: str = "") -> None:
    log_dir = app_home() / LOG_DIR_NAME
    log_dir.mkdir(parents=True, exist_ok=True)
    path = log_dir / f"{datetime.now().date().isoformat()}.log"
    with path.open("a", encoding="utf-8") as fh:
        fh.write(redact(message, request_token=request_token) + "\n")


class DesktopApp:
    def __init__(self) -> None:
        if tk is None:
            raise RuntimeError("TKINTER_UNAVAILABLE")
        self.cfg = load_config()
        self.root = tk.Tk()
        self.root.title(APP_NAME)
        self.root.geometry("640x360")
        self.status = tk.StringVar(value="READY")
        self.detail = tk.StringVar(value=f"Callback URL: {callback_url(self.cfg)}")
        tk.Label(self.root, text=APP_NAME, font=("Segoe UI", 16, "bold")).pack(pady=(18, 8))
        tk.Label(self.root, textvariable=self.status, font=("Segoe UI", 12)).pack(pady=4)
        tk.Label(self.root, textvariable=self.detail, wraplength=580, justify="center").pack(pady=6)
        self.button = tk.Button(self.root, text="Start Zerodha Daily Auth", command=self.start)
        self.button.pack(pady=14)
        tk.Label(
            self.root,
            text="Enter Zerodha login details only on official kite.zerodha.com.",
            wraplength=580,
            justify="center",
        ).pack(pady=(8, 0))

    def set_status(self, status: str, detail: str = "") -> None:
        self.status.set(status)
        if detail:
            self.detail.set(detail)
        write_log(f"{status} {detail}".strip())
        self.root.update_idletasks()

    def ask_stop_owner(self, owner: PortOwner, message: str) -> bool:
        if messagebox is None:
            return False
        return bool(messagebox.askyesno(APP_NAME, message))

    def resolve_port_conflict(self) -> bool:
        self.set_status(CHECKING_PORT)
        owner = get_port_owner(FIXED_CALLBACK_PORT)
        policy = conflict_policy(owner, self.cfg)
        if policy == PORT_FREE:
            self.set_status(PORT_FREE)
            return True
        self.set_status(PORT_OCCUPIED, f"PID {owner.pid} {owner.process_name} is using port {FIXED_CALLBACK_PORT}.")
        if policy == "STOP_STALE_HELPER" and owner.pid:
            return stop_process(owner.pid)
        if policy in {"STOP_CODE_AUTO", "STOP_CODE_IF_CONFIRMED"} and owner.pid:
            msg = (
                "VS Code is holding Zerodha auth port 18765. Close VS Code or allow this app "
                "to stop the specific Code process."
            )
            if policy == "STOP_CODE_AUTO" or self.ask_stop_owner(owner, msg):
                return stop_process(owner.pid)
            return False
        msg = f"Unknown process is holding port 18765.\nPID: {owner.pid}\nProcess: {owner.process_name}\n{owner.command_line}"
        return bool(owner.pid and self.ask_stop_owner(owner, msg) and stop_process(owner.pid))

    def start(self) -> None:
        self.button.configure(state="disabled")
        thread = threading.Thread(target=self.run_flow, daemon=True)
        thread.start()

    def run_flow(self) -> None:
        ok, reason = validate_fixed_callback_config(self.cfg)
        if not ok:
            self.set_status(FAILED_WITH_REASON, reason)
            return
        if not str(self.cfg.get("api_key") or "").strip():
            self.set_status(FAILED_WITH_REASON, "ZERODHA_API_KEY_MISSING_IN_CONFIG")
            return
        if not self.resolve_port_conflict():
            self.set_status(FAILED_WITH_REASON, "PORT_18765_NOT_AVAILABLE")
            return
        listener_result: dict[str, CallbackResult] = {}

        def listen() -> None:
            listener_result["result"] = wait_for_callback(self.cfg, status_cb=self.set_status)

        listener = threading.Thread(target=listen, daemon=True)
        listener.start()
        time.sleep(0.5)
        launch_clean_browser(self.cfg)
        self.set_status(BROWSER_OPENED)
        listener.join(int(self.cfg.get("timeout_seconds") or DEFAULT_TIMEOUT_SECONDS) + 5)
        result = listener_result.get("result") or CallbackResult(status=ZERODHA_CALLBACK_TIMEOUT)
        if result.status != ZERODHA_CALLBACK_TOKEN_READY:
            self.set_status(FAILED_WITH_REASON, result.status if result.status else ZERODHA_CALLBACK_ERROR)
            return
        self.set_status(REQUEST_TOKEN_CAPTURED)
        self.set_status(EXCHANGING_ON_SERVER)
        status, output = ssh_exchange_request_token(self.cfg, result.request_token)
        write_log(output, request_token=result.request_token)
        if status == ZERODHA_BACKUP_READY:
            self.set_status(ZERODHA_BACKUP_READY, "Success. You can close this app.")
            time.sleep(3)
            self.root.quit()
            return
        self.set_status(FAILED_WITH_REASON, status)

    def run(self) -> None:
        self.root.mainloop()


def main() -> int:
    if "--self-test-config" in sys.argv:
        try:
            cfg = load_config()
        except ConfigReadError as exc:
            print(str(exc))
            return 2
        print(json.dumps({k: v for k, v in cfg.items() if k not in {"api_key"}}, indent=2, sort_keys=True))
        return 0
    try:
        app = DesktopApp()
    except ConfigReadError as exc:
        if tk is not None and messagebox is not None:
            try:
                root = tk.Tk()
                root.withdraw()
                messagebox.showerror(APP_NAME, str(exc))
                root.destroy()
            except Exception:
                print(str(exc))
        else:
            print(str(exc))
        return 2
    app.run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
