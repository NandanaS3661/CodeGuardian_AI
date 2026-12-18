# Distributed tracing guide (OpenTelemetry → Tempo → Grafana)

## What is traced - without changing your code

`tracing/boot/sitecustomize.py` is put on each Python service's `PYTHONPATH` by the generated
`docker-compose.override.yml`. Python imports it automatically at start-up; it enables OpenTelemetry's official
auto-instrumentation from the `otel_python` volume:

| Instrumentation | Produces |
|---|---|
| FastAPI (ASGI) | one SERVER span per request: `POST /tasks`, `POST /scan` … with status, duration, `http.route` |
| httpx, requests | one CLIENT span per outgoing call (A2A → agents, → MCP servers, → Azure OpenAI) **and** the W3C `traceparent` header, so the called service continues the same trace |
| OpenAI SDK (`openai` ≥ 1.26, incl. Azure OpenAI and LangChain `ChatOpenAI`/`AzureChatOpenAI`) | `chat <model>` spans with token counts + `gen_ai_client_token_usage` / `gen_ai_client_operation_duration` metrics. **Prompts and completions are not recorded.** |
| logging | `otelTraceID`, `otelSpanID`, `otelServiceName` attributes on every log record |

Excluded: `/health`, `/ready`, `/metrics`, internal ASGI send/receive spans.

Result for one scan: `orchestrator POST /scan` → `orchestrator POST` (client) → `scanner-agent POST /tasks` →
`scanner-agent POST` (client) → `static-analysis-mcp POST /…` → … → `report-generator-agent chat gpt-4.1` — one trace ID,
parent/child links, and every failing span marked **error** with the exception.

This was tested live (see `tests/test_tracing_live.py`): real uvicorn services, real httpx/OpenAI SDK calls, decoded OTLP.

### Agent execution spans
Each A2A task is a server span in the agent service (the FastAPI endpoint that runs `handlers[skill]`), so agent
execution time and failures appear per agent in the *Traces* dashboard and the service graph. Per-skill durations and
success/failure are also in `codeguardian_agent_task_duration_seconds{agent,skill}` / `codeguardian_agent_tasks_total{state}`.

## Turn tracing on/off

* All services: `CG_TRACING_ENABLED=false` in `codeguardian-monitoring/.env`, then `docker compose up -d`.
* One service: `tracing: false` for it in `config/services.yml`, then `python3 scripts/discover_services.py --apply && docker compose up -d`.
* Sampling: `OTEL_SAMPLE_RATIO=0.2` traces 20 % of new requests (children follow their parent's decision).

## How to test tracing

1. Run a real scan (web UI or API).
2. Grafana → **CodeGuardian AI — Traces** → *Recent traces* → click a Trace ID → waterfall.
3. *Service graph* shows Orchestrator → agents → MCP edges with request rates and errors.
4. *Slowest operations* names the service/endpoint causing a delay; *Failed traces* lists traces with an error span.
5. In a span, **Logs for this span** opens Elasticsearch lines with the same `trace.otel_id`.
6. Command line: `./scripts/verify-monitoring.sh` (Ubuntu) / `scripts\windows\verify.ps1` (Windows).
7. Raw API: `docker compose exec grafana wget -qO- "http://tempo:3200/api/search?limit=5"`

## Log ↔ trace correlation

Log records carry `otelTraceID` automatically. Logstash maps it (and `otel_trace_id`) to **`trace.otel_id`**.
Whether it reaches Elasticsearch depends on your JSON formatter emitting record attributes:

* If your formatter already dumps extra record attributes → nothing to do.
* If it only writes a fixed set of keys, add **one line** to it, e.g. in the function that builds the log dict
  (`packages/shared/codeguardian_shared/…logging…`):

  ```python
  payload["otel_trace_id"] = getattr(record, "otelTraceID", None)   # OpenTelemetry trace id for Grafana/Kibana correlation
  ```

Your existing `trace_id` (from `trace_id_var`) keeps working and is stored as `trace.id`; Kibana dashboard
*6. Trace ID and Scan ID Log Search* shows both.

## Troubleshooting

| Symptom | Check |
|---|---|
| No traces at all | `docker compose logs otel-python-init` (must end with "installed"); `docker compose exec orchestrator env | grep OTEL_`; `docker compose logs orchestrator | grep cg-tracing` |
| `[cg-tracing] no OpenTelemetry packages for Python 3.x` | your image uses a Python outside 3.10–3.14 |
| `tracing skipped - image not built yet` during `--apply` | run `docker compose build`, then `discover_services.py --apply` again (deploy scripts do this) |
| Service fails to start after enabling tracing | set `tracing: false` for it, `--apply`, `docker compose up -d`, and send the error; tracing is designed to fail open |
| Traces but no service graph | wait 1–2 minutes; check `up{job="tempo"}` and that Prometheus runs with `--web.enable-remote-write-receiver` |
| Azure Monitor / Application Insights already configures OpenTelemetry in your code | set `tracing: false` for those services (only one tracer provider can be active) or point it at Tempo |
