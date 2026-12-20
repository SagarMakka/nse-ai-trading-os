param(
    [int]$TimeoutSeconds = 240,
    [string]$HostName = "127.0.0.1",
    [int]$Port = 18765,
    [string]$ExpectedPath = "/zerodha/callback",
    [string]$LoginUrl = "",
    [switch]$CleanBrowser,
    [string]$ServerHost = "",
    [string]$ServerUser = "root",
    [string]$RemoteAuthCommand = "cd /root/nse-trading-engine && source venv/bin/activate && nse-zerodha-auth --request-token-stdin --complete"
)

$ErrorActionPreference = "Stop"

if ($HostName -ne "127.0.0.1") {
    Write-Host "status: ZERODHA_CALLBACK_BIND_REQUIRES_LOOPBACK"
    exit 2
}

function Confirm-Action {
    param([string]$Message)
    $choices = @(
        [System.Management.Automation.Host.ChoiceDescription]::new("&No", "Leave the process alone."),
        [System.Management.Automation.Host.ChoiceDescription]::new("&Yes", "Stop the listed process.")
    )
    return $Host.UI.PromptForChoice("Zerodha auth helper", $Message, $choices, 0) -eq 1
}

function Start-CleanBrowser {
    param([string]$Url)
    if ([string]::IsNullOrWhiteSpace($Url)) {
        Write-Host "clean_browser_profile: login_url_not_supplied"
        return
    }
    $profileDir = Join-Path ([System.IO.Path]::GetTempPath()) ("zerodha-clean-profile-" + [guid]::NewGuid().ToString("N"))
    $browserArgs = @("--user-data-dir=$profileDir", "--no-first-run", "--disable-extensions", "--new-window", $Url)
    $browserCandidates = @(
        "$env:ProgramFiles\Microsoft\Edge\Application\msedge.exe",
        "$env:ProgramFiles(x86)\Microsoft\Edge\Application\msedge.exe",
        "$env:ProgramFiles\Google\Chrome\Application\chrome.exe",
        "$env:ProgramFiles(x86)\Google\Chrome\Application\chrome.exe"
    )
    $browser = $browserCandidates | Where-Object { Test-Path $_ } | Select-Object -First 1
    if ($browser) {
        Start-Process -FilePath $browser -ArgumentList $browserArgs
        Write-Host "clean_browser_profile: $profileDir"
    } else {
        Start-Process $Url
        Write-Host "clean_browser_profile: unavailable_browser_not_found"
    }
}

$existing = Get-NetTCPConnection -LocalPort $Port -ErrorAction SilentlyContinue | Select-Object -First 1
if ($existing) {
    $proc = Get-Process -Id $existing.OwningProcess -ErrorAction SilentlyContinue
    Write-Host "status: ZERODHA_AUTH_PORT_OCCUPIED"
    Write-Host "port_owner_pid: $($existing.OwningProcess)"
    Write-Host "port_owner_process: $($proc.ProcessName)"
    if ($proc -and ($proc.ProcessName -match "Code|node|powershell|pwsh") -and (Confirm-Action "Stop $($proc.ProcessName) pid $($proc.Id) so port $Port can be used?")) {
        Stop-Process -Id $proc.Id -Force
        Start-Sleep -Seconds 1
    } else {
        Write-Host "next_action: free port $Port, change Zerodha redirect URL, or retry manual request_token flow"
        exit 2
    }
}

$prefix = "http://$HostName`:$Port/"
$listener = [System.Net.HttpListener]::new()
$listener.Prefixes.Add($prefix)

Write-Host "ZERODHA_WINDOWS_CALLBACK_LISTENER"
Write-Host "must_run_on_same_machine_as_browser=true"
Write-Host "listen_url: http://$HostName`:$Port$ExpectedPath"
Write-Host "credential_boundary: Enter Zerodha login credentials only on official kite.zerodha.com."
Write-Host "ssh_stdin_exchange=$(-not [string]::IsNullOrWhiteSpace($ServerHost))"

