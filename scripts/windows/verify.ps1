<#
.SYNOPSIS  Prove that REAL data flows: VM/container metrics, your codeguardian_* metrics, logs in Elasticsearch, traces in Tempo.
           Generate some activity first (run a scan / call the orchestrator), then run this.
#>
. "$PSScriptRoot\common.ps1"
Assert-InsideProject
function Show([string]$Label, [string]$Expr, [switch]$Optional) {
    $r = Invoke-PromQuery $Expr
    if ($r -and $r.Count -gt 0) {
        $vals = ($r | Select-Object -First 6 | ForEach-Object {
            $n = $_.metric.service; if (-not $n) { $n = $_.metric.agent }; if (-not $n) { $n = $_.metric.name }
            if (-not $n) { $n = $_.metric.gen_ai_request_model }
            "{0}={1:N3}" -f $n, [double]$_.value[1] }) -join ", "
        Write-Ok ("{0,-34} {1}" -f $Label, $vals)
    } elseif ($Optional) { Write-Warn ("{0,-34} no data yet (needs real activity)" -f $Label) }
    else { Write-Bad ("{0,-34} NO DATA" -f $Label) }
}
Write-Step "Infrastructure"
Show "CPU %" '100*(1-avg(rate(node_cpu_seconds_total{mode="idle"}[2m])))' -Optional
Show "Memory %" '100*(1-node_memory_MemAvailable_bytes/node_memory_MemTotal_bytes)' -Optional
Show "Containers reporting (cAdvisor)" 'count(container_last_seen{name!=""})'
Show "Container network RX top" 'topk(3, sum by (name)(rate(container_network_receive_bytes_total{name!=""}[2m])))'
Write-Step "Application metrics"
Show "Service targets UP" 'up{job="codeguardian-apps"}'
Show "codeguardian_http_requests_total" 'sum by (service)(increase(codeguardian_http_requests_total[1h]))' -Optional
Show "codeguardian_agent_tasks_total" 'sum by (agent)(increase(codeguardian_agent_tasks_total[24h]))' -Optional
Show "Agent task duration p95" 'histogram_quantile(0.95, sum by (agent, le)(rate(codeguardian_agent_task_duration_seconds_bucket[1h])))' -Optional
Write-Step "Traces and LLM"
Show "Spans by service (Tempo)" 'sum by (service)(increase(traces_spanmetrics_calls_total[15m]))' -Optional
Show "LLM tokens by model" 'sum by (gen_ai_request_model)(increase(gen_ai_client_token_usage_sum[24h]))' -Optional
Write-Step "Logs in Elasticsearch"
$pw = Get-EnvValue "ELASTIC_PASSWORD"
Push-Location $RepoDir
try {
    $cnt = & docker compose exec -T elasticsearch curl -s -u "elastic:$pw" "http://localhost:9200/codeguardian-logs-*/_count"
    if ($cnt -match '"count":(\d+)' -and [int]$Matches[1] -gt 0) { Write-Ok "Log documents indexed: $($Matches[1])" }
    else { Write-Bad "No log documents yet - wait 1-2 min; docker compose logs --tail=50 filebeat logstash" }
    $mb = & docker compose exec -T elasticsearch curl -s -u "elastic:$pw" "http://localhost:9200/metricbeat-*/_count"
    if ($mb -match '"count":(\d+)' -and [int]$Matches[1] -gt 0) { Write-Ok "Metricbeat documents (Kibana monitoring): $($Matches[1])" }
    else { Write-Bad "No Metricbeat data yet - docker compose logs --tail=50 metricbeat metricbeat-setup" }
    $tr = & docker compose exec -T grafana wget -qO- "http://tempo:3200/api/search?limit=3"
    if ($tr -match '"traceID"') { Write-Ok "Tempo has traces" } else { Write-Warn "No traces yet - call the orchestrator, wait 30 s" }
} finally { Pop-Location }
