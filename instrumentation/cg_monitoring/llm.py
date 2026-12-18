"""LLM usage, latency, error and cost instrumentation.

Pricing is NEVER hard-coded. Cost is only recorded for deployments listed in the
JSON file pointed to by ``CG_LLM_PRICING_FILE`` (see config/llm-pricing.example.json).
If no price is configured for a deployment, tokens are still counted but no cost
is recorded and a single warning is logged.
"""
from __future__ import annotations

import json
import logging
import threading
import time
from typing import Any

from . import context as ctx
from . import metrics as m
from .config import get_settings
from .tracking import is_timeout

logger = logging.getLogger("cg_monitoring")

# --------------------------------------------------------------------------- #
# Pricing
# --------------------------------------------------------------------------- #
_pricing_lock = threading.Lock()
_pricing: dict[str, Any] | None = None
_warned: set[str] = set()


def load_pricing(path: str | None = None) -> dict[str, Any]:
    """Load {"currency": "USD", "deployments": {name: {"prompt_per_1k": x, "completion_per_1k": y}}}."""
    global _pricing
    with _pricing_lock:
        if _pricing is not None and path is None:
            return _pricing
        path = path or get_settings().pricing_file
        data: dict[str, Any] = {"currency": "USD", "deployments": {}}
        if path:
            try:
                with open(path, encoding="utf-8") as fh:
                    raw = json.load(fh)
                data["currency"] = str(raw.get("currency", "USD"))
                for name, price in (raw.get("deployments") or {}).items():
                    p = price.get("prompt_per_1k")
                    c = price.get("completion_per_1k")
                    if isinstance(p, (int, float)) and isinstance(c, (int, float)):
                        data["deployments"][m.safe_label(name)] = {"prompt_per_1k": float(p), "completion_per_1k": float(c)}
            except FileNotFoundError:
                logger.warning("cg_monitoring: pricing file %s not found; LLM cost will not be estimated", path)
            except (ValueError, AttributeError):
                logger.warning("cg_monitoring: pricing file %s is invalid JSON; LLM cost will not be estimated", path)
        _pricing = data
        return data


def reset_pricing() -> None:
    global _pricing
    with _pricing_lock:
        _pricing = None
        _warned.clear()


def estimate_cost(deployment: str, prompt_tokens: int, completion_tokens: int) -> tuple[float, str] | None:
    pricing = load_pricing()
    price = pricing["deployments"].get(m.safe_label(deployment))
    if not price:
        if deployment not in _warned:
            _warned.add(deployment)
            logger.warning("cg_monitoring: no price configured for deployment '%s'; cost not estimated", deployment)
        return None
    cost = prompt_tokens / 1000.0 * price["prompt_per_1k"] + completion_tokens / 1000.0 * price["completion_per_1k"]
    return cost, pricing["currency"]


# --------------------------------------------------------------------------- #
# Error classification
# --------------------------------------------------------------------------- #
def classify_llm_error(exc: BaseException) -> str:
    """Map an exception from openai / langchain / httpx to a bounded error_type."""
    name = type(exc).__name__.lower()
    status = getattr(exc, "status_code", None) or getattr(getattr(exc, "response", None), "status_code", None)
    text = str(getattr(exc, "code", "") or "").lower()
    if status == 429 or "ratelimit" in name or "rate_limit" in name:
        return "rate_limit"
    if is_timeout(exc):
        return "timeout"
    if status in (401, 403) or "authentication" in name or "permission" in name:
        return "auth"
    if "content_filter" in text or "contentfilter" in name:
        return "content_filter"
    if status == 400 or "badrequest" in name:
        return "bad_request"
    if isinstance(status, int) and status >= 500 or "internalserver" in name or "serviceunavailable" in name:
        return "server"
    if "connection" in name:
        return "connection"
    return "other"


# --------------------------------------------------------------------------- #
# Recording
# --------------------------------------------------------------------------- #
def record_llm_usage(deployment: str, prompt_tokens: int | None, completion_tokens: int | None, agent: str | None = None) -> None:
    svc = m.service_label()
    agent_l = m.safe_label(agent or ctx.current_agent())
    dep = m.safe_label(deployment)
    p = int(prompt_tokens or 0)
    c = int(completion_tokens or 0)
    if p:
        m.LLM_TOKENS.labels(svc, agent_l, dep, "prompt").inc(p)
    if c:
        m.LLM_TOKENS.labels(svc, agent_l, dep, "completion").inc(c)
    if p or c:
        est = estimate_cost(deployment, p, c)
        if est is not None:
            cost, currency = est
            m.LLM_COST.labels(svc, agent_l, dep, m.safe_label(currency)).inc(cost)


