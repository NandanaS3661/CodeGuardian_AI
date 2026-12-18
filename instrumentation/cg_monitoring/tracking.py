"""Context managers / decorators that instrument real CodeGuardian execution paths.

Every helper works in three ways::

    with track_agent("scanner"):                 # sync context manager
        ...
    async with track_agent("scanner"):           # async context manager
        ...
    @track_agent("scanner")                      # decorator (sync or async function)
    async def run_scanner(state): ...

They only ever record what actually happened: no helper creates values on its own.
"""
from __future__ import annotations

import asyncio
import concurrent.futures
import functools
import inspect
import logging
import time
from typing import Any, Callable

from . import context as ctx
from . import metrics as m

logger = logging.getLogger("cg_monitoring")

_TIMEOUT_TYPES: tuple[type[BaseException], ...] = (TimeoutError, asyncio.TimeoutError, concurrent.futures.TimeoutError)


def error_type_of(exc: BaseException | None) -> str:
    return m.safe_label(type(exc).__name__ if exc else "unknown", "unknown")


def is_timeout(exc: BaseException | None) -> bool:
    if exc is None:
        return False
    if isinstance(exc, _TIMEOUT_TYPES):
        return True
    return "timeout" in type(exc).__name__.lower()


def _log(event: str, level: int, duration_s: float, **fields: Any) -> None:
    extra = {"event": event, "duration_ms": round(duration_s * 1000, 2)}
    extra.update({k: v for k, v in fields.items() if v is not None})
    logger.log(level, event, extra={"cg": extra})


class _Tracked:
    """Base class: sync/async context manager + decorator."""

    def __init__(self) -> None:
        self._start = 0.0
        self._status_override: str | None = None
        self._ctx_cm = None

    # -- subclass hooks --------------------------------------------------- #
    def _on_enter(self) -> None:  # pragma: no cover - overridden
        pass

    def _on_exit(self, status: str, exc: BaseException | None, duration: float) -> None:  # pragma: no cover
        pass

    def _bind(self):
        return None

    # -- public API ------------------------------------------------------- #
    def set_status(self, status: str) -> None:
        """Override the final status (e.g. the call returned an error payload without raising)."""
        self._status_override = m.safe_label(status)

    def mark_failed(self) -> None:
        self.set_status("error")

    # -- context manager -------------------------------------------------- #
    def __enter__(self):
        self._start = time.perf_counter()
        self._ctx_cm = self._bind()
        if self._ctx_cm is not None:
            self._ctx_cm.__enter__()
        self._on_enter()
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        duration = time.perf_counter() - self._start
        try:
            status = self._status_override or self._default_status(exc)
            self._on_exit(status, exc, duration)
        except Exception:  # monitoring must never break the application
            logger.debug("cg_monitoring: failed to record metrics", exc_info=True)
        finally:
            if self._ctx_cm is not None:
                self._ctx_cm.__exit__(exc_type, exc, tb)
        return False

    async def __aenter__(self):
        return self.__enter__()

    async def __aexit__(self, exc_type, exc, tb) -> bool:
        return self.__exit__(exc_type, exc, tb)

    def _default_status(self, exc: BaseException | None) -> str:
        if exc is None:
            return "success"
        if isinstance(exc, asyncio.CancelledError):
            return "cancelled"
        if is_timeout(exc):
            return "timeout"
        return "error"

    # -- decorator -------------------------------------------------------- #
    def _clone(self) -> "_Tracked":
        raise NotImplementedError

    def __call__(self, fn: Callable) -> Callable:
        if inspect.iscoroutinefunction(fn):

            @functools.wraps(fn)
            async def async_wrapper(*args, **kwargs):
                async with self._clone():
                    return await fn(*args, **kwargs)

            return async_wrapper

        @functools.wraps(fn)
        def sync_wrapper(*args, **kwargs):
            with self._clone():
                return fn(*args, **kwargs)

        return sync_wrapper


# --------------------------------------------------------------------------- #
# Scans
# --------------------------------------------------------------------------- #
class track_scan(_Tracked):
    """Track one scan end-to-end. ``mode`` is a bounded value such as full | diff | pr.

    Final status: success | failed | timeout | cancelled. ``scan_id`` goes to logs only.
    """

    def __init__(self, mode: str = "default", scan_id: str | None = None) -> None:
        super().__init__()
        self.mode = m.safe_label(mode, "default")
        self.scan_id = scan_id

    def _clone(self):
        return track_scan(self.mode, self.scan_id)

    def _bind(self):
        return ctx.bind(scan_id=self.scan_id, trace_id=ctx.trace_id_var.get() or ctx.new_trace_id())

    def _default_status(self, exc):
        status = super()._default_status(exc)
        return "failed" if status == "error" else status

    def _on_enter(self):
        svc = m.service_label()
        m.SCANS_STARTED.labels(svc, self.mode).inc()
        m.SCANS_IN_PROGRESS.labels(svc, self.mode).inc()
        _log("scan.started", logging.INFO, 0.0, mode=self.mode)

    def _on_exit(self, status, exc, duration):
        svc = m.service_label()
        status = "failed" if status == "error" else status
        m.SCANS_IN_PROGRESS.labels(svc, self.mode).dec()
        m.SCANS.labels(svc, self.mode, status).inc()
        m.SCAN_DURATION.labels(svc, self.mode, status).observe(duration)
        _log(
            "scan.finished" if status == "success" else "scan.failed",
            logging.INFO if status == "success" else logging.ERROR,
            duration,
            mode=self.mode,
            status=status,
            error_code=error_type_of(exc) if exc else None,
        )


