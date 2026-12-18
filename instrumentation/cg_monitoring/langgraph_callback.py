"""LangChain / LangGraph callback handler that instruments a real graph run
WITHOUT editing each node.

Usage (one-line change where the orchestrator invokes the graph)::

    from cg_monitoring.langgraph_callback import CodeGuardianCallbackHandler

    handler = CodeGuardianCallbackHandler(
        graph="scan_workflow",
        node_to_agent={"scan": "scanner", "validate": "validator", "report": "report",
                       "validate_report": "report_validator", "pr_gate": "pr_gate"},
    )
    result = await graph.ainvoke(state, config={"callbacks": [handler]})

What it records (all from real callback events):
  * cg_workflow_node_executions_total / cg_workflow_node_duration_seconds  (every node)
  * cg_agent_executions_total / cg_agent_duration_seconds / cg_agent_errors_total
    (nodes listed in node_to_agent; set record_agents=False if you already use @track_agent)
  * cg_workflow_errors_total (graph-level failures)
  * cg_llm_requests_total / cg_llm_tokens_total / cg_llm_request_duration_seconds / cg_llm_errors_total
    (LLM calls made through LangChain chat models, attributed to the calling node's agent)
  * cg_tool_calls_total / cg_tool_call_duration_seconds (LangChain tools)
"""
from __future__ import annotations

import logging
import threading
import time
from typing import Any
from uuid import UUID

from . import metrics as m
from .llm import classify_llm_error, record_llm_usage
from .tracking import error_type_of

logger = logging.getLogger("cg_monitoring")

try:  # langchain-core is optional: only needed if you use this handler.
    from langchain_core.callbacks import BaseCallbackHandler
except ImportError:  # pragma: no cover
    BaseCallbackHandler = object  # type: ignore[assignment,misc]

# LangGraph uses these exceptions for control flow (interrupts, Command(goto=...)); they are not failures.
_CONTROL_FLOW = {"GraphInterrupt", "NodeInterrupt", "GraphBubbleUp", "ParentCommand"}


def _is_control_flow(exc: BaseException) -> bool:
    return any(cls.__name__ in _CONTROL_FLOW for cls in type(exc).__mro__)


