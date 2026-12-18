# Windows local guide (VS Code + Docker Desktop)

Every command below is **Windows PowerShell**, run in the VS Code terminal, starting from your **repository root**
(the folder that contains `docker-compose.yml`, `apps`, `services`, `packages` and `codeguardian-monitoring`).

```powershell
cd C:\Users\Administrator\Downloads\codeguardian-ai\codeguardian-ai
```

## 0. One-time prerequisites

| Need | Check | Install |
|---|---|---|
| Docker Desktop (WSL 2 backend), running | `docker info` | https://www.docker.com/products/docker-desktop/ |
| Docker Desktop memory ≥ 8 GB | Docker Desktop → Settings → Resources | raise the memory slider (ELK needs ~4 GB) |
| Python 3.10+ | `python --version` | https://www.python.org/downloads/ (tick *Add python.exe to PATH*) |
| PyYAML | `python -c "import yaml"` | `python -m pip install --user pyyaml` |

Allow PowerShell scripts for this window:

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
```

## 1. Put the new monitoring folder in place

Your current `codeguardian-monitoring\config\services.yml` (with your verified ports) is **kept** - back it up, replace the
folder, restore it:

```powershell
Copy-Item .\codeguardian-monitoring\config\services.yml $env:TEMP\services.yml -ErrorAction SilentlyContinue
Rename-Item .\codeguardian-monitoring codeguardian-monitoring.old
Expand-Archive "$HOME\Downloads\codeguardian-ai-monitoring-complete.zip" -DestinationPath . -Force
Copy-Item $env:TEMP\services.yml .\codeguardian-monitoring\config\services.yml -ErrorAction SilentlyContinue
dir .\codeguardian-monitoring
```

(If you had a `codeguardian-monitoring\.env`, copy it across too: `Copy-Item .\codeguardian-monitoring.old\.env .\codeguardian-monitoring\`.)

## 2. Configure `.env`

```powershell
.\codeguardian-monitoring\scripts\windows\setup-env.ps1
```

This creates `codeguardian-monitoring\.env`, sets `GRAFANA_ADMIN_PASSWORD=Grafana_password` (**local only**), generates
random passwords for Elasticsearch/Kibana/Logstash, and prints your logins. Optional Slack:

```powershell
notepad .\codeguardian-monitoring\.env      # add: SLACK_WEBHOOK_URL=https://hooks.slack.com/services/...
```

`.env` is git-ignored. Never commit it.

## 3. Start everything

```powershell
.\codeguardian-monitoring\scripts\windows\start.ps1
```

What it does: discovery (`config\services.yml`) → `docker compose build` → generates Prometheus targets and
`docker-compose.override.yml` (networks + tracing) → LLM pricing rules → Slack config → `docker compose config --quiet`
→ `promtool check config` → `docker compose up -d --build`. The first run downloads images (several GB): 5–15 minutes.

Equivalent manual commands:

```powershell
python .\codeguardian-monitoring\scripts\discover_services.py
docker compose build
python .\codeguardian-monitoring\scripts\discover_services.py --apply
python .\codeguardian-monitoring\scripts\build_llm_pricing_rules.py
docker compose config --quiet
docker compose up -d --build
```

## 4. Check health

```powershell
.\codeguardian-monitoring\scripts\windows\status.ps1
docker compose ps
```

`es-setup`, `kibana-setup`, `metricbeat-setup`, `metricbeat-dashboards` and `otel-python-init` show **Exited (0)** - correct, they are one-shot jobs.

## 5. Open the UIs

| UI | URL | Login |
|---|---|---|
| Grafana | http://localhost:3000 | `admin` / `Grafana_password` |
| Kibana | http://localhost:5601 | `elastic` / `ELASTIC_PASSWORD` from `.env` |
| Prometheus | http://localhost:9090/targets | – |
| Alertmanager | http://localhost:9093 | – |

## 6. Generate real activity

Use the application normally - open the web UI (http://localhost:8080) and run a scan, or call the orchestrator API the
way you usually do. A quick check that requests reach the services:

```powershell
1..20 | ForEach-Object { Invoke-WebRequest -UseBasicParsing http://localhost:8000/health | Out-Null }
```

(`/health` is intentionally **not** traced; real scan requests are.)

## 7. Verify metrics, logs and traces

```powershell
.\codeguardian-monitoring\scripts\windows\verify.ps1
```

| Feature | Where to look |
|---|---|
| Metrics | Grafana → *CodeGuardian AI — Command Center*, *Agent Performance*, *Platform Health* |
| Logs | Kibana → Dashboards → *CodeGuardian AI - 1. Application Overview* … *6. Trace ID and Scan ID Log Search* |
| Monitoring in Kibana | Kibana → *CodeGuardian AI - 7. Infrastructure & Containers*, *[Metricbeat Docker] Overview ECS* |
| Traces | Grafana → *CodeGuardian AI — Traces* → click a trace ID; or Explore → Tempo |
| Trace → logs | In a trace, open a span → **Logs for this span** |
| LLM tokens | Grafana → *LLM Usage & Cost* (after a scan that calls Azure OpenAI) |

## 8. Test Slack alerts

```powershell
.\codeguardian-monitoring\scripts\windows\demo-alerts.ps1 slack-test
.\codeguardian-monitoring\scripts\windows\demo-alerts.ps1 container
.\codeguardian-monitoring\scripts\windows\demo-alerts.ps1 cpu 6
.\codeguardian-monitoring\scripts\windows\demo-alerts.ps1 cleanup
```

## 9. Stop / restart

```powershell
.\codeguardian-monitoring\scripts\windows\stop.ps1            # stop (data kept)
.\codeguardian-monitoring\scripts\windows\start.ps1 -NoBuild  # start again
docker compose restart prometheus                            # restart one service
docker compose logs -f --tail=100 logstash                   # follow a log
```

## Docker Desktop limitations (local only)

* **Node Exporter** measures the Docker Desktop Linux VM, not Windows. Its target may show DOWN on some Docker Desktop
  versions (host networking); VM-level CPU/memory/disk/network is verified on the Azure Ubuntu VM.
* cAdvisor works but reports the Docker Desktop VM's containers (which are your containers).
* Ports are on `localhost` because Docker Desktop publishes `127.0.0.1` bindings to Windows.
