"""Runtime configuration for CodeGuardian monitoring, read from environment variables.

Every setting has a safe default so that importing the library never breaks an
existing service. Nothing here reads or stores secrets.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class MonitoringSettings:
    service_name: str = field(default_factory=lambda: os.getenv("CG_SERVICE_NAME", "unknown-service"))
    service_version: str = field(default_factory=lambda: os.getenv("CG_SERVICE_VERSION", "unknown"))
    environment: str = field(default_factory=lambda: os.getenv("CG_ENVIRONMENT", "dev"))
    metrics_enabled: bool = field(default_factory=lambda: _env_bool("CG_METRICS_ENABLED", True))
    metrics_path: str = field(default_factory=lambda: os.getenv("CG_METRICS_PATH", "/metrics"))
    # Used only by services that have no HTTP server of their own (workers).
    metrics_port: int = field(default_factory=lambda: int(os.getenv("CG_METRICS_PORT", "9464")))
    health_path: str = field(default_factory=lambda: os.getenv("CG_HEALTH_PATH", "/health"))
    readiness_path: str = field(default_factory=lambda: os.getenv("CG_READINESS_PATH", "/ready"))
    log_level: str = field(default_factory=lambda: os.getenv("CG_LOG_LEVEL", os.getenv("LOG_LEVEL", "INFO")))
    log_json: bool = field(default_factory=lambda: _env_bool("CG_LOG_JSON", True))
    pricing_file: str | None = field(default_factory=lambda: os.getenv("CG_LLM_PRICING_FILE") or None)


_settings: MonitoringSettings | None = None


def get_settings() -> MonitoringSettings:
    global _settings
    if _settings is None:
        _settings = MonitoringSettings()
    return _settings


def reset_settings() -> None:
    """Re-read environment variables (used by tests)."""
    global _settings
    _settings = None
