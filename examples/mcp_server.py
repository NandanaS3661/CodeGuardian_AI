"""Pattern: an MCP server built with the official MCP Python SDK (FastMCP), streamable HTTP transport.

FastMCP's HTTP app is a Starlette app, so setup_monitoring() works on it directly.
Tool functions are wrapped with track_tool_call so each tool's success/failure/latency is visible.
"""
from mcp.server.fastmcp import FastMCP

from cg_monitoring import configure_logging, setup_monitoring, track_tool_call

configure_logging()
mcp = FastMCP("analysis-mcp")


@mcp.tool()
@track_tool_call("run_semgrep", agent="analysis_mcp")
def run_semgrep(path: str) -> dict:
    ...  # your existing implementation
    return {"findings": []}


app = mcp.streamable_http_app()
setup_monitoring(app, service_name="analysis-mcp")
# run with: uvicorn mcp_server:app --host 0.0.0.0 --port 9001