class CodeGuardianCallbackHandler(BaseCallbackHandler):  # type: ignore[misc]
    raise_error = False
    run_inline = True

    def __init__(self, graph: str = "workflow", node_to_agent: dict[str, str] | None = None,
                 record_agents: bool = True, default_deployment: str | None = None) -> None:
        if BaseCallbackHandler is object:  # pragma: no cover
            raise ImportError("CodeGuardianCallbackHandler requires langchain-core")
        super().__init__()
        self.graph = m.safe_label(graph)
        self.node_to_agent = {k: m.safe_label(v) for k, v in (node_to_agent or {}).items()}
        self.record_agents = record_agents
        self.default_deployment = default_deployment
        self._lock = threading.Lock()
        self._nodes: dict[UUID, tuple[str, float]] = {}
        self._roots: dict[UUID, float] = {}
        self._llm: dict[UUID, tuple[str, str, float]] = {}
        self._tools: dict[UUID, tuple[str, str, float]] = {}

    # ------------------------------------------------------------------ #
    def _agent_for(self, metadata: dict | None) -> str:
        node = (metadata or {}).get("langgraph_node")
        if node is None:
            return "unknown"
        return self.node_to_agent.get(node, m.safe_label(node))

    # ------------------------------------------------------------------ #
    # Chains = graph + nodes
    # ------------------------------------------------------------------ #
    def on_chain_start(self, serialized: dict | None, inputs: Any, *, run_id: UUID,
                       parent_run_id: UUID | None = None, tags: list[str] | None = None,
                       metadata: dict | None = None, **kwargs: Any) -> None:
        now = time.perf_counter()
        name = kwargs.get("name") or (serialized or {}).get("name")
        node = (metadata or {}).get("langgraph_node")
        with self._lock:
            if parent_run_id is None:
                self._roots[run_id] = now
            elif node and name == node and not str(node).startswith("__"):
                self._nodes[run_id] = (node, now)

    def _finish_node(self, run_id: UUID, error: BaseException | None) -> None:
        with self._lock:
            item = self._nodes.pop(run_id, None)
        if item is None:
            return
        node, start = item
        duration = time.perf_counter() - start
        svc = m.service_label()
        node_l = m.safe_label(node)
        failed = error is not None and not _is_control_flow(error)
        status = "error" if failed else "success"
        m.WORKFLOW_NODES.labels(svc, self.graph, node_l, status).inc()
        m.WORKFLOW_NODE_DURATION.labels(svc, self.graph, node_l).observe(duration)
        agent = self.node_to_agent.get(node)
        if self.record_agents and agent:
            m.AGENT_EXECUTIONS.labels(svc, agent, status).inc()
            m.AGENT_DURATION.labels(svc, agent).observe(duration)
            if failed:
                m.AGENT_ERRORS.labels(svc, agent, error_type_of(error)).inc()
        logger.log(logging.ERROR if failed else logging.INFO,
                   "workflow.node_failed" if failed else "workflow.node_completed",
                   extra={"cg": {"event": "workflow.node_failed" if failed else "workflow.node_completed",
                                 "graph": self.graph, "node": node_l, "agent": agent,
                                 "duration_ms": round(duration * 1000, 2),
                                 "error_code": error_type_of(error) if failed else None}})

    def on_chain_end(self, outputs: Any, *, run_id: UUID, **kwargs: Any) -> None:
        with self._lock:
            self._roots.pop(run_id, None)
        self._finish_node(run_id, None)

    def on_chain_error(self, error: BaseException, *, run_id: UUID, **kwargs: Any) -> None:
        with self._lock:
            is_root = self._roots.pop(run_id, None) is not None
        self._finish_node(run_id, error)
        if is_root and not _is_control_flow(error):
            m.WORKFLOW_ERRORS.labels(m.service_label(), self.graph, error_type_of(error)).inc()

    # ------------------------------------------------------------------ #
    # LLM calls
    # ------------------------------------------------------------------ #
    def _llm_start(self, run_id: UUID, metadata: dict | None, kwargs: dict) -> None:
        params = kwargs.get("invocation_params") or {}
        deployment = (params.get("deployment_name") or params.get("azure_deployment") or params.get("model")
                      or params.get("model_name") or (metadata or {}).get("ls_model_name")
                      or self.default_deployment or "unknown")
        with self._lock:
            self._llm[run_id] = (self._agent_for(metadata), str(deployment), time.perf_counter())

    def on_chat_model_start(self, serialized: dict | None, messages: Any, *, run_id: UUID,
                            metadata: dict | None = None, **kwargs: Any) -> None:
        self._llm_start(run_id, metadata, kwargs)

    def on_llm_start(self, serialized: dict | None, prompts: Any, *, run_id: UUID,
                     metadata: dict | None = None, **kwargs: Any) -> None:
        self._llm_start(run_id, metadata, kwargs)

    def on_llm_end(self, response: Any, *, run_id: UUID, **kwargs: Any) -> None:
        with self._lock:
            item = self._llm.pop(run_id, None)
        if item is None:
            return
        agent, deployment, start = item
        llm_output = getattr(response, "llm_output", None) or {}
        if deployment == "unknown":
            deployment = llm_output.get("model_name") or llm_output.get("model") or deployment
        prompt = completion = 0
        found = False
        for gen_list in getattr(response, "generations", []) or []:
            for gen in gen_list:
                usage = getattr(getattr(gen, "message", None), "usage_metadata", None)
                if usage:
                    prompt += int(usage.get("input_tokens", 0) or 0)
                    completion += int(usage.get("output_tokens", 0) or 0)
                    found = True
        if not found:
            tu = llm_output.get("token_usage") or llm_output.get("usage") or {}
            prompt = int(tu.get("prompt_tokens", tu.get("input_tokens", 0)) or 0)
            completion = int(tu.get("completion_tokens", tu.get("output_tokens", 0)) or 0)
        svc = m.service_label()
        dep = m.safe_label(deployment)
        m.LLM_REQUESTS.labels(svc, agent, dep, "success").inc()
        m.LLM_DURATION.labels(svc, agent, dep).observe(time.perf_counter() - start)
        record_llm_usage(deployment, prompt, completion, agent)

    def on_llm_error(self, error: BaseException, *, run_id: UUID, **kwargs: Any) -> None:
        with self._lock:
            item = self._llm.pop(run_id, None)
        if item is None:
            return
        agent, deployment, start = item
        svc = m.service_label()
        dep = m.safe_label(deployment)
        m.LLM_REQUESTS.labels(svc, agent, dep, "error").inc()
        m.LLM_ERRORS.labels(svc, agent, dep, classify_llm_error(error)).inc()
        m.LLM_DURATION.labels(svc, agent, dep).observe(time.perf_counter() - start)

    # ------------------------------------------------------------------ #
    # Tools
    # ------------------------------------------------------------------ #
    def on_tool_start(self, serialized: dict | None, input_str: str, *, run_id: UUID,
                      metadata: dict | None = None, **kwargs: Any) -> None:
        name = kwargs.get("name") or (serialized or {}).get("name") or "unknown"
        with self._lock:
            self._tools[run_id] = (self._agent_for(metadata), m.safe_label(name), time.perf_counter())

    def _tool_done(self, run_id: UUID, status: str) -> None:
        with self._lock:
            item = self._tools.pop(run_id, None)
        if item is None:
            return
        agent, tool, start = item
        svc = m.service_label()
        m.TOOL_CALLS.labels(svc, agent, tool, status).inc()
        m.TOOL_CALL_DURATION.labels(svc, tool).observe(time.perf_counter() - start)

    def on_tool_end(self, output: Any, *, run_id: UUID, **kwargs: Any) -> None:
        status = "error" if getattr(output, "status", None) == "error" else "success"
        self._tool_done(run_id, status)

    def on_tool_error(self, error: BaseException, *, run_id: UUID, **kwargs: Any) -> None:
        self._tool_done(run_id, "error")
