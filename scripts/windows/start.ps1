<#
.SYNOPSIS  Build and start CodeGuardian AI + Prometheus/Grafana + ELK + Tempo locally (Docker Desktop).
.EXAMPLE   .\codeguardian-monitoring\scripts\windows\start.ps1
           .\codeguardian-monitoring\scripts\windows\start.ps1 -NoBuild
#>
param([switch]$NoBuild)
. "$PSScriptRoot\common.ps1"
Assert-InsideProject
$py = Get-Python

Write-Step "Pre-flight"
& docker info *> $null; if ($LASTEXITCODE -ne 0) { throw "Docker Desktop is not running. Start it and wait until it says 'Engine running'." }
if (-not (Test-Path $EnvFile)) { throw "Missing .env - run .\codeguardian-monitoring\scripts\windows\setup-env.ps1 first." }
foreach ($k in "GRAFANA_ADMIN_PASSWORD","ELASTIC_PASSWORD","KIBANA_SYSTEM_PASSWORD","LOGSTASH_INTERNAL_PASSWORD","GRAFANA_ES_PASSWORD","ES_EXPORTER_PASSWORD","KIBANA_ENCRYPTION_KEY","METRICBEAT_INTERNAL_PASSWORD") {
    $v = Get-EnvValue $k
    if (-not $v -or $v -like "CHANGE_ME*") { throw "$k not set in .env - run setup-env.ps1" }
}
& $py -c "import yaml" 2>$null
if ($LASTEXITCODE -ne 0) { Write-Step "Installing PyYAML for the discovery script"; & $py -m pip install --user pyyaml }
Write-Ok "Docker and .env OK"

Write-Step "Discovering services from your docker-compose.yml"
$inv = Join-Path $MonDir "config\services.yml"
if (-not (Test-Path $inv)) { & $py (Join-Path $MonDir "scripts\discover_services.py"); Write-Warn "Review $inv (ports, scrape/tracing)." }
# Write docker-compose.override.yml FIRST so Compose loads codeguardian-monitoring\.env (an old override
# from an earlier version would otherwise make every password look blank). Re-run after the build so
# tracing can read the built images' PYTHONPATH.
& $py (Join-Path $MonDir "scripts\discover_services.py") --apply
if ($LASTEXITCODE -ne 0) { throw "Service discovery failed - see the message above." }
if (-not $NoBuild) { Write-Step "Building application images"; Invoke-Compose build }
& $py (Join-Path $MonDir "scripts\discover_services.py") --apply
if ($LASTEXITCODE -ne 0) { throw "Service discovery failed - see the message above." }
& $py (Join-Path $MonDir "scripts\build_llm_pricing_rules.py")
if ((Get-EnvValue "SLACK_WEBHOOK_URL") -or (Get-EnvValue "ALERT_SLACK_WEBHOOK_URL")) {
    Write-Step "Configuring Slack notifications"; & $py (Join-Path $MonDir "scripts\configure_alerting.py")
}

Write-Step "Validating configuration"
Invoke-Compose config --quiet; Write-Ok "docker compose config is valid"
$promImg = "prom/prometheus:" + (Get-EnvValue "PROMETHEUS_VERSION" "v3.16.0")
& docker run --rm -v "${MonDir}\prometheus:/etc/prometheus:ro" --entrypoint promtool $promImg check config /etc/prometheus/prometheus.yml
if ($LASTEXITCODE -eq 0) { Write-Ok "promtool check config" } else { throw "Prometheus configuration invalid" }

Write-Step "Starting everything (first start pulls images and can take 5-10 minutes)"
if ($NoBuild) { Invoke-Compose up -d --remove-orphans } else { Invoke-Compose up -d --build --remove-orphans }

Write-Step "Waiting for Grafana and Kibana"
for ($i = 0; $i -lt 60; $i++) {
    try { Invoke-WebRequest -UseBasicParsing -TimeoutSec 3 "http://127.0.0.1:3000/api/health" | Out-Null; Write-Ok "Grafana up"; break } catch { Start-Sleep 5 }
}
for ($i = 0; $i -lt 60; $i++) {
    try { Invoke-WebRequest -UseBasicParsing -TimeoutSec 3 "http://127.0.0.1:5601/login" | Out-Null; Write-Ok "Kibana up"; break } catch { Start-Sleep 5 }
}
Write-Host ""
Write-Host "Open:" -ForegroundColor Cyan
Write-Host "  Grafana     http://localhost:3000   (admin / your GRAFANA_ADMIN_PASSWORD)"
Write-Host "  Kibana      http://localhost:5601   (elastic / ELASTIC_PASSWORD from .env)"
Write-Host "  Prometheus  http://localhost:9090/targets"
Write-Host "  Alertmanager http://localhost:9093"
Write-Host "Next: .\codeguardian-monitoring\scripts\windows\status.ps1   then   verify.ps1"
