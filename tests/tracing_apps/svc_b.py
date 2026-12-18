"""Test-only "agent": returns the OpenTelemetry trace ID found on a log record (log/trace correlation)."""
import logging
from fastapi import FastAPI, HTTPException
log = logging.getLogger("agent")
app = FastAPI()
@app.post("/tasks")
async def tasks(fail: bool = False):
    rec = logging.getLogRecordFactory()("x", 20, "", 0, "m", (), None)
    if fail:
        raise HTTPException(500, "agent failed")
    return {"otelTraceID_on_logrecord": getattr(rec, "otelTraceID", None)}
@app.get("/health")
async def health(): return {"ok": True}
