"""Serve the Garmin MCP tools on a loopback Streamable HTTP endpoint."""

import argparse
import json
import logging
from collections.abc import Callable
from datetime import date, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from garmin_health_agent.core import (
    MSK,
    client_factory,
    moscow_dates,
    one_night,
    report,
)
from garmin_health_agent.mcp.oauth import METADATA_PATH, OAuth
from garmin_health_agent.mcp.protocol import (
    VERSIONS,
    definition,
    demo_tools,
    dispatch,
)


def build_tools(mode: str, factory: Callable, oauth: bool) -> dict:
    """Expose the demo alone or add authenticated Garmin readers."""
    tools = demo_tools(oauth=oauth)
    if mode == "demo":
        return tools

    def sleep(args: dict) -> dict:
        """Read one night, defaulting to the original wake-up date."""
        if set(args) - {"date"} or not isinstance(
            raw := args.get("date", "2026-11-21"),
            str,
        ):
            raise ValueError("Expected an ISO date")
        day = date.fromisoformat(raw)
        if day.isoformat() != raw or day > datetime.now(MSK).date():
            raise ValueError("Expected an ISO date through today")
        with factory() as client:
            return one_night(client, day)

    def summaries(args: dict) -> dict:
        """Read an inclusive 1–30 day report."""
        if set(args) - {"days"}:
            raise ValueError("Unexpected arguments")
        days = args.get("days", 7)
        now = datetime.now(MSK)
        moscow_dates(days, now)
        with factory() as client:
            return report(client, days, now)

    for name, description, properties, handler in (
        (
            "garmin_sleep_one_night",
            "Sleep for a wake-up date, seconds and Garmin score.",
            {
                "date": {
                    "type": "string",
                    "format": "date",
                    "default": "2026-11-21",
                }
            },
            sleep,
        ),
        (
            "garmin_report",
            "Daily summaries. Null means unavailable. Today is partial.",
            {
                "days": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 30,
                    "default": 7,
                }
            },
            summaries,
        ),
    ):
        tools[name] = (
            definition(name, description, properties, oauth=oauth),
            handler,
        )
    return tools


def make_server(
    port: int = 8765,
    mode: str = "demo",
    *,
    public: bool = False,
    oauth: OAuth | None = None,
    factory: Callable = client_factory,
    container: bool = False,
) -> ThreadingHTTPServer:
    """Create a local HTTP backend for direct or Docker access."""
    if mode not in ("demo", "garmin") or public != (oauth is not None):
        raise ValueError(
            "Invalid MCP mode or missing public OAuth configuration"
        )
    tools = build_tools(mode, factory, public)
    allowed_hosts: set[str] = set()

    class Handler(BaseHTTPRequestHandler):
        """Route stateless MCP requests without logging their contents."""

        def log_message(self, format: str, *args: object) -> None:
            """Suppress request logging."""

        def respond(
            self,
            status: int,
            body: dict | None = None,
            **headers: str,
        ) -> None:
            """Send a bounded JSON response or an empty status."""
            data = (
                b""
                if body is None
                else json.dumps(
                    body,
                    ensure_ascii=False,
                ).encode()
            )
            self.close_connection = True
            self.send_response(status)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(data)))
            if body is not None:
                self.send_header("Content-Type", "application/json")
            for key, value in headers.items():
                self.send_header(key, value)
            self.end_headers()
            if data:
                self.wfile.write(data)

        def valid_origin(self) -> bool:
            """Reject unexpected Host or browser Origin headers."""
            host = self.headers.get("Host", "")
            return host in allowed_hosts and self.headers.get("Origin") in (
                None,
                f"http://{host}",
            )

        def do_GET(self) -> None:
            """Serve OAuth metadata and decline SSE connections."""
            if not self.valid_origin():
                self.respond(403)
            elif oauth and self.path in (
                METADATA_PATH,
                "/.well-known/oauth-protected-resource",
            ):
                self.respond(200, oauth.metadata())
            elif self.path == "/mcp":
                self.respond(405, Allow="POST")
            else:
                self.respond(404)

        def do_DELETE(self) -> None:
            """Decline deletion because this server creates no sessions."""
            self.do_GET() if self.path == "/mcp" else self.respond(404)

        def do_POST(self) -> None:
            """Validate transport and authorization before dispatch."""
            if self.path != "/mcp":
                self.respond(404)
                return
            if (
                self.headers.get(
                    "MCP-Protocol-Version",
                    VERSIONS[0],
                )
                not in VERSIONS
            ):
                self.respond(400)
                return
            if (
                self.headers.get_content_type() != "application/json"
                or "Transfer-Encoding" in self.headers
            ):
                self.respond(415)
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 < length <= 65536:
                    self.respond(413)
                    return
                body = self.rfile.read(length)
                if not self.valid_origin():
                    self.respond(403)
                    return
                message = json.loads(body)
            except (ValueError, TimeoutError, RecursionError):
                self.respond(
                    400,
                    {
                        "jsonrpc": "2.0",
                        "id": None,
                        "error": {"code": -32700, "message": "Parse error"},
                    },
                )
                return
            if (
                oauth
                and (
                    status := oauth.status(
                        self.headers.get(
                            "Authorization",
                            "",
                        )
                    )
                )
                != 200
            ):
                self.respond(
                    status,
                    **{"WWW-Authenticate": oauth.challenge(status == 403)},
                )
                return
            result = dispatch(message, tools)
            self.respond(202 if result is None else 200, result)

        def setup(self) -> None:
            """Set a timeout for incomplete requests."""
            self.request.settimeout(10)
            super().setup()

    bind_host = "0.0.0.0" if container else "127.0.0.1"
    server = ThreadingHTTPServer((bind_host, port), Handler)
    allowed_hosts.update(
        f"{host}:{server.server_port}"
        for host in (
            "127.0.0.1",
            "localhost",
        )
    )
    return server


def main() -> None:
    """Run a local demo by default or an explicit real-data mode."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--mode", choices=("demo", "garmin"), default="demo")
    parser.add_argument(
        "--public",
        action="store_true",
        help="Require OAuth behind an HTTPS reverse proxy",
    )
    parser.add_argument(
        "--container",
        action="store_true",
        help="Bind inside Docker for loopback port publishing",
    )
    args = parser.parse_args()
    logging.disable(logging.CRITICAL)
    try:
        oauth = OAuth.from_env() if args.public else None
        server = make_server(
            args.port,
            args.mode,
            public=args.public,
            oauth=oauth,
            container=args.container,
        )
    except (ValueError, OSError):
        parser.exit(
            2,
            "MCP startup failed. Check the port and required public OAuth "
            "configuration.\n",
        )
    with server:
        bind_host, port = server.server_address
        print(f"MCP listening on {bind_host}:{port}/mcp", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
