# Metrics reference

## Application metrics (exposed by your code - `packages/shared/codeguardian_shared`)

| Metric | Type | Labels | Source |
|---|---|---|---|
| `codeguardian_http_requests_total` | Counter | service, method, endpoint, status | `service.py` middleware (scrapes of `/metrics` excluded) |
| `codeguardian_http_request_duration_seconds` | Histogram | service, method, endpoint | `service.py` |
| `codeguardian_http_requests_in_progress` | Gauge | service | `service.py` |
| `codeguardian_agent_tasks_total` | Counter | agent, skill, state (`completed` / `failed`) | `a2a.py` task handler |
| `codeguardian_agent_task_duration_seconds` | Histogram | agent, skill | `a2a.py` |
| `codeguardian_agent_tasks_in_progress` | Gauge | agent, skill | `a2a.py` |

Prometheus adds `service` (from `config/services.yml`), `job="codeguardian-apps"` and `instance` to every series.

## LLM metrics (OpenTelemetry OpenAI instrumentation - injected, no code change)

| Metric (Prometheus name) | Type | Labels | Meaning |
|---|---|---|---|
| `gen_ai_client_token_usage` (`_sum`, `_count`, `_bucket`) | Histogram | gen_ai_request_model, gen_ai_response_model, gen_ai_token_type (`input`/`output`), gen_ai_system, gen_ai_operation_name, service_name | real token counts from each API response's `usage` |
| `gen_ai_client_operation_duration_seconds` | Histogram | same + `error_type` on failures (e.g. `RateLimitError`) | LLM call latency / errors |
| `cg:llm_tokens:rate5m` | recording rule | service_name, model, token_type | tokens per second |
| `cg:llm_price_per_token` | recording rule | model, token_type, currency | from YOUR `config/llm-pricing.json` |
| `cg:llm_cost:rate5m` | recording rule | service_name, model, token_type, currency | estimated spend per second |

Supported providers: anything called through the **`openai` Python SDK ≥ 1.26** - OpenAI and **Azure OpenAI**,
including LangChain `ChatOpenAI` / `AzureChatOpenAI`. For Azure the `model` label is the **deployment name**.

## Trace-derived metrics (Tempo metrics-generator → Prometheus)

| Metric | Labels | Meaning |
|---|---|---|
| `traces_spanmetrics_calls_total` | service, span_name, span_kind, status_code | spans per operation (errors: `status_code="STATUS_CODE_ERROR"`) |
| `traces_spanmetrics_latency_bucket` | same + le | span duration histogram (seconds) |
| `traces_service_graph_request_total` | client, server | calls between services (Orchestrator → agents → MCP) |
| `traces_service_graph_request_failed_total` | client, server | failed calls |
| `traces_service_graph_request_server_seconds_bucket` | client, server, le | call latency |

## Infrastructure metrics

| Source | Key metrics |
|---|---|
| Node Exporter | `node_cpu_seconds_total`, `node_load1`, `node_memory_MemTotal_bytes`, `node_memory_MemAvailable_bytes`, `node_filesystem_avail_bytes`, `node_disk_*`, `node_network_receive_bytes_total`, `node_network_transmit_bytes_total` |
| cAdvisor | `container_cpu_usage_seconds_total`, `container_memory_working_set_bytes`, `container_spec_memory_limit_bytes`, `container_network_receive_bytes_total`, `container_network_transmit_bytes_total`, `container_fs_*`, `container_start_time_seconds`, `container_last_seen`, `container_oom_events_total` (+ label `compose_service`) |
| Blackbox | `probe_success`, `probe_duration_seconds` |
| Elasticsearch exporter | `elasticsearch_cluster_health_status`, `elasticsearch_jvm_memory_*`, `elasticsearch_indices_docs`, `elasticsearch_indices_indexing_index_total` |
| Prometheus | `up`, `ALERTS` |

## Recording rules

