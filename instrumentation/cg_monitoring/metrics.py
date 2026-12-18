"""Shared Prometheus metric definitions for every CodeGuardian AI Python service.

All metrics live in ONE module so every service exports identical names, types,
labels and buckets. Dashboards and alert rules depend on these names; see
docs/metrics-reference.md before renaming anything.

Cardinality rules (enforced by ``safe_label``):
  * never put scan IDs, repository URLs, user names, file paths or raw error
    messages into labels;
  * labels are lower-cased, restricted to [a-z0-9_.:-] and truncated to 48 chars.
"""
from __future__ import annotations

import os
import re

from prometheus_client import (
    CONTENT_TYPE_LATEST,
    CollectorRegistry,
    Counter,
    Gauge,
    Histogram,
    REGISTRY,
    generate_latest,
)

from .config import get_settings

# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #
_LABEL_RE = re.compile(r"[^a-z0-9_.:\-]+")
_MAX_LABEL_LEN = 48


def safe_label(value: object, default: str = "unknown") -> str:
    """Normalise a label value so it can never explode cardinality or leak data."""
    if value is None:
        return default
    text = str(value).strip().lower()
    if not text:
        return default
    text = _LABEL_RE.sub("_", text).strip("_")
    return (text[:_MAX_LABEL_LEN] or default)


def service_label() -> str:
    return safe_label(get_settings().service_name, "unknown-service")


def _multiprocess() -> bool:
    return bool(os.getenv("PROMETHEUS_MULTIPROC_DIR") or os.getenv("prometheus_multiproc_dir"))


def _gauge(name: str, doc: str, labels: list[str], mode: str = "livesum") -> Gauge:
    kwargs = {"multiprocess_mode": mode} if _multiprocess() else {}
    return Gauge(name, doc, labels, **kwargs)


# Buckets ---------------------------------------------------------------------
HTTP_BUCKETS = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30, 60)
AGENT_BUCKETS = (0.1, 0.25, 0.5, 1, 2.5, 5, 10, 20, 30, 60, 120, 300, 600)
SCAN_BUCKETS = (1, 5, 10, 30, 60, 120, 180, 300, 600, 900, 1200, 1800, 3600)
LLM_BUCKETS = (0.25, 0.5, 1, 2, 3, 5, 8, 13, 20, 30, 60, 120)
CALL_BUCKETS = (0.01, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30, 60)

# --------------------------------------------------------------------------- #
# Service / HTTP
# --------------------------------------------------------------------------- #
SERVICE_INFO = _gauge(
    "cg_service_info",
    "Static info about the running service (value is always 1).",
    ["service", "version", "environment"],
    mode="max",
)
HTTP_REQUESTS = Counter(
    "cg_http_requests_total",
    "HTTP requests handled, by route template and status code.",
    ["service", "method", "route", "status_code"],
)
HTTP_DURATION = Histogram(
    "cg_http_request_duration_seconds",
    "HTTP request latency in seconds.",
    ["service", "method", "route"],
    buckets=HTTP_BUCKETS,
)
HTTP_IN_PROGRESS = _gauge(
    "cg_http_requests_in_progress",
    "HTTP requests currently being processed.",
    ["service"],
)
HEALTH_CHECK_STATUS = _gauge(
    "cg_health_check_status",
    "Result of the last readiness dependency check (1=ok, 0=failed).",
    ["service", "check"],
    mode="max",
)
ERRORS = Counter(
    "cg_errors_total",
    "Application errors / unhandled exceptions, by component and exception type.",
    ["service", "component", "error_type"],
)

# --------------------------------------------------------------------------- #
# Scans
# --------------------------------------------------------------------------- #
SCANS_STARTED = Counter(
    "cg_scans_started_total",
    "Scans initiated.",
    ["service", "mode"],
)
SCANS = Counter(
    "cg_scans_total",
    "Scans finished, by final status (success | failed | timeout | cancelled).",
    ["service", "mode", "status"],
)
SCAN_DURATION = Histogram(
    "cg_scan_duration_seconds",
    "End-to-end scan duration in seconds.",
    ["service", "mode", "status"],
    buckets=SCAN_BUCKETS,
)
SCANS_IN_PROGRESS = _gauge(
    "cg_scans_in_progress",
    "Scans currently running.",
    ["service", "mode"],
)
FINDINGS = Counter(
    "cg_findings_total",
    "Findings produced, by severity (after validation).",
    ["service", "severity"],
)

# --------------------------------------------------------------------------- #
# Agents / workflow
# --------------------------------------------------------------------------- #
AGENT_EXECUTIONS = Counter(
    "cg_agent_executions_total",
    "Agent executions, by agent and status (success | error).",
    ["service", "agent", "status"],
)
AGENT_DURATION = Histogram(
    "cg_agent_duration_seconds",
    "Agent execution duration in seconds.",
    ["service", "agent"],
    buckets=AGENT_BUCKETS,
)
AGENT_ERRORS = Counter(
    "cg_agent_errors_total",
    "Agent failures, by exception type.",
    ["service", "agent", "error_type"],
)
AGENT_RETRIES = Counter(
    "cg_agent_retries_total",
    "Agent retries (each retry attempt after the first).",
    ["service", "agent"],
)
AGENTS_IN_PROGRESS = _gauge(
    "cg_agents_in_progress",
    "Agent executions currently running.",
    ["service", "agent"],
)
WORKFLOW_NODES = Counter(
    "cg_workflow_node_executions_total",
    "LangGraph node executions, by graph node and status.",
    ["service", "graph", "node", "status"],
)
WORKFLOW_NODE_DURATION = Histogram(
    "cg_workflow_node_duration_seconds",
    "LangGraph node execution duration in seconds.",
    ["service", "graph", "node"],
    buckets=AGENT_BUCKETS,
)
WORKFLOW_ERRORS = Counter(
    "cg_workflow_errors_total",
    "Workflow (graph-level) errors, by exception type.",
    ["service", "graph", "error_type"],
)

