"""Pattern: an existing FastAPI agent service (e.g. the Validator Agent).

Only the lines marked  # <-- MONITORING  are new. Everything else stands for your existing code.
"""
from fastapi import FastAPI

from cg_monitoring import (                                   # <-- MONITORING
    add_readiness_check, configure_logging, env_check, record_validator_rejection,
    setup_monitoring, track_agent,
)

configure_logging()                                           # <-- MONITORING (skip if you already have JSON logging;
                                                              #     then call install_context_and_redaction() instead)
app = FastAPI(title="Validator Agent")
setup_monitoring(app, service_name="validator-agent")         # <-- MONITORING: /metrics, /health, /ready, HTTP metrics
add_readiness_check("azure_openai_configured",                # <-- MONITORING: readiness without exposing values
                    env_check("AZURE_OPENAI_ENDPOINT", "AZURE_OPENAI_API_KEY"))


@app.post("/validate")
@track_agent("validator")                                     # <-- MONITORING: executions, duration, errors
async def validate(payload: dict) -> dict:
    findings = payload.get("findings", [])
    confirmed, rejected = [], []
    for f in findings:                                        # your existing validation logic
        (confirmed if f.get("evidence") else rejected).append(f)
    for f in rejected:
        record_validator_rejection(f.get("rejection_category", "insufficient_evidence"))  # <-- MONITORING
    return {"confirmed": confirmed, "rejected": len(rejected)}
