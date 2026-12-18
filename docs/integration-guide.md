# Integration guide

## What your application already provides (no change needed)

| Capability | How |
|---|---|
| HTTP metrics + `/metrics` + `/health` | your `packages/shared/codeguardian_shared/service.py` (`codeguardian_http_*`) |
| Agent task metrics | your `packages/shared/codeguardian_shared/a2a.py` (`codeguardian_agent_tasks_*`) |
| Distributed tracing, LLM token metrics, trace IDs on log records | injected at runtime by the monitoring stack - see [tracing-guide.md](tracing-guide.md) |
| Logs into ELK | Filebeat reads every container's stdout - no change |

The only **optional** code change is one line in your JSON log formatter so Kibana/Grafana can jump from a trace to its
log lines (`otel_trace_id`, see tracing-guide.md). Everything below describes the **optional** `cg_monitoring` library
in `instrumentation/` for richer business metrics (scans, PR decisions, validator rejections). Nothing in the
dashboards or alerts requires it.

---

# Optional: the cg_monitoring library

> **Status:** the monitoring stack, dashboards, alerts and the `cg_monitoring` library are complete and tested.
> Wiring the library into **your** agent source files is the one step that depends on code that was not
> available when this package was built. Follow this guide (≈ 10–30 minutes), or share the repository
> and the edits can be made directly in your files.

Every change below is **additive**: nothing is removed or replaced, existing endpoints are reused,
and if `CG_METRICS_ENABLED=false` the library does nothing.

## 0. Get `cg_monitoring` into each image

Pick ONE per service (see `examples/Dockerfile.snippet`):

| Your compose `build:` | Do this |
|---|---|
| context is the repo root | add 2 lines to the Dockerfile: `COPY codeguardian-monitoring/instrumentation /opt/cg-monitoring` and `RUN pip install --no-cache-dir /opt/cg-monitoring` |
| context is the service folder (`build: ./agents/scanner`) | run `./codeguardian-monitoring/scripts/vendor-instrumentation.sh agents/scanner agents/validator …` – copies the package in and adds `prometheus-client` to `requirements.txt`. No Dockerfile change. |

`CG_SERVICE_NAME` is injected automatically by the generated `docker-compose.override.yml`.

## 1. Every HTTP service (FastAPI / Starlette / FastMCP)

Where the app object is created (usually `main.py` / `app.py` / `server.py`):

```python
from cg_monitoring import setup_monitoring, configure_logging
configure_logging()            # ONLY if the service has no structured logging yet
app = FastAPI(...)             # existing line
setup_monitoring(app)          # NEW – adds /metrics, HTTP metrics, /health + /ready if missing
```

* If the service **already has** `/health`, it is reused (not replaced).
* If it **already has** JSON/structured logging, keep it and call
  `from cg_monitoring import install_context_and_redaction; install_context_and_redaction()` instead
  of `configure_logging()` – this only adds `trace_id/scan_id/agent` fields and secret redaction.
* Flask service: `from cg_monitoring import instrument_flask; instrument_flask(app)`.
* Worker with no HTTP server: `from cg_monitoring import start_metrics_server; start_metrics_server(9464)`
  and set `port: 9464` for it in `config/services.yml`.
* Readiness checks (optional): `add_readiness_check("github_mcp", http_check("http://github-mcp:9003/health"))`.

## 2. Orchestrator (LangGraph) – scans, nodes, agents, LLM tokens, tools

```python
from cg_monitoring import track_scan
from cg_monitoring.langgraph_callback import CodeGuardianCallbackHandler

METRICS = CodeGuardianCallbackHandler(
    graph="scan_workflow",
    node_to_agent={"scan": "scanner", "validate": "validator", "build_report": "report",
                   "validate_report": "report_validator", "pr_gate": "pr_gate"},  # <- YOUR node names
)

async with track_scan(mode=request.mode, scan_id=request.scan_id) as scan:          # NEW
    result = await graph.ainvoke(state, config={"callbacks": [METRICS]})          # add config=
    if result.get("status") == "error":
        scan.set_status("failed")
```

