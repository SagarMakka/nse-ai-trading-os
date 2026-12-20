param(
    [string]$Python = "python",
    [string]$OutputName = "ZerodhaDailyAuth"
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Root

& $Python -m pip show pyinstaller *> $null
if ($LASTEXITCODE -ne 0) {
    throw "PyInstaller missing. Install pinned Windows build dependencies first: $Python -m pip install -r ..\..\requirements-windows-build.txt"
}

& $Python -m PyInstaller --clean --noconfirm .\ZerodhaDailyAuth.spec

Write-Host "ZERODHA_WINDOWS_DESKTOP_APP_BUILT"
Write-Host "exe_path: $(Join-Path $Root "dist\$OutputName.exe")"
Write-Host "api_secret_printed=false"
Write-Host "access_token_printed=false"
