"""mock-secure: MCP server that does its own authentication.

Accepts EITHER:
  - OAuth 2.1 bearer token from Keycloak issued for its own audience
    (`mock-secure`), discovered via protected-resource metadata, OR
  - a per-user static API key via `Authorization: Bearer <key>` or
    `X-API-Key: <key>`.

Rejects requests with no user credential or with the gateway's own creds.
Tools: `my_profile` returns the authenticated user, `my_rows` returns only
that user's rows from a tiny dataset (mimics Cube/warehouse RLS).
"""
from __future__ import annotations

import json
import os
from typing import Any

import httpx
import jwt
from jwt import PyJWKClient
from mcp.server.fastmcp import Context, FastMCP
from starlette.requests import Request
from starlette.responses import JSONResponse

ISSUER = os.environ.get("KEYCLOAK_ISSUER", "")
JWKS_URL = os.environ.get("KEYCLOAK_JWKS_URL", "")
AUDIENCE = os.environ.get("MOCK_SECURE_AUDIENCE", "mock-secure")

API_KEYS = {
    os.environ.get("MOCK_SECURE_API_KEY_ALICE", ""): "alice",
    os.environ.get("MOCK_SECURE_API_KEY_BOB", ""): "bob",
}
API_KEYS = {k: v for k, v in API_KEYS.items() if k}

DATASET = {
    "alice": [{"row_id": 1, "secret": "alice-only-A"}, {"row_id": 2, "secret": "alice-only-B"}],
    "bob": [{"row_id": 10, "secret": "bob-only-A"}, {"row_id": 11, "secret": "bob-only-B"}],
}

_jwk_client: PyJWKClient | None = None
if JWKS_URL:
    try:
        _jwk_client = PyJWKClient(JWKS_URL, cache_keys=True)
    except Exception:
        _jwk_client = None


def _authenticate(headers: dict[str, str]) -> tuple[str | None, str | None]:
    """Return (username, reason_if_rejected)."""
    auth = headers.get("authorization", "")
    api_key_header = headers.get("x-api-key", "")

    # Try OAuth bearer first.
    if auth.lower().startswith("bearer "):
        candidate = auth.split(None, 1)[1]
        # Is it a Keycloak JWT for our audience?
        try:
            if _jwk_client:
                key = _jwk_client.get_signing_key_from_jwt(candidate).key
                claims = jwt.decode(
                    candidate, key, algorithms=["RS256"],
                    audience=AUDIENCE, issuer=ISSUER,
                )
                return claims.get("preferred_username") or claims.get("sub"), None
        except Exception:
            pass
        # Is it a per-user API key passed as a bearer?
        if candidate in API_KEYS:
            return API_KEYS[candidate], None
        return None, "invalid bearer: not a mock-secure JWT and not a known API key"

    if api_key_header and api_key_header in API_KEYS:
        return API_KEYS[api_key_header], None

    return None, "no credential"


# Advertise OAuth 2.1 protected-resource metadata so MCP OAuth discovery works.
mcp = FastMCP("mock-secure", host="0.0.0.0", port=8000)


@mcp.tool()
def my_profile(ctx: Context) -> dict:
    try:
        req = ctx.request_context.request  # type: ignore[attr-defined]
        headers = {k.lower(): v for k, v in dict(req.headers).items()}
    except Exception:
        headers = {}
    user, err = _authenticate(headers)
    if err:
        return {"error": err}
    return {"username": user, "server": "mock-secure"}


@mcp.tool()
def my_rows(ctx: Context) -> dict:
    try:
        req = ctx.request_context.request  # type: ignore[attr-defined]
        headers = {k.lower(): v for k, v in dict(req.headers).items()}
    except Exception:
        headers = {}
    user, err = _authenticate(headers)
    if err:
        return {"error": err}
    return {"username": user, "rows": DATASET.get(user, [])}


# Protected-resource metadata endpoint (RFC 9728) so MCP clients can discover
# the authorization server for this resource.
async def _protected_resource_metadata(request: Request) -> JSONResponse:
    return JSONResponse({
        "resource": "mock-secure",
        "authorization_servers": [ISSUER] if ISSUER else [],
        "bearer_methods_supported": ["header"],
        "resource_name": "mock-secure MCP",
    })


app = mcp.streamable_http_app()
app.add_route("/.well-known/oauth-protected-resource", _protected_resource_metadata, methods=["GET"])


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)
