"""CodeGuardian AI monitoring instrumentation (Prometheus + structured logs).

Minimal integration for a FastAPI / Starlette service::

    from cg_monitoring import setup_monitoring
    app = FastAPI()
    setup_monitoring(app, service_name="scanner-agent")

For workers without HTTP::

    from cg_monitoring import start_metrics_server
    start_metrics_server(9464)
"""
from __future__ import annotations

import os
from typing import Any, Iterable

from . import metrics
from .config import get_settings, reset_settings
from .context import bind as bind_context
from .health import add_readiness_check, env_check, health_registry, http_check
from .llm import record_llm_usage, track_llm_call, wrap_openai_client
from .logging_config import configure_logging, install_context_and_redaction
from .metrics import metrics_payload, register_service_info, start_metrics_server
from .middleware import DEFAULT_EXCLUDE, PrometheusMiddleware, instrument_flask
from .tracking import (
    record_agent_retry,
    record_error,
    record_findings,
    record_pr_decision,
    record_report_rebuild,
    record_report_validation_failure,
    record_validator_rejection,
    track_a2a_call,
    track_agent,
    track_mcp_call,
    track_scan,
    track_tool_call,
)

__version__ = "1.0.0"

__all__ = [
    "setup_monitoring", "configure_logging", "install_context_and_redaction", "bind_context",
    "track_scan", "track_agent", "track_tool_call", "track_mcp_call", "track_a2a_call", "track_llm_call",
    "record_agent_retry", "record_error", "record_findings", "record_pr_decision", "record_report_rebuild",
    "record_report_validation_failure", "record_validator_rejection", "record_llm_usage", "wrap_openai_client",
    "add_readiness_check", "http_check", "env_check", "health_registry", "start_metrics_server",
    "metrics_payload", "PrometheusMiddleware", "instrument_flask", "metrics",
]


def _has_route(app: Any, path: str) -> bool:
    for route in getattr(app, "routes", []) or []:
        if getattr(route, "path", None) == path:
            return True
    return False


def setup_monitoring(app: Any, service_name: str | None = None, *, configure_logs: bool = False,
                     add_health_routes: bool = True, exclude_paths: Iterable[str] = DEFAULT_EXCLUDE) -> Any:
    """Instrument a FastAPI/Starlette app in place and return it.

    * adds PrometheusMiddleware (request count, status codes, latency, in-flight)
    * adds GET /metrics
    * adds GET /health and GET /ready ONLY if the app does not already define them
    * registers cg_service_info
    """
    if service_name:
        os.environ["CG_SERVICE_NAME"] = service_name
        reset_settings()
    settings = get_settings()
    if configure_logs:
        configure_logging()
    if not settings.metrics_enabled:
        return app

    from starlette.requests import Request
    from starlette.responses import JSONResponse, Response

    app.add_middleware(PrometheusMiddleware, exclude_paths=tuple(exclude_paths))

    if not _has_route(app, settings.metrics_path):
        async def cg_metrics(_: Request) -> Response:
            body, ctype = metrics_payload()
            return Response(body, media_type=ctype)

        app.add_route(settings.metrics_path, cg_metrics, methods=["GET"], include_in_schema=False)

    if add_health_routes:
        if not _has_route(app, settings.health_path):
            async def cg_health(_: Request) -> JSONResponse:
                return JSONResponse(health_registry.liveness())

            app.add_route(settings.health_path, cg_health, methods=["GET"], include_in_schema=False)
        if not _has_route(app, settings.readiness_path):
            async def cg_ready(_: Request) -> JSONResponse:
                ok, body = await health_registry.readiness()
                return JSONResponse(body, status_code=200 if ok else 503)

            app.add_route(settings.readiness_path, cg_ready, methods=["GET"], include_in_schema=False)

    register_service_info()
    return app
