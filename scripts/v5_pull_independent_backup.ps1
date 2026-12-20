[CmdletBinding()]
param([switch]$DryRun, [string]$SessionDate)

$ErrorActionPreference = "Stop"
$backupRoot = Join-Path $PSScriptRoot "..\v5-independent-backups"
New-Item -ItemType Directory -Force -Path $backupRoot | Out-Null
$auditLog = Join-Path $backupRoot "backup-audit.jsonl"
function Write-Audit([hashtable]$record) {
    ($record | ConvertTo-Json -Compress -Depth 8) | Add-Content -Encoding UTF8 -Path $auditLog
}
Write-Audit @{ kind = "BACKUP_ATTEMPT"; utc = (Get-Date).ToUniversalTime().ToString("o"); task = "NSE-V5-Independent-Backup" }

try {
    $mutex = New-Object System.Threading.Mutex($false, "Local\NseV5IndependentBackup")
    if (-not $mutex.WaitOne(0)) {
        Write-Audit @{ kind = "BACKUP_SKIPPED_ACTIVE_INSTANCE"; utc = (Get-Date).ToUniversalTime().ToString("o") }
        exit 0
    }
} catch {
    Write-Audit @{ kind = "BACKUP_MUTEX_FAILURE"; utc = (Get-Date).ToUniversalTime().ToString("o"); error = $_.Exception.Message }
    throw
}

