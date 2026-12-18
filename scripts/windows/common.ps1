# Shared helpers for the CodeGuardian monitoring PowerShell scripts (Windows + Docker Desktop).
# "Continue": native tools (docker, python) write progress to stderr, which "Stop" would treat as fatal
# in Windows PowerShell 5.1. Failures are detected through $LASTEXITCODE and explicit throws instead.
$ErrorActionPreference = "Continue"
$script:MonDir  = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
$script:RepoDir = (Resolve-Path (Join-Path $MonDir "..")).Path
$script:EnvFile = Join-Path $MonDir ".env"

function Write-Ok($m)   { Write-Host "  [OK]   $m" -ForegroundColor Green }
function Write-Warn($m) { Write-Host "  [WARN] $m" -ForegroundColor Yellow }
function Write-Bad($m)  { Write-Host "  [FAIL] $m" -ForegroundColor Red }
function Write-Step($m) { Write-Host ""; Write-Host "==> $m" -ForegroundColor Cyan }

function Get-EnvValue([string]$Key, [string]$Default = "") {
    if (Test-Path $EnvFile) {
        $line = Get-Content $EnvFile | Where-Object { $_ -match "^$Key=" } | Select-Object -Last 1
        if ($line) { return ($line -replace "^$Key=", "").Trim('"') }
    }
    return $Default
}

function Invoke-Compose {
    # Runs "docker compose" in the repo root so docker-compose.yml + docker-compose.override.yml are both used.
    $profiles = Get-EnvValue "COMPOSE_PROFILES"
    Push-Location $RepoDir
    try {
        if ($profiles) { $env:COMPOSE_PROFILES = $profiles }
        & docker compose @args
        if ($LASTEXITCODE -ne 0) { throw "docker compose $args failed (exit $LASTEXITCODE)" }
    } finally { Pop-Location }
}

function Get-Python {
    foreach ($c in @("python", "py")) {
        if (Get-Command $c -ErrorAction SilentlyContinue) { return $c }
    }
    throw "Python 3 not found. Install it from https://www.python.org/downloads/ (tick 'Add python.exe to PATH')."
}

function Invoke-PromQuery([string]$Expr) {
    $port = Get-EnvValue "PROMETHEUS_PORT" "9090"
    $uri = "http://127.0.0.1:$port/api/v1/query?query=" + [uri]::EscapeDataString($Expr)
    try { return (Invoke-RestMethod -Uri $uri -TimeoutSec 10).data.result } catch { return $null }
}

function Assert-InsideProject {
    # codeguardian-monitoring must sit INSIDE the CodeGuardian AI project folder (next to its docker-compose.yml).
    $appCompose = Join-Path $RepoDir "docker-compose.yml"
    $ok = (Test-Path $appCompose) -and -not (Select-String -Path $appCompose -Pattern "cg.monitoring.component" -Quiet)
    if (-not $ok) {
        Write-Bad "codeguardian-monitoring is not inside your CodeGuardian AI project."
        Write-Host "  This copy is at:   $MonDir"
        Write-Host "  Its parent folder: $RepoDir  (has no CodeGuardian docker-compose.yml)"
        Write-Host "  Put the folder inside your project (the folder with apps, services, packages, docker-compose.yml)"
        Write-Host "  and run the script from there. See docs\windows-local-guide.md step 1."
        throw "Wrong location for codeguardian-monitoring"
    }
}
