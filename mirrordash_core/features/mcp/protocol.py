# SPDX-License-Identifier: AGPL-3.0-only
"""The Model Context Protocol, as much of it as a server with only tools needs: JSON-RPC 2.0 over one
HTTP POST per message ("Streamable HTTP" without the stream: every answer is plain JSON, no session).

ponytail: written out instead of the `mcp` package, which brings a second HTTP stack (httpx, sse-starlette,
pydantic-settings, jsonschema) into the core's venv on the Pi for four methods. When the mirror should
push something to the assistant (notifications, progress), take the package instead."""

import base64
import json
import logging
from dataclasses import dataclass

from pydantic import ValidationError

from mirrordash_core.config import get_core_version
from mirrordash_core.features.mcp import (  # noqa: F401  (they register their tools in TOOLS)
    care_tools,
    device_tools,
    integration_tools,
    module_tools,
    network_tools,
    system_tools,
)
from mirrordash_core.features.mcp.tools import TOOLS

logger = logging.getLogger("mirrordash.core.mcp")

# Newest first; a client asking for another one is answered with the newest, and decides itself
PROTOCOL_VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26")
INSTRUCTIONS = ("A MirrorDash smart mirror: a calm display of module cards (clock, weather, calendar ...). "
                "Call list_modules before changing a module: it gives the instance ids. A setting that holds a "
                "secret (an API key, a password) is never returned, but can be set.")

PARSE_ERROR, INVALID_REQUEST, METHOD_NOT_FOUND, INVALID_PARAMS = -32700, -32600, -32601, -32602


class RpcError(Exception):
    def __init__(self, code: int, message: str):
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class Image:
    """A tool's answer that is a picture (get_screenshot), sent as MCP image content."""
    data: bytes
    mime_type: str = "image/png"


def _error(request_id, code: int, message: str) -> dict:
    return {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}}


async def call_tool(params: dict) -> dict:
    """tools/call: a tool's own failure (a wrong argument, a module that isn't there) is a result with
    isError, which the assistant reads and corrects; only an unknown tool is a protocol error."""
    tool = TOOLS.get(params.get("name"))
    if tool is None:
        raise RpcError(INVALID_PARAMS, f"Unknown tool: {params.get('name')!r}")
    try:
        arguments = tool.arguments.model_validate(params.get("arguments") or {})
        result = await tool.run(arguments)
    except ValidationError as e:
        problems = "; ".join(f"{'.'.join(map(str, error['loc'])) or 'arguments'}: {error['msg']}" for error in e.errors())
        return {"content": [{"type": "text", "text": f"Wrong arguments: {problems}"}], "isError": True}
    except Exception as e:  # an HTTPException of the feature it calls (its detail), a ValueError, ...
        logger.info(f"MCP: {tool.name} failed: {e!r}")
        return {"content": [{"type": "text", "text": str(getattr(e, "detail", None) or e) or type(e).__name__}], "isError": True}
    logger.info(f"MCP: {tool.name}")
    if isinstance(result, Image):
        return {"content": [{"type": "image", "data": base64.b64encode(result.data).decode(), "mimeType": result.mime_type}]}
    return {"content": [{"type": "text", "text": json.dumps(result, ensure_ascii=False, default=str)}]}


async def _result(method: str, params: dict) -> dict:
    match method:
        case "initialize":
            asked = params.get("protocolVersion")
            return {"protocolVersion": asked if asked in PROTOCOL_VERSIONS else PROTOCOL_VERSIONS[0],
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "mirrordash", "version": get_core_version()},
                    "instructions": INSTRUCTIONS}
        case "ping":
            return {}
        case "tools/list":
            return {"tools": [tool.description() for tool in TOOLS.values()]}
        case "tools/call":
            return await call_tool(params)
    raise RpcError(METHOD_NOT_FOUND, f"Method not found: {method}")


async def answer(message) -> dict | None:
    """The answer to one JSON-RPC message; None for a notification (or a client's answer), which gets none."""
    if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
        return _error(None, INVALID_REQUEST, "Not a JSON-RPC 2.0 message")  # a batch (a list) too: MCP has none
    method, request_id = message.get("method"), message.get("id")
    if not isinstance(method, str) or "id" not in message:
        return None
    params = message.get("params") or {}
    if not isinstance(params, dict):
        return _error(request_id, INVALID_PARAMS, "params must be an object")
    try:
        return {"jsonrpc": "2.0", "id": request_id, "result": await _result(method, params)}
    except RpcError as e:
        return _error(request_id, e.code, str(e))
