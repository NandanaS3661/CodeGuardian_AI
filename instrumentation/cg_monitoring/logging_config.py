"""Structured JSON logging with secret redaction and scan/agent context.

Two ways to adopt it:

1. ``configure_logging()`` - for services that do NOT already have structured logging.
   Installs a JSON formatter on the root logger (stdout), so Docker -> Filebeat -> Logstash -> Elasticsearch
   can parse every field.

2. ``install_context_and_redaction()`` - for services that ALREADY have their own
   logging setup. Keeps their handlers and formatters and only adds the context
   fields (trace_id, scan_id, agent) and the secret redaction filter.

Fields emitted (when known): timestamp, level, logger, message, service, trace_id,
scan_id, agent, event, error_code, duration_ms, plus any ``extra={"cg": {...}}``.
"""
from __future__ import annotations

import json
import logging
import os
import re
import sys
import traceback
from datetime import datetime, timezone

from . import context as ctx
from .config import get_settings

# Secrets that must never reach logs. Order matters: specific before generic.
_REDACTIONS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.S), "[REDACTED_PRIVATE_KEY]"),
    (re.compile(r"\b(ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b"), "[REDACTED_GITHUB_TOKEN]"),
    (re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b"), "[REDACTED_GITHUB_TOKEN]"),
    (re.compile(r"\bsk-[A-Za-z0-9_\-]{16,}\b"), "[REDACTED_API_KEY]"),
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "[REDACTED_AWS_KEY]"),
    (re.compile(r"(?i)\bbearer\s+[A-Za-z0-9\-_.=~+/]{10,}"), "Bearer [REDACTED]"),
    (re.compile(r"(?i)(AccountKey|SharedAccessSignature|sig)=([^;&\s\"']+)"), r"\1=[REDACTED]"),
    (re.compile(r"(?i)((?:api[_-]?key|apikey|secret|password|passwd|token|access[_-]?key|client[_-]?secret)\s*[\"']?\s*[:=]\s*[\"']?)([^\s\"',;&]{4,})"), r"\1[REDACTED]"),
    (re.compile(r"(?i)(https?://)([^/\s:@]+):([^/\s@]+)@"), r"\1[REDACTED]@"),
]

_RESERVED = set(vars(logging.LogRecord("", 0, "", 0, "", (), None))) | {"message", "asctime", "cg"}


def redact(text: str) -> str:
    for pattern, repl in _REDACTIONS:
        text = pattern.sub(repl, text)
    return text


class ContextFilter(logging.Filter):
    """Copies service + contextvars (trace_id, scan_id, agent) onto every record."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.service = get_settings().service_name
        for key, value in ctx.snapshot().items():
            if not hasattr(record, key):
                setattr(record, key, value)
        return True


class RedactionFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        try:
            msg = record.getMessage()
        except Exception:
            return True
        clean = redact(msg)
        if clean != msg:
            record.msg, record.args = clean, ()
        return True


class JsonFormatter(logging.Formatter):
    def __init__(self, include_stacktrace: bool | None = None) -> None:
        super().__init__()
        if include_stacktrace is None:
            include_stacktrace = os.getenv("CG_LOG_STACKTRACES", "true").lower() in {"1", "true", "yes"}
        self.include_stacktrace = include_stacktrace

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, object] = {
            "timestamp": datetime.fromtimestamp(record.created, tz=timezone.utc).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "message": redact(record.getMessage()),
            "service": getattr(record, "service", get_settings().service_name),
        }
        for key in ("trace_id", "scan_id", "agent"):
            if (v := getattr(record, key, None)) is not None:
                payload[key] = v
        cg = getattr(record, "cg", None)
        if isinstance(cg, dict):
            payload.update({k: v for k, v in cg.items() if v is not None})
        for key, value in record.__dict__.items():
            if key not in _RESERVED and key not in payload and not key.startswith("_"):
                payload[key] = value
        if record.exc_info and record.exc_info[0] is not None:
            payload.setdefault("error_code", record.exc_info[0].__name__)
            if self.include_stacktrace:
                payload["stack_trace"] = redact("".join(traceback.format_exception(*record.exc_info)))
        return json.dumps(payload, default=str, ensure_ascii=False)


_configured = False


def configure_logging(level: str | None = None, json_output: bool | None = None, stream=None) -> None:
    """Configure root logging for a service with NO existing structured logging. Idempotent."""
    global _configured
    s = get_settings()
    root = logging.getLogger()
    root.setLevel((level or s.log_level).upper())
    if _configured:
        return
    handler = logging.StreamHandler(stream or sys.stdout)
    use_json = s.log_json if json_output is None else json_output
    handler.setFormatter(JsonFormatter() if use_json else logging.Formatter(
        "%(asctime)s %(levelname)s [%(service)s] %(name)s: %(message)s"))
    handler.addFilter(ContextFilter())
    handler.addFilter(RedactionFilter())
    root.handlers = [handler]
    for noisy in ("uvicorn.access",):  # access logs are replaced by metrics
        logging.getLogger(noisy).setLevel(logging.WARNING)
    _configured = True


def install_context_and_redaction(logger: logging.Logger | None = None) -> None:
    """Keep the service's EXISTING handlers/formatters; only add context + redaction filters."""
    target = logger or logging.getLogger()
    for handler in target.handlers:
        if not any(isinstance(f, ContextFilter) for f in handler.filters):
            handler.addFilter(ContextFilter())
        if not any(isinstance(f, RedactionFilter) for f in handler.filters):
            handler.addFilter(RedactionFilter())
