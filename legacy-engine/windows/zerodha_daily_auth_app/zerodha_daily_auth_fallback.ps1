Write-Host "ZERODHA_DAILY_AUTH_FALLBACK"
Write-Host "This fallback is only for troubleshooting. Use the Zerodha Daily Auth desktop app first."
Write-Host "To generate the full server-backed fallback helper, run:"
Write-Host "nse-zerodha-auth --emit-windows-helper /tmp/zerodha_daily_auth_fallback.ps1 --server-host 192.0.2.10 --server-user root --port 18765"
Write-Host "api_secret_printed=false"
Write-Host "access_token_printed=false"
exit 2
