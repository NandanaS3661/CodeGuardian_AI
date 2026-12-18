"""LLM usage / cost / error instrumentation."""
import json
from types import SimpleNamespace

import pytest

from cg_monitoring import llm, track_agent, track_llm_call, wrap_openai_client


class RateLimitError(Exception):
    status_code = 429


@pytest.fixture
def pricing(tmp_path, monkeypatch):
    f = tmp_path / "pricing.json"
    f.write_text(json.dumps({"currency": "USD", "deployments": {
        "test-deploy": {"prompt_per_1k": 0.5, "completion_per_1k": 1.0},
        "unpriced": {"prompt_per_1k": None, "completion_per_1k": None}}}))
    monkeypatch.setenv("CG_LLM_PRICING_FILE", str(f))
    from cg_monitoring.config import reset_settings
    reset_settings()
    llm.reset_pricing()
    yield
    llm.reset_pricing()


def test_tokens_and_configured_cost(sample, pricing):
    c0 = sample("cg_llm_estimated_cost_total", service="test-service", agent="report", deployment="test-deploy", currency="usd")
    p0 = sample("cg_llm_tokens_total", service="test-service", agent="report", deployment="test-deploy", token_type="prompt")
    with track_agent("report"):
        with track_llm_call("test-deploy") as call:
            call.record_response(SimpleNamespace(usage=SimpleNamespace(prompt_tokens=1000, completion_tokens=2000)))
    assert sample("cg_llm_tokens_total", service="test-service", agent="report", deployment="test-deploy", token_type="prompt") == p0 + 1000
    assert sample("cg_llm_estimated_cost_total", service="test-service", agent="report", deployment="test-deploy", currency="usd") == pytest.approx(c0 + 2.5)


def test_no_cost_without_price(sample, pricing):
    with track_llm_call("unpriced", agent="scanner") as call:
        call.record_usage(500, 100)
    assert sample("cg_llm_estimated_cost_total", service="test-service", agent="scanner", deployment="unpriced", currency="usd") == 0
    assert sample("cg_llm_tokens_total", service="test-service", agent="scanner", deployment="unpriced", token_type="prompt") >= 500


def test_error_classification(sample):
    e0 = sample("cg_llm_errors_total", service="test-service", agent="scanner", deployment="d1", error_type="rate_limit")
    with pytest.raises(RateLimitError):
        with track_llm_call("d1", agent="scanner"):
            raise RateLimitError()
    assert sample("cg_llm_errors_total", service="test-service", agent="scanner", deployment="d1", error_type="rate_limit") == e0 + 1
    assert llm.classify_llm_error(TimeoutError()) == "timeout"
    assert llm.classify_llm_error(type("APITimeoutError", (Exception,), {})()) == "timeout"
    assert llm.classify_llm_error(type("AuthenticationError", (Exception,), {})()) == "auth"
    assert llm.classify_llm_error(type("X", (Exception,), {"status_code": 503})()) == "server"


def test_wrap_openai_client(sample):
    class Completions:
        def create(self, **kwargs):
            return SimpleNamespace(usage=SimpleNamespace(prompt_tokens=7, completion_tokens=3))
    client = SimpleNamespace(chat=SimpleNamespace(completions=Completions()))
    wrap_openai_client(client, agent="pr_gate")
    wrap_openai_client(client, agent="pr_gate")  # idempotent
    before = sample("cg_llm_requests_total", service="test-service", agent="pr_gate", deployment="gpt-x", status="success")
    client.chat.completions.create(model="gpt-x", messages=[])
    assert sample("cg_llm_requests_total", service="test-service", agent="pr_gate", deployment="gpt-x", status="success") == before + 1
    assert sample("cg_llm_tokens_total", service="test-service", agent="pr_gate", deployment="gpt-x", token_type="completion") >= 3
