/** Forward MCP and protected resource discovery to an OAuth-enforcing VPS. */
interface Env {
  VPS_ORIGIN: string;
}

const metadata = [
  "/.well-known/oauth-protected-resource",
  "/.well-known/oauth-protected-resource/mcp",
];

export default {
  async fetch(request: Request, env: Env): Promise<Response> {
    const incoming = new URL(request.url);
    const isMcp = incoming.pathname === "/mcp";
    if (!isMcp && !metadata.includes(incoming.pathname)) {
      return new Response(null, { status: 404 });
    }
    const allowed = isMcp ? ["POST", "GET", "DELETE"] : ["GET"];
    if (!allowed.includes(request.method)) {
      return new Response(null, { status: 405, headers: { Allow: allowed.join(", ") } });
    }
    if (request.headers.has("Origin")) {
      return new Response(null, { status: 403 });
    }
    try {
      const target = new URL(env.VPS_ORIGIN);
      if (target.protocol !== "https:" || target.origin === incoming.origin ||
          target.username || target.password || target.pathname !== "/" || target.search || target.hash) {
        return new Response(null, { status: 503 });
      }
      target.pathname = incoming.pathname;
      const headers = new Headers();
      for (const name of ["accept", "content-type", "authorization", "mcp-protocol-version"]) {
        const value = request.headers.get(name);
        if (value) headers.set(name, value);
      }
      const upstream = await fetch(target, {
        method: request.method, headers, body: request.body, redirect: "manual",
      });
      if (upstream.status >= 300 && upstream.status < 400) {
        return new Response(null, { status: 502 });
      }
      const outgoing = new Headers(upstream.headers);
      outgoing.set("Cache-Control", "no-store");
      return new Response(upstream.body, { status: upstream.status, headers: outgoing });
    } catch {
      return new Response(null, { status: 502 });
    }
  },
};
