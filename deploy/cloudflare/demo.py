"""Fictional MCP probe for the Cloudflare Python runtime."""

import json

from mcp_protocol import VERSIONS, demo_tools, dispatch
from workers import Request, Response, WorkerEntrypoint


class Default(WorkerEntrypoint):
    """Expose the same fictional tool with the Workers HTTP adapter."""

    async def fetch(self, request: Request) -> Response:
        """Handle the JSON-response flavor of Streamable HTTP."""
        from urllib.parse import urlsplit

        headers = {"Cache-Control": "no-store"}
        if urlsplit(request.url).path != "/mcp":
            return Response("", status=404, headers=headers)
        if request.headers.get("Origin"):
            return Response("", status=403, headers=headers)
        if request.method != "POST":
            return Response(
                "",
                status=405,
                headers={**headers, "Allow": "POST"},
            )
        if (
            request.headers.get(
                "MCP-Protocol-Version",
                VERSIONS[0],
            )
            not in VERSIONS
        ):
            return Response("", status=400, headers=headers)
        content_type = request.headers.get("Content-Type") or ""
        media_type = content_type.partition(";")[0].strip().lower()
        if media_type != "application/json":
            return Response("", status=415, headers=headers)
        try:
            body = await request.text()
            if len(body.encode()) > 65536:
                return Response("", status=413, headers=headers)
            result = dispatch(json.loads(body), demo_tools())
        except (ValueError, RecursionError):
            return Response("", status=400, headers=headers)
        if result is None:
            return Response(None, status=202, headers=headers)
        return Response(
            json.dumps(result),
            headers={**headers, "Content-Type": "application/json"},
        )
