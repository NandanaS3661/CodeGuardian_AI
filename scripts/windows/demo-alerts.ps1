<#
.SYNOPSIS  Trigger REAL alerts to demonstrate Slack notifications (nothing is simulated).
.EXAMPLE   .\demo-alerts.ps1 slack-test           # one test message via Alertmanager -> Slack (~15 s)
           .\demo-alerts.ps1 container            # throw-away container started then stopped -> ContainerDown (~2 min)
           .\demo-alerts.ps1 container scanner-agent   # stop one of YOUR services instead
           .\demo-alerts.ps1 cpu 6                # load all CPU cores 6 min -> HostHighCpuUtilisation (>80 %, ~4 min)
           .\demo-alerts.ps1 cleanup
#>
param([Parameter(Mandatory = $true)][ValidateSet("slack-test","container","cpu","cleanup")][string]$Action, [string]$Arg = "")
. "$PSScriptRoot\common.ps1"
Assert-InsideProject
switch ($Action) {
    "slack-test" {
        $now = (Get-Date).ToUniversalTime(); $end = $now.AddMinutes(3)
        $body = ConvertTo-Json -Depth 5 -InputObject @(@{
            labels = @{ alertname = "CodeGuardianSlackTest"; severity = "critical"; service = "demo" }
            annotations = @{ summary = "Test notification from CodeGuardian monitoring"; description = "If you can read this in Slack, alert delivery works." }
            startsAt = $now.ToString("yyyy-MM-ddTHH:mm:ssZ"); endsAt = $end.ToString("yyyy-MM-ddTHH:mm:ssZ") })
        Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:9093/api/v2/alerts" -ContentType "application/json" -Body $body | Out-Null
        Write-Ok "Test alert sent - check Slack #codeguardian-alerts within ~15 seconds."
    }
    "container" {
        if ($Arg) { Invoke-Compose stop $Arg; Write-Ok "Stopped '$Arg'. Expect ContainerDown in Slack in ~2 minutes. Restore: docker compose start $Arg" }
        else {
            & docker rm -f cg-alert-demo *> $null
            & docker run -d --name cg-alert-demo --label cg.demo=true busybox:1.37 sleep 3600 | Out-Null
            Write-Host "Started 'cg-alert-demo'; waiting 45 s so Prometheus records it..."; Start-Sleep 45
            & docker stop cg-alert-demo | Out-Null
            Write-Ok "Stopped 'cg-alert-demo'. Expect 'ContainerDown' in Slack in ~2 minutes."
        }
    }
    "cpu" {
        $min = if ($Arg) { [int]$Arg } else { 6 }
        & docker rm -f cg-cpu-demo *> $null
        & docker run -d --rm --name cg-cpu-demo busybox:1.37 sh -c "for i in `$(seq 1 `$(nproc)); do timeout $($min*60) sh -c 'while :; do :; done' & done; wait" | Out-Null
        Write-Ok "Loading all CPU cores for $min minutes. Expect 'HostHighCpuUtilisation' in Slack after ~4 minutes."
    }
    "cleanup" { & docker rm -f cg-alert-demo cg-cpu-demo *> $null; Write-Ok "Demo containers removed." }
}
