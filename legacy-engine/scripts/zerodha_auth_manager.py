#!/usr/bin/env python3
from __future__ import annotations

import argparse
import base64
import getpass
import io
import json
import os
import secrets
import shutil
import socket
import sys
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, TextIO
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse
from zoneinfo import ZoneInfo

from app.provider_intelligence import (
    build_provider_intelligence_report,
    provider_intelligence_summary,
    record_zerodha_preflight_recovery,
)
from app.zerodha_instruments import refresh_zerodha_instruments
from scripts.zerodha_guided_auth import (
    EXPECTED_REDIRECT_URL,
    auth_config_ready,
    config_missing_reasons,
    exchange_and_store,
)
from scripts.zerodha_local_callback_listener import (
    DEFAULT_PATH,
    ZERODHA_CALLBACK_TIMEOUT,
    ZERODHA_CALLBACK_TOKEN_READY,
    build_callback_server,
    serve_one_callback,
)
from scripts.zerodha_preflight import (
    ZERODHA_AUTH_EXPIRED,
    ZERODHA_AUTH_REQUIRED,
    ZERODHA_BACKUP_READY,
    ZERODHA_DISABLED,
    build_zerodha_preflight_report,
    format_report,
)
from scripts.zerodha_redirect import parse_final_redirect_url
from scripts.zerodha_token_setup import (
    PROJECT_ROOT,
    _parse_env_assignment,
    kite_login_url,
    load_zerodha_env,
    upsert_env_value,
    zerodha_cli_config_from_env,
)


IST = ZoneInfo("Asia/Kolkata")

DEFAULT_MODE = "auto"
DEFAULT_AUTH_HOST = "127.0.0.1"
DEFAULT_AUTH_PORT = 18765
DEFAULT_AUTH_CALLBACK_PATH = DEFAULT_PATH
DEFAULT_TIMEOUT_SECONDS = 240
DEFAULT_WINDOWS_DESKTOP_APP_DIR = "/tmp/ZerodhaDailyAuthApp"
DEFAULT_WINDOWS_DESKTOP_INSTALLER_PATH = "/tmp/install_zerodha_desktop_auth_app.ps1"
DEFAULT_WINDOWS_INSTALLER_PATH = DEFAULT_WINDOWS_DESKTOP_INSTALLER_PATH
DEFAULT_WINDOWS_HELPER_PATH = "/tmp/zerodha_daily_auth.ps1"
DEFAULT_SERVER_PROJECT_PATH = "/root/nse-trading-engine"

ZERODHA_TOKEN_VALID = "ZERODHA_TOKEN_VALID"
ZERODHA_AUTH_EXPIRED = "ZERODHA_AUTH_EXPIRED"
ZERODHA_CALLBACK_WAITING = "ZERODHA_CALLBACK_WAITING"
ZERODHA_AUTHORIZE_NO_REDIRECT = "ZERODHA_AUTHORIZE_NO_REDIRECT"
ZERODHA_AUTH_PORT_OCCUPIED = "ZERODHA_AUTH_PORT_OCCUPIED"
ZERODHA_PORT_8000_OCCUPIED = ZERODHA_AUTH_PORT_OCCUPIED
ZERODHA_WINDOWS_HELPER_REQUIRED = "ZERODHA_WINDOWS_HELPER_REQUIRED"
ZERODHA_REQUEST_TOKEN_EXCHANGED = "ZERODHA_REQUEST_TOKEN_EXCHANGED"
ZERODHA_BACKUP_NOT_READY = "ZERODHA_BACKUP_NOT_READY"
ZERODHA_DESKTOP_APP_BLOCKER = "RUN_ZERODHA_DAILY_AUTH_DESKTOP_APP"
ZERODHA_DESKTOP_APP_ACTION = f'{ZERODHA_DESKTOP_APP_BLOCKER}: Double-click "Zerodha Daily Auth"'
ZERODHA_AUTH_REQUIRED_ACTION = ZERODHA_DESKTOP_APP_ACTION
RUN_NSE_ZERODHA_AUTH = "RUN_NSE_ZERODHA_AUTH"

CAPTURE_MODES = {"auto", "windows-helper", "clean-browser", "manual", "server-local", "remote-public"}
AUTH_RUNTIME_ENV_KEYS = frozenset(
    {
        "ZERODHA_AUTH_CALLBACK_MODE",
        "ZERODHA_PUBLIC_REDIRECT_URL",
        "ZERODHA_AUTH_LISTEN_HOST",
        "ZERODHA_AUTH_LISTEN_PORT",
        "ZERODHA_AUTH_CALLBACK_PATH",
        "ZERODHA_AUTH_TIMEOUT_SECONDS",
        "ZERODHA_REQUIRE_BACKUP_READY",
        "ZERODHA_AUTH_USE_REDIRECT_PARAMS",
        "NSE_REMOTE_SSH_TARGET",
    }
)


@dataclass(frozen=True)
class AuthRuntimeOptions:
    callback_mode: str = DEFAULT_MODE
    public_redirect_url: str = ""
    listen_host: str = DEFAULT_AUTH_HOST
    listen_port: int = DEFAULT_AUTH_PORT
    callback_path: str = DEFAULT_AUTH_CALLBACK_PATH
    timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS
    require_backup_ready: bool = False
    remote_ssh_target: str = ""
    use_redirect_params: bool = False


@dataclass(frozen=True)
class AuthEnvironment:
    ssh_connection: bool = False
    ssh_tty: bool = False
    vscode_remote: bool = False
    vscode_port_forwarding_likely: bool = False
    remote_context: bool = False
    browser_same_machine_likely: bool = True
    reason: str = "LOCAL_CONTEXT"


@dataclass(frozen=True)
class PortStatus:
    host: str
    port: int
    occupied: bool
    status: str
    detail: str = ""


def normalize_callback_path(value: str | None) -> str:
    path = str(value or DEFAULT_AUTH_CALLBACK_PATH).strip() or DEFAULT_AUTH_CALLBACK_PATH
    if not path.startswith("/"):
        path = "/" + path
    return path


def recommended_redirect_url(*, port: int = DEFAULT_AUTH_PORT, path: str = DEFAULT_AUTH_CALLBACK_PATH) -> str:
    return f"http://127.0.0.1:{int(port)}{normalize_callback_path(path)}"


def _bool_env(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "y", "on"}


def _int_env(name: str, default: int) -> int:
    try:
        return int(str(os.getenv(name, default)).strip())
    except Exception:
        return default


def _cfg_value(cfg: Any, name: str) -> str:
    return str(getattr(cfg, name, "") or "").strip()


def runtime_options_from_env() -> AuthRuntimeOptions:
    mode = os.getenv("ZERODHA_AUTH_CALLBACK_MODE", DEFAULT_MODE).strip().lower().replace("_", "-")
    if mode not in CAPTURE_MODES:
        mode = DEFAULT_MODE
    return AuthRuntimeOptions(
        callback_mode=mode,
        public_redirect_url=os.getenv("ZERODHA_PUBLIC_REDIRECT_URL", "").strip(),
        listen_host=os.getenv("ZERODHA_AUTH_LISTEN_HOST", DEFAULT_AUTH_HOST).strip() or DEFAULT_AUTH_HOST,
        listen_port=_int_env("ZERODHA_AUTH_LISTEN_PORT", DEFAULT_AUTH_PORT),
        callback_path=normalize_callback_path(os.getenv("ZERODHA_AUTH_CALLBACK_PATH", DEFAULT_AUTH_CALLBACK_PATH)),
        timeout_seconds=max(1, _int_env("ZERODHA_AUTH_TIMEOUT_SECONDS", DEFAULT_TIMEOUT_SECONDS)),
        require_backup_ready=_bool_env("ZERODHA_REQUIRE_BACKUP_READY", False),
        remote_ssh_target=os.getenv("NSE_REMOTE_SSH_TARGET", "").strip(),
        use_redirect_params=_bool_env("ZERODHA_AUTH_USE_REDIRECT_PARAMS", True),
    )


def load_cfg(env_file: Path | str | None) -> Any:
    path = Path(env_file) if env_file else None
    load_zerodha_env(path, override=False)
    load_auth_runtime_env(path, override=False)
    return zerodha_cli_config_from_env()


def load_auth_runtime_env(env_file: Path | str | None = None, *, override: bool = False) -> dict[str, str]:
    path = Path(env_file) if env_file else PROJECT_ROOT / ".env"
    loaded: dict[str, str] = {}
    try:
        lines = path.read_text().splitlines()
    except (FileNotFoundError, OSError):
        return loaded
    for line in lines:
        parsed = _parse_env_assignment(line)
        if not parsed:
            continue
        key, value = parsed
        if key not in AUTH_RUNTIME_ENV_KEYS:
            continue
        loaded[key] = value
        if override or key not in os.environ:
            os.environ[key] = value
    return loaded


def check_port(host: str = DEFAULT_AUTH_HOST, port: int = DEFAULT_AUTH_PORT, *, timeout: float = 0.25) -> PortStatus:
    try:
        with socket.create_connection((host, int(port)), timeout=timeout):
            return PortStatus(host=host, port=int(port), occupied=True, status=ZERODHA_AUTH_PORT_OCCUPIED)
    except OSError as exc:
        return PortStatus(host=host, port=int(port), occupied=False, status="PORT_AVAILABLE", detail=type(exc).__name__)


def detect_auth_environment(env: dict[str, str] | None = None) -> AuthEnvironment:
    env = env if env is not None else dict(os.environ)
    ssh_connection = bool(str(env.get("SSH_CONNECTION") or "").strip())
    ssh_tty = bool(str(env.get("SSH_TTY") or "").strip())
    vscode_keys = [
        "VSCODE_IPC_HOOK_CLI",
        "VSCODE_GIT_ASKPASS_NODE",
        "VSCODE_INJECTION",
        "VSCODE_CWD",
        "VSCODE_PROXY_URI",
        "TERM_PROGRAM",
        "REMOTE_CONTAINERS",
        "CODESPACES",
    ]
    vscode_remote = any(str(env.get(key) or "").strip() for key in vscode_keys)
    if str(env.get("TERM_PROGRAM") or "").lower() == "vscode":
        vscode_remote = True
    port_forwarding_likely = bool(vscode_remote and (ssh_connection or ssh_tty or env.get("VSCODE_PROXY_URI")))
    remote_context = bool(ssh_connection or ssh_tty or port_forwarding_likely or env.get("CODESPACES") or env.get("GITPOD_WORKSPACE_ID"))
    browser_same_machine = not remote_context
    if port_forwarding_likely:
        reason = "VSCODE_SSH_PORT_FORWARDING_DETECTED"
    elif ssh_connection or ssh_tty:
        reason = "SSH_REMOTE_BROWSER_NOT_LOCAL"
    elif remote_context:
        reason = "REMOTE_CONTEXT_BROWSER_NOT_LOCAL"
    else:
        reason = "LOCAL_CONTEXT"
    return AuthEnvironment(
        ssh_connection=ssh_connection,
        ssh_tty=ssh_tty,
        vscode_remote=vscode_remote,
        vscode_port_forwarding_likely=port_forwarding_likely,
        remote_context=remote_context,
        browser_same_machine_likely=browser_same_machine,
        reason=reason,
    )