This single handler records, from real LangGraph callback events:
`cg_workflow_node_*`, `cg_agent_executions_total`, `cg_agent_duration_seconds`, `cg_agent_errors_total`,
`cg_workflow_errors_total`, and for every LangChain chat-model call inside a node
`cg_llm_requests_total`, `cg_llm_tokens_total{token_type=prompt|completion}`, `cg_llm_request_duration_seconds`,
`cg_llm_errors_total` (429 / timeout / …) and estimated cost. LangChain tools → `cg_tool_calls_total`.

Tested against a real `StateGraph` (sync + async) in `tests/test_langgraph_callback.py`.

## 3. Agents running as separate services (A2A)

On the **agent side**, decorate the handler that does the work:

```python
from cg_monitoring import track_agent
@app.post("/run")
@track_agent("scanner")
async def run(req: ScanRequest): ...
```

Retries: `with track_agent("validator", attempt=n):` (attempt > 1 counts a retry) or `record_agent_retry("validator")`.

On the **caller side** (orchestrator → agent):

```python
from cg_monitoring import track_a2a_call
async with track_a2a_call("scanner") as call:
    resp = await client.post(SCANNER_URL, json=payload)
    if resp.status_code >= 400: call.mark_failed()
```

> If agents are separate services AND the orchestrator graph calls them, use `track_agent` in the agent
> service and `CodeGuardianCallbackHandler(..., record_agents=False)` in the orchestrator to avoid counting
> the same execution twice (node metrics are still recorded).

## 4. MCP servers and MCP calls

Server (FastMCP): `app = mcp.streamable_http_app(); setup_monitoring(app)` and optionally
`@track_tool_call("tool_name")` on tool functions. Client side:

```python
async with track_mcp_call("github", "create_pr_comment") as call:
    result = await session.call_tool("create_pr_comment", args)
    if result.isError: call.mark_failed()
```

## 5. LLM calls outside LangChain (raw `openai` SDK)

```python
from cg_monitoring import wrap_openai_client
client = wrap_openai_client(AzureOpenAI(...), agent="report")   # once, where the client is created
```

For streaming, pass `stream_options={"include_usage": True}` so token usage is reported.

**Cost:** copy `config/llm-pricing.example.json` → `config/llm-pricing.json`, enter your own per-1K prices,
mount it into the services and set `CG_LLM_PRICING_FILE`. Example override for one service:

```yaml
services:
  orchestrator:
    volumes: ["./codeguardian-monitoring/config/llm-pricing.json:/etc/cg/llm-pricing.json:ro"]
    environment: { CG_LLM_PRICING_FILE: /etc/cg/llm-pricing.json }
```

## 6. Business events – put each call where the event already happens

| Where in your code | Call |
|---|---|
| Validator rejects a finding | `record_validator_rejection("false_positive")` – use a **small fixed set** of reasons |
| Report Validation Agent finds a problem | `record_report_validation_failure("schema")` |
| Orchestrator rebuilds a report | `record_report_rebuild()` |
| PR Gate decides | `record_pr_decision("pass" / "fail" / "warn")` |
| Findings confirmed | `record_findings("high", count)` |
| Caught exception you want counted | `record_error("rag_retriever", exc)` |
| Tool call not via LangChain | `with track_tool_call("semgrep"): ...` |

## 7. Do / don't

* ✅ Labels only from small fixed sets (agent names, modes, statuses, severities).
* ❌ Never pass scan IDs, repo URLs, file paths, usernames or error messages as label values.
  (`scan_id` goes to **logs** via `track_scan(scan_id=...)`, where it is searchable in Kibana and Grafana as `cg.scan_id`.)
* ✅ After integrating, rebuild: `docker compose up -d --build`, run one real scan, then
  `./codeguardian-monitoring/scripts/verify-monitoring.sh`.

## 8. Checklist per service

- [ ] package available in image (step 0)
- [ ] `setup_monitoring(app)` (or `start_metrics_server`)
- [ ] logging: `configure_logging()` **or** `install_context_and_redaction()`
- [ ] agent handler decorated / graph callback added
- [ ] MCP / A2A / LLM calls wrapped
- [ ] `config/services.yml` port correct → `python3 scripts/discover_services.py --apply`
- [ ] target shows **UP** in Prometheus → Status → Targets
