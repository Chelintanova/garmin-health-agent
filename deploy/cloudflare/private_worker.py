"""Private Python Worker for Garmin normalization, not public MCP."""

import json
from urllib.parse import urlsplit

from workers import Response, WorkerEntrypoint

from garmin_health_agent.private_report import gateway_report


class Default(WorkerEntrypoint):
    """Only the authenticated gateway invokes this private Worker."""

    async def fetch(self, request):
        headers = {
            "Cache-Control": "no-store",
            "Content-Type": "application/json",
        }
        if (
            request.method != "POST"
            or urlsplit(request.url).path != "/normalize"
        ):
            return Response("", status=404, headers=headers)
        if request.headers.get("Origin"):
            return Response("", status=403, headers=headers)
        content_type = request.headers.get("Content-Type") or ""
        if (
            content_type.partition(";")[0].strip().lower()
            != "application/json"
        ):
            return Response("", status=415, headers=headers)
        try:
            raw = await request.text()
            if len(raw.encode()) > 2_000_000:
                return Response("", status=413, headers=headers)
            result = gateway_report(json.loads(raw))
            return Response(
                json.dumps(result, allow_nan=False), headers=headers
            )
        except (
            ValueError,
            KeyError,
            TypeError,
            RecursionError,
            OverflowError,
        ):
            return Response("", status=400, headers=headers)
