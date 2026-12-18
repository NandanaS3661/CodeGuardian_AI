# CodeGuardian AI – Monitoring & Observability (v2)

Metrics · logs · traces · alerts for **CodeGuardian AI**, running in Docker **next to your existing application in the
same Docker Compose project**. One command builds and starts everything; it all comes back after a reboot.

| Pillar | Tools | What you get |
|---|---|---|
| **Metrics** | Prometheus, Node Exporter, cAdvisor, Blackbox | VM CPU/memory/disk/network, per-container CPU/memory/network/restarts, service availability, your `codeguardian_http_*` and `codeguardian_agent_tasks_*` metrics |
| **Dashboards** | Grafana 13 | 8 dashboards: Command Center, Platform Health, Infrastructure (Node Exporter Full), Docker Containers, Agent Performance, **Traces**, LLM Usage & Cost, Errors & Logs |
| **Logs** | **ELK**: Filebeat → Logstash → Elasticsearch → Kibana | every container's logs, parsed (level, service, agent, skill, trace ID, scan ID, task ID, exception), **6 Kibana log dashboards** |
| **Monitoring in Kibana** | **Metricbeat** → Elasticsearch → Kibana | VM CPU, memory, load, disk, network in/out and per-container CPU, memory, network and **health status** - a CodeGuardian dashboard plus Elastic's official *[Metricbeat System]* / *[Metricbeat Docker]* dashboards |
| **Traces** | **OpenTelemetry → Grafana Tempo** | one trace per request across Orchestrator → agents → MCP servers → Azure OpenAI, errors and durations, service graph - **no code changes** |
| **LLM usage** | OpenTelemetry OpenAI instrumentation | real token counts per model and agent, latency, 429s; cost from **your** prices |
| **Alerts** | Prometheus rules → Alertmanager → **Slack** | container down, CPU > 80 %, memory, unhealthy service, 5xx rate, agent failure rate, slow agents, failed calls, monitoring pipeline down |

