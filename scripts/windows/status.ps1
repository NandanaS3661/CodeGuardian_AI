<#
.SYNOPSIS  Container status, health, endpoints and Prometheus targets.
#>
. "$PSScriptRoot\common.ps1"
Assert-InsideProject
Write-Step "Containers"
Write-Host "  (es-setup, kibana-setup, metricbeat-setup, metricbeat-dashboards, otel-python-init: Exited (0) is correct)"
Invoke-Compose ps --format "table {{.Service}}`t{{.State}}`t{{.Health}}`t{{.Status}}"
Write-Step "Endpoints"
$checks = @{ "Grafana" = "http://127.0.0.1:3000/api/health"; "Prometheus" = "http://127.0.0.1:9090/-/ready";
             "Alertmanager" = "http://127.0.0.1:9093/-/ready"; "Kibana" = "http://127.0.0.1:5601/login" }
foreach ($k in $checks.Keys) {
    try { Invoke-WebRequest -UseBasicParsing -TimeoutSec 5 $checks[$k] | Out-Null; Write-Ok "$k  $($checks[$k])" }
    catch { Write-Bad "$k  $($checks[$k])" }
}
Write-Step "Prometheus targets"
try {
    $t = (Invoke-RestMethod "http://127.0.0.1:9090/api/v1/targets?state=active" -TimeoutSec 10).data.activeTargets
    foreach ($x in ($t | Sort-Object { $_.labels.job })) {
        if ($x.health -eq "up") { Write-Ok ("{0,-22} {1}" -f $x.labels.job, $x.scrapeUrl) }
        else { Write-Bad ("{0,-22} {1}  <- {2}" -f $x.labels.job, $x.scrapeUrl, $x.lastError) }
    }
    $up = ($t | Where-Object { $_.health -eq "up" }).Count
    Write-Host "  $up / $($t.Count) targets UP"
} catch { Write-Bad "Prometheus API not reachable" }
