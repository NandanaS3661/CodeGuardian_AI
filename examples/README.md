# Integration examples

Copy-paste patterns for wiring `cg_monitoring` into the **real** CodeGuardian AI code paths.
They are reference snippets (not deployed services). Pick the one matching each of your services;
`docs/integration-guide.md` explains every step and which file of your repo each pattern belongs to.

| File | Use it for |
|---|---|
| `fastapi_agent_service.py` | Any FastAPI service (Scanner / Validator / Report / Report Validator / PR Gate agent, API) |
| `langgraph_orchestrator.py` | The LangGraph orchestrator: scan lifecycle, node/agent timing, A2A calls |
| `mcp_server.py` | Repository / Analysis / GitHub MCP servers built with FastMCP |
| `mcp_and_llm_clients.py` | Calling MCP servers and Azure OpenAI from an agent |
| `Dockerfile.snippet` | Getting `cg_monitoring` into each image |
