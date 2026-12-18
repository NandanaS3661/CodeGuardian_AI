"""Liveness (/health) and readiness (/ready) endpoints.

* /health  - process is alive. Cheap, no dependency calls. Used by Docker healthchecks.
* /ready   - runs registered dependency checks (e.g. "can reach the Analysis MCP server",
             "Azure OpenAI configured"). Returns 503 if any CRITICAL check fails.

Existing health endpoints are reused: ``setup_monitoring`` only adds a route if the
app does not already have one at that path.
"""
from __future__ import annotations

import asyncio
import inspect
import logging
import time
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Union

from . import metrics as m
from .config import get_settings

logger = logging.getLogger("cg_monitoring")

CheckFn = Callable[[], Union[bool, Awaitable[bool]]]


@dataclass
class _Check:
    name: str
    fn: CheckFn
    critical: bool = True
    timeout: float = 3.0


class HealthRegistry:
    def __init__(self) -> None:
        self._checks: dict[str, _Check] = {}
        self.started_at = time.time()

    def add_check(self, name: str, fn: CheckFn, critical: bool = True, timeout: float = 3.0) -> None:
        self._checks[m.safe_label(name)] = _Check(m.safe_label(name), fn, critical, timeout)

    def clear(self) -> None:
        self._checks.clear()

    def liveness(self) -> dict[str, Any]:
        s = get_settings()
        return {"status": "ok", "service": s.service_name, "version": s.service_version,
                "uptime_seconds": round(time.time() - self.started_at, 1)}

    async def _run(self, check: _Check) -> tuple[bool, str | None]:
        try:
            if inspect.iscoroutinefunction(check.fn):
                ok = await asyncio.wait_for(check.fn(), timeout=check.timeout)
            else:
                ok = await asyncio.wait_for(asyncio.to_thread(check.fn), timeout=check.timeout)
                if inspect.isawaitable(ok):
                    ok = await asyncio.wait_for(ok, timeout=check.timeout)
            return bool(ok), None
        except asyncio.TimeoutError:
            return False, "timeout"
        except Exception as exc:  # never leak exception text (may contain secrets/URLs)
            return False, type(exc).__name__

    async def readiness(self) -> tuple[bool, dict[str, Any]]:
        svc = m.service_label()
        results: dict[str, Any] = {}
        ready = True
        for check in self._checks.values():
            ok, err = await self._run(check)
            m.HEALTH_CHECK_STATUS.labels(svc, check.name).set(1 if ok else 0)
            results[check.name] = {"ok": ok, "critical": check.critical, **({"error": err} if err else {})}
            if not ok and check.critical:
                ready = False
        body = {"status": "ready" if ready else "not_ready", "service": get_settings().service_name, "checks": results}
        return ready, body


health_registry = HealthRegistry()


def add_readiness_check(name: str, fn: CheckFn, critical: bool = True, timeout: float = 3.0) -> None:
    health_registry.add_check(name, fn, critical, timeout)


def http_check(url: str, timeout: float = 2.0) -> CheckFn:
    """Readiness check that GETs a URL (e.g. another service's /health). Uses only the stdlib."""
    import urllib.request

    def _check() -> bool:
        with urllib.request.urlopen(url, timeout=timeout) as resp:  # noqa: S310 - internal URL
            return 200 <= resp.status < 400

    return _check


def env_check(*names: str) -> CheckFn:
    """Readiness check that required environment variables are set (values are never read out)."""
    import os

    def _check() -> bool:
        return all(os.getenv(n) for n in names)

    return _check