| Rule | Expression |
|---|---|
| `instance:node_cpu_utilisation:percent` | `100 * (1 - avg by (instance) (rate(node_cpu_seconds_total{mode="idle"}[2m])))` |
| `instance:node_memory_utilisation:percent` | `100 * (1 - node_memory_MemAvailable_bytes / node_memory_MemTotal_bytes)` |
| `instance:node_network_receive_bytes:rate2m` | `sum by (instance) (rate(node_network_receive_bytes_total{device!~"lo/veth.*/docker.*/br-.*/virbr.*/cni.*/flannel.*"}[2m]` |
| `instance:node_network_transmit_bytes:rate2m` | `sum by (instance) (rate(node_network_transmit_bytes_total{device!~"lo/veth.*/docker.*/br-.*/virbr.*/cni.*/flannel.*"}[2m` |
| `instance:node_filesystem_free:percent` | `100 * node_filesystem_avail_bytes{fstype!~"tmpfs/overlay/squashfs/ramfs/nsfs/fuse.*"} / node_filesystem_size_bytes{fstyp` |
| `name:container_cpu_usage:percent` | `sum by (name, compose_service) (rate(container_cpu_usage_seconds_total{name!=""}[2m])) * 100` |
| `name:container_memory_working_set:bytes` | `sum by (name, compose_service) (container_memory_working_set_bytes{name!=""})` |
| `name:container_network_receive_bytes:rate2m` | `sum by (name, compose_service) (rate(container_network_receive_bytes_total{name!=""}[2m]))` |
| `name:container_network_transmit_bytes:rate2m` | `sum by (name, compose_service) (rate(container_network_transmit_bytes_total{name!=""}[2m]))` |
| `service:cg_http_requests:rate5m` | `sum by (service) (rate(codeguardian_http_requests_total[5m]))` |
| `service:cg_http_errors:ratio5m` | `sum by (service) (rate(codeguardian_http_requests_total{status=~"5.."}[5m])) / sum by (service) (rate(codeguardian_http_` |
| `service:cg_http_latency_seconds:p95_5m` | `histogram_quantile(0.95, sum by (service, le) (rate(codeguardian_http_request_duration_seconds_bucket[5m])))` |
| `agent:cg_agent_tasks:rate5m` | `sum by (agent, state) (rate(codeguardian_agent_tasks_total[5m]))` |
| `agent:cg_agent_duration_seconds:p50_5m` | `histogram_quantile(0.50, sum by (agent, le) (rate(codeguardian_agent_task_duration_seconds_bucket[5m])))` |
| `agent:cg_agent_duration_seconds:p95_5m` | `histogram_quantile(0.95, sum by (agent, le) (rate(codeguardian_agent_task_duration_seconds_bucket[5m])))` |
| `agent:cg_agent_duration_seconds:p95_15m` | `histogram_quantile(0.95, sum by (agent, le) (rate(codeguardian_agent_task_duration_seconds_bucket[15m])))` |
| `agent:cg_agent_error_ratio:rate10m` | `sum by (agent) (rate(codeguardian_agent_tasks_total{state="failed"}[10m])) / sum by (agent) (rate(codeguardian_agent_tas` |
| `model:cg_llm_error_ratio:rate10m` | `sum by (gen_ai_request_model) (rate(gen_ai_client_operation_duration_seconds_count{error_type!=""}[10m])) / sum by (gen_` |

## How "restarts" and "container down" are measured

cAdvisor does not export Docker's restart counter. When Docker restarts a container, `container_start_time_seconds`
changes, so `changes(container_start_time_seconds[15m])` counts restarts. A container seen during the last hour that
has not reported for 60 s is **down** (`ContainerDown`). One-shot jobs (`*-setup`, `otel-python-init`) are excluded.
"Unhealthy" is detected by probing each service's `/health` (`CodeGuardianHealthCheckFailing`).

## Optional: the `cg_monitoring` library (`instrumentation/`)

The richer `cg_*` metrics (scans, PR decisions, validator rejections, per-tool calls) exist only if a service imports
`instrumentation/cg_monitoring` - see `docs/integration-guide.md`. The dashboards no longer depend on them.