Start here:
**Windows local → [docs/windows-local-guide.md](docs/windows-local-guide.md)** ·
**Azure → [section 5](#5-deploy-on-an-azure-ubuntu-vm)** ·
**Slack → [docs/slack-alerts.md](docs/slack-alerts.md)** ·
**Tracing → [docs/tracing-guide.md](docs/tracing-guide.md)** ·
**What changed → [CHANGES.md](CHANGES.md)**

---

## 1. Architecture

```
 Browser ──(localhost on Windows / SSH tunnel on Azure)──▶ Grafana :3000 · Kibana :5601 · Prometheus :9090 · Alertmanager :9093

 CodeGuardian services (networks internal/public/egress unchanged)
   │ /metrics (pull)     │ OTLP spans + LLM metrics (push)     │ stdout logs
   ▼                     ▼                                      ▼
 Prometheus ◀──── Tempo (traces, span metrics)          Filebeat → Logstash → Elasticsearch → Kibana
   ▲  ▲  ▲                                                                        │
   │  │  └ Node Exporter · cAdvisor · Blackbox · ES exporter                       │
   ▼                                                                               │
 Alertmanager → Slack #codeguardian-alerts        Grafana ◀── Prometheus + Tempo + Elasticsearch
```

Full diagram, the four data flows and design decisions: **[docs/architecture.md](docs/architecture.md)**.

| Flow | Path |
|---|---|
| Metrics | `service.py`/`a2a.py` `/metrics` → Prometheus (10 s) → Grafana; OpenTelemetry → Prometheus OTLP receiver (LLM tokens) |
| Logs | container stdout → Filebeat → Logstash (parse, enrich, redact, persistent queue) → Elasticsearch (`codeguardian-logs-*`, 14 days) → Kibana + Grafana |
| Metrics in Kibana | host + Docker → Metricbeat → Elasticsearch (`metricbeat-*`, 7 days) → Kibana |
| Traces | FastAPI/httpx/OpenAI SDK auto-instrumentation → Tempo → Grafana (trace ⇄ logs via `trace.otel_id`) |
| Alerts | Prometheus rules → Alertmanager → Slack (FIRING + RESOLVED) |

## 2. Folder structure

```
codeguardian-monitoring/                ← replaces the folder of the same name in your repo root
├── README.md · CHANGES.md · .env.example · .gitignore
├── docker-compose.yml                  ← whole monitoring stack (included automatically)
├── config/   services.yml (yours, kept) · llm-pricing.example.json
├── prometheus/  prometheus.yml · blackbox.yml · rules/{thresholds,recording-rules,infrastructure-alerts,
│                application-alerts,llm-pricing}.yml · targets/ (generated) · tests/alerts-test.yml
├── alertmanager/ alertmanager.yml · secrets/ (git-ignored)
├── grafana/  provisioning/{datasources,dashboards} · dashboards/{codeguardian,infrastructure}/*.json
├── elk/      filebeat/filebeat.yml · metricbeat/metricbeat.yml · logstash/{config,pipeline}
│             setup/{es-setup.sh,kibana-setup.sh,index-template.json} · kibana/saved-objects.ndjson (7 dashboards)
├── tracing/  tempo.yaml · otel-requirements.txt · install-otel.sh · boot/sitecustomize.py
├── scripts/  discover_services.py · deploy.sh · health-check.sh · verify-monitoring.sh · demo-alerts.sh ·
│             generate-secrets.sh · configure_alerting.py · build_dashboards.py · build_kibana_objects.py ·
│             build_llm_pricing_rules.py · setup-vm.sh · install-docker.sh · stop.sh · restart.sh
│             windows/ setup-env.ps1 · start.ps1 · status.ps1 · verify.ps1 · demo-alerts.ps1 · stop.ps1
├── caddy/ · systemd/ · infra/ (Azure VM + NSG scripts and guides)
├── instrumentation/ · examples/        ← optional cg_monitoring library (not required)
├── docs/     architecture · windows-local-guide · deployment-guide · tracing-guide · slack-alerts ·
│             dashboard-guide · alerts-guide · metrics-reference · troubleshooting · integration-guide · validation-report
└── tests/    130 automated tests (incl. a live tracing test)
```

In your repository root, the only generated file is `docker-compose.override.yml`; your `docker-compose.yml`, source
code and Dockerfiles are **not modified**.

## 3. Environment variables (`codeguardian-monitoring/.env`)

Create it with `scripts\windows\setup-env.ps1` (local) or `./scripts/generate-secrets.sh` (Azure). It is git-ignored.

| Variable | Purpose |
|---|---|
| `GRAFANA_ADMIN_USER`, `GRAFANA_ADMIN_PASSWORD` | Grafana login. **Local: `admin` / `Grafana_password`** (set by `setup-env.ps1`). **Change before Azure.** Applied only on Grafana's first start - see [troubleshooting](docs/troubleshooting.md#grafana-login) |
| `ELASTIC_PASSWORD` | Kibana login (user `elastic`) and setup jobs |
| `KIBANA_SYSTEM_PASSWORD`, `LOGSTASH_INTERNAL_PASSWORD`, `GRAFANA_ES_PASSWORD`, `ES_EXPORTER_PASSWORD`, `METRICBEAT_INTERNAL_PASSWORD`, `KIBANA_ENCRYPTION_KEY` | internal service accounts (random) |
| `SLACK_WEBHOOK_URL`, `SLACK_CHANNEL` | Slack alerts (`codeguardian-alerts`) |
| `CG_TRACING_ENABLED`, `OTEL_SAMPLE_RATIO`, `CG_ENVIRONMENT` | tracing on/off, sampling, environment tag |
| `LOG_RETENTION_DAYS`, `METRICS_RETENTION_DAYS`, `PROMETHEUS_RETENTION_TIME/SIZE` | data retention |
| `ES_HEAP`, `ES_MEM_LIMIT`, `LOGSTASH_*`, `KIBANA_MEM_LIMIT`, `TEMPO_MEM_LIMIT` | resource limits |
| `*_VERSION` | pinned image versions |
| `COMPOSE_PROFILES=https`, `GRAFANA_DOMAIN`, `CADDY_TLS` | optional HTTPS for Grafana |

LLM prices: copy `config/llm-pricing.example.json` → `config/llm-pricing.json` and enter **your** prices (none assumed).

## 4. Run locally on Windows (PowerShell, VS Code)

Full walkthrough: **[docs/windows-local-guide.md](docs/windows-local-guide.md)**. Short version, from the repo root:

```powershell
cd C:\Users\Administrator\Downloads\codeguardian-ai\codeguardian-ai
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass

# 1. replace the monitoring folder, keeping your services.yml
Copy-Item .\codeguardian-monitoring\config\services.yml $env:TEMP\services.yml -ErrorAction SilentlyContinue
Rename-Item .\codeguardian-monitoring codeguardian-monitoring.old
Expand-Archive "$HOME\Downloads\codeguardian-ai-monitoring-complete.zip" -DestinationPath . -Force
Copy-Item $env:TEMP\services.yml .\codeguardian-monitoring\config\services.yml -ErrorAction SilentlyContinue

# 2. configure, start, check
.\codeguardian-monitoring\scripts\windows\setup-env.ps1
.\codeguardian-monitoring\scripts\windows\start.ps1
.\codeguardian-monitoring\scripts\windows\status.ps1

# 3. use the app (run a scan), then prove metrics/logs/traces are real
.\codeguardian-monitoring\scripts\windows\verify.ps1

# 4. Slack (after adding SLACK_WEBHOOK_URL to .env and re-running start.ps1 -NoBuild)
.\codeguardian-monitoring\scripts\windows\demo-alerts.ps1 slack-test
```

| UI | URL | Login |
|---|---|---|
| Grafana | http://localhost:3000 | admin / Grafana_password |
| Kibana | http://localhost:5601 | elastic / `ELASTIC_PASSWORD` |
| Prometheus | http://localhost:9090/targets | – |
| Alertmanager | http://localhost:9093 | – |
| Tempo (via Grafana) | Grafana → *CodeGuardian AI — Traces* or Explore → Tempo | – |

## 5. Deploy on an Azure Ubuntu VM

VM creation and network security: [infra/azure-vm-setup.md](infra/azure-vm-setup.md),
[infra/azure-network-security.md](infra/azure-network-security.md). Recommended: Ubuntu 24.04, **Standard_D4s_v5**
(4 vCPU / 16 GiB), 64 GiB Premium SSD, NSG allowing only SSH from your IP.

**On your PC (PowerShell):**

```powershell
az login
.\codeguardian-monitoring\infra\create-vm.ps1 -ResourceGroup rg-codeguardian -Location eastus -VmName cg-vm -DnsLabel codeguardian-mon-<yourname>
# copy the project (no git needed) - your .env files go along; they are needed on the VM
cd C:\Users\Administrator\Downloads\codeguardian-ai
scp -r .\codeguardian-ai azureuser@<vm-ip>:~/CodeGuardian-AI
ssh azureuser@<vm-ip>
```

**On the VM (Ubuntu):**

```bash
cd ~/CodeGuardian-AI
find . -name '*.sh' -exec chmod +x {} +                     # Windows copies lose the executable bit
sed -i 's/\r$//' codeguardian-monitoring/scripts/*.sh codeguardian-monitoring/elk/setup/*.sh codeguardian-monitoring/tracing/*.sh
sudo ./codeguardian-monitoring/scripts/setup-vm.sh --install-systemd     # Docker, python3-yaml, boot unit
exit
```

Log in again (docker group), then:

```bash
cd ~/CodeGuardian-AI/codeguardian-monitoring
rm -f .env && ./scripts/generate-secrets.sh        # strong random passwords (NOT Grafana_password)
nano .env                                          # add SLACK_WEBHOOK_URL=...
./scripts/deploy.sh                                # build, discover, validate (promtool/amtool), start
./scripts/health-check.sh
./scripts/verify-monitoring.sh
./scripts/demo-alerts.sh slack-test
```

**Open the UIs from your PC** (keep this window open):

```powershell
ssh -N -L 3000:localhost:3000 -L 5601:localhost:5601 -L 9090:localhost:9090 -L 9093:localhost:9093 azureuser@<vm-ip>
```

Then browse to http://localhost:3000 (Grafana), http://localhost:5601 (Kibana), http://localhost:9090 (Prometheus).

**Reboot test:** `sudo reboot`, reconnect, `./scripts/health-check.sh` - everything returns (Docker enabled at boot,
`restart: unless-stopped`, systemd unit, named volumes). Details: [docs/deployment-guide.md](docs/deployment-guide.md).

## 6. How to test each feature

| Feature | Test | Expected |
|---|---|---|
| Container health | `status.ps1` / `health-check.sh` | all running; `*-setup`, `metricbeat-dashboards`, `otel-python-init` = Exited (0) |
| Prometheus scraping | http://localhost:9090/targets | 9 `codeguardian-apps` targets UP (web excluded) |
| App metrics | Prometheus: `codeguardian_http_requests_total`, `codeguardian_agent_tasks_total` | series per service / agent |
| Agent durations | run a scan → Grafana *Agent Performance* | p50/p95, slowest agent, failure rate |
| Node Exporter / cAdvisor | Grafana *Command Center* gauges, *Docker Containers* | live CPU/memory/network values |
| Logs in ELK | Kibana → *1. Application Overview*; `verify.ps1` | log documents per service |
| Kibana search | Discover: `service.name : "orchestrator" and log.level : "ERROR"` | matching lines |
| Monitoring in Kibana | Kibana → *CodeGuardian AI - 7. Infrastructure & Containers*; *[Metricbeat Docker] Overview ECS* | live CPU, memory, network, container health |
| Traces | Grafana *Traces* → click a trace | Orchestrator → agent → MCP waterfall |
| Trace ⇄ logs | span → *Logs for this span* | log lines with that `trace.otel_id` (see tracing-guide) |
| LLM tokens | Grafana *LLM Usage & Cost* after a scan | tokens by model and agent |
| Container-down alert | `demo-alerts.ps1 container` | Slack **ContainerDown** in ~2 min |
| CPU alert | `demo-alerts.ps1 cpu 6` | Slack **HostHighCpuUtilisation** in ~4 min |
| Slack delivery | `demo-alerts.ps1 slack-test` | message in #codeguardian-alerts |
| Persistence | `docker compose restart prometheus grafana elasticsearch` | history still visible |

## 7. Stop, restart, update

```powershell
.\codeguardian-monitoring\scripts\windows\stop.ps1             # Windows
.\codeguardian-monitoring\scripts\windows\start.ps1 -NoBuild
```
```bash
./scripts/stop.sh ; ./scripts/deploy.sh ; ./scripts/restart.sh prometheus     # Ubuntu
```

From the repo root, plain `docker compose up -d --build` also starts app + monitoring. Never run `docker compose down -v`
unless you want to delete all metrics, logs and Grafana data.

## 8. Security

* Only `127.0.0.1` ports for Grafana, Kibana, Prometheus, Alertmanager and Elasticsearch; on Azure only SSH (your IP) is open.
* Elasticsearch security is on; each component has its own least-privilege user; nothing ELK-related is published.
* App services only gain the **Internet-less** `monitoring` network; isolated services stay isolated.
* No secrets in tracked files: `.env`, `alertmanager/secrets/`, `config/llm-pricing.json` are git-ignored; the Slack
  webhook is stored as a file secret; Logstash and the logging library redact tokens/keys/passwords.
* Tracing never records prompts, completions, request bodies or headers.
* `Grafana_password` is a **local development** credential only.

## 9. Troubleshooting

[docs/troubleshooting.md](docs/troubleshooting.md) has exact commands for: Compose errors, unhealthy containers, port
conflicts, targets DOWN, Grafana ↔ Prometheus, empty dashboards, Node Exporter/cAdvisor, application metrics, networks,
permissions, volumes, reboot, NSG, **Grafana login**, **ELK**, **tracing**, **Docker Desktop**. Slack: [docs/slack-alerts.md](docs/slack-alerts.md#troubleshooting).

## 10. What was tested

131 automated tests pass, including a **live tracing test** with real services. Items that need your running stack,
your Slack webhook or Azure are listed as pending in **[docs/validation-report.md](docs/validation-report.md)**.