def usage_from_response(response: Any) -> tuple[int | None, int | None]:
    """Extract (prompt, completion) tokens from an OpenAI/Azure OpenAI response object or dict."""
    usage = getattr(response, "usage", None)
    if usage is None and isinstance(response, dict):
        usage = response.get("usage")
    if usage is None:
        return None, None
    get = (lambda k: usage.get(k)) if isinstance(usage, dict) else (lambda k: getattr(usage, k, None))
    prompt = get("prompt_tokens") if get("prompt_tokens") is not None else get("input_tokens")
    completion = get("completion_tokens") if get("completion_tokens") is not None else get("output_tokens")
    return prompt, completion


class track_llm_call:
    """Wrap ONE real LLM request.

        with track_llm_call(deployment="gpt-4.1", agent="scanner") as call:
            resp = client.chat.completions.create(...)
            call.record_response(resp)          # or call.record_usage(p, c)
    """

    def __init__(self, deployment: str, agent: str | None = None) -> None:
        self.deployment = deployment or "unknown"
        self.agent = agent
        self._start = 0.0
        self._recorded = False

    def record_usage(self, prompt_tokens: int | None, completion_tokens: int | None) -> None:
        record_llm_usage(self.deployment, prompt_tokens, completion_tokens, self.agent)
        self._recorded = True

    def record_response(self, response: Any) -> None:
        p, c = usage_from_response(response)
        if p is not None or c is not None:
            self.record_usage(p, c)

    def __enter__(self):
        self._start = time.perf_counter()
        return self

    def __exit__(self, exc_type, exc, tb):
        duration = time.perf_counter() - self._start
        try:
            svc = m.service_label()
            agent_l = m.safe_label(self.agent or ctx.current_agent())
            dep = m.safe_label(self.deployment)
            m.LLM_DURATION.labels(svc, agent_l, dep).observe(duration)
            if exc is None:
                m.LLM_REQUESTS.labels(svc, agent_l, dep, "success").inc()
            else:
                etype = classify_llm_error(exc)
                m.LLM_REQUESTS.labels(svc, agent_l, dep, "error").inc()
                m.LLM_ERRORS.labels(svc, agent_l, dep, etype).inc()
                logger.error("llm.request_failed", extra={"cg": {
                    "event": "llm.request_failed", "error_code": etype, "deployment": dep,
                    "duration_ms": round(duration * 1000, 2)}})
        except Exception:
            logger.debug("cg_monitoring: failed to record LLM metrics", exc_info=True)
        return False

    async def __aenter__(self):
        return self.__enter__()

    async def __aexit__(self, exc_type, exc, tb):
        return self.__exit__(exc_type, exc, tb)


def wrap_openai_client(client: Any, agent: str | None = None, deployment: str | None = None) -> Any:
    """Instrument ``client.chat.completions.create`` of an openai.OpenAI / AzureOpenAI
    (sync or async) client IN PLACE and return the same client.

    The deployment label is the ``model`` argument (for Azure this is the deployment name).
    Streaming responses are counted as requests; tokens are recorded only when the
    final usage is present (pass stream_options={"include_usage": True}).
    """
    completions = client.chat.completions
    original = completions.create
    if getattr(original, "_cg_wrapped", False):
        return client

    import inspect

    if inspect.iscoroutinefunction(original):

        async def create(*args, **kwargs):
            with track_llm_call(deployment or kwargs.get("model", "unknown"), agent) as call:
                resp = await original(*args, **kwargs)
                if not kwargs.get("stream"):
                    call.record_response(resp)
                return resp
    else:

        def create(*args, **kwargs):
            with track_llm_call(deployment or kwargs.get("model", "unknown"), agent) as call:
                resp = original(*args, **kwargs)
                if not kwargs.get("stream"):
                    call.record_response(resp)
                return resp

    create._cg_wrapped = True  # type: ignore[attr-defined]
    completions.create = create
    return client
