"""Thin MCP client helper using the official Python SDK.

- `list_tools(gateway, user)` — returns tool names reachable by that user
- `call_tool(gateway, user, name, args)` — returns (ok, result_or_error)

The gateway URL and per-user auth header shape differ per gateway:
  contextforge: Bearer <per-user ContextForge token>  (session cookie or JWT)
  litellm:      Authorization: Bearer <litellm key>
  bifrost:      Authorization: Bearer <vk key>
"""
from __future__ import annotations

import os
from typing import Any

from tests.conftest import MCP_GATEWAYS


def _url(gateway: str) -> str:
    return MCP_GATEWAYS[gateway]["mcp_url"]


async def _session(gateway: str, user_key: str):
    # Import lazily so test collection works without the SDK installed.
    from mcp import ClientSession
    from mcp.client.streamable_http import streamablehttp_client
    headers = {"Authorization": f"Bearer {user_key}"}
    return streamablehttp_client, headers


async def list_tools(gateway: str, user_key: str) -> list[str]:
    from mcp import ClientSession
    from mcp.client.streamable_http import streamablehttp_client
    async with streamablehttp_client(_url(gateway), headers={"Authorization": f"Bearer {user_key}"}) as (r, w, _):
        async with ClientSession(r, w) as s:
            await s.initialize()
            res = await s.list_tools()
            return [t.name for t in res.tools]


async def call_tool(gateway: str, user_key: str, name: str, args: dict | None = None) -> tuple[bool, Any]:
    from mcp import ClientSession
    from mcp.client.streamable_http import streamablehttp_client
    try:
        async with streamablehttp_client(_url(gateway), headers={"Authorization": f"Bearer {user_key}"}) as (r, w, _):
            async with ClientSession(r, w) as s:
                await s.initialize()
                res = await s.call_tool(name, args or {})
                return True, res
    except Exception as e:
        return False, repr(e)
