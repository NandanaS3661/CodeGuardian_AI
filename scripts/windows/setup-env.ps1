<#
.SYNOPSIS  Create codeguardian-monitoring\.env for LOCAL development and fill every CHANGE_ME with a random secret.
           GRAFANA_ADMIN_PASSWORD is set to "Grafana_password" (local only - change it before Azure).
.EXAMPLE   .\codeguardian-monitoring\scripts\windows\setup-env.ps1
#>
. "$PSScriptRoot\common.ps1"
Assert-InsideProject
Write-Step "Preparing $EnvFile"
if (-not (Test-Path $EnvFile)) {
    Copy-Item (Join-Path $MonDir ".env.example") $EnvFile
    Write-Ok "Created .env from .env.example"
}
$lines = Get-Content $EnvFile
$out = foreach ($l in $lines) {
    if ($l -match '^([A-Z_]+)=CHANGE_ME') {
        $key = $Matches[1]
        if ($key -eq "GRAFANA_ADMIN_PASSWORD") { "GRAFANA_ADMIN_PASSWORD=Grafana_password"; Write-Ok "GRAFANA_ADMIN_PASSWORD = local dev value"; continue }
        $len = if ($key -eq "KIBANA_ENCRYPTION_KEY") { 40 } else { 24 }
        $chars = (48..57) + (65..90) + (97..122)
        $val = -join (1..$len | ForEach-Object { [char]($chars | Get-Random) })
        Write-Ok "generated $key"
        "$key=$val"
    } else { $l }
}
# Docker Desktop: the docker0 bridge IP differs from Linux; let node-exporter listen inside the Docker VM.
$out = $out -replace '^NODE_EXPORTER_LISTEN_ADDRESS=.*$', 'NODE_EXPORTER_LISTEN_ADDRESS=0.0.0.0:9100'
Set-Content -Path $EnvFile -Value $out -Encoding ascii
Write-Host ""
Write-Host "Logins (local):" -ForegroundColor Cyan
Write-Host "  Grafana  http://localhost:3000  user admin    password Grafana_password"
Write-Host "  Kibana   http://localhost:5601  user elastic  password = ELASTIC_PASSWORD in $EnvFile"
Write-Host "Optional Slack: add  SLACK_WEBHOOK_URL=https://hooks.slack.com/services/...  to $EnvFile (see docs\slack-alerts.md)"
Write-Warn "If Grafana already ran before with another password, see docs\troubleshooting.md 'Grafana login'."
