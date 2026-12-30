"""Integration tests for MCP HTTP and the existing CLI entry point."""

import contextlib
import io
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import Mock, patch

import requests
from fake_garmin import FakeGarmin

from garmin_health_agent import cli as agent
from garmin_health_agent.core import MSK
from garmin_health_agent.mcp.oauth import METADATA_PATH, OAuth
from garmin_health_agent.mcp.server import make_server


class TransportTest(unittest.TestCase):
    """Exercise JSON-RPC end to end using an ephemeral loopback port."""

    def start_server(self, mode: str, **kwargs: object) -> str:
        """Run an isolated server and register cleanup."""
        server = make_server(0, mode, **kwargs)
        thread = threading.Thread(target=server.serve_forever)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        return f"http://127.0.0.1:{server.server_port}"

    def rpc(
        self,
        url: str,
        method: str,
        params: dict | None = None,
        **kwargs: object,
    ) -> requests.Response:
        """Send a bounded MCP request with transport headers."""
        body = {"jsonrpc": "2.0", "method": method, "params": params or {}}
        if not method.startswith("notifications/"):
            body["id"] = 1
        headers = {
            "Accept": "application/json, text/event-stream",
            "MCP-Protocol-Version": "2025-11-25",
        }
        headers.update(kwargs)
        return requests.post(
            url + "/mcp",
            json=body,
            headers=headers,
            timeout=5,
        )

    def test_demo_discovery_and_call(self) -> None:
        """Initialize MCP, send a notification and call synthetic sleep."""
        factory = Mock(side_effect=AssertionError)
        url = self.start_server("demo", factory=factory)
        response = self.rpc(
            url,
            "initialize",
            {"protocolVersion": "2025-11-25"},
        )
        self.assertEqual(
            response.json()["result"]["protocolVersion"],
            "2025-11-25",
        )
        self.assertEqual(
            self.rpc(url, "notifications/initialized").status_code,
            202,
        )
        tools = self.rpc(url, "tools/list").json()["result"]["tools"]
        self.assertEqual([tool["name"] for tool in tools], ["demo_sleep"])
        result = self.rpc(
            url,
            "tools/call",
            {"name": "demo_sleep"},
        ).json()["result"]
        self.assertTrue(json.loads(result["content"][0]["text"])["fictional"])
        self.assertEqual(
            self.rpc(
                url, "tools/list", Origin="https://arbitrary.example"
            ).status_code,
            403,
        )
        self.assertEqual(
            requests.get(url + "/mcp", timeout=5).status_code,
            405,
        )
        factory.assert_not_called()

    def test_docker_bind_and_demo(self) -> None:
        """Accept Docker port forwarding and retain the demo-only default."""
        with make_server(0, container=True) as server:
            self.assertEqual(server.server_address[0], "0.0.0.0")
        url = self.start_server("demo", container=True)
        tools = self.rpc(url, "tools/list").json()["result"]["tools"]
        self.assertEqual([tool["name"] for tool in tools], ["demo_sleep"])

    def test_garmin_mock(self) -> None:
        """Discover tools and invoke the seven-day report and one night."""
        url = self.start_server("garmin", factory=FakeGarmin)
        names = {
            tool["name"]
            for tool in self.rpc(
                url,
                "tools/list",
            ).json()["result"]["tools"]
        }
        self.assertEqual(
            names,
            {"demo_sleep", "garmin_report", "garmin_sleep_one_night"},
        )
        for tool, args in (
            ("garmin_report", {"days": 7}),
            ("garmin_sleep_one_night", {}),
        ):
            result = self.rpc(
                url,
                "tools/call",
                {"name": tool, "arguments": args},
            ).json()["result"]
            data = json.loads(result["content"][0]["text"])
            if tool == "garmin_report":
                self.assertEqual(len(data["days"]), 7)
                self.assertTrue(data["days"][-1]["partial"])
                self.assertIsNone(data["days"][0]["steps"])
            else:
                self.assertEqual(data["date"], "2026-11-21")
                self.assertEqual(data["sleepScore"], 81)

    def test_public_fails_closed(self) -> None:
        """Reject startup without OAuth and calls without authorization."""
        with self.assertRaises(ValueError):
            make_server(0, "garmin", public=True)
        factory = Mock(side_effect=AssertionError)
        oauth = OAuth(
            "https://garmin.example/mcp",
            "https://issuer.example",
            "https://issuer.example/introspect",
            "owner",
            "client",
            "synthetic",
        )
        url = self.start_server(
            "garmin",
            public=True,
            oauth=oauth,
            factory=factory,
        )
        self.assertEqual(
            requests.get(url + METADATA_PATH, timeout=5).json(),
            oauth.metadata(),
        )
        response = self.rpc(
            url,
            "tools/call",
            {"name": "garmin_report", "arguments": {"days": 7}},
        )
        self.assertEqual(response.status_code, 401)
        self.assertIn("garmin:read", response.headers["WWW-Authenticate"])
        factory.assert_not_called()

    def test_public_scoped_call(self) -> None:
        """Require the owner and the correct scope for a report call."""
        resource = "https://garmin.example/mcp"
        issuer = "https://issuer.example"
        oauth = OAuth(
            resource,
            issuer,
            issuer + "/introspect",
            "owner",
            "client",
            "synthetic",
        )
        factory = Mock(side_effect=FakeGarmin)
        url = self.start_server(
            "garmin",
            public=True,
            oauth=oauth,
            factory=factory,
        )
        params = {"name": "garmin_report", "arguments": {"days": 7}}
        real_post = requests.post
        with patch("garmin_health_agent.mcp.oauth.requests.post") as post:
            # Patch introspection while leaving localhost HTTP intact.
            def request(target: str, **kwargs: object) -> requests.Response:
                """Mock introspection and pass through the MCP request."""
                if target != oauth.introspection_url:
                    return real_post(target, **kwargs)
                answer = Mock(spec=requests.Response)
                answer.status_code = 200
                token = kwargs["data"]["token"]
                answer.json.return_value = {
                    "active": True,
                    "iss": issuer,
                    "sub": "owner",
                    "aud": resource,
                    "exp": time.time() + 60,
                    "scope": "garmin:read" if token == "scoped" else "other",
                }
                return answer

            post.side_effect = request
            self.assertEqual(
                self.rpc(
                    url, "tools/call", params, Authorization="Bearer denied"
                ).status_code,
                403,
            )
            factory.assert_not_called()
            response = self.rpc(
                url,
                "tools/call",
                params,
                Authorization="Bearer scoped",
            )
            self.assertEqual(response.status_code, 200)
            content = response.json()["result"]["content"]
            result = json.loads(content[0]["text"])
            self.assertEqual(len(result["days"]), 7)
            factory.assert_called_once()


