<#
.SYNOPSIS
    Starts the complete ComputeGrid AI local Windows development lab:
    FastAPI Control Plane (:8000) + 10 native Python endpoint_agent workers (WS-01..WS-10).

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File .\scripts\start_native_lab.ps1
#>

param(
    [int]$Port = 8000,
    [string]$BindHost = "0.0.0.0",
    [switch]$Wait
)

$ErrorActionPreference = "Stop"
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$PythonExe = Join-Path $RepoRoot ".venv\Scripts\python.exe"
$PidFile = Join-Path $RepoRoot ".lab_pids.json"
$LogDir = Join-Path $RepoRoot "logs"
$ConfigPath = Join-Path $RepoRoot "config\lab_nodes.json"
$ModelCache = Join-Path $RepoRoot "models_cache"

if (-not (Test-Path $PythonExe)) {
    Write-Error "Virtual environment not found at $PythonExe. Create it first with: python -m venv .venv"
    exit 1
}

if (Test-Path $PidFile) {
    Write-Host "Stopping existing lab processes first..." -ForegroundColor Yellow
    & (Join-Path $PSScriptRoot "stop_native_lab.ps1")
}

New-Item -ItemType Directory -Force -Path $LogDir | Out-Null

$env:PYTHONPATH = $RepoRoot
$env:DEPLOYMENT_TOPOLOGY = "local_native"
$env:MODEL_CACHE_DIR = $ModelCache

Write-Host "Starting ComputeGrid AI Control Plane on http://localhost:$Port ..." -ForegroundColor Cyan
$BackendOut = Join-Path $LogDir "backend.stdout.log"
$BackendErr = Join-Path $LogDir "backend.stderr.log"

$BackendProc = Start-Process -FilePath $PythonExe `
    -ArgumentList "-m", "uvicorn", "backend.app.main:app", "--host", $BindHost, "--port", "$Port" `
    -WorkingDirectory $RepoRoot `
    -RedirectStandardOutput $BackendOut `
    -RedirectStandardError $BackendErr `
    -WindowStyle Hidden `
    -PassThru

$Pids = @{
    started_at = (Get-Date).ToString("o")
    port       = $Port
    backend    = $BackendProc.Id
    agents     = @{}
}

# Wait for control plane /api/health
$HealthUrl = "http://127.0.0.1:$Port/api/health"
$Ready = $false
for ($i = 0; $i -lt 40; $i++) {
    Start-Sleep -Milliseconds 500
    if ($BackendProc.HasExited) {
        Write-Error "Backend exited prematurely. Check $BackendErr"
        exit 1
    }
    try {
        $resp = Invoke-RestMethod -Uri $HealthUrl -TimeoutSec 2
        if ($resp.status -eq "ok") {
            $Ready = $true
            break
        }
    } catch {
        # keep waiting
    }
}

if (-not $Ready) {
    Stop-Process -Id $BackendProc.Id -Force -ErrorAction SilentlyContinue
    Write-Error "Control plane did not become healthy within 20s. Check $BackendErr"
    exit 1
}

Write-Host "Control plane healthy! Launching 10 endpoint_agent workers (WS-01..WS-10)..." -ForegroundColor Green
$Nodes = Get-Content -Path $ConfigPath -Raw -Encoding UTF8 | ConvertFrom-Json

foreach ($node in $Nodes) {
    $nid = $node.node_id
    $aOut = Join-Path $LogDir "agent_$nid.stdout.log"
    $aErr = Join-Path $LogDir "agent_$nid.stderr.log"
    $proc = Start-Process -FilePath $PythonExe `
        -ArgumentList "-m", "endpoint_agent.agent", "--node-id", $nid, "--controller-url", "http://127.0.0.1:$Port", "--model-cache", $ModelCache `
        -WorkingDirectory $RepoRoot `
        -RedirectStandardOutput $aOut `
        -RedirectStandardError $aErr `
        -WindowStyle Hidden `
        -PassThru
    $Pids.agents[$nid] = $proc.Id
    Start-Sleep -Milliseconds 120
}

$Pids | ConvertTo-Json -Depth 4 | Set-Content -Path $PidFile -Encoding UTF8

Write-Host ""
Write-Host "==========================================================" -ForegroundColor Green
Write-Host " ComputeGrid AI Local Lab is RUNNING!" -ForegroundColor Green
Write-Host " Dashboard URL : http://localhost:$Port" -ForegroundColor White
Write-Host " Backend PID   : $($BackendProc.Id)" -ForegroundColor Gray
Write-Host " Workers       : 10 (WS-01..WS-10)" -ForegroundColor Gray
Write-Host " Logs Folder   : $LogDir" -ForegroundColor Gray
Write-Host " Stop Command  : powershell -ExecutionPolicy Bypass -File .\scripts\stop_native_lab.ps1" -ForegroundColor Yellow
Write-Host "==========================================================" -ForegroundColor Green

if ($Wait) {
    Write-Host "Running in foreground (-Wait). Keeping Control Plane and 10 workers alive..." -ForegroundColor Cyan
    try {
        Wait-Process -Id $BackendProc.Id
    } finally {
        & (Join-Path $PSScriptRoot "stop_native_lab.ps1")
    }
}
