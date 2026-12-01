"""Pytest config: load .env, declare gateway parametrization, fixtures.

Each MCP test row runs against the three gateways (contextforge/litellm/
bifrost). Each AI test row runs against LiteLLM and Bifrost.

Users are loaded from `.auth/<gateway>/<user>.json` written by the seed
scripts. If an auth file is missing the test is skipped (not failed), so
`just seed` ordering is enforced via README instructions."""
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
AUTH = ROOT / ".auth"


def _load_env() -> None:
    env = ROOT / ".env"
    if not env.exists():
        return
    for raw in env.read_text().splitlines():
        if not raw or raw.lstrip().startswith("#") or "=" not in raw:
            continue
        k, _, v = raw.partition("=")
        os.environ.setdefault(k, v)


_load_env()


MCP_GATEWAYS = {
    "contextforge": {"mcp_url": "http://localhost:4444/mcp"},
    "litellm": {"mcp_url": "http://localhost:4000/mcp"},
    "bifrost": {"mcp_url": "http://localhost:8080/mcp"},
}

AI_GATEWAYS = {
    "litellm": {"base_url": "http://localhost:4000/v1", "anthropic": "http://localhost:4000"},
    "bifrost": {"base_url": "http://localhost:8080/v1", "anthropic": "http://localhost:8080"},
}

USERS = ["alice", "bob", "carol", "dave"]


def _user_key(gateway: str, user: str) -> str | None:
    p = AUTH / gateway / f"{user}.json"
    if not p.exists():
        return None
    try:
        return json.loads(p.read_text()).get("key")
    except Exception:
        return None


@pytest.fixture
def user_key():
    def _get(gateway: str, user: str) -> str:
        k = _user_key(gateway, user)
        if not k:
            pytest.skip(f"no seeded key for {user} on {gateway}; run `just seed`")
        return k
    return _get


def pytest_generate_tests(metafunc):
    # Parametrize `gateway` based on marker.
    if "gateway" in metafunc.fixturenames:
        if "mcp_gateway" in metafunc.fixturenames or "mcp" in [m.name for m in metafunc.definition.iter_markers()]:
            metafunc.parametrize("gateway", list(MCP_GATEWAYS.keys()))
        elif "ai" in [m.name for m in metafunc.definition.iter_markers()]:
            metafunc.parametrize("gateway", list(AI_GATEWAYS.keys()))