class CliTest(unittest.TestCase):
    """Run original CLI modes with synthetic data."""

    def test_check_and_scheduled_collection(self) -> None:
        """Exercise the status check, slot storage, exports and retries."""
        with (
            tempfile.TemporaryDirectory() as folder,
            patch.dict(os.environ, {"GARMIN_AGENT_STATE": folder}),
            patch.object(
                agent,
                "client_factory",
                FakeGarmin,
            ),
            patch.object(agent, "datetime", wraps=datetime) as clock,
        ):
            clock.now.return_value = datetime(2026, 12, 1, 21, tzinfo=MSK)
            output = io.StringIO()
            with (
                patch.object(
                    sys,
                    "argv",
                    ["agent.py", "--check"],
                ),
                contextlib.redirect_stdout(output),
            ):
                self.assertEqual(agent.main(), 0)
            self.assertIn("cycle_day: not_requested", output.getvalue())
            self.assertFalse((Path(folder) / "data").exists())
            with patch.object(
                sys,
                "argv",
                ["agent.py", "--start-date", "2026-12-01"],
            ):
                self.assertEqual(agent.main(), 0)
                self.assertEqual(agent.main(), 0)
            reports = Path(folder) / "reports"
            names = {path.name for path in reports.iterdir()}
            self.assertEqual(
                names,
                {
                    "2026-12-01-1200.md",
                    "2026-12-01-2000.md",
                    "trends.csv",
                    "trends.svg",
                },
            )