# --------------------------------------------------------------------------- #
# Agents
# --------------------------------------------------------------------------- #
class track_agent(_Tracked):
    """Track one execution of an agent (scanner, validator, report, report_validator, pr_gate, ...).

    ``attempt`` > 1 increments cg_agent_retries_total.
    """

    def __init__(self, agent: str, attempt: int = 1) -> None:
        super().__init__()
        self.agent = m.safe_label(agent)
        self.attempt = attempt

    def _clone(self):
        return track_agent(self.agent, self.attempt)

    def _bind(self):
        return ctx.bind(agent=self.agent)

    def _on_enter(self):
        svc = m.service_label()
        if self.attempt and self.attempt > 1:
            m.AGENT_RETRIES.labels(svc, self.agent).inc()
        m.AGENTS_IN_PROGRESS.labels(svc, self.agent).inc()

    def _on_exit(self, status, exc, duration):
        svc = m.service_label()
        m.AGENTS_IN_PROGRESS.labels(svc, self.agent).dec()
        final = "success" if status == "success" else "error"
        m.AGENT_EXECUTIONS.labels(svc, self.agent, final).inc()
        m.AGENT_DURATION.labels(svc, self.agent).observe(duration)
        if final == "error":
            m.AGENT_ERRORS.labels(svc, self.agent, error_type_of(exc) if exc else status).inc()
        _log(
            "agent.completed" if final == "success" else "agent.failed",
            logging.INFO if final == "success" else logging.ERROR,
            duration,
            status=status,
            attempt=self.attempt,
            error_code=error_type_of(exc) if exc else None,
        )


def record_agent_retry(agent: str) -> None:
    m.AGENT_RETRIES.labels(m.service_label(), m.safe_label(agent)).inc()


# --------------------------------------------------------------------------- #
# Tool / MCP / A2A calls
# --------------------------------------------------------------------------- #
class track_tool_call(_Tracked):
    def __init__(self, tool: str, agent: str | None = None) -> None:
        super().__init__()
        self.tool = m.safe_label(tool)
        self.agent = m.safe_label(agent) if agent else None

    def _clone(self):
        return track_tool_call(self.tool, self.agent)

    def _on_exit(self, status, exc, duration):
        svc = m.service_label()
        agent = self.agent or m.safe_label(ctx.current_agent())
        final = "success" if status == "success" else "error"
        m.TOOL_CALLS.labels(svc, agent, self.tool, final).inc()
        m.TOOL_CALL_DURATION.labels(svc, self.tool).observe(duration)
        if final != "success":
            _log("tool.failed", logging.WARNING, duration, tool=self.tool, error_code=error_type_of(exc) if exc else status)


class track_mcp_call(_Tracked):
    """Track a call to an MCP server (repository | analysis | github ...)."""

    def __init__(self, mcp_server: str, tool: str = "unknown") -> None:
        super().__init__()
        self.server = m.safe_label(mcp_server)
        self.tool = m.safe_label(tool)

    def _clone(self):
        return track_mcp_call(self.server, self.tool)

    def _on_exit(self, status, exc, duration):
        svc = m.service_label()
        m.MCP_CALLS.labels(svc, self.server, self.tool, status if status in {"success", "timeout"} else "error").inc()
        m.MCP_CALL_DURATION.labels(svc, self.server).observe(duration)
        if status != "success":
            _log("mcp.call_failed", logging.ERROR, duration, mcp_server=self.server, tool=self.tool,
                 error_code=error_type_of(exc) if exc else status)


class track_a2a_call(_Tracked):
    """Track an agent-to-agent call made by the orchestrator (or any agent)."""

    def __init__(self, target_agent: str) -> None:
        super().__init__()
        self.target = m.safe_label(target_agent)

    def _clone(self):
        return track_a2a_call(self.target)

    def _on_exit(self, status, exc, duration):
        svc = m.service_label()
        m.A2A_CALLS.labels(svc, self.target, status if status in {"success", "timeout"} else "error").inc()
        m.A2A_CALL_DURATION.labels(svc, self.target).observe(duration)
        if status != "success":
            _log("a2a.call_failed", logging.ERROR, duration, target_agent=self.target,
                 error_code=error_type_of(exc) if exc else status)


# --------------------------------------------------------------------------- #
# One-shot business events
# --------------------------------------------------------------------------- #
def record_validator_rejection(reason: str = "unspecified", count: int = 1) -> None:
    """Use a BOUNDED reason category, e.g. false_positive | insufficient_evidence | duplicate | out_of_scope."""
    if count > 0:
        m.VALIDATOR_REJECTIONS.labels(m.service_label(), m.safe_label(reason, "unspecified")).inc(count)


def record_report_validation_failure(check: str = "unspecified") -> None:
    m.REPORT_VALIDATION_FAILURES.labels(m.service_label(), m.safe_label(check, "unspecified")).inc()


def record_report_rebuild() -> None:
    m.REPORT_REBUILDS.labels(m.service_label()).inc()


_PR_DECISIONS = {"pass", "fail", "warn", "error"}


def record_pr_decision(decision: str) -> None:
    d = m.safe_label(decision)
    aliases = {"approve": "pass", "approved": "pass", "allow": "pass", "passed": "pass",
               "block": "fail", "blocked": "fail", "reject": "fail", "rejected": "fail", "failed": "fail",
               "warning": "warn", "comment": "warn"}
    d = aliases.get(d, d)
    m.PR_DECISIONS.labels(m.service_label(), d if d in _PR_DECISIONS else "error").inc()


def record_findings(severity: str, count: int = 1) -> None:
    if count > 0:
        m.FINDINGS.labels(m.service_label(), m.safe_label(severity)).inc(count)


def record_error(component: str, exc: BaseException | None = None, error_type: str | None = None) -> None:
    m.ERRORS.labels(m.service_label(), m.safe_label(component), m.safe_label(error_type) if error_type else error_type_of(exc)).inc()