try {
    $listener.Start()
} catch {
    Write-Host "status: ZERODHA_CALLBACK_BIND_FAILED"
    Write-Host "error_type: $($_.Exception.GetType().Name)"
    Write-Host "next_action: close any process already using http://$HostName`:$Port/ and retry"
    exit 2
}

try {
    if ($CleanBrowser) {
        Start-CleanBrowser -Url $LoginUrl
    } elseif (-not [string]::IsNullOrWhiteSpace($LoginUrl)) {
        Start-Process $LoginUrl
    }
    Write-Host "status: ZERODHA_CALLBACK_WAITING"
    if (-not [string]::IsNullOrWhiteSpace($LoginUrl)) {
        Write-Host "login_url: $LoginUrl"
    }
    $async = $listener.BeginGetContext($null, $null)
    if (-not $async.AsyncWaitHandle.WaitOne([TimeSpan]::FromSeconds([Math]::Max(1, $TimeoutSeconds)))) {
        Write-Host "status: ZERODHA_CALLBACK_TIMEOUT"
        Write-Host "diagnosis: ZERODHA_AUTHORIZE_NO_REDIRECT"
        Write-Host "request_token_present=false"
        Write-Host "next_action: retry clean browser or manual request_token fallback"
        exit 2
    }

    $context = $listener.EndGetContext($async)
    $request = $context.Request
    $response = $context.Response
    $pathOk = ($request.Url.AbsolutePath -eq $ExpectedPath)
    $requestToken = [string]$request.QueryString["request_token"]

    if ($pathOk -and -not [string]::IsNullOrWhiteSpace($requestToken)) {
        $body = "Zerodha request token captured. Return to PowerShell for final status.`n"
        $statusCode = 200
        Write-Host "status: ZERODHA_CALLBACK_TOKEN_READY"
        Write-Host "request_token_present=true"
        if ([string]::IsNullOrWhiteSpace($ServerHost)) {
            Write-Host "server_exchange_configured=false"
            Write-Host "server_command: nse-zerodha-auth --request-token-stdin --complete"
        } else {
            Write-Host "server_exchange_configured=true"
            Write-Host "server_command: ssh stdin to nse-zerodha-auth --request-token-stdin --complete"
        }
    } else {
        $body = "Zerodha callback received, but request_token was missing. Return to PowerShell.`n"
        $statusCode = 400
        Write-Host "status: ZERODHA_CALLBACK_REQUEST_TOKEN_MISSING"
        Write-Host "diagnosis: ZERODHA_AUTHORIZE_NO_REDIRECT"
        Write-Host "path_ok=$($pathOk.ToString().ToLowerInvariant())"
        Write-Host "request_token_present=false"
    }

    $bytes = [System.Text.Encoding]::UTF8.GetBytes($body)
    $response.StatusCode = $statusCode
    $response.ContentType = "text/plain; charset=utf-8"
    $response.ContentLength64 = $bytes.Length
    $response.OutputStream.Write($bytes, 0, $bytes.Length)
    $response.OutputStream.Close()
    if ($statusCode -eq 200) {
        if (-not [string]::IsNullOrWhiteSpace($ServerHost)) {
            $sshTarget = "$ServerUser@$ServerHost"
            Write-Host "server_exchange: ssh_stdin"
            Write-Host "ssh_target: $sshTarget"
            $serverOutput = $requestToken | ssh $sshTarget $RemoteAuthCommand 2>&1
            $sshExit = $LASTEXITCODE
            $serverText = ($serverOutput | Out-String)
            if (-not [string]::IsNullOrWhiteSpace($serverText)) {
                Write-Host $serverText.TrimEnd()
            }
            if ($sshExit -eq 0 -and $serverText -match "ZERODHA_BACKUP_READY") {
                Write-Host "SUCCESS: ZERODHA_BACKUP_READY"
                exit 0
            }
            Write-Host "FAIL: ZERODHA_BACKUP_NOT_READY"
            exit 2
        }
        exit 0
    }
    exit 2
} finally {
    if ($listener.IsListening) {
        $listener.Stop()
    }
    $listener.Close()
}
