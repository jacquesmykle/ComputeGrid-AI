<#
.SYNOPSIS
    Cleanly stops all local ComputeGrid AI backend, site_gateway, and endpoint_agent processes.

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File .\scripts\stop_native_lab.ps1
#>

$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$PidFile = Join-Path $RepoRoot ".lab_pids.json"

if (-not (Test-Path $PidFile)) {
    Write-Host "No active .lab_pids.json found. Nothing to stop." -ForegroundColor Yellow
    exit 0
}

$Data = Get-Content -Path $PidFile -Raw -Encoding UTF8 | ConvertFrom-Json

if ($Data.agents) {
    foreach ($prop in $Data.agents.PSObject.Properties) {
        $procId = [int]$prop.Value
        if ($procId -gt 0) {
            Stop-Process -Id $procId -Force -ErrorAction SilentlyContinue
        }
    }
}

if ($Data.gateways) {
    foreach ($prop in $Data.gateways.PSObject.Properties) {
        $procId = [int]$prop.Value
        if ($procId -gt 0) {
            Stop-Process -Id $procId -Force -ErrorAction SilentlyContinue
        }
    }
}

if ($Data.backend) {
    $backendId = [int]$Data.backend
    if ($backendId -gt 0) {
        Stop-Process -Id $backendId -Force -ErrorAction SilentlyContinue
    }
}

Remove-Item -Path $PidFile -Force -ErrorAction SilentlyContinue
Write-Host "ComputeGrid AI local lab stopped cleanly." -ForegroundColor Green
