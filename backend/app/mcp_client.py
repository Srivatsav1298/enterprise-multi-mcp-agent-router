from __future__ import annotations

import asyncio
import json
import os
import sys
from typing import Any

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from .config import BACKEND_DIR, get_settings
from .observability import tracer

READ_TOOLS = {
    "search_knowledge_base",
    "retrieve_document",
    "query_enterprise_data",
    "get_customer_information",
}


def _server_parameters(role: str) -> StdioServerParameters:
    settings = get_settings()
    env = {
        **os.environ,
        "PYTHONPATH": str(BACKEND_DIR),
        "MCP_CALLER_ROLE": role,
        "DATA_DIR": str(settings.data_dir),
        "SAMPLE_DATA_DIR": str(settings.sample_data_dir),
        "EVALUATION_DIR": str(settings.evaluation_dir),
        "MODEL_PROVIDER": settings.model_provider,
        "ANONYMIZED_TELEMETRY": "False",
    }
    return StdioServerParameters(
        command=sys.executable,
        args=["-m", "app.mcp_server"],
        env=env,
        cwd=str(BACKEND_DIR),
    )


async def _call_once(name: str, arguments: dict[str, Any], role: str) -> dict[str, Any]:
    async with stdio_client(_server_parameters(role)) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            result = await session.call_tool(name, arguments)
    if getattr(result, "is_error", False):
        raise RuntimeError(_result_text(result) or f"MCP tool {name} failed")
    structured = getattr(result, "structured_content", None)
    if isinstance(structured, dict):
        # Some SDK versions wrap primitive returns; unwrap a lone result key.
        if set(structured.keys()) == {"result"} and isinstance(
            structured["result"], dict
        ):
            return structured["result"]
        return structured
    text = _result_text(result)
    if text:
        try:
            parsed = json.loads(text)
            return parsed if isinstance(parsed, dict) else {"result": parsed}
        except json.JSONDecodeError:
            return {"result": text}
    return {}


def _result_text(result: Any) -> str:
    parts = []
    for item in getattr(result, "content", []) or []:
        text = getattr(item, "text", None)
        if text:
            parts.append(text)
    return "\n".join(parts)


async def call_mcp_tool(
    name: str,
    arguments: dict[str, Any],
    role: str = "viewer",
    timeout_seconds: float = 25.0,
) -> dict[str, Any]:
    """Invoke a tool through a real MCP client session over stdio."""
    attempts = 2 if name in READ_TOOLS else 1
    last_error: Exception | None = None
    with tracer.start_as_current_span(f"mcp.tool.{name}") as span:
        span.set_attribute("mcp.tool", name)
        span.set_attribute("mcp.role", role)
        for attempt in range(attempts):
            try:
                return await asyncio.wait_for(
                    _call_once(name, arguments, role), timeout=timeout_seconds
                )
            except Exception as exc:  # retry read tools once, never writes
                last_error = exc
                if attempt + 1 >= attempts:
                    raise
                await asyncio.sleep(0.3)
    raise RuntimeError(str(last_error))


async def list_mcp_tools(role: str = "viewer") -> list[str]:
    async with stdio_client(_server_parameters(role)) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            result = await session.list_tools()
    return [tool.name for tool in result.tools]
