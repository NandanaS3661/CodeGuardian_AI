# Architecture

CodeGuardian AI observability = **metrics** (Prometheus + Grafana), **logs** (ELK), **traces** (OpenTelemetry + Tempo)
and **alerts** (Alertmanager → Slack). Everything runs as containers in the **same Docker Compose project** as the
application, started with one `docker compose up -d --build` from the repository root.

```
 You ──SSH tunnel (Azure) / localhost (Docker Desktop)──▶ Grafana :3000 · Kibana :5601 · Prometheus :9090 · Alertmanager :9093
                                                          (all bound to 127.0.0.1 - nothing else is reachable)

 ┌──────────────────────────── CodeGuardian AI (your existing services, networks internal / public / egress) ───────────────────┐
 │ orchestrator :8000 ─A2A─▶ scanner :8001 · code-validation :8002 · report-generator :8003 · report-validation :8004 · pr-gate :8005 │
 │      └──────────────────▶ repo-mcp :8101 · static-analysis-mcp :8102 · github-mcp :8103            web :8080 (not scraped)   │
 │ service.py → /metrics  codeguardian_http_*      a2a.py → codeguardian_agent_tasks_*      stdout logs                         │
 │ + injected OpenTelemetry (no code change): FastAPI / httpx / requests / OpenAI SDK spans + gen_ai token metrics              │
 └───────┬───────────────────────────────┬─────────────────────────────┬───────────────────────────────┬──────────────────────┘
   METRICS (pull /metrics)     TRACES (OTLP push :4318)       LLM METRICS (OTLP push)            LOGS (container log files)
         │      over the private, Internet-less "monitoring" network        │                               │
         ▼                               ▼                                  ▼                               ▼
 ┌───────────────── MONITORING ────────────────────┐  ┌── TRACING ──┐                        ┌──────── LOGGING (ELK) ────────┐
 │ Prometheus ◀ Node Exporter (VM CPU/mem/disk/net)│  │ Tempo       │── span metrics, ──────▶│ Filebeat (agent: every        │
 │            ◀ cAdvisor (per-container)           │  │ (traces)    │   service graph        │   container's log file)       │
 │            ◀ Blackbox (/health probes)          │  └─────┬───────┘   (remote write)       │      ▼                        │
 │            ◀ ES exporter, Tempo, Grafana …      │        │                                │ Logstash (parse JSON, ECS,    │
 │            ◀ OTLP receiver (gen_ai_* tokens)    │        │                                │   tracebacks, redact secrets, │
 │ rules: thresholds · recording · alerts          │        │                                │   persistent queue)           │
 │      ▼                                          │        │                                │      ▼                        │
 │ Alertmanager ──▶ Slack #codeguardian-alerts     │        │                                │ Elasticsearch (daily indices, │
 │                                                 │        │                                │   14-day ILM, security on)    │
 │ Grafana ◀─ Prometheus · Tempo · Elasticsearch ──┼────────┘                                │      ▼                        │
 │   trace ⇄ logs (trace.otel_id)                  │◀───────────────────────────────────────│ Kibana: 6 dashboards          │
 └─────────────────────────────────────────────────┘                                        └───────────────────────────────┘
```

```mermaid
flowchart LR
  subgraph APP["CodeGuardian AI"]
    ORC[Orchestrator] -->|A2A| AG[Agents]
    AG --> MCP[(MCP servers)]
    AG --> LLM[[Azure OpenAI]]
  end
  APP -- "/metrics" --> PROM[Prometheus]
  APP -- "OTLP spans" --> TEMPO[Tempo]
  APP -- "OTLP gen_ai metrics" --> PROM
  APP -- "stdout" --> FB[Filebeat] --> LS[Logstash] --> ES[(Elasticsearch)] --> KB[Kibana]
  NE[Node Exporter] --> PROM
  CAD[cAdvisor] --> PROM
  BB[Blackbox] --> PROM
  TEMPO -- "span metrics" --> PROM
  PROM --> AM[Alertmanager] --> SLACK[[Slack #codeguardian-alerts]]
  PROM --> GRAF[Grafana]
  TEMPO --> GRAF
  ES --> GRAF
```

## The four flows

