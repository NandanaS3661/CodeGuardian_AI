"""Test-only agent that calls an OpenAI-compatible API with the official openai SDK."""
import os
from fastapi import FastAPI
from openai import AsyncOpenAI
app = FastAPI()
client = AsyncOpenAI(base_url=f"http://127.0.0.1:{os.environ['FAKE_LLM_PORT']}/v1", api_key="test-key-not-real")
@app.post("/tasks")
async def tasks():
    r = await client.chat.completions.create(model="gpt-4.1", messages=[{"role":"user","content":"secret source code"}])
    return {"usage": r.usage.total_tokens}
