"""Mock whoami MCP server. Returns every received header and any JWT claims.

- streamable HTTP on :8000/mcp (default)
- also usable as a stdio-launched server by running `python server.py --stdio`
"""
from __future__ import annotations

import base64
import json
import sys
import time
from typing import Any

import jwt
from mcp.server.fastmcp import FastMCP, Context

mcp = FastMCP("mock-whoami", host="0.0.0.0", port=8000)

SECRET_HEADER_PATTERNS = ("auth", "api-key", "x-mcp-", "cookie", "token")


def _mask(v: str) -> str:
    if not v:
        return v
    return v[:4] + "…" + v[-4:] if len(v) > 8 else "***"


def _mask_headers(h: dict[str, str]) -> dict[str, str]:
    out = {}
    for k, v in h.items():
        if any(p in k.lower() for p in SECRET_HEADER_PATTERNS):
            out[k] = _mask(v)
        else:
            out[k] = v
    return out


def _decode_claims(auth_header: str) -> dict[str, Any] | None:
    if not auth_header.lower().startswith("bearer "):
        return None
    token = auth_header.split(None, 1)[1]
    try:
        # We don't verify — the gateway did (or will). Caller is informational.
        return jwt.decode(token, options={"verify_signature": False})
    except Exception:
        return None


def _headers(ctx: Context | None) -> dict[str, str]:
    try:
        req = ctx.request_context.request  # type: ignore[attr-defined]
        return {k.lower(): v for k, v in dict(req.headers).items()}
    except Exception:
        return {}


@mcp.tool()
def whoami(ctx: Context) -> dict:
    """Return every received header (masked) and decoded JWT claims."""
    h = _headers(ctx)
    return {
        "headers": _mask_headers(h),
        "claims": _decode_claims(h.get("authorization", "")),
    }


@mcp.tool()
def echo(params: dict) -> dict:
    """Echo arbitrary params back."""
    return {"echo": params, "at": time.time()}


@mcp.tool()
def slow(ms: int = 100) -> dict:
    """Sleep `ms` milliseconds then return."""
    time.sleep(max(0, ms) / 1000.0)
    return {"slept_ms": ms}


if __name__ == "__main__":
    if "--stdio" in sys.argv:
        mcp.run(transport="stdio")
    else:
        mcp.run(transport="streamable-http")
