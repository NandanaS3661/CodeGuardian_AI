"""Test-only OpenAI-compatible endpoint returning a fixed usage block (stands in for the network API only)."""
from fastapi import FastAPI
app = FastAPI()
@app.post("/v1/chat/completions")
async def chat(body: dict):
    return {"id":"c1","object":"chat.completion","created":1,"model":body["model"],
            "choices":[{"index":0,"message":{"role":"assistant","content":"ok"},"finish_reason":"stop"}],
            "usage":{"prompt_tokens":123,"completion_tokens":45,"total_tokens":168}}