### 1. Metrics
1. `packages/shared/codeguardian_shared/service.py` exposes `/metrics` with `codeguardian_http_requests_total`,
   `codeguardian_http_request_duration_seconds`, `codeguardian_http_requests_in_progress`;
   `a2a.py` adds `codeguardian_agent_tasks_total{agent,skill,state}`, `codeguardian_agent_task_duration_seconds`,
   `codeguardian_agent_tasks_in_progress` (all on the same `/metrics`).
2. `scripts/discover_services.py` turns `config/services.yml` (your verified ports) into `prometheus/targets/app-services.json`.
3. Prometheus scrapes every 10 s over the `monitoring` network; Node Exporter (VM), cAdvisor (containers), the Blackbox
   exporter (`/health`), the Elasticsearch exporter and Tempo are scraped too.
4. The instrumented services also **push** OpenTelemetry metrics to Prometheus' OTLP receiver - notably the real LLM token
   usage `gen_ai_client_token_usage` from the OpenAI/Azure OpenAI SDK. Cost = tokens × `config/llm-pricing.json`.
5. Grafana dashboards query Prometheus; recording rules pre-compute ratios and percentiles.

### 2. Logs
1. Every container writes to stdout/stderr → Docker's json-file log on the VM.
2. **Filebeat** (the log-collection agent, one container) reads `/var/lib/docker/containers/*/*.log`, joins multi-line
   Python tracebacks, adds container + Compose-service metadata, skips ELK's own logs, remembers offsets in a volume
   (no duplicates after restarts) and ships to Logstash.
3. **Logstash** parses JSON lines (many field-name variants: `level/levelname`, `trace_id/traceId`, `scan_id`, `task_id`,
   `agent`, `skill`, `exc_info` …) into ECS fields (`log.level`, `service.name`, `trace.id`, `error.*`) plus `cg.*`,
   classifies plain-text lines, extracts exception type/message from tracebacks, redacts secrets, and uses a
   **persistent queue** so nothing is lost when Elasticsearch is briefly down.
4. **Elasticsearch** stores daily indices `codeguardian-logs-YYYY.MM.dd` (replicas 0, deleted after `LOG_RETENTION_DAYS`).
5. **Kibana** (6 dashboards) and Grafana's *Errors & Logs* dashboard search them.

Why Filebeat (not Fluent Bit / Docker log driver): it is Elastic's own agent, reads the files Docker already writes (no
change to your services' logging driver, `docker logs` keeps working), has a Docker-metadata processor and a persistent
registry, and talks natively to Logstash. **Why not Loki too:** both pipelines would store every log twice; ELK is the
log store, Grafana reads Elasticsearch directly, so Loki and Alloy were removed.

### 2b. Monitoring data in Kibana (Metricbeat)
**Metricbeat** reads the VM (`/proc`, `/sys` via `/hostfs`, host network → real `eth0` traffic) and the Docker API
(CPU, memory, network, disk I/O and **healthcheck status** of every container) every 15 s and writes to
Elasticsearch (`metricbeat-*` data streams, 7-day ILM). Kibana shows it in *CodeGuardian AI - 7. Infrastructure &
Containers* and Elastic's official *[Metricbeat System]* / *[Metricbeat Docker]* dashboards. The same facts are in
Grafana from Prometheus - Kibana simply lets you show **monitoring and observability in one tool**.

### 3. Traces
1. The generated `docker-compose.override.yml` mounts `tracing/boot/sitecustomize.py` and the `otel_python` volume
   (filled once by `otel-python-init`) into each Python service and prepends `/otel-boot` to its **existing** `PYTHONPATH`.
2. At start-up Python runs `sitecustomize`, which activates OpenTelemetry auto-instrumentation - the official
   zero-code mechanism - for **FastAPI** (server spans), **httpx/requests** (client spans + W3C `traceparent`
   propagation) and the **OpenAI SDK** (LLM spans + token metrics). `/health` and `/metrics` are excluded; prompts are not recorded.
3. A request entering the orchestrator therefore produces one trace: orchestrator → A2A call → agent → MCP call →
   LLM call, each with duration and error status.
4. Spans go to **Tempo** (OTLP over the `monitoring` network). Tempo's metrics-generator writes RED metrics and the
   service graph (`traces_spanmetrics_*`, `traces_service_graph_*`) to Prometheus.
