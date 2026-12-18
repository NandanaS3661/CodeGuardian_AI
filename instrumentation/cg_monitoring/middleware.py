"""HTTP instrumentation.

* ``PrometheusMiddleware`` - pure ASGI middleware for FastAPI / Starlette / FastMCP
  (streamable-HTTP or SSE apps are Starlette apps too).
* ``instrument_flask`` - before/after-request hooks for Flask services.

Route labels use the route TEMPLATE (``/scans/{scan_id}``), never the raw path,
so scan IDs and repository names never become label values.
"""
from __future__ import annotations

import logging
import re
import time
from typing import Any, Iterable

from . import context as ctx
from . import metrics as m
from .tracking import record_error

logger = logging.getLogger("cg_monitoring")

DEFAULT_EXCLUDE = ("/metrics", "/health", "/healthz", "/ready", "/readyz", "/livez", "/favicon.ico")
_TRACEPARENT = re.compile(r"^[0-9a-f]{2}-([0-9a-f]{32})-[0-9a-f]{16}-[0-9a-f]{2}$")
_SAFE_TRACE = re.compile(r"^[A-Za-z0-9\-_.]{8,64}$")


def _incoming_trace_id(headers: Iterable[tuple[bytes, bytes]]) -> str | None:
    found: dict[str, str] = {}
    for k, v in headers:
        key = k.decode("latin-1").lower()
        if key in ("traceparent", "x-trace-id", "x-request-id"):
            found[key] = v.decode("latin-1").strip()
    if (tp := found.get("traceparent")) and (mt := _TRACEPARENT.match(tp)):
        return mt.group(1)
    for key in ("x-trace-id", "x-request-id"):
        if (val := found.get(key)) and _SAFE_TRACE.match(val):
            return val
    return None


def route_template(scope: dict[str, Any]) -> str:
    route = scope.get("route")
    path = getattr(route, "path", None) or getattr(route, "path_format", None)
    if path:
        return path
    params = scope.get("path_params") or {}
    if scope.get("endpoint") is None and not params:
        return "unmatched"
    raw = scope.get("path", "")
    for name, value in params.items():
        raw = raw.replace(str(value), "{" + name + "}")
    return raw or "unmatched"


class PrometheusMiddleware:
    def __init__(self, app: Any, exclude_paths: Iterable[str] = DEFAULT_EXCLUDE) -> None:
        self.app = app
        self.exclude = set(exclude_paths)

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http" or scope.get("path") in self.exclude:
            await self.app(scope, receive, send)
            return

        svc = m.service_label()
        method = m.safe_label(scope.get("method", "GET")).upper()
        trace_id = _incoming_trace_id(scope.get("headers") or []) or ctx.new_trace_id()
        status_code = [500]

        async def send_wrapper(message):
            if message.get("type") == "http.response.start":
                status_code[0] = int(message.get("status", 500))
                headers = list(message.get("headers") or [])
                headers.append((b"x-trace-id", trace_id.encode("latin-1")))
                message = {**message, "headers": headers}
            await send(message)

        start = time.perf_counter()
        m.HTTP_IN_PROGRESS.labels(svc).inc()
        try:
            with ctx.bind(trace_id=trace_id):
                await self.app(scope, receive, send_wrapper)
        except Exception as exc:
            status_code[0] = 500
            record_error("http", exc)
            raise
        finally:
            duration = time.perf_counter() - start
            m.HTTP_IN_PROGRESS.labels(svc).dec()
            route = route_template(scope)
            m.HTTP_REQUESTS.labels(svc, method, route, str(status_code[0])).inc()
            m.HTTP_DURATION.labels(svc, method, route).observe(duration)
            if status_code[0] >= 500:
                logger.error("http.request_failed", extra={"cg": {
                    "event": "http.request_failed", "trace_id": trace_id, "route": route, "method": method,
                    "status_code": status_code[0], "duration_ms": round(duration * 1000, 2)}})


def instrument_flask(app: Any, exclude_paths: Iterable[str] = DEFAULT_EXCLUDE) -> Any:
    """Add metrics + /metrics + /health to a Flask app (for any Flask-based service)."""
    from flask import Response, g, request  # type: ignore

    exclude = set(exclude_paths)

    @app.before_request
    def _cg_before():  # pragma: no cover - exercised only with Flask installed
        if request.path in exclude:
            return
        g._cg_start = time.perf_counter()
        m.HTTP_IN_PROGRESS.labels(m.service_label()).inc()

    @app.after_request
    def _cg_after(response):  # pragma: no cover
        if request.path in exclude or not hasattr(g, "_cg_start"):
            return response
        svc = m.service_label()
        m.HTTP_IN_PROGRESS.labels(svc).dec()
        route = request.url_rule.rule if request.url_rule else "unmatched"
        method = request.method.upper()
        m.HTTP_REQUESTS.labels(svc, method, route, str(response.status_code)).inc()
        m.HTTP_DURATION.labels(svc, method, route).observe(time.perf_counter() - g._cg_start)
        return response

    if "cg_metrics" not in app.view_functions:
        def cg_metrics():  # pragma: no cover
            body, ctype = m.metrics_payload()
            return Response(body, mimetype=ctype.split(";")[0])

        app.add_url_rule("/metrics", "cg_metrics", cg_metrics)
    m.register_service_info()
    return app
