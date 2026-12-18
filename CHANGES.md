# Changes in v2 (ELK, tracing, Slack, dashboards on real metrics)

## Added
| Path | What |
|---|---|
| `elk/filebeat/filebeat.yml` | Filebeat log agent: all container logs, Docker metadata, multi-line tracebacks |
| `elk/logstash/config/logstash.yml`, `elk/logstash/pipeline/codeguardian.conf` | parsing pipeline (JSON field aliases, ECS fields, traceback extraction, secret redaction), persistent queue + DLQ |
| `elk/setup/es-setup.sh`, `elk/setup/index-template.json` | users/roles, ILM retention, index template |
| `elk/setup/kibana-setup.sh`, `elk/kibana/saved-objects.ndjson` | 6 Kibana dashboards, 23 Lens visualizations, 7 saved searches, data view |
| `elk/metricbeat/metricbeat.yml` + `metricbeat`, `metricbeat-setup`, `metricbeat-dashboards` services | host + container metrics into Elasticsearch → Kibana dashboard *7. Infrastructure & Containers* + Elastic's official Metricbeat dashboards |
| `tracing/tempo.yaml` | Grafana Tempo (traces, span metrics, service graph) |
| `tracing/boot/sitecustomize.py`, `tracing/install-otel.sh`, `tracing/otel-requirements.txt` | zero-code OpenTelemetry injection (FastAPI, httpx, requests, OpenAI SDK, logging) |
| `prometheus/rules/llm-pricing.yml`, `scripts/build_llm_pricing_rules.py` | LLM token/cost recording rules from your pricing file |
| `grafana/dashboards/codeguardian/traces.json` | Traces dashboard (service graph, slow/failed traces) |
| `scripts/demo-alerts.sh`, `scripts/generate-secrets.sh`, `scripts/build_kibana_objects.py` | live alert demo, secrets, Kibana objects |
| `scripts/windows/*.ps1` | Windows/Docker Desktop: setup-env, start, status, verify, demo-alerts, stop |
| `docs/slack-alerts.md`, `docs/tracing-guide.md`, `docs/windows-local-guide.md` | guides |
| `tests/test_tracing_live.py`, `tests/tracing_apps/` | live tracing test |

## Changed
| Path | Change |
|---|---|
| `docker-compose.yml` | + Elasticsearch, Logstash, Kibana, Filebeat, es-setup, kibana-setup, ES exporter, Tempo, otel-python-init; private `monitoring` network (internal); Prometheus OTLP + remote-write receivers |
| `scripts/discover_services.py` | joins services to the `monitoring` network **instead of** `default` (keeps internal/public/egress isolation); injects tracing while keeping each image's `PYTHONPATH`; `tracing:` flag; web UI not scraped by default |
| `prometheus/prometheus.yml` | OTLP config; jobs for Elasticsearch exporter and Tempo; Loki/Alloy jobs removed |
| `prometheus/rules/*` | alerts and recording rules use `codeguardian_http_*`, `codeguardian_agent_tasks_*`, trace and `gen_ai` metrics; CPU threshold 80 %; new: ContainerDown, ContainerHighCpu, AgentExecutionTooSlow, HighAgentFailureRate, ServiceCallFailures, ELK and Tempo alerts |
| `grafana/dashboards/codeguardian/*.json` (via `scripts/build_dashboards.py`) | rebuilt on your real metric names; panels that needed metrics your app does not emit were replaced by real alternatives (traces, gen_ai) |
| `grafana/provisioning/datasources/datasources.yml` | Loki → Elasticsearch; + Tempo (trace ⇄ logs ⇄ metrics) |
| `scripts/configure_alerting.py` | `SLACK_WEBHOOK_URL` / `SLACK_CHANNEL`; richer Slack messages with action + links |
| `scripts/deploy.sh`, `health-check.sh`, `verify-monitoring.sh`, `setup-vm.sh` | build before discovery, ELK/tracing/LLM checks, Slack auto-config |
| `.env.example` | ELK, tracing, Slack variables; local Grafana password guidance |

## Removed
| Path | Why |
|---|---|
| `loki/` (Loki + Alloy) | replaced by ELK - avoids collecting and storing every log twice |

## Not changed
Your application code, Dockerfiles, root `docker-compose.yml` and `config/services.yml`. The optional
`instrumentation/` library and `examples/` are kept as they were.
