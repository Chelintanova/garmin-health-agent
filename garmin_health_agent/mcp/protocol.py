"""Read-only JSON-RPC tool dispatch shared by the HTTP entry points."""

import json
from collections.abc import Callable
from typing import Any

VERSIONS = ("2025-03-26", "2025-06-18", "2025-11-25")
SCOPES = ["garmin:read"]
DEMO = {"fictional": True, "sleepDurationSeconds": 27000}


def dispatch(
    message: Any,
    tools: dict[str, tuple[dict, Callable]],
) -> dict | None:
    """Process a stateless MCP message and omit notification bodies."""
    request_id = message.get("id") if isinstance(message, dict) else None

    def error(code: int, description: str) -> dict:
        """Create a JSON-RPC error without echoing request data."""
        return {
            "jsonrpc": "2.0",
            "id": request_id,
            "error": {"code": code, "message": description},
        }

    if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
        return error(-32600, "Invalid Request")
    method = message.get("method")
    if method is None and ("result" in message or "error" in message):
        return None
    if not isinstance(method, str):
        return error(-32600, "Invalid Request")
    if "id" not in message and method.startswith("notifications/"):
        return None
    if type(request_id) not in (str, int):
        return error(-32600, "Invalid Request")
    params = message.get("params", {})
    if not isinstance(params, dict):
        return error(-32602, "Invalid params")
    if method == "initialize":
        version = params.get("protocolVersion")
        result = {
            "protocolVersion": (
                version if version in VERSIONS else VERSIONS[-1]
            ),
            "serverInfo": {"name": "garmin-health-agent", "version": "0.1.0"},
            "capabilities": {"tools": {}},
        }
    elif method == "ping":
        result = {}
    elif method == "tools/list":
        result = {"tools": [definition for definition, _ in tools.values()]}
    elif method == "tools/call":
        name = params.get("name")
        args = params.get("arguments", {})
        if (
            not isinstance(name, str)
            or name not in tools
            or not isinstance(args, dict)
        ):
            return error(-32602, "Invalid tool or arguments")
        try:
            value = tools[name][1](args)
            result = {
                "content": [
                    {
                        "type": "text",
                        "text": json.dumps(value, ensure_ascii=False),
                    }
                ]
            }
        except ValueError:
            return error(-32602, "Invalid arguments")
        # Return a generic tool error without exposing upstream details.
        except Exception:  # noqa: BLE001
            result = {
                "isError": True,
                "content": [
                    {"type": "text", "text": "Garmin request unavailable."}
                ],
            }
    else:
        return error(-32601, "Method not found")
    return {"jsonrpc": "2.0", "id": request_id, "result": result}


def demo_sleep(args: dict) -> dict:
    """Return fictional sleep duration without calling Garmin."""
    if args:
        raise ValueError("No arguments expected")
    return DEMO.copy()


def definition(
    name: str,
    description: str,
    properties: dict | None = None,
    *,
    oauth: bool = False,
) -> dict:
    """Publish a read-only tool schema and its optional OAuth scope."""
    tool = {
        "name": name,
        "description": description,
        "annotations": {"readOnlyHint": True},
        "inputSchema": {
            "type": "object",
            "properties": properties or {},
            "additionalProperties": False,
        },
    }
    if oauth:
        scheme = [{"type": "oauth2", "scopes": SCOPES}]
        tool.update(securitySchemes=scheme, _meta={"securitySchemes": scheme})
    return tool


def demo_tools(*, oauth: bool = False) -> dict[str, tuple[dict, Callable]]:
    """Register the synthetic connection-test tool."""
    return {
        "demo_sleep": (
            definition(
                "demo_sleep",
                "Fictional sleep duration.",
                oauth=oauth,
            ),
            demo_sleep,
        )
    }
