"""Bifrost seed: create per-user virtual keys with model allow-lists, budgets
and MCP tool filters. Note: OSS Bifrost has no SSO/RBAC — identity is per
virtual key. We mimic team RBAC by setting `team_id` metadata per VK and
by filtering tools at the VK level (deny-by-default). Idempotent."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from urllib import error, request

BASE = os.environ.get("BIFROST_BASE", "http://localhost:8080")
# OSS Bifrost names this the "setup token" (bootstraps governance API).
ADMIN_KEY = os.environ.get("BIFROST_SETUP_TOKEN") or os.environ["BIFROST_ADMIN_API_KEY"]

# Bifrost v2 does NOT auto-load providers from the mounted config.json. Providers
# must be registered via the API. Provider spec per provider type:
PROVIDER_SPECS = [
    {
        # Bifrost POST /api/providers wants `provider` (echoed back as `name`).
        # env.VAR syntax is NOT resolved — seed substitutes from os.environ.
        "provider": "bedrock",
        "network_config": {},
        "keys": [{
            "models": ["*"],
            "weight": 1.0,
            "bedrock_key_config": {
                "access_key": os.environ.get("AWS_ACCESS_KEY_ID", ""),
                "secret_key": os.environ.get("AWS_SECRET_ACCESS_KEY", ""),
                "region": os.environ.get("AWS_REGION", "us-east-1"),
            },
        }],
    },
    {
        "provider": "openai",
        # mock-llm sits on a private docker IP — allow_private_network required.
        "network_config": {
            "base_url": "http://mock-llm:8000/v1",
            "allow_private_network": True,
        },
        "keys": [{
            "models": ["mock-small", "mock-large"],
            "weight": 1.0,
            "value": "sk-not-real",
        }],
    },
]

# Bifrost v2 does NOT auto-load MCP clients from config.json either — register
# via API. Names here must match the `mcp_client_name` fields on VKs below.
# Bifrost exposes a tool only if it is listed in the MCP CLIENT's own
# `tools_to_execute`. Per-VK `mcp_configs[].tools_to_execute` is a further
# filter *below* this. allow_by_default alone is not enough to make tools
# appear in `/mcp` list_tools.
_SHARED_BEARER = f"Bearer {os.environ.get('MOCK_SHARED_SERVICE_TOKEN', '')}"
MCP_CLIENT_SPECS = [
    {"name": "mock_dbt", "connection_type": "http",
     "connection_string": "http://mock-dbt:8000/mcp",
     "allow_by_default": True, "allow_on_all_virtual_keys": True,
     "tools_to_execute": ["list_models", "get_lineage", "compile_sql", "run_model"],
     "static_headers": {"Authorization": _SHARED_BEARER}},
    {"name": "mock_airflow", "connection_type": "http",
     "connection_string": "http://mock-airflow:8000/mcp",
     "allow_by_default": True, "allow_on_all_virtual_keys": True,
     "tools_to_execute": ["list_dags", "get_dag_runs", "trigger_dag", "pause_dag"],
     "static_headers": {"Authorization": _SHARED_BEARER}},
    {"name": "mock_cube", "connection_type": "http",
     "connection_string": "http://mock-cube:8000/mcp",
     "allow_by_default": True, "allow_on_all_virtual_keys": True,
     "tools_to_execute": ["list_cubes", "query_metric"]},
    {"name": "mock_whoami_http", "connection_type": "http",
     "connection_string": "http://mock-whoami:8000/mcp",
     "allow_by_default": True, "allow_on_all_virtual_keys": True,
     "tools_to_execute": ["whoami", "echo", "slow"]},
    {"name": "mock_secure", "connection_type": "http",
     "connection_string": "http://mock-secure:8000/mcp",
     "allow_by_default": True, "allow_on_all_virtual_keys": True,
     "tools_to_execute": ["my_profile", "my_rows"]},
]

# Bedrock VKs filter on the actual provider model id (inference profile ID),
# not on our local alias names.
BEDROCK_SMALL = os.environ.get("BEDROCK_MODEL_SMALL", "")
BEDROCK_LARGE = os.environ.get("BEDROCK_MODEL_LARGE", "")

# (user, team, bedrock models, openai models, allowed MCP tools)
USERS = [
    ("alice", "data-eng",
     [BEDROCK_SMALL, BEDROCK_LARGE], ["mock-small", "mock-large"],
     {"mock_dbt": ["*"], "mock_airflow": ["*"], "mock_whoami_http": ["*"],
      "mock_secure": ["*"]}),
    ("bob", "analytics",
     [BEDROCK_SMALL], ["mock-small"],
     {"mock_dbt": ["list_models", "get_lineage"], "mock_cube": ["*"],
      "mock_whoami_http": ["*"], "mock_secure": ["*"]}),
    ("carol", "business",
     [BEDROCK_SMALL], ["mock-small"],
     {"mock_cube": ["*"]}),
    ("dave", "data-eng",
     [BEDROCK_SMALL, BEDROCK_LARGE], ["mock-small", "mock-large"],
     {"mock_dbt": ["*"], "mock_airflow": ["*"], "mock_cube": ["*"],
      "mock_whoami_http": ["*"]}),
]

BUDGETS = {"data-eng": 1.00, "analytics": 0.50, "business": 0.50}


def _call(method: str, path: str, body: dict | None = None):
    url = f"{BASE}{path}"
    data = json.dumps(body).encode() if body else None
    # OSS Bifrost's governance API requires the setup token in a dedicated
    # header — not Authorization: Bearer.
    req = request.Request(url, data=data, method=method, headers={
        "X-Bifrost-Setup-Token": ADMIN_KEY, "Content-Type": "application/json",
    })
    try:
        with request.urlopen(req, timeout=15) as r:
            raw = r.read()
            try:
                return r.status, json.loads(raw)
            except Exception:
                return r.status, raw.decode()
    except error.HTTPError as e:
        return e.code, e.read().decode(errors="ignore")


def _ensure_providers() -> None:
    """Idempotent: register each provider (replace if already exists). Without
    this step Bifrost returns 'invalid provider name: bedrock' because v2
    does NOT auto-load providers from the mounted config.json."""
    c, r = _call("GET", "/api/providers")
    existing: set[str] = set()
    if c < 300 and isinstance(r, dict):
        for p in r.get("providers", []) or []:
            if isinstance(p, dict) and p.get("name"):
                existing.add(p["name"])
    for spec in PROVIDER_SPECS:
        name = spec["provider"]
        if name in existing:
            _call("PUT", f"/api/providers/{name}", spec)
        else:
            _call("POST", "/api/providers", spec)


def _ensure_mcp_clients() -> None:
    """Idempotent: register each MCP client with allow_by_default=true so all
    discovered tools are immediately enabled. v2 does not auto-load MCP
    clients from config.json, so VKs that reference `mcp_client_name` fail
    with 'unknown mcp_client_name' until this runs. For updates Bifrost's
    endpoint is `PUT /api/mcp/client/<UUID>`, keyed by client_id not name."""
    c, r = _call("GET", "/api/mcp/clients")
    name_to_id: dict[str, str] = {}
    if c < 300 and isinstance(r, dict):
        for cli in r.get("clients", []) or []:
            cfg = cli.get("config", cli) if isinstance(cli, dict) else {}
            n = cfg.get("name")
            cid = cfg.get("client_id")
            if n and cid:
                name_to_id[n] = cid
    for spec in MCP_CLIENT_SPECS:
        name = spec["name"]
        if name in name_to_id:
            _call("PUT", f"/api/mcp/client/{name_to_id[name]}", spec)
        else:
            _call("POST", "/api/mcp/client", spec)


def _existing_vk(name: str) -> str | None:
    c, r = _call("GET", "/api/governance/virtual-keys")
    if c >= 300 or r is None:
        return None
    if isinstance(r, list):
        items = r
    elif isinstance(r, dict):
        items = r.get("virtual_keys") or r.get("items") or r.get("data") or []
    else:
        items = []
    if not isinstance(items, list):
        items = []
    for vk in items:
        if not isinstance(vk, dict):
            continue
        if vk.get("name") == name:
            return vk.get("id") or vk.get("vk_id")
    return None


def main() -> None:
    out = Path(".auth/bifrost")
    out.mkdir(parents=True, exist_ok=True)

    _ensure_providers()
    _ensure_mcp_clients()

    for user, team, bedrock_models, openai_models, tool_filters in USERS:
        name = f"{user}-key"
        vkid = _existing_vk(name)
        body = {
            "name": name,
            "description": f"{user} on team {team}",
            "is_active": True,
            "metadata": {"team": team, "user": user},
            "provider_configs": [
                {"provider": "bedrock", "allowed_models": bedrock_models},
                {"provider": "openai", "allowed_models": openai_models},
            ],
            "budgets": [{"max_limit": BUDGETS[team], "reset_duration": "30d"}],
            "mcp_configs": [
                {"mcp_client_name": s, "tools_to_execute": tools}
                for s, tools in tool_filters.items()
            ],
        }
        if vkid:
            # Idempotence: delete-and-recreate (PUT shape differs from POST
            # and often silently drops fields). Safer to delete + POST.
            _call("DELETE", f"/api/governance/virtual-keys/{vkid}")
        c, r = _call("POST", "/api/governance/virtual-keys", body)
        if c < 300 and isinstance(r, dict):
            # Bifrost returns {"virtual_key": {"id","value",...}}.
            vk = r.get("virtual_key") or r
            tok = vk.get("value") or vk.get("key")
            vk_id = vk.get("id") or vk.get("vk_id")
            if tok:
                (out / f"{user}.json").write_text(json.dumps({
                    "user": user, "team": team, "key": tok, "vk_id": vk_id,
                }))
                continue
        print(f"[bf] vk for {user}: HTTP {c} {str(r)[:200]}", file=sys.stderr)
