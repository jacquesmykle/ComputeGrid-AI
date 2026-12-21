<#
.SYNOPSIS
    Starts the ComputeGrid AI local Windows development lab.
    Supports both:
      - `-Topology local_native` (legacy single-host: Master :8000 + 10 direct agents)
      - `-Topology two_site_demo` (Master :8000 + Site A Gateway :8101 + Site B Gateway :8102 + 20 site-scoped agents)

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File .\scripts\start_native_lab.ps1 -Topology two_site_demo
#>

param(
    [int]$Port = 8000,
    [string]$BindHost = "127.0.0.1",
    [ValidateSet("local_native", "two_site_demo")]
    [string]$Topology = "local_native",
    [ValidateSet("enforced", "lab_demo")]
    [string]$AuthMode = "enforced",
    [switch]$Wait
)

$ErrorActionPreference = "Stop"
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$PythonExe = Join-Path $RepoRoot ".venv\Scripts\python.exe"
$PidFile = Join-Path $RepoRoot ".lab_pids.json"
$LogDir = Join-Path $RepoRoot "logs"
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

function New-RandomToken {
    $bytes = New-Object byte[] 16
    [System.Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
    return ([System.BitConverter]::ToString($bytes) -replace "-", "").ToLowerInvariant()
}

$env:PYTHONPATH = $RepoRoot
$env:DEPLOYMENT_TOPOLOGY = $Topology
$env:MODEL_CACHE_DIR = $ModelCache
$env:AUTH_MODE = $AuthMode
$env:ALLOW_REAL_OS_SLEEP = "false"
$env:ALLOW_REAL_OS_SHUTDOWN = "false"
$env:LAB_INJECTORS_ENABLED = "true"

# Ephemeral local machine tokens if not already set in environment
if (-not $env:AUTH_SECRET_KEY) { $env:AUTH_SECRET_KEY = (New-RandomToken) + (New-RandomToken) }
$SiteAToken = if ($env:SITE_A_GATEWAY_TOKEN) { $env:SITE_A_GATEWAY_TOKEN } else { New-RandomToken }
$SiteBToken = if ($env:SITE_B_GATEWAY_TOKEN) { $env:SITE_B_GATEWAY_TOKEN } else { New-RandomToken }
$EndpointToken = if ($env:ENDPOINT_TOKEN) { $env:ENDPOINT_TOKEN } else { New-RandomToken }
$env:GATEWAY_TOKENS_JSON = "{`"SITE-A`":`"$SiteAToken`",`"SITE-B`":`"$SiteBToken`"}"
$env:ENDPOINT_TOKEN = $EndpointToken

if ($AuthMode -eq "enforced" -and (-not $env:ADMIN_PASSWORD)) {
    $env:VIEWER_PASSWORD = if ($env:VIEWER_PASSWORD) { $env:VIEWER_PASSWORD } else { New-RandomToken }
    $env:OPERATOR_PASSWORD = if ($env:OPERATOR_PASSWORD) { $env:OPERATOR_PASSWORD } else { New-RandomToken }
    $env:ADMIN_PASSWORD = New-RandomToken
    Write-Host "Generated ephemeral local lab credentials for this run:" -ForegroundColor Yellow
    Write-Host "  viewer   / $($env:VIEWER_PASSWORD)" -ForegroundColor Gray
    Write-Host "  operator / $($env:OPERATOR_PASSWORD)" -ForegroundColor Gray
    Write-Host "  admin    / $($env:ADMIN_PASSWORD)" -ForegroundColor Gray
}

Write-Host "Starting ComputeGrid AI Master ($Topology, AUTH_MODE=$AuthMode) on http://${BindHost}:$Port ..." -ForegroundColor Cyan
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
    topology   = $Topology
    port       = $Port
    backend    = $BackendProc.Id
    gateways   = @{}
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

if ($Topology -eq "two_site_demo") {
    $InvPath = Join-Path $RepoRoot "config\two_site_inventory.json"
    $Inv = Get-Content -Path $InvPath -Raw -Encoding UTF8 | ConvertFrom-Json

    # Launch Site A Gateway (:8101) & Site B Gateway (:8102)
    $GwSpecs = @(
        @{ SiteId = "SITE-A"; NameHe = "אתר א׳"; Port = 8101; Token = $SiteAToken },
        @{ SiteId = "SITE-B"; NameHe = "אתר ב׳"; Port = 8102; Token = $SiteBToken }
    )
    foreach ($gw in $GwSpecs) {
        $env:SITE_ID = $gw.SiteId
        $env:SITE_DISPLAY_NAME_HE = $gw.NameHe
        $env:GATEWAY_PORT = "$($gw.Port)"
        $env:MASTER_URL = "http://127.0.0.1:$Port"
        $env:GATEWAY_TOKEN = $gw.Token
        $env:MAX_SITE_POWER_WATTS = "800"
        $env:INVENTORY_PATH = $InvPath
        $gOut = Join-Path $LogDir "gateway_$($gw.SiteId).stdout.log"
        $gErr = Join-Path $LogDir "gateway_$($gw.SiteId).stderr.log"
        $gProc = Start-Process -FilePath $PythonExe `
            -ArgumentList "-m", "site_gateway.main" `
            -WorkingDirectory $RepoRoot `
            -RedirectStandardOutput $gOut `
            -RedirectStandardError $gErr `
            -WindowStyle Hidden `
            -PassThru
        $Pids.gateways[$gw.SiteId] = $gProc.Id
    }

    # Wait for both gateways to respond on /healthz
    foreach ($gw in $GwSpecs) {
        for ($j = 0; $j -lt 30; $j++) {
            Start-Sleep -Milliseconds 300
            try {
                $gr = Invoke-RestMethod -Uri "http://127.0.0.1:$($gw.Port)/healthz" -TimeoutSec 2
                if ($gr.status -eq "ok") { break }
            } catch {
                # waiting
            }
        }
    }

    Write-Host "Gateways SITE-A (:8101) & SITE-B (:8102) online! Launching $($Inv.nodes.Count) site-scoped endpoint agents..." -ForegroundColor Green
    $env:LAB_NODES_PATH = $InvPath
    foreach ($node in $Inv.nodes) {
        $nid = $node.node_id
        $sid = $node.site_id
        $gwPort = if ($sid -eq "SITE-A") { 8101 } else { 8102 }
        $aOut = Join-Path $LogDir "agent_$nid.stdout.log"
        $aErr = Join-Path $LogDir "agent_$nid.stderr.log"
        $proc = Start-Process -FilePath $PythonExe `
            -ArgumentList "-m", "endpoint_agent.agent", "--node-id", $nid, "--site-id", $sid, "--gateway-url", "http://127.0.0.1:$gwPort", "--model-cache", $ModelCache, "--config", $InvPath `
            -WorkingDirectory $RepoRoot `
            -RedirectStandardOutput $aOut `
            -RedirectStandardError $aErr `
            -WindowStyle Hidden `
            -PassThru
        $Pids.agents[$nid] = $proc.Id
        Start-Sleep -Milliseconds 120
    }
} else {
    $ConfigPath = Join-Path $RepoRoot "config\lab_nodes.json"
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
}

$Pids | ConvertTo-Json -Depth 4 | Set-Content -Path $PidFile -Encoding UTF8

Write-Host ""
Write-Host "==========================================================" -ForegroundColor Green
Write-Host " ComputeGrid AI Local Lab ($Topology) is RUNNING!" -ForegroundColor Green
Write-Host " Dashboard URL : http://127.0.0.1:$Port" -ForegroundColor White
Write-Host " Backend PID   : $($BackendProc.Id)" -ForegroundColor Gray
Write-Host " Logs Folder   : $LogDir" -ForegroundColor Gray
Write-Host " Stop Command  : powershell -ExecutionPolicy Bypass -File .\scripts\stop_native_lab.ps1" -ForegroundColor Yellow
Write-Host "==========================================================" -ForegroundColor Green

if ($Wait) {
    try {
        Wait-Process -Id $BackendProc.Id
    } finally {
        & (Join-Path $PSScriptRoot "stop_native_lab.ps1")
    }
}
