import asyncio
import json
import os
import sys
from pathlib import Path
from typing import Any

import certifi
from dotenv import load_dotenv
from langchain_groq import ChatGroq
from langchain_mcp_adapters.client import MultiServerMCPClient

# =========================================================
# Environment setup
# =========================================================
BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")

os.environ["SSL_CERT_FILE"] = certifi.where()
os.environ["REQUESTS_CA_BUNDLE"] = certifi.where()

GROQ_API_KEY = os.getenv("GROQ_API_KEY")
JOB_SERVER_PATH = BASE_DIR / "custom_job_mcp_server.py"


def _require_env(name: str, value: str | None) -> str:
    if not value:
        raise RuntimeError(
            f"{name} is missing. Add {name}=your_key to the project .env file."
        )
    return value


def _subprocess_env(**updates: str | None) -> dict[str, str]:
    """Preserve the current environment and add any extra MCP env vars."""
    env = os.environ.copy()
    for key, value in updates.items():
        if value:
            env[key] = value
    return env


# =========================================================
# LLM
# =========================================================
llm = ChatGroq(
    model="openai/gpt-oss-120b",
    api_key=_require_env("GROQ_API_KEY", GROQ_API_KEY),
)

# =========================================================
# MCP client - a single keyless job-board server, same shape
# as the original project's MultiServerMCPClient so it's easy
# to add other job providers later
# as additional servers later.
# =========================================================
client = MultiServerMCPClient(
    {
        "jobsearch": {
            "transport": "stdio",
            "command": sys.executable,
            "args": [str(JOB_SERVER_PATH)],
            "env": _subprocess_env(),
        },
    }
)


async def _get_server_tool(server_name: str, tool_name: str):
    if server_name == "jobsearch" and not JOB_SERVER_PATH.is_file():
        raise FileNotFoundError(f"Job search MCP server not found: {JOB_SERVER_PATH}")

    tools = await client.get_tools(server_name=server_name)
    tool = next((item for item in tools if item.name == tool_name), None)
    if tool is None:
        available_tools = ", ".join(sorted(item.name for item in tools)) or "none"
        raise RuntimeError(
            f"MCP tool '{tool_name}' was not found on server '{server_name}'. "
            f"Available tools: {available_tools}"
        )
    return tool


async def get_all_tools() -> None:
    """Test the job-search MCP server connection independently."""
    try:
        tools = await client.get_tools(server_name="jobsearch")
        tool_names = ", ".join(tool.name for tool in tools) or "no tools"
        print(f"jobsearch: OK -> {tool_names}")
    except Exception as exc:
        print(f"jobsearch: FAILED -> {type(exc).__name__}: {exc}")


# =========================================================
# Job-search MCP
# =========================================================
def _use_in_process_tools() -> bool:
    """Serverless hosts (Vercel) can't reliably spawn a stdio MCP subprocess,
    so call the same tool functions directly there. Override with
    JOB_SEARCH_TRANSPORT=stdio|inprocess."""
    transport = (os.getenv("JOB_SEARCH_TRANSPORT") or "").strip().lower()
    if transport in {"stdio", "inprocess"}:
        return transport == "inprocess"
    return bool(os.getenv("VERCEL"))


async def job_search_mcp_call(query: str, location: str = "", limit: int = 20):
    if _use_in_process_tools():
        import custom_job_mcp_server

        return await asyncio.to_thread(
            custom_job_mcp_server.search_jobs, query, location, limit
        )
    tool = await _get_server_tool("jobsearch", "search_jobs")
    return await tool.ainvoke({"query": query, "location": location, "limit": limit})


async def job_categories_mcp_call():
    if _use_in_process_tools():
        import custom_job_mcp_server

        return await asyncio.to_thread(custom_job_mcp_server.get_job_categories)
    tool = await _get_server_tool("jobsearch", "get_job_categories")
    return await tool.ainvoke({})


# =========================================================
# Job-criteria extractor (mirrors extract_destination in the
# original travel project)
# =========================================================
def extract_job_criteria(query: str) -> dict[str, Any]:
    prompt = f"""
Extract structured job-search criteria from this request.

Request:
{query}

Return strict JSON only using this schema:
{{
  "target_role": "",
  "location": "",
  "seniority": "",
  "keywords": []
}}
"""
    response = llm.invoke(prompt)
    text = str(response.content)
    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end == -1 or end < start:
        return {"target_role": query, "location": "", "seniority": "", "keywords": []}
    try:
        parsed = json.loads(text[start : end + 1])
    except Exception:
        return {"target_role": query, "location": "", "seniority": "", "keywords": []}

    return {
        "target_role": str(parsed.get("target_role", "")).strip() or query,
        "location": str(parsed.get("location", "")).strip(),
        "seniority": str(parsed.get("seniority", "")).strip(),
        "keywords": parsed.get("keywords", []) if isinstance(parsed.get("keywords"), list) else [],
    }
