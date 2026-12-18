"""Pattern: the LangGraph orchestrator.

1. Wrap each scan in track_scan(mode, scan_id)          -> cg_scans_*, scan duration p50/p95
2. Pass CodeGuardianCallbackHandler in the graph config -> node + agent timing/errors, LLM tokens, tool calls
3. Wrap outgoing A2A HTTP calls in track_a2a_call      -> cg_a2a_calls_total
4. Record report rebuilds, report-validation failures and the PR Gate decision where they happen.
"""
import httpx

from cg_monitoring import (
    record_findings, record_pr_decision, record_report_rebuild, record_report_validation_failure,
    track_a2a_call, track_scan,
)
from cg_monitoring.langgraph_callback import CodeGuardianCallbackHandler

# Map YOUR graph node names to agent names (left side = add_node("<name>", ...)).
NODE_TO_AGENT = {
    "scan": "scanner",
    "validate": "validator",
    "build_report": "report",
    "validate_report": "report_validator",
    "pr_gate": "pr_gate",
}
METRICS_CALLBACK = CodeGuardianCallbackHandler(graph="scan_workflow", node_to_agent=NODE_TO_AGENT)


async def run_scan(graph, request: dict) -> dict:
    mode = request.get("mode", "full")              # bounded values only: full | diff | pr
    async with track_scan(mode=mode, scan_id=request["scan_id"]) as scan:
        result = await graph.ainvoke(request, config={"callbacks": [METRICS_CALLBACK]})
        if result.get("status") == "error":         # graph returned an error payload without raising
            scan.set_status("failed")
        for sev, n in (result.get("severity_counts") or {}).items():
            record_findings(sev, n)
        return result


# ---- inside graph nodes / helpers -------------------------------------------------
async def call_agent(client: httpx.AsyncClient, agent: str, url: str, payload: dict) -> dict:
    async with track_a2a_call(agent) as call:
        resp = await client.post(url, json=payload, timeout=120)
        if resp.status_code >= 400:
            call.mark_failed()
        resp.raise_for_status()
        return resp.json()


def validate_report_node(state: dict) -> dict:
    problems = state.get("report_problems", [])
    for p in problems:
        record_report_validation_failure(p.get("check", "schema"))
    if problems and state.get("rebuild_allowed", True):
        record_report_rebuild()
    return state


def pr_gate_node(state: dict) -> dict:
    decision = "fail" if state.get("critical_findings") else "pass"   # your existing gate logic
    record_pr_decision(decision)
    return {**state, "pr_decision": decision}
