"""Structured logging: JSON fields, context propagation and secret redaction."""
import io
import json
import logging

from cg_monitoring import bind_context, track_agent
from cg_monitoring.logging_config import JsonFormatter, ContextFilter, RedactionFilter, install_context_and_redaction, redact


def _logger():
    stream = io.StringIO()
    h = logging.StreamHandler(stream)
    h.setFormatter(JsonFormatter(include_stacktrace=False))
    h.addFilter(ContextFilter())
    h.addFilter(RedactionFilter())
    lg = logging.getLogger("cg-test")
    lg.handlers = [h]
    lg.setLevel(logging.INFO)
    lg.propagate = False
    return lg, stream


def test_json_fields_and_context():
    lg, stream = _logger()
    with bind_context(trace_id="t-1", scan_id="s-1", agent="scanner"):
        lg.info("scan step", extra={"cg": {"event": "scan.step", "duration_ms": 12.5}})
    rec = json.loads(stream.getvalue())
    for k, v in {"trace_id": "t-1", "scan_id": "s-1", "agent": "scanner", "event": "scan.step",
                 "duration_ms": 12.5, "service": "test-service", "level": "INFO"}.items():
        assert rec[k] == v


def test_secrets_redacted():
    samples = {
        "token ghp_abcdefghijklmnopqrstuvwxyz0123": "ghp_abcdefghijklmnopqrstuvwxyz0123",
        "key sk-proj-ABCDEFGHIJKLMNOPQRST": "sk-proj-ABCDEFGHIJKLMNOPQRST",
        "Authorization: Bearer eyJhbGciOiJIUzI1NiJ9.payload": "eyJhbGciOiJIUzI1NiJ9",
        "AZURE_OPENAI_API_KEY=0123456789abcdef0123456789abcdef": "0123456789abcdef0123456789abcdef",
        "DefaultEndpointsProtocol=https;AccountName=x;AccountKey=abc123/+==;": "abc123/+==",
        "clone https://user:s3cr3t@github.com/o/r": "s3cr3t",
        'password: "hunter22"': "hunter22",
    }
    for text, secret in samples.items():
        assert secret not in redact(text), text


def test_redaction_applies_to_log_records():
    lg, stream = _logger()
    lg.warning("calling with api_key=%s", "supersecretvalue123")
    assert "supersecretvalue123" not in stream.getvalue()


def test_agent_failure_event_logged():
    stream = io.StringIO()
    h = logging.StreamHandler(stream)
    h.setFormatter(JsonFormatter(include_stacktrace=False))
    cg = logging.getLogger("cg_monitoring")
    cg.addHandler(h)
    cg.setLevel(logging.INFO)
    try:
        try:
            with track_agent("report"):
                raise KeyError("x")
        except KeyError:
            pass
    finally:
        cg.removeHandler(h)
    rec = [json.loads(line) for line in stream.getvalue().splitlines()][-1]
    assert rec["event"] == "agent.failed" and rec["error_code"] == "keyerror" and "duration_ms" in rec


def test_install_on_existing_handlers_keeps_formatter():
    lg = logging.getLogger("existing")
    stream = io.StringIO()
    h = logging.StreamHandler(stream)
    fmt = logging.Formatter("%(levelname)s %(message)s %(trace_id)s")
    h.setFormatter(fmt)
    lg.handlers = [h]
    lg.propagate = False
    install_context_and_redaction(lg)
    assert h.formatter is fmt
    with bind_context(trace_id="abc"):
        lg.error("token=ghp_abcdefghijklmnopqrstuvwxyz0123")
    out = stream.getvalue()
    assert "abc" in out and "ghp_abcdefghijklmnopqrstuvwxyz0123" not in out