def _status_from_preflight(preflight_status: str, token_present: bool) -> str:
    if preflight_status == ZERODHA_BACKUP_READY:
        return ZERODHA_TOKEN_VALID
    if preflight_status == ZERODHA_DISABLED:
        return ZERODHA_DISABLED
    if preflight_status == ZERODHA_AUTH_EXPIRED:
        return ZERODHA_AUTH_EXPIRED
    if not token_present or preflight_status == ZERODHA_AUTH_REQUIRED:
        return ZERODHA_AUTH_REQUIRED
    return ZERODHA_BACKUP_NOT_READY


def build_auth_status(
    cfg: Any,
    *,
    preflight_fn: Callable[..., dict[str, Any]] | None = None,
    record_observation: bool = False,
) -> dict[str, Any]:
    preflight_fn = preflight_fn or build_zerodha_preflight_report
    token_present = bool(_cfg_value(cfg, "zerodha_access_token"))
    report = preflight_fn(cfg)
    if record_observation:
        record_zerodha_preflight_recovery(report)
    preflight_status = str(report.get("status") or ZERODHA_BACKUP_NOT_READY)
    token_status = _status_from_preflight(preflight_status, token_present)
    next_action = "NONE" if preflight_status == ZERODHA_BACKUP_READY else ZERODHA_AUTH_REQUIRED_ACTION
    if preflight_status == ZERODHA_DISABLED:
        next_action = "ENABLE_ZERODHA_IF_REQUIRED"
    if not auth_config_ready(cfg):
        next_action = "CONFIGURE_ZERODHA_ENV"
    return {
        "status": token_status,
        "token_present": token_present,
        "token_profile_status": report.get("token_profile_status") or report.get("profile_check_status") or "-",
        "token_valid": preflight_status == ZERODHA_BACKUP_READY,
        "expires_policy": "DAILY_6AM",
        "preflight_status": preflight_status,
        "preflight_report": report,
        "next_action": next_action,
        "missing_config": config_missing_reasons(cfg),
        "api_secret_printed": False,
        "access_token_printed": False,
    }


def print_status_report(status: dict[str, Any], *, output: TextIO = sys.stdout) -> None:
    print(status.get("status") or ZERODHA_BACKUP_NOT_READY, file=output)
    print(f"token_present: {str(bool(status.get('token_present'))).lower()}", file=output)
    print(f"token_profile_status: {status.get('token_profile_status') or '-'}", file=output)
    print(f"token_valid: {str(bool(status.get('token_valid'))).lower()}", file=output)
    print(f"expires_policy: {status.get('expires_policy') or 'DAILY_6AM'}", file=output)
    print(f"preflight_status: {status.get('preflight_status') or '-'}", file=output)
    if status.get("missing_config"):
        print(f"missing_config: {','.join(status.get('missing_config') or [])}", file=output)
    print(f"next_action: {status.get('next_action') or ZERODHA_AUTH_REQUIRED_ACTION}", file=output)
    print("api_secret_printed=false", file=output)
    print("access_token_printed=false", file=output)


def _callback_url(options: AuthRuntimeOptions, path: str | None = None) -> str:
    return f"http://{options.listen_host}:{options.listen_port}{normalize_callback_path(path or options.callback_path)}"


def _is_localhost_url(url: str) -> bool:
    host = urlparse(url or "").hostname
    return host in {"127.0.0.1", "localhost"}


def build_login_url(
    api_key: str,
    *,
    use_redirect_params: bool = False,
    state: str | None = None,
) -> str:
    if use_redirect_params and state:
        return kite_login_url(api_key, redirect_params={"state": state})
    return kite_login_url(api_key)


def login_url_type(*, use_redirect_params: bool = False) -> str:
    return "with_redirect_params" if use_redirect_params else "minimal"


def select_capture_mode(
    cfg: Any,
    options: AuthRuntimeOptions,
    requested_mode: str = DEFAULT_MODE,
    *,
    environment: AuthEnvironment | None = None,
) -> str:
    mode = (requested_mode or DEFAULT_MODE).strip().lower().replace("_", "-")
    if mode not in CAPTURE_MODES:
        mode = DEFAULT_MODE
    if mode != "auto":
        return mode
    configured = options.callback_mode
    if configured != "auto":
        if configured == "remote-public" and not options.public_redirect_url:
            return "manual"
        return configured
    redirect_url = _cfg_value(cfg, "zerodha_redirect_url")
    if options.public_redirect_url and not _is_localhost_url(options.public_redirect_url):
        return "remote-public"
    environment = environment or detect_auth_environment()
    if environment.remote_context and redirect_url and _is_localhost_url(redirect_url):
        # The listener and token exchange stay in this one server-side CLI.
        # The operator forwards loopback port 18765 through VS Code or SSH.
        return "server-local"
    if redirect_url and _is_localhost_url(redirect_url):
        # A busy callback port is a blocker to report, not a reason to switch
        # silently to the legacy second-handoff workflow.
        return "server-local"
    return "manual"


def capture_mode_reason(mode: str, environment: AuthEnvironment, *, explicit: bool = False) -> str:
    if explicit:
        return "EXPLICIT_OPERATOR_MODE"
    if mode == "clean-browser":
        return environment.reason
    if mode == "server-local":
        return "LOCAL_BROWSER_AND_SERVER_CONTEXT"
    if mode == "remote-public":
        return "EXPLICIT_PUBLIC_REDIRECT_URL_CONFIGURED"
    if mode == "manual":
        return "NO_SAFE_CALLBACK_MODE_AVAILABLE"
    return "AUTO_MODE_SELECTION"


def stuck_authorize_rescue_lines(*, options: AuthRuntimeOptions, expected_redirect_url: str = EXPECTED_REDIRECT_URL) -> list[str]:
    return [
        "rescue_checklist:",
        f"- did_browser_reach_redirect_url: expected {expected_redirect_url}",
        f"- port_check: confirm {options.listen_host}:{options.listen_port} is free or held by the intended listener",
        "- zerodha_console_redirect_url: must exactly match the registered redirect URL",
        "- vscode_forwarding: avoid port 8000; use the dedicated Zerodha auth port 18765",
        "- clean_browser: retry with Windows helper clean-browser mode",
        "- browser_fallback: retry Edge, Chrome, Firefox, or an incognito/temporary profile",
        "- windows_helper: run helper on the same Windows machine as the browser when redirect URL is localhost",
        "- next_command: nse-zerodha-auth --paste-redirect",
        f"- no_request_token_after_clean_browser: classify as {ZERODHA_AUTHORIZE_NO_REDIRECT} and contact Zerodha support",
    ]


def print_stuck_authorize_rescue(*, options: AuthRuntimeOptions, output: TextIO = sys.stdout) -> None:
    for line in stuck_authorize_rescue_lines(options=options):
        print(line, file=output)