function Invoke-V5IndependentBackup {
$remoteSessions = @(ssh -o BatchMode=yes nse-vps "find /var/lib/nse-v5/prospective -path '*/canonical-v2/FINALIZED' -printf '%h\n' | sed 's#/canonical-v2$##' | sort -u")
if (-not $remoteSessions) {
    Write-Audit @{ kind = "BACKUP_NO_FINALIZED_SESSION"; utc = (Get-Date).ToUniversalTime().ToString("o"); next_retry = (Get-Date).AddMinutes(30).ToUniversalTime().ToString("o") }
    exit 0
}

foreach ($remoteSession in $remoteSessions) {
    $remoteSession = $remoteSession.Trim()
    if (-not $remoteSession) { continue }
    $date = Split-Path $remoteSession -Leaf
    if ($SessionDate -and $date -ne $SessionDate) { continue }
    if ($DryRun) { Write-Output "WOULD_BACKUP=$remoteSession"; continue }
    $attemptId = [guid]::NewGuid().ToString("N")
    $staging = Join-Path $backupRoot "$date.staging-$attemptId"
    $destination = Join-Path $backupRoot $date
    try {
        New-Item -ItemType Directory -Force -Path $staging | Out-Null
        scp -q -r "nse-vps:$remoteSession/." $staging
        if ($LASTEXITCODE -ne 0) { throw "backup copy failed: $remoteSession" }

        $hashCommand = "cd '$remoteSession' && find . -type f ! -name BACKUP_VERIFIED_WINDOWS ! -path './canonical-v2/STAGING_PRUNED.json' -print0 | sort -z | xargs -0 sha256sum"
        $hashLines = @(ssh -o BatchMode=yes nse-vps $hashCommand)
        if (-not $hashLines) { throw "remote hash manifest missing" }
        $hashLines | Set-Content -Encoding ascii (Join-Path $staging "remote-sha256sums.txt")
        foreach ($line in $hashLines) {
            if ($line -notmatch '^([0-9a-fA-F]{64})  \.\/(.+)$') { throw "invalid remote hash line: $line" }
            $expected = $Matches[1].ToLowerInvariant()
            $relative = $Matches[2] -replace '/', '\'
            $local = Join-Path $staging $relative
            if (-not (Test-Path -LiteralPath $local)) { throw "backup file missing: $relative" }
            $actual = (Get-FileHash -Algorithm SHA256 -LiteralPath $local).Hash.ToLowerInvariant()
            if ($actual -ne $expected) { throw "backup hash mismatch: $relative" }
        }

        $authority = Join-Path $staging "authority"
        New-Item -ItemType Directory -Force -Path $authority | Out-Null
        $authoritySpecs = @(
            @{ remote = "/root/nse-v5-release/config/v5_microstructure_program.json"; name = "v5_microstructure_program.json" },
            @{ remote = "/root/nse-v5-release/config/cp5_universe_v1.json"; name = "cp5_universe_v1.json" }
        )
        foreach ($spec in $authoritySpecs) {
            scp -q "nse-vps:$($spec.remote)" (Join-Path $authority $spec.name)
            if ($LASTEXITCODE -ne 0) { throw "authority snapshot copy failed: $($spec.remote)" }
            $sourceHash = (ssh -o BatchMode=yes nse-vps "sha256sum '$($spec.remote)'").Split()[0].ToLowerInvariant()
            $destinationHash = (Get-FileHash -Algorithm SHA256 -LiteralPath (Join-Path $authority $spec.name)).Hash.ToLowerInvariant()
            if ($sourceHash -ne $destinationHash) { throw "authority hash mismatch: $($spec.name)" }
        }

        $canonicalManifest = Join-Path $staging "canonical-v2\manifest.json"
        $canonicalArchive = Join-Path $staging "canonical-v2\events.jsonl.gz"
        $qa = Get-ChildItem -Path $staging -Recurse -Filter "daily_qa.json" -File | Select-Object -First 1
        $rawArchive = Get-ChildItem -Path $staging -Recurse -Filter "frames.jsonl.gz" -File | Select-Object -First 1
        if (-not (Test-Path -LiteralPath $canonicalManifest)) { throw "backup canonical manifest missing" }
        if (-not (Test-Path -LiteralPath $canonicalArchive)) { throw "backup canonical archive missing" }
        if (-not $qa) { throw "backup daily QA missing" }
        if (-not $rawArchive) { throw "backup raw archive missing" }
        $manifestObject = Get-Content -Raw -LiteralPath $canonicalManifest | ConvertFrom-Json
        if ($manifestObject.parser_version -ne "v5-dhan-parser-2" -or $manifestObject.schema_version -ne "v5-raw-normalized-2") {
            throw "backup parser/schema linkage mismatch"
        }
        $restore = Join-Path $staging "restore-drill"
        New-Item -ItemType Directory -Force -Path $restore | Out-Null
        Add-Type -AssemblyName System.IO.Compression.FileSystem
        $restoredCanonical = Join-Path $restore "events.jsonl"
        $inStream = [System.IO.File]::OpenRead($canonicalArchive)
        $gzip = New-Object System.IO.Compression.GzipStream($inStream, ([System.IO.Compression.CompressionMode]::Decompress))
        $outStream = [System.IO.File]::Create($restoredCanonical)
        try { $gzip.CopyTo($outStream) } finally { $outStream.Dispose(); $gzip.Dispose(); $inStream.Dispose() }
        $restoredHash = (Get-FileHash -Algorithm SHA256 -LiteralPath $restoredCanonical).Hash.ToLowerInvariant()
        if ($restoredHash -ne $manifestObject.normalized_storage.roundtrip_sha256.ToLowerInvariant()) { throw "canonical restore hash mismatch" }
        $rawRestore = Join-Path $restore "frames.jsonl"
        $inStream = [System.IO.File]::OpenRead($rawArchive.FullName)
        $gzip = New-Object System.IO.Compression.GzipStream($inStream, ([System.IO.Compression.CompressionMode]::Decompress))
        $outStream = [System.IO.File]::Create($rawRestore)
        try { $gzip.CopyTo($outStream) } finally { $outStream.Dispose(); $gzip.Dispose(); $inStream.Dispose() }
        if ((Get-Item -LiteralPath $rawRestore).Length -le 0) { throw "raw restore was empty" }
        "PASS" | Set-Content -Encoding ascii (Join-Path $staging "RESTORE_DRILL")
        [System.IO.Directory]::Delete($restore, $true)

        $manifestHash = (Get-FileHash -Algorithm SHA256 -LiteralPath (Join-Path $staging "remote-sha256sums.txt")).Hash.ToLowerInvariant()
        if (Test-Path -LiteralPath $destination) {
            Move-Item -LiteralPath $destination -Destination (Join-Path $backupRoot "$date.failed-$attemptId")
        }
        Move-Item -LiteralPath $staging -Destination $destination

        $verification = @{ kind = "V5_BACKUP_VERIFIED"; session = $date; manifest_sha256 = $manifestHash; utc = (Get-Date).ToUniversalTime().ToString("o") } | ConvertTo-Json -Compress
        $encoded = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($verification))
        ssh -o BatchMode=yes nse-vps "printf '%s' '$encoded' | base64 -d > '$remoteSession/BACKUP_VERIFIED_WINDOWS'"
        if ($LASTEXITCODE -ne 0) { throw "remote backup marker failed" }
        ssh -o BatchMode=yes nse-vps "/root/nse-engine-v2-release/.venv/bin/python /root/nse-v5-release/scripts/v5_prune_verified_staging.py '$date'"
        if ($LASTEXITCODE -ne 0) { throw "verified staging prune failed" }
        Write-Audit @{ kind = "BACKUP_SUCCESS"; utc = (Get-Date).ToUniversalTime().ToString("o"); session = $date; manifest_sha256 = $manifestHash; last_successful_backup = (Get-Date).ToUniversalTime().ToString("o") }
    } catch {
        Write-Audit @{ kind = "BACKUP_FAILURE"; utc = (Get-Date).ToUniversalTime().ToString("o"); session = $date; error = $_.Exception.Message; next_retry = (Get-Date).AddMinutes(30).ToUniversalTime().ToString("o"); staging = $staging }
        throw
    }
}
}

try {
    Invoke-V5IndependentBackup
} finally {
    $mutex.ReleaseMutex()
    $mutex.Dispose()
}
