"""CodeGuardian zero-code OpenTelemetry bootstrap.

Python imports ``sitecustomize`` automatically at start-up when this folder is on PYTHONPATH
(set by the generated docker-compose.override.yml). It:

1. puts the OpenTelemetry packages for THIS Python version (/otel/site-3.X/first, which contains
   ONLY the ``opentelemetry`` namespace) at the FRONT of sys.path - so OpenTelemetry is one
   consistent version even if the image already ships an older opentelemetry-api (FastAPI does) -
   and their third-party dependencies (/otel/site-3.X/last) at the END, so your service's own
   libraries (protobuf, requests, typing_extensions ...) always win and are never shadowed;
2. runs OpenTelemetry auto-instrumentation (the same code as the ``opentelemetry-instrument`` CLI),
   which instruments FastAPI (server spans), httpx/requests (client spans + W3C traceparent
   propagation) and logging (adds otelTraceID / otelSpanID to every LogRecord).

It never raises: if anything fails, the service starts normally without tracing.
Configuration comes from OTEL_* environment variables in the override file.
"""
import os
import sys


def _cg_bootstrap() -> None:
    if os.environ.get("CG_TRACING_ENABLED", "true").lower() not in ("1", "true", "yes"):
        return
    site = os.path.join(os.environ.get("CG_OTEL_DIR", "/otel"), "site-%d.%d" % sys.version_info[:2])
    if not os.path.isdir(site):
        sys.stderr.write("[cg-tracing] no OpenTelemetry packages for Python %d.%d - tracing disabled\n" % sys.version_info[:2])
        return
    first, last = os.path.join(site, "first"), os.path.join(site, "last")
    if first not in sys.path:
        sys.path.insert(0, first)
    if last not in sys.path:
        sys.path.append(last)
    # Pure-Python fallbacks so compiled extensions never break an image (e.g. Alpine/musl).
    os.environ.setdefault("PROTOCOL_BUFFERS_PYTHON_IMPLEMENTATION", "python")
    os.environ.setdefault("WRAPT_DISABLE_EXTENSIONS", "true")
    # Logging is instrumented by us below (trace-ID injection only, no extra handler, no basicConfig),
    # so the service's own logging configuration is left exactly as it is.
    disabled = [x for x in os.environ.get("OTEL_PYTHON_DISABLED_INSTRUMENTATIONS", "").split(",") if x]
    if "logging" not in disabled:
        os.environ["OTEL_PYTHON_DISABLED_INSTRUMENTATIONS"] = ",".join(disabled + ["logging"])
    try:
        from opentelemetry.instrumentation.auto_instrumentation import initialize

        initialize()
    except Exception as exc:  # pragma: no cover - defensive
        sys.stderr.write("[cg-tracing] OpenTelemetry initialisation failed, continuing without tracing: %r\n" % (exc,))
        return
    try:
        # Adds otelTraceID / otelSpanID / otelServiceName to every LogRecord, so any formatter that
        # emits record attributes (e.g. JSON formatters) carries the trace ID -> Logstash -> Kibana.
        from opentelemetry.instrumentation.logging import LoggingInstrumentor

        LoggingInstrumentor().instrument(inject_trace_context=True, set_logging_format=False,
                                         enable_log_auto_instrumentation=False)
    except Exception as exc:  # pragma: no cover - defensive
        sys.stderr.write("[cg-tracing] log trace-ID injection unavailable: %r\n" % (exc,))


_cg_bootstrap()
del _cg_bootstrap