5. Grafana → *Traces* dashboard / Explore → Tempo shows the waterfall; *Logs for this span* opens the matching
   Elasticsearch lines via `trace.otel_id` (log records get `otelTraceID` automatically).

### 4. Alerts
1. Prometheus evaluates the rules in `prometheus/rules/*.yml` every 15 s (thresholds in `thresholds.yml`).
2. Firing alerts go to **Alertmanager**, which groups them (critical: 10 s, warning: 30 s) and posts to **Slack**
   (`SLACK_WEBHOOK_URL`, stored as a file secret), with a RESOLVED message when they clear.
3. The Slack message contains alert name, severity, service/container/host, description, start time, what to do and
   links to the Prometheus rule and Grafana.

## Components

| Component | Image | Role | Reachable from |
|---|---|---|---|
| Prometheus | `prom/prometheus:v3.16.0` | scrapes, rules, OTLP + remote-write receiver | 127.0.0.1:9090 |
| Grafana | `grafana/grafana:13.3.3` | dashboards (metrics, logs, traces) | 127.0.0.1:3000 |
| Alertmanager | `prom/alertmanager:v0.35.0` | routing → Slack | 127.0.0.1:9093 |
| Node Exporter | `prom/node-exporter:v1.13.1` | VM CPU/memory/disk/network | docker bridge only |
| cAdvisor | `ghcr.io/google/cadvisor:0.55.1` | per-container metrics | internal |
| Blackbox exporter | `prom/blackbox-exporter:v0.30.0` | `/health` probes | internal |
| Tempo | `grafana/tempo:3.1.2` | trace store, span metrics, service graph | internal |
| otel-python-init | `python:3.12-slim` (one-shot) | installs OpenTelemetry packages into a volume | – |
| Elasticsearch | `elasticsearch:9.5.8` | log + Metricbeat store, security on | 127.0.0.1:9200 (for Metricbeat) |
| Logstash | `logstash:9.5.8` | log parsing pipeline, persistent queue | internal |
| Kibana | `kibana:9.5.8` | log dashboards / Discover | 127.0.0.1:5601 |
| Filebeat | `filebeat:9.5.8` | log-collection agent | no ports |
| Metricbeat | `metricbeat:9.5.8` | host + container metrics → Elasticsearch (monitoring in Kibana) | host network, no ports |
| metricbeat-setup / metricbeat-dashboards | Metricbeat image, one-shot | index template; Elastic's official Kibana dashboards | – |
| es-setup / kibana-setup | ES image, one-shot | users/roles/ILM/template; Kibana import | – |
| Elasticsearch exporter | `elasticsearch-exporter:v1.11.0` | ES health → Prometheus | internal |
| Caddy (optional) | `caddy:2-alpine` | HTTPS for Grafana | 80/443 when enabled |

## Networks

| Network | Members | Purpose |
|---|---|---|
| your `internal`, `public`, `egress` | your services (unchanged) | application traffic |
| `monitoring` (**internal: true**, no Internet) | Prometheus, Blackbox, Tempo + every scraped/traced app service | scraping, health probes, OTLP export |
| `default` | monitoring components | Grafana ↔ Prometheus/Tempo/ES, Alertmanager → Slack (needs Internet) |

Adding `monitoring` gives an isolated service **no** new route to the Internet.

## Design decisions

| Decision | Why |
|---|---|
| Compose `include` + auto-loaded override | one command for app + monitoring; your `docker-compose.yml` is not edited |
| Zero-code OpenTelemetry via `sitecustomize` | real spans and propagation in every service without touching source; OpenTelemetry packages first on `sys.path` (consistent version even though FastAPI ships `opentelemetry-api`), other libraries last (your versions win) |
| Tempo (not Jaeger) | native Grafana integration (trace ⇄ logs ⇄ metrics), span metrics + service graph |
| ELK replaces Loki/Alloy | no duplicate collection; Kibana required by the trainer; Grafana reads Elasticsearch |
| `node.store.allow_mmap: false` | Elasticsearch runs without host `vm.max_map_count` changes (Docker Desktop/WSL2 too) |
| Thresholds as recording rules | all alert thresholds in one small file |
| Localhost-only ports + SSH tunnel | only port 22 (your IP) open on Azure |
