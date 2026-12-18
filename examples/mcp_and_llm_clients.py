"""Pattern: an agent calling MCP servers and Azure OpenAI."""
import os

from openai import AzureOpenAI

from cg_monitoring import track_llm_call, track_mcp_call, wrap_openai_client


# ---- MCP client side (official MCP SDK ClientSession) -------------------------------
async def call_mcp_tool(session, server_name: str, tool: str, args: dict):
    async with track_mcp_call(server_name, tool) as call:
        result = await session.call_tool(tool, args)
        if getattr(result, "isError", False):      # MCP reports tool errors in-band
            call.mark_failed()
        return result


# ---- Azure OpenAI: option A - instrument the client once ----------------------------
client = wrap_openai_client(
    AzureOpenAI(azure_endpoint=os.environ["AZURE_OPENAI_ENDPOINT"],
                api_key=os.environ["AZURE_OPENAI_API_KEY"],
                api_version=os.environ.get("AZURE_OPENAI_API_VERSION", "2024-10-21")),
    agent="scanner",
)
# every client.chat.completions.create(model=<deployment>, ...) is now measured:
# requests, latency, tokens (prompt/completion), errors (429, timeout, ...), estimated cost.


# ---- Azure OpenAI: option B - explicit block around one call ------------------------
def summarise(text: str) -> str:
    deployment = os.environ.get("AZURE_OPENAI_DEPLOYMENT", "gpt-4.1")
    with track_llm_call(deployment, agent="report") as call:
        resp = AzureOpenAI().chat.completions.create(model=deployment, messages=[{"role": "user", "content": text}])
        call.record_response(resp)
    return resp.choices[0].message.content


# ---- LangChain AzureChatOpenAI inside LangGraph --------------------------------------
# Nothing to add: CodeGuardianCallbackHandler (see langgraph_orchestrator.py) records tokens,
# latency and errors for every chat-model call made inside a graph node, attributed to that node's agent.
