"""Run a REAL LangGraph StateGraph with the callback handler and check recorded metrics.

The chat model is LangChain's GenericFakeChatModel (a test double for the LLM network call
only); graph execution, callbacks and metric recording are all the real code paths.
"""
from typing import TypedDict

import pytest

pytest.importorskip("langgraph")
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel  # noqa: E402
from langchain_core.messages import AIMessage  # noqa: E402
from langchain_core.tools import tool  # noqa: E402
from langgraph.graph import END, START, StateGraph  # noqa: E402

from cg_monitoring.langgraph_callback import CodeGuardianCallbackHandler  # noqa: E402


class State(TypedDict, total=False):
    text: str


def build(fail_validate=False):
    model = GenericFakeChatModel(messages=iter([
        AIMessage(content="finding", usage_metadata={"input_tokens": 120, "output_tokens": 30, "total_tokens": 150}),
        AIMessage(content="ok", usage_metadata={"input_tokens": 80, "output_tokens": 20, "total_tokens": 100}),
    ]))

    @tool
    def semgrep_scan(path: str) -> str:
        """Run a scan."""
        return "0 issues"

    def scan(state):
        semgrep_scan.invoke({"path": "."})
        return {"text": model.invoke("scan this").content}

    def validate(state):
        if fail_validate:
            raise ValueError("validator crashed")
        return {"text": model.invoke("validate").content}

    g = StateGraph(State)
    g.add_node("scan", scan)
    g.add_node("validate", validate)
    g.add_edge(START, "scan")
    g.add_edge("scan", "validate")
    g.add_edge("validate", END)
    return g.compile()


def handler():
    return CodeGuardianCallbackHandler(graph="scan_workflow",
                                       node_to_agent={"scan": "scanner", "validate": "validator"},
                                       default_deployment="fake-deploy")


def test_nodes_agents_llm_tools_recorded(sample):
    n0 = sample("cg_workflow_node_executions_total", service="test-service", graph="scan_workflow", node="scan", status="success")
    a0 = sample("cg_agent_executions_total", service="test-service", agent="validator", status="success")
    t0 = sample("cg_llm_tokens_total", service="test-service", agent="scanner", deployment="fake-deploy", token_type="prompt")
    tool0 = sample("cg_tool_calls_total", service="test-service", agent="scanner", tool="semgrep_scan", status="success")
    build().invoke({"text": ""}, config={"callbacks": [handler()]})
    assert sample("cg_workflow_node_executions_total", service="test-service", graph="scan_workflow", node="scan", status="success") == n0 + 1
    assert sample("cg_agent_executions_total", service="test-service", agent="validator", status="success") == a0 + 1
    assert sample("cg_llm_tokens_total", service="test-service", agent="scanner", deployment="fake-deploy", token_type="prompt") == t0 + 120
    assert sample("cg_tool_calls_total", service="test-service", agent="scanner", tool="semgrep_scan", status="success") == tool0 + 1


def test_node_failure_and_workflow_error(sample):
    e0 = sample("cg_agent_errors_total", service="test-service", agent="validator", error_type="valueerror")
    w0 = sample("cg_workflow_errors_total", service="test-service", graph="scan_workflow", error_type="valueerror")
    with pytest.raises(ValueError):
        build(fail_validate=True).invoke({"text": ""}, config={"callbacks": [handler()]})
    assert sample("cg_agent_errors_total", service="test-service", agent="validator", error_type="valueerror") == e0 + 1
    assert sample("cg_workflow_errors_total", service="test-service", graph="scan_workflow", error_type="valueerror") == w0 + 1


def test_async_graph(sample):
    import asyncio
    n0 = sample("cg_workflow_node_executions_total", service="test-service", graph="scan_workflow", node="validate", status="success")
    asyncio.run(build().ainvoke({"text": ""}, config={"callbacks": [handler()]}))
    assert sample("cg_workflow_node_executions_total", service="test-service", graph="scan_workflow", node="validate", status="success") == n0 + 1
