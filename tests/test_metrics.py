"""Tests for the shared metric definitions and tracking helpers (real code paths, no fake values)."""
import asyncio

import pytest

from cg_monitoring import metrics as m
from cg_monitoring import (record_pr_decision, record_report_rebuild, record_validator_rejection,
                           track_a2a_call, track_agent, track_mcp_call, track_scan, track_tool_call)

SVC = "test-service"


def test_safe_label_limits_cardinality_and_strips_unsafe_chars():
    assert m.safe_label("Scanner Agent!") == "scanner_agent"
    assert m.safe_label("https://github.com/org/repo") == "https:_github.com_org_repo"[:48]
    assert len(m.safe_label("x" * 500)) == 48
    assert m.safe_label(None) == "unknown"
    assert m.safe_label("   ") == "unknown"


def test_required_metric_names_exist():
    names = {mt.name for mt in m.REGISTRY.collect()}
    required = ["cg_scans", "cg_scan_duration_seconds", "cg_agent_executions", "cg_agent_duration_seconds",
                "cg_agent_errors", "cg_agent_retries", "cg_tool_calls", "cg_llm_tokens", "cg_llm_requests",
                "cg_llm_errors", "cg_validator_rejections", "cg_report_rebuilds", "cg_pr_decisions",
                "cg_mcp_calls", "cg_a2a_calls", "cg_http_requests", "cg_llm_estimated_cost"]
    for r in required:
        assert r in names, r


def test_track_scan_success(sample):
    before = sample("cg_scans_total", service=SVC, mode="full", status="success")
    started = sample("cg_scans_started_total", service=SVC, mode="full")
    with track_scan("full", scan_id="abc-123"):
        pass
    assert sample("cg_scans_total", service=SVC, mode="full", status="success") == before + 1
    assert sample("cg_scans_started_total", service=SVC, mode="full") == started + 1
    assert sample("cg_scans_in_progress", service=SVC, mode="full") == 0


def test_track_scan_failure_and_timeout(sample):
    f0 = sample("cg_scans_total", service=SVC, mode="pr", status="failed")
    t0 = sample("cg_scans_total", service=SVC, mode="pr", status="timeout")
    with pytest.raises(ValueError):
        with track_scan("pr"):
            raise ValueError("boom")
    with pytest.raises(TimeoutError):
        with track_scan("pr"):
            raise TimeoutError()
    assert sample("cg_scans_total", service=SVC, mode="pr", status="failed") == f0 + 1
    assert sample("cg_scans_total", service=SVC, mode="pr", status="timeout") == t0 + 1


def test_scan_id_never_becomes_a_label():
    with track_scan("full", scan_id="SECRET-SCAN-ID-999"):
        pass
    text = m.generate_latest(m.REGISTRY).decode()
    assert "SECRET-SCAN-ID-999".lower() not in text.lower()


def test_track_agent_decorator_async_and_retry(sample):
    e0 = sample("cg_agent_errors_total", service=SVC, agent="validator", error_type="runtimeerror")
    r0 = sample("cg_agent_retries_total", service=SVC, agent="validator")
    ok0 = sample("cg_agent_executions_total", service=SVC, agent="validator", status="success")

    @track_agent("validator")
    async def validate():
        return 42

    @track_agent("validator", attempt=2)
    async def failing():
        raise RuntimeError("x")

    assert asyncio.run(validate()) == 42
    with pytest.raises(RuntimeError):
        asyncio.run(failing())
    assert sample("cg_agent_executions_total", service=SVC, agent="validator", status="success") == ok0 + 1
    assert sample("cg_agent_errors_total", service=SVC, agent="validator", error_type="runtimeerror") == e0 + 1
    assert sample("cg_agent_retries_total", service=SVC, agent="validator") == r0 + 1
    assert sample("cg_agent_duration_seconds_count", service=SVC, agent="validator") >= 2


def test_tool_inherits_agent_from_context(sample):
    before = sample("cg_tool_calls_total", service=SVC, agent="scanner", tool="semgrep", status="success")
    with track_agent("scanner"):
        with track_tool_call("semgrep"):
            pass
    assert sample("cg_tool_calls_total", service=SVC, agent="scanner", tool="semgrep", status="success") == before + 1


def test_mcp_and_a2a(sample):
    m0 = sample("cg_mcp_calls_total", service=SVC, mcp_server="github", tool="get_pr", status="error")
    a0 = sample("cg_a2a_calls_total", service=SVC, target_agent="report", status="timeout")
    with track_mcp_call("github", "get_pr") as call:
        call.mark_failed()  # e.g. MCP result had isError=True
    with pytest.raises(asyncio.TimeoutError):
        async def go():
            async with track_a2a_call("report"):
                raise asyncio.TimeoutError()
        asyncio.run(go())
    assert sample("cg_mcp_calls_total", service=SVC, mcp_server="github", tool="get_pr", status="error") == m0 + 1
    assert sample("cg_a2a_calls_total", service=SVC, target_agent="report", status="timeout") == a0 + 1


def test_business_events(sample):
    p0 = sample("cg_pr_decisions_total", service=SVC, decision="fail")
    v0 = sample("cg_validator_rejections_total", service=SVC, reason="false_positive")
    b0 = sample("cg_report_rebuilds_total", service=SVC)
    record_pr_decision("BLOCKED")
    record_validator_rejection("False Positive", count=3)
    record_report_rebuild()
    assert sample("cg_pr_decisions_total", service=SVC, decision="fail") == p0 + 1
    assert sample("cg_validator_rejections_total", service=SVC, reason="false_positive") == v0 + 3
    assert sample("cg_report_rebuilds_total", service=SVC) == b0 + 1
