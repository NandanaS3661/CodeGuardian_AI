# Validation report

Build date: 2026-12-17. The build environment had Python, Ruby, the Docker CLI and Compose v5.8.1, but **no Docker
daemon**, no Azure access, no Slack workspace and **not the CodeGuardian application source** (only the monitoring
folder and the descriptions of `service.py` / `a2a.py`). Everything executable there was executed; everything else is
listed as **PENDING** with the command that verifies it on your machine.

## Executed - 131 automated tests, all passing  (`python -m pytest -q tests`)

| Area | Tests | What was proven |
|---|---|---|
| **Live tracing** (`test_tracing_live.py`) | 5 | The exact zero-code injection used in Docker, run for real: OpenTelemetry packages installed with the same split as `install-otel.sh`; real uvicorn services started with only `PYTHONPATH=tracing/boot`; real httpx and OpenAI-SDK calls. Decoded OTLP shows **one trace across services** with correct parent→child links (server → client → downstream server), **error spans** on failure, `/health` excluded, no ASGI noise spans, **trace ID on log records**, **real LLM token metrics** (exact 123 input / 45 output tokens, model label) and the LLM span as a child of the agent task. **No prompt text exported.** Services keep working (the host has an older `opentelemetry-api` installed by FastAPI - the case the first/last split fixes; a first attempt without it crashed and was fixed). |
| Prometheus, Alertmanager, ELK, Metricbeat, Compose (`test_prometheus_config.py`) | 75 | Every rule parses as PromQL; required alerts present (container down, CPU > 80 %, memory, health, 5xx, agent failure rate, agent too slow, call failures, monitoring pipeline, LLM); every threshold defined/used; **Logstash Ruby field mapping executed with Ruby** on 3 log shapes; Filebeat/Logstash/index template/ILM/users consistent; Kibana saved objects (6 dashboards, 23 Lens charts, 7 searches) reference-consistent; LLM pricing rule generator; **real `docker compose config`** of a fixture with `internal` (internal:true) / `public` / `egress` networks: services keep their networks and only gain the internal `monitoring` network, existing env/restart policies preserved, tracing override keeps the image `PYTHONPATH`, no monitoring port on a public interface, one-shot jobs `restart: no`. Slack config renders without leaking the webhook. |
| Grafana dashboards (`test_dashboards.py`) | 19 | 8 dashboards, unique UIDs, valid grid, every panel bound to a provisioned data source (Prometheus / Elasticsearch / Tempo); **every PromQL query parses**; Elasticsearch queries use fields that exist in the index template; home links every dashboard + Kibana. |
| Optional `cg_monitoring` library | 32 | unchanged from v1 (metrics, middleware, health, LLM, LangGraph callback, JSON logging/redaction, live HTTP, multiprocess). |

Also executed: `docker compose config` (standalone and merged), `shellcheck` on all shell scripts, `bash -n`,
`python -m py_compile`, YAML/JSON parsing of every config file, ASCII check of PowerShell scripts.

## PENDING - verify on your machine

| # | Check | Command | Why pending |
|---|---|---|---|
| 1 | `promtool check config` / alert unit tests, `amtool check-config` | `start.ps1` / `deploy.sh` run them; `verify-monitoring.sh --rules` | Prometheus binaries not downloadable in the build environment |
| 2 | All containers start, healthchecks pass | `status.ps1` / `health-check.sh` | no Docker daemon |
| 3 | Prometheus scrapes your 9 services; `codeguardian_http_requests_total`, `codeguardian_agent_tasks_total` present | Prometheus → Targets; `verify.ps1` | needs your running app |
| 4 | Agent duration metrics after real agent runs | run a scan → Agent Performance | needs your app |
| 5 | Node Exporter / cAdvisor values | `verify.ps1` / `verify-monitoring.sh` | needs Docker (Node Exporter fully on Linux/Azure) |
| 6 | Elasticsearch healthy, Logstash indexing, Kibana dashboards imported | `verify.ps1`; `docker compose logs kibana-setup` | no Elastic binaries here (pipeline Ruby logic was tested) |
| 6b | Metricbeat ships host/container metrics; official Metricbeat dashboards loaded | `verify.ps1` ("Metricbeat documents"); `docker compose logs metricbeat-setup metricbeat-dashboards` | no Elastic binaries here (Metricbeat field names were checked against Elastic's 9.5 source) |
| 7 | Tempo stores traces from your services; service graph | Grafana → Traces | needs running stack (injection itself was tested live) |
| 8 | Your JSON log formatter emits `otelTraceID` (trace → log jump) | tracing-guide.md "Log ↔ trace correlation" | depends on your logging code |
| 9 | Container-down and CPU alerts fire | `demo-alerts.ps1 container` / `cpu` | needs running stack |
| 10 | **Slack delivery** | `demo-alerts.ps1 slack-test` | needs **your** webhook - not tested |
| 11 | Data persists across restarts / VM reboot | `docker compose restart`; `sudo reboot` | needs Docker / Azure |
| 12 | Azure deployment | README §5 | needs your subscription - **no Azure deployment is claimed** |
