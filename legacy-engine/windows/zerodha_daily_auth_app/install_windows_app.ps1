param(
    [string]$ServerHost = "192.0.2.10",
    [string]$ServerUser = "root",
    [string]$ProjectPath = "/root/nse-trading-engine",
    [int]$Port = 18765,
    [string]$ApiKey = "<ZERODHA_API_KEY>"
)

$ErrorActionPreference = "Stop"

if ($Port -ne 18765) {
    throw "Port must remain 18765 unless Zerodha Developer Console redirect URL is also changed."
}

$SourceDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$InstallDir = Join-Path $env:USERPROFILE "NSE-Zerodha-Auth"
$LogsDir = Join-Path $InstallDir "logs"
$AppSource = Join-Path $SourceDir "zerodha_daily_auth_app.py"
$AppTarget = Join-Path $InstallDir "zerodha_daily_auth_app.py"
$ExeSource = Join-Path $SourceDir "dist\ZerodhaDailyAuth.exe"
$ExeTarget = Join-Path $InstallDir "ZerodhaDailyAuth.exe"
$FallbackSource = Join-Path $SourceDir "zerodha_daily_auth_fallback.ps1"
$FallbackTarget = Join-Path $InstallDir "zerodha_daily_auth_fallback.ps1"
$ConfigPath = Join-Path $InstallDir "config.json"

New-Item -ItemType Directory -Force -Path $InstallDir | Out-Null
New-Item -ItemType Directory -Force -Path $LogsDir | Out-Null

Copy-Item -Force -Path $AppSource -Destination $AppTarget
if (Test-Path $ExeSource) {
    Copy-Item -Force -Path $ExeSource -Destination $ExeTarget
}
if (Test-Path $FallbackSource) {
    Copy-Item -Force -Path $FallbackSource -Destination $FallbackTarget
}

$RemoteCommand = "cd $ProjectPath && source venv/bin/activate && nse-zerodha-auth --request-token-stdin --complete"
$Config = [ordered]@{
    server_host = $ServerHost
    server_user = $ServerUser
    server_project_path = $ProjectPath
    remote_auth_command = $RemoteCommand
    callback_host = "127.0.0.1"
    callback_port = 18765
    callback_path = "/zerodha/callback"
    api_key = $ApiKey
    browser = "auto"
    timeout_seconds = 240
    auto_stop_code_process = $false
    auto_stop_stale_helper = $true
    debug = $false
}
$NoBomUtf8 = New-Object System.Text.UTF8Encoding $false
$ConfigJson = $Config | ConvertTo-Json -Depth 4
[System.IO.File]::WriteAllText($ConfigPath, $ConfigJson, $NoBomUtf8)

$Pythonw = (Get-Command pythonw.exe -ErrorAction SilentlyContinue).Source
$Python = (Get-Command python.exe -ErrorAction SilentlyContinue).Source
$TargetPath = $ExeTarget
$Arguments = ""
$Icon = $ExeTarget
if (-not (Test-Path $ExeTarget)) {
    $TargetPath = if ($Pythonw) { $Pythonw } else { $Python }
    if (-not $TargetPath) {
        throw "Python not found and packaged ZerodhaDailyAuth.exe is unavailable."
    }
    $Arguments = "`"$AppTarget`""
    $Icon = $TargetPath
}

$Shell = New-Object -ComObject WScript.Shell
$DesktopPath = [Environment]::GetFolderPath("Desktop")
$ShortcutPath = Join-Path $DesktopPath "Zerodha Daily Auth.lnk"
$Shortcut = $Shell.CreateShortcut($ShortcutPath)
$Shortcut.TargetPath = $TargetPath
$Shortcut.Arguments = $Arguments
$Shortcut.WorkingDirectory = $InstallDir
$Shortcut.IconLocation = "$Icon,0"
$Shortcut.Save()

$StartMenuDir = Join-Path ([Environment]::GetFolderPath("StartMenu")) "Programs\NSE"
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
Write-Host "desktop_shortcut: $ShortcutPath"
Write-Host "start_menu_shortcut: $StartMenuShortcutPath"
Write-Host "callback_url: http://127.0.0.1:18765/zerodha/callback"
Write-Host "script_mode_fallback: $(-not (Test-Path $ExeTarget))"
Write-Host "fallback_helper_path: $(if (Test-Path $FallbackTarget) { $FallbackTarget } else { '-' })"
Write-Host "api_secret_printed=false"
Write-Host "access_token_printed=false"