def build_windows_helper_script(
    *,
    login_url: str,
    server_command: str,
    options: AuthRuntimeOptions,
    clean_browser: bool = True,
    server_host: str = "<SERVER>",
    server_user: str = "root",
    project_path: str = DEFAULT_SERVER_PROJECT_PATH,
) -> str:
    callback_path = normalize_callback_path(options.callback_path)
    remote_auth_command = f"cd {project_path} && source venv/bin/activate && {server_command} --request-token-stdin --complete"
    config = {
        "server_host": server_host or "<SERVER>",
        "server_user": server_user or "root",
        "server_project_path": project_path,
        "remote_auth_command": remote_auth_command,
        "callback_port": int(options.listen_port),
        "callback_path": callback_path,
        "login_url": login_url,
        "browser": "auto",
        "temp_profile": bool(clean_browser),
    }
    embedded_config = json.dumps(config, indent=2, sort_keys=True)
    return f"""param(
    [int]$TimeoutSeconds = {options.timeout_seconds},
    [string]$ConfigPath = "$env:USERPROFILE\\NSE-Zerodha-Auth\\config.json"
)

$ErrorActionPreference = "Stop"

$EmbeddedConfigJson = @'
{embedded_config}
'@

if (Test-Path $ConfigPath) {{
    $Config = Get-Content -Raw -Path $ConfigPath | ConvertFrom-Json
}} else {{
    $Config = $EmbeddedConfigJson | ConvertFrom-Json
}}

function Confirm-Action {{
    param([string]$Message)
    $choices = @(
        [System.Management.Automation.Host.ChoiceDescription]::new("&No", "Leave the process alone."),
        [System.Management.Automation.Host.ChoiceDescription]::new("&Yes", "Stop the listed process.")
    )
    return $Host.UI.PromptForChoice("Zerodha auth helper", $Message, $choices, 0) -eq 1
}}

function Get-PortOwner {{
    param([int]$Port)
    $connection = Get-NetTCPConnection -LocalPort $Port -ErrorAction SilentlyContinue | Select-Object -First 1
    if (-not $connection) {{ return $null }}
    $process = Get-Process -Id $connection.OwningProcess -ErrorAction SilentlyContinue
    $commandLine = ""
    try {{
        $cim = Get-CimInstance Win32_Process -Filter "ProcessId = $($connection.OwningProcess)" -ErrorAction SilentlyContinue
        $commandLine = [string]$cim.CommandLine
    }} catch {{
        $commandLine = ""
    }}
    [pscustomobject]@{{
        Pid = $connection.OwningProcess
        ProcessName = if ($process) {{ $process.ProcessName }} else {{ "" }}
        CommandLine = $commandLine
        SafeToStop = ($commandLine -match "NSE-Zerodha-Auth|zerodha_daily_auth")
    }}
}}

function Resolve-Browser {{
    param([string]$Preference)
    $edge = @(
        "$env:ProgramFiles\\Microsoft\\Edge\\Application\\msedge.exe",
        "$env:ProgramFiles(x86)\\Microsoft\\Edge\\Application\\msedge.exe"
    )
    $chrome = @(
        "$env:ProgramFiles\\Google\\Chrome\\Application\\chrome.exe",
        "$env:ProgramFiles(x86)\\Google\\Chrome\\Application\\chrome.exe"
    )
    $candidates = if ($Preference -eq "chrome") {{ $chrome + $edge }} elseif ($Preference -eq "edge") {{ $edge + $chrome }} else {{ $edge + $chrome }}
    return $candidates | Where-Object {{ Test-Path $_ }} | Select-Object -First 1
}}

function Send-BrowserResponse {{
    param($Response, [int]$StatusCode, [string]$Body)
    $bytes = [System.Text.Encoding]::UTF8.GetBytes($Body)
    $Response.StatusCode = $StatusCode
    $Response.ContentType = "text/plain; charset=utf-8"
    $Response.ContentLength64 = $bytes.Length
    $Response.OutputStream.Write($bytes, 0, $bytes.Length)
    $Response.OutputStream.Close()
}}

$HostName = "127.0.0.1"
$Port = [int]$Config.callback_port
$ExpectedPath = [string]$Config.callback_path
$LoginUrl = [string]$Config.login_url
$profileDir = $null

if ([string]::IsNullOrWhiteSpace($ExpectedPath) -or -not $ExpectedPath.StartsWith("/")) {{
    Write-Host "status: ZERODHA_CALLBACK_CONFIG_INVALID"
    Write-Host "field: callback_path"
    exit 2
}}
if ($LoginUrl -notmatch "^https://kite\\.zerodha\\.com/connect/login\\?") {{
    Write-Host "status: ZERODHA_CALLBACK_CONFIG_INVALID"
    Write-Host "field: login_url"
    exit 2
}}

Write-Host "ZERODHA_WINDOWS_CALLBACK_LISTENER"
Write-Host "must_run_on_same_machine_as_browser=true"
Write-Host "listen_url: http://$HostName`:$Port$ExpectedPath"
Write-Host "official_login_url_only=true"
Write-Host "credential_boundary: Enter Zerodha login details and one-time code only on official kite.zerodha.com."
Write-Host "ssh_stdin_exchange=true"

$owner = Get-PortOwner -Port $Port
if ($owner) {{
    Write-Host "status: {ZERODHA_AUTH_PORT_OCCUPIED}"
    Write-Host "port_owner_pid: $($owner.Pid)"
    Write-Host "port_owner_process: $($owner.ProcessName)"
    Write-Host "port_owner_command: $($owner.CommandLine)"
    if ($owner.SafeToStop -and (Confirm-Action "Stop existing Zerodha helper pid $($owner.Pid) so port $Port can be used?")) {{
        Stop-Process -Id $owner.Pid -Force
        Start-Sleep -Seconds 1
    }} else {{
        Write-Host "next_action: free port $Port or rerun after the old helper exits"
        exit 2
    }}
}}

$prefixes = @("http://$HostName`:$Port$ExpectedPath/")
if ($ExpectedPath -ne "/") {{
    $prefixes += "http://$HostName`:$Port/"
}}
$listener = [System.Net.HttpListener]::new()
foreach ($prefix in $prefixes) {{
    $listener.Prefixes.Add($prefix)
}}

try {{
    $listener.Start()
}} catch {{
    Write-Host "status: ZERODHA_CALLBACK_BIND_FAILED"
    Write-Host "error_type: $($_.Exception.GetType().Name)"
    Write-Host "next_action: close any process already using http://$HostName`:$Port/ and retry"
    exit 2
}}

try {{
    if ([System.Convert]::ToBoolean($Config.temp_profile)) {{
        $profileDir = Join-Path ([System.IO.Path]::GetTempPath()) ("zerodha-clean-profile-" + [guid]::NewGuid().ToString("N"))
        $browserArgs = @("--user-data-dir=$profileDir", "--no-first-run", "--disable-extensions", "--new-window", $LoginUrl)
        $browser = Resolve-Browser -Preference ([string]$Config.browser)
        if ($browser) {{
            Start-Process -FilePath $browser -ArgumentList $browserArgs
            Write-Host "clean_browser_profile: $profileDir"
        }} else {{
            Start-Process $LoginUrl
            Write-Host "clean_browser_profile: unavailable_browser_not_found"
        }}
    }} else {{
        Start-Process $LoginUrl
        Write-Host "clean_browser_profile: disabled"
    }}
    Write-Host "status: {ZERODHA_CALLBACK_WAITING}"
    Write-Host "login_url: $LoginUrl"
    $async = $listener.BeginGetContext($null, $null)
    if (-not $async.AsyncWaitHandle.WaitOne([TimeSpan]::FromSeconds([Math]::Max(1, $TimeoutSeconds)))) {{
        Write-Host "status: {ZERODHA_CALLBACK_TIMEOUT}"
        Write-Host "diagnosis: {ZERODHA_AUTHORIZE_NO_REDIRECT}"
        Write-Host "request_token_present=false"
        Write-Host "next_action: retry clean browser or manual request_token fallback"
        exit 2
    }}

    $context = $listener.EndGetContext($async)
    $request = $context.Request
    $response = $context.Response
    $requestToken = [string]$request.QueryString["request_token"]
    $pathOk = ($request.Url.AbsolutePath -eq $ExpectedPath)

    if ($pathOk -and -not [string]::IsNullOrWhiteSpace($requestToken)) {{
        $body = "Zerodha request token captured. Return to PowerShell for final status.`n"
        $statusCode = 200
        Write-Host "status: {ZERODHA_CALLBACK_TOKEN_READY}"
        Write-Host "request_token_present=true"
        # Never display a request_token, including in debug mode.
        Send-BrowserResponse -Response $response -StatusCode $statusCode -Body $body
        $serverHost = [string]$Config.server_host
        $serverUser = [string]$Config.server_user
        $remoteCommand = [string]$Config.remote_auth_command
        if ([string]::IsNullOrWhiteSpace($serverHost) -or $serverHost -eq "<SERVER>") {{
            Write-Host "status: ZERODHA_SSH_CONFIG_REQUIRED"
            Write-Host "next_action: edit $ConfigPath and set server_host"
            exit 2
        }}
        $sshTarget = "$serverUser@$serverHost"
        Write-Host "server_exchange: ssh_stdin"
        Write-Host "ssh_target: $sshTarget"
        $serverOutput = $requestToken | ssh $sshTarget $remoteCommand 2>&1
        $sshExit = $LASTEXITCODE
        $serverText = ($serverOutput | Out-String)
        if (-not [string]::IsNullOrWhiteSpace($serverText)) {{
            Write-Host $serverText.TrimEnd()
        }}
        if ($sshExit -eq 0 -and $serverText -match "ZERODHA_BACKUP_READY") {{
            Write-Host "SUCCESS: ZERODHA_BACKUP_READY"
            exit 0
        }}
        Write-Host "FAIL: ZERODHA_BACKUP_NOT_READY"
        exit 2
    }} else {{
        $body = "Zerodha callback received, but request_token was missing. Return to PowerShell.`n"
        $statusCode = 400
        Write-Host "status: ZERODHA_CALLBACK_REQUEST_TOKEN_MISSING"
        Write-Host "diagnosis: {ZERODHA_AUTHORIZE_NO_REDIRECT}"
        Write-Host "path_ok=$($pathOk.ToString().ToLowerInvariant())"
        Write-Host "request_token_present=false"
    }}

    $bytes = [System.Text.Encoding]::UTF8.GetBytes($body)
    $response.StatusCode = $statusCode
    $response.ContentType = "text/plain; charset=utf-8"
    $response.ContentLength64 = $bytes.Length
    $response.OutputStream.Write($bytes, 0, $bytes.Length)
    $response.OutputStream.Close()
    if ($statusCode -eq 200) {{ exit 0 }}
    exit 2
}} finally {{
    if ($listener.IsListening) {{ $listener.Stop() }}
    $listener.Close()
    if ($profileDir -and (Test-Path $profileDir)) {{
        try {{ Remove-Item -Recurse -Force $profileDir -ErrorAction SilentlyContinue }} catch {{ }}
    }}
}}
"""


def emit_windows_helper(
    *,
    cfg: Any,
    options: AuthRuntimeOptions,
    destination: str | None,
    clean_browser: bool = True,
    server_host: str = "<SERVER>",
    server_user: str = "root",
    project_path: str = DEFAULT_SERVER_PROJECT_PATH,
    output: TextIO = sys.stdout,
) -> int:
    api_key = _cfg_value(cfg, "zerodha_api_key")
    if not api_key:
        print(ZERODHA_AUTH_REQUIRED, file=output)
        print("api_key_present=false", file=output)
        print("next_action: configure ZERODHA_API_KEY", file=output)
        print("api_secret_printed=false", file=output)
        print("access_token_printed=false", file=output)
        return 2
    login_url = build_login_url(api_key, use_redirect_params=options.use_redirect_params)
    script = build_windows_helper_script(
        login_url=login_url,
        server_command="nse-zerodha-auth",
        options=options,
        clean_browser=clean_browser,
        server_host=server_host,
        server_user=server_user,
        project_path=project_path,
    )
    if destination and destination != "-":
        path = Path(destination)
        path.write_text(script)
        try:
            path.chmod(0o600)
        except Exception:
            pass
        print("ZERODHA_WINDOWS_HELPER_WRITTEN=true", file=output)
        print(f"helper_path: {path}", file=output)
        print(f"selected_mode: {'clean-browser' if clean_browser else 'windows-helper'}", file=output)
        print(f"login_url_type: {login_url_type(use_redirect_params=options.use_redirect_params)}", file=output)
        print('windows_next_step: use desktop app installer; fallback helper is PowerShell-only backup', file=output)
        print("legacy_windows_helper_available=true", file=output)
        print("api_secret_printed=false", file=output)
        print("access_token_printed=false", file=output)
        return 0
    print(script, file=output)
    return 0