# --------------------------------------------------------------------------- #
# Tools, MCP and A2A
# --------------------------------------------------------------------------- #
TOOL_CALLS = Counter(
    "cg_tool_calls_total",
    "Tool calls made by agents, by status (success | error).",
    ["service", "agent", "tool", "status"],
)
TOOL_CALL_DURATION = Histogram(
    "cg_tool_call_duration_seconds",
    "Tool call duration in seconds.",
    ["service", "tool"],
    buckets=CALL_BUCKETS,
)
MCP_CALLS = Counter(
    "cg_mcp_calls_total",
    "MCP calls, by MCP server, tool and status (success | error | timeout).",
    ["service", "mcp_server", "tool", "status"],
)
MCP_CALL_DURATION = Histogram(
    "cg_mcp_call_duration_seconds",
    "MCP call duration in seconds.",
    ["service", "mcp_server"],
    buckets=CALL_BUCKETS,
)
A2A_CALLS = Counter(
    "cg_a2a_calls_total",
    "Agent-to-agent (A2A) calls, by target agent and status (success | error | timeout).",
    ["service", "target_agent", "status"],
)
A2A_CALL_DURATION = Histogram(
    "cg_a2a_call_duration_seconds",
    "A2A call duration in seconds.",
    ["service", "target_agent"],
    buckets=AGENT_BUCKETS,
)

# --------------------------------------------------------------------------- #
# LLM
# --------------------------------------------------------------------------- #
LLM_REQUESTS = Counter(
    "cg_llm_requests_total",
    "LLM requests, by agent, model deployment and status (success | error).",
    ["service", "agent", "deployment", "status"],
)
LLM_DURATION = Histogram(
    "cg_llm_request_duration_seconds",
    "LLM request latency in seconds.",
    ["service", "agent", "deployment"],
    buckets=LLM_BUCKETS,
)
LLM_TOKENS = Counter(
    "cg_llm_tokens_total",
    "LLM tokens consumed, by token_type (prompt | completion).",
    ["service", "agent", "deployment", "token_type"],
)
LLM_ERRORS = Counter(
    "cg_llm_errors_total",
    "LLM errors, by error_type (rate_limit | timeout | auth | bad_request | content_filter | server | connection | other).",
    ["service", "agent", "deployment", "error_type"],
)
LLM_COST = Counter(
    "cg_llm_estimated_cost_total",
    "Estimated LLM cost, computed from the configurable pricing file (CG_LLM_PRICING_FILE).",
    ["service", "agent", "deployment", "currency"],
)

# --------------------------------------------------------------------------- #
# Validation, reports and PR gate
# --------------------------------------------------------------------------- #
VALIDATOR_REJECTIONS = Counter(
    "cg_validator_rejections_total",
    "Findings rejected by the Validator Agent, by bounded reason category.",
    ["service", "reason"],
)
REPORT_VALIDATION_FAILURES = Counter(
    "cg_report_validation_failures_total",
    "Report Validation Agent failures, by bounded check name.",
    ["service", "check"],
)
REPORT_REBUILDS = Counter(
    "cg_report_rebuilds_total",
    "Times a report had to be rebuilt after failing validation.",
    ["service"],
)
PR_DECISIONS = Counter(
    "cg_pr_decisions_total",
    "PR Gate decisions (pass | fail | warn | error).",
    ["service", "decision"],
)


# --------------------------------------------------------------------------- #
# Exposition
# --------------------------------------------------------------------------- #
def register_service_info() -> None:
    s = get_settings()
    SERVICE_INFO.labels(
        service=service_label(),
        version=safe_label(s.service_version),
        environment=safe_label(s.environment),
    ).set(1)


def metrics_payload() -> tuple[bytes, str]:
    """Return (body, content_type) for a /metrics response.

    Supports prometheus_client multiprocess mode (gunicorn / uvicorn --workers N)
    when PROMETHEUS_MULTIPROC_DIR is set.
    """
    if _multiprocess():
        from prometheus_client import multiprocess

        registry = CollectorRegistry()
        multiprocess.MultiProcessCollector(registry)
        return generate_latest(registry), CONTENT_TYPE_LATEST
    return generate_latest(REGISTRY), CONTENT_TYPE_LATEST


def start_metrics_server(port: int | None = None, addr: str = "0.0.0.0") -> None:
    """Expose /metrics on its own port, for workers that have no HTTP server."""
    from prometheus_client import start_http_server

    register_service_info()
    start_http_server(port or get_settings().metrics_port, addr=addr)
