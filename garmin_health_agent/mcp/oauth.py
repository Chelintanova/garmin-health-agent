"""Verify an owner-scoped OAuth bearer using trusted HTTPS introspection."""

import os
import time
from dataclasses import dataclass, field
from urllib.parse import urlsplit

import requests

from garmin_health_agent.mcp.protocol import SCOPES

METADATA_PATH = "/.well-known/oauth-protected-resource/mcp"


@dataclass(frozen=True)
class OAuth:
    """Configuration for an external RFC 7662 authorization server."""

    resource: str
    issuer: str
    introspection_url: str
    owner: str
    client_id: str
    client_secret: str = field(repr=False)

    @classmethod
    def from_env(cls) -> "OAuth":
        """Require HTTPS configuration for public Garmin access."""
        names = (
            "RESOURCE",
            "ISSUER",
            "INTROSPECTION_URL",
            "OWNER",
            "CLIENT_ID",
            "CLIENT_SECRET",
        )
        values = [os.environ.get(f"MCP_OAUTH_{name}", "") for name in names]
        oauth = cls(*values)
        if not all(values):
            raise ValueError("Incomplete MCP OAuth configuration")
        for value in (oauth.resource, oauth.issuer, oauth.introspection_url):
            url = urlsplit(value)
            if (
                url.scheme != "https"
                or not url.hostname
                or url.username
                or url.fragment
                or url.query
            ):
                raise ValueError(
                    "Expected HTTPS OAuth URLs without credentials, "
                    "queries or fragments"
                )
        if urlsplit(oauth.resource).path != "/mcp":
            raise ValueError("OAuth resource must end with /mcp")
        return oauth

    def metadata(self) -> dict:
        """Advertise the exact public resource and supported scope."""
        return {
            "resource": self.resource,
            "authorization_servers": [self.issuer],
            "scopes_supported": SCOPES,
        }

    def challenge(self, insufficient_scope: bool = False) -> str:
        """Build an RFC 6750 challenge with the resource metadata URL."""
        base = self.resource.removesuffix("/mcp")
        suffix = ', error="insufficient_scope"' if insufficient_scope else ""
        return (
            f'Bearer resource_metadata="{base}{METADATA_PATH}", '
            f'scope="{SCOPES[0]}"{suffix}'
        )

    def status(self, authorization: str) -> int:
        """Return the HTTP status for the introspected bearer token."""
        scheme, _, token = authorization.partition(" ")
        if (
            scheme.lower() != "bearer"
            or not token
            or any(c.isspace() for c in token)
        ):
            return 401
        try:
            response = requests.post(
                self.introspection_url,
                data={
                    "token": token,
                    "token_type_hint": "access_token",
                },
                auth=(self.client_id, self.client_secret),
                timeout=5,
                allow_redirects=False,
            )
            if response.status_code != 200:
                return 401
            claims = response.json()
        except (ValueError, requests.RequestException):
            return 401
        if not isinstance(claims, dict):
            return 401
        audience = claims.get("aud")
        expiry = claims.get("exp")
        not_before = claims.get("nbf", 0)
        if (
            claims.get("active") is not True
            or claims.get("iss") != self.issuer
            or claims.get("sub") != self.owner
            or not (
                audience == self.resource
                or isinstance(audience, list)
                and self.resource in audience
            )
            or type(expiry) not in (int, float)
            or not time.time() < expiry < float("inf")
            or type(not_before) not in (int, float)
            or not 0 <= not_before <= time.time()
            or str(claims.get("token_type", "Bearer")).lower() != "bearer"
        ):
            return 401
        scope = claims.get("scope")
        return (
            200
            if isinstance(scope, str) and SCOPES[0] in scope.split()
            else 403
        )