def infer_server_host(env: dict[str, str] | None = None) -> str:
    env = env if env is not None else dict(os.environ)
    explicit = str(env.get("NSE_ZERODHA_AUTH_SERVER_HOST") or env.get("NSE_REMOTE_HOST") or "").strip()
    if explicit:
        return explicit
    parts = str(env.get("SSH_CONNECTION") or "").split()
    if len(parts) >= 3 and parts[2]:
        return parts[2]
    return "<SERVER>"


def windows_desktop_app_source_dir() -> Path:
    return PROJECT_ROOT / "windows" / "zerodha_daily_auth_app"


def build_windows_desktop_config(
    *,
    cfg: Any,
    options: AuthRuntimeOptions,
    server_host: str,
    server_user: str,
    project_path: str = DEFAULT_SERVER_PROJECT_PATH,
) -> dict[str, Any]:
    callback_path = normalize_callback_path(options.callback_path)
    remote_auth_command = f"cd {project_path} && source venv/bin/activate && nse-zerodha-auth --request-token-stdin --complete"
    return {
        "server_host": server_host or "<SERVER>",
        "server_user": server_user or "root",
        "server_project_path": project_path,
        "remote_auth_command": remote_auth_command,
        "callback_host": "127.0.0.1",
        "callback_port": int(options.listen_port),
        "callback_path": callback_path,
        "api_key": _cfg_value(cfg, "zerodha_api_key"),
        "browser": "auto",
        "timeout_seconds": int(options.timeout_seconds),
        "auto_stop_code_process": False,
        "auto_stop_stale_helper": True,
        "debug": False,
    }


def _read_windows_app_asset(name: str) -> str:
    path = windows_desktop_app_source_dir() / name
    return path.read_text(encoding="utf-8")


def emit_windows_desktop_app_bundle(
    *,
    cfg: Any,
    options: AuthRuntimeOptions,
    destination: str,
    server_host: str,
    server_user: str,
    project_path: str = DEFAULT_SERVER_PROJECT_PATH,
    output: TextIO = sys.stdout,
) -> int:
    dest = Path(destination)
    dest.mkdir(parents=True, exist_ok=True)
    source_dir = windows_desktop_app_source_dir()
    for name in [
        "zerodha_daily_auth_app.py",
        "config.template.json",
        "README.md",
        "build_windows_app.ps1",
        "install_windows_app.ps1",
        "ZerodhaDailyAuth.spec",
        "zerodha_daily_auth_fallback.ps1",
    ]:
        shutil.copy2(source_dir / name, dest / name)
    config = build_windows_desktop_config(
        cfg=cfg,
        options=options,
        server_host=server_host,
        server_user=server_user,
        project_path=project_path,
    )
    (dest / "config.json").write_text(json.dumps(config, indent=2, sort_keys=True), encoding="utf-8")
    print("ZERODHA_WINDOWS_DESKTOP_APP_WRITTEN=true", file=output)
    print(f"app_dir: {dest}", file=output)
    print(f"callback_url: {recommended_redirect_url(port=options.listen_port, path=options.callback_path)}", file=output)
    print("build_on_windows: powershell -ExecutionPolicy Bypass -File .\\build_windows_app.ps1", file=output)
    print("secret_output=false", file=output)
    print("token_output=false", file=output)
    return 0


def build_windows_installer_script(
    *,
    cfg: Any,
    options: AuthRuntimeOptions,
    server_host: str,
    server_user: str,
    project_path: str = DEFAULT_SERVER_PROJECT_PATH,
) -> str:
    api_key = _cfg_value(cfg, "zerodha_api_key")
    login_url = build_login_url(api_key, use_redirect_params=False) if api_key else "https://kite.zerodha.com/connect/login?v=3&api_key=<ZERODHA_API_KEY>"
    fallback_source = build_windows_helper_script(
        login_url=login_url,
        server_command="nse-zerodha-auth",
        options=options,
        clean_browser=True,
        server_host=server_host,
        server_user=server_user,
        project_path=project_path,
    )
    app_source = _read_windows_app_asset("zerodha_daily_auth_app.py")
    app_b64 = base64.b64encode(app_source.encode("utf-8")).decode("ascii")
    fallback_b64 = base64.b64encode(fallback_source.encode("utf-8")).decode("ascii")
    config = build_windows_desktop_config(
        cfg=cfg,
        options=options,
        server_host=server_host,
        server_user=server_user,
        project_path=project_path,
    )
    embedded_config = json.dumps(config, indent=2, sort_keys=True)
    callback_path = normalize_callback_path(options.callback_path)
    return f"""param(
    [string]$ServerHost = "{server_host}",
    [string]$ServerUser = "{server_user}",
    [string]$ProjectPath = "{project_path}",
    [int]$Port = {int(options.listen_port)},
    [string]$ApiKey = "{api_key or '<ZERODHA_API_KEY>'}"
)

$ErrorActionPreference = "Stop"

if ($Port -ne 18765) {{
    throw "Port must remain 18765 unless the Zerodha Developer Console redirect URL and server config are also changed."
}}

$InstallDir = Join-Path $env:USERPROFILE "NSE-Zerodha-Auth"
$ConfigPath = Join-Path $InstallDir "config.json"
$AppPath = Join-Path $InstallDir "zerodha_daily_auth_app.py"
$ExePath = Join-Path $InstallDir "ZerodhaDailyAuth.exe"
$FallbackPath = Join-Path $InstallDir "zerodha_daily_auth_fallback.ps1"
$LogsDir = Join-Path $InstallDir "logs"
New-Item -ItemType Directory -Force -Path $InstallDir | Out-Null
New-Item -ItemType Directory -Force -Path $LogsDir | Out-Null

$EmbeddedConfigJson = @'
{embedded_config}
'@
$Config = $EmbeddedConfigJson | ConvertFrom-Json
$Config.server_host = $ServerHost
$Config.server_user = $ServerUser
$Config.server_project_path = $ProjectPath
$Config.remote_auth_command = "cd $ProjectPath && source venv/bin/activate && nse-zerodha-auth --request-token-stdin --complete"
$Config.callback_port = 18765
$Config.callback_path = "{callback_path}"
$Config.api_key = $ApiKey
$Config.auto_stop_code_process = $false
$Config.auto_stop_stale_helper = $true
$Config.debug = $false
$NoBomUtf8 = New-Object System.Text.UTF8Encoding $false
$ConfigJson = $Config | ConvertTo-Json -Depth 4
[System.IO.File]::WriteAllText($ConfigPath, $ConfigJson, $NoBomUtf8)

$AppSource = [System.Text.Encoding]::UTF8.GetString([System.Convert]::FromBase64String("{app_b64}"))
Set-Content -Encoding UTF8 -Path $AppPath -Value $AppSource

$FallbackSource = [System.Text.Encoding]::UTF8.GetString([System.Convert]::FromBase64String("{fallback_b64}"))
Set-Content -Encoding UTF8 -Path $FallbackPath -Value $FallbackSource

$InstallerDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$PackagedExe = Join-Path $InstallerDir "ZerodhaDailyAuth.exe"
$PackagedDistExe = Join-Path $InstallerDir "dist\\ZerodhaDailyAuth.exe"
if (Test-Path $PackagedExe) {{
    Copy-Item -Force -Path $PackagedExe -Destination $ExePath
}} elseif (Test-Path $PackagedDistExe) {{
    Copy-Item -Force -Path $PackagedDistExe -Destination $ExePath
}}

$Pythonw = (Get-Command pythonw.exe -ErrorAction SilentlyContinue).Source
$Python = (Get-Command python.exe -ErrorAction SilentlyContinue).Source
$TargetPath = $ExePath
$Arguments = ""
$Icon = $ExePath
if (-not (Test-Path $ExePath)) {{
    $TargetPath = if ($Pythonw) {{ $Pythonw }} else {{ $Python }}
    if (-not $TargetPath) {{
        throw "Python not found and packaged ZerodhaDailyAuth.exe is unavailable."
    }}
    $Arguments = "`"$AppPath`""
    $Icon = $TargetPath
}}

$DesktopPath = [Environment]::GetFolderPath("Desktop")
$ShortcutPath = Join-Path $DesktopPath "Zerodha Daily Auth.lnk"
$Shell = New-Object -ComObject WScript.Shell
$Shortcut = $Shell.CreateShortcut($ShortcutPath)
$Shortcut.TargetPath = $TargetPath
$Shortcut.Arguments = $Arguments
$Shortcut.WorkingDirectory = $InstallDir
$Shortcut.IconLocation = "$Icon,0"
$Shortcut.Save()

$StartMenuDir = Join-Path ([Environment]::GetFolderPath("StartMenu")) "Programs\\NSE"
New-Item -ItemType Directory -Force -Path $StartMenuDir | Out-Null
$StartMenuShortcutPath = Join-Path $StartMenuDir "Zerodha Daily Auth.lnk"
$StartMenuShortcut = $Shell.CreateShortcut($StartMenuShortcutPath)
$StartMenuShortcut.TargetPath = $TargetPath
$StartMenuShortcut.Arguments = $Arguments
$StartMenuShortcut.WorkingDirectory = $InstallDir
$StartMenuShortcut.IconLocation = "$Icon,0"
$StartMenuShortcut.Save()

Write-Host "ZERODHA_WINDOWS_DESKTOP_AUTH_APP_INSTALLED"
Write-Host "install_dir: $InstallDir"
Write-Host "config_path: $ConfigPath"
Write-Host "app_path: $AppPath"
Write-Host "desktop_shortcut: $ShortcutPath"
Write-Host "start_menu_shortcut: $StartMenuShortcutPath"
Write-Host "callback_url: http://127.0.0.1:18765{callback_path}"
Write-Host "desktop_target: $TargetPath"
Write-Host "script_mode_fallback: $(-not (Test-Path $ExePath))"
Write-Host "fallback_helper_path: $FallbackPath"
Write-Host "ssh_stdin_exchange=true"
Write-Host "secret_output=false"
Write-Host "token_output=false"
"""


