import { test, mock } from "node:test";
import assert from "node:assert/strict";
import worker from "../deploy/cloudflare/gateway.ts";

test("gateway preserves OAuth challenges and MCP request headers", async () => {
  const request = new Request("https://edge.example/mcp", {
    method: "POST",
    body: "{}",
    headers: {
      Authorization: "Bearer synthetic",
      "MCP-Protocol-Version": "2025-11-25",
      "CF-Access-Jwt-Assertion": "ignored",
    },
  });
  const challenge = 'Bearer scope="garmin:read"';
  const upstream = mock.method(globalThis, "fetch", async (url, options) => {
    assert.equal(url.href, "https://vps.example/mcp");
    assert.equal(options.headers.get("Authorization"), "Bearer synthetic");
    assert.equal(options.headers.get("MCP-Protocol-Version"), "2025-11-25");
    assert.equal(options.headers.has("CF-Access-Jwt-Assertion"), false);
    assert.equal(options.redirect, "manual");
    return new Response(null, {status: 401, headers: {"WWW-Authenticate": challenge}});
  });
  try {
    const response = await worker.fetch(request, {VPS_ORIGIN: "https://vps.example"});
    assert.equal(upstream.mock.callCount(), 1);
    assert.equal(response.status, 401);
    assert.equal(response.headers.get("WWW-Authenticate"), challenge);
    assert.equal(response.headers.get("Cache-Control"), "no-store");
  } finally {
    upstream.mock.restore();
  }
});
