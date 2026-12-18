"""Test harness ONLY (used by test_live_http.py): a real uvicorn process exercising cg_monitoring
through a real LangGraph graph, so /metrics can be scraped over a real socket like Prometheus does.
The chat model is LangChain's fake model (no Azure call); everything else is the production code path."""
from typing import TypedDict

from fastapi import FastAPI
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage
from langgraph.graph import END, START, StateGraph

from cg_monitoring import record_pr_decision, setup_monitoring, track_scan
from cg_monitoring.langgraph_callback import CodeGuardianCallbackHandler

app = FastAPI()
setup_monitoring(app, service_name="orchestrator", configure_logs=True)


class S(TypedDict, total=False):
    out: str


def build():
    llm = GenericFakeChatModel(messages=iter([AIMessage(content="x", usage_metadata={"input_tokens": 50, "output_tokens": 10, "total_tokens": 60})] * 3))

    def scan(state):
        return {"out": llm.invoke("scan").content}

    def pr_gate(state):
        record_pr_decision("pass")
        return state

    g = StateGraph(S)
    g.add_node("scan", scan)
    g.add_node("pr_gate", pr_gate)
    g.add_edge(START, "scan")
    g.add_edge("scan", "pr_gate")
    g.add_edge("pr_gate", END)
    return g.compile()


CB = CodeGuardianCallbackHandler(graph="scan_workflow", node_to_agent={"scan": "scanner", "pr_gate": "pr_gate"},
                                 default_deployment="gpt-4.1")


@app.post("/scans/{scan_id}")
async def run_scan(scan_id: str):
    async with track_scan(mode="pr", scan_id=scan_id):
        await build().ainvoke({}, config={"callbacks": [CB]})
    return {"ok": True}