def build_legacy_windows_installer_script(
    *,
    cfg: Any,
    options: AuthRuntimeOptions,
    server_host: str,
    server_user: str,
    project_path: str = DEFAULT_SERVER_PROJECT_PATH,
) -> str:
    api_key = _cfg_value(cfg, "zerodha_api_key")
    login_url = build_login_url(api_key, use_redirect_params=options.use_redirect_params) if api_key else "https://kite.zerodha.com/connect/login?v=3&api_key=<ZERODHA_API_KEY>"
    helper_source = build_windows_helper_script(
        login_url=login_url,
        server_command="nse-zerodha-auth",
        options=options,
        clean_browser=True,
        server_host=server_host,
        server_user=server_user,
        project_path=project_path,
    )
    helper_b64 = base64.b64encode(helper_source.encode("utf-8")).decode("ascii")
    remote_auth_command = f"cd {project_path} && source venv/bin/activate && nse-zerodha-auth --request-token-stdin --complete"
    callback_path = normalize_callback_path(options.callback_path)
    return f"""param(
    [string]$ServerHost = "{server_host}",
    [string]$ServerUser = "{server_user}",
    [string]$ProjectPath = "{project_path}",
    [int]$Port = {int(options.listen_port)}
)

$ErrorActionPreference = "Stop"

$InstallDir = Join-Path $env:USERPROFILE "NSE-Zerodha-Auth"
$ConfigPath = Join-Path $InstallDir "config.json"
$HelperPath = Join-Path $InstallDir "zerodha_daily_auth_fallback.ps1"
New-Item -ItemType Directory -Force -Path $InstallDir | Out-Null

$Config = [ordered]@{{
    server_host = $ServerHost
    server_user = $ServerUser
    server_project_path = $ProjectPath
    remote_auth_command = "cd $ProjectPath && source venv/bin/activate && nse-zerodha-auth --request-token-stdin --complete"
    callback_port = $Port
    callback_path = "{callback_path}"
    login_url = "{login_url}"
    browser = "auto"
    temp_profile = $true
}}
$NoBomUtf8 = New-Object System.Text.UTF8Encoding $false
$ConfigJson = $Config | ConvertTo-Json -Depth 4
[System.IO.File]::WriteAllText($ConfigPath, $ConfigJson, $NoBomUtf8)

$HelperSource = [System.Text.Encoding]::UTF8.GetString([System.Convert]::FromBase64String("{helper_b64}"))
Set-Content -Encoding UTF8 -Path $HelperPath -Value $HelperSource

$DesktopPath = [Environment]::GetFolderPath("Desktop")
$ShortcutPath = Join-Path $DesktopPath "Zerodha Daily Auth.lnk"
$Shell = New-Object -ComObject WScript.Shell
$Shortcut = $Shell.CreateShortcut($ShortcutPath)
$Shortcut.TargetPath = "powershell.exe"
$Shortcut.Arguments = "-ExecutionPolicy Bypass -File `"$HelperPath`""
$Shortcut.WorkingDirectory = $InstallDir
$Shortcut.IconLocation = "powershell.exe,0"
$Shortcut.Save()

$StartMenuDir = Join-Path ([Environment]::GetFolderPath("StartMenu")) "Programs\\NSE"
New-Item -ItemType Directory -Force -Path $StartMenuDir | Out-Null
$StartMenuShortcutPath = Join-Path $StartMenuDir "Zerodha Daily Auth.lnk"
$StartMenuShortcut = $Shell.CreateShortcut($StartMenuShortcutPath)
$StartMenuShortcut.TargetPath = "powershell.exe"
$StartMenuShortcut.Arguments = "-ExecutionPolicy Bypass -File `"$HelperPath`""
$StartMenuShortcut.WorkingDirectory = $InstallDir
$StartMenuShortcut.IconLocation = "powershell.exe,0"
$StartMenuShortcut.Save()

Write-Host "ZERODHA_WINDOWS_AUTH_HELPER_INSTALLED"
Write-Host "install_dir: $InstallDir"
Write-Host "config_path: $ConfigPath"
Write-Host "helper_path: $HelperPath"
Write-Host "desktop_shortcut: $ShortcutPath"
Write-Host "start_menu_shortcut: $StartMenuShortcutPath"
Write-Host "callback_url: http://127.0.0.1:$Port{callback_path}"
Write-Host "remote_auth_command: {remote_auth_command}"
Write-Host "ssh_stdin_exchange=true"
Write-Host "secret_output=false"
Write-Host "token_output=false"
"""


def emit_windows_installer(
    *,
    cfg: Any,
    options: AuthRuntimeOptions,
    destination: str,
    server_host: str,
    server_user: str,
    project_path: str = DEFAULT_SERVER_PROJECT_PATH,
    output: TextIO = sys.stdout,
) -> int:
    script = build_windows_installer_script(
        cfg=cfg,
        options=options,
        server_host=server_host,
        server_user=server_user,
        project_path=project_path,
    )
    path = Path(destination)
    path.write_text(script)
    try:
        path.chmod(0o600)
    except Exception:
        pass
    print("ZERODHA_WINDOWS_INSTALLER_WRITTEN=true", file=output)
    print(f"installer_path: {path}", file=output)
    print(f"server_host: {server_host}", file=output)
    print(f"server_user: {server_user}", file=output)
    print(f"recommended_redirect_url: {recommended_redirect_url(port=options.listen_port, path=options.callback_path)}", file=output)
    print("installer_type: desktop_app", file=output)
    print("ssh_stdin_exchange=true", file=output)
    print("api_secret_printed=false", file=output)
    print("access_token_printed=false", file=output)
    return 0


def safe_url_for_display(raw_url: str) -> str:
    text = str(raw_url or "").strip()
    if not text:
        return "-"
    parsed = urlparse(text)
    if not parsed.query:
        return text
    safe_query = []
    for key, value in parse_qsl(parsed.query, keep_blank_values=True):
        if "token" in key.lower() or "secret" in key.lower() or "auth" in key.lower():
            safe_query.append((key, "***"))
        else:
            safe_query.append((key, value))
    return urlunparse(parsed._replace(query=urlencode(safe_query)))


def redirect_url_port(raw_url: str) -> int | None:
    try:
        parsed = urlparse(raw_url or "")
        return parsed.port
    except ValueError:
        return None


def build_redirect_setup_report(
    cfg: Any,
    *,
    options: AuthRuntimeOptions,
    port_checker: Callable[[str, int], PortStatus] | None = None,
) -> dict[str, Any]:
    current = _cfg_value(cfg, "zerodha_redirect_url")
    recommended = recommended_redirect_url(port=options.listen_port, path=options.callback_path)
    parsed = urlparse(current or "")
    current_port = redirect_url_port(current)
    current_path = parsed.path if current else ""
    port_status = (port_checker or check_port)(options.listen_host, options.listen_port)
    return {
        "current_redirect_url": safe_url_for_display(current),
        "recommended_redirect_url": recommended,
        "recommended_port": options.listen_port,
        "recommended_path": normalize_callback_path(options.callback_path),
        "dedicated_port": options.listen_port == DEFAULT_AUTH_PORT and options.listen_port != 8000,
        "port_status": port_status.status,
        "port_occupied": port_status.occupied,
        "current_redirect_port": current_port,
        "current_redirect_path": current_path or "-",
        "redirect_uses_8000": current_port == 8000,
        "listen_port_matches_redirect": current_port == options.listen_port,
        "redirect_path_matches": normalize_callback_path(current_path) == normalize_callback_path(options.callback_path) if current_path else False,
        "zerodha_console_action": f"Update Zerodha Developer Console redirect URL to: {recommended}",
        "env_line_redirect_url": f"ZERODHA_REDIRECT_URL={recommended}",
        "env_line_listen_port": f"ZERODHA_AUTH_LISTEN_PORT={options.listen_port}",
        "env_line_callback_path": f"ZERODHA_AUTH_CALLBACK_PATH={normalize_callback_path(options.callback_path)}",
        "api_secret_printed": False,
        "access_token_printed": False,
    }


def print_redirect_setup_report(report: dict[str, Any], *, output: TextIO = sys.stdout) -> None:
    print("ZERODHA_REDIRECT_SETUP", file=output)
    for key in [
        "current_redirect_url",
        "recommended_redirect_url",
        "recommended_port",
        "recommended_path",
        "dedicated_port",
        "port_status",
        "port_occupied",
        "redirect_uses_8000",
        "listen_port_matches_redirect",
        "redirect_path_matches",
    ]:
        value = report.get(key)
        if isinstance(value, bool):
            value = str(value).lower()
        print(f"{key}: {value if value not in {None, ''} else '-'}", file=output)
    print("ACTION REQUIRED:", file=output)
    print(report["zerodha_console_action"], file=output)
    print("Then update .env manually with:", file=output)
    print(report["env_line_redirect_url"], file=output)
    print(report["env_line_listen_port"], file=output)
    print(report["env_line_callback_path"], file=output)
    print("api_secret_printed=false", file=output)
    print("access_token_printed=false", file=output)


def print_windows_install_guide(*, server_host: str, server_user: str, installer_path: str = DEFAULT_WINDOWS_INSTALLER_PATH, output: TextIO = sys.stdout) -> None:
    host = server_host or "<SERVER>"
    user = server_user or "root"
    print("ZERODHA_WINDOWS_DESKTOP_APP_INSTALL_GUIDE", file=output)
    print("1. Copy installer to Windows:", file=output)
    print(f"   scp {user}@{host}:{installer_path} C:\\Users\\KRISHNA\\Downloads\\", file=output)
    print("2. Run PowerShell:", file=output)
    print(f"   powershell -ExecutionPolicy Bypass -File C:\\Users\\KRISHNA\\Downloads\\{Path(installer_path).name}", file=output)
    print("3. Confirm Zerodha Developer Console redirect URL is exactly http://127.0.0.1:18765/zerodha/callback.", file=output)
    print('4. Daily: double-click Desktop shortcut "Zerodha Daily Auth".', file=output)
    print("5. Fallback only: use zerodha_daily_auth_fallback.ps1 if the desktop app is unavailable.", file=output)
    print("api_secret_printed=false", file=output)
    print("access_token_printed=false", file=output)


def prepare_permanent_windows_flow(
    *,
    cfg: Any,
    options: AuthRuntimeOptions,
    server_host: str,
    server_user: str,
    output: TextIO = sys.stdout,
) -> int:
    installer_path = DEFAULT_WINDOWS_INSTALLER_PATH
    emit_windows_installer(
        cfg=cfg,
        options=options,
        destination=installer_path,
        server_host=server_host,
        server_user=server_user,
        output=output,
    )
    print_redirect_setup_report(build_redirect_setup_report(cfg, options=options), output=output)
    print_windows_install_guide(server_host=server_host, server_user=server_user, installer_path=installer_path, output=output)
    print("env_keys_to_verify:", file=output)
    print(f"- ZERODHA_REDIRECT_URL={recommended_redirect_url(port=options.listen_port, path=options.callback_path)}", file=output)
    print(f"- ZERODHA_AUTH_LISTEN_PORT={options.listen_port}", file=output)
    print(f"- ZERODHA_AUTH_CALLBACK_PATH={normalize_callback_path(options.callback_path)}", file=output)
    print("doctor:", file=output)
    print_doctor_report(build_doctor_report(cfg, options=options), output=output)
    return 0


