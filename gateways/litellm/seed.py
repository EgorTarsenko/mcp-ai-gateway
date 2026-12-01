"""LiteLLM seed: create teams, users, virtual keys with model allow-lists and
explicit MCP server access (strict mode). Idempotent."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from urllib import error, request

BASE = os.environ.get("LITELLM_BASE", "http://localhost:4000")
MASTER = os.environ["LITELLM_MASTER_KEY"]

TEAMS = {
    "data-eng": {
        "models": ["bedrock-small", "bedrock-large", "mock-small", "mock-large"],
        "max_budget": 1.00,
        "allowed_mcp_servers": [
            "mock_dbt", "mock_airflow", "mock_cube", "mock_whoami_http",
            "mock_whoami_stdio", "mock_secure",
        ],
        "members": ["alice", "dave"],
    },
    "analytics": {
        "models": ["bedrock-small", "mock-small"],
        "max_budget": 0.50,
        "allowed_mcp_servers": [
            "mock_dbt", "mock_cube", "mock_whoami_http", "mock_secure",
        ],
        "members": ["bob", "dave"],
    },
    "business": {
        "models": ["bedrock-small", "mock-small"],
        "max_budget": 0.50,
        "allowed_mcp_servers": ["mock_cube"],
        "members": ["carol"],
    },
}

# Per-user allowed MCP tools (tool-level filter on the key).
USER_TOOL_FILTERS = {
    "alice": {},  # full inherited from team
    "bob": {
        # Analytics-read scope: hide the dbt write tool at the key level too.
        "mock_dbt": ["list_models", "get_lineage"],
    },
    "carol": {"mock_cube": ["list_cubes", "query_metric"]},
    "dave": {},
}


def _call(method: str, path: str, body: dict | None = None) -> tuple[int, dict | str]:
    url = f"{BASE}{path}"
    data = json.dumps(body).encode() if body else None
    req = request.Request(url, data=data, method=method, headers={
        "Authorization": f"Bearer {MASTER}", "Content-Type": "application/json",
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


def _team_id(alias: str) -> str:
    """Create team if missing; return its id. Idempotent."""
    c, r = _call("GET", "/team/list")
    if c < 300:
        teams = r if isinstance(r, list) else (r.get("teams", []) if isinstance(r, dict) else [])
        for t in teams:
            if isinstance(t, dict) and t.get("team_alias") == alias:
                return t["team_id"]
    c, r = _call("POST", "/team/new", {"team_alias": alias})
    return r["team_id"] if isinstance(r, dict) else ""


def _delete_key_by_alias(alias: str) -> None:
    """Idempotent key reset: find any key with this alias and delete it so
    the next POST /key/generate has no uniqueness collision. 404 is OK."""
    c, r = _call("GET", f"/key/list?key_alias={alias}&return_full_object=true")
    if c >= 300:
        return
    items = r.get("keys", []) if isinstance(r, dict) else (r if isinstance(r, list) else [])
    tokens = []
    for item in items:
        if not isinstance(item, dict):
            continue
        if item.get("key_alias") != alias:
            continue
        tok = item.get("token") or item.get("key_name") or item.get("key")
        if tok:
            tokens.append(tok)
    if tokens:
        _call("POST", "/key/delete", {"keys": tokens})


def main() -> None:
    # Tokens dir for test harness pickup.
    out = Path(".auth/litellm")
    out.mkdir(parents=True, exist_ok=True)

    for team_alias, cfg in TEAMS.items():
        tid = _team_id(team_alias)
        if not tid:
            print(f"[ll] team {team_alias}: create failed", file=sys.stderr)
            continue
        _call("POST", "/team/update", {
            "team_id": tid,
            "models": cfg["models"],
            "max_budget": cfg["max_budget"],
            "budget_duration": "30d",
            "object_permission": {"mcp_servers": cfg["allowed_mcp_servers"]},
        })
        for user in cfg["members"]:
            # Per-user tool filters nested inside the mcp_servers permission.
            per_user = USER_TOOL_FILTERS.get(user, {})
            key_alias = f"{user}-key"
            # Idempotence: drop any stale key with this alias before re-creating.
            _delete_key_by_alias(key_alias)
            body: dict = {
                "team_id": tid,
                "user_id": user,
                "key_alias": key_alias,
                "models": cfg["models"],
                "object_permission": {
                    "mcp_servers": cfg["allowed_mcp_servers"],
                    **({"mcp_tool_permissions": per_user} if per_user else {}),
                },
                "metadata": {"user": user, "team": team_alias},
            }
            c, r = _call("POST", "/key/generate", body)
            if c < 300 and isinstance(r, dict):
                # LiteLLM returns the bearer under `key` on newer versions or
                # `token` on older. Accept either.
                tok = r.get("key") or r.get("token")
                if tok:
                    (out / f"{user}.json").write_text(json.dumps({
                        "user": user, "team": team_alias, "team_id": tid,
                        "key": tok, "key_alias": key_alias,
                    }))
                    continue
            print(f"[ll] key for {user}: HTTP {c}: {str(r)[:200]}", file=sys.stderr)
