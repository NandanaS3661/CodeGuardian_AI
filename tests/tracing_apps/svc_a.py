"""Test-only "orchestrator": calls the agent through httpx (real client instrumentation + propagation)."""
import os
import httpx
from fastapi import FastAPI
app = FastAPI()
@app.post("/scan")
async def scan(fail: bool = False):
    async with httpx.AsyncClient() as c:
        r = await c.post(f"http://127.0.0.1:{os.environ['B_PORT']}/tasks?fail={str(fail).lower()}")
    return {"downstream": r.status_code, "body": r.json() if r.status_code == 200 else None}