def set_auth_port_env(env_file: Path, *, port: int, callback_path: str, output: TextIO = sys.stdout) -> int:
    if port <= 0 or port > 65535:
        print("ZERODHA_AUTH_PORT_INVALID", file=output)
        return 2
    backup = env_file.with_name(f"{env_file.name}.zerodha-auth-port-backup-{datetime.now().strftime('%Y%m%d%H%M%S')}")
    backup_created = False
    if env_file.exists():
        shutil.copy2(env_file, backup)
        backup_created = True
    redirect = recommended_redirect_url(port=port, path=callback_path)
    upsert_env_value(env_file, "ZERODHA_AUTH_LISTEN_PORT", str(port))
    upsert_env_value(env_file, "ZERODHA_AUTH_CALLBACK_PATH", normalize_callback_path(callback_path))
    upsert_env_value(env_file, "ZERODHA_REDIRECT_URL", redirect)
    print("ZERODHA_AUTH_PORT_UPDATED", file=output)
    print(f"backup_path: {backup if backup_created else '-'}", file=output)
    print(f"ZERODHA_AUTH_LISTEN_PORT={port}", file=output)
    print(f"ZERODHA_AUTH_CALLBACK_PATH={normalize_callback_path(callback_path)}", file=output)
    print(f"ZERODHA_REDIRECT_URL={redirect}", file=output)
    print("api_secret_printed=false", file=output)
    print("access_token_printed=false", file=output)
    return 0


def request_token_from_stdin(stdin: TextIO = sys.stdin) -> str:
    return stdin.read().strip()


def complete_request_token_flow(
    *,
    cfg: Any,
    request_token: str,
    env_file: Path,
    no_store: bool = False,
    output: TextIO = sys.stdout,
    exchange_fn: Callable[..., dict[str, Any]] | None = None,
    refresh_fn: Callable[..., dict[str, Any]] | None = None,
    preflight_fn: Callable[..., dict[str, Any]] | None = None,
    record_fn: Callable[[dict[str, Any]], Any] | None = None,
) -> tuple[int, str]:
    rc, status = exchange_and_store(
        cfg=cfg,
        request_token=request_token,
        env_file=env_file,
        no_store=no_store,
        output=output,
        exchange_fn=exchange_fn,
    )
    if rc != 0:
        return rc, status

    print(f"status: {ZERODHA_REQUEST_TOKEN_EXCHANGED}", file=output)
    refreshed_cfg = zerodha_cli_config_from_env()
    refresh_fn = refresh_fn or refresh_zerodha_instruments
    preflight_fn = preflight_fn or build_zerodha_preflight_report
    record_fn = record_fn or record_zerodha_preflight_recovery
    try:
        refresh_report = refresh_fn(refreshed_cfg)
        print(f"instruments_refresh_status: {refresh_report.get('status')}", file=output)
        preflight_report = preflight_fn(refreshed_cfg)
        record_fn(preflight_report)
        print("preflight:", file=output)
        print(format_report(preflight_report), file=output)
    except Exception as exc:
        print(f"status: {ZERODHA_BACKUP_NOT_READY}", file=output)
        print(f"error_type: {type(exc).__name__}", file=output)
        print("api_secret_printed=false", file=output)
        print("access_token_printed=false", file=output)
        return 2, ZERODHA_BACKUP_NOT_READY
    final_status = str(preflight_report.get("status") or ZERODHA_BACKUP_NOT_READY)
    if final_status == ZERODHA_BACKUP_READY:
        print(ZERODHA_BACKUP_READY, file=output)
        print("token_storage: EXISTING_ENV_AUTHORITY", file=output)
        print(f"token_storage: {'NOT_WRITTEN' if no_store else 'EXISTING_ENV_AUTHORITY'}", file=output)
        adoption = "NOT_ADOPTED_NO_STORE" if no_store else "TOKEN_UPDATED_RUNTIME_ADOPTION_PENDING"
        print(f"runtime_adoption: {adoption}; next supported provider lifecycle must load the stored token", file=output)
        print("next_operator_action: continue PAPER startup/check flow", file=output)
        return 0, ZERODHA_BACKUP_READY
    print(ZERODHA_BACKUP_NOT_READY, file=output)
    print("next_operator_action: run nse-zerodha-auth --doctor", file=output)
    return 2, final_status


def print_manual_flow(
    cfg: Any,
    *,
    options: AuthRuntimeOptions,
    output: TextIO = sys.stdout,
) -> int:
    api_key = _cfg_value(cfg, "zerodha_api_key")
    if not api_key:
        print(ZERODHA_AUTH_REQUIRED, file=output)
        print("api_key_present=false", file=output)
        print("next_action: configure ZERODHA_API_KEY", file=output)
        print("api_secret_printed=false", file=output)
        print("access_token_printed=false", file=output)
        return 2
    print(ZERODHA_AUTH_REQUIRED, file=output)
    print(f"login_url_type: {login_url_type(use_redirect_params=options.use_redirect_params)}", file=output)
    print(f"login_url: {build_login_url(api_key, use_redirect_params=options.use_redirect_params)}", file=output)
    print("credential_boundary: Enter Zerodha login credentials only on official kite.zerodha.com.", file=output)
    print("paste_boundary: paste only the final redirect URL into hidden input; never paste Zerodha credentials here", file=output)
    print("fallback_command: nse-zerodha-auth --paste-redirect --complete", file=output)
    print("api_secret_printed=false", file=output)
    print("access_token_printed=false", file=output)
    return 2


def capture_callback_request_token(
    *,
    cfg: Any,
    options: AuthRuntimeOptions,
    output: TextIO = sys.stdout,
) -> tuple[int, str, str]:
    api_key = _cfg_value(cfg, "zerodha_api_key")
    if not api_key:
        print(ZERODHA_AUTH_REQUIRED, file=output)
        print("api_key_present=false", file=output)
        return 2, ZERODHA_AUTH_REQUIRED, ""
    state = secrets.token_urlsafe(32) if options.use_redirect_params else None
    login_url = build_login_url(api_key, use_redirect_params=options.use_redirect_params, state=state)
    configured_redirect = _cfg_value(cfg, "zerodha_redirect_url")
    expected_listener = _callback_url(options)
    if configured_redirect != expected_listener:
        print("status: ZERODHA_REDIRECT_CONFIGURATION_MISMATCH", file=output)
        print(f"configured_redirect_matches_listener: false", file=output)
        print(f"expected_redirect_uri: {expected_listener}", file=output)
        print("next_action: verify the Zerodha Developer Console redirect URI and local auth configuration", file=output)
        return 2, "ZERODHA_REDIRECT_CONFIGURATION_MISMATCH", ""
    print(ZERODHA_CALLBACK_WAITING, file=output)
    print(f"listener_url: {_callback_url(options)}", file=output)
    print(f"login_url_type: {login_url_type(use_redirect_params=options.use_redirect_params)}", file=output)
    print(f"login_url: {login_url}", file=output)
    print("what_to_do_next: complete login on official kite.zerodha.com; forward local port 18765 to this server if using a remote browser", file=output)
    print("port_forward: VS Code Remote SSH forward port 18765, or use a local SSH -L tunnel to server loopback port 18765", file=output)
    print("fallback: if callback delivery fails, paste the final redirect URL at the hidden prompt", file=output)
    if options.listen_host != DEFAULT_AUTH_HOST:
        print("status: ZERODHA_CALLBACK_BIND_REQUIRES_LOOPBACK", file=output)
        print("required_listen_host: 127.0.0.1", file=output)
        return 2, ZERODHA_AUTH_REQUIRED, ""
    port_status = check_port(options.listen_host, options.listen_port)
    if port_status.occupied:
        print(f"status: {ZERODHA_AUTH_PORT_OCCUPIED}", file=output)
        print("next_action: nse-zerodha-auth --paste-redirect", file=output)
        return 2, ZERODHA_AUTH_PORT_OCCUPIED, ""
    try:
        server = build_callback_server(
            options.listen_host,
            options.listen_port,
            callback_path=options.callback_path,
            expected_state=state,
        )
    except OSError as exc:
        print(f"status: {ZERODHA_AUTH_PORT_OCCUPIED}", file=output)
        print(f"error_type: {type(exc).__name__}", file=output)
        print("next_action: nse-zerodha-auth --paste-redirect", file=output)
        return 2, ZERODHA_AUTH_PORT_OCCUPIED, ""
    try:
        hidden = io.StringIO()
        result = serve_one_callback(
            server,
            timeout=options.timeout_seconds,
            output=hidden,
            show_request_token=False,
        )
    finally:
        server.server_close()
    if (
        result.get("status") == ZERODHA_CALLBACK_TOKEN_READY
        and result.get("request_token")
        and bool(result.get("path_ok"))
        and bool(result.get("state_ok", True))
    ):
        print(f"status: {ZERODHA_CALLBACK_TOKEN_READY}", file=output)
        print("request_token_present=true", file=output)
        print("next_action: exchanging request_token immediately", file=output)
        print("api_secret_printed=false", file=output)
        print("access_token_printed=false", file=output)
        return 0, ZERODHA_CALLBACK_TOKEN_READY, str(result.get("request_token") or "")
    print("callback_not_received: use the final browser redirect URL if login completed", file=output)
    pasted, _paste_status = _prompt_final_redirect(cfg, expected_state=state)
    if pasted:
        print(f"status: {ZERODHA_CALLBACK_TOKEN_READY}", file=output)
        print("request_token_present=true", file=output)
        print("request_token_printed=false", file=output)
        return 0, ZERODHA_CALLBACK_TOKEN_READY, pasted
    print(f"status: {ZERODHA_AUTHORIZE_NO_REDIRECT}", file=output)
    if result.get("status"):
        print(f"callback_status: {result.get('status')}", file=output)
    print(f"diagnosis: {ZERODHA_AUTHORIZE_NO_REDIRECT}", file=output)
    print("request_token_present=false", file=output)
    print("next_command: nse-zerodha-auth --paste-redirect", file=output)
    print_stuck_authorize_rescue(options=options, output=output)
    print("api_secret_printed=false", file=output)
    print("access_token_printed=false", file=output)
    return 2, ZERODHA_AUTHORIZE_NO_REDIRECT, ""


