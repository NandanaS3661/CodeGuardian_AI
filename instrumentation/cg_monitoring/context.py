"""Request/scan context shared between metrics and structured logs.

Values are stored in ``contextvars`` so they follow asyncio tasks correctly.
They are used for LOG fields only (trace_id, scan_id are high-cardinality and
are never used as metric labels). ``agent`` is used for both.
"""
from __future__ import annotations

import contextlib
import contextvars
import uuid
from typing import Iterator

trace_id_var: contextvars.ContextVar[str | None] = contextvars.ContextVar("cg_trace_id", default=None)
scan_id_var: contextvars.ContextVar[str | None] = contextvars.ContextVar("cg_scan_id", default=None)
agent_var: contextvars.ContextVar[str | None] = contextvars.ContextVar("cg_agent", default=None)


def new_trace_id() -> str:
    return uuid.uuid4().hex


def current_agent(default: str = "unknown") -> str:
    return agent_var.get() or default


@contextlib.contextmanager
def bind(trace_id: str | None = None, scan_id: str | None = None, agent: str | None = None) -> Iterator[None]:
    """Temporarily bind context values (only the ones you pass)."""
    tokens: list[tuple[contextvars.ContextVar, contextvars.Token]] = []
    for var, value in ((trace_id_var, trace_id), (scan_id_var, scan_id), (agent_var, agent)):
        if value is not None:
            tokens.append((var, var.set(str(value))))
    try:
        yield
    finally:
        for var, token in reversed(tokens):
            var.reset(token)


def snapshot() -> dict[str, str]:
    out: dict[str, str] = {}
    if (v := trace_id_var.get()) is not None:
        out["trace_id"] = v
    if (v := scan_id_var.get()) is not None:
        out["scan_id"] = v
    if (v := agent_var.get()) is not None:
        out["agent"] = v
    return out
