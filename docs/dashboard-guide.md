# Dashboard guide

All dashboards are **provisioned automatically** from `grafana/dashboards/` when Grafana starts –
there is nothing to import by hand. They appear in two Grafana folders: **codeguardian** and **infrastructure**.
Every panel runs a live Prometheus, Elasticsearch or Tempo query; refresh defaults to 10 s.

| Dashboard | URL | Data | What it answers |
|---|---|---|---|
| CodeGuardian AI — Command Center (**home**) | http://localhost:3000/ | Prometheus, Tempo, ES exporter | Is everything OK? Services, containers, CPU/mem/disk, network, agents, LLM, log pipeline, alerts |
| Platform Health | /d/cg-platform-health | Prometheus | Service availability, container status, CPU, memory, disk, network in/out, target health, HTTP rate/errors/latency |
| Infrastructure (Node Exporter Full) | /d/rYdddlPWk | Prometheus (community dashboard 1860) | VM CPU per core, load, memory, disk I/O, network per interface |
| Docker Containers | /d/cg-docker-containers | cAdvisor | CPU/memory/network per container, availability, restarts, OOM |
| Agent Performance | /d/cg-agent-performance | `codeguardian_agent_*` + traces | executions, success/failure, in progress, duration p50/p95, slowest agent/skill, failure rate, distribution, service-to-service calls |
| Traces | /d/cg-traces | Tempo | service graph, slowest operations, error spans, recent / failed / slow traces |
| LLM Usage & Cost | /d/cg-llm-usage | `gen_ai_*` (OpenAI SDK) | tokens by model/agent, input vs output, latency, errors/429, cost from your pricing |
| Errors & Logs | /d/cg-errors-logs | Prometheus + Elasticsearch | 5xx, failed tasks, failed calls, LLM errors, error/warning log counts, errors by service/agent/exception, recent errors, links to Kibana |

**Kibana** (http://localhost:5601 → Dashboards):
* Logs (observability): *1. Application Overview*, *2. Agent Execution Logs*, *3. Failed Agent Tasks*, *4. Application
  Errors*, *5. Service Availability*, *6. Trace ID and Scan ID Log Search*
* Metrics (monitoring, Metricbeat): *7. Infrastructure & Containers* - VM CPU/memory/load/disk/network in vs out,
  per-container CPU/memory/network, container health status - plus Elastic's official *[Metricbeat System] Host
  overview ECS* and *[Metricbeat Docker] Overview ECS* (search "Metricbeat" in the dashboard list).
 Search logs anywhere
with KQL, e.g. `service.name : "orchestrator" and log.level : "ERROR"`, `cg.scan_id : "abc"`, `trace.otel_id : "4bf9…"`.

**Why the container dashboard is custom:** the well-known community Docker/cAdvisor dashboards were checked
and rely on removed panel types (`singlestat`, legacy `graph`) and on labels that cAdvisor no longer exports
(e.g. `aufs` filesystems, `container_label_org_label_schema_group`). Rather than import a dashboard that
would render empty on Grafana 13 + cAdvisor 0.55, a compatible one was built on current cAdvisor metric names.
Node Exporter Full *was* verified compatible (modern panels, metric names exposed by node_exporter 1.x) and is used as-is.

## Navigation and filters

* The banner on the home page and the **CodeGuardian dashboards** links at the top of every dashboard switch between dashboards, keeping the time range.
* Filters (top of each dashboard): **Service**, **Agent**, **Scan mode**, **Model deployment**, **Container**, **Window**, **Log search**. All support multi-select and "All".
* Time range picker (top right) + refresh interval (5 s … 15 m).
* Red vertical markers = critical alerts that fired in the displayed range (annotation "Critical alerts").
* Click a legend item to isolate a series; Ctrl/Cmd-click to toggle several.

## Reading the colours

Green = healthy, amber = warning, red = critical. Thresholds used on panels:

| Panel | Amber | Red |
|---|---|---|
| CPU / memory gauges | ≥ 70 % | ≥ 85 % |
| Disk used | ≥ 75 % | ≥ 85 % |
| HTTP 5xx ratio | ≥ 1 % | ≥ 5 % |
| Scan duration p95 | ≥ 5 min | ≥ 15 min |
| Agent p95 | ≥ 60 s | ≥ 300 s |
| Platform status | 50–99 % targets UP (DEGRADED) | < 50 % (DOWN) |

(Alerting thresholds are separate – see `alerts-guide.md`.)

## "Which agent is causing delays or failures?"

1. **Agent Performance → "Slowest agents"** sorts agents by p95 task duration; "Slowest agent/skill" names them.
2. **"Most failing agent"**, **"Failure rate by agent"** and the per-skill table show who fails.
3. **Traces → "Slowest operations"** and the service graph show whether the time is spent in the agent itself, an MCP call or the LLM; open a slow/failed trace for the waterfall.
4. From the span, **Logs for this span**, or Kibana **3. Failed Agent Tasks**, shows the exception.

## Verifying the dashboards show real data

| Check | Where | Expected |
|---|---|---|
| CPU | Home → CPU gauge; Infrastructure → CPU Basic | moves when you run `stress-ng --cpu 2 --timeout 60` |
| Memory | Home → Memory; Infrastructure → Memory Basic | ≈ `free -m` "used" on the VM |
| Network | Home → Network traffic | inbound above zero (green), outbound below zero (blue); spikes during `docker compose pull` |
| Containers | Docker Containers | one line per container name in `docker ps` |
| Agents | Agent Performance | populates after the first real scan |

## Changing dashboards

* Quick experiment: edit in the UI and **Save as** a copy (provisioned dashboards are read-only by design).
* Permanent change: edit `scripts/build_dashboards.py`, run `python3 scripts/build_dashboards.py`,
  then wait ~30 s (Grafana reloads files automatically).
* Importing another community dashboard: Dashboards → New → Import → paste the JSON (or ID if the VM can reach grafana.com),
  choose the *Prometheus* data source. Check its queries use metric names that exist (`Explore` → metric browser).
* Embedding in your own frontend (optional): set `GRAFANA_ALLOW_EMBEDDING=true` in `.env`, serve Grafana over
  HTTPS (Caddy profile), and embed panel links with `&kiosk`. Keep Grafana login enabled.