def run_callback_only(
    *,
    cfg: Any,
    options: AuthRuntimeOptions,
    output: TextIO = sys.stdout,
) -> tuple[int, str]:
    rc, status, _request_token = capture_callback_request_token(cfg=cfg, options=options, output=output)
    if rc == 0:
        print("fallback_command: nse-zerodha-auth --paste-redirect --complete", file=output)
    return rc, status


def run_renew_flow(
    *,
    cfg: Any,
    env_file: Path,
    options: AuthRuntimeOptions,
    mode: str,
    output: TextIO = sys.stdout,
    preflight_fn: Callable[..., dict[str, Any]] | None = None,
    paste_redirect: bool = False,
) -> int:
    status = build_auth_status(cfg, preflight_fn=preflight_fn)
    print_status_report(status, output=output)
    if status.get("preflight_status") == ZERODHA_BACKUP_READY:
        print(ZERODHA_BACKUP_READY, file=output)
        print("next_operator_action: continue PAPER startup/check flow", file=output)
        return 0
    if not auth_config_ready(cfg):
        return 2

    environment = detect_auth_environment()
    explicit_mode = (mode or DEFAULT_MODE).strip().lower().replace("_", "-") != "auto"
    selected = select_capture_mode(cfg, options, mode, environment=environment)
    reason = capture_mode_reason(selected, environment, explicit=explicit_mode)
    print(f"selected_mode: {selected}", file=output)
    print(f"selected_capture_mode: {selected}", file=output)
    print(f"selection_reason: {reason}", file=output)
    print(f"browser_same_machine_likely: {str(environment.browser_same_machine_likely).lower()}", file=output)
    print(f"login_url_type: {login_url_type(use_redirect_params=options.use_redirect_params)}", file=output)
    if selected in {"windows-helper", "clean-browser"}:
        print(ZERODHA_WINDOWS_HELPER_REQUIRED, file=output)
        print(f"next_action: {ZERODHA_DESKTOP_APP_ACTION}", file=output)
        print("setup_fallback: nse-zerodha-auth --prepare-permanent-windows-flow", file=output)
        print(f"login_url: {build_login_url(_cfg_value(cfg, 'zerodha_api_key'), use_redirect_params=options.use_redirect_params)}", file=output)
        emit_windows_helper(
            cfg=cfg,
            options=options,
            destination=DEFAULT_WINDOWS_HELPER_PATH,
            clean_browser=True,
            server_host=infer_server_host(),
            output=output,
        )
        print('what_to_do_next: double-click "Zerodha Daily Auth"; run --prepare-permanent-windows-flow only if the desktop app is not installed', file=output)
        print("what_not_to_paste: do not paste Zerodha login credentials into this terminal", file=output)
        print_stuck_authorize_rescue(options=options, output=output)
        return 2
    if selected == "manual":
        return print_manual_flow(cfg, options=options, output=output)
    if selected == "remote-public":
        if not options.public_redirect_url:
            print(ZERODHA_AUTH_REQUIRED, file=output)
            print("next_action: set ZERODHA_PUBLIC_REDIRECT_URL or use --mode manual", file=output)
            return 2
        print("remote_public_warning: listener is temporary and must match Zerodha Developer Console redirect URL", file=output)
    if paste_redirect:
        rc, callback_status, request_token = capture_pasted_redirect(cfg=cfg, options=options, output=output)
    else:
        rc, callback_status, request_token = capture_callback_request_token(cfg=cfg, options=options, output=output)
    if rc != 0 or not request_token:
        return rc
    complete_rc, _complete_status = complete_request_token_flow(
        cfg=cfg,
        request_token=request_token,
        env_file=env_file,
        output=output,
    )
    return complete_rc


def capture_pasted_redirect(
    *, cfg: Any, options: AuthRuntimeOptions, output: TextIO = sys.stdout,
    prompt_fn: Callable[[str], str] | None = None,
) -> tuple[int, str, str]:
    api_key = _cfg_value(cfg, "zerodha_api_key")
    expected_url = _cfg_value(cfg, "zerodha_redirect_url")
    if not api_key or not expected_url:
        print(ZERODHA_AUTH_REQUIRED, file=output)
        return 2, ZERODHA_AUTH_REQUIRED, ""
    state = secrets.token_urlsafe(32) if options.use_redirect_params else None
    login_url = build_login_url(api_key, use_redirect_params=options.use_redirect_params, state=state)
    print("ZERODHA_REDIRECT_PASTE_FALLBACK", file=output)
    print(f"login_url: {login_url}", file=output)
    print("credential_boundary: enter password and MFA only on official kite.zerodha.com", file=output)
    print("paste_boundary: final redirect URL only; input is hidden and never logged", file=output)
    token, status = _prompt_final_redirect(cfg, expected_state=state, prompt_fn=prompt_fn)
    if not token:
        print(f"status: {status}", file=output)
        print("request_token_printed=false", file=output)
        print("access_token_printed=false", file=output)
        return 2, status, ""
    print(f"status: {ZERODHA_CALLBACK_TOKEN_READY}", file=output)
    print("request_token_present=true", file=output)
    print("request_token_printed=false", file=output)
    return 0, ZERODHA_CALLBACK_TOKEN_READY, token


def _prompt_final_redirect(
    cfg: Any,
    *,
    expected_state: str | None,
    prompt_fn: Callable[[str], str] | None = None,
) -> tuple[str, str]:
    if prompt_fn is None and (not sys.stdin.isatty() or not sys.stderr.isatty()):
        return "", "ZERODHA_REDIRECT_URL_REQUIRED"
    try:
        raw_url = (prompt_fn or getpass.getpass)("Paste final redirect URL (hidden): ")
    except (EOFError, KeyboardInterrupt):
        return "", "ZERODHA_REDIRECT_URL_REQUIRED"
    return parse_final_redirect_url(
        raw_url,
        expected_redirect_url=_cfg_value(cfg, "zerodha_redirect_url"),
        expected_state=expected_state,
    )


def build_doctor_report(
    cfg: Any,
    *,
    options: AuthRuntimeOptions,
    preflight_fn: Callable[..., dict[str, Any]] | None = None,
    port_checker: Callable[[str, int], PortStatus] | None = None,
    helper_installed: bool | None = None,
) -> dict[str, Any]:
    preflight_fn = preflight_fn or build_zerodha_preflight_report
    report = preflight_fn(cfg)
    try:
        intelligence = provider_intelligence_summary(build_provider_intelligence_report(provider_names=["zerodha"]))
    except Exception as exc:
        intelligence = {
            "provider_intelligence_status": "PROVIDER_INTELLIGENCE_UNAVAILABLE",
            "recommended_operator_action": "CHECK_PROVIDER_INTELLIGENCE_REPORT",
            "error": type(exc).__name__,
        }
    port_status = (port_checker or check_port)(options.listen_host, options.listen_port)
    preflight_status = str(report.get("status") or ZERODHA_BACKUP_NOT_READY)
    next_action = "NONE" if preflight_status == ZERODHA_BACKUP_READY else ZERODHA_AUTH_REQUIRED_ACTION
    redirect_url = _cfg_value(cfg, "zerodha_redirect_url")
    parsed_redirect = urlparse(redirect_url or "")
    redirect_port = redirect_url_port(redirect_url)
    redirect_path = parsed_redirect.path if redirect_url else ""
    expected_path = normalize_callback_path(options.callback_path)
    warnings: list[str] = []
    if redirect_port == 8000:
        warnings.append("ZERODHA_REDIRECT_URL_USES_PORT_8000")
        warnings.append("ZERODHA_PORT_8000_CONFLICT_PRONE_USE_18765")
    if redirect_port is not None and redirect_port != options.listen_port:
        warnings.append("ZERODHA_AUTH_LISTEN_PORT_MISMATCH")
    if redirect_path and normalize_callback_path(redirect_path) != expected_path:
        warnings.append("ZERODHA_AUTH_CALLBACK_PATH_MISMATCH")
    if preflight_status in {ZERODHA_AUTH_EXPIRED, ZERODHA_AUTH_REQUIRED}:
        warnings.append("ZERODHA_TOKEN_EXPIRED_OR_REQUIRED")
    if helper_installed is not True:
        warnings.append("WINDOWS_HELPER_NOT_INSTALLED_OR_UNKNOWN")
    if not options.remote_ssh_target:
        warnings.append("SSH_AUTO_EXCHANGE_NOT_CONFIGURED")
    env_matches_fixed = bool(
        redirect_url == recommended_redirect_url(port=DEFAULT_AUTH_PORT, path=DEFAULT_AUTH_CALLBACK_PATH)
        and options.listen_port == DEFAULT_AUTH_PORT
        and expected_path == DEFAULT_AUTH_CALLBACK_PATH
    )
    old_helper_exists = Path(DEFAULT_WINDOWS_HELPER_PATH).exists()
    desktop_installer_generated = Path(DEFAULT_WINDOWS_DESKTOP_INSTALLER_PATH).exists()
    if not desktop_installer_generated and preflight_status != ZERODHA_BACKUP_READY:
        warnings.append("WINDOWS_DESKTOP_APP_INSTALLER_NOT_GENERATED")
    redirect_setup_status = "PASS" if not any(
        item in warnings
        for item in [
            "ZERODHA_REDIRECT_URL_USES_PORT_8000",
            "ZERODHA_AUTH_LISTEN_PORT_MISMATCH",
            "ZERODHA_AUTH_CALLBACK_PATH_MISMATCH",
        ]
    ) and redirect_url == recommended_redirect_url(port=options.listen_port, path=options.callback_path) else "ACTION_REQUIRED"
    return {
        "status": ZERODHA_BACKUP_READY if preflight_status == ZERODHA_BACKUP_READY else ZERODHA_BACKUP_NOT_READY,
        "current_time_ist": datetime.now(IST).isoformat(timespec="seconds"),
        "access_token_present": bool(_cfg_value(cfg, "zerodha_access_token")),
        "profile_status": report.get("token_profile_status") or report.get("profile_check_status") or "-",
        "instruments_status": report.get("instruments_status") or report.get("instruments_cache_status") or "-",
        "ltp_status": report.get("ltp_check_status") or report.get("ltp_status") or "-",
        "candle_status": report.get("candle_check_status") or report.get("candle_status") or "-",
        "callback_mode": options.callback_mode,
        "redirect_url_expected": recommended_redirect_url(port=options.listen_port, path=options.callback_path),
        "redirect_url_configured": safe_url_for_display(redirect_url),
        "redirect_url_port": redirect_port,
        "redirect_url_path": redirect_path or "-",
        "auth_listen_port": options.listen_port,
        "auth_callback_path": expected_path,
        "redirect_url_uses_8000": redirect_port == 8000,
        "listen_port_matches_redirect": redirect_port == options.listen_port,
        "redirect_path_matches": normalize_callback_path(redirect_path) == expected_path if redirect_path else False,
        "env_matches_fixed_18765": env_matches_fixed,
        "redirect_setup_status": redirect_setup_status,
        "port_status": port_status.status,
        "port_occupied": port_status.occupied,
        "helper_installed": helper_installed if helper_installed is not None else "UNKNOWN_WINDOWS_SIDE",
        "old_powershell_helper_exists": old_helper_exists,
        "desktop_app_installer_generated": desktop_installer_generated,
        "desktop_app_installer_path": DEFAULT_WINDOWS_DESKTOP_INSTALLER_PATH,
        "ssh_auto_exchange_configured": bool(options.remote_ssh_target),
        "provider_intelligence_status": intelligence.get("provider_intelligence_status"),
        "provider_intelligence_degraded_reason": intelligence.get("provider_degraded_reason"),
        "provider_intelligence_action": intelligence.get("recommended_operator_action"),
        "preflight_status": preflight_status,
        "next_action": next_action,
        "desktop_app_next_action": ZERODHA_DESKTOP_APP_ACTION,
        "warnings": list(dict.fromkeys(warnings)),
        "api_secret_printed": False,
        "access_token_printed": False,
    }


