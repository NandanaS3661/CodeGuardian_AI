# Alerts guide

Alerts are evaluated by **Prometheus** (rules in `prometheus/rules/`) and delivered by **Alertmanager** to Slack
(step-by-step: [slack-alerts.md](slack-alerts.md)).
Firing alerts are also shown on the Grafana home page ("Firing alerts") and as red annotations on every dashboard.

## Alert catalogue

| Alert | Severity | Must last | Threshold (in `thresholds.yml`) | Message |
|---|---|---|---|---|
| `PrometheusTargetDown` | warning | 2m | fixed in rule | Scrape target {{ $labels.job }} / {{ $labels.instance }} is DOWN |
| `MonitoringComponentDown` | critical | 3m | fixed in rule | Monitoring component {{ $labels.job }} is down |
| `HostHighCpuUtilisation` | critical | 3m | cpu_high_percent | VM CPU above threshold ({{ $value / printf "%.0f" }}%) |
| `ContainerHighCpu` | warning | 3m | container_cpu_high_percent | Container {{ $labels.name }} CPU at {{ $value / printf "%.0f" }}% of one core |
| `HostHighMemoryUtilisation` | warning | 10m | memory_high_percent | VM memory above threshold ({{ $value / printf "%.0f" }}%) |
| `HostLowDiskSpace` | critical | 5m | disk_free_low_percent | Low free disk space on {{ $labels.mountpoint }} ({{ $value / printf "%.1f" }}% free) |
| `HostHighNetworkReceive` | warning | 10m | network_high_bytes_per_second | High INBOUND network traffic ({{ $value / humanize }}B/s) |
| `HostHighNetworkTransmit` | warning | 10m | network_high_bytes_per_second | High OUTBOUND network traffic ({{ $value / humanize }}B/s) |
| `ContainerRestartingTooOften` | warning | immediately | container_restarts_15m | Container {{ $labels.name }} restarted {{ $value }} times in 15 minutes (crash loop) |
| `ContainerDown` | critical | 30s | fixed in rule | Container {{ $labels.name }} is DOWN |
| `ContainerHighMemoryOfLimit` | warning | 5m | container_memory_high_percent_of_limit | Container {{ $labels.name }} is using {{ $value / printf "%.0f" }}% of its memory limit |
| `ContainerHighMemoryAbsolute` | warning | 10m | container_memory_high_bytes | Container {{ $labels.name }} uses {{ $value / humanize1024 }}B of memory |
| `ContainerOomKilled` | critical | immediately | fixed in rule | Container {{ $labels.name }} was OOM-killed |
| `ElasticsearchClusterRed` | critical | 2m | fixed in rule | Elasticsearch cluster is RED - logs are not being stored |
| `ElasticsearchClusterYellow` | warning | 30m | fixed in rule | Elasticsearch cluster has been YELLOW for 30 minutes |
| `ElasticsearchHeapHigh` | warning | 15m | fixed in rule | Elasticsearch heap above 90% ({{ $value / humanizePercentage }}) |
| `LogPipelineComponentDown` | warning | 5m | fixed in rule | {{ $labels.service }} (ELK log pipeline) is not responding |
| `CodeGuardianServiceDown` | critical | 1m | fixed in rule | CodeGuardian service {{ $labels.service }} is DOWN |
| `CodeGuardianHealthCheckFailing` | critical | 2m | fixed in rule | Health check of {{ $labels.service }} is failing (service unhealthy) |
| `HighApplicationErrorRate` | warning | 5m | http_error_ratio | {{ $labels.service }}: {{ $value / humanizePercentage }} of HTTP requests return 5xx |
| `AgentTaskFailures` | warning | immediately | agent_errors_10m | Agent {{ $labels.agent }} failed {{ $value / printf "%.0f" }} tasks in 10 minutes |
| `HighAgentFailureRate` | critical | 5m | agent_error_ratio | Agent {{ $labels.agent }} fails {{ $value / humanizePercentage }} of its tasks |
| `AgentExecutionTooSlow` | warning | 10m | agent_task_p95_seconds | Agent {{ $labels.agent }}: p95 task duration {{ $value / humanizeDuration }} |
| `ServiceCallFailures` | warning | immediately | call_failures_10m | {{ $labels.client }} -> {{ $labels.server }}: {{ $value / printf "%.0f" }} failed calls in 10 minutes |
| `HighLlmFailureRate` | critical | 5m | llm_error_ratio | LLM {{ $labels.gen_ai_request_model }}: {{ $value / humanizePercentage }} of calls failing |
| `LlmRateLimited` | warning | immediately | llm_rate_limited_10m | LLM {{ $labels.gen_ai_request_model }} returned HTTP 429 {{ $value / printf "%.0f" }} times in 10 minutes |

`CodeGuardianServiceDown` inhibits `HighApplicationErrorRate` and `CodeGuardianHealthCheckFailing` for the same service (no duplicate pages).

## Changing thresholds

All thresholds are in **one file**: `prometheus/rules/thresholds.yml`. Example – raise the CPU alert to 90 %:

```yaml
      - record: cg:threshold:cpu_high_percent
        expr: vector(90)
```

Apply without downtime:

```bash
cd ~/CodeGuardian-AI/codeguardian-monitoring
curl -X POST http://127.0.0.1:9090/-/reload        # or: ./scripts/restart.sh prometheus
./scripts/verify-monitoring.sh --rules              # runs promtool unit tests
```

**Network threshold:** set `cg:threshold:network_high_bytes_per_second` to roughly 70 % of the
"expected network bandwidth" Azure documents for your VM size (bytes per second = Mbps × 125 000).

## Configuring notifications

By default **no notifications are sent** (no credentials are invented). To enable them:

1. Edit `codeguardian-monitoring/.env` and fill in one or more blocks:

   | Channel | Settings |
   |---|---|
   | Email (SMTP) | `ALERT_EMAIL_TO`, `ALERT_EMAIL_FROM`, `ALERT_SMTP_HOST=host:587`, `ALERT_SMTP_USERNAME`, `ALERT_SMTP_PASSWORD` |
   | Slack | `SLACK_WEBHOOK_URL`, `SLACK_CHANNEL` (see slack-alerts.md) |
   | Microsoft Teams | `ALERT_TEAMS_WEBHOOK_URL` (a Teams *Workflows* incoming-webhook URL) |
   | Any HTTP endpoint | `ALERT_WEBHOOK_URL` (receives Alertmanager's JSON) |

2. Render the config and restart Alertmanager:

   ```bash
   python3 scripts/configure_alerting.py
   ./scripts/restart.sh alertmanager
   ```

   Secrets are written to `alertmanager/secrets/` (git-ignored) and referenced with `*_file` settings,
   so `alertmanager.yml` never contains a password or webhook URL.

3. Send a test alert end-to-end:

   ```bash
   ./scripts/verify-monitoring.sh --test-alert
   ```

## Testing a real alert

```bash
# Stop one instrumented service for > 1 minute -> CodeGuardianServiceDown fires
cd ~/CodeGuardian-AI && docker compose stop <service-name>
# watch: http://localhost:9090/alerts  and  http://localhost:9093
docker compose start <service-name>
```

CPU alert test (optional, 12 minutes): `sudo apt-get install -y stress-ng && stress-ng --cpu 0 --timeout 12m`.

## Silencing during maintenance

Open http://localhost:9093 → *New Silence* → matcher `service="scanner-agent"` → duration.