def print_doctor_report(report: dict[str, Any], *, output: TextIO = sys.stdout) -> None:
    print("ZERODHA_AUTH_DOCTOR", file=output)
    for key in [
        "current_time_ist",
        "access_token_present",
        "profile_status",
        "instruments_status",
        "ltp_status",
        "candle_status",
        "callback_mode",
        "redirect_url_expected",
        "redirect_url_configured",
        "redirect_url_port",
        "redirect_url_path",
        "auth_listen_port",
        "auth_callback_path",
        "redirect_url_uses_8000",
        "listen_port_matches_redirect",
        "redirect_path_matches",
        "env_matches_fixed_18765",
        "redirect_setup_status",
        "port_status",
        "port_occupied",
        "helper_installed",
        "old_powershell_helper_exists",
        "desktop_app_installer_generated",
        "desktop_app_installer_path",
        "ssh_auto_exchange_configured",
        "provider_intelligence_status",
        "provider_intelligence_degraded_reason",
        "provider_intelligence_action",
        "preflight_status",
        "next_action",
        "desktop_app_next_action",
    ]:
        value = report.get(key)
        if isinstance(value, bool):
            value = str(value).lower()
        print(f"{key}: {value if value not in {None, ''} else '-'}", file=output)
    warnings = report.get("warnings") or []
    print(f"warnings: {'; '.join(warnings) if warnings else '-'}", file=output)
    print("api_secret_printed=false", file=output)
    print("access_token_printed=false", file=output)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="One-command Zerodha daily auth assistant for PAPER backup market data.",
        allow_abbrev=False,
    )
    parser.add_argument("--status", action="store_true", help="Print sanitized current Zerodha auth state.")
    parser.add_argument("--renew", action="store_true", help="Run the daily renewal flow. This is the default.")
    parser.add_argument("--doctor", action="store_true", help="Print detailed sanitized auth diagnostics.")
    parser.add_argument("--mode", choices=sorted(CAPTURE_MODES), default=DEFAULT_MODE, help="Auth capture mode.")
    parser.add_argument("--no-redirect-params", action="store_true", help="Use the minimal official Kite login URL.")
    parser.add_argument("--minimal-login-url", action="store_true", help="Alias for --no-redirect-params.")
    parser.add_argument(
        "--with-redirect-params",
        action="store_true",
        help="Opt in to Kite redirect_params state. Minimal URL remains the default.",
    )
    parser.add_argument("--print-redirect-setup", action="store_true", help="Print one-time dedicated-port redirect setup instructions.")
    parser.add_argument("--emit-windows-helper", nargs="?", const="-", help="Print or save the fallback Windows helper script.")
    parser.add_argument("--emit-windows-desktop-app", help="Write standalone Windows desktop app source/assets to a directory.")
    parser.add_argument("--emit-windows-app-installer", help="Write the standalone Windows desktop app installer PowerShell script.")
    parser.add_argument("--emit-windows-installer", help="Compatibility alias for --emit-windows-app-installer.")
    parser.add_argument("--windows-app-install-guide", action="store_true", help="Print exact Windows desktop app installer copy/run steps.")
    parser.add_argument("--windows-install-guide", action="store_true", help="Compatibility alias for --windows-app-install-guide.")
    parser.add_argument("--prepare-permanent-windows-flow", action="store_true", help="Generate installer, print redirect setup, and run doctor.")
    parser.add_argument("--callback", action="store_true", help="Run only the one-shot callback listener.")
    parser.add_argument("--request-token-stdin", action="store_true", help="Read Kite request_token from stdin instead of argv.")
    parser.add_argument("--paste-redirect", action="store_true", help="Use the hidden-input final-redirect-URL fallback instead of callback capture.")
    parser.add_argument("--complete", action="store_true", help="After token exchange, refresh instruments and run preflight.")
    parser.add_argument("--timeout", type=int, help="Override callback timeout seconds.")
    parser.add_argument("--port", type=int, help="Override Zerodha auth callback port for setup/helper emission.")
    parser.add_argument("--callback-path", help="Override Zerodha auth callback path for setup/helper emission.")
    parser.add_argument("--server-host", help="Windows helper SSH server host.")
    parser.add_argument("--server-user", default="root", help="Windows helper SSH server user.")
    parser.add_argument("--server-project-path", default=DEFAULT_SERVER_PROJECT_PATH, help="Remote project path used by the Windows helper.")
    parser.add_argument("--set-auth-port", type=int, help="Explicitly update .env Zerodha auth port and redirect URL.")
    parser.add_argument("--env-file", default=str(PROJECT_ROOT / ".env"), help="Zerodha env file to load/update.")
    parser.add_argument("--no-store", action="store_true", help="Do not write the access token to disk.")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    env_file = Path(args.env_file)
    cfg = load_cfg(env_file)
    options = runtime_options_from_env()
    if args.no_redirect_params or args.minimal_login_url:
        options = replace(options, use_redirect_params=False)
    elif args.with_redirect_params:
        options = replace(options, use_redirect_params=True)
    if args.timeout is not None:
        options = replace(options, timeout_seconds=max(1, int(args.timeout)))
    if args.port is not None:
        options = replace(options, listen_port=int(args.port))
    if args.callback_path:
        options = replace(options, callback_path=normalize_callback_path(args.callback_path))

    server_host = args.server_host or infer_server_host()
    server_user = args.server_user or "root"

    if args.set_auth_port is not None:
        return set_auth_port_env(
            env_file,
            port=int(args.set_auth_port),
            callback_path=options.callback_path,
            output=sys.stdout,
        )

    if args.print_redirect_setup:
        print_redirect_setup_report(build_redirect_setup_report(cfg, options=options), output=sys.stdout)
        return 0

    if args.windows_install_guide or args.windows_app_install_guide:
        print_windows_install_guide(server_host=server_host, server_user=server_user, output=sys.stdout)
        return 0

    if args.emit_windows_desktop_app:
        return emit_windows_desktop_app_bundle(
            cfg=cfg,
            options=options,
            destination=args.emit_windows_desktop_app,
            server_host=server_host,
            server_user=server_user,
            project_path=args.server_project_path,
            output=sys.stdout,
        )

    installer_destination = args.emit_windows_app_installer or args.emit_windows_installer
    if installer_destination:
        return emit_windows_installer(
            cfg=cfg,
            options=options,
            destination=installer_destination,
            server_host=server_host,
            server_user=server_user,
            project_path=args.server_project_path,
            output=sys.stdout,
        )

    if args.prepare_permanent_windows_flow:
        return prepare_permanent_windows_flow(
            cfg=cfg,
            options=options,
            server_host=server_host,
            server_user=server_user,
            output=sys.stdout,
        )

    if args.emit_windows_helper is not None:
        return emit_windows_helper(
            cfg=cfg,
            options=options,
            destination=args.emit_windows_helper,
            clean_browser=args.mode in {"auto", "windows-helper", "clean-browser"},
            server_host=server_host,
            server_user=server_user,
            project_path=args.server_project_path,
        )

    if args.doctor:
        print_doctor_report(build_doctor_report(cfg, options=options))
        return 0

    if args.status:
        status = build_auth_status(cfg)
        print_status_report(status)
        return 0 if status.get("preflight_status") in {ZERODHA_BACKUP_READY, ZERODHA_DISABLED} else 2

    if args.callback:
        rc, _status = run_callback_only(cfg=cfg, options=options)
        return rc

    if args.request_token_stdin:
        request_token = request_token_from_stdin(sys.stdin)
        if not request_token:
            print("ZERODHA_REQUEST_TOKEN_REQUIRED")
            print("request_token_source: stdin")
            print(f"next_action: {ZERODHA_DESKTOP_APP_ACTION}")
            print("fallback_action: rerun the Windows fallback helper only if the desktop app is unavailable")
            print("api_secret_printed=false")
            print("access_token_printed=false")
            return 2
        if args.complete:
            rc, _status = complete_request_token_flow(
                cfg=cfg,
                request_token=request_token,
                env_file=env_file,
                no_store=bool(args.no_store),
            )
            return rc
        rc, status = exchange_and_store(
            cfg=cfg,
            request_token=request_token,
            env_file=env_file,
            no_store=bool(args.no_store),
            output=sys.stdout,
        )
        return rc if status else 2

    return run_renew_flow(
        cfg=cfg,
        env_file=env_file,
        options=options,
        mode=args.mode,
        paste_redirect=bool(args.paste_redirect),
    )


if __name__ == "__main__":
    raise SystemExit(main())
